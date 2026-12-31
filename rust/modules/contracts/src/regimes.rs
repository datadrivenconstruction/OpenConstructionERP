//! The VAT regimes a contract on a project may state on a day, with the rate of the tax table.

use std::{collections::HashMap, sync::Arc};

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask,
    json::truthy,
    num::Num,
    stored::{Record, Stored, failed},
    text::py_strip,
};
use serde::{Deserialize, Serialize};
use serde_json::Value;

pub(crate) fn add(module: Module) -> Module {
    let of_project = Access::Project { permission: Some("contracts.read"), rule: Rule::Shared };
    module
        .get("vat_regimes", "/api/v1/contracts/vat-regimes/", of_project, State::On, regimes)
        .reading(|ctx| ask::day(ctx, "on").map(drop))
}

/// What Python ships. The regimes of a country are sorted by activity, default first, then by code.
#[derive(Deserialize)]
struct Table {
    aliases: HashMap<String, String>,
    countries: HashMap<String, Vec<Regime>>,
}

#[derive(Deserialize)]
struct Regime {
    code: String,
    labels: Record,
    activity: String,
    tax_code: String,
    base_fraction: String,
    input_credit: bool,
    is_default: bool,
    effective_from: String,
    effective_to: Option<String>,
    review_status: String,
    legal_reference: String,
    source_url: String,
    conditions: Record,
    contract_signed_before: Option<String>,
    required_evidence: Vec<String>,
    subcontract_evidence: Vec<String>,
    evidence_dated_before: Option<String>,
    scope_increase_ends_regime: bool,
}

impl Regime {
    fn covers(&self, day: &str) -> bool {
        self.effective_from.as_str() <= day && self.effective_to.as_deref().is_none_or(|last| day <= last)
    }
}

#[derive(Serialize)]
struct Offered<'a> {
    code: &'a str,
    labels: &'a Record,
    activity: &'a str,
    tax_code: &'a str,
    base_fraction: &'a str,
    input_credit: bool,
    nominal_rate_pct: Option<Num>,
    effective_rate_pct: Option<Num>,
    is_default: bool,
    effective_from: &'a str,
    effective_to: Option<&'a str>,
    review_status: &'a str,
    legal_reference: &'a str,
    source_url: &'a str,
    conditions: &'a Record,
    contract_signed_before: Option<&'a str>,
    required_evidence: &'a [String],
    subcontract_evidence: &'a [String],
    evidence_dated_before: Option<&'a str>,
    scope_increase_ends_regime: bool,
}

#[derive(Serialize)]
struct Answer<'a> {
    project_id: &'a str,
    country_code: Option<&'a str>,
    on: &'a str,
    regimes: Vec<Offered<'a>>,
}

/// `is_awaiting_confirmation`
fn awaits(metadata: &Value) -> Result<bool, Stop> {
    let notes = match metadata {
        Value::Object(notes) => notes,
        other if !truthy(other) => return Ok(false),
        _ => return Err(Stop::Forward("notes of a rate in another form")),
    };
    let Some(Value::Object(block)) = notes.get("local_confirmation") else { return Ok(false) };
    Ok(block.get("required").is_some_and(truthy) && block.get("status").and_then(Value::as_str) != Some("confirmed"))
}

/// The rates of a country in force on a day that hold for all of it.
const RATES: &str = "\
    SELECT t.tax_code, t.rate_pct, t.metadata::text FROM oe_i18n_tax_config t \
     WHERE t.country_code = $1 AND t.combination IN ('national', 'federal') AND t.tax_code IS NOT NULL \
       AND (t.effective_from IS NULL OR t.effective_from COLLATE \"C\" <= $2) \
       AND (t.effective_to IS NULL OR t.effective_to COLLATE \"C\" >= $2)";

/// The rate of a regime: that of the one row of its tax code, or none.
fn nominal(rates: &[(String, String)], code: &str) -> Result<Option<Num>, Stop> {
    let mut found = rates.iter().filter(|(of, _)| of == code);
    let (Some((_, rate)), None) = (found.next(), found.next()) else { return Ok(None) };
    Num::read(rate)?.map(Some).ok_or(Stop::Forward("a rate that is no number"))
}

async fn regimes(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let (stored, today): (Option<String>, String) = sqlx::query_as(
        "SELECT country_code, to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD') \
         FROM oe_projects_project WHERE id = $1",
    )
    .bind(project)
    .fetch_one(&ctx.pool)
    .await?;
    let day = ask::day(&ctx, "on")?.map_or(today, |day| day.to_string());
    let table: Arc<Table> = ctx.registry("tables/vat_regimes.json")?;
    let written = py_strip(stored.as_deref().unwrap_or_default()).to_uppercase();
    let country = table.aliases.get(&written).unwrap_or(&written).as_str();
    let mut answer = Answer {
        project_id: project,
        country_code: Some(country).filter(|country| !country.is_empty()),
        on: &day,
        regimes: Vec::new(),
    };
    let Some(shipped) = table.countries.get(country) else { return Reply::json(&answer) };
    let rows: Vec<(String, String, Stored<Value>)> =
        sqlx::query_as(RATES).bind(country).bind(&day).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut rates = Vec::with_capacity(rows.len());
    for (code, rate, Stored(metadata)) in rows {
        if !awaits(&metadata)? {
            rates.push((code, rate));
        }
    }
    for regime in shipped.iter().filter(|regime| regime.covers(&day)) {
        let share = Num::read(&regime.base_fraction)?.ok_or(Stop::Forward("a share that is no number"))?;
        let nominal = nominal(&rates, &regime.tax_code)?;
        answer.regimes.push(Offered {
            code: &regime.code,
            labels: &regime.labels,
            activity: &regime.activity,
            tax_code: &regime.tax_code,
            base_fraction: &regime.base_fraction,
            input_credit: regime.input_credit,
            nominal_rate_pct: nominal,
            effective_rate_pct: nominal.map(|rate| rate.times(share)).transpose()?,
            is_default: regime.is_default,
            effective_from: &regime.effective_from,
            effective_to: regime.effective_to.as_deref(),
            review_status: &regime.review_status,
            legal_reference: &regime.legal_reference,
            source_url: &regime.source_url,
            conditions: &regime.conditions,
            contract_signed_before: regime.contract_signed_before.as_deref(),
            required_evidence: &regime.required_evidence,
            subcontract_evidence: &regime.subcontract_evidence,
            evidence_dated_before: regime.evidence_dated_before.as_deref(),
            scope_increase_ends_regime: regime.scope_increase_ends_regime,
        });
    }
    Reply::json(&answer)
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn one_row_gives_the_rate() {
        let rates = [("A", "14"), ("B", "5.0"), ("B", "6")].map(|(code, rate)| (code.to_owned(), rate.to_owned()));
        let share = Num::read("0.36").unwrap().unwrap();
        let rate = nominal(&rates, "A").unwrap().unwrap();
        assert_eq!(rate.times(share).unwrap().to_string(), "5.04");
        assert!(nominal(&rates, "B").unwrap().is_none() && nominal(&rates, "C").unwrap().is_none());
    }

    #[test]
    fn rates_nobody_has_confirmed() {
        let waits = |block: Value| awaits(&json!({"local_confirmation": block})).unwrap();
        assert!(waits(json!({"required": true})) && waits(json!({"required": 1, "status": "open"})));
        assert!(!waits(json!({"required": true, "status": "confirmed"})) && !waits(json!({"required": false})));
        assert!(!waits(json!("yes")) && !awaits(&Value::Null).unwrap() && awaits(&json!([1])).is_err());
    }
}
