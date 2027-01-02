//! Equipment rate catalogues: the month, hour and day rate of every machine follows from the inputs
//! of the calculation, in exact decimals. Importing a catalogue stays with Python.

use std::collections::HashMap;

use oe_core::{
    Ctx, Outcome, PageQuery, Principal, Reply, Stop, ask, moment,
    num::Num,
    stored::{Id, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use sqlx::FromRow;

const NOT_THERE: Stop = Stop::Forward("no such record, which Python says");

pub(crate) fn number(text: Option<&str>) -> Result<Option<Num>, Stop> {
    match text {
        None => Ok(None),
        Some(text) => Ok(Some(Num::read(text)?.ok_or(Stop::Forward("a number that is not finite"))?)),
    }
}

fn required(text: &str) -> Result<Num, Stop> {
    number(Some(text))?.ok_or(NOT_THERE)
}

#[derive(Serialize, FromRow)]
struct Catalogue {
    id: Id,
    family_id: Id,
    name: String,
    source_label: String,
    licence_note: String,
    currency: String,
    valid_from: String,
    interest_convention: String,
    is_synthetic: bool,
    working_days_per_month: Option<String>,
    standby_factor: Option<String>,
    breakdown_factor: Option<String>,
    tolerance_pct: Option<String>,
    #[sqlx(skip)]
    superseded: bool,
    #[sqlx(skip)]
    superseded_on: Option<String>,
    machines: i64,
    used_by_assets: i64,
    created_at: String,
    updated_at: String,
}

const CATALOGUES: &str = concat!(
    "SELECT c.id, c.family_id, c.name, c.source_label, c.licence_note, c.currency, c.valid_from, ",
    "c.interest_convention, c.is_synthetic, c.working_days_per_month::text AS working_days_per_month, ",
    "c.standby_factor::text AS standby_factor, c.breakdown_factor::text AS breakdown_factor, ",
    "c.tolerance_pct::text AS tolerance_pct, ",
    "(SELECT count(*) FROM oe_equipment_rate_item i WHERE i.catalogue_id = c.id) AS machines, ",
    "(SELECT count(e.id) FROM oe_equipment_rate_item i JOIN oe_equipment_equipment e ON e.rate_item_id = i.id ",
    "WHERE i.catalogue_id = c.id) AS used_by_assets, ",
    moment!("c.created_at"),
    " AS created_at, ",
    moment!("c.updated_at"),
    " AS updated_at FROM oe_equipment_rate_catalogue c ORDER BY c.valid_from DESC, c.created_at DESC"
);

/// Every catalogue, newest edition first, each told whether a later edition of its family exists.
async fn catalogues(ctx: &Ctx) -> Result<Vec<Catalogue>, Stop> {
    let mut rows: Vec<Catalogue> = sqlx::query_as(CATALOGUES).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut editions: HashMap<String, Vec<String>> = HashMap::new();
    for row in &rows {
        editions.entry(row.family_id.0.clone()).or_default().push(row.valid_from.clone());
    }
    for row in &mut rows {
        let newer = editions.get(&row.family_id.0).into_iter().flatten().filter(|from| **from > row.valid_from).min();
        row.superseded = newer.is_some();
        row.superseded_on = newer.cloned();
    }
    Ok(rows)
}

#[derive(Serialize)]
struct Listed<T> {
    items: Vec<T>,
    total: usize,
    offset: i64,
    limit: i64,
}

pub(crate) fn page(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 200, 500)
}

/// The page of a list that is read whole.
fn cut<T>(rows: Vec<T>, page: &PageQuery) -> Listed<T> {
    let total = rows.len();
    let skip = usize::try_from(page.offset).unwrap_or(usize::MAX);
    let take = usize::try_from(page.limit).unwrap_or(0);
    Listed { items: rows.into_iter().skip(skip).take(take).collect(), total, offset: page.offset, limit: page.limit }
}

pub(crate) async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let page = page(&ctx)?;
    Reply::json(&cut(catalogues(&ctx).await?, &page))
}

#[derive(Serialize, FromRow)]
struct Profile {
    name: String,
    layout_key: String,
    mapping: Stored<serde_json::Map<String, serde_json::Value>>,
    decimal_comma: bool,
    percent_fields: Stored<Vec<String>>,
    id: Id,
}

pub(crate) async fn profiles(ctx: Ctx, _: Principal) -> Outcome {
    let page = page(&ctx)?;
    let rows: Vec<Profile> = sqlx::query_as(concat!(
        "SELECT name, layout_key, mapping::text AS mapping, decimal_comma, percent_fields::text AS percent_fields, ",
        "id FROM oe_equipment_rate_profile ORDER BY name"
    ))
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    // The schema strips every text on the way out, so only stripped ones can be passed on as stored.
    let bare = |text: &str| py_strip(text) == text;
    let clean = |row: &Profile| {
        bare(&row.name)
            && bare(&row.layout_key)
            && row.percent_fields.0.iter().all(|field| bare(field))
            && row.mapping.0.iter().all(|(key, value)| bare(key) && value.as_str().is_some_and(bare))
    };
    if !rows.iter().all(clean) {
        return Err(Stop::Forward("a stored text Python strips or refuses"));
    }
    Reply::json(&cut(rows, &page))
}

/// The inputs of one machine, as stored.
#[derive(FromRow)]
pub(crate) struct Inputs {
    pub(crate) id: Id,
    pub(crate) catalogue_id: Id,
    pub(crate) code: String,
    pub(crate) name: String,
    pub(crate) category: String,
    pub(crate) size_key: String,
    pub(crate) value: String,
    pub(crate) residual: String,
    pub(crate) life_years: String,
    pub(crate) months_per_year: String,
    pub(crate) interest: String,
    pub(crate) repair: String,
    pub(crate) hours_per_month: Option<String>,
    pub(crate) override_monthly_rate: Option<String>,
    pub(crate) operating_cost_per_hour: Option<String>,
    pub(crate) assets: i64,
}

macro_rules! items {
    ($rest:literal) => {
        concat!(
            "SELECT i.id, i.catalogue_id, i.code, i.name, i.category, i.size_key, i.value::text AS value, ",
            "i.residual::text AS residual, i.life_years::text AS life_years, ",
            "i.months_per_year::text AS months_per_year, i.interest::text AS interest, i.repair::text AS repair, ",
            "i.hours_per_month::text AS hours_per_month, ",
            "i.override_monthly_rate::text AS override_monthly_rate, ",
            "i.operating_cost_per_hour::text AS operating_cost_per_hour, ",
            "(SELECT count(*) FROM oe_equipment_equipment e WHERE e.rate_item_id = i.id) AS assets ",
            "FROM oe_equipment_rate_item i ",
            $rest
        )
    };
}

pub(crate) use items;

#[derive(Serialize, Default)]
pub(crate) struct Rates {
    pub(crate) depreciation: Option<Num>,
    pub(crate) interest: Option<Num>,
    pub(crate) repair: Option<Num>,
    pub(crate) monthly: Option<Num>,
    pub(crate) hourly: Option<Num>,
    pub(crate) daily: Option<Num>,
    pub(crate) manual: bool,
}

/// `money(amount / by)` when there is something to divide by.
fn per(amount: Num, by: Option<Num>) -> Result<Option<Num>, Stop> {
    by.filter(|by| by.is_positive()).map(|by| amount.over(by)?.round(2)).transpose()
}

/// Month, hour and day rate of one machine; empty when the inputs cannot be used.
pub(crate) fn breakdown(item: &Inputs, convention: &str, working_days: Option<Num>) -> Result<Rates, Stop> {
    let hours = number(item.hours_per_month.as_deref())?;
    if let Some(manual) = number(item.override_monthly_rate.as_deref())? {
        return Ok(Rates {
            monthly: Some(manual.round(2)?),
            hourly: per(manual, hours)?,
            daily: per(manual, working_days)?,
            manual: true,
            ..Rates::default()
        });
    }
    let (p, rv) = (required(&item.value)?, required(&item.residual)?);
    let (n, v) = (required(&item.life_years)?, required(&item.months_per_year)?);
    let (i, r) = (required(&item.interest)?, required(&item.repair)?);
    let twelve = Num::new(12, 0);
    if !n.is_positive() || v.compare(Num::ONE)?.is_lt() || v.compare(twelve)?.is_gt() {
        return Ok(Rates::default());
    }
    let two = Num::new(2, 0);
    let base = match convention {
        "average_annual_investment" => p.minus(rv)?.times(n.plus(Num::ONE)?)?.over(two.times(n)?)?.plus(rv)?,
        "average_value" => p.plus(rv)?.over(two)?,
        _ => return Ok(Rates::default()),
    };
    let depreciation = p.minus(rv)?.over(n.times(v)?)?;
    let interest = base.times(i)?.over(v)?;
    let repair = p.times(r)?.over(n.times(v)?)?;
    let month = depreciation.plus(interest)?.plus(repair)?;
    Ok(Rates {
        depreciation: Some(depreciation),
        interest: Some(interest),
        repair: Some(repair),
        monthly: Some(month.round(2)?),
        hourly: per(month, hours)?,
        daily: per(month, working_days)?,
        manual: false,
    })
}

#[derive(Serialize)]
pub(crate) struct Item {
    id: Id,
    catalogue_id: Id,
    code: String,
    name: String,
    category: String,
    size_key: String,
    value: String,
    residual: String,
    life_years: String,
    months_per_year: String,
    interest: String,
    repair: String,
    hours_per_month: Option<String>,
    override_monthly_rate: Option<String>,
    operating_cost_per_hour: Option<String>,
    is_synthetic: bool,
    assets: i64,
    rates: Rates,
}

#[derive(Serialize)]
struct Detail {
    #[serde(flatten)]
    head: Catalogue,
    items: Vec<Item>,
}

pub(crate) async fn detail(ctx: Ctx, _: Principal) -> Outcome {
    let id = ctx.id("catalogue_id")?;
    let head = catalogues(&ctx).await?.into_iter().find(|row| row.id.0 == id).ok_or(NOT_THERE)?;
    let working_days = number(head.working_days_per_month.as_deref())?;
    let rows: Vec<Inputs> = sqlx::query_as(items!("WHERE i.catalogue_id = $1 ORDER BY i.code"))
        .bind(id)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut items = Vec::with_capacity(rows.len());
    for row in rows {
        let rates = breakdown(&row, &head.interest_convention, working_days)?;
        items.push(Item::of(row, head.is_synthetic, rates));
    }
    Reply::json(&Detail { head, items })
}

impl Item {
    pub(crate) fn of(row: Inputs, is_synthetic: bool, rates: Rates) -> Self {
        Self {
            id: row.id,
            catalogue_id: row.catalogue_id,
            code: row.code,
            name: row.name,
            category: row.category,
            size_key: row.size_key,
            value: row.value,
            residual: row.residual,
            life_years: row.life_years,
            months_per_year: row.months_per_year,
            interest: row.interest,
            repair: row.repair,
            hours_per_month: row.hours_per_month,
            override_monthly_rate: row.override_monthly_rate,
            operating_cost_per_hour: row.operating_cost_per_hour,
            is_synthetic,
            assets: row.assets,
            rates,
        }
    }
}

#[derive(Serialize)]
pub(crate) struct Defaults<'a> {
    equipment_id: &'a str,
    pub(crate) item_id: Option<Id>,
    pub(crate) catalogue_name: Option<String>,
    currency: String,
    pub(crate) hourly_rate: Option<Num>,
    daily_rate: Option<Num>,
    monthly_rate: Option<Num>,
    synthetic: bool,
    tolerance_pct: Option<String>,
}

/// What a rental of this machine would be billed at, from the rate it is linked to.
pub(crate) async fn rental_defaults(ctx: Ctx, _: Principal) -> Outcome {
    let equipment = ask::required(ask::id(&ctx, "equipment_id")?)?;
    Reply::json(&defaults(&ctx, equipment).await?)
}

pub(crate) async fn defaults<'a>(ctx: &Ctx, equipment: &'a str) -> Result<Defaults<'a>, Stop> {
    let machine: Option<(Option<String>, Option<String>)> =
        sqlx::query_as("SELECT currency, rate_item_id FROM oe_equipment_equipment WHERE id = $1")
            .bind(equipment)
            .fetch_optional(&ctx.pool)
            .await?;
    let (currency, rate_item) = machine.ok_or(NOT_THERE)?;
    let mut out = Defaults {
        equipment_id: equipment,
        item_id: None,
        catalogue_name: None,
        currency: currency.unwrap_or_default(),
        hourly_rate: None,
        daily_rate: None,
        monthly_rate: None,
        synthetic: false,
        tolerance_pct: None,
    };
    let Some(rate_item) = rate_item else { return Ok(out) };
    let item: Option<Inputs> =
        sqlx::query_as(items!("WHERE i.id = $1")).bind(&rate_item).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let Some(item) = item else { return Ok(out) };
    let head = catalogues(ctx).await?.into_iter().find(|row| row.id.0 == item.catalogue_id.0).ok_or(NOT_THERE)?;
    let rates = breakdown(&item, &head.interest_convention, number(head.working_days_per_month.as_deref())?)?;
    out.item_id = Some(item.id);
    out.catalogue_name = Some(head.name);
    if !head.currency.is_empty() {
        out.currency = head.currency;
    }
    (out.hourly_rate, out.daily_rate, out.monthly_rate) = (rates.hourly, rates.daily, rates.monthly);
    out.synthetic = head.is_synthetic;
    out.tolerance_pct = head.tolerance_pct;
    Ok(out)
}
