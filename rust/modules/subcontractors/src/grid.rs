//! Claimed, assessed and certified quantity and amount of each line of a pay application.
//!
//! A grid on which a valuation rule would fire is left to Python, which words the finding.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    num::{Num, Plain},
    stored::Id,
    text::py_strip,
};
use serde::Serialize;
use serde_json::json;
use sqlx::FromRow;

use crate::of_payment;

const REFUSED: Stop = Stop::Forward("Python words this refusal");

#[derive(FromRow)]
struct Head {
    application_number: String,
    status: String,
    currency: String,
    note_kind: Option<String>,
    note: String,
}

const HEAD: &str = "SELECT COALESCE(application_number, '') AS application_number, status, \
     COALESCE(currency, '') AS currency, json_typeof(metadata::json -> 'valuation_note') AS note_kind, \
     COALESCE(metadata ->> 'valuation_note', '') AS note \
     FROM oe_subcontractors_payment_application WHERE id = $1";

#[derive(FromRow)]
struct Row {
    id: Id,
    label: String,
    claimed_qty: String,
    assessed_qty: String,
    certified_qty: String,
    claimed_amount: String,
    certified_amount: String,
    prior_claimed: Option<String>,
    cumulative: String,
    cumulative_certified: String,
}

/// The earlier applications are those of the agreement that were made before and not rejected. The sums
/// are taken in `numeric`, which keeps the scale `Decimal` keeps.
const LINES: &str = "WITH app AS (SELECT * FROM oe_subcontractors_payment_application WHERE id = $1), \
     earlier AS (SELECT l.work_package_id, sum(l.claimed_qty) AS claimed, sum(l.certified_qty) AS certified \
       FROM oe_subcontractors_payment_application_line l \
       JOIN oe_subcontractors_payment_application p ON p.id = l.payment_application_id, app \
       WHERE p.agreement_id = app.agreement_id AND p.id <> app.id AND p.status <> 'rejected' \
       AND p.created_at < app.created_at GROUP BY l.work_package_id) \
     SELECT l.id, COALESCE(NULLIF(w.name, ''), l.work_package_id, 'None') AS label, \
       l.claimed_qty::text AS claimed_qty, l.assessed_qty::text AS assessed_qty, \
       l.certified_qty::text AS certified_qty, l.claimed_amount::text AS claimed_amount, \
       l.certified_amount::text AS certified_amount, e.claimed::text AS prior_claimed, \
       (COALESCE(e.claimed, 0) + l.claimed_qty)::text AS cumulative, \
       (COALESCE(e.certified, 0) + l.certified_qty)::text AS cumulative_certified \
     FROM app JOIN oe_subcontractors_payment_application_line l ON l.payment_application_id = app.id \
     LEFT JOIN oe_subcontractors_work_package w ON w.id = l.work_package_id AND w.agreement_id = app.agreement_id \
     LEFT JOIN earlier e ON e.work_package_id IS NOT DISTINCT FROM l.work_package_id";

#[derive(Serialize)]
struct Figure {
    value: Option<String>,
    source: &'static str,
    field: Option<&'static str>,
}

impl Figure {
    fn stored(value: &str, field: &'static str) -> Self {
        Self { value: Some(value.to_owned()), source: "stored", field: Some(field) }
    }
}

#[derive(Serialize)]
struct Stage {
    qty: Figure,
    amount: Figure,
}

#[derive(Serialize)]
struct Stages {
    submitted: Stage,
    assessed: Stage,
    certified: Stage,
}

#[derive(Serialize)]
struct Line {
    id: Id,
    label: String,
    unit: Option<String>,
    rate: Option<String>,
    rate_source: Option<&'static str>,
    stages: Stages,
    cumulative_certified_qty: String,
    prior_cumulative: Option<String>,
    cumulative: String,
    cumulative_field: &'static str,
    findings: [(); 0],
}

#[derive(Default, Serialize)]
struct Totals {
    submitted: Option<String>,
    assessed: Option<String>,
    certified: Option<String>,
}

fn read(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a value that is no number"))
}

fn add(total: &mut Option<Num>, value: Num) -> Result<(), Stop> {
    *total = Some(match total {
        Some(total) => total.plus(value)?,
        None => value,
    });
    Ok(())
}

pub(crate) async fn valuation_grid(ctx: Ctx, user: Principal) -> Outcome {
    let payment = ctx.id("payment_id")?;
    of_payment(&ctx, &user, payment).await?.ok_or(REFUSED)?;
    let head: Option<Head> = sqlx::query_as(HEAD).bind(payment).fetch_optional(&ctx.pool).await?;
    let head = head.ok_or(REFUSED)?;
    if head.note_kind.as_deref().is_some_and(|kind| !matches!(kind, "string" | "null")) {
        return Err(Stop::Forward("a note that is no text"));
    }
    let explained = !py_strip(&head.note).is_empty();
    let rows: Vec<Row> = sqlx::query_as(LINES).bind(payment).fetch_all(&ctx.pool).await?;
    let mut lines = Vec::with_capacity(rows.len());
    let mut sums: [Option<Num>; 3] = [None; 3];
    for row in rows {
        let claimed = read(&row.claimed_qty)?;
        let assessed = read(&row.assessed_qty)?;
        let certified = read(&row.certified_qty)?;
        let fell = match &row.prior_claimed {
            Some(prior) => read(&row.cumulative)?.compare(read(prior)?)?.is_lt() && !explained,
            None => false,
        };
        if fell || assessed.compare(claimed)?.is_gt() || certified.compare(assessed)?.is_gt() {
            return Err(Stop::Forward("Python words the finding"));
        }
        let rate =
            if claimed.is_positive() { Some(read(&row.claimed_amount)?.over(claimed)?.round_even(4)?) } else { None };
        let computed = match rate.filter(|rate| rate.is_positive()) {
            Some(rate) => Some(assessed.times(rate)?.round_even(2)?),
            None => None,
        };
        add(&mut sums[0], read(&row.claimed_amount)?)?;
        if let Some(value) = computed {
            add(&mut sums[1], value)?;
        }
        add(&mut sums[2], read(&row.certified_amount)?)?;
        let amount = match computed {
            Some(value) => Figure {
                value: Some(Plain(value).to_string()),
                source: "computed",
                field: Some("claimed_amount/claimed_qty"),
            },
            None => Figure { value: None, source: "missing", field: None },
        };
        lines.push(Line {
            id: row.id,
            label: row.label,
            unit: None,
            rate: rate.map(|rate| Plain(rate).to_string()),
            rate_source: rate.map(|_| "claimed_amount/claimed_qty"),
            stages: Stages {
                submitted: Stage {
                    qty: Figure::stored(&row.claimed_qty, "submitted_qty"),
                    amount: Figure::stored(&row.claimed_amount, "claimed_amount"),
                },
                assessed: Stage { qty: Figure::stored(&row.assessed_qty, "assessed_qty"), amount },
                certified: Stage {
                    qty: Figure::stored(&row.certified_qty, "certified_qty"),
                    amount: Figure::stored(&row.certified_amount, "certified_amount"),
                },
            },
            cumulative_certified_qty: row.cumulative_certified,
            prior_cumulative: row.prior_claimed,
            cumulative: row.cumulative,
            cumulative_field: "claimed_qty",
            findings: [],
        });
    }
    let [submitted, assessed, certified] = sums.map(|sum| sum.map(|sum| Plain(sum).to_string()));
    Reply::json(&json!({
        "source_kind": "sub_payment_application",
        "source_id": payment,
        "document_number": head.application_number,
        "status": head.status,
        "currency": head.currency,
        "note": head.note,
        "rows": lines,
        "totals": Totals { submitted, assessed, certified },
    }))
}
