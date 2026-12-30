//! Payment release: the payment terms of a contract, or the defaults while nobody has set them.

mod write;

use http::{Method, StatusCode};
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Refusal, Reply, Rule, State, Stop, json as stored_json,
    num::Num,
    projects,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let by_contract = Access::NoProject {
        permission: Some("payment_release.read"),
        reason: "the handler checks the project of the contract",
    };
    let by_invoice = Access::NoProject {
        permission: Some("payment_release.write"),
        reason: "the handler checks the project of the invoice",
    };
    Module::new("payment_release")
        .get("get_terms", "/api/v1/payment-release/contracts/{contract_id}/terms/", by_contract, State::On, terms)
        .write_body(
            "update_invoice",
            Method::PATCH,
            "/api/v1/payment-release/invoices/{invoice_id}/",
            by_invoice,
            State::On,
            write::update_invoice,
        )
}

const CONTRACT: &str = "\
    SELECT c.project_id, c.counterparty_type, c.retention_percent::text AS retention_percent, \
           c.retention_release_event, p.currency \
      FROM oe_contracts_contract c LEFT JOIN oe_projects_project p ON p.id = c.project_id WHERE c.id = $1";
const TERMS: &str = "\
    SELECT invoice_mode, retention_basis, warranty_enabled, warranty_percent::text AS warranty_percent, \
           warranty_release_event, warranty_period_months, discount_enabled, \
           discount_percent::text AS discount_percent, discount_days, discount_applies_to, rounding_enabled, \
           rounding_step::text AS rounding_step, interim_due_days, final_due_days, metadata::text AS metadata \
      FROM oe_payment_release_terms WHERE contract_id = $1";

#[derive(FromRow)]
struct Contract {
    project_id: Id,
    counterparty_type: Option<String>,
    retention_percent: Option<String>,
    retention_release_event: Option<String>,
    currency: Option<String>,
}

#[derive(FromRow)]
struct Terms {
    invoice_mode: String,
    retention_basis: String,
    warranty_enabled: bool,
    warranty_percent: String,
    warranty_release_event: String,
    warranty_period_months: Option<i32>,
    discount_enabled: bool,
    discount_percent: String,
    discount_days: i32,
    discount_applies_to: String,
    rounding_enabled: bool,
    rounding_step: String,
    interim_due_days: Option<i32>,
    final_due_days: Option<i32>,
    metadata: String,
}

impl Default for Terms {
    fn default() -> Self {
        Self {
            invoice_mode: "incremental".to_owned(),
            retention_basis: "net".to_owned(),
            warranty_enabled: false,
            warranty_percent: "0".to_owned(),
            warranty_release_event: "defects_period_end".to_owned(),
            warranty_period_months: None,
            discount_enabled: false,
            discount_percent: "0".to_owned(),
            discount_days: 0,
            discount_applies_to: "both".to_owned(),
            rounding_enabled: false,
            rounding_step: "0".to_owned(),
            interim_due_days: None,
            final_due_days: None,
            metadata: "{}".to_owned(),
        }
    }
}

#[derive(Serialize)]
struct Shown<'a> {
    contract_id: &'a str,
    terms_set: bool,
    currency: String,
    invoice_mode: String,
    retention_percent: Num,
    retention_release_event: String,
    retention_basis: String,
    warranty_enabled: bool,
    warranty_percent: Num,
    warranty_release_event: String,
    warranty_period_months: Option<i32>,
    discount_enabled: bool,
    discount_percent: Num,
    discount_days: i32,
    discount_applies_to: String,
    rounding_enabled: bool,
    rounding_step: Num,
    interim_due_days: Option<i32>,
    final_due_days: Option<i32>,
    release_certificates_enforcement: &'static str,
}

fn known(value: String, allowed: &[&str]) -> Result<String, Stop> {
    if allowed.contains(&value.as_str()) {
        Ok(value)
    } else {
        Err(Stop::Forward("stored terms Python does not accept"))
    }
}

fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored rate that is not finite"))
}

/// How the certificates of the contractor are enforced. Anything unknown reads as what the pack says.
fn enforcement(metadata: &str) -> Result<&'static str, Stop> {
    let metadata = stored_json::record(metadata)?;
    let text = match metadata.get("release_certificates_enforcement") {
        Some(Value::String(text)) => py_strip(text).to_lowercase(),
        _ => String::new(),
    };
    Ok(["block", "warn", "off"].into_iter().find(|value| *value == text).unwrap_or("pack"))
}

async fn terms(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("contract_id")?;
    let contract: Option<Contract> =
        sqlx::query_as(CONTRACT).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let Some(contract) = contract else {
        let detail = json!({"problem": "contract_not_found", "message": "Contract not found"});
        return Err(Refusal::new(StatusCode::NOT_FOUND, detail).into());
    };
    if contract.counterparty_type.as_deref() != Some("subcontractor") {
        let detail = json!({
            "problem": "not_a_supplier_contract",
            "message": "Payment release works on contracts with a subcontractor or supplier, not on client contracts",
        });
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    projects::check(&ctx.pool, &contract.project_id.0, &user, Rule::Shared).await?;
    let stored: Option<Terms> = sqlx::query_as(TERMS).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let terms_set = stored.is_some();
    let terms = stored.unwrap_or_default();
    let retention = number(contract.retention_percent.as_deref().unwrap_or("0"))?;
    Reply::json(&Shown {
        contract_id: id,
        terms_set,
        currency: py_strip(&contract.currency.unwrap_or_default()).to_uppercase(),
        invoice_mode: known(terms.invoice_mode, &["incremental", "cumulative"])?,
        // A zero loses its decimals here, as in Python.
        retention_percent: if retention.is_zero() { Num::ZERO } else { retention },
        retention_release_event: contract
            .retention_release_event
            .filter(|event| !event.is_empty())
            .unwrap_or_else(|| "substantial_completion".to_owned()),
        retention_basis: known(terms.retention_basis, &["net", "gross"])?,
        warranty_enabled: terms.warranty_enabled,
        warranty_percent: number(&terms.warranty_percent)?,
        warranty_release_event: terms.warranty_release_event,
        warranty_period_months: terms.warranty_period_months,
        discount_enabled: terms.discount_enabled,
        discount_percent: number(&terms.discount_percent)?,
        discount_days: terms.discount_days,
        discount_applies_to: known(terms.discount_applies_to, &["interim", "final", "both"])?,
        rounding_enabled: terms.rounding_enabled,
        rounding_step: number(&terms.rounding_step)?,
        interim_due_days: terms.interim_due_days,
        final_due_days: terms.final_due_days,
        release_certificates_enforcement: enforcement(&terms.metadata)?,
    })
}
