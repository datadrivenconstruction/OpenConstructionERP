//! A new filled-in form: the fields of its template are copied onto it.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Written,
    body::{id, record, stripped},
    json::dumps,
    new_id, projects,
    stored::failed,
};
use serde_json::{Map, Value};

use super::Submission;

pub fn declare(module: Module) -> Module {
    let access = Access::NoProject {
        permission: Some("forms.create"),
        reason: "the handler checks the project named in the body",
    };
    module.write_body(
        "create_submission",
        Method::POST,
        "/api/v1/forms/submissions",
        access,
        State::On,
        create_submission,
    )
}

struct New {
    project: String,
    template: String,
    title: Option<String>,
    location: Option<String>,
    answers: Map<String, Value>,
    metadata: Map<String, Value>,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            template: fields.get("template_id", id)?.required()?,
            title: fields.get("title", stripped(0, 300))?.optional(),
            location: fields.get("location", stripped(0, 500))?.optional(),
            answers: fields.get("answers", record)?.or(Map::new())?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

/// The highest number after the last dash, and one.
fn next_suffix(numbers: &[String]) -> Result<u64, Stop> {
    const ODD: Stop = Stop::Forward("a form number Python reads in its own way");
    let mut highest = 0u64;
    for number in numbers {
        let suffix = number.rsplit('-').next().unwrap_or_default();
        if suffix.chars().any(|c| !c.is_ascii() && c.is_numeric()) {
            return Err(ODD);
        }
        if !suffix.is_empty() && suffix.bytes().all(|b| b.is_ascii_digit()) {
            highest = highest.max(suffix.parse().map_err(|_| ODD)?);
        }
    }
    highest.checked_add(1).ok_or(ODD)
}

const INSERT: &str = "INSERT INTO oe_forms_submission (id, project_id, template_id, submission_number, \
     template_name, template_category, template_version, template_snapshot, title, location, answers_data, \
     status, created_by, metadata, created_at, updated_at) \
     SELECT $1, $2, f.id, $3, f.name, f.category, COALESCE(NULLIF(f.version, 0), 1), \
     COALESCE(NULLIF(f.fields_data::text, 'null'), '[]')::json, $5, $6, $7::text::json, 'draft', $8, \
     $9::text::json, t, t FROM oe_forms_template f, clock_timestamp() t WHERE f.id = $4 \
     ON CONFLICT (project_id, submission_number) DO NOTHING";

async fn create_submission(ctx: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    projects::check(&ctx.pool, &new.project, &user, Rule::Shared).await?;
    let query = "SELECT project_id::text, status FROM oe_forms_template WHERE id = $1 FOR SHARE";
    let template: Option<(Option<String>, String)> =
        sqlx::query_as(query).bind(&new.template).fetch_optional(change.db()).await.map_err(failed)?;
    // The template of another project is not told apart from a missing one.
    let (_, status) = template
        .filter(|(owner, _)| owner.as_ref().is_none_or(|owner| *owner == new.project))
        .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Template not found"))?;
    if status == "archived" {
        let message = ctx.texts("locales")?.say("api_errors.form_template_archived", &[])?;
        return Err(Refusal::new(StatusCode::CONFLICT, message).into());
    }
    let numbers: Vec<String> =
        sqlx::query_scalar("SELECT submission_number FROM oe_forms_submission WHERE project_id = $1")
            .bind(&new.project)
            .fetch_all(change.db())
            .await
            .map_err(failed)?;
    let row = new_id();
    let done = sqlx::query(INSERT)
        .bind(&row)
        .bind(&new.project)
        .bind(format!("FRM-{:03}", next_suffix(&numbers)?))
        .bind(&new.template)
        .bind(new.title)
        .bind(new.location)
        .bind(dumps(&Value::Object(new.answers.clone())))
        .bind(&user.id)
        .bind(dumps(&Value::Object(new.metadata.clone())))
        .execute(change.db())
        .await
        .map_err(failed)?;
    if done.rows_affected() == 0 {
        return Err(Stop::Forward("another form took the number; Python draws the next"));
    }
    let made: Submission = sqlx::query_as(concat!(submission!(), "WHERE t.id = $1"))
        .bind(&row)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let reply = Reply::json(&made)?.ordered_as(&new.answers)?.ordered_as(&new.metadata)?.created();
    let history = History::Silent("Python writes no history for this change");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

#[cfg(test)]
mod tests {
    #[test]
    fn numbers_continue_after_the_highest() {
        let taken = ["FRM-002", "FRM-010", "old", "A-x"].map(str::to_owned);
        assert_eq!(super::next_suffix(&taken).unwrap(), 11);
        assert_eq!(super::next_suffix(&[]).unwrap(), 1);
    }
}
