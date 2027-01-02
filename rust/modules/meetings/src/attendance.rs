//! Checking in, and walk-ins by name. A signature is an upload and stays with Python.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Written,
    body::stripped, moment, new_id, projects, stored::failed,
};
use serde_json::{Value, json};

const ROW: &str = concat!(
    "SELECT json_build_object('id', a.id, 'meeting_id', a.meeting_id, 'user_id', a.user_id, ",
    "'external_name', a.external_name, 'checked_in_at', ",
    moment!("a.checked_in_at"),
    ", 'signature_image_path', a.signature_image_path, 'created_at', ",
    moment!("a.created_at"),
    ", 'updated_at', ",
    moment!("a.updated_at"),
    ")::text FROM oe_meetings_attendance a WHERE a.id = $1"
);

const NEW: &str = "\
    INSERT INTO oe_meetings_attendance (id, created_at, updated_at, meeting_id, user_id, external_name, checked_in_at) \
    SELECT $1, t, t, $2, $3, $4, t FROM clock_timestamp() t";

pub fn declare(module: Module) -> Module {
    let access = Access::NoProject {
        permission: Some("meetings.update"),
        reason: "the handler checks the project of the meeting",
    };
    let check = "/api/v1/meetings/{meeting_id}/check-in/";
    let external = "/api/v1/meetings/{meeting_id}/external-attendee/";
    module.write_body("check_in_attendee", Method::POST, check, access, State::On, check_in).write_body(
        "record_external_attendee",
        Method::POST,
        external,
        access,
        State::On,
        walk_in,
    )
}

/// A signature that is there and not empty is written to disk by Python.
fn no_signature(fields: &Fields) -> Result<(), Stop> {
    match fields.get("signature_image_data", stripped(0, 2_000_000))?.optional() {
        Some(data) if !data.is_empty() => Err(Stop::Forward("a signature is an upload")),
        _ => Ok(()),
    }
}

pub struct CheckIn;

impl Input for CheckIn {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        no_signature(fields)?;
        Ok(Self)
    }
}

pub struct WalkIn(String);

impl Input for WalkIn {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        no_signature(fields)?;
        Ok(Self(fields.get("name", stripped(1, 200))?.required()?))
    }
}

async fn opened(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<String, Stop> {
    let id = ctx.id("meeting_id")?.to_owned();
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_meetings_meeting WHERE id = $1")
        .bind(&id)
        .fetch_optional(change.db())
        .await?;
    let project = project.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Meeting not found"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(id)
}

async fn answered(id: &str, change: &mut Change) -> Result<Value, Stop> {
    let row: String = sqlx::query_scalar(ROW).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    serde_json::from_str(&row).map_err(|_| Stop::Forward("a row Rust cannot write"))
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("Python writes no history for attendance");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

async fn check_in(ctx: Ctx, user: Principal, _: CheckIn, mut change: Change) -> Result<Written, Stop> {
    let meeting = opened(&ctx, &user, &mut change).await?;
    let there: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_meetings_attendance WHERE meeting_id = $1 AND user_id = $2 FOR UPDATE")
            .bind(&meeting)
            .bind(&user.id)
            .fetch_optional(change.db())
            .await?;
    let id = if let Some(id) = there {
        sqlx::query(
            "UPDATE oe_meetings_attendance SET checked_in_at = t, updated_at = t FROM clock_timestamp() t \
              WHERE id = $1",
        )
        .bind(&id)
        .execute(change.db())
        .await?;
        id
    } else {
        let id = new_id();
        sqlx::query(NEW).bind(&id).bind(&meeting).bind(&user.id).bind(None::<String>).execute(change.db()).await?;
        id
    };
    let row = answered(&id, &mut change).await?;
    done(change, Reply::json(&json!(row))?)
}

async fn walk_in(ctx: Ctx, user: Principal, new: WalkIn, mut change: Change) -> Result<Written, Stop> {
    let meeting = opened(&ctx, &user, &mut change).await?;
    let id = new_id();
    sqlx::query(NEW).bind(&id).bind(&meeting).bind(None::<String>).bind(&new.0).execute(change.db()).await?;
    let row = answered(&id, &mut change).await?;
    done(change, Reply::json(&row)?.created())
}
