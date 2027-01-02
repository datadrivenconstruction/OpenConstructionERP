//! What review asks of a plan: `rules.submission_findings`, its submission and return, and what a
//! stage gate reads of it. Approval by hand stays in Python.

use std::collections::{BTreeMap, BTreeSet, HashSet};
use std::sync::Arc;

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, History, Module, Outcome, Principal, Refusal, Reply, Rule, State, Stop,
    Written, ask, governance,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};
use time::Date;

use crate::{
    absence::log,
    plan::{PLAN, action_refusal, activity, after, locked},
    positions::{entries, model_of, plan_pin, words},
    write::{FILE, refuse},
};

macro_rules! at {
    ($path:literal) => {
        concat!("/api/v1/staffing/projects/{project_id}/", $path)
    };
}

/// A share in hundredths; the columns hold two decimals.
fn cents(text: &str) -> i64 {
    let (whole, part) = text.split_once('.').unwrap_or((text, ""));
    let mut digits = part.bytes().chain(std::iter::repeat(b'0'));
    let mut next = || i64::from(digits.next().unwrap_or(b'0') - b'0');
    let tens = next() * 10;
    whole.parse::<i64>().unwrap_or(0) * 100 + tens + next()
}

#[derive(Serialize)]
struct Finding {
    code: &'static str,
    #[serde(rename = "ref")]
    of: String,
    severity: &'static str,
    detail: String,
}

fn finding(code: &'static str, of: &str, detail: &str) -> Finding {
    Finding { code, of: of.to_owned(), severity: "error", detail: detail.to_owned() }
}

#[derive(FromRow)]
struct Position {
    id: String,
    role_code: String,
    key_role: bool,
    handover_role: bool,
    required_before: Option<String>,
    entry_date: Option<Date>,
    exit_date: Option<Date>,
    fte: String,
    headcount: i32,
    status: String,
}

#[derive(FromRow)]
struct Fill {
    id: String,
    position_id: String,
    member: Option<String>,
    share: String,
    from_date: Date,
    to_date: Option<Date>,
    status: String,
}

async fn rows(ctx: &Ctx, db: &mut PgConnection) -> Result<(Vec<Position>, Vec<Fill>), Stop> {
    let positions = sqlx::query_as(
        "SELECT id, role_code, key_role, handover_role, required_before, entry_date, exit_date, fte::text AS fte, \
                headcount, status FROM oe_staffing_position WHERE project_id = $1 \
          ORDER BY sort_order, entry_date, id",
    )
    .bind(ctx.project()?)
    .fetch_all(&mut *db)
    .await?;
    let fills = sqlx::query_as(
        "SELECT id, position_id, roster_member_id AS member, fte_share::text AS share, from_date, to_date, status \
           FROM oe_staffing_fill WHERE project_id = $1 ORDER BY from_date, id",
    )
    .bind(ctx.project()?)
    .fetch_all(&mut *db)
    .await?;
    Ok((positions, fills))
}

/// `covered_fte`: the confirmed shares active on a day, or on any day without one.
fn covered<'a>(fills: impl Iterator<Item = &'a Fill>, day: Option<Date>) -> i64 {
    fills
        .filter(|fill| fill.status == "confirmed")
        .filter(|fill| day.is_none_or(|day| fill.from_date <= day && fill.to_date.is_none_or(|to| day <= to)))
        .map(|fill| cents(&fill.share))
        .sum()
}

fn short(position: &Position, fills: &[Fill], day: Option<Date>) -> bool {
    let own = fills.iter().filter(|fill| fill.position_id == position.id);
    covered(own, day) < cents(&position.fte) * i64::from(position.headcount)
}

/// `submission_findings` of the service: completeness, the figures of each position, one person over 1.0.
async fn findings(ctx: &Ctx, db: &mut PgConnection) -> Result<Vec<Finding>, Stop> {
    let Some(plan) = plan_pin(ctx, db).await? else {
        return refuse(ctx, StatusCode::NOT_FOUND, "plan_missing");
    };
    let model = model_of(ctx, &plan)?;
    let commissioning: Option<Date> =
        sqlx::query_scalar("SELECT commissioning_date FROM oe_staffing_plan WHERE id = $1")
            .bind(&plan.id)
            .fetch_one(&mut *db)
            .await?;
    let (positions, fills) = rows(ctx, db).await?;
    let handovers: Vec<(String, String, i32)> = sqlx::query_as(
        "SELECT from_fill_id, to_position_id, overlap_days FROM oe_staffing_handover WHERE project_id = $1 \
          ORDER BY created_at",
    )
    .bind(ctx.project()?)
    .fetch_all(&mut *db)
    .await?;
    let live = || positions.iter().filter(|position| position.status != "cancelled");
    let mut out = Vec::new();
    for role in entries(&model, "roles") {
        if role.get("key_role").and_then(Value::as_bool) != Some(true) {
            continue;
        }
        let code = role.get("code").and_then(Value::as_str).ok_or(Stop::Forward("a role without a code"))?;
        let planned = live().any(|position| position.role_code == code);
        if words(role, "phases").any(|phase| phase == "development" || phase == "execution") && !planned {
            out.push(finding("key_role_missing", code, ""));
        }
        if words(role, "phases").any(|phase| phase == "operation") {
            match commissioning {
                None => out.push(finding("commissioning_date_missing", code, "")),
                Some(start) => {
                    let mut own = live().filter(|position| position.role_code == code);
                    if !own.any(|position| position.entry_date.is_some_and(|entry| entry < start)) {
                        out.push(finding("operation_role_late", code, ""));
                    }
                }
            }
        }
    }
    let mut linked = HashSet::new();
    for (from_fill, to_position, overlap) in &handovers {
        let giver = fills.iter().find(|fill| &fill.id == from_fill).map(|fill| &fill.position_id);
        if *overlap > 0 && giver != Some(to_position) {
            linked.insert(to_position);
            linked.extend(giver);
        }
    }
    for position in live().filter(|position| position.handover_role && !linked.contains(&position.id)) {
        out.push(finding("handover_missing", &position.id, &position.role_code));
    }
    // The columns and the routes keep shares and headcounts in range; only the dates can be stored wrong.
    for position in &positions {
        let share = cents(&position.fte);
        if !(1..=100).contains(&share) {
            out.push(finding("fte_out_of_range", &position.id, ""));
        }
        if !(1..=999).contains(&position.headcount) {
            out.push(finding("headcount_invalid", &position.id, ""));
        }
        if position.entry_date.zip(position.exit_date).is_some_and(|(entry, exit)| exit < entry) {
            out.push(finding("exit_before_entry", &position.id, ""));
        }
    }
    let mut seen = HashSet::new();
    for member in fills.iter().filter_map(|fill| fill.member.as_ref()) {
        if !seen.insert(member) {
            continue;
        }
        let own = || fills.iter().filter(|fill| fill.member.as_ref() == Some(member));
        let days: BTreeSet<Date> = own().filter(|fill| fill.status == "confirmed").map(|fill| fill.from_date).collect();
        if let Some(day) = days.into_iter().find(|day| covered(own(), Some(*day)) > 100) {
            out.push(finding("person_overallocated", member, &day.to_string()));
        }
    }
    Ok(out)
}

#[derive(Serialize)]
struct Found {
    items: Vec<Finding>,
    total: usize,
    offset: usize,
    limit: usize,
    restricted_people: usize,
}

async fn plan_findings(ctx: Ctx, _: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    let items = findings(&ctx, &mut db).await?;
    let total = items.len();
    Reply::json(&Found { items, total, offset: 0, limit: total, restricted_people: 0 })
}

/// The refusal of `_refuse_open_findings`, with every finding.
fn incomplete(ctx: &Ctx, found: &[Finding]) -> Result<Stop, Stop> {
    let code = found.first().map_or("", |first| first.code);
    let key = format!("staffing.errors.{code}");
    let message = ctx.texts(FILE)?.say(&key, &[])?;
    let detail = json!({"code": code, "message_key": key, "message": message, "violations": found});
    Ok(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into())
}

/// The frame document that carries the plan: its id and the gates that require it.
async fn frame(
    ctx: &Ctx,
    db: &mut PgConnection,
    model: Option<&governance::Catalogue>,
) -> Result<Option<(String, Value)>, Stop> {
    let Some(host) = model.and_then(|model| model.host("staffing")) else { return Ok(None) };
    let found: Option<(String, Option<String>)> = sqlx::query_as(
        "SELECT id, required_at_gates::text FROM oe_governance_document WHERE project_id = $1 AND doc_type = $2 \
          ORDER BY id LIMIT 1",
    )
    .bind(ctx.project()?)
    .bind(&host.code)
    .fetch_optional(db)
    .await?;
    let read = |text: Option<String>| text.and_then(|text| serde_json::from_str(&text).ok()).unwrap_or(Value::Null);
    Ok(found.map(|(id, gates)| (id, read(gates))))
}

async fn submit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let plan = locked(&ctx, change.db()).await?;
    let governed = governance::catalogue(&ctx).await?;
    let document = frame(&ctx, change.db(), governed.as_deref()).await?.map(|found| found.0);
    let gates: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_governance_gate WHERE project_id = $1 AND NOT historic)")
            .bind(ctx.project()?)
            .fetch_one(change.db())
            .await?;
    if let Some(reason) = action_refusal("submit", &plan.status, true, document.is_some(), gates) {
        return refuse(&ctx, StatusCode::CONFLICT, reason);
    }
    let found = findings(&ctx, change.db()).await?;
    if !found.is_empty() {
        return Err(incomplete(&ctx, &found)?);
    }
    let why = if plan.status == "revising" { "revision submitted" } else { "plan submitted" };
    sqlx::query("UPDATE oe_staffing_plan SET status = 'in_review', updated_at = clock_timestamp() WHERE id = $1")
        .bind(&plan.id)
        .execute(change.db())
        .await?;
    sqlx::query(
        "UPDATE oe_staffing_plan SET governance_document_id = $2, submitted_by = $3, \
                submitted_at = clock_timestamp(), updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&plan.id)
    .bind(&document)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = after(&ctx, &user, &mut change).await?;
    let moved = log(&ctx, PLAN, &plan.id, plan.status, "in_review".to_owned(), why)?;
    let row = History::Rows(vec![activity(&plan.id, "plan_submitted", Map::new())]);
    let event = Event {
        name: "staffing.plan.submitted",
        source_module: "staffing",
        object: format!("{PLAN}:{}", plan.id),
        data: json!({"project_id": ctx.project()?, "plan_id": plan.id}),
    };
    Ok(change.done(reply, History::Several(vec![moved, row]), Events::Send(vec![event])))
}

async fn return_plan(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let plan = locked(&ctx, change.db()).await?;
    if plan.status != "in_review" {
        return refuse(&ctx, StatusCode::CONFLICT, "plan_not_in_review");
    }
    sqlx::query("UPDATE oe_staffing_plan SET status = 'draft', updated_at = clock_timestamp() WHERE id = $1")
        .bind(&plan.id)
        .execute(change.db())
        .await?;
    let reply = after(&ctx, &user, &mut change).await?;
    let moved = log(&ctx, PLAN, &plan.id, plan.status, "draft".to_owned(), "plan returned")?;
    let row = History::Rows(vec![activity(&plan.id, "plan_returned", Map::new())]);
    let events = Events::Silent("staffing publishes nothing for a returned plan");
    Ok(change.done(reply, History::Several(vec![moved, row]), events))
}

#[derive(FromRow)]
struct Status {
    status: String,
    snapshot: bool,
}

/// `readiness`, what the governance gate reads of the plan.
async fn readiness(ctx: Ctx, _: Principal) -> Outcome {
    let gate_code = ask::required(ask::text(&ctx, "gate_code", 0, 64)?)?;
    // Governance is read before a connection is held: a second one taken beside it can starve the pool.
    let model = governance::catalogue(&ctx).await?;
    let gates = match &model {
        Some(model) => governance::gates(&ctx, model).await?,
        None => Vec::new(),
    };
    let mut db = ctx.pool.acquire().await?;
    let plan: Option<Status> = sqlx::query_as(
        "SELECT status, COALESCE(bound_snapshot::text, '{}') NOT IN ('{}', 'null') AS snapshot \
           FROM oe_staffing_plan WHERE project_id = $1",
    )
    .bind(ctx.project()?)
    .fetch_optional(&mut *db)
    .await?;
    let Some(plan) = plan else {
        return Reply::json(&json!({"in_use": false}));
    };
    if model.is_none() {
        let any: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_governance_gate WHERE project_id = $1 AND NOT historic)",
        )
        .bind(ctx.project()?)
        .fetch_one(&mut *db)
        .await?;
        if any {
            return Err(Stop::Forward("gates without a phase model"));
        }
    }
    let gate = gates.into_iter().find(|gate| gate.code == gate_code);
    let (Some(gate), Some(model)) = (gate, model) else {
        return refuse(&ctx, StatusCode::NOT_FOUND, "gate_not_found");
    };
    let tags: Arc<Vec<String>> = ctx.registry("tables/phase_capabilities.json")?;
    let enables = |phase: &str, tag: &String| {
        model.phases.iter().any(|row| row.code == phase && row.enables.iter().any(|one| one == tag))
    };
    let enabled: HashSet<&str> = tags.iter().filter(|tag| enables(&gate.to_phase, tag)).map(String::as_str).collect();
    let (positions, fills) = rows(&ctx, &mut db).await?;
    let live = || positions.iter().filter(|position| position.status != "cancelled" && position.key_role);
    let on_gate = |position: &&Position| position.required_before.as_deref().is_some_and(|tag| enabled.contains(tag));
    let key: Vec<Finding> = live()
        .filter(on_gate)
        .filter(|position| {
            let day = gate.target_date.map(|day| position.entry_date.map_or(day, |entry| day.max(entry)));
            short(position, &fills, day)
        })
        .map(|position| finding("key_role_not_filled_before_gate", &position.id, &position.role_code))
        .collect();
    let mut open: Vec<&str> = live()
        .filter(|position| !on_gate(position) && short(position, &fills, position.entry_date))
        .map(|position| position.role_code.as_str())
        .collect();
    open.sort_unstable();
    let asked: BTreeMap<&str, ()> = live()
        .filter_map(|position| position.required_before.as_deref())
        .filter(|tag| !tag.is_empty())
        .map(|tag| (tag, ()))
        .collect();
    let resolvable =
        |tag: &str| tags.iter().any(|one| one == tag && model.phases.iter().any(|phase| enables(&phase.code, one)));
    let unresolved: Vec<&str> = asked.keys().copied().filter(|tag| !resolvable(tag)).collect();
    let errors = findings(&ctx, &mut db).await?;
    let document = frame(&ctx, &mut db, Some(&*model)).await?;
    let required = document.as_ref().is_some_and(|(_, gates)| {
        gates.as_array().is_some_and(|gates| gates.iter().any(|code| code.as_str() == Some(gate_code)))
    });
    let submitted = matches!(plan.status.as_str(), "in_review" | "approved" | "binding")
        || (plan.status == "revising" && plan.snapshot);
    Reply::json(&json!({
        "in_use": true,
        "status": plan.status,
        "submitted": submitted,
        "frame_document_missing": document.is_none(),
        "frame_required": required,
        "key_roles_required": asked.keys().any(|tag| enabled.contains(tag)),
        "key_role_findings": key,
        "unresolved_tags": unresolved,
        "open_key_roles": open,
        "errors": errors,
    }))
}

pub fn declare(module: Module) -> Module {
    let read = Access::Project { permission: Some("staffing.read"), rule: Rule::Shared };
    let edit = Access::Project { permission: Some("staffing.edit"), rule: Rule::Shared };
    module
        .get("plan_findings", at!("plan/findings"), read, State::On, plan_findings)
        .write("submit_plan", Method::POST, at!("plan/submit"), edit, State::On, submit)
        .write("return_plan", Method::POST, at!("plan/return"), edit, State::On, return_plan)
        .get("readiness", at!("readiness"), read, State::On, readiness)
        .reading(|ctx| ask::required(ask::text(ctx, "gate_code", 0, 64)?).map(drop))
}
