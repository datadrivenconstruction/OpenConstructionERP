//! The chart templates and tax codes an accounting export is mapped with. Both come from data files
//! the Python server ships; exports and the calls to the accounting services stay with Python.

use std::sync::LazyLock;

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask};
use serde::Serialize;
use serde_json::Value;
use time::OffsetDateTime;

/// What the ledger export writes and which files can be asked for, as the Python code lists them.
const JOURNAL_COLUMNS: [&str; 17] = [
    "entry_no",
    "posting_date",
    "document_number",
    "source",
    "account",
    "account_name",
    "debit",
    "credit",
    "currency",
    "tax_code",
    "tax_key",
    "tax_rate",
    "tax_amount",
    "cost_centre",
    "project",
    "counterparty",
    "description",
];
const EXPORT_KINDS: [&str; 5] = ["datev_postings", "datev_master", "journal_csv", "journal_xlsx", "saft"];

mod reads;
mod write;

static CHARTS: LazyLock<Value> = LazyLock::new(|| {
    let file = include_str!("../../../../backend/app/core/country_data/accounting_charts.json");
    serde_json::from_str(file).unwrap_or(Value::Null)
});

static TAXES: LazyLock<Vec<Value>> = LazyLock::new(|| {
    let file = include_str!("../../../../backend/app/modules/i18n_foundation/seed_data/tax_configurations.json");
    serde_json::from_str(file).unwrap_or_default()
});

#[must_use]
pub fn module() -> Module {
    reads::declare(write::routes(Module::new("accounting_sync")))
        .get(
            "list_templates",
            "/api/v1/accounting-sync/templates",
            Access::Permission("accounting_sync.read"),
            State::On,
            templates,
        )
        .reading(|ctx| ask::text(ctx, "country_code", 0, 2).map(drop))
}

#[derive(Serialize)]
struct Template<'a> {
    key: &'a str,
    label: &'a Value,
    country_code: Option<&'a str>,
    formats: &'a Value,
}

#[derive(Serialize)]
struct TaxCode {
    tax_code: String,
    name: String,
    rate_pct: String,
}

#[derive(Serialize)]
struct Answer<'a> {
    templates: Vec<Template<'a>>,
    categories: &'a Value,
    tax_codes: Vec<TaxCode>,
    journal_columns: [&'static str; 17],
    export_kinds: [&'static str; 5],
}

fn usable(wanted: &str) -> Result<Vec<Template<'_>>, Stop> {
    let charts = CHARTS["templates"].as_object().ok_or(Stop::Forward("the chart file has another shape"))?;
    let mut found = Vec::new();
    for (key, chart) in charts {
        let own = chart["country_code"].as_str();
        let shared = chart["country_codes"].as_array().is_some_and(|all| all.iter().any(|c| c == wanted));
        if own.is_none() || (!wanted.is_empty() && own == Some(wanted)) || shared {
            // A chart several countries share reports the country asked for.
            let country_code = if shared { Some(wanted) } else { own };
            found.push(Template { key, label: &chart["label"], country_code, formats: &chart["formats"] });
        }
    }
    Ok(found)
}

/// Tax codes in force on `day`; zero and reverse charge are in every market.
fn codes(country: &str, day: &str) -> Vec<TaxCode> {
    let mut found: Vec<TaxCode> = Vec::new();
    let mut put = |code: TaxCode| match found.iter_mut().find(|other| other.tax_code == code.tax_code) {
        Some(other) => *other = code,
        None => found.push(code),
    };
    let given = |row: &Value, name: &str| row[name].as_str().filter(|text| !text.is_empty()).map(str::to_owned);
    for row in TAXES.iter().filter(|_| !country.is_empty()) {
        if row["country_code"] != country || given(row, "subdivision_code").is_some() {
            continue;
        }
        let start = given(row, "effective_from").unwrap_or_else(|| "0000".into());
        if start.as_str() > day || given(row, "effective_to").is_some_and(|end| end.as_str() < day) {
            continue;
        }
        let tax_code = given(row, "tax_code").unwrap_or_default();
        let name = given(row, "tax_name").unwrap_or_else(|| tax_code.clone());
        put(TaxCode { tax_code, name, rate_pct: given(row, "rate_pct").unwrap_or_else(|| "0".into()) });
    }
    for code in ["ZERO", "RC"] {
        if !found.iter().any(|other| other.tax_code == code) {
            found.push(TaxCode { tax_code: code.into(), name: code.into(), rate_pct: "0".into() });
        }
    }
    found
}

async fn templates(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ask::text(&ctx, "country_code", 0, 2)?.unwrap_or_default();
    if !asked.is_ascii() {
        return Err(Stop::Forward("capitals of another alphabet, which Python writes"));
    }
    let wanted = asked.to_ascii_uppercase();
    let day = OffsetDateTime::now_utc().date().to_string();
    Reply::json(&Answer {
        templates: usable(&wanted)?,
        categories: &CHARTS["categories"],
        tax_codes: codes(&wanted, &day),
        journal_columns: JOURNAL_COLUMNS,
        export_kinds: EXPORT_KINDS,
    })
}
