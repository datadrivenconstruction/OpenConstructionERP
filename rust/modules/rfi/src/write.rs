//! Deleting a request type, deleting or moving several requests at once, and answering a request. The
//! first two leave nothing in a history or on the bus.

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Event, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{id, list, text},
    projects,
    text::guid,
};
use serde::Serialize;
use serde_json::{Value, json};
use time::OffsetDateTime;

use crate::{ONE, Request, Row};

fn done(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("Python keeps no history of these"),
        Events::Silent("nor does it publish an event for them"),
    )
}

pub async fn delete_type(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let type_id = ctx.id("type_id")?;
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, code FROM oe_rfi_request_type WHERE id = $1 FOR UPDATE")
            .bind(type_id)
            .fetch_optional(change.db())
            .await?;
    let (project, code) = found.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Request type not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let used: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_rfi_rfi WHERE project_id = $1 AND request_type = $2")
        .bind(&project)
        .bind(&code)
        .fetch_one(change.db())
        .await?;
    if used > 0 {
        let detail = format!(
            "Request type '{code}' is used by {used} request(s); retire it (is_active = false) instead of deleting it."
        );
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    sqlx::query("DELETE FROM oe_rfi_request_type WHERE id = $1").bind(type_id).execute(change.db()).await?;
    Ok(done(change, Reply::empty()))
}

pub struct Ids {
    ids: Vec<String>,
}

impl Input for Ids {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { ids: fields.get("ids", list(1, 2000, id))?.required()? })
    }
}

pub struct IdsAndStatus {
    ids: Vec<String>,
    status: String,
}

impl Input for IdsAndStatus {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { ids: Ids::read(ctx, fields)?.ids, status: fields.get("status", text(1, 50))?.required()? })
    }
}

/// Those of the requests in a project the user owns or is a team member of; an admin has all. They stay
/// locked. Python also hides the projects of other partner packs, which only it knows about.
async fn allowed(change: &mut Change, user: &Principal, ids: &[String]) -> Result<Vec<String>, Stop> {
    let rows: Vec<(String, bool)> = sqlx::query_as(
        "SELECT r.id, p.metadata ->> 'partner_pack' IS NOT NULL FROM oe_rfi_rfi r \
         JOIN oe_projects_project p ON p.id = r.project_id \
         WHERE r.id = ANY($1) AND ($3 OR p.owner_id = $2 OR p.id IN (SELECT t.project_id FROM oe_teams_team t \
         JOIN oe_teams_membership m ON m.team_id = t.id WHERE m.user_id = $2)) FOR UPDATE OF r",
    )
    .bind(ids)
    .bind(&user.id)
    .bind(user.role.eq_ignore_ascii_case("admin"))
    .fetch_all(change.db())
    .await?;
    if rows.iter().any(|(_, packed)| *packed) {
        return Err(Stop::Forward("Python knows which partner pack is active"));
    }
    Ok(rows.into_iter().map(|(id, _)| id).collect())
}

#[derive(Serialize)]
struct Deleted {
    requested: usize,
    deleted: u64,
}

pub async fn delete_many(_: Ctx, user: Principal, body: Ids, mut change: Change) -> Result<Written, Stop> {
    let ids = allowed(&mut change, &user, &body.ids).await?;
    let deleted =
        sqlx::query("DELETE FROM oe_rfi_rfi WHERE id = ANY($1)").bind(&ids).execute(change.db()).await?.rows_affected();
    let reply = Reply::json(&Deleted { requested: body.ids.len(), deleted })?;
    Ok(done(change, reply))
}

#[derive(Serialize)]
struct Moved {
    requested: usize,
    updated: u64,
    status: String,
}

pub async fn move_many(_: Ctx, user: Principal, body: IdsAndStatus, mut change: Change) -> Result<Written, Stop> {
    if !["draft", "open", "answered", "closed", "void"].contains(&body.status.as_str()) {
        let detail = "Invalid status. Allowed: ['answered', 'closed', 'draft', 'open', 'void']";
        return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
    }
    let ids = allowed(&mut change, &user, &body.ids).await?;
    let updated = sqlx::query("UPDATE oe_rfi_rfi SET status = $2, updated_at = clock_timestamp() WHERE id = ANY($1)")
        .bind(&ids)
        .bind(&body.status)
        .execute(change.db())
        .await?
        .rows_affected();
    let reply = Reply::json(&Moved { requested: body.ids.len(), updated, status: body.status })?;
    Ok(done(change, reply))
}

/// Who may answer a request that is assigned to somebody else.
const ESCALATION: [&str; 3] = ["admin", "manager", "owner"];
/// `datetime.now(UTC).isoformat()`.
const ANSWERED_AT: &str = "SELECT replace(to_char(clock_timestamp() AT TIME ZONE 'UTC', \
    'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), '.000000+', '+')";

/// `RFIRespondRequest`
pub struct Answer(String);

/// Whether `strip_dangerous_html` could change the text: it removes some tags, event handlers and
/// addresses that run code. Anything that may be one of them is Python's.
fn may_be_stripped(text: &str) -> bool {
    if text.contains('<') {
        return true;
    }
    let lower = text.to_ascii_lowercase();
    text.contains('=') && (!text.is_ascii() || ["on", "href", "src", "action"].iter().any(|part| lower.contains(part)))
}

impl Input for Answer {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let answer = fields.get("official_response", text(1, 10_000))?.required()?;
        if may_be_stripped(&answer) {
            return Err(Stop::Forward("a text that Python may clean"));
        }
        Ok(Self(answer))
    }
}

#[derive(sqlx::FromRow)]
struct Asked {
    project_id: String,
    status: String,
    assigned_to: Option<String>,
    raised_by: Option<String>,
    ball_in_court: Option<String>,
    rfi_number: String,
    subject: String,
    cost_impact: bool,
    cost_impact_value: Option<String>,
    schedule_impact: bool,
    schedule_impact_days: Option<i32>,
}

pub async fn respond(ctx: Ctx, user: Principal, answer: Answer, mut change: Change) -> Result<Written, Stop> {
    let rfi = ctx.id("rfi_id")?;
    let found: Option<Asked> = sqlx::query_as(
        "SELECT project_id, status, assigned_to, raised_by, ball_in_court, rfi_number, subject, cost_impact, \
         cost_impact_value, schedule_impact, schedule_impact_days FROM oe_rfi_rfi WHERE id = $1 FOR UPDATE",
    )
    .bind(rfi)
    .fetch_optional(change.db())
    .await?;
    let found = found.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "RFI not found"))?;
    projects::check(&ctx.pool, &found.project_id, &user, Rule::Shared).await?;
    if found.status != "open" {
        let detail = format!("Cannot respond to an RFI with status '{}'. Allowed source states: open.", found.status);
        return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
    }
    let known = |value: Option<String>| value.filter(|value| !value.is_empty()).map(guid).transpose();
    let other = known(found.assigned_to)?.is_some_and(|assigned| assigned != user.id);
    if other && !ESCALATION.contains(&user.role.to_lowercase().as_str()) {
        let detail = "Only the assignee or an admin/manager may answer this RFI.";
        return Err(Refusal::new(StatusCode::FORBIDDEN, detail).into());
    }
    let raised_by = known(found.raised_by)?;
    let court = known(found.ball_in_court)?;
    let at: String = sqlx::query_scalar(ANSWERED_AT).fetch_one(change.db()).await?;
    sqlx::query(
        "UPDATE oe_rfi_rfi SET official_response = $2, responded_by = $3, responded_at = $4, status = 'answered', \
         ball_in_court = $5, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(rfi)
    .bind(&answer.0)
    .bind(&user.id)
    .bind(&at)
    .bind(&raised_by)
    .execute(change.db())
    .await?;
    let row: Row = sqlx::query_as(ONE).bind(rfi).fetch_one(change.db()).await?;
    let reply = Reply::json(&Request::new(row, OffsetDateTime::now_utc())?)?;

    let mut metadata = serde_json::Map::new();
    metadata.insert("rfi_number".into(), Value::from(found.rfi_number.clone()));
    metadata.insert("ball_in_court".into(), json!(raised_by));
    let row = Activity {
        entity_type: "rfi",
        entity_id: rfi.to_owned(),
        action: "status_changed",
        module: Some("rfi"),
        metadata,
    };
    let history = History::Moved { row, from: found.status.clone(), to: "answered".into() }
        .under("project", found.project_id.clone())
        .because("RFI answered via respond_to_rfi()")
        .between(
            Some(json!({"status": found.status, "ball_in_court": court})),
            Some(json!({"status": "answered", "ball_in_court": raised_by})),
        );
    let told = |name, data| Event { name, source_module: "oe_rfi", object: format!("rfi:{rfi}"), data };
    let mut events = vec![told(
        "rfi.responded",
        json!({
            "project_id": found.project_id,
            "rfi_id": rfi,
            "rfi_number": found.rfi_number,
            "subject": found.subject,
            "responded_by": user.id,
            "raised_by": raised_by,
            "ball_in_court": raised_by,
        }),
    )];
    // An answer with money attached: the change orders module drafts a change order from it.
    if found.cost_impact {
        events.push(told(
            "rfi.response.design_change",
            json!({
                "project_id": found.project_id,
                "rfi_id": rfi,
                "rfi_number": found.rfi_number,
                "subject": found.subject,
                "cost_impact": true,
                "cost_impact_value": found.cost_impact_value,
                "schedule_impact": found.schedule_impact,
                "schedule_impact_days": found.schedule_impact_days,
            }),
        ));
    }
    Ok(change.done(reply, history, Events::Send(events)))
}
