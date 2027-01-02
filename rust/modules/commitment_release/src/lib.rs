//! Commitment release: who fills each project role of the authority matrix, the authority schedules,
//! what was decided on an item, the terms of stopping it and the saved what-if runs.

mod evaluate;
mod history;
mod matrix;
mod references;
mod removals;
mod targets;

use std::{collections::HashMap, sync::Arc};

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop,
    catalogues::{self, Named},
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Value, json};

const PERMISSION: Option<&str> = Some("commitment.read");
const SCHEDULE: &str = "authority_schedule";
const ABORT: &str = "abort_basis";
const NAMED: Named = Named { module: "commitment_release", prefix: "commitment.errors" };

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: PERMISSION, rule: Rule::Shared };
    let of_user = Access::NoProject {
        permission: PERMISSION,
        reason: "a catalogue belongs to the user who wrote it, and only that user finds it",
    };
    let may = |permission| Access::Project { permission: Some(permission), rule: Rule::Shared };
    Module::new("commitment_release")
        .get(
            "get_matrix",
            "/api/v1/commitment-release/projects/{project_id}/matrix",
            of_project,
            State::On,
            matrix::get_matrix,
        )
        .get(
            "project_references",
            "/api/v1/commitment-release/projects/{project_id}/references",
            of_project,
            State::On,
            references::project_references,
        )
        .write(
            "remove_link",
            Method::DELETE,
            "/api/v1/commitment-release/projects/{project_id}/items/{item_id}/links/{link_id}",
            may("commitment.edit"),
            State::On,
            removals::remove_link,
        )
        .write(
            "remove_precondition",
            Method::DELETE,
            "/api/v1/commitment-release/projects/{project_id}/items/{item_id}/preconditions/{precondition_id}",
            may("commitment.manage"),
            State::On,
            removals::remove_precondition,
        )
        .get(
            "list_assignments",
            "/api/v1/commitment-release/projects/{project_id}/assignments",
            of_project,
            State::On,
            assignments,
        )
        .get(
            "project_capabilities",
            "/api/v1/commitment-release/projects/{project_id}/capabilities",
            of_project,
            State::On,
            history::capabilities,
        )
        .get(
            "release_history",
            "/api/v1/commitment-release/projects/{project_id}/items/{item_id}/releases",
            of_project,
            State::On,
            history::releases,
        )
        .get(
            "get_abort_terms",
            "/api/v1/commitment-release/projects/{project_id}/items/{item_id}/abort-terms",
            of_project,
            State::On,
            history::abort_terms,
        )
        .get(
            "transfer_targets",
            "/api/v1/commitment-release/projects/{project_id}/items/{item_id}/transfer-targets",
            Access::Project { permission: Some("commitment.manage"), rule: Rule::Shared },
            State::On,
            targets::transfer_targets,
        )
        .get(
            "list_scenarios",
            "/api/v1/commitment-release/projects/{project_id}/scenarios",
            of_project,
            State::On,
            history::scenarios,
        )
        .get(
            "list_schedules",
            "/api/v1/commitment-release/authority-schedules",
            Access::Permission("commitment.read"),
            State::On,
            schedules,
        )
        .get(
            "list_abort_bases",
            "/api/v1/commitment-release/abort-bases",
            Access::Permission("commitment.read"),
            State::On,
            abort_bases,
        )
        .write_body(
            "evaluate_schedule",
            Method::POST,
            "/api/v1/commitment-release/authority-schedules/evaluate",
            Access::Permission("commitment.read"),
            State::On,
            evaluate::evaluate_schedule,
        )
        .get(
            "diff_schedule",
            "/api/v1/commitment-release/authority-schedules/{catalogue_id}/diff",
            of_user,
            State::On,
            schedule_changes,
        )
}

async fn schedules(ctx: Ctx, user: Principal) -> Outcome {
    catalogues::page(&catalogues::available(&ctx, &user, SCHEDULE, None).await?)
}

/// The grounds an order can be stopped on, each with what its form asks for.
async fn abort_bases(ctx: Ctx, user: Principal) -> Outcome {
    let mut items = catalogues::available(&ctx, &user, ABORT, None).await?;
    let fields: Arc<HashMap<String, Value>> = ctx.registry("tables/abort_parameter_fields.json")?;
    for item in &mut items {
        let added = if item.get("source").and_then(Value::as_str) == Some("shipped") {
            let id = item.get("id").and_then(Value::as_str).unwrap_or_default();
            let body = catalogues::body(&ctx, ABORT, id, None)?;
            let (body, fields) =
                body.zip(fields.get(id)).ok_or(Stop::Forward("an abort basis that was not exported"))?;
            [body.get("method"), body.get("parameters"), Some(fields), body.get("source_url")]
                .map(|value| value.cloned().unwrap_or_default())
        } else if item.get("latest_version").is_none_or(Value::is_null) {
            // A draft cannot be chosen yet.
            [Value::Null, json!({}), json!([]), Value::Null]
        } else {
            return Err(Stop::Forward("Python reads the body of a catalogue of the user"));
        };
        for (name, value) in ["method", "parameters", "parameter_fields", "source_url"].into_iter().zip(added) {
            item.insert(name.to_owned(), value);
        }
    }
    catalogues::page(&items)
}

async fn schedule_changes(ctx: Ctx, user: Principal) -> Outcome {
    catalogues::changes(&ctx, &user, Some(SCHEDULE), NAMED).await
}

#[derive(Serialize, sqlx::FromRow)]
struct Assignment {
    id: Id,
    project_role: String,
    user_id: Id,
    deputy_user_id: Option<Id>,
    valid_from: Option<String>,
    valid_to: Option<String>,
}

#[derive(Serialize)]
struct Listed {
    items: Vec<Assignment>,
    total: usize,
    offset: usize,
    limit: usize,
}

async fn assignments(ctx: Ctx, _: Principal) -> Outcome {
    let items: Vec<Assignment> = sqlx::query_as(
        "SELECT id, project_role, user_id, deputy_user_id, valid_from, valid_to FROM oe_commitment_assignment \
          WHERE project_id = $1 ORDER BY project_role, created_at, id",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total = items.len();
    Reply::json(&Listed { items, total, offset: 0, limit: total })
}
