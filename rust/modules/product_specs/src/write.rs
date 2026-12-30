//! Deleting a spec, turning a candidate down, removing a piece of evidence and recording the
//! client's sign-off. Refusals Python translates stay with Python.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Written,
    body::text,
    new_id, projects,
    stored::failed,
};
use serde_json::json;

use crate::specs;

const SILENT: (History, Events) =
    (History::Silent("product specs keep their own history"), Events::Silent("and publish no event"));

pub fn declare(module: Module) -> Module {
    let by = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the spec",
    };
    module
        .write(
            "delete_spec",
            Method::DELETE,
            "/api/v1/product-specs/specs/{spec_id}",
            by("product_specs.write"),
            State::On,
            delete_spec,
        )
        .write_body(
            "reject_candidate",
            Method::POST,
            "/api/v1/product-specs/specs/{spec_id}/candidates/{candidate_id}/reject",
            by("product_specs.write"),
            State::On,
            reject_candidate,
        )
        .write(
            "remove_evidence",
            Method::DELETE,
            "/api/v1/product-specs/specs/{spec_id}/candidates/{candidate_id}/evidence/{evidence_id}",
            by("product_specs.write"),
            State::On,
            remove_evidence,
        )
        .write_body(
            "client_approval",
            Method::POST,
            "/api/v1/product-specs/specs/{spec_id}/client-approval",
            by("product_specs.approve"),
            State::On,
            client_approval,
        )
}

fn missing(what: &'static str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, what).into()
}

#[derive(sqlx::FromRow)]
struct Held {
    status: String,
    approved_candidate_id: Option<String>,
    client_approval: Option<String>,
}

/// The spec of the path, locked, once its project lets the user pass.
async fn owned(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Held, Stop> {
    let found: Option<(String,)> =
        sqlx::query_as("SELECT project_id FROM oe_product_specs_spec WHERE id = $1 FOR UPDATE")
            .bind(ctx.id("spec_id")?)
            .fetch_optional(change.db())
            .await?;
    let (project,) = found.ok_or_else(|| missing("Product spec not found"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(sqlx::query_as(
        "SELECT status, approved_candidate_id, client_approval FROM oe_product_specs_spec WHERE id = $1",
    )
    .bind(ctx.id("spec_id")?)
    .fetch_one(change.db())
    .await?)
}

async fn candidate_of(ctx: &Ctx, change: &mut Change) -> Result<(), Stop> {
    let found: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_product_specs_candidate WHERE id = $1 AND spec_id = $2 FOR UPDATE")
            .bind(ctx.id("candidate_id")?)
            .bind(ctx.id("spec_id")?)
            .fetch_optional(change.db())
            .await?;
    found.map(drop).ok_or_else(|| missing("Candidate not found"))
}

/// The answer: the whole spec as it now is.
async fn answer(ctx: &Ctx, mut change: Change) -> Result<Written, Stop> {
    let spec = specs::written(change.db(), ctx.id("spec_id")?).await?;
    let spec = spec.ok_or(Stop::Forward("a spec that has just gone"))?;
    let reply = Reply::json(&spec)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

async fn delete_spec(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    if owned(&ctx, &user, &mut change).await?.status == "procured" {
        return Err(Stop::Forward("Python translates this refusal"));
    }
    // Candidates, evidence, links and events go with it by their foreign keys.
    sqlx::query("DELETE FROM oe_product_specs_spec WHERE id = $1")
        .bind(ctx.id("spec_id")?)
        .execute(change.db())
        .await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

pub struct Rejection {
    reason: String,
}

impl Input for Rejection {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { reason: fields.get("reason", text(1, 2000))?.required()? })
    }
}

async fn reject_candidate(ctx: Ctx, user: Principal, new: Rejection, mut change: Change) -> Result<Written, Stop> {
    let spec = owned(&ctx, &user, &mut change).await?;
    candidate_of(&ctx, &mut change).await?;
    if spec.approved_candidate_id.as_deref() == Some(ctx.id("candidate_id")?) {
        return Err(Stop::Forward("Python translates this refusal"));
    }
    sqlx::query(
        "UPDATE oe_product_specs_candidate SET decision = 'rejected', decision_reason = $2, decided_by = $3, \
         decided_at = clock_timestamp(), updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(ctx.id("candidate_id")?)
    .bind(&new.reason)
    .bind(&user.id)
    .execute(change.db())
    .await
    .map_err(failed)?;
    answer(&ctx, change).await
}

async fn remove_evidence(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    owned(&ctx, &user, &mut change).await?;
    candidate_of(&ctx, &mut change).await?;
    let gone = sqlx::query("DELETE FROM oe_product_specs_evidence WHERE id = $1 AND candidate_id = $2")
        .bind(ctx.id("evidence_id")?)
        .bind(ctx.id("candidate_id")?)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(missing("Evidence not found"));
    }
    answer(&ctx, change).await
}

pub struct SignOff {
    reference: String,
}

impl Input for SignOff {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { reference: fields.get("reference", text(1, 255))?.required()? })
    }
}

async fn client_approval(ctx: Ctx, user: Principal, new: SignOff, mut change: Change) -> Result<Written, Stop> {
    let spec = owned(&ctx, &user, &mut change).await?;
    if spec.client_approval.as_deref() != Some("required") {
        let detail = json!({
            "code": "client_approval_not_required",
            "message": "This spec is not waiting for client approval.",
        });
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    sqlx::query(
        "UPDATE oe_product_specs_spec SET client_approval = 'approved', client_approval_ref = $2, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(ctx.id("spec_id")?)
    .bind(&new.reference)
    .execute(change.db())
    .await
    .map_err(failed)?;
    sqlx::query(
        "INSERT INTO oe_product_specs_event (id, created_at, updated_at, spec_id, action, to_item_id, unit_rate, \
         reason, actor_id, payload) \
         SELECT $1, now, now, s.id, 'client_approved', s.approved_item_id, s.approved_unit_rate, $3, $4, '{}'::json \
         FROM oe_product_specs_spec s, clock_timestamp() now WHERE s.id = $2",
    )
    .bind(new_id())
    .bind(ctx.id("spec_id")?)
    .bind(&new.reference)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    answer(&ctx, change).await
}
