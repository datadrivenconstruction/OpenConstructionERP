//! A claim approved, rejected, certified or marked paid. Submitting runs the claim rules, so it stays in
//! Python, as does every refusal. A certificate that reduces a claim, writes quantities, needs the
//! retention engine or has a hakedis is Python's too.

use std::cmp::Ordering;

use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Reply, Stop, Update, Written,
    bill::minor_units,
    body::text,
    json,
    num::Num,
    stored::{Record, failed},
    text::py_strip,
};
use serde_json::{Value, json};
use sqlx::Row;

use crate::{
    records::Claim,
    write::{MISSING, locked, put, stored, word},
};

const CLAIMS: &str = "oe_contracts_progress_claim";

/// `datetime.now(UTC).isoformat()`
const NOW: &str = "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')";

async fn now(change: &mut Change) -> Result<String, Stop> {
    sqlx::query_scalar(NOW).fetch_one(change.db()).await.map_err(failed)
}

/// The instalment a claim bills follows it, only on the claim's own contract and never back.
async fn instalment(change: &mut Change, id: &str, target: &'static str) -> Result<(), Stop> {
    let at = now(change).await?;
    sqlx::query(
        "UPDATE oe_contracts_milestone m SET status = $3, updated_at = clock_timestamp(), \
         reached_at = coalesce(nullif(m.reached_at, ''), $2) \
         FROM oe_contracts_progress_claim c \
         WHERE c.id = $1 AND m.id = c.milestone_id AND m.contract_id = c.contract_id \
         AND m.status NOT IN ('paid', $3)",
    )
    .bind(id)
    .bind(at)
    .bind(target)
    .execute(change.db())
    .await?;
    Ok(())
}

/// The claim of the path, locked, if it stands in one of `from`. Python words the refusal.
async fn standing(ctx: &Ctx, user: &Principal, change: &mut Change, from: &[&str]) -> Result<String, Stop> {
    let id = locked(ctx, user, change, CLAIMS, "claim_id").await?;
    let status: String = sqlx::query_scalar("SELECT status FROM oe_contracts_progress_claim WHERE id = $1")
        .bind(&id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    if from.contains(&status.as_str()) { Ok(id) } else { Err(MISSING) }
}

/// Write the new status and answer the claim, telling `name` to who listens for it.
async fn moved(
    mut change: Change,
    user: &Principal,
    id: &str,
    status: &'static str,
    stamp: Option<&'static str>,
    name: Option<&'static str>,
) -> Result<Written, Stop> {
    let mut update = Update::new(CLAIMS);
    put(&mut update, "status", Some(status), "");
    if let Some(column) = stamp {
        let at = now(&mut change).await?;
        put(&mut update, column, Some(at), "");
    }
    update.run(id, change.db()).await?;
    told(change, user, id, name).await
}

/// Answer the claim as it is stored now, telling `name` to who listens for it.
async fn told(mut change: Change, user: &Principal, id: &str, name: Option<&'static str>) -> Result<Written, Stop> {
    let row: Claim = stored(&mut change, crate::CLAIM, id).await?;
    let reply = Reply::json(&row)?;
    let history = History::Silent("Python logs no activity for these records");
    let Some(name) = name else {
        return Ok(change.done(reply, history, Events::Silent("and publishes no event")));
    };
    let net_due: String = sqlx::query_scalar("SELECT net_due::text FROM oe_contracts_progress_claim WHERE id = $1")
        .bind(id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let data = if name == "contracts.claim.certified" {
        let number: String = sqlx::query_scalar("SELECT claim_number FROM oe_contracts_progress_claim WHERE id = $1")
            .bind(id)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
        json!({"claim_id": id, "contract_id": row.contract_id.0, "claim_number": number, "net_due": net_due,
               "actor": user.id})
    } else {
        json!({"claim_id": id, "contract_id": row.contract_id.0, "net_due": net_due, "actor": user.id})
    };
    let event = Event { name, source_module: "contracts", object: format!("progress_claim:{id}"), data };
    Ok(change.done(reply, history, Events::Send(vec![event])))
}

pub async fn approve(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = standing(&ctx, &user, &mut change, &["submitted"]).await?;
    moved(change, &user, &id, "approved", Some("approved_at"), Some("contracts.claim.approved")).await
}

/// A draft also freezes which claims it counted, so Python rejects that one.
pub async fn reject(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = standing(&ctx, &user, &mut change, &["submitted", "approved"]).await?;
    moved(change, &user, &id, "rejected", None, None).await
}

pub async fn mark_paid(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = standing(&ctx, &user, &mut change, &["certified"]).await?;
    let releases: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_contracts_retention_release \
         WHERE progress_claim_id = $1 AND status = 'billed')",
    )
    .bind(&id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    if releases {
        return Err(Stop::Forward("a paid claim that releases retention"));
    }
    instalment(&mut change, &id, "paid").await?;
    moved(change, &user, &id, "paid", Some("paid_at"), Some("contracts.claim.paid")).await
}

// Certification.

const BASES: [&str; 3] = ["lines", "submitted_quantities", "amount"];

pub struct Certificate {
    basis: String,
    reason: String,
}

impl Input for Certificate {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            basis: fields.get("valuation_basis", word(&BASES))?.or("lines".to_owned())?,
            reason: fields.get("reduction_reason", text(0, 2000))?.optional().unwrap_or_default(),
        })
    }
}

fn figure(value: &str) -> Result<Num, Stop> {
    Num::read(value)?.ok_or(Stop::Forward("a stored figure that is not a number"))
}

/// `_prices_to`: the quantity priced at `rate` comes to the value, within the rounding of the quantity.
fn prices_to(quantity: Num, value: Num, rate: Num, quantum: Num) -> Result<bool, Stop> {
    let slack = quantum.plus(rate.abs().times(Num::new(5, 5))?)?;
    Ok(quantity.times(rate)?.minus(value)?.abs().compare(slack)? != Ordering::Greater)
}

/// `review_certification` as far as it passes without writing a line or reducing the claim: the basis
/// the certificate rests on. Anything else is Python's, which also words the findings.
async fn valuation(change: &mut Change, id: &str, asked: &str) -> Result<&'static str, Stop> {
    let lines = sqlx::query(
        "SELECT l.period_completed_qty::text, l.period_completed_value::text, l.certified_qty::text, \
         (l.certified_recorded_at IS NOT NULL OR l.certified_qty <> 0), \
         s.unit_rate::text, s.quantity::text, s.total_value::text \
         FROM oe_contracts_progress_claim_line l \
         JOIN oe_contracts_progress_claim c ON c.id = l.progress_claim_id \
         LEFT JOIN oe_contracts_contract_line s ON s.id = l.contract_line_id AND s.contract_id = c.contract_id \
         WHERE l.progress_claim_id = $1",
    )
    .bind(id)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    // Without lines the claim is an amount already, whatever was asked.
    if lines.is_empty() {
        return Ok("amount");
    }
    let (basis, currency, gross): (Option<String>, Option<String>, String) = sqlx::query_as(
        "SELECT gross_basis, currency, coalesce(gross_amount, 0)::text FROM oe_contracts_progress_claim WHERE id = $1",
    )
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    if asked != "lines" || matches!(basis.as_deref(), Some("cost" | "milestone")) {
        return Err(Stop::Forward("a certificate by amount or by the submitted quantities, which is audited"));
    }
    let quantum = Num::new(1, minor_units(currency.as_deref().unwrap_or_default()));
    let mut billed = Num::ZERO;
    for line in &lines {
        let read = |at: usize| -> Result<Num, Stop> {
            let stored: Option<String> = line.try_get(at).map_err(failed)?;
            stored.map_or(Ok(Num::ZERO), |value| figure(&value))
        };
        let (submitted, value, certified) = (read(0)?, read(1)?, read(2)?);
        let recorded: bool = line.try_get(3).map_err(failed)?;
        billed = billed.plus(value)?;
        let clean = if !recorded {
            value.is_zero()
        } else if certified.compare(submitted)? != Ordering::Equal {
            false
        } else if submitted.is_zero() {
            value.is_zero()
        } else {
            let (own, quantity, total) = (read(4)?, read(5)?, read(6)?);
            let over = if quantity.is_zero() { Num::ZERO } else { total.over(quantity)? };
            let mut rates = [own, over].into_iter().filter(|rate| !rate.is_zero()).peekable();
            let mut priced = rates.peek().is_none();
            for rate in rates {
                priced = priced || prices_to(certified, value, rate, quantum)?;
            }
            priced
        };
        if !clean {
            return Err(Stop::Forward("a claim line that certification reduces or refuses"));
        }
    }
    if billed.minus(figure(&gross)?)?.abs().compare(quantum)? == Ordering::Greater {
        return Err(Stop::Forward("a claim whose lines do not make its gross"));
    }
    Ok("lines")
}

pub async fn certify(ctx: Ctx, user: Principal, sent: Certificate, mut change: Change) -> Result<Written, Stop> {
    let id = standing(&ctx, &user, &mut change, &["approved"]).await?;
    let (country, hakedis, frozen, reduced): (Option<String>, bool, bool, bool) = sqlx::query_as(
        "SELECT p.country_code, coalesce(k.terms::jsonb ? 'hakedis', false), \
         c.completed_stored_to_date IS NOT NULL AND c.retention_held_to_date IS NOT NULL, \
         c.submitted_net_due IS NOT NULL \
         FROM oe_contracts_progress_claim c \
         JOIN oe_contracts_contract k ON k.id = c.contract_id \
         LEFT JOIN oe_projects_project p ON p.id = k.project_id \
         WHERE c.id = $1",
    )
    .bind(&id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    if hakedis || py_strip(country.as_deref().unwrap_or_default()).to_uppercase() == "TR" {
        return Err(Stop::Forward("a certificate with a hakedis"));
    }
    if !frozen {
        return Err(Stop::Forward("a claim whose completed and held figures the retention engine works out"));
    }
    let basis = valuation(&mut change, &id, &sent.basis).await?;
    let claim: Claim = stored(&mut change, crate::CLAIM, &id).await?;
    let net_due: String = sqlx::query_scalar("SELECT net_due::text FROM oe_contracts_progress_claim WHERE id = $1")
        .bind(&id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let mut metadata: Record = claim.metadata.0;
    metadata.insert("certified_at".to_owned(), json!(now(&mut change).await?));
    metadata.insert("certified_by".to_owned(), json!(user.id));
    metadata.insert("certified_basis".to_owned(), json!(basis));
    if reduced {
        metadata.insert("certified_reduction_reason".to_owned(), json!(py_strip(&sent.reason)));
    }
    metadata.insert("certified_amount".to_owned(), json!(net_due));
    let mut update = Update::new(CLAIMS);
    put(&mut update, "status", Some("certified"), "");
    put(&mut update, "metadata", Some(json::dumps(&Value::Object(metadata))), "::text::json");
    update.run(&id, change.db()).await?;
    instalment(&mut change, &id, "invoiced").await?;
    told(change, &user, &id, Some("contracts.claim.certified")).await
}
