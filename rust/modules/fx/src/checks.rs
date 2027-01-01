//! The `fx` rules over the policy of a project and the rates behind it, `validators.py`. Their words are in the code
//! there.

use std::collections::BTreeMap;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Severity, Stop, Verdict, ask,
    num::Num,
    stored::{Id, failed},
    text::day,
};
use serde::Serialize;

use crate::rates::resolve;

/// Above this a quote moved too far for nobody to look at it, in percent.
const MOVE: u128 = 10;

#[derive(Serialize)]
struct Finding {
    rule_id: &'static str,
    rule_name: &'static str,
    severity: Severity,
    category: &'static str,
    message: String,
    element_ref: String,
    suggestion: String,
}

#[derive(Serialize)]
struct Report<'a> {
    project_id: &'a str,
    status: &'static str,
    score: Option<f64>,
    checked: usize,
    errors: Vec<Finding>,
    warnings: Vec<Finding>,
}

#[derive(Debug)]
struct Rates {
    /// Empty when they are no set on file.
    id: String,
    base: String,
    day: String,
    source: String,
    locked: bool,
    quotes: BTreeMap<String, Num>,
}

impl Rates {
    fn label(&self) -> String {
        let or = |text: &str| if text.is_empty() { "?".to_owned() } else { text.to_owned() };
        format!("{} rates for {} from {}", or(&self.base), or(&self.day), or(&self.source))
    }
}

#[derive(Debug, sqlx::FromRow)]
struct Policy {
    project_id: Id,
    estimating_currency: String,
    procurement_currency: String,
    reporting_currency: String,
    rate_mode: String,
    pinned_rate_set_id: Option<Id>,
    max_rate_age_days: i32,
}

#[derive(sqlx::FromRow)]
struct Before {
    id: String,
    base_currency: String,
    day: String,
    source: String,
    is_locked: bool,
}

struct Subject {
    as_of: String,
    policy: Option<Policy>,
    rates: Option<Rates>,
    before: Option<Rates>,
}

/// What a rule says of one thing it looked at: the thing, and the message with the advice if it does not pass.
type Said = (String, Option<(String, String)>);

struct Rule {
    id: &'static str,
    name: &'static str,
    severity: Severity,
    category: &'static str,
    look: fn(&Subject) -> Result<Vec<Said>, Stop>,
}

const RULES: [Rule; 5] = [
    Rule {
        id: "fx.quote_integrity",
        name: "FX Quotes Are Usable",
        severity: Severity::Error,
        category: "structure",
        look: quote_integrity,
    },
    Rule {
        id: "fx.quote_movement",
        name: "FX Quote Movement Within Tolerance",
        severity: Severity::Warning,
        category: "quality",
        look: quote_movement,
    },
    Rule {
        id: "fx.policy_currency_coverage",
        name: "Project Currencies Covered By Rates",
        severity: Severity::Error,
        category: "completeness",
        look: currency_coverage,
    },
    Rule {
        id: "fx.pinned_set_resolvable",
        name: "Pinned Rate Set Holds",
        severity: Severity::Error,
        category: "consistency",
        look: pinned_set,
    },
    Rule {
        id: "fx.rate_freshness",
        name: "FX Rates Within Tolerance Age",
        severity: Severity::Warning,
        category: "quality",
        look: freshness,
    },
];

fn quote_integrity(subject: &Subject) -> Result<Vec<Said>, Stop> {
    let Some(rates) = &subject.rates else { return Ok(Vec::new()) };
    let mut said = Vec::new();
    for (currency, rate) in &rates.quotes {
        let mut problems = Vec::new();
        if currency.chars().count() != 3 || !currency.chars().all(char::is_alphabetic) {
            problems.push(format!("'{currency}' is not a three-letter currency code"));
        } else if *currency == rates.base {
            let base = &rates.base;
            problems.push(format!("the set is quoted against {base}, so {base} cannot also be a quote in it"));
        }
        if !rate.is_positive() {
            problems.push(format!("the rate {rate} is not positive, so it cannot be divided by"));
        }
        let broken = (!problems.is_empty()).then(|| {
            (
                format!("Quote {currency} in {} is unusable: {}.", rates.label(), problems.join("; ")),
                "Correct the rate at its source and re-import the set, or remove the quote.".to_owned(),
            )
        });
        said.push((format!("{}:{currency}", rates.id), broken));
    }
    Ok(said)
}

fn quote_movement(subject: &Subject) -> Result<Vec<Said>, Stop> {
    let (Some(rates), Some(before)) = (&subject.rates, &subject.before) else { return Ok(Vec::new()) };
    let mut said = Vec::new();
    for (currency, now) in &rates.quotes {
        let Some(was) = before.quotes.get(currency).filter(|was| was.is_positive() && now.is_positive()) else {
            continue;
        };
        let share = now.minus(*was)?.over(*was)?.times(Num::HUNDRED)?;
        let broken = if share.abs().compare(Num::new(MOVE, 0))?.is_gt() {
            let direction = if share.is_positive() { "up" } else { "down" };
            let message = format!(
                "{currency} moved {direction} {}% against {} ({was} to {now}), beyond the {MOVE}% tolerance.",
                share.abs().round_even(1)?,
                before.label(),
            );
            let advice = "Check the figure against its source before pricing with it; \
                          a misplaced decimal looks exactly like this.";
            Some((message, advice.to_owned()))
        } else {
            None
        };
        said.push((format!("{}:{currency}", rates.id), broken));
    }
    Ok(said)
}

fn currency_coverage(subject: &Subject) -> Result<Vec<Said>, Stop> {
    let (Some(policy), Some(rates)) = (&subject.policy, &subject.rates) else { return Ok(Vec::new()) };
    if rates.quotes.is_empty() && rates.base.is_empty() {
        return Ok(Vec::new());
    }
    let roles = [
        (&policy.estimating_currency, "estimating"),
        (&policy.procurement_currency, "procurement"),
        (&policy.reporting_currency, "reporting"),
    ];
    let said = roles.into_iter().map(|(currency, role)| {
        let currency = currency.to_uppercase();
        let broken = if currency.is_empty() {
            Some((
                format!("The project has no {role} currency set."),
                format!("Choose a {role} currency in the project's FX policy."),
            ))
        } else if currency == rates.base || rates.quotes.contains_key(&currency) {
            None
        } else {
            Some((
                format!(
                    "The {role} currency {currency} is not quoted by {}, so figures in it cannot be converted.",
                    rates.label()
                ),
                format!("Record a rate for {currency} in that set, or change the {role} currency to one it quotes."),
            ))
        };
        (policy.project_id.0.clone(), broken)
    });
    Ok(said.collect())
}

fn pinned_set(subject: &Subject) -> Result<Vec<Said>, Stop> {
    let Some(policy) = subject.policy.as_ref().filter(|policy| policy.rate_mode == "pinned") else {
        return Ok(Vec::new());
    };
    let broken = match (&policy.pinned_rate_set_id, &subject.rates) {
        (None, _) => Some((
            "The project is set to use a pinned rate set but no set is named.".to_owned(),
            "Pick the rate set to pin to, or put the project back on live rates.",
        )),
        (Some(Id(pin)), Some(rates)) if rates.id == *pin => (!rates.locked).then(|| {
            (
                format!(
                    "The project is pinned to {}, but that set is not locked, \
                     so a refresh can still rewrite it and move the estimate.",
                    rates.label()
                ),
                "Lock the pinned rate set so the figures it produced can be reproduced.",
            )
        }),
        (Some(Id(pin)), _) => Some((
            format!("The pinned rate set {pin} could not be resolved, so the project cannot be priced."),
            "Pin to a rate set that is still on file, or put the project back on live rates.",
        )),
    };
    Ok(vec![(policy.project_id.0.clone(), broken.map(|(message, advice)| (message, advice.to_owned())))])
}

fn freshness(subject: &Subject) -> Result<Vec<Said>, Stop> {
    // A pin is there to keep old rates.
    let policy = subject.policy.as_ref().filter(|policy| policy.rate_mode != "pinned");
    let (Some(policy), Some(rates)) = (policy, &subject.rates) else { return Ok(Vec::new()) };
    let (Some(of), Some(at)) = (day(&rates.day), day(&subject.as_of)) else { return Ok(Vec::new()) };
    let (age, most) = (at.to_julian_day() - of.to_julian_day(), policy.max_rate_age_days);
    let broken = (age > most).then(|| {
        (
            format!(
                "The project is pricing against {}, which is {age} days old; the project tolerates {most}.",
                rates.label()
            ),
            "Refresh the rates, or raise the tolerance if the project genuinely works this way.".to_owned(),
        )
    });
    Ok(vec![(policy.project_id.0.clone(), broken)])
}

fn judge<'a>(project: &'a str, subject: &Subject) -> Result<Report<'a>, Stop> {
    let (mut results, mut errors, mut warnings) = (Vec::new(), Vec::new(), Vec::new());
    for rule in &RULES {
        for (element_ref, broken) in (rule.look)(subject)? {
            results.push((rule.severity, broken.is_none()));
            let Some((message, suggestion)) = broken else { continue };
            let finding = Finding {
                rule_id: rule.id,
                rule_name: rule.name,
                severity: rule.severity,
                category: rule.category,
                message,
                element_ref,
                suggestion,
            };
            let found = if rule.severity == Severity::Error { &mut errors } else { &mut warnings };
            found.push(finding);
        }
    }
    let verdict = Verdict::of(results.iter().copied())?;
    Ok(Report {
        project_id: project,
        status: verdict.status,
        score: verdict.score,
        checked: results.len(),
        errors,
        warnings,
    })
}

/// The set that this one took the place of: the same base and source, an earlier day.
async fn before(ctx: &Ctx, id: &str) -> Result<Option<Rates>, Stop> {
    let found: Option<Before> = sqlx::query_as(
        "SELECT b.id, b.base_currency, to_char(b.rate_date, 'YYYY-MM-DD') AS day, b.source, b.is_locked \
         FROM oe_fx_rate_set s JOIN oe_fx_rate_set b ON b.base_currency = s.base_currency AND b.source = s.source \
         AND b.rate_date < s.rate_date WHERE s.id = $1 ORDER BY b.rate_date DESC, b.fetched_at DESC LIMIT 1",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await?;
    let Some(set) = found else { return Ok(None) };
    let quotes: Vec<(String, Num)> =
        sqlx::query_as("SELECT currency::text, rate::text FROM oe_fx_rate_quote WHERE rate_set_id = $1")
            .bind(&set.id)
            .fetch_all(&ctx.pool)
            .await?;
    Ok(Some(Rates {
        id: set.id,
        base: set.base_currency,
        day: set.day,
        source: set.source,
        locked: set.is_locked,
        quotes: quotes.into_iter().collect(),
    }))
}

pub(crate) async fn validate(ctx: Ctx, _: Principal) -> Outcome {
    ctx.state.runs_as_shipped("fx")?;
    let project = ctx.project()?;
    let as_of = match ask::day(&ctx, "on_date")? {
        Some(day) => day.to_string(),
        None => sqlx::query_scalar("SELECT to_char(current_date, 'YYYY-MM-DD')").fetch_one(&ctx.pool).await?,
    };
    let policy: Option<Policy> = sqlx::query_as(
        "SELECT project_id, estimating_currency, procurement_currency, reporting_currency, rate_mode, \
         pinned_rate_set_id, max_rate_age_days FROM oe_fx_policy WHERE project_id = $1",
    )
    .bind(project)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let pin = policy.as_ref().filter(|policy| policy.rate_mode == "pinned");
    let pin = pin.and_then(|policy| Some(policy.pinned_rate_set_id.as_ref()?.0.as_str()));
    let resolved = resolve(&ctx, "EUR", Some(&as_of), pin).await?;
    let of = resolved.provenance;
    let before = match &of.rate_set_id {
        Some(id) => before(&ctx, id).await?,
        None => None,
    };
    let rates = Rates {
        id: of.rate_set_id.unwrap_or_default(),
        base: resolved.base,
        day: of.as_of.unwrap_or_default(),
        source: of.source,
        locked: of.is_locked,
        quotes: resolved.rates,
    };
    Reply::json(&judge(project, &Subject { as_of, policy, rates: Some(rates), before })?)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rates(day: &str, quotes: &[(&str, u128)]) -> Rates {
        Rates {
            id: day.to_owned(),
            base: "EUR".into(),
            day: day.into(),
            source: "ecb".into(),
            locked: false,
            quotes: quotes.iter().map(|(currency, rate)| ((*currency).to_owned(), Num::new(*rate, 2))).collect(),
        }
    }

    #[test]
    fn a_quote_that_moved_too_far() {
        let (new, old) = (rates("2026-02-01", &[("GBP", 90), ("USD", 150)]), rates("2026-01-01", &[("USD", 125)]));
        let subject = Subject { as_of: "2026-02-02".into(), policy: None, rates: Some(new), before: Some(old) };
        let report = judge("p", &subject).unwrap();
        assert_eq!((report.status, report.checked, report.errors.len()), ("warnings", 3, 0));
        assert_eq!(
            report.warnings[0].message,
            "USD moved up 20.0% against EUR rates for 2026-01-01 from ecb (1.25 to 1.50), beyond the 10% tolerance."
        );
    }

    #[test]
    fn old_rates_and_a_currency_without_one() {
        let policy = Policy {
            project_id: Id("p".into()),
            estimating_currency: "eur".into(),
            procurement_currency: "USD".into(),
            reporting_currency: "CHF".into(),
            rate_mode: "live".into(),
            pinned_rate_set_id: None,
            max_rate_age_days: 30,
        };
        let rates = Some(rates("2026-01-01", &[("USD", 125)]));
        let subject = Subject { as_of: "2026-02-01".into(), policy: Some(policy), rates, before: None };
        let report = judge("p", &subject).unwrap();
        let of = |list: &[Finding]| list.iter().map(|one| one.rule_id).collect::<Vec<_>>();
        assert_eq!(of(&report.errors), ["fx.policy_currency_coverage"]);
        assert_eq!(of(&report.warnings), ["fx.rate_freshness"]);
    }
}
