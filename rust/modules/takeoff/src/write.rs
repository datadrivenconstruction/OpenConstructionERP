//! The deletions, the answers to an AI run and the hand-over of exclusions. Saving and importing
//! recognition profiles stays with Python, which validates their documents.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written, ask,
    body::{flag, list, text},
    json::{self, dumps, truthy},
    projects,
    stored::{alike, failed},
    text::py_strip,
};
use serde_json::{Map, Value, json};
use sqlx::FromRow;

const UPDATE: &str = "takeoff.update";

pub(crate) fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("takeoff keeps no history of this");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

pub(crate) fn routes(module: Module) -> Module {
    let run = Access::NoProject { permission: Some(UPDATE), reason: "the handler checks the project of the run" };
    let item =
        Access::NoProject { permission: Some("takeoff.delete"), reason: "the handler checks the project of the item" };
    let named = Access::NoProject { permission: Some("takeoff.read"), reason: "the handler checks a named project" };
    let profile = Access::NoProject {
        permission: Some("takeoff.profiles.manage"),
        reason: "a recognition profile belongs to no project",
    };
    module
        .write("delete_scope_item", Method::DELETE, "/api/v1/takeoff/scope/{item_id}/", item, State::On, delete_item)
        .write(
            "copy_scope_exclusions",
            Method::POST,
            "/api/v1/takeoff/scope/copy-exclusions/",
            named,
            State::On,
            copy_exclusions,
        )
        .write(
            "delete_profile",
            Method::DELETE,
            "/api/v1/takeoff/ai-takeoff/profiles/{key}",
            profile,
            State::On,
            delete_profile,
        )
        .write_body("accept", Method::POST, "/api/v1/takeoff/ai-takeoff/runs/{run_id}/accept", run, State::On, accept)
        .write_body("reject", Method::POST, "/api/v1/takeoff/ai-takeoff/runs/{run_id}/reject", run, State::On, reject)
        .write("undo", Method::POST, "/api/v1/takeoff/ai-takeoff/runs/{run_id}/undo", run, State::On, undo)
        .write_body(
            "edit_candidate",
            Method::PATCH,
            "/api/v1/takeoff/ai-takeoff/runs/{run_id}/candidates/{measurement_id}",
            run,
            State::On,
            edit_candidate,
        )
}

async fn delete_item(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("item_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_takeoff_scope_item WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or(Stop::Forward("Python words this refusal"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_takeoff_scope_item WHERE id = $1").bind(id).execute(change.db()).await?;
    done(change, Reply::nothing())
}

async fn delete_profile(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let gone = sqlx::query("DELETE FROM oe_takeoff_recognition_profile WHERE key = $1")
        .bind(ctx.word("key")?)
        .execute(change.db())
        .await?;
    let reply = Reply::json(&json!({ "removed": gone.rows_affected() > 0 }))?;
    done(change, reply)
}

/// The note of a proposal. Another class for it reads the recognition profiles, which is Python's.
struct Edit {
    annotation: Option<String>,
}

impl Input for Edit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("class_key", text(0, 48))?.optional().is_some() {
            return Err(Stop::Forward("another class is checked against the profile"));
        }
        Ok(Self { annotation: fields.get("annotation", text(0, 500))?.optional() })
    }
}

async fn edit_candidate(ctx: Ctx, user: Principal, edit: Edit, mut change: Change) -> Result<Written, Stop> {
    let run = run_of(&ctx, &user, &mut change).await?;
    let id = ctx.id("measurement_id")?;
    let found: Option<(String, String)> = sqlx::query_as(
        "SELECT COALESCE(metadata::text, 'null'), review_status FROM oe_takeoff_measurement WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let found = found.map(|(metadata, status)| (serde_json::from_str::<Value>(&metadata).unwrap_or_default(), status));
    let Some((metadata, status)) = found.filter(|(metadata, _)| metadata["ai_takeoff_run_id"] == run.id.as_str())
    else {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "candidate_not_found").into());
    };
    if status != "proposed" {
        return Err(Refusal::new(StatusCode::CONFLICT, "candidate_already_decided").into());
    }
    sqlx::query(
        "UPDATE oe_takeoff_measurement SET annotation = COALESCE($2, annotation), updated_at = clock_timestamp() \
         WHERE id = $1",
    )
    .bind(id)
    .bind(edit.annotation)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&json!({
        "id": id,
        "class_key": metadata.get("class_key"),
        "unsure": metadata.get("unsure").cloned().unwrap_or(Value::Bool(false)),
    }))?;
    done(change, reply)
}

pub struct Decision {
    /// `None` for no list and for an empty one, which both mean every proposal.
    wanted: Option<Vec<String>>,
    min_confidence: Option<f64>,
    acknowledge_unsure: bool,
}

fn share(value: &Value) -> Option<f64> {
    value.as_f64().filter(|share| (0.0..=1.0).contains(share))
}

fn word(value: &Value) -> Option<String> {
    value.as_str().map(str::to_owned)
}

impl Input for Decision {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            wanted: fields.get("measurement_ids", list(0, usize::MAX, word))?.optional().filter(|ids| !ids.is_empty()),
            min_confidence: fields.get("min_confidence", share)?.optional(),
            acknowledge_unsure: fields.get("acknowledge_unsure", flag)?.or(false)?,
        })
    }
}

impl Decision {
    fn skips(&self, id: &str) -> bool {
        self.wanted.as_ref().is_some_and(|wanted| !wanted.iter().any(|one| one == id))
    }
}

struct Run {
    id: String,
    accepted: i32,
}

/// The pipeline run in the path, locked, if the user may open its project.
async fn run_of(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Run, Stop> {
    let id = ctx.id("run_id")?;
    let found: Option<(String, String, Option<i32>)> =
        sqlx::query_as("SELECT project_id, mode, accepted_count FROM oe_ai_takeoff_run WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let Some((project, _, accepted)) = found.filter(|(_, mode, _)| mode == "pipeline") else {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "run_not_found").into());
    };
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(Run { id: id.to_owned(), accepted: accepted.unwrap_or(0) })
}

#[derive(FromRow)]
struct Proposal {
    id: String,
    confidence: Option<f64>,
    unmeasured: bool,
    review_status: String,
    metadata: String,
    linked: bool,
}

/// What a run proposed, the newest first.
async fn proposals(run: &Run, change: &mut Change) -> Result<Vec<Proposal>, Stop> {
    sqlx::query_as(
        "SELECT id, confidence::float8 AS confidence, measurement_value IS NULL AS unmeasured, review_status, \
         COALESCE(metadata::text, 'null') AS metadata, COALESCE(linked_boq_position_id, '') <> '' AS linked \
         FROM oe_takeoff_measurement WHERE metadata->>'ai_takeoff_run_id' = $1 ORDER BY created_at DESC",
    )
    .bind(&run.id)
    .fetch_all(change.db())
    .await
    .map_err(failed)
}

async fn review(id: &str, status: &str, metadata: Option<String>, change: &mut Change) -> Result<(), Stop> {
    let mut update = Update::new("oe_takeoff_measurement");
    update.put("review_status", status.to_owned(), "");
    if let Some(metadata) = metadata {
        update.put("metadata", metadata, "::text::json");
    }
    update.run(id, change.db()).await?;
    Ok(())
}

async fn count(run: &Run, accepted: i32, status: &str, change: &mut Change) -> Result<(), Stop> {
    let mut update = Update::new("oe_ai_takeoff_run");
    update.put("accepted_count", accepted, "");
    update.put("status", status.to_owned(), "");
    update.run(&run.id, change.db()).await?;
    Ok(())
}

async fn accept(ctx: Ctx, user: Principal, asked: Decision, mut change: Change) -> Result<Written, Stop> {
    let run = run_of(&ctx, &user, &mut change).await?;
    let mut confirmed: Vec<String> = Vec::new();
    let (mut skipped, mut unsure_skipped, mut blocked) = (0, 0, 0);
    for row in proposals(&run, &mut change).await? {
        if row.review_status != "proposed" {
            continue;
        }
        let confidence = row.confidence.unwrap_or(0.0);
        if asked.skips(&row.id) || asked.min_confidence.is_some_and(|least| confidence < least) {
            skipped += 1;
            continue;
        }
        if row.unmeasured {
            blocked += 1;
            continue;
        }
        let metadata: Value = serde_json::from_str(&row.metadata).unwrap_or_default();
        let unsure = metadata.get("unsure").is_some_and(truthy);
        if unsure && !(asked.acknowledge_unsure && asked.wanted.is_some()) {
            unsure_skipped += 1;
            continue;
        }
        review(&row.id, "confirmed", None, &mut change).await?;
        confirmed.push(row.id);
    }
    if !confirmed.is_empty() {
        let added = i32::try_from(confirmed.len()).map_err(|_| Stop::Forward("too many proposals"))?;
        count(&run, run.accepted.saturating_add(added), "applied", &mut change).await?;
    }
    let reply = Reply::json(&json!({
        "confirmed": confirmed.len(),
        "measurement_ids": confirmed,
        "skipped": skipped,
        "unsure_skipped": unsure_skipped,
        "blocked": blocked,
    }))?;
    done(change, reply)
}

async fn reject(ctx: Ctx, user: Principal, asked: Decision, mut change: Change) -> Result<Written, Stop> {
    let run = run_of(&ctx, &user, &mut change).await?;
    let mut rejected = 0;
    for row in proposals(&run, &mut change).await? {
        if row.review_status != "proposed" || asked.skips(&row.id) {
            continue;
        }
        review(&row.id, "rejected", None, &mut change).await?;
        rejected += 1;
    }
    let reply = Reply::json(&json!({ "rejected": rejected }))?;
    done(change, reply)
}

async fn undo(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let run = run_of(&ctx, &user, &mut change).await?;
    let (mut undone, mut linked) = (0, 0);
    for row in proposals(&run, &mut change).await? {
        if row.review_status == "rejected" {
            continue;
        }
        if row.linked {
            linked += 1;
            continue;
        }
        let mut metadata: Map<String, Value> =
            serde_json::from_str(&row.metadata).map_err(|_| Stop::Forward("metadata of another shape"))?;
        if !metadata.values().all(alike) {
            return Err(Stop::Forward("a number Python writes in another form"));
        }
        metadata.insert("undone_with_run".to_owned(), Value::Bool(true));
        review(&row.id, "rejected", Some(dumps(&Value::Object(metadata))), &mut change).await?;
        undone += 1;
    }
    count(&run, linked, "undone", &mut change).await?;
    let reply = Reply::json(&json!({ "undone": undone, "kept_linked": linked }))?;
    done(change, reply)
}

#[derive(FromRow)]
struct Excluded {
    id: String,
    trade: String,
    zone: String,
    title: String,
    reason: String,
}

/// The line of the basis of estimate for one excluded item.
fn exclusion(item: &Excluded) -> Value {
    let what = if item.zone.is_empty() { item.title.clone() } else { format!("{} ({})", item.title, item.zone) };
    let text: String = format!("{what}: {}", py_strip(&item.reason)).chars().take(2000).collect();
    json!({
        "id": format!("scope-{}", item.id),
        "category": "exclusion",
        "text": text,
        "trade_code": null,
        "trade_label": Some(&item.trade).filter(|trade| !trade.is_empty()),
        "basis": "takeoff_scope",
        "source": "manual",
        "enabled": true,
        "linked_task_id": null,
    })
}

async fn copy_exclusions(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ask::required(ask::id(&ctx, "project_id")?)?;
    if !ctx.holds(&user, "estimate_basis.write")? {
        return Err(Stop::Forward("Python words this refusal"));
    }
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    let basis: Option<(String, String, String)> = sqlx::query_as(
        "SELECT id, status, COALESCE(exclusions::text, 'null') FROM oe_estimate_basis_document \
         WHERE project_id = $1 ORDER BY created_at DESC LIMIT 1 FOR UPDATE",
    )
    .bind(project)
    .fetch_optional(change.db())
    .await?;
    let Some((basis, _, stored)) = basis.filter(|(_, status, _)| status != "final") else {
        return Err(Stop::Forward("Python words this refusal"));
    };
    let items: Vec<Excluded> = sqlx::query_as(
        "SELECT id, trade, zone, title, reason FROM oe_takeoff_scope_item \
         WHERE project_id = $1 AND responsibility = 'excluded' ORDER BY trade, created_at, id",
    )
    .bind(project)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let mut lines = json::list(&stored)?;
    if !lines.iter().all(Value::is_object) {
        return Err(Stop::Forward("a stored exclusion of another shape"));
    }
    let new: Vec<Value> = items
        .iter()
        .map(exclusion)
        .filter(|line| !lines.iter().any(|known| known.get("id") == line.get("id")))
        .collect();
    let copied = new.len();
    if copied > 0 {
        lines.extend(new);
        let lines = Value::Array(lines);
        if !alike(&lines) {
            return Err(Stop::Forward("a number Python writes in another form"));
        }
        let mut update = Update::new("oe_estimate_basis_document");
        update.put("exclusions", dumps(&lines), "::text::json");
        update.run(&basis, change.db()).await?;
    }
    let reply = Reply::json(&json!({ "copied": copied }))?;
    done(change, reply)
}
