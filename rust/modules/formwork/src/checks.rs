//! The `formwork` rules over one assignment or over all of a project, `validators.py`. Their words are in the code
//! there; only the amount in them is written in the language of the answer.

use std::collections::{BTreeMap, BTreeSet};

use oe_core::{
    Change, Ctx, Events, History, Principal, Reply, Severity, Stop, Verdict, Written,
    num::Num,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::{
    records,
    summary::{Turn, number, turn},
};

const WASTE_MOST: Num = Num::new(15, 0);
const DRIFT_MOST: Num = Num::new(5, 2);

#[derive(Serialize)]
struct Finding {
    rule_id: String,
    severity: Severity,
    category: &'static str,
    message: String,
    key: String,
    element_ref: Option<String>,
    suggestion: String,
    context: Value,
}

#[derive(Serialize)]
struct Report<'a> {
    target_type: &'static str,
    target_id: &'a str,
    status: &'static str,
    error_count: u32,
    warning_count: u32,
    info_count: u32,
    passed_count: usize,
    findings: Vec<Finding>,
    unsupported_rule_sets: [&'static str; 0],
}

#[derive(FromRow)]
struct Assignment {
    id: Id,
    formwork_system_id: Id,
    boq_position_id: Option<Id>,
    area: String,
    reuse_count: i32,
    waste: String,
    total: String,
    notes: Option<String>,
    name: String,
    unit_rate: String,
    labour_rate: String,
    reuses_max: i32,
    strip_time_days: i32,
    currency: String,
}

/// A zero of the database without its decimals, as Python hands it to the rules.
fn plain(text: &str) -> Result<Num, Stop> {
    let value = number(text)?;
    Ok(if value.is_zero() { Num::ZERO } else { value })
}

fn label(row: &Assignment) -> String {
    let (name, notes) = (py_strip(&row.name), py_strip(row.notes.as_deref().unwrap_or_default()));
    match (name.is_empty(), notes.is_empty()) {
        (false, false) => format!("{name} ({notes})"),
        (false, true) => name.to_owned(),
        (true, false) => notes.to_owned(),
        (true, true) => row.id.0.clone(),
    }
}

/// What is wrong: the message, the advice and the numbers in them.
type Broken = Option<(String, String, Value)>;

struct Found<'a> {
    element: Option<&'a str>,
    results: Vec<(Severity, bool)>,
    findings: Vec<Finding>,
}

impl Found<'_> {
    fn tell(&mut self, rule: &str, severity: Severity, category: &'static str, broken: Broken) {
        self.results.push((severity, broken.is_none()));
        if let Some((message, suggestion, context)) = broken {
            self.findings.push(Finding {
                rule_id: format!("formwork.{rule}"),
                severity,
                category,
                message,
                key: format!("formwork.validation.formwork.{rule}"),
                element_ref: self.element.map(str::to_owned),
                suggestion,
                context,
            });
        }
    }

    fn report<'r>(self, target_type: &'static str, target_id: &'r str) -> Result<Report<'r>, Stop> {
        let verdict = Verdict::of(self.results.iter().copied())?;
        Ok(Report {
            target_type,
            target_id,
            status: verdict.status,
            error_count: verdict.errors,
            warning_count: verdict.warnings,
            info_count: verdict.infos,
            passed_count: self.results.len() - self.findings.len(),
            findings: self.findings,
            unsupported_rule_sets: [],
        })
    }
}

fn judge_reuse(row: &Assignment, turned: &Turn, name: &str, found: &mut Found<'_>) {
    let (reuse, cap) = (i64::from(if row.reuse_count == 0 { 1 } else { row.reuse_count }), i64::from(row.reuses_max));
    let over = cap > 0 && reuse > cap;
    let broken = over.then(|| {
        let message = format!(
            "'{name}' amortises over {reuse} uses but the system is rated for {cap}. \
             The panels will be replaced before the assumed reuse is reached."
        );
        let advice = format!("Lower the reuse count to {cap} or fewer, or price a second set of panels.");
        (message, advice, json!({ "reuse_count": reuse, "reuses_max": cap }))
    });
    found.tell("reuse_within_limit", Severity::Error, "consistency", broken);

    // A tenth of the uses is held back.
    let broken = (cap > 0 && !over && reuse * 10 > cap * 9).then(|| {
        let message = format!(
            "'{name}' is priced at {reuse} of {cap} possible uses. There is no headroom \
             left for damaged panels or a resequenced programme."
        );
        let advice = "Hold a few uses in reserve, or confirm the panel condition assumption with the supplier.";
        (message, advice.to_owned(), json!({ "reuse_count": reuse, "reuses_max": cap, "headroom_pct": "10.00" }))
    });
    found.tell("reuse_near_limit", Severity::Warning, "quality", broken);

    let pours = turned.lines.len();
    if pours == 0 {
        return;
    }
    let derived = turned.derived;
    let broken = (derived > 0 && reuse > derived).then(|| {
        let message = format!(
            "'{name}' is priced over {reuse} uses, but the {pours} scheduled pours \
             turn the panel set around only {derived} times. The rate is optimistic by {} use(s).",
            reuse - derived
        );
        let advice = "Derive the reuse count from the pour schedule, or add the pours that justify it.";
        let context = json!({ "reuse_count": reuse, "derived_reuse_count": derived, "pour_count": pours });
        (message, advice.to_owned(), context)
    });
    found.tell("reuse_supported_by_schedule", Severity::Warning, "consistency", broken);
}

fn judge_area(row: &Assignment, turned: &Turn, name: &str) -> Result<Broken, Stop> {
    let priced = plain(&row.area)?;
    let mut scheduled = Num::ZERO;
    for (_, _, area) in &turned.lines {
        scheduled = scheduled.plus(plain(area)?)?;
    }
    if !priced.is_positive() {
        return Ok(Some((
            format!(
                "'{name}' schedules {scheduled} m2 of pours but is priced against no area, so nothing is charged for it."
            ),
            "Set the assignment area, or derive it from the pour schedule.".to_owned(),
            json!({ "priced_area_m2": priced, "scheduled_area_m2": scheduled }),
        )));
    }
    let drift = scheduled.minus(priced)?.abs().over(priced)?;
    if drift.compare(DRIFT_MOST)?.is_le() {
        return Ok(None);
    }
    Ok(Some((
        format!(
            "'{name}' is priced against {priced} m2 but its pour cycle adds up to {scheduled} m2. \
             One of the two is describing different work."
        ),
        "Reconcile the pour areas with the priced area before the rate goes into the bill.".to_owned(),
        json!({
            "priced_area_m2": priced,
            "scheduled_area_m2": scheduled,
            "drift_pct": drift.times(Num::HUNDRED)?.round_even(2)?,
        }),
    )))
}

fn judge_pours(row: &Assignment, turned: &Turn, name: &str, found: &mut Found<'_>) -> Result<(), Stop> {
    if turned.lines.is_empty() {
        return Ok(());
    }
    found.tell("schedule_area_matches", Severity::Warning, "consistency", judge_area(row, turned, name)?);

    let mut numbered: BTreeMap<i32, usize> = BTreeMap::new();
    for (pour, _, _) in &turned.lines {
        *numbered.entry(*pour).or_default() += 1;
    }
    let twice: Vec<i32> = numbered.into_iter().filter(|(_, count)| *count > 1).map(|(pour, _)| pour).collect();
    let broken = (!twice.is_empty()).then(|| {
        let numbers: Vec<String> = twice.iter().map(ToString::to_string).collect();
        let message = format!(
            "'{name}' has more than one pour numbered {}, so the cycle order is ambiguous.",
            numbers.join(", ")
        );
        let advice = "Renumber the pours so each lift has its own sequence number.";
        (message, advice.to_owned(), json!({ "duplicate_pour_numbers": twice, "pour_count": turned.lines.len() }))
    });
    found.tell("pour_numbers_unique", Severity::Error, "structure", broken);

    if turned.dated >= 2 {
        let (needed, short) = (row.strip_time_days, turned.conflicts.len());
        let broken = turned.conflicts.first().map(|first| {
            let message = format!(
                "'{name}' turns the panel set around in {} day(s) between pour {} and pour {}, but the system \
                 needs {needed} day(s) before striking. {short} gap(s) are too short.",
                first.gap_days, first.from_pour_no, first.to_pour_no
            );
            let advice = "Space the pours out, or price a second set of panels so two lifts can run in parallel.";
            let shown = &turned.conflicts[..short.min(8)];
            let context = json!({ "strip_time_days": needed, "conflict_count": short, "conflicts": shown });
            (message, advice.to_owned(), context)
        });
        found.tell("strip_time_respected", Severity::Warning, "consistency", broken);
    }
    Ok(())
}

fn judge<'a>(
    row: &'a Assignment,
    turned: &Turn,
    write: impl Fn(Num, &str) -> Result<String, Stop>,
) -> Result<Report<'a>, Stop> {
    let mut found = Found { element: Some(&row.id.0), results: Vec::new(), findings: Vec::new() };
    let name = label(row);
    let priced = number(&row.unit_rate)?.is_positive() || number(&row.labour_rate)?.is_positive();
    let broken = (!priced).then(|| {
        let message = format!(
            "Formwork system '{name}' has neither a panel rate nor an erect/strike rate, \
             so this assignment prices at zero."
        );
        let advice = "Set the system's unit rate (panel cost per m2) and its erect/strike rate in the catalogue.";
        (message, advice.to_owned(), json!({ "system_name": row.name, "system_id": row.formwork_system_id.0 }))
    });
    found.tell("rate_present", Severity::Error, "completeness", broken);
    judge_reuse(row, turned, &name, &mut found);
    judge_pours(row, turned, &name, &mut found)?;

    let waste = plain(&row.waste)?;
    let broken = waste.compare(WASTE_MOST)?.is_gt().then(|| {
        let message = format!(
            "'{name}' carries a {waste} percent waste allowance on the panel cost. \
             Above {WASTE_MOST} percent this is normally covering something other than offcuts."
        );
        let advice = "Bring the waste back into the 0 to 15 percent band, or note what the extra covers.";
        (message, advice.to_owned(), json!({ "waste_pct": waste, "ceiling_pct": WASTE_MOST }))
    });
    found.tell("waste_within_band", Severity::Warning, "quality", broken);

    let broken = if row.boq_position_id.is_some() {
        None
    } else {
        let total = plain(&row.total)?;
        let message = format!(
            "'{name}' is not linked to a BOQ position, so its {} never reaches the bill of quantities.",
            write(total, py_strip(&row.currency))?
        );
        let advice = "Send the assignment to a bill of quantities, or link it to the \
                      concrete-pour position it belongs to.";
        Some((message, advice.to_owned(), json!({ "linked": false, "computed_total": total })))
    };
    found.tell("boq_position_linked", Severity::Info, "completeness", broken);
    found.report("formwork_assignment", &row.id.0)
}

fn done(change: Change, report: &Report<'_>) -> Result<Written, Stop> {
    let reply = Reply::json(report)?;
    Ok(change.done(reply, History::Silent("a check saves nothing"), Events::Silent("a check saves nothing")))
}

pub async fn assignment(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let id = records::open(&ctx, &user).await?;
    ctx.state.runs_as_shipped("formwork")?;
    let row: Assignment = sqlx::query_as(
        "SELECT a.id, a.formwork_system_id, a.boq_position_id, a.area_m2::text AS area, a.reuse_count, \
         a.waste_pct::text AS waste, a.computed_total::text AS total, a.notes, s.name, s.unit_rate::text AS unit_rate, \
         s.erect_strike_rate::text AS labour_rate, s.reuses_max, s.strip_time_days, s.currency \
         FROM oe_formwork_assignment a JOIN oe_formwork_system s ON s.id = a.formwork_system_id WHERE a.id::text = $1",
    )
    .bind(id)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    let turned = turn(&ctx, id, row.strip_time_days).await?;
    let amounts = ctx.amounts()?;
    let report = judge(&row, &turned, |total, currency| amounts.say(total, currency, None))?;
    done(change, &report)
}

fn judge_all<'a>(project: &'a str, rows: &[(String, Option<String>)]) -> Result<Report<'a>, Stop> {
    let mut found = Found { element: None, results: Vec::new(), findings: Vec::new() };
    if rows.is_empty() {
        return found.report("formwork_project", project);
    }
    let named = rows.iter().filter(|(currency, _)| !currency.is_empty());
    let currencies: BTreeSet<String> = named.map(|(currency, _)| py_strip(currency).to_uppercase()).collect();
    let broken = (currencies.len() > 1).then(|| {
        let codes: Vec<&str> = currencies.iter().map(String::as_str).collect();
        let message = format!(
            "This project's formwork is priced in {} currencies ({}). The formwork total is a sum of unlike units.",
            codes.len(),
            codes.join(", ")
        );
        let advice = "Reprice the catalogue systems in use onto one currency before reading the total.";
        (message, advice.to_owned(), json!({ "currencies": codes, "assignment_count": rows.len() }))
    });
    found.tell("currency_consistent", Severity::Error, "consistency", broken);

    let mut charged: BTreeMap<&str, usize> = BTreeMap::new();
    for position in rows.iter().filter_map(|(_, position)| position.as_deref()) {
        *charged.entry(position).or_default() += 1;
    }
    let twice: Vec<&str> = charged.into_iter().filter(|(_, count)| *count > 1).map(|(position, _)| position).collect();
    let broken = (!twice.is_empty()).then(|| {
        let message = format!(
            "{} BOQ position(s) carry more than one formwork assignment, \
             so that bill line is charged for formwork twice.",
            twice.len()
        );
        let advice = "Merge the duplicate assignments, or split the BOQ position so each pour has its own line.";
        let shown = &twice[..twice.len().min(16)];
        (message, advice.to_owned(), json!({ "duplicate_boq_position_ids": shown, "count": twice.len() }))
    });
    found.tell("boq_position_unique", Severity::Warning, "consistency", broken);
    found.report("formwork_project", project)
}

pub async fn project(ctx: Ctx, _: Principal, change: Change) -> Result<Written, Stop> {
    ctx.state.runs_as_shipped("formwork")?;
    let project = ctx.project()?;
    let rows: Vec<(String, Option<String>)> = sqlx::query_as(
        "SELECT s.currency, a.boq_position_id::text FROM oe_formwork_assignment a \
         JOIN oe_formwork_system s ON s.id = a.formwork_system_id WHERE a.project_id = $1",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    done(change, &judge_all(project, &rows)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_bill_line_charged_twice_in_two_currencies() {
        let rows = [("EUR".to_owned(), Some("p".to_owned())), ("chf".to_owned(), Some("p".to_owned()))];
        let report = judge_all("x", &rows).unwrap();
        assert_eq!((report.status, report.error_count, report.warning_count), ("errors", 1, 1));
        assert_eq!(report.findings[0].context["currencies"], json!(["CHF", "EUR"]));
        assert_eq!(judge_all("x", &[]).unwrap().status, "skipped");
    }
}
