//! The checks of the rule set `framework_agreement`, `validators.py` of the module. Those that look
//! at a quote or an issue find nothing in what is answered here.

use oe_core::{Ctx, Fail, Found, RuleSet, Stop, num::Num};
use serde::Serialize;

pub struct OrderLine {
    pub code: String,
    pub quantity: Num,
    pub measured: Option<Num>,
}

pub struct Cap {
    pub exceeded: bool,
    pub threshold_reached: bool,
    pub total_after: Num,
    pub cap: Num,
    pub headroom_before: Num,
    pub pct_after: Num,
}

#[derive(Default)]
pub struct Subject {
    pub agreement: String,
    pub currency: String,
    pub order_currency: String,
    pub lines: Vec<OrderLine>,
    pub cap: Option<Cap>,
    /// Code, quantity ordered and greatest quantity of the items ordered beyond it.
    pub over_max: Vec<(String, String, String)>,
    /// Days left and the share ordered of a minimum that is at risk.
    pub min_risk: Option<(i32, String)>,
    /// Years of the term, the most the law allows and where it says so.
    pub term: Option<(Num, i64, String)>,
}

static RULES: RuleSet<Subject> = RuleSet {
    name: "framework_agreement",
    checks: &[
        ("framework_agreement.item_not_in_agreement", nothing),
        ("framework_agreement.rate_deviates", nothing),
        ("framework_agreement.order_outside_validity", nothing),
        ("framework_agreement.rate_period_gap", nothing),
        ("framework_agreement.escalation_unresolved", nothing),
        ("framework_agreement.cap_exceeded", cap_exceeded),
        ("framework_agreement.cap_threshold", cap_threshold),
        ("framework_agreement.item_max_qty", item_max_qty),
        ("framework_agreement.min_at_risk", min_at_risk),
        ("framework_agreement.currency_mismatch", currency_mismatch),
        ("framework_agreement.adjustment_unknown", nothing),
        ("framework_agreement.direct_claim", nothing),
        ("framework_agreement.duplicate_item", nothing),
        ("framework_agreement.measured_over_ordered", measured_over_ordered),
        ("framework_agreement.term_over_legal_max", term_over_legal_max),
    ],
};

#[derive(Serialize)]
pub struct Note {
    rule_id: String,
    code: String,
    severity: oe_core::Severity,
    message: String,
    suggestion: Option<String>,
    element_ref: String,
}

pub fn check(ctx: &Ctx, subject: &Subject) -> Result<Vec<Note>, Stop> {
    let found = RULES.report(ctx, ctx.language, subject)?;
    Ok(found
        .into_iter()
        .map(|finding| {
            let key = finding.rule_id.rsplit('.').next().unwrap_or_default();
            Note {
                code: format!("FWK_{}", key.to_ascii_uppercase()),
                rule_id: finding.rule_id,
                severity: finding.severity,
                message: finding.message,
                suggestion: finding.suggestion,
                element_ref: finding.element_ref,
            }
        })
        .collect())
}

fn nothing(_: &Subject) -> Found {
    Ok(Vec::new())
}

fn cap_exceeded(subject: &Subject) -> Found {
    let over = subject.cap.as_ref().filter(|cap| cap.exceeded);
    let fail = |cap: &Cap| {
        Fail::new("cap_exceeded", "cap")
            .with_amount("total", cap.total_after, &subject.currency)
            .with_amount("cap", cap.cap, &subject.currency)
            .with_amount("headroom", cap.headroom_before, &subject.currency)
    };
    Ok(over.map(fail).into_iter().collect())
}

fn cap_threshold(subject: &Subject) -> Found {
    let near = subject.cap.as_ref().filter(|cap| !cap.exceeded && cap.threshold_reached);
    Ok(near.map(|cap| Fail::new("cap_threshold", "cap").with("pct", cap.pct_after)).into_iter().collect())
}

fn item_max_qty(subject: &Subject) -> Found {
    let fail = |(code, quantity, most): &(String, String, String)| {
        Fail::new("item_max_qty", code).with("code", code).with("qty", quantity).with("max", most)
    };
    Ok(subject.over_max.iter().map(fail).collect())
}

fn min_at_risk(subject: &Subject) -> Found {
    let fail = |(days, pct): &(i32, String)| Fail::new("min_at_risk", "minimum").with("days", days).with("pct", pct);
    Ok(subject.min_risk.iter().map(fail).collect())
}

fn currency_mismatch(subject: &Subject) -> Found {
    let (agreement, order) = (&subject.currency, &subject.order_currency);
    if agreement.is_empty() || order.is_empty() || agreement == order {
        return Ok(Vec::new());
    }
    Ok(vec![Fail::new("currency_mismatch", "currency").with("cur", order).with("agr", agreement)])
}

fn measured_over_ordered(subject: &Subject) -> Found {
    let mut found = Vec::new();
    for line in &subject.lines {
        let Some(measured) = line.measured else { continue };
        if measured.compare(line.quantity)?.is_gt() {
            let fail = Fail::new("measured_over_ordered", &line.code).with("m", measured);
            found.push(fail.with("o", line.quantity).with("code", &line.code));
        }
    }
    Ok(found)
}

fn term_over_legal_max(subject: &Subject) -> Found {
    let Some((years, most, source)) = &subject.term else { return Ok(Vec::new()) };
    let limit = Num::new(u128::from(most.unsigned_abs()), 0);
    if !years.compare(limit)?.is_gt() {
        return Ok(Vec::new());
    }
    Ok(vec![Fail::new("term_over_legal_max", "term").with("years", years).with("max", most).with("source", source)])
}
