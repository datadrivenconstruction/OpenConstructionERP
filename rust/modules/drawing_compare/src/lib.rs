//! Drawing compares: judging one change and deleting a compare. Comparing itself stays in Python.
//! Python keeps no history of either write and publishes no event.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    body::{one_of, stripped},
    moment, projects,
    stored,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let update = Access::NoProject {
        permission: Some("drawing_compare.update"),
        reason: "the handler checks the project of the compare",
    };
    let remove = Access::NoProject {
        permission: Some("drawing_compare.delete"),
        reason: "the handler checks the project of the compare",
    };
    Module::new("drawing_compare")
        .write_body(
            "update_change",
            Method::PATCH,
            "/api/v1/drawing-compare/changes/{change_id}",
            update,
            State::On,
            update_change,
        )
        .write(
            "delete_comparison",
            Method::DELETE,
            "/api/v1/drawing-compare/comparisons/{comparison_id}",
            remove,
            State::On,
            delete_comparison,
        )
}

const SILENT: (History, Events) =
    (History::Silent("drawing compares have no history"), Events::Silent("and publish no event"));
/// Python words the refusal in the language of the reader.
const MISSING: Stop = Stop::Forward("no such compare or change");

struct Judged {
    status: Option<String>,
    comment: Option<Option<String>>,
}

impl Input for Judged {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            // `status: null` leaves the status as it is.
            status: fields.get("status", one_of(&["open", "relevant", "not_relevant"]))?.optional(),
            comment: fields.get("comment", stripped(0, 5000))?.sent(),
        })
    }
}

#[derive(Serialize, sqlx::FromRow)]
struct Difference {
    id: Id,
    comparison_id: Id,
    seq: i32,
    kind: String,
    page: Option<i32>,
    x: f64,
    y: f64,
    w: f64,
    h: f64,
    score: Option<f64>,
    old_text: Option<String>,
    new_text: Option<String>,
    layer: Option<String>,
    entity_type: Option<String>,
    details: Stored<Record>,
    thumbnail: Option<String>,
    status: String,
    comment: Option<String>,
    rfi_id: Option<String>,
    markup_id: Option<String>,
    flagged_at: Option<String>,
    flagged_measurement_ids: Stored<Vec<String>>,
    flagged_annotation_ids: Stored<Vec<String>>,
    flagged_position_ids: Stored<Vec<String>>,
    reviewed_by: Option<String>,
    updated_at: String,
}

const DIFFERENCE: &str = concat!(
    "SELECT c.id, c.comparison_id, c.seq, c.kind, c.page, c.x, c.y, c.w, c.h, c.score, c.old_text, c.new_text, ",
    "c.layer, c.entity_type, c.details::text AS details, c.thumbnail, c.status, c.comment, c.rfi_id, c.markup_id, ",
    moment!("c.flagged_at"),
    " AS flagged_at, c.flagged_measurement_ids::text AS flagged_measurement_ids, ",
    "c.flagged_annotation_ids::text AS flagged_annotation_ids, ",
    "c.flagged_position_ids::text AS flagged_position_ids, c.reviewed_by, ",
    moment!("c.updated_at"),
    " AS updated_at FROM oe_drawing_compare_change c WHERE c.id = $1 FOR UPDATE"
);

/// The check of the project of a compare.
async fn may_open(ctx: &Ctx, user: &Principal, change: &mut Change, comparison: &str) -> Result<(), Stop> {
    let project: Option<String> = sqlx::query_scalar(
        "SELECT project_id::text FROM oe_drawing_compare_comparison WHERE id = $1 FOR NO KEY UPDATE",
    )
    .bind(comparison)
    .fetch_optional(change.db())
    .await?;
    projects::check(&ctx.pool, &project.ok_or(MISSING)?, user, Rule::Shared).await
}

async fn update_change(ctx: Ctx, user: Principal, new: Judged, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("change_id")?;
    let mut found: Difference = sqlx::query_as(DIFFERENCE)
        .bind(id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or(MISSING)?;
    may_open(&ctx, &user, &mut change, &found.comparison_id.0).await?;
    let mut update = Update::new("oe_drawing_compare_change");
    if let Some(status) = new.status {
        update.set("status", &found.status, status.clone());
        found.status = status;
    }
    if let Some(comment) = new.comment {
        let comment = comment.filter(|text| !text.is_empty());
        update.set("comment", &found.comment, comment.clone());
        found.comment = comment;
    }
    let reviewer = Some(user.id.clone());
    update.set("reviewed_by", &found.reviewed_by, reviewer.clone());
    found.reviewed_by = reviewer;
    if let Some(at) = update.run(&found.id.0, change.db()).await? {
        found.updated_at = at;
    }
    let numbers = [found.x, found.y, found.w, found.h, found.score.unwrap_or(0.0)];
    if !numbers.into_iter().all(stored::plain) {
        return Err(Stop::Forward("a number Python writes with an exponent"));
    }
    let reply = Reply::json(&found)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

async fn delete_comparison(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("comparison_id")?;
    may_open(&ctx, &user, &mut change, id).await?;
    // The changes go with their compare, by the foreign key.
    sqlx::query("DELETE FROM oe_drawing_compare_comparison WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::empty(), SILENT.0, SILENT.1))
}
