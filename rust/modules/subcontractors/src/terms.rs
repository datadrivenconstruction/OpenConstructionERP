//! What a subcontract deducts, what it has billed per work package, and the favourite firms.

use oe_core::{
    Ctx, Money, Outcome, Principal, Reply, Stop, ask, moment,
    num::Num,
    stored::{Id, failed},
};
use serde::Serialize;
use sqlx::FromRow;

use crate::of_agreement;

#[derive(FromRow)]
struct Agreement {
    subcontractor_id: Id,
    project_id: Id,
    contract_id: Option<Id>,
    total_value: Money,
    currency: String,
    /// Whether a pay application is in a currency other than that of the agreement.
    foreign: bool,
}

async fn agreement(ctx: &Ctx, user: &Principal) -> Result<(String, Agreement), Stop> {
    let id = ctx.id("agreement_id")?;
    of_agreement(ctx, user, id).await?;
    let row: Option<Agreement> = sqlx::query_as(
        "SELECT a.subcontractor_id, a.project_id, a.contract_id, \
                COALESCE(NULLIF(a.total_value, 0), 0) AS total_value, a.currency, \
                EXISTS (SELECT 1 FROM oe_subcontractors_payment_application p WHERE p.agreement_id = a.id \
                         AND p.currency <> '' AND p.currency <> a.currency) AS \"foreign\" \
           FROM oe_subcontractors_agreement a WHERE a.id = $1",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    Ok((id.to_owned(), row.ok_or(Stop::Forward("no such agreement"))?))
}

#[derive(Serialize, FromRow)]
struct Levy {
    catalogue_id: Option<Id>,
    code: String,
    name: String,
    basis: String,
    rate_percent: Option<Money>,
    fixed_amount: Option<Money>,
    applies_at: String,
    levy_base: String,
    id: Id,
    sort_order: i32,
}

#[derive(Default, Serialize, FromRow)]
struct Terms {
    id: Option<Id>,
    agreement_id: Option<Id>,
    contract_id: Option<Id>,
    retention_cap_percent: Option<Money>,
    payment_discount_percent: Option<Money>,
    payment_discount_days: Option<i32>,
    payment_discount_agreed: bool,
    source: String,
    #[sqlx(skip)]
    levies: Vec<Levy>,
    #[sqlx(skip)]
    is_default: bool,
}

/// The terms filed under the agreement, else those filed under the contract it is linked to.
pub async fn get_agreement_terms(ctx: Ctx, user: Principal) -> Outcome {
    let (id, agreement) = agreement(&ctx, &user).await?;
    let found: Option<Terms> = sqlx::query_as(
        "SELECT t.id, t.agreement_id, t.contract_id, t.retention_cap_percent, t.payment_discount_percent, \
                t.payment_discount_days, t.payment_discount_agreed, t.source \
           FROM oe_subcontractors_subcontract_terms t WHERE t.agreement_id = $1 OR t.contract_id = $2 \
          ORDER BY t.agreement_id IS NOT DISTINCT FROM $1 DESC, t.id LIMIT 1",
    )
    .bind(&id)
    .bind(agreement.contract_id.as_ref().map(|contract| contract.0.as_str()))
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let Some(mut terms) = found else {
        return Reply::json(&Terms {
            agreement_id: Some(Id(id)),
            contract_id: agreement.contract_id,
            source: "manual".into(),
            is_default: true,
            ..Terms::default()
        });
    };
    terms.levies = sqlx::query_as(
        "SELECT t.catalogue_id, t.code, t.name, t.basis, t.rate_percent, t.fixed_amount, t.applies_at, \
                t.levy_base, t.id, t.sort_order \
           FROM oe_subcontractors_subcontract_levy t WHERE t.terms_id = $1 ORDER BY t.sort_order, t.id",
    )
    .bind(terms.id.as_ref().map(|terms| terms.0.as_str()))
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&terms)
}

#[derive(Serialize, FromRow)]
struct Favourite {
    subcontractor_id: Id,
    trade: String,
}

#[derive(Serialize)]
struct Favourites {
    items: Vec<Favourite>,
    total: usize,
    offset: i64,
    limit: usize,
}

pub async fn list_favourites(ctx: Ctx, _: Principal) -> Outcome {
    let trade = ask::text(&ctx, "trade", 0, 120)?.filter(|trade| !trade.is_empty());
    let items: Vec<Favourite> = sqlx::query_as(
        "SELECT t.subcontractor_id, t.trade FROM oe_subcontractors_favourite t \
          WHERE $1::text IS NULL OR t.trade = $1 ORDER BY t.trade, t.id",
    )
    .bind(trade)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total = items.len();
    Reply::json(&Favourites { items, total, offset: 0, limit: total.max(1) })
}

#[derive(Serialize, FromRow)]
struct Package {
    work_package_id: Id,
    name: String,
    planned_value: Money,
    completion_percent: Money,
    claimed_to_date: Money,
    certified_to_date: Money,
    approved_to_date: Money,
    remaining: Money,
    status: String,
}

#[derive(Serialize, FromRow)]
struct Totals {
    planned_value: Money,
    claimed_to_date: Money,
    certified_to_date: Money,
    approved_to_date: Money,
    remaining: Money,
}

#[derive(Serialize)]
struct Summary {
    agreement_id: String,
    subcontractor_id: Id,
    project_id: Id,
    total_value: Money,
    currency: String,
    rows: Vec<Package>,
    totals: Totals,
}

/// One row per work package. A zero amount adds no decimal places, as in Python, so it is left out
/// of the sum.
macro_rules! packages {
    () => {
        "WITH billed AS ( \
           SELECT l.work_package_id, sum(NULLIF(l.claimed_amount, 0)) AS claimed, \
                  sum(NULLIF(l.certified_amount, 0)) AS certified, sum(NULLIF(l.approved_amount, 0)) AS approved \
             FROM oe_subcontractors_payment_application_line l \
             JOIN oe_subcontractors_payment_application p ON p.id = l.payment_application_id \
            WHERE p.agreement_id = $1 GROUP BY l.work_package_id), \
         packages AS ( \
           SELECT w.id AS work_package_id, w.name, COALESCE(NULLIF(w.planned_value, 0), 0) AS planned_value, \
                  COALESCE(NULLIF(w.completion_percent, 0), 0) AS completion_percent, \
                  COALESCE(b.claimed, 0) AS claimed_to_date, COALESCE(b.certified, 0) AS certified_to_date, \
                  COALESCE(b.approved, 0) AS approved_to_date, w.status, w.created_at \
             FROM oe_subcontractors_work_package w LEFT JOIN billed b ON b.work_package_id = w.id \
            WHERE w.agreement_id = $1), \
         summed AS ( \
           SELECT p.*, CASE WHEN p.planned_value < p.approved_to_date THEN 0 \
                            ELSE p.planned_value - p.approved_to_date END AS remaining FROM packages p) "
    };
}

pub async fn get_sov_summary(ctx: Ctx, user: Principal) -> Outcome {
    let (id, agreement) = agreement(&ctx, &user).await?;
    if agreement.foreign {
        return Err(Stop::Forward("amounts in another currency"));
    }
    let rows: Vec<Package> = sqlx::query_as(concat!(
        packages!(),
        "SELECT work_package_id, name, planned_value, completion_percent, claimed_to_date, certified_to_date, \
                approved_to_date, remaining, status FROM summed ORDER BY created_at, work_package_id"
    ))
    .bind(&id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let totals: Totals = sqlx::query_as(concat!(
        packages!(),
        "SELECT COALESCE(sum(planned_value), 0) AS planned_value, \
                COALESCE(sum(claimed_to_date), 0) AS claimed_to_date, \
                COALESCE(sum(certified_to_date), 0) AS certified_to_date, \
                COALESCE(sum(approved_to_date), 0) AS approved_to_date, \
                COALESCE(sum(remaining), 0) AS remaining FROM summed"
    ))
    .bind(&id)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Summary {
        agreement_id: id,
        subcontractor_id: agreement.subcontractor_id,
        project_id: agreement.project_id,
        total_value: agreement.total_value,
        currency: agreement.currency,
        rows,
        totals,
    })
}

#[derive(FromRow)]
struct Located {
    subcontractor_id: Id,
    lat: Option<String>,
    lon: Option<String>,
    source: Option<String>,
    precision: Option<String>,
    located_at: Option<String>,
}

const LOCATION: &str = concat!(
    "SELECT s.id AS subcontractor_id, l.lat::text AS lat, l.lon::text AS lon, l.source, l.precision, ",
    moment!("l.located_at"),
    " AS located_at FROM oe_subcontractors_subcontractor s \
       LEFT JOIN oe_subcontractors_firm_location l ON l.subcontractor_id = s.id WHERE s.id = $1"
);

#[derive(Serialize)]
struct FirmLocation {
    subcontractor_id: Id,
    has_coordinates: bool,
    lat: Option<Num>,
    lon: Option<Num>,
    source: Option<String>,
    precision: Option<String>,
    located_at: Option<String>,
    reason: Option<&'static str>,
}

/// A coordinate as `str()` of its `Decimal` writes it, a zero included.
fn coordinate(text: Option<String>) -> Result<Option<Num>, Stop> {
    let Some(text) = text else { return Ok(None) };
    Num::read(&text)?.map(Some).ok_or(Stop::Forward("a coordinate Python reads its own way"))
}

/// Where the firm is, or that it was not located.
pub(crate) async fn firm_location(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<Located> =
        sqlx::query_as(LOCATION).bind(ctx.id("sub_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such firm, which Python says"))?;
    let found = row.lat.is_some();
    Reply::json(&FirmLocation {
        subcontractor_id: row.subcontractor_id,
        has_coordinates: found,
        lat: coordinate(row.lat)?,
        lon: coordinate(row.lon)?,
        source: row.source,
        precision: row.precision,
        located_at: row.located_at,
        reason: (!found).then_some("not_located"),
    })
}
