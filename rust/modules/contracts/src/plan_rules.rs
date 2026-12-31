//! `PAYMENT_PLAN_RULES` (validators.py:1660) one by one, in the order of registration. The words are
//! those of the module's messages; only the findings are listed, as the route does.

use std::cmp::Ordering;

use oe_core::{Amounts, Ctx, Stop, Texts, num::Num};
use serde_json::{Map, Value, json};

pub(crate) struct Instalment {
    pub id: String,
    pub label: String,
    pub kind: String,
    pub trigger: String,
    pub status: String,
    pub amount: Num,
    /// The name of the linked activity, or its id.
    pub activity: Option<String>,
    pub completed: bool,
    pub client_visible: bool,
}

pub(crate) struct Plan {
    pub id: String,
    pub status: String,
    pub currency: String,
    pub total: Num,
    pub scheduled: Num,
    pub subdivision: Option<String>,
    pub instalments: Vec<Instalment>,
}

struct Report {
    texts: Texts,
    amounts: Amounts,
    found: Vec<Value>,
}

impl Report {
    /// `_ClaimRule._result` for a rule that failed. `key` and `suggestion` are under `payment_plan.`.
    fn add(
        &mut self,
        (rule, severity): (&str, &str),
        element: &str,
        (key, suggestion): (&str, &str),
        params: &[(&str, String)],
    ) -> Result<(), Stop> {
        let values: Vec<(&str, &str)> = params.iter().map(|(name, value)| (*name, value.as_str())).collect();
        let details: Map<String, Value> =
            params.iter().map(|(name, value)| ((*name).to_owned(), json!(value))).collect();
        self.found.push(json!({
            "rule_id": format!("payment_plan.{rule}"),
            "severity": severity,
            "message": self.texts.say(&format!("payment_plan.{key}"), &values)?,
            "element_ref": element,
            "suggestion": self.texts.say(&format!("payment_plan.{suggestion}"), &[])?,
            "details": details,
        }));
        Ok(())
    }

    fn plain(&mut self, rule: (&str, &str), element: &str, params: &[(&str, String)]) -> Result<(), Stop> {
        let (key, suggestion) = (format!("{}.fail", rule.0), format!("{}.suggestion", rule.0));
        self.add(rule, element, (&key, &suggestion), params)
    }

    fn amount(&self, value: Num, currency: &str) -> Result<String, Stop> {
        self.amounts.say(value, currency, None)
    }
}

/// More than `_MONEY_EPSILON`.
fn over(one: Num, other: Num) -> Result<bool, Stop> {
    Ok(one.minus(other)?.compare(Num::new(1, 2))? == Ordering::Greater)
}

/// `payment_plan.total_within_contract` (validators.py:1440) and `payment_plan.percent_sum` (1466).
fn sums(report: &mut Report, plan: &Plan) -> Result<(), Stop> {
    if plan.instalments.is_empty() || plan.total.compare(Num::ZERO)? != Ordering::Greater {
        return Ok(());
    }
    let scheduled = report.amount(plan.scheduled, &plan.currency)?;
    let total = report.amount(plan.total, &plan.currency)?;
    if over(plan.scheduled, plan.total)? {
        let params = [("scheduled", scheduled.clone()), ("total", total.clone())];
        report.plain(("total_within_contract", "error"), &plan.id, &params)?;
    }
    if over(plan.total, plan.scheduled)? {
        let share = plan.scheduled.times(Num::HUNDRED)?.over(plan.total)?.round_even(2)?.to_string();
        let share = if share.contains('.') { share.trim_end_matches('0').trim_end_matches('.') } else { &share };
        let params = [("percent", share.to_owned()), ("scheduled", scheduled), ("total", total)];
        report.plain(("percent_sum", "warning"), &plan.id, &params)?;
    }
    Ok(())
}

/// `payment_plan.completion_trigger_linked` (validators.py:1497).
fn unlinked(report: &mut Report, plan: &Plan) -> Result<(), Stop> {
    for one in &plan.instalments {
        let driven = matches!(one.trigger.as_str(), "completion" | "approval");
        if driven && one.status == "pending" && one.activity.is_none() {
            let trigger = report.texts.say(&format!("payment_plan.triggers.{}", one.trigger), &[])?;
            let params = [("milestone", one.label.clone()), ("trigger", trigger)];
            report.plain(("completion_trigger_linked", "warning"), &one.id, &params)?;
        }
    }
    Ok(())
}

/// `payment_plan.schedule_done_plan_pending` (validators.py:1533).
fn waiting(report: &mut Report, plan: &Plan) -> Result<(), Stop> {
    for one in &plan.instalments {
        let Some(activity) = one.activity.as_ref().filter(|_| one.completed) else { continue };
        if one.status == "pending" {
            let params = [("milestone", activity.clone()), ("instalment", one.label.clone())];
            report.plain(("schedule_done_plan_pending", "warning"), &one.id, &params)?;
        }
    }
    Ok(())
}

/// `payment_plan.client_visible_requires_active` (validators.py:1566).
fn shown(report: &mut Report, plan: &Plan) -> Result<(), Stop> {
    if matches!(plan.status.as_str(), "active" | "completed") {
        return Ok(());
    }
    for one in plan.instalments.iter().filter(|one| one.client_visible) {
        let params = [("milestone", one.label.clone()), ("status", plan.status.clone())];
        report.plain(("client_visible_requires_active", "error"), &one.id, &params)?;
    }
    Ok(())
}

/// One row of `DEPOSIT_LIMITS` (payment_plan.py:187).
struct Limit {
    jurisdiction: &'static str,
    currency: &'static str,
    reference: &'static str,
    source_url: &'static str,
    exemption: &'static str,
    applies_above: Option<u128>,
}

const CHECKED_ON: &str = "2026-10-05";

const LIMITS: [Limit; 5] = [
    Limit {
        jurisdiction: "US-CA",
        currency: "USD",
        reference: "Cal. Bus. & Prof. Code 7159.5(a)(3)",
        source_url: "https://leginfo.legislature.ca.gov/faces/codes_displaySection.xhtml?lawCode=BPC&sectionNum=7159.5",
        exemption: "Does not apply to a contractor who furnishes approved performance and payment bonds or uses \
                    joint control (7159.5(a)(8)).",
        applies_above: Some(500),
    },
    Limit {
        jurisdiction: "US-MD",
        currency: "USD",
        reference: "Md. Code, Bus. Reg. 8-617",
        source_url: "https://mgaleg.maryland.gov/mgawebsite/Laws/StatuteText?article=gbr&section=8-617&enactments=false",
        exemption: "",
        applies_above: None,
    },
    Limit {
        jurisdiction: "US-MA",
        currency: "USD",
        reference: "Mass. Gen. Laws c.142A s.2",
        source_url: "https://malegislature.gov/Laws/GeneralLaws/PartI/TitleXX/Chapter142A/Section2",
        exemption: "A deposit may also cover the cost of special-order materials, when that is higher.",
        applies_above: Some(1000),
    },
    Limit {
        jurisdiction: "AU-NSW",
        currency: "AUD",
        reference: "Home Building Act 1989 (NSW) s.8",
        source_url: "https://www.nsw.gov.au/housing-and-construction/building-or-renovating-a-home/preparing/contracts",
        exemption: "",
        applies_above: None,
    },
    Limit {
        jurisdiction: "AU-VIC",
        currency: "AUD",
        reference: "Domestic Building Contracts Act 1995 (Vic) s.11",
        source_url: "https://www.consumer.vic.gov.au/licensing-and-registration/builders-and-tradespeople/\
                     running-your-business/deposits-and-payments",
        exemption: "Moving into regulations by 2026-12-01 under the 2025 amendment act; review then.",
        applies_above: None,
    },
];

/// `DepositLimit.ceiling`: the share of the price to the cent, or the fixed amount where that is less.
fn ceiling(limit: &Limit, price: Num) -> Result<Num, Stop> {
    let third = || Num::HUNDRED.over(Num::new(3, 0));
    let percent = match limit.jurisdiction {
        "US-MD" | "US-MA" => third()?,
        "AU-VIC" if price.compare(Num::new(20_000, 0))? != Ordering::Less => Num::new(5, 0),
        _ => Num::new(10, 0),
    };
    let share = price.times(percent)?.over(Num::HUNDRED)?.round(2)?;
    let fixed = Num::new(1000, 0);
    Ok(if limit.jurisdiction == "US-CA" && fixed.compare(share)? == Ordering::Less { fixed } else { share })
}

/// `payment_plan.consumer_deposit_cap` (validators.py:1597) with `check_deposit` (payment_plan.py:270).
fn deposit(report: &mut Report, plan: &Plan) -> Result<(), Stop> {
    let code = plan.subdivision.as_deref().unwrap_or("").trim().to_ascii_uppercase();
    let Some(limit) = LIMITS.iter().find(|limit| limit.jurisdiction == code) else { return Ok(()) };
    let mut asked = None;
    for one in plan.instalments.iter().filter(|one| one.kind == "deposit") {
        asked = Some(asked.unwrap_or(Num::ZERO).plus(one.amount)?);
    }
    let Some(asked) = asked else { return Ok(()) };
    let source = [
        ("jurisdiction", limit.jurisdiction.to_owned()),
        ("reference", limit.reference.to_owned()),
        ("source_url", limit.source_url.to_owned()),
        ("checked_on", CHECKED_ON.to_owned()),
        ("verified", "False".to_owned()),
    ];
    let below = match limit.applies_above {
        Some(above) => plan.total.compare(Num::new(above, 0))? != Ordering::Greater,
        None => false,
    };
    let unchecked = if plan.currency.to_ascii_uppercase() != limit.currency {
        Some("consumer_deposit_cap.other_currency.fail")
    } else if below {
        Some("consumer_deposit_cap.below_threshold.fail")
    } else {
        None
    };
    if let Some(key) = unchecked {
        let mut params = vec![("currency", plan.currency.clone()), ("limit_currency", limit.currency.to_owned())];
        params.extend(source);
        let keys = (key, "consumer_deposit_cap.unchecked.suggestion");
        return report.add(("consumer_deposit_cap", "info"), &plan.id, keys, &params);
    }
    let most = ceiling(limit, plan.total)?;
    if asked.compare(most)? != Ordering::Greater {
        return Ok(());
    }
    let mut params = vec![
        ("deposit", report.amount(asked, &plan.currency)?),
        ("ceiling", report.amount(most, &plan.currency)?),
        ("exemption", limit.exemption.to_owned()),
    ];
    params.extend(source);
    report.plain(("consumer_deposit_cap", "warning"), &plan.id, &params)
}

pub(crate) fn findings(ctx: &Ctx, plan: &Plan) -> Result<Vec<Value>, Stop> {
    // A pack that adds, replaces or switches off a rule of the set leaves it to Python.
    ctx.state.runs_as_shipped("payment_plan")?;
    let mut report =
        Report { texts: ctx.texts("modules/contracts/messages")?, amounts: ctx.amounts()?, found: Vec::new() };
    sums(&mut report, plan)?;
    unlinked(&mut report, plan)?;
    waiting(&mut report, plan)?;
    shown(&mut report, plan)?;
    deposit(&mut report, plan)?;
    Ok(report.found)
}
