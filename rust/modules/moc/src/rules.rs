//! The rule set `moc`, as `moc/validators.py` has it.

use oe_core::{
    Stop,
    num::Num,
    rules::{Fail, Found, RuleSet},
    text::py_strip,
};

pub(crate) struct Line {
    pub cost: Num,
    pub currency: String,
    pub mitigation: String,
}

/// The entry as it will be after the write.
pub(crate) struct Subject {
    pub id: String,
    pub status: &'static str,
    pub previous: Option<String>,
    pub risk_level: String,
    pub cost: Num,
    pub currency: String,
    /// `None` where Python does not judge the delta.
    pub days: Option<i64>,
    pub decision_notes: String,
    pub impacts: Vec<Line>,
}

pub(crate) static RULES: RuleSet<Subject> = RuleSet {
    name: "moc",
    checks: &[
        ("moc.schedule_days_sane", schedule_days_sane),
        ("moc.currency_stated", currency_stated),
        ("moc.cost_matches_impacts", cost_matches_impacts),
        ("moc.high_risk_mitigated", high_risk_mitigated),
        ("moc.decline_reason_recorded", decline_reason_recorded),
    ],
};

const MOST_DAYS: i64 = 3650;

fn code(currency: &str) -> String {
    py_strip(currency).to_uppercase()
}

fn schedule_days_sane(subject: &Subject) -> Found {
    Ok(match subject.days.filter(|days| !(-MOST_DAYS..=MOST_DAYS).contains(days)) {
        Some(days) => vec![
            Fail::new("value_in_range", &subject.id)
                .with("field", "schedule_delta_days")
                .with("value", days)
                .with("low", -MOST_DAYS)
                .with("high", MOST_DAYS),
        ],
        None => Vec::new(),
    })
}

fn currency_stated(subject: &Subject) -> Found {
    let carries = !subject.cost.is_zero() || subject.impacts.iter().any(|line| !line.cost.is_zero());
    if !carries {
        return Ok(Vec::new());
    }
    let header = code(&subject.currency);
    if header.is_empty() {
        return Ok(vec![Fail::new("currency_present", &subject.id).warning()]);
    }
    let mut codes: Vec<String> =
        subject.impacts.iter().map(|line| code(&line.currency)).filter(|found| !found.is_empty()).collect();
    if codes.iter().all(|found| *found == header) {
        return Ok(Vec::new());
    }
    codes.push(header);
    codes.sort();
    codes.dedup();
    Ok(vec![Fail::new("currency_consistent", &subject.id).with("currencies", codes.join(", ")).warning()])
}

fn cost_matches_impacts(subject: &Subject) -> Found {
    let mut total = Num::ZERO;
    for line in &subject.impacts {
        total = total.plus(line.cost)?;
    }
    if subject.cost.is_zero() || total.is_zero() {
        return Ok(Vec::new());
    }
    let found = Fail::total(&subject.id, "MoC", subject.cost, total, &code(&subject.currency))?;
    Ok(found.map(Fail::warning).into_iter().collect())
}

fn high_risk_mitigated(subject: &Subject) -> Found {
    let accepting = subject.status == "accepted" && subject.previous.as_deref() != Some("accepted");
    let high = matches!(subject.risk_level.as_str(), "high" | "critical");
    let mitigated = subject.impacts.iter().any(|line| !py_strip(&line.mitigation).is_empty());
    Ok(if accepting && high && !mitigated {
        vec![Fail::new("high_risk_unmitigated", &subject.id).with("risk_level", &subject.risk_level)]
    } else {
        Vec::new()
    })
}

fn decline_reason_recorded(subject: &Subject) -> Found {
    let declining = subject.status == "declined" && subject.previous.as_deref() != Some("declined");
    Ok(if declining && py_strip(&subject.decision_notes).is_empty() {
        vec![Fail::new("decline_reason_missing", &subject.id)]
    } else {
        Vec::new()
    })
}

/// A stored amount as the rules take it.
pub(crate) fn amount(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("an amount that is no number"))
}
