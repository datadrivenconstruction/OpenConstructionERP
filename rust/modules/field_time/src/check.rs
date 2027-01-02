//! The rule set `field_time` over one timesheet.

use std::collections::{BTreeMap, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop,
    num::Num,
    projects,
    stored::{Id, failed},
    text::py_strip,
    texts::Texts,
};
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::{
    LINES, Line, SHEET, SheetRow,
    reports::{Finding, TEXTS, clock_findings},
};

/// The most hours of one worker on one day.
const LONGEST_DAY: Num = Num::new(24, 0);

/// What a rule is called and how bad its failure is.
struct About {
    rule: &'static str,
    name: &'static str,
    severity: &'static str,
    category: &'static str,
}

const LONG_DAY: About = About {
    rule: "field_time.hours_per_day_max",
    name: "Field Time Hours Per Day Maximum",
    severity: "error",
    category: "consistency",
};
const COMPLETE: About = About {
    rule: "field_time.line_complete",
    name: "Field Time Line Complete",
    severity: "error",
    category: "completeness",
};
const RESOLVES: About = About {
    rule: "field_time.cost_code_resolves",
    name: "Field Time Cost Code Resolves",
    severity: "error",
    category: "compliance",
};
const DAYWORK: About = About {
    rule: "field_time.daywork_needs_variation",
    name: "Field Time Daywork Needs Variation",
    severity: "warning",
    category: "consistency",
};

/// The result of one look: nothing failed, or the values of the message that says what did.
fn judged(texts: &Texts, about: &About, element: &str, failure: Option<&[(&str, &str)]>) -> Result<Finding, Stop> {
    Ok(Finding {
        rule_id: about.rule,
        rule_name: about.name,
        severity: about.severity,
        category: about.category,
        passed: failure.is_none(),
        message: match failure {
            Some(values) => texts.say(&format!("{}.fail", about.rule), values)?,
            None => texts.say("common.ok", &[])?,
        },
        element_ref: element.to_owned(),
        suggestion: failure.map(|_| texts.say(&format!("{}.suggestion", about.rule), &[])).transpose()?,
    })
}

#[derive(FromRow)]
struct Codes {
    reference_code: Option<String>,
    ordinal: Option<String>,
    cost_code_id: Option<String>,
    wbs_id: Option<String>,
}

/// What the lines of a sheet are held against.
struct Known {
    codes: HashSet<String>,
    wbs: HashSet<String>,
    open_variations: HashSet<String>,
}

async fn known(ctx: &Ctx, project: &str) -> Result<Known, Stop> {
    let rows: Vec<Codes> = sqlx::query_as(
        "SELECT p.reference_code, p.ordinal, p.cost_code_id, p.wbs_id FROM oe_boq_position p \
           JOIN oe_boq_boq b ON p.boq_id = b.id WHERE b.project_id = $1",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let kept =
        |code: &Option<String>| code.as_deref().filter(|code| !code.is_empty()).map(|code| py_strip(code).to_owned());
    let open: Vec<String> = sqlx::query_scalar(
        "SELECT id FROM oe_variations_order WHERE project_id = $1 AND status IN ('issued', 'in_progress')",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Ok(Known {
        codes: rows
            .iter()
            .flat_map(|row| [&row.reference_code, &row.ordinal, &row.cost_code_id])
            .filter_map(kept)
            .collect(),
        wbs: rows.iter().filter_map(|row| kept(&row.wbs_id)).collect(),
        open_variations: open.into_iter().collect(),
    })
}

fn hours_of(line: &Line) -> Result<Num, Stop> {
    Num::read(&line.hours)?.ok_or(Stop::Forward("hours that are no number"))
}

/// What a line lacks, in the order Python names it.
fn lacks(line: &Line) -> Result<Vec<&'static str>, Stop> {
    let mut reasons = Vec::new();
    if line.resource_id.is_some() == line.equipment_id.is_some() {
        reasons.push("labour_xor_plant");
    }
    if !hours_of(line)?.is_positive() {
        reasons.push("hours_positive");
    }
    if py_strip(&line.cost_code).is_empty() {
        reasons.push("cost_code_required");
    }
    Ok(reasons)
}

/// The number of the line, with its cost code if it has one.
fn label(index: usize, line: &Line) -> String {
    let code = py_strip(&line.cost_code);
    if code.is_empty() { (index + 1).to_string() } else { format!("{} ({code})", index + 1) }
}

/// The hours of every worker of the sheet. Hours below zero take nothing away.
fn worked(lines: &[Line]) -> Result<BTreeMap<&str, Num>, Stop> {
    let mut workers: BTreeMap<&str, Num> = BTreeMap::new();
    for line in lines {
        let Some(Id(worker)) = &line.resource_id else { continue };
        let hours = hours_of(line)?;
        let hours = if hours.is_negative() { Num::ZERO } else { hours };
        let total = workers.entry(worker.as_str()).or_insert(Num::ZERO);
        *total = total.plus(hours)?;
    }
    workers.into_iter().map(|(worker, hours)| Ok((worker, hours.round_even(2)?))).collect()
}

fn judge(texts: &Texts, lines: &[Line], known: &Known) -> Result<Vec<Finding>, Stop> {
    let mut results = Vec::new();
    for (worker, hours) in worked(lines)? {
        let said = hours.to_string();
        let values = [("worker", worker), ("hours", said.as_str()), ("max", "24")];
        let over = hours.compare(LONGEST_DAY)?.is_gt();
        results.push(judged(texts, &LONG_DAY, worker, over.then_some(&values[..]))?);
    }
    for (index, line) in lines.iter().enumerate() {
        let (at, lacks) = (label(index, line), lacks(line)?);
        let reasons: Vec<String> = lacks
            .iter()
            .map(|code| texts.say(&format!("field_time.line_complete.{code}"), &[]))
            .collect::<Result<_, _>>()?;
        let reason = reasons.join(", ");
        let values = [("line", at.as_str()), ("reason", reason.as_str())];
        results.push(judged(texts, &COMPLETE, &line.id.0, (!lacks.is_empty()).then_some(&values[..]))?);
    }
    // A project without a bill has nothing to hold a code against.
    if !(known.codes.is_empty() && known.wbs.is_empty()) {
        for (index, line) in lines.iter().enumerate() {
            let (code, wbs) = (py_strip(&line.cost_code), py_strip(line.wbs.as_deref().unwrap_or_default()));
            if code.is_empty() && wbs.is_empty() {
                continue;
            }
            let found =
                (!code.is_empty() && known.codes.contains(code)) || (!wbs.is_empty() && known.wbs.contains(wbs));
            let at = label(index, line);
            let values = [("line", at.as_str()), ("code", if code.is_empty() { wbs } else { code })];
            results.push(judged(texts, &RESOLVES, &line.id.0, (!found).then_some(&values[..]))?);
        }
    }
    for (index, line) in lines.iter().enumerate().filter(|(_, line)| line.is_daywork) {
        let open = line.variation_id.as_ref().is_some_and(|Id(order)| known.open_variations.contains(order));
        let at = label(index, line);
        let values = [("line", at.as_str())];
        results.push(judged(texts, &DAYWORK, &line.id.0, (!open).then_some(&values[..]))?);
    }
    Ok(results)
}

/// The report as Python answers it. An error holds the score down, the more so the more there are.
fn told(results: &[Finding]) -> Result<Value, Stop> {
    let failed = |severity: &str| results.iter().filter(|one| !one.passed && one.severity == severity).count();
    let (errors, warnings) = (failed("error"), failed("warning"));
    let weight = |one: &Finding| if one.severity == "error" { 3.0 } else { 1.5 };
    let whole: f64 = results.iter().map(weight).sum();
    let passed: f64 = results.iter().filter(|one| one.passed).map(weight).sum();
    let score = (!results.is_empty()).then(|| {
        let share = passed / whole;
        let share = if errors > 0 { share.min(0.5 / (1.0 + errors as f64)) } else { share };
        format!("{share:.4}").parse::<f64>()
    });
    let status = match (results.len(), errors, warnings) {
        (0, _, _) => "skipped",
        (_, 1.., _) => "errors",
        (_, _, 1..) => "warnings",
        _ => "passed",
    };
    Ok(json!({
        "status": status,
        "score": score.transpose().map_err(|_| Stop::Forward("a score that is no number"))?,
        "counts": {
            "total": results.len(),
            "passed": results.iter().filter(|one| one.passed).count(),
            "errors": errors,
            "warnings": warnings,
            "infos": 0,
            "engine_errors": 0,
        },
        "results": results,
    }))
}

pub(crate) async fn report(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("timesheet_id")?;
    let sheet: Option<SheetRow> = sqlx::query_as(SHEET).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let sheet = sheet.ok_or(Stop::Forward("Python words this refusal"))?;
    let project = &sheet.project_id.0;
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    ctx.state.runs_as_shipped("field_time")?;
    let metadata = &sheet.metadata.0;
    if metadata.get("offline").is_some_and(Value::is_object) {
        return Err(Stop::Forward("a day recorded offline"));
    }
    let lines: Vec<Line> = sqlx::query_as(LINES).bind(vec![id]).fetch_all(&ctx.pool).await.map_err(failed)?;
    if lines.iter().any(|line| line.started_at.is_some() && line.ended_at.is_some()) {
        let country: Option<String> = sqlx::query_scalar("SELECT country_code FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_one(&ctx.pool)
            .await
            .map_err(failed)?;
        if country.is_some_and(|code| py_strip(&code).eq_ignore_ascii_case("SA")) {
            return Err(Stop::Forward("a country that bans outdoor work at noon"));
        }
    }
    let mut results = judge(&ctx.texts(TEXTS)?, &lines, &known(&ctx, project).await?)?;
    if metadata.get("source").and_then(Value::as_str) == Some("clock") {
        results.extend(clock_findings(&ctx, project, &sheet.date).await?);
    }
    Reply::json(&told(&results)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn finding(severity: &'static str, passed: bool) -> Finding {
        Finding {
            rule_id: "r",
            rule_name: "R",
            severity,
            category: "consistency",
            passed,
            message: String::new(),
            element_ref: String::new(),
            suggestion: None,
        }
    }

    #[test]
    fn scores() {
        let of = |results: &[Finding]| {
            let told = told(results).unwrap();
            (told["status"].as_str().unwrap().to_owned(), told["score"].as_f64())
        };
        assert_eq!(of(&[]), ("skipped".into(), None));
        assert_eq!(of(&[finding("error", true)]), ("passed".into(), Some(1.0)));
        assert_eq!(of(&[finding("error", true), finding("warning", false)]), ("warnings".into(), Some(0.6667)));
        assert_eq!(of(&[finding("error", true), finding("error", false)]), ("errors".into(), Some(0.25)));
    }
}
