//! One application with everything that hangs on it, and what the funding rules say about it.

use std::cmp::Ordering;

use oe_core::{Ctx, Outcome, Principal, Reply, Severity, Stop, Texts, ask, json::record, language::SUPPORTED, moment};
use oe_core::{num::Num, num::Plain, text::py_strip};
use serde::Serialize;
use serde_json::Value;

use crate::{Record, Summary, amount, application, obligation, rows, shaped, stored, sums, text, today};

const WORDS: &str = "modules/funding/messages";

#[derive(Serialize)]
struct Detail {
    application: Record,
    programme: Option<Record>,
    disbursements: Vec<Record>,
    proofs_of_use: Vec<Record>,
    obligations: Vec<Record>,
    cost_allocations: Vec<Record>,
    summary: Summary,
    findings: Vec<Finding>,
}

#[derive(Serialize)]
struct Finding {
    rule_id: &'static str,
    rule_name: &'static str,
    severity: Severity,
    category: &'static str,
    passed: bool,
    message: String,
    element_ref: String,
    suggestion: Option<String>,
}

/// The language of the findings. Unlike the amounts in them it is not that of `Accept-Language`.
pub fn locale(ctx: &Ctx) -> Result<&'static str, Stop> {
    let asked = ask::text(ctx, "locale", 0, 10)?.unwrap_or("en");
    SUPPORTED.iter().copied().find(|known| *known == asked).ok_or(Stop::Forward("a language with no texts of its own"))
}

/// The first ten characters, when they have the shape of a day. The calendar is not asked.
fn day_of(row: &Record, name: &str) -> Result<String, Stop> {
    let value = py_strip(text(row, name));
    let first: String = value.chars().take(10).collect();
    if !first.is_ascii() {
        return Err(Stop::Forward("a day in other letters"));
    }
    let shape = |(at, one): (usize, u8)| if at == 4 || at == 7 { one == b'-' } else { one.is_ascii_digit() };
    Ok(if first.len() == 10 && first.bytes().enumerate().all(shape) { first } else { String::new() })
}

/// `format(value.normalize(), "f")` of a number above zero.
fn short(value: Num) -> String {
    let shown = Plain(value).to_string();
    if shown.contains('.') { shown.trim_end_matches('0').trim_end_matches('.').to_owned() } else { shown }
}

fn above_zero(value: Num) -> Result<bool, Stop> {
    Ok(value.compare(Num::ZERO)? == Ordering::Greater)
}

/// Whether the number is more than a cent, or a hundredth of a percent, over nothing.
fn counts(value: Num) -> Result<bool, Stop> {
    Ok(value.compare(Num::new(1, 2))? == Ordering::Greater)
}

fn flag(row: &Record, name: &str) -> bool {
    row.get(name) == Some(&Value::Bool(true))
}

fn or_dash(day: &str) -> &str {
    if day.is_empty() { "-" } else { day }
}

#[derive(sqlx::FromRow)]
struct Peer {
    status: String,
    approved: String,
    requested: String,
    cap: Option<String>,
}

const PEERS: &str = "SELECT a.status, a.approved_amount::text AS approved, a.requested_amount::text AS requested, \
     p.aid_intensity_cap_percent::text AS cap FROM oe_funding_application a \
     LEFT JOIN oe_funding_programme p ON p.id = a.programme_id WHERE a.project_id = $1 ORDER BY a.code";

/// The rows the rules look at, as they are stored.
struct Checked<'a> {
    ctx: &'a Ctx,
    words: Texts,
    application: &'a Record,
    programme: Option<&'a Record>,
    today: &'a str,
}

/// A rule: its id, its name, how grave it is and of what kind.
type Rule = (&'static str, &'static str, Severity, &'static str);

const PERIOD: Rule =
    ("funding.costs_fall_in_the_award_period", "Costs Fall In The Award Period", Severity::Error, "compliance");
const CUMULATION: Rule = (
    "funding.cumulation_within_aid_intensity",
    "Cumulation Stays Within The Aid Intensity",
    Severity::Warning,
    "compliance",
);
const START: Rule =
    ("funding.measure_starts_after_application", "Measure Starts After The Application", Severity::Error, "compliance");
const OWN_SHARE: Rule = ("funding.own_share_is_covered", "Own Share Is Covered", Severity::Warning, "consistency");
const PROOF: Rule = ("funding.proof_of_use_is_on_time", "Proof Of Use Is On Time", Severity::Warning, "completeness");

impl Checked<'_> {
    /// The result of a rule. `said` is the end of the key of its message and the values in it, and
    /// `advice` the end of the key of its suggestion.
    fn found(
        &self,
        rule: Rule,
        element_ref: &str,
        passed: bool,
        said: Option<(&str, &[(&str, &str)])>,
        advice: &str,
    ) -> Result<Finding, Stop> {
        let (rule_id, rule_name, severity, category) = rule;
        let (message, suggestion) = match said {
            None => (self.words.say("common.ok", &[])?, None),
            Some((key, values)) => (
                self.words.say(&format!("{rule_id}.{key}"), values)?,
                Some(self.words.say(&format!("{rule_id}.{advice}"), &[])?),
            ),
        };
        let element_ref = element_ref.to_owned();
        Ok(Finding { rule_id, rule_name, severity, category, passed, message, element_ref, suggestion })
    }

    fn name(&self) -> &str {
        let code = text(self.application, "code");
        if code.is_empty() { text(self.application, "id") } else { code }
    }

    fn base(&self) -> Result<Num, Stop> {
        amount(text(self.application, "eligible_cost_base"))
    }

    fn period(&self, draws: &[Record], found: &mut Vec<Finding>) -> Result<(), Stop> {
        let opens = day_of(self.application, "award_period_start")?;
        let closes = day_of(self.application, "award_period_end")?;
        if opens.is_empty() && closes.is_empty() {
            return Ok(());
        }
        for draw in draws.iter().filter(|draw| !matches!(text(draw, "status"), "" | "draft")) {
            let (from, to) = (day_of(draw, "period_from")?, day_of(draw, "period_to")?);
            if from.is_empty() && to.is_empty() {
                continue;
            }
            let before = !opens.is_empty() && !from.is_empty() && from < opens;
            let after = !closes.is_empty() && !to.is_empty() && to > closes;
            let fault = match (before, after) {
                (true, true) => "spans",
                (true, false) => "before",
                (false, true) => "after",
                (false, false) => "",
            };
            let number = draw.get("sequence").and_then(Value::as_i64).filter(|number| *number != 0);
            let label = match text(draw, "code") {
                "" => number.map_or_else(String::new, |number| number.to_string()),
                code => code.to_owned(),
            };
            let values =
                [("draw", label.as_str()), ("period_start", or_dash(&opens)), ("period_end", or_dash(&closes))];
            let said = (!fault.is_empty()).then_some((fault, values.as_slice()));
            found.push(self.found(PERIOD, text(draw, "id"), said.is_none(), said, "suggestion")?);
        }
        Ok(())
    }

    fn cumulation(&self, peers: &[Peer], found: &mut Vec<Finding>) -> Result<(), Stop> {
        let mut lowest: Option<Num> = None;
        let mut public = Num::ZERO;
        for peer in peers {
            let cap = stored(peer.cap.as_deref().unwrap_or("0"))?;
            let lower = match lowest {
                Some(least) => cap.compare(least)? == Ordering::Less,
                None => true,
            };
            if above_zero(cap)? && lower {
                lowest = Some(cap);
            }
            if !matches!(peer.status.as_str(), "withdrawn" | "rejected") {
                let approved = amount(&peer.approved)?;
                public = public.plus(if approved.is_zero() { amount(&peer.requested)? } else { approved })?;
            }
        }
        let base = self.base()?;
        let Some(cap) = lowest else { return Ok(()) };
        if !above_zero(base)? {
            return Ok(());
        }
        let intensity = public.times(Num::new(100, 0))?.over(base)?.round_even(2)?;
        let passed = !counts(intensity.minus(cap)?)?;
        let (shown, cap, count) = (Plain(intensity).to_string(), short(cap), peers.len().to_string());
        let values = [("intensity", shown.as_str()), ("cap", cap.as_str()), ("count", count.as_str())];
        let said = (!passed).then_some(("fail", values.as_slice()));
        found.push(self.found(CUMULATION, text(self.application, "project_id"), passed, said, "suggestion")?);
        Ok(())
    }

    fn start(&self, found: &mut Vec<Finding>) -> Result<(), Stop> {
        if self.programme.is_some_and(|programme| !flag(programme, "requires_application_before_start")) {
            return Ok(());
        }
        let start = day_of(self.application, "measure_start_on")?;
        let filed = day_of(self.application, "submitted_on")?;
        if start.is_empty() || filed.is_empty() {
            return Ok(());
        }
        let early = start < filed;
        let permitted = flag(self.application, "early_start_approved");
        let values = [("start", start.as_str()), ("filed", filed.as_str())];
        let (said, advice) = if early && !permitted {
            (Some(("fail", values.as_slice())), "suggestion")
        } else if early && text(self.application, "early_start_reference").is_empty() {
            (Some(("unevidenced", &values[..1])), "evidence")
        } else {
            (None, "")
        };
        found.push(self.found(START, self.name(), !early || permitted, said, advice)?);
        Ok(())
    }

    fn own_share(&self, found: &mut Vec<Finding>) -> Result<(), Stop> {
        let Some(programme) = self.programme else { return Ok(()) };
        let (rate, base) = (amount(text(programme, "own_share_percent"))?, self.base()?);
        if !above_zero(rate)? || !above_zero(base)? {
            return Ok(());
        }
        let required = base.times(rate)?.over(Num::new(100, 0))?.round_even(2)?;
        let recorded = amount(text(self.application, "own_share_amount"))?;
        if !counts(required.minus(recorded)?)? {
            found.push(self.found(OWN_SHARE, self.name(), true, None, "")?);
            return Ok(());
        }
        let (amounts, currency) = (self.ctx.amounts()?, text(self.application, "currency"));
        let (required, recorded) = (amounts.say(required, currency, None)?, amounts.say(recorded, currency, None)?);
        let rate = short(rate);
        let values = [("required", required.as_str()), ("recorded", recorded.as_str()), ("rate", rate.as_str())];
        found.push(self.found(OWN_SHARE, self.name(), false, Some(("fail", values.as_slice())), "suggestion")?);
        Ok(())
    }

    fn proof(&self, proofs: &[Record], found: &mut Vec<Finding>) -> Result<(), Stop> {
        if text(self.application, "status") != "approved" {
            return Ok(());
        }
        let (ended, today) = (day_of(self.application, "award_period_end")?, self.today);
        if ended.is_empty() || today.is_empty() || *today <= *ended {
            return Ok(());
        }
        let mut finals = proofs.iter().filter(|proof| matches!(text(proof, "kind"), "" | "final")).peekable();
        if finals.peek().is_none() {
            let values = [("period_end", ended.as_str())];
            found.push(self.found(PROOF, self.name(), false, Some(("missing", values.as_slice())), "suggestion")?);
        }
        for proof in finals {
            let (due, submitted) = (day_of(proof, "due_on")?, day_of(proof, "submitted_on")?);
            let arrived = if submitted.is_empty() { today } else { submitted.as_str() };
            let late = !due.is_empty() && text(proof, "status") != "accepted" && *arrived > *due;
            let values = [("due", due.as_str()), ("submitted", arrived)];
            let key = if submitted.is_empty() { "overdue" } else { "late" };
            let said = late.then_some((key, values.as_slice()));
            found.push(self.found(PROOF, text(proof, "id"), !late, said, "suggestion")?);
        }
        Ok(())
    }
}

pub async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let id = application(&ctx, &user).await?;
    let (today, locale) = (today(&ctx)?, locale(&ctx)?);
    ctx.state.runs_as_shipped("funding")?;
    let head = rows(&ctx, applications_of!("WHERE t.id = $1"), id).await?;
    let head = head.first().ok_or(Stop::Forward("no such application"))?;
    let row = record(head)?;
    let programme = rows(&ctx, programmes_of!("WHERE t.id = $1"), text(&row, "programme_id")).await?;
    let draws = rows(&ctx, disbursements_of!("WHERE t.application_id = $1 ORDER BY t.sequence"), id).await?;
    let proofs = rows(&ctx, proofs_of!("WHERE t.application_id = $1 ORDER BY t.due_on"), id).await?;
    let duties = rows(&ctx, obligations_of!("WHERE t.application_id = $1 ORDER BY t.due_on"), id).await?;
    let shares = rows(&ctx, allocations_of!("WHERE t.application_id = $1 ORDER BY t.cost_group"), id).await?;
    let peers: Vec<Peer> = sqlx::query_as(PEERS).bind(text(&row, "project_id")).fetch_all(&ctx.pool).await?;
    let summary = sums(&ctx, id, &today).await?;

    let raw = |rows: &[String]| rows.iter().map(|row| record(row)).collect::<Result<Vec<Record>, Stop>>();
    let shown = |rows: &[String]| rows.iter().map(|row| shaped(row)).collect::<Result<Vec<Record>, Stop>>();
    let stored_programme = programme.first().map(|row| record(row)).transpose()?;
    let checked = Checked {
        ctx: &ctx,
        words: ctx.texts_in(WORDS, locale)?,
        application: &row,
        programme: stored_programme.as_ref(),
        today: &today,
    };
    // In the order of the ids of the rules.
    let mut findings = Vec::new();
    checked.period(&raw(&draws)?, &mut findings)?;
    checked.cumulation(&peers, &mut findings)?;
    checked.start(&mut findings)?;
    checked.own_share(&mut findings)?;
    checked.proof(&raw(&proofs)?, &mut findings)?;

    Reply::json(&Detail {
        application: shaped(head)?,
        programme: programme.first().map(|row| shaped(row)).transpose()?,
        disbursements: shown(&draws)?,
        proofs_of_use: shown(&proofs)?,
        obligations: duties.iter().map(|row| obligation(row, &today)).collect::<Result<_, _>>()?,
        cost_allocations: shown(&shares)?,
        summary,
        findings,
    })
}
