//! The rules over a cut list, `validators.py`. Two more of them look at a plan, which this route
//! never has.

use oe_core::{Ctx, Outcome, Principal, Reply, Rule, Stop, Texts, projects, stored::failed};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

#[derive(FromRow)]
struct Job {
    project_id: String,
    sheet: bool,
    trim: i64,
    kerf: bool,
    offcut: bool,
}

/// Lengths are in hundredths of a millimetre, which hold every stored value.
#[derive(FromRow)]
struct Row {
    #[sqlx(rename = "ref")]
    r#ref: String,
    length: i64,
    width: Option<i64>,
    long: String,
    across: Option<String>,
    rotatable: bool,
    unpriced: bool,
}

const JOB: &str = "SELECT project_id, kind = 'sheet' AS sheet, (trim_mm * 100)::bigint AS trim, kerf_mm > 0 AS kerf, \
     min_offcut_mm > 0 AS offcut FROM oe_cutting_job WHERE id = $1";
const PIECES: &str = "SELECT ref, (length_mm * 100)::bigint AS length, (width_mm * 100)::bigint AS width, \
     length_mm::text AS long, width_mm::text AS across, rotatable, false AS unpriced \
     FROM oe_cutting_piece WHERE job_id = $1 ORDER BY sort_order";
const STOCKS: &str = "SELECT ref, (length_mm * 100)::bigint AS length, (width_mm * 100)::bigint AS width, \
     length_mm::text AS long, width_mm::text AS across, false AS rotatable, NOT is_offcut AND unit_cost <= 0 AS unpriced \
     FROM oe_cutting_stock WHERE job_id = $1 ORDER BY sort_order";

impl Row {
    fn size(&self, sheet: bool) -> String {
        match &self.across {
            Some(across) if sheet => format!("{} x {across}", self.long),
            _ => self.long.clone(),
        }
    }
}

fn fits(job: &Job, stocks: &[Row], piece: &Row, rotate: bool) -> bool {
    stocks.iter().any(|stock| {
        if !job.sheet {
            return piece.length <= stock.length - job.trim;
        }
        let (Some(width), Some(across)) = (piece.width, stock.width) else { return false };
        let (long, across) = (stock.length - 2 * job.trim, across - 2 * job.trim);
        piece.length <= long && width <= across || rotate && width <= long && piece.length <= across
    })
}

#[derive(Serialize)]
struct Finding {
    rule_id: String,
    rule_name: &'static str,
    severity: &'static str,
    category: &'static str,
    passed: bool,
    message: String,
    element_ref: String,
    details: Value,
    suggestion: Option<String>,
}

struct RuleOf {
    key: &'static str,
    name: &'static str,
    severity: &'static str,
    category: &'static str,
}

struct Report {
    texts: Texts,
    job: String,
    results: Vec<Finding>,
}

/// What failed: the element, its details and the values of the message.
type Failed<'a> = (String, Value, Vec<(&'a str, &'a str)>);

impl Report {
    /// One result for each failure, or one that says the job passed.
    fn add(&mut self, rule: &RuleOf, failures: Vec<Failed<'_>>) -> Result<(), Stop> {
        let mut push = |passed, message, element_ref, details, suggestion| {
            self.results.push(Finding {
                rule_id: format!("cutting.{}", rule.key),
                rule_name: rule.name,
                severity: rule.severity,
                category: rule.category,
                passed,
                message,
                element_ref,
                details,
                suggestion,
            });
        };
        if failures.is_empty() {
            push(true, self.texts.say("cutting.validation.ok", &[])?, self.job.clone(), json!({}), None);
        }
        for (element, details, values) in failures {
            let message = self.texts.say(&format!("cutting.validation.{}.fail", rule.key), &values)?;
            let suggestion = self.texts.say(&format!("cutting.validation.{}.suggestion", rule.key), &[])?;
            push(false, message, element, details, Some(suggestion));
        }
        Ok(())
    }

    fn whole(&mut self, rule: &RuleOf, passed: bool) -> Result<(), Stop> {
        let failure = (!passed).then(|| (self.job.clone(), json!({}), Vec::new()));
        self.add(rule, failure.into_iter().collect())
    }

    fn failed(&self, severity: &str) -> u32 {
        let count = self.results.iter().filter(|one| !one.passed && one.severity == severity).count();
        u32::try_from(count).unwrap_or(u32::MAX)
    }
}

/// `compute_quality_score` over the weights of the results.
fn score(results: impl Iterator<Item = (&'static str, bool)>, errors: u32) -> Result<f64, Stop> {
    let (mut total, mut good) = (0.0, 0.0);
    for (severity, passed) in results {
        let weight = match severity {
            "error" => 3.0,
            "warning" => 1.5,
            _ => 0.4,
        };
        total += weight;
        if passed {
            good += weight;
        }
    }
    let mut ratio: f64 = if total > 0.0 { good / total } else { 1.0 };
    if errors > 0 {
        ratio = ratio.min(0.5 / f64::from(1 + errors));
    }
    format!("{ratio:.4}").parse().map_err(|_| Stop::Forward("a score that is no number"))
}

const PIECES_THERE: RuleOf =
    RuleOf { key: "has_pieces", name: "Cut list present", severity: "error", category: "completeness" };
const STOCK_THERE: RuleOf =
    RuleOf { key: "has_stock", name: "Stock present", severity: "error", category: "completeness" };
const DIMENSIONS: RuleOf =
    RuleOf { key: "sheet_dimensions", name: "Sheet dimensions complete", severity: "error", category: "structure" };
const FITS: RuleOf =
    RuleOf { key: "piece_fits_stock", name: "Piece fits stock", severity: "error", category: "consistency" };
const GRAIN: RuleOf = RuleOf {
    key: "grain_allows_fit",
    name: "Grain direction allows fit",
    severity: "warning",
    category: "consistency",
};
const KERF: RuleOf = RuleOf { key: "kerf_set", name: "Saw kerf set", severity: "warning", category: "completeness" };
const OFFCUT: RuleOf =
    RuleOf { key: "min_offcut_set", name: "Minimum offcut set", severity: "info", category: "completeness" };
const PRICED: RuleOf = RuleOf { key: "stock_priced", name: "Stock priced", severity: "info", category: "completeness" };

fn named<'a>(kind: &str, row: &'a Row) -> Failed<'a> {
    (format!("{kind}:{}", row.r#ref), json!({}), vec![("ref", row.r#ref.as_str())])
}

pub async fn validate(ctx: Ctx, user: Principal) -> Outcome {
    ctx.state.runs_as_shipped("cutting")?;
    let id = ctx.id("job_id")?;
    let job: Option<Job> = sqlx::query_as(JOB).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let job = job.ok_or(Stop::Forward("no such cutting job"))?;
    projects::check(&ctx.pool, &job.project_id, &user, Rule::Shared).await?;
    let pieces: Vec<Row> = sqlx::query_as(PIECES).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let stocks: Vec<Row> = sqlx::query_as(STOCKS).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut report = Report { texts: ctx.texts("locales")?, job: format!("job:{id}"), results: Vec::new() };
    report.whole(&PIECES_THERE, !pieces.is_empty())?;
    report.whole(&STOCK_THERE, !stocks.is_empty())?;
    if job.sheet {
        let bare = |row: &&Row| row.width.is_none();
        let failures = pieces.iter().filter(bare).map(|row| named("piece", row));
        let failures = failures.chain(stocks.iter().filter(bare).map(|row| named("stock", row))).collect();
        report.add(&DIMENSIONS, failures)?;
    }
    if !stocks.is_empty() {
        let wide = |piece: &&Row| !job.sheet || piece.width.is_some();
        let big = pieces.iter().filter(wide).filter(|piece| !fits(&job, &stocks, piece, true));
        let sized: Vec<(&Row, String)> = big.map(|piece| (piece, piece.size(job.sheet))).collect();
        let failures = sized.iter().map(|(piece, size)| {
            let details = json!({"ref": piece.r#ref, "size_mm": size});
            (format!("piece:{}", piece.r#ref), details, vec![("ref", piece.r#ref.as_str()), ("size", size.as_str())])
        });
        report.add(&FITS, failures.collect())?;
        if job.sheet {
            let fixed = pieces.iter().filter(|piece| !piece.rotatable && piece.width.is_some());
            let turned = fixed.filter(|p| !fits(&job, &stocks, p, false) && fits(&job, &stocks, p, true));
            report.add(&GRAIN, turned.map(|piece| named("piece", piece)).collect())?;
        }
    }
    report.whole(&KERF, job.kerf)?;
    report.whole(&OFFCUT, job.offcut)?;
    report.add(&PRICED, stocks.iter().filter(|row| row.unpriced).map(|row| named("stock", row)).collect())?;
    let (errors, warnings, infos) = (report.failed("error"), report.failed("warning"), report.failed("info"));
    let status = match (errors, warnings, infos) {
        (0, 0, 0) => "passed",
        (0, 0, _) => "info",
        (0, _, _) => "warnings",
        _ => "errors",
    };
    let score = score(report.results.iter().map(|one| (one.severity, one.passed)), errors)?;
    Reply::json(&json!({
        "status": status,
        "score": score,
        "errors": errors,
        "warnings": warnings,
        "infos": infos,
        "results": report.results,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn what_a_report_scores() {
        let of = |rows: &[(&'static str, bool)], errors| score(rows.iter().copied(), errors).ok().unwrap();
        assert!((of(&[("error", true), ("warning", false)], 0) - 0.6667).abs() < 1e-12);
        assert!((of(&[("error", true), ("info", true)], 0) - 1.0).abs() < 1e-12);
        assert!((of(&[("error", false), ("error", true)], 1) - 0.25).abs() < 1e-12);
        assert!(of(&[("error", false)], 1).abs() < 1e-12);
    }

    #[test]
    fn a_piece_on_a_sheet() {
        let row = |length, width| Row {
            r#ref: String::new(),
            length,
            width,
            long: String::new(),
            across: None,
            rotatable: true,
            unpriced: false,
        };
        let mut job = Job { project_id: String::new(), sheet: true, trim: 1000, kerf: true, offcut: true };
        let stocks = [row(250_000, None), row(250_000, Some(125_000))];
        assert!(fits(&job, &stocks, &row(248_000, Some(123_000)), false));
        assert!(!fits(&job, &stocks, &row(248_001, Some(1)), true));
        assert!(!fits(&job, &stocks, &row(100_000, Some(200_000)), false));
        assert!(fits(&job, &stocks, &row(100_000, Some(200_000)), true));
        job.sheet = false;
        assert!(fits(&job, &stocks, &row(249_000, None), false));
        assert!(!fits(&job, &stocks, &row(249_001, None), false));
    }
}
