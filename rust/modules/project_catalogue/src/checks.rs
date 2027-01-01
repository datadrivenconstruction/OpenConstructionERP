//! The `project_catalogue` rules over every rate of a project, `validators.py`.

use std::{collections::HashSet, iter::once};

use oe_core::{
    Change, Ctx, Events, Fail, Found, History, Principal, Reply, RuleSet, Severity, Stop, Verdict, Written,
    num::{Num, Plain},
    stored::failed,
    text::py_strip,
};
use serde::Serialize;

use crate::{ITEMS, Row, amount, deviation, fold, same};

/// Above this a rate is more likely a slip of the unit than a price.
const MOST: Num = Num::new(1_000_000_000_000, 0);
const FAR: Num = Num::new(50, 0);

struct Price {
    id: String,
    code: String,
    unit: String,
    rate: Num,
    currency: String,
    manual: bool,
    /// As the column writes it.
    taken: Option<String>,
    current: Option<Num>,
}

struct Catalogue {
    currency: String,
    prices: Vec<Price>,
}

const RULES: RuleSet<Catalogue> = RuleSet {
    name: "project_catalogue",
    checks: &[
        ("project_catalogue.rate_in_range", rate_in_range),
        ("project_catalogue.unit_present", unit_present),
        ("project_catalogue.currency_stated", currency_stated),
        ("project_catalogue.duplicate_code", duplicate_code),
        ("project_catalogue.currency_matches_project", currency_matches_project),
        ("project_catalogue.override_plausible", override_plausible),
        ("project_catalogue.source_current", source_current),
    ],
};

impl Price {
    fn code(&self) -> &str {
        let code = py_strip(&self.code);
        if code.is_empty() { "?" } else { code }
    }

    fn taken(&self) -> Result<Option<Num>, Stop> {
        self.taken.as_deref().map(number).transpose()
    }
}

fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored rate that is no number"))
}

/// A currency code as the rules compare it.
fn money(text: &str) -> Result<String, Stop> {
    let text = py_strip(text);
    if text.is_ascii() { Ok(text.to_ascii_uppercase()) } else { Err(Stop::Forward("a currency in other letters")) }
}

/// `format(value.normalize(), "f")`.
fn bare(value: Num) -> String {
    if value.is_zero() {
        return if value.is_negative() { "-0" } else { "0" }.to_owned();
    }
    let text = Plain(value).to_string();
    if text.contains('.') { text.trim_end_matches('0').trim_end_matches('.').to_owned() } else { text }
}

fn rate_in_range(all: &Catalogue) -> Found {
    let mut found = Vec::new();
    for price in &all.prices {
        if price.rate.compare(Num::ZERO)?.is_lt() || price.rate.compare(MOST)?.is_gt() {
            let fail = Fail::new("value_in_range", &price.id).with("field", price.code()).with("value", price.rate);
            found.push(fail.with("low", "0").with("high", "1E+12"));
        }
    }
    Ok(found)
}

fn unit_present(all: &Catalogue) -> Found {
    let bare = all.prices.iter().filter(|price| py_strip(&price.unit).is_empty());
    Ok(bare.map(|price| Fail::new("unit_present", &price.id).with("code", price.code())).collect())
}

fn currency_stated(all: &Catalogue) -> Found {
    let mut found = Vec::new();
    for price in &all.prices {
        if price.rate.compare(Num::ZERO)?.is_gt() && price.currency.is_empty() {
            found.push(Fail::new("currency_present", &price.id));
        }
    }
    Ok(found)
}

fn duplicate_code(all: &Catalogue) -> Found {
    let (mut seen, mut found) = (HashSet::new(), Vec::new());
    for price in &all.prices {
        let code = py_strip(&price.code);
        if !code.is_empty() && !seen.insert(fold(code)?) {
            found.push(Fail::new("duplicate_code", &price.id).with("code", code));
        }
    }
    Ok(found)
}

fn currency_matches_project(all: &Catalogue) -> Found {
    let other = |price: &&Price| !price.currency.is_empty() && price.currency != all.currency;
    if all.currency.is_empty() {
        return Ok(Vec::new());
    }
    let told = |price: &Price| {
        let fail = Fail::new("currency_differs", &price.id).with("code", price.code());
        fail.with("currency", &price.currency).with("project_currency", &all.currency)
    };
    Ok(all.prices.iter().filter(other).map(told).collect())
}

fn override_plausible(all: &Catalogue) -> Found {
    let mut found = Vec::new();
    for price in &all.prices {
        let Some(share) = deviation(price.rate, price.taken()?)? else { continue };
        if share.0.abs().compare(FAR)?.is_gt() {
            let fail = Fail::new("override_far", &price.id).with("code", price.code());
            let source = price.taken.as_deref().unwrap_or_default();
            found.push(fail.with("percent", bare(share.0)).with("source_rate", source));
        }
    }
    Ok(found)
}

fn source_current(all: &Catalogue) -> Found {
    let mut found = Vec::new();
    for price in all.prices.iter().filter(|price| !price.manual) {
        let (Some(old), Some(new)) = (price.taken()?, price.current) else { continue };
        if !same(old, new)? {
            let fail = Fail::new("source_changed", &price.id).with("code", price.code());
            found.push(fail.with("old", bare(old)).with("new", bare(new)));
        }
    }
    Ok(found)
}

#[derive(Serialize)]
struct Told {
    rule_id: String,
    severity: Severity,
    message: String,
    suggestion: Option<String>,
    element_ref: String,
}

#[derive(Serialize)]
struct Report {
    status: &'static str,
    error_count: u32,
    warning_count: u32,
    info_count: u32,
    findings: Vec<Told>,
}

pub(crate) async fn validate(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let currency: Option<String> = sqlx::query_scalar("SELECT currency FROM oe_projects_project WHERE id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let rows: Vec<Row> = sqlx::query_as(ITEMS)
        .bind(project)
        .bind(&user.id)
        .bind(user.is_admin())
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let price = |row: Row| {
        Ok::<_, Stop>(Price {
            rate: number(&row.rate)?,
            current: row.found.then(|| amount(row.current_rate.as_deref())).transpose()?,
            currency: money(&row.currency)?,
            manual: row.source_type == "manual",
            id: row.id.0,
            code: row.code,
            unit: row.unit,
            taken: row.source_rate,
        })
    };
    let catalogue = Catalogue {
        currency: money(currency.as_deref().unwrap_or_default())?,
        prices: rows.into_iter().map(price).collect::<Result<_, _>>()?,
    };
    let findings = RULES.report(&ctx, ctx.language, &catalogue)?;
    // A rule that passes counts as a result too, so an empty catalogue passes.
    let results = findings.iter().map(|finding| (finding.severity, false)).chain(once((Severity::Info, true)));
    let verdict = Verdict::of(results)?;
    let told = findings.into_iter().map(|finding| Told {
        rule_id: finding.rule_id,
        severity: finding.severity,
        message: finding.message,
        suggestion: finding.suggestion,
        element_ref: finding.element_ref,
    });
    let reply = Reply::json(&Report {
        status: verdict.status,
        error_count: verdict.errors,
        warning_count: verdict.warnings,
        info_count: verdict.infos,
        findings: told.collect(),
    })?;
    Ok(change.done(reply, History::Silent("a check saves nothing"), Events::Silent("a check saves nothing")))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn numbers_without_padding() {
        let of = |text: &str| bare(number(text).unwrap());
        assert_eq!(["7.1230", "100.0000", "0.0000", "1200", "-62.5"].map(of), ["7.123", "100", "0", "1200", "-62.5"]);
    }
}
