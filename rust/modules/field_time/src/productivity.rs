//! What a crew installed for the hours it booked, against the norm of the bill, `productivity.py`.

use std::collections::{BTreeMap, HashMap, HashSet};

use http::StatusCode;
use oe_core::{
    Ctx, Outcome, Principal, Refusal, Reply, Stop, ask,
    num::Num,
    stored::failed,
    text::{day, py_strip},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;
use time::{Date, Duration};

use crate::reports::TEXTS;

const LONGEST_PERIOD: i64 = 370;
/// How far a factor may be from one and still be on plan, and where the light turns red.
const ON_PLAN: (Num, Num) = (Num::new(95, 2), Num::new(105, 2));
const AMBER: Num = Num::new(115, 2);
/// A factor outside is more likely a wrong booking than the site.
const PLAUSIBLE: (Num, Num) = (Num::new(5, 1), Num::new(20, 1));
const HOURS: u32 = 2;
const QUANTITY: u32 = 4;
const FACTOR: u32 = 3;
const TOO_FAR: Stop = Stop::Forward("a day at the end of the calendar");

/// A stored value as a number. What is none counts as zero.
fn number(text: &str) -> Result<Num, Stop> {
    Ok(Num::read(text)?.unwrap_or(Num::ZERO))
}

fn said(value: Num, places: u32) -> Result<String, Stop> {
    Ok(value.round_even(places)?.to_string())
}

fn maybe(value: Option<Num>, places: u32) -> Result<Option<String>, Stop> {
    value.map(|value| said(value, places)).transpose()
}

fn iso(day: Date) -> String {
    format!("{:04}-{:02}-{:02}", day.year(), u8::from(day.month()), day.day())
}

fn monday(day: Date) -> Date {
    day - Duration::days(i64::from(day.weekday().number_days_from_monday()))
}

/// The Monday of every week the period touches.
fn weeks(from: Date, to: Date) -> Vec<Date> {
    let first = monday(from);
    (0..).map(|week| first + Duration::weeks(week)).take_while(|week| *week <= to).collect()
}

fn read_day(text: &str) -> Result<Date, Stop> {
    day(text).ok_or(Stop::Forward("a stored day that is none"))
}

struct Position {
    id: String,
    code: String,
    description: String,
    unit: String,
    planned: Num,
    labour: Option<Num>,
    plant: Option<Num>,
}

struct Booking {
    day: Date,
    hours: Num,
    labour: bool,
    position: Option<String>,
    code: String,
    worker: Option<String>,
    crew: Option<(String, String)>,
}

#[derive(Default)]
struct Installed {
    source: &'static str,
    weekly: BTreeMap<Date, Num>,
    to_date: Num,
}

#[derive(Serialize)]
struct Week {
    week_start: String,
    labour_hours: String,
    quantity: String,
    productivity_factor: Option<String>,
}

#[derive(Serialize)]
struct Crew {
    crew_id: Option<String>,
    crew_name: String,
    labour_hours: String,
    share_pct: String,
    workers: usize,
}

#[derive(Serialize)]
struct Row {
    position_id: Option<String>,
    cost_code: String,
    #[serde(rename = "ref")]
    reference: String,
    description: String,
    unit: String,
    planned_quantity: Option<String>,
    installed_quantity: Option<String>,
    installed_to_date: Option<String>,
    quantity_source: Option<&'static str>,
    labour_hours: String,
    plant_hours: String,
    norm_labour_hours_per_unit: Option<String>,
    norm_plant_hours_per_unit: Option<String>,
    actual_hours_per_unit: Option<String>,
    units_per_man_hour: Option<String>,
    earned_hours: Option<String>,
    productivity_factor: Option<String>,
    status: &'static str,
    light: &'static str,
    remaining_quantity: Option<String>,
    budget_hours_to_complete: Option<String>,
    forecast_hours_to_complete: Option<String>,
    forecast_basis: &'static str,
    weeks: Vec<Week>,
    crews: Vec<Crew>,
}

#[derive(Serialize)]
struct Totals {
    labour_hours: String,
    plant_hours: String,
    earned_hours: String,
    spent_hours_with_norm: String,
    productivity_factor: Option<String>,
    status: &'static str,
    light: &'static str,
}

#[derive(Serialize)]
struct WeekTotal {
    week_start: String,
    labour_hours: String,
    earned_hours: String,
    productivity_factor: Option<String>,
}

#[derive(Serialize)]
struct Found {
    rule_id: &'static str,
    severity: &'static str,
    message: String,
    suggestion: String,
    element_ref: String,
}

#[derive(Serialize)]
struct Report {
    date_from: String,
    date_to: String,
    tolerance: &'static str,
    rows: Vec<Row>,
    totals: Totals,
    weeks: Vec<WeekTotal>,
    project_id: String,
    findings: Vec<Found>,
}

fn factor(spent: Num, earned: Num) -> Result<Option<Num>, Stop> {
    if earned.is_positive() && spent.is_positive() { spent.over(earned).map(Some) } else { Ok(None) }
}

fn classified(factor: Num) -> Result<&'static str, Stop> {
    Ok(if factor.compare(ON_PLAN.1)?.is_gt() {
        "under_productive"
    } else if factor.compare(ON_PLAN.0)?.is_lt() {
        "over_productive"
    } else {
        "on_plan"
    })
}

fn status(labour: Num, quantity: Num, earned: Option<Num>) -> Result<&'static str, Stop> {
    let (worked, installed) = (labour.is_positive(), quantity.is_positive());
    Ok(match earned {
        None if worked || installed => "no_baseline",
        _ if worked && !installed => "no_progress",
        Some(earned) if worked && earned.is_positive() => classified(labour.over(earned)?)?,
        Some(_) if worked => "no_baseline",
        _ => "no_actuals",
    })
}

fn light(status: &str, factor: Option<Num>) -> Result<&'static str, Stop> {
    Ok(match factor {
        _ if status == "no_progress" => "red",
        None => "grey",
        Some(factor) if factor.compare(ON_PLAN.1)?.is_le() => "green",
        Some(factor) if factor.compare(AMBER)?.is_le() => "amber",
        Some(_) => "red",
    })
}

fn sum<'a>(books: impl Iterator<Item = &'a Booking>) -> Result<Num, Stop> {
    books.map(|book| book.hours).try_fold(Num::ZERO, Num::plus)
}

/// A crew, its hours and who worked in it.
type Group<'a> = (Option<&'a (String, String)>, Num, HashSet<&'a str>);

/// The labour of a row by crew, in the order the crews come up, the most hours first.
fn crews(books: &[&Booking]) -> Result<Vec<Crew>, Stop> {
    let total = sum(books.iter().copied().filter(|book| book.labour))?;
    let mut groups: Vec<Group<'_>> = Vec::new();
    for book in books.iter().filter(|book| book.labour) {
        let id = book.crew.as_ref().map(|crew| &crew.0);
        let at = groups.iter().position(|(crew, ..)| crew.map(|crew| &crew.0) == id).unwrap_or_else(|| {
            groups.push((book.crew.as_ref(), Num::ZERO, HashSet::new()));
            groups.len() - 1
        });
        let (_, hours, workers) = &mut groups[at];
        *hours = hours.plus(book.hours)?;
        workers.extend(book.worker.as_deref());
    }
    let mut out: Vec<(Num, Crew)> = Vec::new();
    for (crew, hours, workers) in groups {
        let share = if total.is_positive() { hours.times(Num::HUNDRED)?.over(total)? } else { Num::ZERO };
        let rounded = hours.round_even(HOURS)?;
        out.push((
            rounded,
            Crew {
                crew_id: crew.map(|crew| crew.0.clone()),
                crew_name: crew.map(|crew| crew.1.clone()).unwrap_or_default(),
                labour_hours: rounded.to_string(),
                share_pct: said(share, HOURS)?,
                workers: workers.len(),
            },
        ));
    }
    most_first(&mut out)?;
    Ok(out.into_iter().map(|(_, crew)| crew).collect())
}

/// A stable sort by the hours, the most first.
fn most_first<T>(rows: &mut [(Num, T)]) -> Result<(), Stop> {
    let mut odd = None;
    rows.sort_by(|a, b| {
        b.0.compare(a.0).unwrap_or_else(|stop| {
            odd = Some(stop);
            std::cmp::Ordering::Equal
        })
    });
    odd.map_or(Ok(()), Err)
}

#[derive(Clone, Copy, Default)]
struct Sums {
    labour: Num,
    plant: Num,
    earned: Num,
    spent: Num,
}

struct Period {
    from: Date,
    to: Date,
}

/// The row of a position, or nothing when it has neither hours nor quantity.
fn row(
    position: &Position,
    books: &[&Booking],
    installed: Option<&Installed>,
    labour_to_date: Num,
    totals: &mut Sums,
    weekly: &mut BTreeMap<Date, Sums>,
) -> Result<Option<(Num, Row)>, Stop> {
    let quantity =
        installed.map_or(Ok(Num::ZERO), |one| one.weekly.values().copied().try_fold(Num::ZERO, Num::plus))?;
    if books.is_empty() && quantity.is_zero() {
        return Ok(None);
    }
    let labour = sum(books.iter().copied().filter(|book| book.labour))?;
    let plant = sum(books.iter().copied().filter(|book| !book.labour))?;
    let norm = position.labour;
    let by_norm = |of: Num| norm.map(|norm| of.times(norm)).transpose();
    let earned = by_norm(quantity)?;
    let spent_over_earned = earned.map_or(Ok(None), |earned| factor(labour, earned))?;
    let status = status(labour, quantity, earned)?;
    if let Some(earned) = earned.filter(|earned| earned.is_positive() && labour.is_positive()) {
        totals.earned = totals.earned.plus(earned)?;
        totals.spent = totals.spent.plus(labour)?;
    }
    totals.labour = totals.labour.plus(labour)?;
    totals.plant = totals.plant.plus(plant)?;

    let mut weeks = Vec::with_capacity(weekly.len());
    for (week, sums) in weekly.iter_mut() {
        let labour = sum(books.iter().copied().filter(|book| book.labour && monday(book.day) == *week))?;
        let quantity = installed.and_then(|one| one.weekly.get(week)).copied().unwrap_or(Num::ZERO);
        let earned = by_norm(quantity)?;
        if let Some(earned) = earned.filter(|earned| earned.is_positive() && labour.is_positive()) {
            sums.earned = sums.earned.plus(earned)?;
            sums.spent = sums.spent.plus(labour)?;
        }
        sums.labour = sums.labour.plus(labour)?;
        weeks.push(Week {
            week_start: iso(*week),
            labour_hours: said(labour, HOURS)?,
            quantity: said(quantity, QUANTITY)?,
            productivity_factor: maybe(earned.map_or(Ok(None), |earned| factor(labour, earned))?, FACTOR)?,
        });
    }

    let to_date = installed.map_or(Num::ZERO, |one| one.to_date);
    let remaining = position.planned.minus(to_date)?;
    let remaining = if remaining.is_positive() || remaining.is_zero() { remaining } else { Num::ZERO };
    let both = labour.is_positive() && quantity.is_positive();
    let (rate, basis) = if labour_to_date.is_positive() && to_date.is_positive() {
        (Some(labour_to_date.over(to_date)?), "to_date_rate")
    } else if both {
        (Some(labour.over(quantity)?), "period_rate")
    } else if norm.is_some() {
        (norm, "norm")
    } else {
        (None, "none")
    };
    let hours = labour.round_even(HOURS)?;
    let made = Row {
        position_id: Some(position.id.clone()),
        cost_code: position.code.clone(),
        reference: position.code.clone(),
        description: position.description.clone(),
        unit: position.unit.clone(),
        planned_quantity: Some(said(position.planned, QUANTITY)?),
        installed_quantity: Some(said(quantity, QUANTITY)?),
        installed_to_date: Some(said(to_date, QUANTITY)?),
        quantity_source: installed.map(|one| one.source),
        labour_hours: hours.to_string(),
        plant_hours: said(plant, HOURS)?,
        norm_labour_hours_per_unit: maybe(norm, QUANTITY)?,
        norm_plant_hours_per_unit: maybe(position.plant, QUANTITY)?,
        actual_hours_per_unit: maybe(both.then(|| labour.over(quantity)).transpose()?, QUANTITY)?,
        units_per_man_hour: maybe(both.then(|| quantity.over(labour)).transpose()?, QUANTITY)?,
        earned_hours: maybe(earned, HOURS)?,
        productivity_factor: maybe(spent_over_earned, FACTOR)?,
        status,
        light: light(status, spent_over_earned)?,
        remaining_quantity: Some(said(remaining, QUANTITY)?),
        budget_hours_to_complete: maybe(by_norm(remaining)?, HOURS)?,
        forecast_hours_to_complete: maybe(rate.map(|rate| remaining.times(rate)).transpose()?, HOURS)?,
        forecast_basis: basis,
        weeks,
        crews: crews(books)?,
    };
    Ok(Some((hours, made)))
}

/// The row of hours that no position of the bill takes.
fn loose(code: &str, books: &[&Booking], totals: &mut Sums) -> Result<(Num, Row), Stop> {
    let labour = sum(books.iter().copied().filter(|book| book.labour))?;
    let plant = sum(books.iter().copied().filter(|book| !book.labour))?;
    totals.labour = totals.labour.plus(labour)?;
    totals.plant = totals.plant.plus(plant)?;
    let hours = labour.round_even(HOURS)?;
    let made = Row {
        position_id: None,
        cost_code: code.to_owned(),
        reference: code.to_owned(),
        description: String::new(),
        unit: String::new(),
        planned_quantity: None,
        installed_quantity: None,
        installed_to_date: None,
        quantity_source: None,
        labour_hours: hours.to_string(),
        plant_hours: said(plant, HOURS)?,
        norm_labour_hours_per_unit: None,
        norm_plant_hours_per_unit: None,
        actual_hours_per_unit: None,
        units_per_man_hour: None,
        earned_hours: None,
        productivity_factor: None,
        status: "no_baseline",
        light: "grey",
        remaining_quantity: None,
        budget_hours_to_complete: None,
        forecast_hours_to_complete: None,
        forecast_basis: "none",
        weeks: Vec::new(),
        crews: crews(books)?,
    };
    Ok((hours, made))
}

/// The rows, the totals and the weeks. `bookings` reach back to the first one, for the rate so far.
fn computed(
    positions: &[Position],
    bookings: &[Booking],
    installed: &HashMap<String, Installed>,
    period: &Period,
) -> Result<(Vec<Row>, Totals, Vec<WeekTotal>), Stop> {
    let mut of: HashMap<&str, Vec<&Booking>> = HashMap::new();
    let mut unresolved: BTreeMap<&str, Vec<&Booking>> = BTreeMap::new();
    let mut to_date: HashMap<&str, Num> = HashMap::new();
    for book in bookings {
        if let Some(position) = book.position.as_deref().filter(|_| book.labour) {
            let hours = to_date.entry(position).or_default();
            *hours = hours.plus(book.hours)?;
        }
        if book.day < period.from {
            continue;
        }
        match &book.position {
            Some(position) => of.entry(position).or_default().push(book),
            None => unresolved.entry(&book.code).or_default().push(book),
        }
    }
    let mut totals = Sums::default();
    let mut weekly: BTreeMap<Date, Sums> =
        weeks(period.from, period.to).into_iter().map(|week| (week, Sums::default())).collect();
    let mut rows: Vec<(Num, Row)> = Vec::new();
    for position in positions {
        let id = position.id.as_str();
        let books = of.get(id).map(Vec::as_slice).unwrap_or_default();
        let labour = to_date.get(id).copied().unwrap_or_default();
        rows.extend(row(position, books, installed.get(id), labour, &mut totals, &mut weekly)?);
    }
    for (code, books) in &unresolved {
        rows.push(loose(code, books, &mut totals)?);
    }
    // The worst first, and the most hours first among the equally bad.
    most_first(&mut rows)?;
    rows.sort_by_key(|(_, row)| ["red", "amber", "grey", "green"].iter().position(|light| *light == row.light));

    let total = factor(totals.spent, totals.earned)?;
    let status = total.map_or(Ok("no_baseline"), classified)?;
    let told = Totals {
        labour_hours: said(totals.labour, HOURS)?,
        plant_hours: said(totals.plant, HOURS)?,
        earned_hours: said(totals.earned, HOURS)?,
        spent_hours_with_norm: said(totals.spent, HOURS)?,
        productivity_factor: maybe(total, FACTOR)?,
        status,
        light: light(status, total)?,
    };
    let weeks = weekly
        .into_iter()
        .map(|(week, sums)| {
            Ok(WeekTotal {
                week_start: iso(week),
                labour_hours: said(sums.labour, HOURS)?,
                earned_hours: said(sums.earned, HOURS)?,
                productivity_factor: maybe(factor(sums.spent, sums.earned)?, FACTOR)?,
            })
        })
        .collect::<Result<_, Stop>>()?;
    Ok((rows.into_iter().map(|(_, row)| row).collect(), told, weeks))
}

// ── What it is computed from ─────────────────────────────────────────────────

#[derive(FromRow)]
struct PositionRow {
    id: String,
    reference_code: Option<String>,
    ordinal: Option<String>,
    cost_code_id: Option<String>,
    wbs_id: Option<String>,
    description: Option<String>,
    unit: Option<String>,
    quantity: Option<String>,
    resources: Option<String>,
}

/// The oldest position first, which a code that several share belongs to.
const POSITIONS: &str = "\
    SELECT p.id, p.reference_code, p.ordinal, p.cost_code_id, p.wbs_id, p.description, p.unit, \
           p.quantity::text AS quantity, (p.metadata->'resources')::text AS resources \
      FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id \
     WHERE b.project_id = $1 ORDER BY p.created_at, p.sort_order";

/// `bool(value)`
fn counts(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(number) => number.as_f64() != Some(0.0),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(fields) => !fields.is_empty(),
    }
}

/// The hours of one kind that the bill prices for one unit, or nothing when it prices none.
fn norm(resources: &[Value], kinds: &HashMap<String, String>, kind: &str) -> Result<Option<Num>, Stop> {
    let mut total = Num::ZERO;
    for resource in resources.iter().filter(|resource| resource.is_object()) {
        let named =
            ["type", "resource_type", "kind"].iter().filter_map(|key| resource.get(key)).find(|one| counts(one));
        let named = named.and_then(Value::as_str).map(|name| py_strip(name).to_lowercase()).unwrap_or_default();
        if kinds.get(&named).is_none_or(|known| known != kind) {
            continue;
        }
        let quantity = match resource.get("quantity") {
            Some(Value::String(text)) => number(text)?,
            Some(Value::Number(amount)) => number(&amount.to_string())?,
            _ => Num::ZERO,
        };
        total = total.plus(quantity)?;
    }
    Ok(Some(total).filter(|total| total.is_positive()))
}

fn positions(rows: &[PositionRow], kinds: &HashMap<String, String>) -> Result<Vec<Position>, Stop> {
    let mut out = Vec::with_capacity(rows.len());
    for row in rows {
        let resources = match row.resources.as_deref().map(serde_json::from_str) {
            Some(Ok(Value::Array(resources))) => resources,
            Some(Err(_)) => return Err(Stop::Forward("resources only Python can read")),
            _ => Vec::new(),
        };
        let code = row.reference_code.as_deref().filter(|code| !code.is_empty()).or(row.ordinal.as_deref());
        out.push(Position {
            id: row.id.clone(),
            code: py_strip(code.unwrap_or_default()).to_owned(),
            description: row.description.clone().unwrap_or_default(),
            unit: row.unit.clone().unwrap_or_default(),
            planned: number(row.quantity.as_deref().unwrap_or_default())?,
            labour: norm(&resources, kinds, "labor")?,
            plant: norm(&resources, kinds, "machinery")?,
        });
    }
    Ok(out)
}

/// Which position a code and a part of the work breakdown stand for: the first that has them.
struct Keys<'a> {
    codes: HashMap<&'a str, &'a str>,
    wbs: HashMap<&'a str, &'a str>,
}

impl<'a> Keys<'a> {
    fn of(rows: &'a [PositionRow]) -> Self {
        let (mut codes, mut wbs) = (HashMap::new(), HashMap::new());
        for row in rows {
            for code in [&row.reference_code, &row.ordinal, &row.cost_code_id].into_iter().flatten() {
                let code = py_strip(code);
                if !code.is_empty() {
                    codes.entry(code).or_insert(row.id.as_str());
                }
            }
            if let Some(part) = row.wbs_id.as_deref().map(py_strip).filter(|part| !part.is_empty()) {
                wbs.entry(part).or_insert(row.id.as_str());
            }
        }
        for row in rows {
            codes.entry(row.id.as_str()).or_insert(row.id.as_str());
        }
        Self { codes, wbs }
    }
}

#[derive(FromRow)]
struct Booked {
    day: String,
    hours: String,
    resource_id: Option<String>,
    equipment_id: Option<String>,
    boq_position_id: Option<String>,
    cost_code: Option<String>,
    wbs: Option<String>,
}

/// Approved days that correct no other.
const BOOKED: &str = "\
    SELECT s.date::text AS day, l.hours::text AS hours, l.resource_id, l.equipment_id, l.boq_position_id, \
           l.cost_code, l.wbs \
      FROM oe_field_time_line l JOIN oe_field_time_timesheet s ON l.timesheet_id = s.id \
     WHERE s.project_id = $1 AND s.date <= $2::text::date AND s.status = 'approved' AND s.reverses_id IS NULL";

const CREWS: &str = "\
    SELECT l.secondary_resource_id, r.id, r.name FROM oe_resources_resource_link l \
      JOIN oe_resources_resource r ON r.id = l.primary_resource_id \
     WHERE l.link_type = 'crew_member' AND l.secondary_resource_id = ANY($1)";

async fn bookings(ctx: &Ctx, project: &str, to: &str, keys: &Keys<'_>) -> Result<Vec<Booking>, Stop> {
    let rows: Vec<Booked> = sqlx::query_as(BOOKED).bind(project).bind(to).fetch_all(&ctx.pool).await.map_err(failed)?;
    let workers: HashSet<&str> = rows.iter().filter_map(|row| row.resource_id.as_deref()).collect();
    let workers: Vec<&str> = workers.into_iter().collect();
    let linked: Vec<(String, String, Option<String>)> =
        sqlx::query_as(CREWS).bind(&workers).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut crews: HashMap<String, (String, String)> = HashMap::new();
    for (worker, crew, name) in linked {
        let crew = (crew, name.unwrap_or_default());
        if crews.insert(worker, crew.clone()).is_some_and(|before| before != crew) {
            return Err(Stop::Forward("a worker in two crews: the one the database tells first counts"));
        }
    }
    let known: HashSet<&str> = keys.codes.values().copied().collect();
    rows.into_iter()
        .map(|row| {
            let code = py_strip(row.cost_code.as_deref().unwrap_or_default()).to_owned();
            let part = py_strip(row.wbs.as_deref().unwrap_or_default());
            let position = row
                .boq_position_id
                .filter(|position| known.contains(position.as_str()))
                .or_else(|| keys.codes.get(code.as_str()).or_else(|| keys.wbs.get(part)).map(|id| (*id).to_owned()));
            Ok(Booking {
                day: read_day(&row.day)?,
                hours: number(&row.hours)?,
                labour: row.resource_id.is_some(),
                position,
                crew: row.resource_id.as_ref().and_then(|worker| crews.get(worker)).cloned(),
                worker: row.resource_id.or(row.equipment_id),
                code,
            })
        })
        .collect()
}

const MEASURED: &str = "\
    SELECT boq_position_id, entry_date::text, COALESCE(check_quantity, quantity)::text \
      FROM oe_measurement_book_entry \
     WHERE project_id = $1 AND entry_date <= $2::text::date AND check_status <> 'disputed'";

const READINGS: &str = "\
    SELECT boq_position_id, COALESCE(seq, 0)::int8, (recorded_at AT TIME ZONE 'UTC')::date::text, \
           percent_complete::text \
      FROM oe_progress_entry \
     WHERE project_id = $1 AND recorded_at < ($2::text::date + 1)::timestamp AT TIME ZONE 'UTC'";

/// How much was done when a day was over: the reading with the highest number counts.
fn done(readings: &[(i64, Date, Num)], planned: Num, day: Date) -> Result<Num, Stop> {
    let last = readings.iter().filter(|reading| reading.1 <= day).max_by_key(|reading| reading.0);
    last.map_or(Num::ZERO, |reading| reading.2).times(planned)
}

fn from_readings(readings: &[(i64, Date, Num)], planned: Num, period: &Period) -> Result<Installed, Stop> {
    let percent = |day: Date| done(readings, Num::ONE, day);
    let mut weekly = BTreeMap::new();
    for week in weeks(period.from, period.to) {
        let before = percent(week.max(period.from) - Duration::DAY)?;
        let after = percent((week + Duration::days(6)).min(period.to))?;
        let change = after.minus(before)?.times(planned)?.over(Num::HUNDRED)?;
        if !change.is_zero() {
            weekly.insert(week, change);
        }
    }
    let to_date = done(readings, planned, period.to)?.over(Num::HUNDRED)?;
    Ok(Installed { source: "progress", weekly, to_date })
}

/// Installed quantities: the measurement book where it has the position, else the reported progress.
async fn installed(
    ctx: &Ctx,
    project: &str,
    to: &str,
    positions: &[Position],
    period: &Period,
) -> Result<HashMap<String, Installed>, Stop> {
    let measured: Vec<(String, String, String)> =
        sqlx::query_as(MEASURED).bind(project).bind(to).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut out: HashMap<String, Installed> = HashMap::new();
    for (position, day, quantity) in measured {
        let (day, quantity) = (read_day(&day)?, number(&quantity)?);
        let one = out.entry(position).or_insert_with(|| Installed { source: "measurement", ..Installed::default() });
        one.to_date = one.to_date.plus(quantity)?;
        if day >= period.from {
            let week = one.weekly.entry(monday(day)).or_default();
            *week = week.plus(quantity)?;
        }
    }
    let rows: Vec<(String, i64, String, String)> =
        sqlx::query_as(READINGS).bind(project).bind(to).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut readings: HashMap<String, Vec<(i64, Date, Num)>> = HashMap::new();
    for (position, number_of, day, percent) in rows {
        readings.entry(position).or_default().push((number_of, read_day(&day)?, number(&percent)?));
    }
    for position in positions.iter().filter(|position| readings.contains_key(&position.id)) {
        if !out.contains_key(&position.id) {
            let made = from_readings(&readings[&position.id], position.planned, period)?;
            out.insert(position.id.clone(), made);
        }
    }
    Ok(out)
}

/// The two rules of the set `field_productivity`, over the rows of positions.
fn findings(ctx: &Ctx, rows: &[Row], from: &str, to: &str) -> Result<Vec<Found>, Stop> {
    let texts = ctx.texts(TEXTS)?;
    let of_bill = || rows.iter().filter_map(|row| row.position_id.as_ref().map(|id| (id, row)));
    let name = |id: &String, row: &Row| if row.reference.is_empty() { id.clone() } else { row.reference.clone() };
    let mut out = Vec::new();
    for (id, row) in of_bill() {
        let quantity = number(row.installed_quantity.as_deref().unwrap_or_default())?;
        if number(&row.labour_hours)?.is_positive() && !quantity.is_positive() {
            let said = name(id, row);
            let values =
                [("ref", said.as_str()), ("hours", row.labour_hours.as_str()), ("date_from", from), ("date_to", to)];
            out.push(Found {
                rule_id: "field_productivity.hours_without_progress",
                severity: "warning",
                message: texts.say("field_productivity.hours_without_progress.fail", &values)?,
                suggestion: texts.say("field_productivity.hours_without_progress.suggestion", &[])?,
                element_ref: id.clone(),
            });
        }
    }
    for (id, row) in of_bill() {
        let Some(factor) = &row.productivity_factor else { continue };
        let value = number(factor)?;
        if value.compare(PLAUSIBLE.0)?.is_ge() && value.compare(PLAUSIBLE.1)?.is_le() {
            continue;
        }
        let said = name(id, row);
        let values = [("ref", said.as_str()), ("factor", factor.as_str()), ("low", "0.5"), ("high", "2.0")];
        out.push(Found {
            rule_id: "field_productivity.factor_implausible",
            severity: "info",
            message: texts.say("field_productivity.factor_implausible.fail", &values)?,
            suggestion: texts.say("field_productivity.factor_implausible.suggestion", &[])?,
            element_ref: id.clone(),
        });
    }
    Ok(out)
}

pub(crate) async fn report(ctx: Ctx, _: Principal) -> Outcome {
    let from = ask::day(&ctx, "date_from").and_then(ask::required)?;
    let to = ask::day(&ctx, "date_to").and_then(ask::required)?;
    let project = ctx.project()?;
    let refused = |detail: &str| Stop::from(Refusal::new(StatusCode::BAD_REQUEST, detail));
    if to < from {
        return Err(refused("date_to must not be before date_from"));
    }
    if (to - from).whole_days() > LONGEST_PERIOD {
        return Err(refused("The period may span at most 370 days"));
    }
    if from.year() < 2 || to.year() > 9998 {
        return Err(TOO_FAR);
    }
    ctx.state.runs_as_shipped("field_productivity")?;
    let (period, first, last) = (Period { from, to }, iso(from), iso(to));

    let rows: Vec<PositionRow> = sqlx::query_as(POSITIONS).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let kinds = ctx.registry::<HashMap<String, String>>("tables/price_kinds.json")?;
    let positions = positions(&rows, &kinds)?;
    let bookings = bookings(&ctx, project, &last, &Keys::of(&rows)).await?;
    let installed = installed(&ctx, project, &last, &positions, &period).await?;
    let (rows, totals, weeks) = computed(&positions, &bookings, &installed, &period)?;
    let findings = findings(&ctx, &rows, &first, &last)?;
    Reply::json(&Report {
        date_from: first,
        date_to: last,
        tolerance: "0.05",
        rows,
        totals,
        weeks,
        project_id: project.to_owned(),
        findings,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn on(text: &str) -> Date {
        day(text).unwrap()
    }

    fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    fn booked(day: &str, hours: &str, position: Option<&str>) -> Booking {
        Booking {
            day: on(day),
            hours: num(hours),
            labour: true,
            position: position.map(str::to_owned),
            code: "X".into(),
            worker: Some("w".into()),
            crew: None,
        }
    }

    #[test]
    fn a_week_against_its_norm() {
        let period = Period { from: on("2026-06-03"), to: on("2026-06-10") };
        let position = Position {
            id: "p".into(),
            code: "01".into(),
            description: String::new(),
            unit: "m3".into(),
            planned: num("100"),
            labour: Some(num("0.5")),
            plant: None,
        };
        let readings = [(1, on("2026-06-01"), num("10.000")), (2, on("2026-06-04"), num("30.000"))];
        let installed = from_readings(&readings, position.planned, &period).unwrap();
        assert_eq!(said(installed.to_date, 4).unwrap(), "30.0000");
        assert_eq!(installed.weekly.len(), 1);
        let bookings = [
            booked("2026-05-20", "5", Some("p")),
            booked("2026-06-04", "12", Some("p")),
            booked("2026-06-05", "3", None),
        ];
        let quantities = HashMap::from([("p".to_owned(), installed)]);
        let (rows, totals, weeks) = computed(&[position], &bookings, &quantities, &period).unwrap();
        assert_eq!((rows.len(), weeks.len()), (2, 2));
        let row = &rows[0];
        assert_eq!((row.productivity_factor.as_deref(), row.light), (Some("1.200"), "red"));
        assert_eq!((row.status, row.forecast_basis), ("under_productive", "to_date_rate"));
        assert_eq!(row.forecast_hours_to_complete.as_deref(), Some("39.67"));
        assert_eq!((totals.labour_hours.as_str(), totals.spent_hours_with_norm.as_str()), ("15.00", "12.00"));
        assert_eq!((rows[1].light, rows[1].cost_code.as_str()), ("grey", "X"));
        assert_eq!(rows[1].crews[0].share_pct, "100.00");
    }

    #[test]
    fn norms_by_kind() {
        let kinds = HashMap::from([("lohn".to_owned(), "labor".to_owned())]);
        let resources =
            serde_json::json!([{"type": " Lohn ", "quantity": 0.25}, {"type": "", "kind": "lohn", "quantity": "1"}, 3]);
        let found = norm(resources.as_array().unwrap(), &kinds, "labor").unwrap().unwrap();
        assert_eq!(found.to_string(), "1.25");
        assert!(norm(resources.as_array().unwrap(), &kinds, "machinery").unwrap().is_none());
    }
}
