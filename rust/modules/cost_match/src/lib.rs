//! Batches of descriptions matched against a cost base, with the rulings people gave on them.

use std::collections::HashMap;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, Record, Shape, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

mod checks;
mod words;

const TIERS: [&str; 4] = ["exact", "high_confidence", "needs_review", "unmatched"];
const STATES: [&str; 4] = ["pending", "confirmed", "overridden", "rejected"];

#[must_use]
pub fn module() -> Module {
    let project = Access::Project { permission: None, rule: Rule::Shared };
    let record = Access::NoProject { permission: None, reason: "the handler checks the project of the run" };
    Module::new("cost_match")
        .get("list_runs", "/api/v1/cost-match/runs/", project, State::On, runs)
        .reading(|ctx| page(ctx, 50, 200).map(|_| ()))
        .get("get_run", "/api/v1/cost-match/runs/{run_id}", record, State::On, run)
        .get("list_run_results", "/api/v1/cost-match/runs/{run_id}/results", record, State::On, results)
        .get("list_review_queue", "/api/v1/cost-match/runs/{run_id}/review-queue", record, State::On, queue)
        .get("get_result", "/api/v1/cost-match/results/{result_id}", record, State::On, result)
        .get("list_result_decisions", "/api/v1/cost-match/results/{result_id}/decisions", record, State::On, decisions)
        .write_body(
            "update_run",
            Method::PATCH,
            "/api/v1/cost-match/runs/{run_id}",
            of_run("cost_match.review"),
            State::On,
            write::update_run,
        )
        .write(
            "delete_run",
            Method::DELETE,
            "/api/v1/cost-match/runs/{run_id}",
            of_run("cost_match.run"),
            State::On,
            write::delete_run,
        )
        .write(
            "validate_run",
            Method::POST,
            "/api/v1/cost-match/runs/{run_id}/validate",
            record,
            State::On,
            checks::run,
        )
        .write(
            "validate_result",
            Method::POST,
            "/api/v1/cost-match/results/{result_id}/validate",
            record,
            State::On,
            checks::result,
        )
        .shipped("module_health", "/api/v1/cost-match/cost-match/_health", Access::SignedIn)
        .or_anonymous()
}

fn of_run(permission: &'static str) -> Access {
    Access::NoProject { permission: Some(permission), reason: "the handler checks the project of the run" }
}

fn page(ctx: &Ctx, usual: i64, most: i64) -> Result<(i64, i64), Stop> {
    let limit = ask::whole(ctx, "limit", 1, most)?.unwrap_or(usual);
    Ok((limit, ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0)))
}

#[derive(Serialize, FromRow)]
struct Run {
    id: Id,
    project_id: Id,
    name: String,
    source_label: String,
    source_locale: String,
    cost_source: String,
    region: Option<String>,
    catalog_id: Option<Id>,
    status: String,
    item_count: i32,
    candidate_limit: i32,
    created_by: Option<Id>,
    tenant_id: Option<Id>,
    notes: Option<String>,
    #[sqlx(flatten)]
    counts: Counts,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize, FromRow)]
struct Counts {
    total: i64,
    exact: i64,
    high_confidence: i64,
    needs_review: i64,
    unmatched: i64,
    pending: i64,
    confirmed: i64,
    overridden: i64,
    rejected: i64,
    queue_length: i64,
}

/// The counts come from the results of the runs on the page, never from a stored figure.
macro_rules! runs {
    ($chosen:literal) => {
        concat!(
            "WITH t AS MATERIALIZED (SELECT * FROM oe_cost_match_run t ",
            $chosen,
            ") SELECT t.id, t.project_id, t.name, t.source_label, t.source_locale, t.cost_source, t.region, \
             t.catalog_id, t.status, t.item_count, t.candidate_limit, t.created_by, t.tenant_id, t.notes, c.*, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM t CROSS JOIN LATERAL (SELECT count(*) AS total, \
               count(*) FILTER (WHERE r.tier = 'exact') AS exact, \
               count(*) FILTER (WHERE r.tier = 'high_confidence') AS high_confidence, \
               count(*) FILTER (WHERE r.tier = 'needs_review') AS needs_review, \
               count(*) FILTER (WHERE r.tier = 'unmatched') AS unmatched, \
               count(*) FILTER (WHERE r.decision_state = 'pending') AS pending, \
               count(*) FILTER (WHERE r.decision_state = 'confirmed') AS confirmed, \
               count(*) FILTER (WHERE r.decision_state = 'overridden') AS overridden, \
               count(*) FILTER (WHERE r.decision_state = 'rejected') AS rejected, \
               count(*) FILTER (WHERE r.decision_state = 'pending' \
                                  AND r.tier IN ('needs_review', 'unmatched')) AS queue_length \
               FROM oe_cost_match_result r WHERE r.run_id = t.id) c ORDER BY t.created_at DESC, t.id"
        )
    };
}

async fn runs(ctx: Ctx, _: Principal) -> Outcome {
    let (limit, offset) = page(&ctx, 50, 200)?;
    let status = ask::text(&ctx, "status", 0, 10_000)?.filter(|status| !status.is_empty());
    let rows: Vec<Run> = sqlx::query_as(runs!(
        "WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) \
         ORDER BY t.created_at DESC, t.id LIMIT $3 OFFSET $4"
    ))
    .bind(ctx.project()?)
    .bind(status)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

async fn run(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Run> = sqlx::query_as(runs!("WHERE t.id = $1"))
        .bind(ctx.id("run_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let run = row.ok_or(Stop::Forward("no such run"))?;
    projects::check(&ctx.pool, &run.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&run)
}

#[derive(Serialize, FromRow)]
struct Line {
    id: Id,
    run_id: Id,
    project_id: Id,
    line_no: i32,
    source_ref: String,
    source_description: String,
    source_unit: String,
    source_quantity: Option<Money>,
    tier: String,
    confidence: Money,
    tie: bool,
    hint_code: String,
    reason_codes: Stored<Vec<String>>,
    factors: Stored<Record>,
    alternatives: Stored<Vec<Candidate>>,
    suggested_cost_item_id: Option<Id>,
    suggested_code: String,
    suggested_description: String,
    suggested_unit: String,
    suggested_rate: Option<Money>,
    suggested_currency: String,
    decision_state: String,
    #[sqlx(skip)]
    decisions: Vec<Decision>,
    #[sqlx(skip)]
    explanation: String,
    #[sqlx(skip)]
    hint: Option<&'static str>,
    created_at: String,
    updated_at: String,
}

/// A cost item that came close, with the fields a stored one lacks filled in.
#[derive(Serialize)]
struct Candidate {
    cost_item_id: Option<Id>,
    code: String,
    description: String,
    unit: String,
    rate: Option<String>,
    currency: String,
    confidence: String,
    band: String,
    reason_codes: Vec<String>,
}

/// A decimal as the matcher stores it: in quotes, without a sign, in no more than `whole` and
/// `places` digits, so that Python writes it back as it is.
fn decimal(value: Value, whole: usize, places: usize) -> Option<String> {
    let text = String::read(value)?;
    let (before, after) = text.split_once('.').unwrap_or((&text, "0"));
    let digits = |part: &str, most: usize| {
        !part.is_empty() && part.len() <= most && part.bytes().all(|byte| byte.is_ascii_digit())
    };
    let plain = digits(before, whole) && digits(after, places) && (before.len() == 1 || !before.starts_with('0'));
    plain.then_some(text)
}

impl Shape for Candidate {
    fn read(value: Value) -> Option<Self> {
        let mut fields = Record::read(value)?;
        let mut text = |name: &str| fields.remove(name).map_or(Some(String::new()), String::read);
        let (code, description) = (text("code")?, text("description")?);
        let (unit, currency, band) = (text("unit")?, text("currency")?, text("band")?);
        Some(Self {
            cost_item_id: match fields.remove("cost_item_id") {
                None | Some(Value::Null) => None,
                Some(id) => Some(Id(String::read(id).filter(|id| oe_core::text::is_id(id))?)),
            },
            code,
            description,
            unit,
            rate: match fields.remove("rate") {
                None | Some(Value::Null) => None,
                Some(rate) => Some(decimal(rate, 22, 6)?),
            },
            currency,
            confidence: fields.remove("confidence").map_or(Some("0".to_owned()), |value| decimal(value, 2, 4))?,
            band,
            reason_codes: fields.remove("reason_codes").map_or(Some(Vec::new()), Vec::read)?,
        })
    }
}

#[derive(Serialize, FromRow)]
struct Decision {
    id: Id,
    result_id: Id,
    run_id: Id,
    seq: i32,
    decision: String,
    tier_at_decision: String,
    confidence_at_decision: Money,
    decided_cost_item_id: Option<Id>,
    decided_code: String,
    decided_description: String,
    decided_unit: String,
    decided_rate: Option<Money>,
    decided_currency: String,
    decided_by: Option<Id>,
    note: Option<String>,
    created_at: String,
}

macro_rules! lines {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.run_id, t.project_id, t.line_no, t.source_ref, t.source_description, t.source_unit, \
             t.source_quantity, t.tier, t.confidence, t.tie, t.hint_code, t.reason_codes::text AS reason_codes, \
             t.factors::text AS factors, t.alternatives::text AS alternatives, t.suggested_cost_item_id, \
             t.suggested_code, t.suggested_description, t.suggested_unit, t.suggested_rate, \
             t.suggested_currency, t.decision_state, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_cost_match_result t ",
            $rest
        )
    };
}

async fn decided(ctx: &Ctx, lines: &[&str]) -> Result<Vec<Decision>, Stop> {
    sqlx::query_as(concat!(
        "SELECT t.id, t.result_id, t.run_id, t.seq, t.decision, t.tier_at_decision, t.confidence_at_decision, \
         t.decided_cost_item_id, t.decided_code, t.decided_description, t.decided_unit, t.decided_rate, \
         t.decided_currency, t.decided_by, t.note, ",
        moment!("t.created_at"),
        " AS created_at FROM oe_cost_match_decision t WHERE t.result_id = ANY($1) ORDER BY t.seq"
    ))
    .bind(lines)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)
}

/// Add the rulings to the lines, and the sentences in the language that was asked for.
async fn complete(ctx: &Ctx, lines: &mut [Line]) -> Result<(), Stop> {
    let words = words::Words::of(ctx.query("locale").unwrap_or("en"))?;
    let ids: Vec<&str> = lines.iter().map(|line| line.id.0.as_str()).collect();
    let mut rulings: HashMap<String, Vec<Decision>> = HashMap::new();
    for ruling in decided(ctx, &ids).await? {
        rulings.entry(ruling.result_id.0.clone()).or_default().push(ruling);
    }
    for line in lines {
        line.decisions = rulings.remove(&line.id.0).unwrap_or_default();
        if !line.reason_codes.0.is_empty() {
            if !line.factors.0.values().all(|value| value.is_number() || value.is_boolean()) {
                return Err(Stop::Forward("a factor that may not be a number"));
            }
            let reasons: Result<Vec<_>, Stop> =
                line.reason_codes.0.iter().map(|code| words.say("match.reason.", code)).collect();
            line.explanation = reasons?.join(" ");
        }
        if !line.hint_code.is_empty() {
            line.hint = Some(words.say("match.hint.", &line.hint_code)?);
        }
    }
    Ok(())
}

#[derive(Serialize)]
struct Lines<'a> {
    run_id: &'a str,
    total: i64,
    offset: i64,
    limit: i64,
    items: Vec<Line>,
}

/// Without a value a filter is off; an empty one is off as well.
struct Wanted<'a> {
    tier: Option<&'a str>,
    state: Option<&'a str>,
    queue: bool,
}

async fn lines(ctx: &Ctx, user: &Principal, wanted: Wanted<'_>) -> Outcome {
    let (limit, offset) = page(ctx, 100, 500)?;
    let run_id = ctx.id("run_id")?;
    open(ctx, user, "SELECT project_id FROM oe_cost_match_run WHERE id = $1", run_id).await?;
    let known = |value: Option<&str>, words: [&str; 4]| value.is_none_or(|value| words.contains(&value));
    if !known(wanted.tier, TIERS) || !known(wanted.state, STATES) {
        return Err(Stop::Forward("a filter Python refuses"));
    }
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_cost_match_result t \
          WHERE t.run_id = $1 AND ($2::text IS NULL OR t.tier = $2) AND ($3::text IS NULL OR t.decision_state = $3) \
            AND (NOT $4 OR t.tier IN ('needs_review', 'unmatched') AND t.decision_state = 'pending')",
    )
    .bind(run_id)
    .bind(wanted.tier)
    .bind(wanted.state)
    .bind(wanted.queue)
    .fetch_one(&ctx.pool)
    .await?;
    let mut items: Vec<Line> = sqlx::query_as(lines!(
        "WHERE t.run_id = $1 AND ($2::text IS NULL OR t.tier = $2) AND ($3::text IS NULL OR t.decision_state = $3) \
           AND (NOT $4 OR t.tier IN ('needs_review', 'unmatched') AND t.decision_state = 'pending') \
         ORDER BY t.line_no, t.id LIMIT $5 OFFSET $6"
    ))
    .bind(run_id)
    .bind(wanted.tier)
    .bind(wanted.state)
    .bind(wanted.queue)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    complete(ctx, &mut items).await?;
    Reply::json(&Lines { run_id, total, offset, limit, items })
}

async fn open(ctx: &Ctx, user: &Principal, sql: &'static str, id: &str) -> Result<(), Stop> {
    let project: Option<String> = sqlx::query_scalar(sql).bind(id).fetch_optional(&ctx.pool).await?;
    projects::check(&ctx.pool, &project.ok_or(Stop::Forward("no such record"))?, user, Rule::Shared).await
}

async fn results(ctx: Ctx, user: Principal) -> Outcome {
    let filled = |name: &str| ctx.query(name).filter(|value| !value.is_empty());
    lines(&ctx, &user, Wanted { tier: filled("tier"), state: filled("decision_state"), queue: false }).await
}

async fn queue(ctx: Ctx, user: Principal) -> Outcome {
    lines(&ctx, &user, Wanted { tier: None, state: None, queue: true }).await
}

async fn result(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Line> = sqlx::query_as(lines!("WHERE t.id = $1"))
        .bind(ctx.id("result_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut line = row.ok_or(Stop::Forward("no such result"))?;
    projects::check(&ctx.pool, &line.project_id.0, &user, Rule::Shared).await?;
    complete(&ctx, std::slice::from_mut(&mut line)).await?;
    Reply::json(&line)
}

async fn decisions(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("result_id")?;
    open(&ctx, &user, "SELECT project_id FROM oe_cost_match_result WHERE id = $1", id).await?;
    Reply::json(&decided(&ctx, &[id]).await?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decimals_that_come_back_as_they_are() {
        let read = |text: &str| decimal(Value::from(text), 2, 4);
        for text in ["0", "0.8750", "12.5", "0.0000"] {
            assert_eq!(read(text).as_deref(), Some(text));
        }
        for text in ["", "-1", "00.5", "123", "0.12345", "1e2", " 1", "1.", ".5"] {
            assert_eq!(read(text), None, "{text}");
        }
        assert_eq!(decimal(Value::from(1.5), 2, 4), None);
    }
}

// Last, so that the macros above are in scope.
mod write;
