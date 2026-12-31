//! What a recipient of an issued transmittal says back. Every refusal is left to Python to word.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Written,
    body::stripped, moment, projects, stored::failed,
};
use serde_json::{Value, json};

use crate::{Recipient, write::ROOT};

pub(crate) fn routes(module: Module) -> Module {
    let update = Access::NoProject { permission: Some("transmittals.update"), reason: ROOT };
    module
        .write_body(
            "acknowledge_receipt",
            Method::POST,
            "/api/v1/transmittals/{transmittal_id}/recipients/{recipient_id}/acknowledge/",
            update,
            State::On,
            acknowledge_receipt,
        )
        .write_body(
            "submit_response",
            Method::POST,
            "/api/v1/transmittals/{transmittal_id}/recipients/{recipient_id}/respond/",
            update,
            State::On,
            submit_response,
        )
}

/// What the announcement names of the transmittal and of the recipient.
struct Asked {
    transmittal: String,
    recipient: String,
    project: String,
    sender: Option<String>,
    user: Option<String>,
    code: String,
    title: String,
    status: String,
}

async fn asked(ctx: &Ctx, user: &Principal, change: &mut Change, responding: bool) -> Result<Asked, Stop> {
    let transmittal = ctx.id("transmittal_id")?.to_owned();
    let recipient = ctx.id("recipient_id")?.to_owned();
    type Head = (String, Option<String>, String, String, String);
    let head: Option<Head> = sqlx::query_as(
        "SELECT project_id, created_by, transmittal_number, subject, status FROM oe_transmittals_transmittal \
         WHERE id = $1 FOR UPDATE",
    )
    .bind(&transmittal)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let (project, sender, code, title, status) = head.ok_or(Stop::Forward("no such transmittal"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    if status != "issued" && status != "responded" {
        return Err(Stop::Forward("a transmittal that has not been issued"));
    }
    let row: Option<(Option<String>, bool, bool)> = sqlx::query_as(
        "SELECT recipient_user_id, acknowledged_at IS NOT NULL, responded_at IS NOT NULL \
         FROM oe_transmittals_recipient WHERE id = $1 AND transmittal_id = $2 FOR UPDATE",
    )
    .bind(&recipient)
    .bind(&transmittal)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let (user, acknowledged, responded) = row.ok_or(Stop::Forward("no such recipient on this transmittal"))?;
    if if responding { responded } else { acknowledged } {
        return Err(Stop::Forward("a recipient who has done this already"));
    }
    Ok(Asked { transmittal, recipient, project, sender, user, code, title, status })
}

macro_rules! answered {
    ($set:literal) => {
        concat!(
            "UPDATE oe_transmittals_recipient AS t SET ",
            $set,
            ", updated_at = clock_timestamp() WHERE t.id = $1 RETURNING t.id, t.transmittal_id, t.recipient_org_id, ",
            "t.recipient_user_id, t.recipient_name, t.recipient_email, t.action_required, ",
            moment!("t.acknowledged_at"),
            " AS acknowledged_at, t.response, ",
            moment!("t.responded_at"),
            " AS responded_at, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at"
        )
    };
}

fn told(name: &'static str, asked: &Asked, mut data: Value) -> Events {
    data["transmittal_id"] = json!(asked.transmittal);
    data["project_id"] = json!(asked.project);
    data["sender_user_id"] = json!(asked.sender);
    data["code"] = json!(asked.code);
    data["title"] = json!(asked.title);
    Events::Send(vec![Event {
        name,
        source_module: "oe_transmittals",
        object: format!("transmittal:{}", asked.transmittal),
        data,
    }])
}

struct Nothing;

impl Input for Nothing {
    fn read(_: &Ctx, _: &Fields) -> Result<Self, Stop> {
        Ok(Self)
    }
}

async fn acknowledge_receipt(ctx: Ctx, user: Principal, _: Nothing, mut change: Change) -> Result<Written, Stop> {
    let asked = asked(&ctx, &user, &mut change, false).await?;
    let row: Recipient = sqlx::query_as(answered!("acknowledged_at = clock_timestamp()"))
        .bind(&asked.recipient)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let events = told("transmittal.acknowledged", &asked, json!({"acknowledged_by_user_id": asked.user}));
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, History::Silent("Python keeps none"), events))
}

struct Response(String);

impl Input for Response {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("response", stripped(1, 5000))?.required()?))
    }
}

async fn submit_response(ctx: Ctx, user: Principal, new: Response, mut change: Change) -> Result<Written, Stop> {
    let asked = asked(&ctx, &user, &mut change, true).await?;
    let row: Recipient = sqlx::query_as(answered!("response = $2, responded_at = clock_timestamp()"))
        .bind(&asked.recipient)
        .bind(&new.0)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    if asked.status == "issued" {
        // The last answer closes the exchange.
        sqlx::query(
            "UPDATE oe_transmittals_transmittal SET status = 'responded', updated_at = clock_timestamp() \
             WHERE id = $1 AND NOT EXISTS (SELECT 1 FROM oe_transmittals_recipient \
             WHERE transmittal_id = $1 AND responded_at IS NULL)",
        )
        .bind(&asked.transmittal)
        .execute(change.db())
        .await
        .map_err(failed)?;
    }
    let summary: String = new.0.chars().take(200).collect();
    let events =
        told("transmittal.responded", &asked, json!({"responder_user_id": asked.user, "response_summary": summary}));
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, History::Silent("Python keeps none"), events))
}
