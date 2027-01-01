//! One change of the client's, the subcontract variations under it and the margin between them.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    num::{Num, Plain},
    stored::Id,
};
use serde::Serialize;
use sqlx::{FromRow, PgExecutor};

use crate::{
    of_project,
    records::{Change, change},
};

const REFUSED: Stop = Stop::Forward("Python words this refusal");
/// The owner change statuses that count as agreed, of a change order and of a variation order.
const APPROVED_CO: [&str; 2] = ["approved", "executed"];
const APPROVED_VO: [&str; 9] =
    ["approved", "converted_to_vo", "issued", "in_progress", "completed", "agreed", "granted", "signed", "billed"];

#[derive(FromRow)]
struct Owner {
    project_id: String,
    value: String,
    code: String,
    title: String,
    status: String,
    currency: String,
    days: Option<i32>,
}

const OF_VARIATION: &str = "SELECT project_id, \
     CASE WHEN COALESCE(final_cost_impact, 0) = 0 THEN '0' ELSE final_cost_impact::text END AS value, \
     COALESCE(code, '') AS code, COALESCE(title, '') AS title, COALESCE(status, '') AS status, \
     COALESCE(currency, '') AS currency, COALESCE(final_schedule_days, 0) AS days \
     FROM oe_variations_order WHERE id = $1";
const OF_CHANGE_ORDER: &str = "SELECT project_id, \
     CASE WHEN COALESCE(approved_amount, cost_impact, 0) = 0 THEN '0' \
     ELSE COALESCE(approved_amount, cost_impact)::text END AS value, \
     COALESCE(code, '') AS code, COALESCE(title, '') AS title, COALESCE(status, '') AS status, \
     COALESCE(currency, '') AS currency, COALESCE(approved_time_days, time_impact_days) AS days \
     FROM oe_changeorders_order WHERE id = $1";

/// What a subcontract change under it needs to know of a change of the client's.
pub(crate) struct Standing {
    pub value: Num,
    pub status: String,
    pub approved: bool,
    pub days: Option<i32>,
}

/// `None` for one that is not on file, as for a kind Python does not know.
pub(crate) async fn standing(db: impl PgExecutor<'_>, kind: &str, id: &str) -> Result<Option<Standing>, Stop> {
    let Some((sql, approved)) = of_kind(kind) else { return Ok(None) };
    let owner: Option<Owner> = sqlx::query_as(sql).bind(id).fetch_optional(db).await?;
    let Some(owner) = owner else { return Ok(None) };
    let value = Num::read(&owner.value)?.ok_or(Stop::Forward("a value that is no number"))?;
    let approved = approved.contains(&owner.status.to_lowercase().as_str());
    Ok(Some(Standing { value, status: owner.status, approved, days: owner.days }))
}

fn of_kind(kind: &str) -> Option<(&'static str, &'static [&'static str])> {
    match kind {
        "variation_order" => Some((OF_VARIATION, &APPROVED_VO)),
        "change_order" => Some((OF_CHANGE_ORDER, &APPROVED_CO)),
        _ => None,
    }
}

#[derive(FromRow)]
struct Totals {
    approved: String,
    pending: String,
    total: String,
    margin: String,
    retained: String,
    leakage: String,
    days: i64,
}

/// The sums in `numeric`, which keeps the scale `Decimal` keeps.
const TOTALS: &str = "WITH c AS (SELECT * FROM oe_subcontractors_change \
       WHERE owner_change_type = $1 AND owner_change_id = $2), \
     s AS (SELECT COALESCE(sum(amount) FILTER (WHERE status = 'approved'), 0) AS approved, \
       COALESCE(sum(amount) FILTER (WHERE status IN ('draft', 'submitted')), 0) AS pending, \
       round(COALESCE(sum(owner_amount * COALESCE(markup_pct, 0) * 0.01) \
         FILTER (WHERE status = 'approved' AND back_to_back AND owner_amount IS NOT NULL), 0), 2) AS retained, \
       COALESCE(sum(time_impact_days) FILTER (WHERE status IN ('draft', 'submitted', 'approved')), 0) AS days FROM c) \
     SELECT approved::text AS approved, pending::text AS pending, (approved + pending)::text AS total, \
       ($3::text::numeric - (approved + pending))::text AS margin, retained::text AS retained, \
       ($3::text::numeric - approved - retained)::text AS leakage, days::bigint AS days FROM s";

#[derive(Serialize)]
struct Chain {
    owner_change_type: String,
    owner_change_id: Id,
    owner_code: String,
    owner_title: String,
    owner_status: String,
    owner_approved: bool,
    currency: String,
    owner_value: String,
    sub_cost_approved: String,
    sub_cost_pending: String,
    sub_cost_total: String,
    margin: String,
    margin_percent: Option<String>,
    approved_sub_total: String,
    markup_retained: String,
    leakage: String,
    days_owner: Option<i32>,
    days_sub_total: i64,
    changes: Vec<Change>,
}

pub(crate) async fn owner_change_chain(ctx: Ctx, user: Principal) -> Outcome {
    let kind = ctx.word("owner_change_type")?;
    let of = ctx.id("owner_change_id")?;
    let (sql, approved) = of_kind(kind).ok_or(REFUSED)?;
    let owner: Option<Owner> = sqlx::query_as(sql).bind(of).fetch_optional(&ctx.pool).await?;
    let owner = owner.ok_or(REFUSED)?;
    of_project(&ctx, &user, &owner.project_id).await?;
    let sums: Totals = sqlx::query_as(TOTALS).bind(kind).bind(of).bind(&owner.value).fetch_one(&ctx.pool).await?;
    let changes: Vec<Change> = sqlx::query_as(concat!(
        "SELECT ",
        change!(),
        "FROM oe_subcontractors_change t WHERE t.owner_change_type = $1 AND t.owner_change_id = $2 \
         ORDER BY t.created_at, t.id"
    ))
    .bind(kind)
    .bind(of)
    .fetch_all(&ctx.pool)
    .await?;
    let read = |text: &str| Num::read(text)?.ok_or(Stop::Forward("a value that is no number"));
    let value = read(&owner.value)?;
    let percent = if value.is_zero() {
        None
    } else {
        Some(Plain(read(&sums.margin)?.over(value)?.times(Num::HUNDRED)?.round_even(2)?).to_string())
    };
    Reply::json(&Chain {
        owner_change_type: kind.to_owned(),
        owner_change_id: Id(of.to_owned()),
        owner_code: owner.code,
        owner_title: owner.title,
        owner_approved: approved.contains(&owner.status.to_lowercase().as_str()),
        owner_status: owner.status,
        currency: owner.currency,
        owner_value: owner.value,
        sub_cost_approved: sums.approved.clone(),
        sub_cost_pending: sums.pending,
        sub_cost_total: sums.total,
        margin: sums.margin,
        margin_percent: percent,
        approved_sub_total: sums.approved,
        markup_retained: sums.retained,
        leakage: sums.leakage,
        days_owner: owner.days,
        days_sub_total: sums.days,
        changes,
    })
}
