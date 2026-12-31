//! The service charges rule set over an association and its keys. No budget is in question here,
//! so only the rules about keys, years and the currency have something to say.

use oe_core::{Ctx, Outcome, Principal, Reply, stored::failed};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::owned;

/// The sum of the shares of each key, and whether there are none, a negative one or a zero one.
pub(crate) const KEYS: &str = "\
    SELECT k.id, k.name, k.method, COALESCE(sum(l.share), 0)::text AS total, \
           count(l.id) > 0 AS filled, COALESCE(bool_and(l.share >= 0), false) AS not_negative, \
           COALESCE(bool_and(l.share > 0), false) AS positive, \
           COALESCE(sum(l.share) = CASE k.method WHEN 'permille' THEN 1000 ELSE 100 END, false) AS expected \
      FROM oe_service_charges_key k LEFT JOIN oe_service_charges_key_line l ON l.key_id = k.id \
     WHERE k.association_id = $1 GROUP BY k.id ORDER BY k.name";

pub(crate) const TWICE: &str = "\
    SELECT year FROM oe_service_charges_budget WHERE association_id = $1 \
     GROUP BY year HAVING count(*) > 1 ORDER BY year";

pub(crate) const COMPANY: &str = "SELECT functional_currency FROM oe_legal_entities_entity WHERE id = $1";

#[derive(FromRow)]
pub(crate) struct Key {
    pub(crate) id: String,
    name: String,
    method: String,
    total: String,
    filled: bool,
    not_negative: bool,
    positive: bool,
    expected: bool,
}

impl Key {
    /// The total the method asks for, when it asks for one.
    fn wanted(&self) -> Option<&'static str> {
        match self.method.as_str() {
            "permille" => Some("1000"),
            "custom" => Some("100"),
            _ => None,
        }
    }

    pub(crate) fn passes(&self) -> bool {
        self.filled
            && self.not_negative
            && match self.method.as_str() {
                "area" => self.positive,
                "equal" => true,
                _ => self.expected && self.wanted().is_some(),
            }
    }
}

#[derive(Serialize)]
struct Finding {
    rule_id: &'static str,
    severity: &'static str,
    message: String,
    element_ref: String,
    details: Value,
}

fn finding(rule_id: &'static str, message: String, element_ref: &str, details: Value) -> Finding {
    Finding { rule_id, severity: "error", message, element_ref: element_ref.to_owned(), details }
}

#[derive(Serialize)]
struct Report {
    status: &'static str,
    checked: usize,
    results: Vec<Finding>,
}

/// Python writes a list of years as `[2025, 2026]`.
fn listed(years: &[i32]) -> String {
    format!("[{}]", years.iter().map(ToString::to_string).collect::<Vec<_>>().join(", "))
}

pub(crate) async fn validate(ctx: Ctx, user: Principal) -> Outcome {
    ctx.state.runs_as_shipped("service_charges")?;
    let association = owned(&ctx, &user).await?;
    let id = association.id.0.as_str();
    let keys: Vec<Key> = sqlx::query_as(KEYS).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let years: Vec<i32> = sqlx::query_scalar(TWICE).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let company: Option<String> = match &association.legal_entity_id {
        Some(company) => {
            sqlx::query_scalar(COMPANY).bind(&company.0).fetch_optional(&ctx.pool).await.map_err(failed)?
        }
        None => None,
    };
    // One result a key, one about the years, one about the currency.
    let checked = keys.len() + 2;
    let mut results = Vec::new();
    for key in keys.iter().filter(|key| !key.passes()) {
        let wanted = key.wanted();
        results.push(finding(
            "service_charges.key_shares_total",
            format!(
                "Key '{}': shares add up to {}, expected {}.",
                key.name,
                key.total,
                wanted.unwrap_or("all positive")
            ),
            &key.id,
            json!({"key": key.name, "method": key.method, "total": key.total, "expected": wanted}),
        ));
    }
    if !years.is_empty() {
        results.push(finding(
            "service_charges.one_budget_per_year",
            format!("More than one budget for year(s) {}.", listed(&years)),
            id,
            json!({"years": years}),
        ));
    }
    let currency = association.currency.as_str();
    if let Some(company) = company.filter(|company| !company.is_empty() && company != currency) {
        let foreign = format!("legal_entity:{company}");
        results.push(finding(
            "service_charges.currency_consistent",
            format!("Amounts in another currency than {currency}: {foreign}"),
            id,
            json!({"currency": currency, "foreign": [foreign]}),
        ));
    }
    let status = if results.is_empty() { "passed" } else { "errors" };
    Reply::json(&Report { status, checked, results })
}
