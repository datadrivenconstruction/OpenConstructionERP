//! Writing what is already there: a copy of a template, removing templates and submissions, and
//! saving a draft. Python keeps no history of this and publishes no event.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written,
    body::{record, stripped},
    json, new_id, projects,
    stored::{Record, failed},
    text,
};
use serde::Serialize;
use serde_json::{Value, json};

use crate::{Submission, Template};

const SILENT: (History, Events) = (History::Silent("forms have no history"), Events::Silent("and publish no event"));

pub fn declare(module: Module) -> Module {
    let by = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    module
        .write(
            "duplicate_template",
            Method::POST,
            "/api/v1/forms/templates/{template_id}/duplicate",
            by("forms.create"),
            State::On,
            duplicate_template,
        )
        .write(
            "delete_template",
            Method::DELETE,
            "/api/v1/forms/templates/{template_id}",
            by("forms.delete"),
            State::On,
            delete_template,
        )
        .write_body(
            "update_submission",
            Method::PATCH,
            "/api/v1/forms/submissions/{submission_id}",
            by("forms.update"),
            State::On,
            update_submission,
        )
        .write(
            "delete_submission",
            Method::DELETE,
            "/api/v1/forms/submissions/{submission_id}",
            by("forms.delete"),
            State::On,
            delete_submission,
        )
}

fn missing(what: &'static str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, what).into()
}

/// The template of the path, locked, once its project lets the user pass.
async fn template(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Template, Stop> {
    let found: Option<Template> = sqlx::query_as(concat!(template!(), "WHERE t.id = $1 FOR UPDATE"))
        .bind(ctx.id("template_id")?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let found = found.ok_or_else(|| missing("Template not found"))?;
    if let Some(project) = &found.project_id {
        projects::check(&ctx.pool, &project.0, user, Rule::Shared).await?;
    }
    Ok(found)
}

/// The submission of the path, locked, once its project lets the user pass.
async fn submission(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Submission, Stop> {
    let found: Option<Submission> = sqlx::query_as(concat!(submission!(), "WHERE t.id = $1 FOR UPDATE"))
        .bind(ctx.id("submission_id")?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let found = found.ok_or_else(|| missing("Submission not found"))?;
    projects::check(&ctx.pool, &found.project_id.0, user, Rule::Shared).await?;
    Ok(found)
}

/// A read column as Python stores it again.
fn again<T: Serialize>(value: &T) -> Result<String, Stop> {
    let value = serde_json::to_value(value).map_err(|_| Stop::Forward("a stored value of another shape"))?;
    Ok(json::dumps(&value))
}

async fn duplicate_template(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let source = template(&ctx, &user, &mut change).await?;
    let copy = new_id();
    let name: String = format!("{} (copy)", source.name).chars().take(300).collect();
    sqlx::query(
        "INSERT INTO oe_forms_template (id, created_at, updated_at, project_id, name, description, category, status, \
         version, fields_data, tags, is_seed, created_by, metadata) \
         SELECT $1, now, now, $2, $3, $4, $5, 'draft', 1, $6::text::json, $7::text::json, false, $8, $9::text::json \
         FROM clock_timestamp() now",
    )
    .bind(&copy)
    .bind(source.project_id.as_ref().map(|id| id.0.as_str()))
    .bind(&name)
    .bind(&source.description)
    .bind(&source.category)
    .bind(again(&source.fields)?)
    .bind(again(&source.tags)?)
    .bind(&user.id)
    .bind(json::dumps(&json!({"duplicated_from": source.id.0})))
    .execute(change.db())
    .await
    .map_err(failed)?;
    let stored: Template = sqlx::query_as(concat!(template!(), "WHERE t.id = $1"))
        .bind(&copy)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let reply = Reply::json(&stored)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

async fn delete_template(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let found = template(&ctx, &user, &mut change).await?;
    // Submissions keep their snapshot: their foreign key sets the template to null.
    sqlx::query("DELETE FROM oe_forms_template WHERE id = $1").bind(&found.id.0).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

/// A `dict[str, Any]` whose keys `str_strip_whitespace` leaves as they are.
fn as_sent(value: &Value) -> Option<Record> {
    record(value).filter(|fields| fields.keys().all(|key| key == text::py_strip(key.trim())))
}

pub struct Progress {
    title: Option<Option<String>>,
    location: Option<Option<String>>,
    answers: Option<Record>,
    metadata: Option<Record>,
}

impl Input for Progress {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            title: fields.get("title", stripped(0, 300))?.sent(),
            location: fields.get("location", stripped(0, 500))?.sent(),
            // A `null` here changes nothing.
            answers: fields.get("answers", as_sent)?.optional(),
            metadata: fields.get("metadata", as_sent)?.optional(),
        })
    }
}

async fn update_submission(ctx: Ctx, user: Principal, new: Progress, mut change: Change) -> Result<Written, Stop> {
    let mut found = submission(&ctx, &user, &mut change).await?;
    if found.status == "completed" {
        return Err(Refusal::new(StatusCode::BAD_REQUEST, "A completed submission can no longer be edited.").into());
    }
    // Every field that is sent is written, as `apply_update` does.
    let mut update = Update::new("oe_forms_submission");
    if let Some(title) = new.title {
        update.put("title", title, "");
    }
    if let Some(location) = new.location {
        update.put("location", location, "");
    }
    for (column, stored, sent) in
        [("answers_data", &mut found.answers.0, new.answers), ("metadata", &mut found.metadata.0, new.metadata)]
    {
        if let Some(sent) = sent {
            let mut merged = std::mem::take(stored);
            merged.extend(sent);
            update.put(column, json::dumps(&Value::Object(merged)), "::text::json");
        }
    }
    update.run(&found.id.0, change.db()).await?;
    let stored: Submission = sqlx::query_as(concat!(submission!(), "WHERE t.id = $1"))
        .bind(&found.id.0)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let reply = Reply::json(&stored)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

async fn delete_submission(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let found = submission(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_forms_submission WHERE id = $1").bind(&found.id.0).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}
