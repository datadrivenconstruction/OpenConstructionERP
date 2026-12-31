//! Taking a deduction off a payslip, with the net pay and the totals that follow from it.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, History, Principal, Refusal, Reply, Rule, Stop, Update, Written, num::Num, projects,
    stored::failed,
};

use crate::{BATCH, Batch, DEDUCTIONS, Deduction, ENTRIES, Entry, NO_BATCH, detailed};

const NOTHING: &str = "removing a deduction is only logged";

/// `_to_decimal`: what is no number or below zero counts as nothing.
fn amount(text: &str) -> Result<Num, Stop> {
    Ok(Num::read(text)?.filter(|number| !number.is_negative()).unwrap_or(Num::ZERO))
}

fn sum(texts: &[String]) -> Result<Num, Stop> {
    texts.iter().try_fold(Num::ZERO, |sum, text| sum.plus(amount(text)?))?.round_even(2)
}

/// The net pay: the gross without the deductions, never below zero.
fn net(gross: &str, deductions: &[String]) -> Result<Num, Stop> {
    let net = amount(gross)?.round_even(2)?.minus(sum(deductions)?)?;
    if net.is_negative() { Num::ZERO.round_even(2) } else { Ok(net) }
}

/// The deductions and the net pay of a batch from the gross and the net pay of its entries.
fn totals(gross: &[String], net: &[String]) -> Result<(String, String), Stop> {
    let net = sum(net)?;
    let deductions = sum(gross)?.minus(net)?;
    Ok((if deductions.is_negative() { Num::ZERO } else { deductions }.to_string(), net.to_string()))
}

fn missing(detail: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, detail).into()
}

pub async fn remove(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (batch, entry, deduction) = (ctx.id("batch_id")?, ctx.id("entry_id")?, ctx.id("deduction_id")?);
    let row: Option<(String, String, String, String)> = sqlx::query_as(
        "SELECT project_id, status, total_deductions, total_net FROM oe_payroll_batch WHERE id = $1 FOR UPDATE",
    )
    .bind(batch)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let (project, status, old_deductions, old_net) = row.ok_or(NO_BATCH)?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if ["approved", "posted"].contains(&status.as_str()) {
        let detail = format!("Cannot edit deductions on a '{status}' batch.");
        return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
    }
    let payslip: Option<(String, String)> =
        sqlx::query_as("SELECT amount, net_amount FROM oe_payroll_entry WHERE id = $1 AND batch_id = $2 FOR UPDATE")
            .bind(entry)
            .bind(batch)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let (gross, net_before) = payslip.ok_or_else(|| missing("Payslip entry not found in this batch"))?;
    let gone = sqlx::query("DELETE FROM oe_payroll_deduction WHERE id = $1 AND entry_id = $2")
        .bind(deduction)
        .bind(entry)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(missing("Deduction not found on this payslip"));
    }

    let left: Vec<String> = sqlx::query_scalar("SELECT amount FROM oe_payroll_deduction WHERE entry_id = $1")
        .bind(entry)
        .fetch_all(change.db())
        .await
        .map_err(failed)?;
    let mut update = Update::new("oe_payroll_entry");
    update.set("net_amount", &net_before, net(&gross, &left)?.to_string());
    update.run(entry, change.db()).await?;

    let pay: Vec<(String, String)> =
        sqlx::query_as("SELECT amount, net_amount FROM oe_payroll_entry WHERE batch_id = $1")
            .bind(batch)
            .fetch_all(change.db())
            .await
            .map_err(failed)?;
    let (gross, net): (Vec<String>, Vec<String>) = pay.into_iter().unzip();
    let (total_deductions, total_net) = totals(&gross, &net)?;
    let mut update = Update::new("oe_payroll_batch");
    update.set("total_deductions", &old_deductions, total_deductions);
    update.set("total_net", &old_net, total_net);
    update.run(batch, change.db()).await?;

    let shown: Batch = sqlx::query_as(BATCH).bind(batch).fetch_one(change.db()).await.map_err(failed)?;
    let entries: Vec<Entry> = sqlx::query_as(ENTRIES).bind(batch).fetch_all(change.db()).await.map_err(failed)?;
    let deductions: Vec<Deduction> =
        sqlx::query_as(DEDUCTIONS).bind(batch).fetch_all(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&detailed(shown, entries, deductions))?;
    Ok(change.done(reply, History::Silent(NOTHING), Events::Silent(NOTHING)))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn texts(of: &[&str]) -> Vec<String> {
        of.iter().map(|text| (*text).to_owned()).collect()
    }

    #[test]
    fn a_net_pay_is_never_below_zero() {
        assert_eq!(net("150", &texts(&["15.005", "tbd", "-3"])).unwrap().to_string(), "135.00");
        assert_eq!(net("150", &texts(&["200"])).unwrap().to_string(), "0.00");
        assert_eq!(net("150.00", &[]).unwrap().to_string(), "150.00");
    }

    #[test]
    fn totals_of_a_batch() {
        let of = |gross: &[&str], net: &[&str]| totals(&texts(gross), &texts(net)).unwrap();
        assert_eq!(of(&["150.00", "20"], &["135.00", "20"]), ("15.00".into(), "155.00".into()));
        assert_eq!(of(&["10"], &["20"]), ("0".into(), "20.00".into()));
    }
}
