//! The steps of a subcontract change that move no money, and a new work package.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, State, Stop, Written,
    body::{decimal, id, stripped},
    moment, new_id,
    num::Num,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::Value;

use crate::{
    of_agreement, of_project,
    records::{Change as ChangeRow, change},
};

const UPDATE: &str = "subcontractors.update";

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the subcontract",
    };
    module
        .write(
            "submit_subcontract_change",
            Method::POST,
            "/api/v1/subcontractors/changes/{change_id}/submit/",
            of(UPDATE),
            State::On,
            submit,
        )
        .write(
            "withdraw_subcontract_change",
            Method::POST,
            "/api/v1/subcontractors/changes/{change_id}/withdraw/",
            of(UPDATE),
            State::On,
            withdraw,
        )
        .write_body(
            "reject_subcontract_change",
            Method::POST,
            "/api/v1/subcontractors/changes/{change_id}/reject/",
            of("subcontractors.approve_change"),
            State::On,
            reject,
        )
        .write_body(
            "create_work_package",
            Method::POST,
            "/api/v1/subcontractors/work-packages/",
            of("subcontractors.create"),
            State::On,
            create_work_package,
        )
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("Python keeps no history of this change");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

/// The step, from the states `_TRANSITIONS` of `change_chain.py` allows it from.
async fn moved(
    ctx: Ctx,
    user: Principal,
    mut change: Change,
    to: &'static str,
    from: &[&str],
    note: &str,
) -> Result<Written, Stop> {
    let id = ctx.id("change_id")?;
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_subcontractors_change WHERE id = $1 FOR NO KEY UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let (project, status) = found.ok_or(Stop::Forward("no such change, which Python says"))?;
    of_project(&ctx, &user, &project).await?;
    if !from.contains(&status.as_str()) {
        let detail = format!("Cannot move a change from '{status}' to '{to}'");
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let set = if to == "submitted" {
        "UPDATE oe_subcontractors_change SET status = $2, submitted_at = clock_timestamp(), \
         updated_at = clock_timestamp() WHERE id = $1 AND $3::text IS NOT NULL AND $4::text IS NOT NULL"
    } else {
        "UPDATE oe_subcontractors_change SET status = $2, decided_at = clock_timestamp(), decided_by = $3, \
         decision_note = $4, updated_at = clock_timestamp() WHERE id = $1"
    };
    sqlx::query(set).bind(id).bind(to).bind(&user.id).bind(note).execute(change.db()).await.map_err(failed)?;
    let row: ChangeRow =
        sqlx::query_as(concat!("SELECT ", change!(), "FROM oe_subcontractors_change t WHERE t.id = $1"))
            .bind(id)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    let reply = Reply::json(&row)?;
    done(change, reply)
}

async fn submit(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    moved(ctx, user, change, "submitted", &["draft"], "").await
}

async fn withdraw(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    moved(ctx, user, change, "withdrawn", &["draft", "submitted"], "").await
}

struct Decision(String);

impl Input for Decision {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let note = |value: &Value| value.as_str().filter(|note| note.chars().count() <= 5000).map(str::to_owned);
        Ok(Self(fields.get("note", note)?.or(String::new())?))
    }
}

async fn reject(ctx: Ctx, user: Principal, new: Decision, change: Change) -> Result<Written, Stop> {
    moved(ctx, user, change, "rejected", &["submitted"], &new.0).await
}

struct Package {
    agreement: String,
    name: String,
    scope: Option<String>,
    value: Num,
    percent: Num,
    status: String,
}

impl Input for Package {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let value = |value: &Value| decimal(18, 2)(value).filter(|n| n.compare(Num::ZERO).is_ok_and(|o| o.is_ge()));
        let percent = |value: &Value| {
            decimal(5, 2)(value).filter(|n| {
                n.compare(Num::ZERO).is_ok_and(|o| o.is_ge()) && n.compare(Num::HUNDRED).is_ok_and(|o| o.is_le())
            })
        };
        let status = |value: &Value| {
            stripped(0, 50)(value).filter(|status| ["planned", "in_progress", "completed"].contains(&status.as_str()))
        };
        if fields.get("contract_line_id", id)?.optional().is_some() {
            return Err(Stop::Forward("Python checks the line against the prime contract"));
        }
        Ok(Self {
            agreement: fields.get("agreement_id", id)?.required()?,
            name: fields.get("name", stripped(1, 500))?.required()?,
            scope: fields.get("scope", stripped(0, usize::MAX))?.optional(),
            value: fields.get("planned_value", value)?.or(Num::ZERO)?,
            percent: fields.get("completion_percent", percent)?.or(Num::ZERO)?,
            status: fields.get("status", status)?.or("planned".to_owned())?,
        })
    }
}

/// Python answers with the numbers as they were sent, not as the database keeps them.
#[derive(Serialize)]
struct Created {
    id: Id,
    agreement_id: Id,
    name: String,
    scope: Option<String>,
    planned_value: String,
    completion_percent: String,
    status: String,
    contract_line_id: Option<Id>,
    created_at: String,
    updated_at: String,
}

#[derive(sqlx::FromRow)]
struct Stamped {
    id: Id,
    agreement_id: Id,
    created_at: String,
    updated_at: String,
}

async fn create_work_package(ctx: Ctx, user: Principal, new: Package, mut change: Change) -> Result<Written, Stop> {
    let on_file: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_subcontractors_agreement WHERE id = $1)")
        .bind(&new.agreement)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    if !on_file {
        return Err(Stop::Forward("no such agreement, which Python says"));
    }
    of_agreement(&ctx, &user, &new.agreement).await?;
    let row: Stamped = sqlx::query_as(concat!(
        "INSERT INTO oe_subcontractors_work_package AS t (id, created_at, updated_at, agreement_id, name, scope, ",
        "planned_value, completion_percent, status) SELECT $1, n, n, $2, $3, $4, $5::text::numeric, ",
        "$6::text::numeric, $7 FROM clock_timestamp() n RETURNING t.id, t.agreement_id, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at"
    ))
    .bind(new_id())
    .bind(&new.agreement)
    .bind(&new.name)
    .bind(&new.scope)
    .bind(new.value.to_string())
    .bind(new.percent.to_string())
    .bind(&new.status)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&Created {
        id: row.id,
        agreement_id: row.agreement_id,
        name: new.name,
        scope: new.scope,
        planned_value: new.value.to_string(),
        completion_percent: new.percent.to_string(),
        status: new.status,
        contract_line_id: None,
        created_at: row.created_at,
        updated_at: row.updated_at,
    })?;
    done(change, reply.created())
}
