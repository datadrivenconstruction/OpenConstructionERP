//! The two summaries of a contract: what its milestones are worth and what was claimed in time.

use oe_core::{Ctx, Money, Outcome, Principal, Reply, Stop, stored::failed};
use rust_decimal::{Decimal, RoundingStrategy};
use serde::Serialize;

use crate::{MILESTONES, MISSING, all, may_open, records::Milestone};

/// The stated value, else the share of the contract sum to four decimals (half to even, as Python).
pub(crate) fn value(stated: Option<Decimal>, percent: Option<Decimal>, contract: Decimal) -> Option<Decimal> {
    if let Some(stated) = stated {
        // Python reads a stored zero as the whole number 0.
        return Some(if stated.is_zero() { Decimal::ZERO } else { stated });
    }
    let Some(percent) = percent else { return Some(Decimal::ZERO) };
    let product = contract.checked_mul(percent)?.checked_div(Decimal::ONE_HUNDRED)?;
    let mut worth = product.round_dp_with_strategy(4, RoundingStrategy::MidpointNearestEven);
    worth.rescale(4);
    let negative = !contract.is_zero() && !percent.is_zero() && product.is_sign_negative();
    worth.set_sign_negative(negative);
    Some(worth)
}

/// The sum with the decimals of the longer side.
pub(crate) fn add(total: Decimal, more: Decimal) -> Option<Decimal> {
    let mut sum = total.checked_add(more)?;
    sum.rescale(total.scale().max(more.scale()));
    if sum.is_zero() {
        sum.set_sign_positive(true);
    }
    Some(sum)
}

#[derive(Serialize)]
struct Item<'a> {
    id: &'a str,
    code: &'a str,
    name: &'a str,
    planned_date: Option<&'a str>,
    trigger: &'a str,
    status: &'a str,
    value: Money,
}

#[derive(Serialize)]
struct Planned<'a> {
    contract_id: &'a str,
    currency: String,
    count: usize,
    scheduled_value: Money,
    milestones: Vec<Item<'a>>,
}

pub(crate) async fn answer(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("contract_id")?;
    may_open(&ctx, &user, id).await?;
    let (total_value, currency): (Money, String) =
        sqlx::query_as("SELECT total_value, currency FROM oe_contracts_contract WHERE id = $1")
            .bind(id)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?
            .ok_or(MISSING)?;
    let contract = if total_value.0.is_zero() { Decimal::ZERO } else { total_value.0 };
    let rows: Vec<Milestone> = all(&ctx, MILESTONES, id).await?;
    let mut total = Decimal::ZERO;
    let mut items = Vec::with_capacity(rows.len());
    for row in &rows {
        let worth = value(row.value.map(|m| m.0), row.percent_of_contract.map(|m| m.0), contract);
        let worth = worth.ok_or(Stop::Forward("an amount beyond what can be kept exactly"))?;
        total = add(total, worth).ok_or(Stop::Forward("an amount beyond what can be kept exactly"))?;
        items.push(Item {
            id: row.id(),
            code: &row.code,
            name: &row.name,
            planned_date: row.planned_date.as_deref(),
            trigger: &row.trigger,
            status: &row.status,
            value: Money(worth),
        });
    }
    Reply::json(&Planned {
        contract_id: id,
        currency,
        count: items.len(),
        scheduled_value: Money(total),
        milestones: items,
    })
}

#[derive(Serialize, sqlx::FromRow)]
struct Claimed {
    claims_count: i64,
    pending_count: i64,
    decided_count: i64,
    total_days_claimed: i64,
    total_days_granted: i64,
    latest_revised_completion_date: Option<String>,
}

#[derive(Serialize)]
struct Extensions<'a> {
    contract_id: &'a str,
    #[serde(flatten)]
    claimed: Claimed,
}

/// Counted in the database, where Python loads every claim. The latest date is the last text by code point.
const CLAIMED: &str = "\
    SELECT count(*) AS claims_count, \
           count(*) FILTER (WHERE status IN ('draft', 'submitted', 'under_review')) AS pending_count, \
           count(*) FILTER (WHERE status IN ('granted', 'partially_granted', 'rejected')) AS decided_count, \
           COALESCE(sum(days_claimed), 0)::bigint AS total_days_claimed, \
           COALESCE(sum(days_granted) FILTER (WHERE status IN ('granted', 'partially_granted')), 0)::bigint \
             AS total_days_granted, \
           max(NULLIF(revised_completion_date, '') COLLATE \"C\") AS latest_revised_completion_date \
      FROM oe_contracts_eot_claim WHERE contract_id = $1";

pub(crate) async fn extensions(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("contract_id")?;
    may_open(&ctx, &user, id).await?;
    let claimed: Claimed = sqlx::query_as(CLAIMED).bind(id).fetch_one(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Extensions { contract_id: id, claimed })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn worth_of_a_milestone() {
        let number = |text: &str| text.parse::<Decimal>().unwrap();
        let worth = |stated: Option<&str>, percent: Option<&str>, contract: &str| {
            Money(value(stated.map(number), percent.map(number), number(contract)).unwrap()).to_string()
        };
        assert_eq!(worth(Some("100.0000"), Some("5.0000"), "1"), "100.0000");
        assert_eq!(worth(Some("0.0000"), None, "1"), "0");
        assert_eq!(worth(None, None, "1"), "0");
        assert_eq!(worth(None, Some("10.0000"), "0.0005"), "0.0000");
        assert_eq!(worth(None, Some("30.0000"), "0.0005"), "0.0002");
        assert_eq!(worth(None, Some("10.0000"), "-0.0001"), "-0.0000");
        assert_eq!(worth(None, Some("12.5000"), "1000000.0000"), "125000.0000");
    }
}
