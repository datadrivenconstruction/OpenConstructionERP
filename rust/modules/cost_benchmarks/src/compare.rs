//! An estimate beside the completed projects a user keeps, all brought to one date, region and currency.
//! Nothing is kept.

use std::{
    cmp::Ordering,
    collections::{BTreeMap, BTreeSet, HashMap},
    ops::Bound,
};

use http::StatusCode;
use oe_core::{
    Change, Ctx, Fields, Input, Principal, Refusal, Reply, Severity, Stop, Written,
    body::{amount, day, id, list, one_of, text, whole},
    num::Num,
    stored::Id,
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::{REFERENCE, write::SILENT};

pub struct Asked {
    estimate: String,
    project_type: Option<String>,
    countries: Vec<String>,
    region: Option<String>,
    gfa: (Option<Num>, Option<Num>),
    years: (Option<i64>, Option<i64>),
    base_date: Option<String>,
    base_region: Option<String>,
    currency: String,
    fx_date: Option<String>,
    series: Option<String>,
    by_area: bool,
    min_projects: usize,
    stale_months: i64,
}

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("project_id", id)?.optional().is_some() {
            return Err(Stop::Forward("a live project, whose bill Python turns into a record first"));
        }
        let words = |name| Ok::<_, Stop>(fields.get(name, text(0, usize::MAX))?.optional());
        let date = |name| Ok::<_, Stop>(fields.get(name, day)?.optional().map(|day| day.to_string()));
        let year = |name| Ok::<_, Stop>(fields.get(name, whole(i64::MIN, i64::MAX))?.optional());
        let currency = fields.get("reporting_currency", text(3, 3))?.or("EUR".to_owned())?;
        if !currency.is_ascii() {
            return Err(Stop::Forward("a currency in letters whose capitals are not certain"));
        }
        Ok(Self {
            estimate: fields.get("estimate_id", id)?.optional().ok_or(Stop::Forward("nothing to compare"))?,
            // An empty filter is none.
            project_type: words("project_type")?.filter(|text| !text.is_empty()),
            countries: fields.get("countries", list(0, usize::MAX, text(0, usize::MAX)))?.or(Vec::new())?,
            region: words("region")?.filter(|text| !text.is_empty()),
            gfa: (fields.get("gfa_min", amount)?.optional(), fields.get("gfa_max", amount)?.optional()),
            years: (year("year_from")?, year("year_to")?),
            base_date: date("base_date")?,
            base_region: words("base_region")?,
            currency: currency.to_uppercase(),
            fx_date: date("fx_date")?,
            series: fields.get("index_series_id", id)?.optional(),
            by_area: fields.get("measure", one_of(&["gfa", "unit"]))?.or("gfa".to_owned())? == "gfa",
            min_projects: usize::try_from(fields.get("min_projects", whole(1, 100))?.or(5)?).unwrap_or(5),
            stale_months: fields.get("stale_months", whole(1, 120))?.or(12)?,
        })
    }
}

#[derive(FromRow)]
struct Record {
    id: Id,
    name: String,
    project_type: String,
    country: String,
    region: String,
    currency: String,
    day: String,
    standard: String,
    gfa_m2: Option<Num>,
    functional_unit: String,
    functional_units: Option<Num>,
    total_cost: Num,
}

macro_rules! records {
    ($which:literal) => {
        concat!(
            "SELECT id, name, project_type, country, region, currency, to_char(cost_date, 'YYYY-MM-DD') AS day, \
             standard, gfa_m2::text AS gfa_m2, functional_unit, functional_units::text AS functional_units, \
             total_cost::text AS total_cost FROM oe_cost_benchmarks_record \
             WHERE tenant_id = $1 AND ",
            $which
        )
    };
}

const ESTIMATE: &str = records!("id = $2");
const COMPLETED: &str = records!("kind = 'completed' AND id <> $2 ORDER BY cost_date DESC");
const ELEMENTS: &str = "SELECT record_id, code, label, amount::text AS amount FROM oe_cost_benchmarks_element \
     WHERE record_id = ANY($1) ORDER BY code";

#[derive(FromRow)]
struct Element {
    record_id: Id,
    code: String,
    label: String,
    amount: Num,
}

fn less(a: Num, b: Num) -> Result<bool, Stop> {
    Ok(a.compare(b)? == Ordering::Less)
}

impl Asked {
    fn takes(&self, record: &Record, standard: &str) -> Result<bool, Stop> {
        let other = |wanted: &Option<String>, has: &str| wanted.as_deref().is_some_and(|wanted| wanted != has);
        let country = record.country.to_uppercase();
        if other(&self.project_type, &record.project_type)
            || other(&self.region, &record.region)
            || !self.countries.is_empty() && !self.countries.iter().any(|one| one.to_uppercase() == country)
            || !standard.is_empty() && record.standard != standard
        {
            return Ok(false);
        }
        let (least, most) = self.gfa;
        if let Some(least) = least
            && record.gfa_m2.map_or(Ok(true), |area| less(area, least))?
        {
            return Ok(false);
        }
        if let Some(most) = most
            && record.gfa_m2.map_or(Ok(true), |area| less(most, area))?
        {
            return Ok(false);
        }
        let year = record.day[..4].parse::<i64>().map_err(|_| Stop::Forward("a year of more than four digits"))?;
        Ok(self.years.0.is_none_or(|from| year >= from) && self.years.1.is_none_or(|to| year <= to))
    }
}

#[derive(Serialize)]
struct Info {
    base_date: String,
    base_region: String,
    reporting_currency: String,
    index_series: Option<String>,
    index_series_id: Option<Id>,
    index_latest_period: Option<String>,
    fx_rate_date: Option<String>,
    location_factors: usize,
    stale: bool,
}

/// What every amount is brought to.
struct Basis {
    points: BTreeMap<String, Num>,
    regions: HashMap<String, Num>,
    quotes: HashMap<String, Num>,
    stale_months: i64,
}

/// Months since year zero of `YYYY-MM`.
fn months(period: &str) -> Result<i64, Stop> {
    let plain = |from: usize, to: usize| {
        let digits = period.get(from..to).filter(|part| part.bytes().all(|b| b.is_ascii_digit()));
        digits.and_then(|digits| digits.parse::<i64>().ok()).ok_or(Stop::Forward("a period that is no month"))
    };
    Ok(plain(0, 4)? * 12 + plain(5, 7)?)
}

impl Basis {
    async fn read(ctx: &Ctx, asked: &Asked) -> Result<(Self, Info), Stop> {
        let base_date: String = match &asked.base_date {
            Some(day) => day.clone(),
            None => sqlx::query_scalar("SELECT (now() AT TIME ZONE 'utc')::date::text").fetch_one(&ctx.pool).await?,
        };
        // A series that does not exist stands for the first one.
        let series: Option<(Id, String)> =
            sqlx::query_as("SELECT id, name FROM oe_price_index_series ORDER BY id = $1 DESC NULLS LAST, name LIMIT 1")
                .bind(&asked.series)
                .fetch_optional(&ctx.pool)
                .await?;
        let points: Vec<(String, Num)> = sqlx::query_as(
            "SELECT period, factor::text FROM oe_price_index_point WHERE series_id = $1 AND period <> ''",
        )
        .bind(series.as_ref().map(|(id, _)| &id.0))
        .fetch_all(&ctx.pool)
        .await?;
        let regions: Vec<(String, Num)> = sqlx::query_as(
            "SELECT region_code, factor::text FROM oe_price_index_location_factor WHERE region_code <> ''",
        )
        .fetch_all(&ctx.pool)
        .await?;
        let rates: Option<(Id, String)> = sqlx::query_as(
            "SELECT id, rate_date::text FROM oe_fx_rate_set WHERE base_currency = 'EUR' AND rate_date <= $1::text::date \
             ORDER BY rate_date DESC, fetched_at DESC LIMIT 1",
        )
        .bind(asked.fx_date.as_ref().unwrap_or(&base_date))
        .fetch_optional(&ctx.pool)
        .await?;
        let quotes: Vec<(String, Num)> =
            sqlx::query_as("SELECT currency, rate::text FROM oe_fx_rate_quote WHERE rate_set_id = $1")
                .bind(rates.as_ref().map(|(id, _)| &id.0))
                .fetch_all(&ctx.pool)
                .await?;
        let points: BTreeMap<_, _> = points.into_iter().collect();
        let info = Info {
            base_region: asked.base_region.clone().unwrap_or_default(),
            reporting_currency: asked.currency.clone(),
            index_latest_period: points.last_key_value().map(|(period, _)| period.clone()),
            fx_rate_date: rates.map(|(_, day)| day),
            location_factors: regions.len(),
            stale: false,
            base_date,
            index_series: series.as_ref().map(|(_, name)| name.clone()),
            index_series_id: series.map(|(id, _)| id),
        };
        let mut quotes: HashMap<_, _> = quotes.into_iter().map(|(code, rate)| (code.to_uppercase(), rate)).collect();
        quotes.entry("EUR".to_owned()).or_insert(Num::ONE);
        let regions = regions.into_iter().map(|(code, factor)| (py_strip(&code).to_owned(), factor)).collect();
        Ok((Self { points, regions, quotes, stale_months: asked.stale_months }, info))
    }

    /// The latest point up to a month, else the first one.
    fn point(&self, period: &str) -> Option<(&str, Num)> {
        let upto = self.points.range::<str, _>((Bound::Unbounded, Bound::Included(period))).next_back();
        upto.or_else(|| self.points.first_key_value()).map(|(period, value)| (period.as_str(), *value))
    }

    /// The factor in time, and whether the series is too old for it.
    fn temporal(&self, from: &str, to: &str) -> Result<(Num, bool), Stop> {
        let (Some((old, before)), Some((new, after)), Some((latest, _))) =
            (self.point(from), self.point(to), self.points.last_key_value())
        else {
            return Ok((Num::ONE, true));
        };
        if !less(Num::ZERO, before)? {
            return Ok((Num::ONE, false));
        }
        let (start, end) = (months(from)?, months(to)?);
        let stale = end - months(new)? > self.stale_months
            || start - months(old)? > self.stale_months
            || end - months(latest)? > self.stale_months;
        Ok((after.over(before)?.round(6)?, stale))
    }

    fn region(&self, region: &str) -> Result<Num, Stop> {
        match self.regions.get(py_strip(region)) {
            Some(factor) if less(Num::ZERO, *factor)? => Ok(*factor),
            _ => Ok(Num::ONE),
        }
    }

    /// From one currency to another, or one where a quote is missing.
    fn currency(&self, from: &str, to: &str) -> Result<Num, Stop> {
        let from = from.to_uppercase();
        if from.is_empty() || from == to {
            return Ok(Num::ONE);
        }
        match (self.quotes.get(&from), self.quotes.get(to)) {
            (Some(source), Some(target)) if less(Num::ZERO, *source)? => target.over(*source),
            _ => Ok(Num::ONE),
        }
    }
}

/// A record on the common basis.
struct Brought<'a> {
    record: &'a Record,
    factor: Num,
    stale: bool,
    total: Num,
    total_per_unit: Option<Num>,
    elements: BTreeMap<&'a str, (Num, Option<Num>)>,
}

fn per_unit(amount: Num, quantity: Option<Num>) -> Result<Option<Num>, Stop> {
    match quantity {
        Some(quantity) if less(Num::ZERO, quantity)? => Ok(Some(amount.over(quantity)?.round(2)?)),
        _ => Ok(None),
    }
}

fn brought<'a>(
    record: &'a Record,
    elements: &'a [Element],
    basis: &Basis,
    info: &Info,
    by_area: bool,
) -> Result<Brought<'a>, Stop> {
    let (temporal, stale) = basis.temporal(&record.day[..7], &info.base_date[..7])?;
    let location = basis.region(&info.base_region)?.over(basis.region(&record.region)?)?.round(6)?;
    let factor = temporal.times(location)?.times(basis.currency(&record.currency, &info.reporting_currency)?)?;
    let quantity = if by_area { record.gfa_m2 } else { record.functional_units };
    let total = record.total_cost.times(factor)?.round(2)?;
    let mut own = BTreeMap::new();
    for element in elements.iter().filter(|element| element.record_id.0 == record.id.0) {
        let amount = element.amount.times(factor)?.round(2)?;
        own.insert(element.code.as_str(), (amount, per_unit(amount, quantity)?));
    }
    Ok(Brought { record, factor, stale, total, total_per_unit: per_unit(total, quantity)?, elements: own })
}

#[derive(Clone, Copy)]
struct Band {
    count: usize,
    /// P10, P50 and P90.
    at: Option<[Num; 3]>,
}

/// Python writes the band to the cent but compares with the exact one.
#[derive(Serialize)]
struct Shown {
    count: usize,
    p10: Option<Num>,
    p50: Option<Num>,
    p90: Option<Num>,
}

impl Band {
    fn of(values: impl Iterator<Item = Num>) -> Result<Self, Stop> {
        let mut sorted: Vec<Num> = Vec::new();
        for value in values {
            let mut at = sorted.len();
            while at > 0 && less(value, sorted[at - 1])? {
                at -= 1;
            }
            sorted.insert(at, value);
        }
        let count = sorted.len();
        if count == 0 {
            return Ok(Self { count, at: None });
        }
        let percentile = |tenths: usize| -> Result<Num, Stop> {
            let (lower, rest) = (tenths * (count - 1) / 10, tenths * (count - 1) % 10);
            let (low, high) = (sorted[lower], sorted[(lower + 1).min(count - 1)]);
            low.plus(Num::new(rest as u128, 1).times(high.minus(low)?)?)
        };
        Ok(Self { count, at: Some([percentile(1)?, percentile(5)?, percentile(9)?]) })
    }

    /// A band of the reference file, in the currency of the answer.
    fn open(band: &Value, rate: Num) -> Result<Self, Stop> {
        let at = |name: &str| -> Result<Num, Stop> {
            let number = band[name].as_str().map(Num::read).transpose()?.flatten();
            number.ok_or(Stop::Forward("a reference band without a number"))?.times(rate)
        };
        let count = band["n"].as_u64().and_then(|count| usize::try_from(count).ok()).unwrap_or(0);
        Ok(Self { count, at: Some([at("p10")?, at("p50")?, at("p90")?]) })
    }

    fn position(&self, value: Option<Num>) -> Result<&'static str, Stop> {
        let (Some(value), Some([low, _, high])) = (value, self.at) else { return Ok("unknown") };
        Ok(if less(value, low)? {
            "below"
        } else if less(high, value)? {
            "above"
        } else {
            "within"
        })
    }

    fn shown(&self) -> Result<Shown, Stop> {
        let [p10, p50, p90] = match self.at {
            Some([low, middle, high]) => [Some(low.round(2)?), Some(middle.round(2)?), Some(high.round(2)?)],
            None => [None; 3],
        };
        Ok(Shown { count: self.count, p10, p50, p90 })
    }
}

#[derive(Serialize)]
struct Estimate<'a> {
    id: &'a Id,
    name: &'a str,
    project_type: &'a str,
    country: &'a str,
    gfa_m2: Option<Num>,
    functional_unit: &'a str,
    functional_units: Option<Num>,
    total: Num,
    total_per_unit: Option<Num>,
    total_position: &'static str,
}

#[derive(Serialize)]
struct Project<'a> {
    id: &'a Id,
    name: &'a str,
    country: &'a str,
    year: i64,
    gfa_m2: Option<Num>,
    total_per_unit: Option<Num>,
    factor: Num,
}

#[derive(Serialize)]
struct Cohort<'a> {
    count: usize,
    min_projects: usize,
    low_confidence: bool,
    source: &'static str,
    reference_source: Option<&'a str>,
    missing_quantity: Vec<&'a str>,
    projects: Vec<Project<'a>>,
}

#[derive(Serialize)]
struct Group<'a> {
    code: &'a str,
    label: &'a str,
    estimate_per_unit: Option<Num>,
    estimate_amount: Num,
    band: Shown,
    band_source: &'static str,
    position: &'static str,
}

#[derive(Serialize)]
struct Finding<'a> {
    rule_id: &'static str,
    severity: Severity,
    message: String,
    element_ref: Option<&'a str>,
}

#[derive(Serialize)]
struct Comparison<'a> {
    estimate: Estimate<'a>,
    measure: &'static str,
    basis: Info,
    cohort: Cohort<'a>,
    total_band: Shown,
    elements: Vec<Group<'a>>,
    findings: Vec<Finding<'a>>,
}

/// What the rules of the module find, in the order in which they are registered.
fn findings<'a>(
    estimate: &Estimate<'a>,
    by_area: bool,
    info: &Info,
    cohort: &Cohort,
    groups: &[Group<'a>],
) -> Vec<Finding<'a>> {
    let mut found = Vec::new();
    for group in groups.iter().filter(|group| matches!(group.position, "below" | "above")) {
        let text = |number: Option<Num>| number.map_or_else(|| "None".to_owned(), |number| number.to_string());
        found.push(Finding {
            rule_id: "cost_benchmarks.element_outside_band",
            severity: Severity::Warning,
            message: format!(
                "Element {} is {} per unit, {} the band {} to {}.",
                group.code,
                text(group.estimate_per_unit),
                group.position,
                text(group.band.p10),
                text(group.band.p90)
            ),
            element_ref: Some(group.code),
        });
    }
    let missing = if by_area {
        estimate.gfa_m2.is_none().then_some("gross floor area")
    } else {
        (estimate.functional_unit.is_empty() || estimate.functional_units.is_none()).then_some("functional unit count")
    };
    if let Some(missing) = missing {
        found.push(Finding {
            rule_id: "cost_benchmarks.missing_quantity",
            severity: Severity::Error,
            message: format!("{} has no {missing}.", estimate.name),
            element_ref: Some(estimate.name),
        });
    }
    if cohort.low_confidence {
        found.push(Finding {
            rule_id: "cost_benchmarks.low_confidence_cohort",
            severity: Severity::Warning,
            message: format!("Only {} comparable projects, the minimum is {}.", cohort.count, cohort.min_projects),
            element_ref: None,
        });
    }
    if info.stale {
        let filled = |text: &Option<String>, other: &str| match text {
            Some(text) if !text.is_empty() => text.clone(),
            _ => other.to_owned(),
        };
        found.push(Finding {
            rule_id: "cost_benchmarks.stale_indices",
            severity: Severity::Warning,
            message: format!(
                "Index '{}' ends at {}, too far from the base date {}.",
                filled(&info.index_series, "none"),
                filled(&info.index_latest_period, "no point"),
                info.base_date
            ),
            element_ref: None,
        });
    }
    found
}

pub async fn compare(ctx: Ctx, user: Principal, asked: Asked, change: Change) -> Result<Written, Stop> {
    ctx.state.runs_as_shipped("cost_benchmarks")?;
    let estimate: Option<Record> =
        sqlx::query_as(ESTIMATE).bind(&user.id).bind(&asked.estimate).fetch_optional(&ctx.pool).await?;
    let Some(estimate) = estimate else {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Benchmark record not found").into());
    };
    let mut completed: Vec<Record> = Vec::new();
    let kept: Vec<Record> = sqlx::query_as(COMPLETED).bind(&user.id).bind(&asked.estimate).fetch_all(&ctx.pool).await?;
    for record in kept {
        if asked.takes(&record, &estimate.standard)? {
            completed.push(record);
        }
    }
    let ids: Vec<&str> = completed.iter().chain([&estimate]).map(|record| record.id.0.as_str()).collect();
    let elements: Vec<Element> = sqlx::query_as(ELEMENTS).bind(&ids).fetch_all(&ctx.pool).await?;
    let (basis, mut info) = Basis::read(&ctx, &asked).await?;
    let own = brought(&estimate, &elements, &basis, &info, asked.by_area)?;
    let others = completed
        .iter()
        .map(|record| brought(record, &elements, &basis, &info, asked.by_area))
        .collect::<Result<Vec<_>, _>>()?;
    info.stale = own.stale || others.iter().any(|other| other.stale);
    let usable: Vec<&Brought> = others.iter().filter(|other| other.total_per_unit.is_some()).collect();
    let few = usable.len() < asked.min_projects;

    let bands = REFERENCE["bands"].as_array().map_or(&[][..], Vec::as_slice);
    let reference = bands
        .iter()
        .find(|band| few && band["project_type"] == *estimate.project_type && band["standard"] == *estimate.standard);
    let rate = basis.currency(REFERENCE["currency"].as_str().unwrap_or("EUR"), &info.reporting_currency)?;

    let codes: BTreeSet<&str> =
        usable.iter().copied().chain([&own]).flat_map(|one| one.elements.keys().copied()).collect();
    let mut groups = Vec::with_capacity(codes.len());
    for code in codes {
        let mut band = Band::of(usable.iter().filter_map(|one| one.elements.get(code)?.1))?;
        let mut band_source = "own";
        if band.count < asked.min_projects
            && let Some(open) = reference.and_then(|reference| reference["elements"].get(code))
        {
            (band, band_source) = (Band::open(open, rate)?, "reference");
        }
        let (estimate_amount, estimate_per_unit) = own.elements.get(code).copied().unwrap_or((Num::ZERO, None));
        let labels = elements.iter().filter(|one| one.record_id.0 == estimate.id.0 && one.code == code);
        groups.push(Group {
            code,
            label: labels.map(|one| one.label.as_str()).find(|label| !label.is_empty()).unwrap_or_default(),
            estimate_per_unit,
            estimate_amount,
            position: band.position(estimate_per_unit)?,
            band: band.shown()?,
            band_source,
        });
    }
    let mut total_band = Band::of(usable.iter().filter_map(|one| one.total_per_unit))?;
    if let Some(reference) = reference {
        total_band = Band::open(&reference["total"], rate)?;
    }

    let projects = usable
        .iter()
        .map(|one| {
            Ok(Project {
                id: &one.record.id,
                name: &one.record.name,
                country: &one.record.country,
                year: one.record.day[..4].parse().map_err(|_| Stop::Forward("a year of more than four digits"))?,
                gfa_m2: one.record.gfa_m2,
                total_per_unit: one.total_per_unit,
                factor: one.factor.round(6)?,
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    let cohort = Cohort {
        count: usable.len(),
        min_projects: asked.min_projects,
        low_confidence: few,
        source: if usable.is_empty() && reference.is_some() { "reference" } else { "own" },
        reference_source: reference.map(|_| REFERENCE["source"].as_str().unwrap_or_default()),
        missing_quantity: others
            .iter()
            .filter(|one| one.total_per_unit.is_none())
            .map(|one| one.record.name.as_str())
            .collect(),
        projects,
    };
    let shown = Estimate {
        id: &estimate.id,
        name: &estimate.name,
        project_type: &estimate.project_type,
        country: &estimate.country,
        gfa_m2: estimate.gfa_m2,
        functional_unit: &estimate.functional_unit,
        functional_units: estimate.functional_units,
        total: own.total,
        total_per_unit: own.total_per_unit,
        total_position: total_band.position(own.total_per_unit)?,
    };
    let reply = Reply::json(&Comparison {
        findings: findings(&shown, asked.by_area, &info, &cohort, &groups),
        estimate: shown,
        measure: if asked.by_area { "gfa" } else { "unit" },
        basis: info,
        cohort,
        total_band: total_band.shown()?,
        elements: groups,
    })?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    #[test]
    fn bands_as_python_has_them() {
        let band = Band::of(["30", "10", "20", "40"].map(num).into_iter()).unwrap();
        let shown = serde_json::to_value(band.shown().unwrap()).unwrap();
        assert_eq!(shown, serde_json::json!({"count": 4, "p10": "13.00", "p50": "25.00", "p90": "37.00"}));
        assert_eq!(band.position(Some(num("12.99"))).unwrap(), "below");
        assert_eq!(band.position(Some(num("37"))).unwrap(), "within");
        assert_eq!(band.position(None).unwrap(), "unknown");
        let one = Band::of([num("7.5")].into_iter()).unwrap();
        assert_eq!(one.position(Some(num("7.51"))).unwrap(), "above");
        assert!(Band::of(std::iter::empty()).unwrap().at.is_none());
    }

    #[test]
    fn the_series_gives_the_latest_point_before_a_month() {
        let points = [("2025-01", "100"), ("2026-01", "110")].map(|(at, value)| (at.to_owned(), num(value)));
        let basis = Basis {
            points: points.into_iter().collect(),
            regions: HashMap::new(),
            quotes: HashMap::new(),
            stale_months: 12,
        };
        let (factor, stale) = basis.temporal("2025-06", "2026-09").unwrap();
        assert_eq!((factor.to_string().as_str(), stale), ("1.100000", false));
        assert!(basis.temporal("2025-06", "2027-02").unwrap().1);
        assert_eq!(basis.point("2020-01").unwrap().0, "2025-01");
    }
}
