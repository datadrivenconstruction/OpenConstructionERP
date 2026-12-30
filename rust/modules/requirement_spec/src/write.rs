//! The switches of a specification: a source profile on or off, a source reviewed or stale, a
//! target confirmed or removed.
//!
//! Every refusal is translated by Python and is left to it.

use oe_core::{
    Activity, Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::{flag, text},
    stored::{Fraction, Id, failed},
};
use serde::Serialize;
use serde_json::Map;
use sqlx::FromRow;

use crate::{ProfileRow, Source, profile, source_select};

const MISSING: Stop = Stop::Forward("Python translates this refusal");

fn row(entity_type: &'static str, entity_id: String, action: &'static str) -> Activity {
    Activity { entity_type, entity_id, action, module: Some("requirement_spec"), metadata: Map::new() }
}

fn done(change: Change, reply: Reply, rows: Vec<Activity>) -> Written {
    let history = if rows.is_empty() {
        History::Silent("Python records nothing when there is nothing to record")
    } else {
        History::Rows(rows)
    };
    change.done(reply, history, Events::Silent("Python publishes no event"))
}

/// `ProfileActive`.
pub(crate) struct Active(bool);

impl Input for Active {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("is_active", flag)?.required()?))
    }
}

pub(crate) async fn set_profile_active(
    ctx: Ctx,
    _: Principal,
    new: Active,
    mut change: Change,
) -> Result<Written, Stop> {
    let (project, profile_id) = (ctx.project()?, ctx.id("profile_id")?);
    sqlx::query(
        "UPDATE oe_reqspec_profile SET is_active = $3, updated_at = clock_timestamp() \
         WHERE id = $1 AND project_id = $2 AND is_active <> $3",
    )
    .bind(profile_id)
    .bind(project)
    .bind(new.0)
    .execute(change.db())
    .await?;
    let kept: Option<ProfileRow> = sqlx::query_as(
        "SELECT id, code, name, source_kind, element_scheme, mapping::text AS mapping, is_active \
         FROM oe_reqspec_profile WHERE id = $1 AND project_id = $2",
    )
    .bind(profile_id)
    .bind(project)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let kept = profile(kept.ok_or(MISSING)?)?;
    let action = if new.0 { "activate" } else { "deactivate" };
    let rows = vec![row("requirement_spec_profile", profile_id.to_owned(), action)];
    let reply = Reply::json(&kept)?;
    Ok(done(change, reply, rows))
}

async fn source(change: &mut Change, source_id: &str) -> Result<Source, Stop> {
    sqlx::query_as(concat!(source_select!(), "WHERE s.id = $1"))
        .bind(source_id)
        .fetch_one(change.db())
        .await
        .map_err(failed)
}

pub(crate) async fn review_source(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let source_id = ctx.id("source_id")?.to_owned();
    let reviewed = sqlx::query(
        "UPDATE oe_reqspec_source SET status = 'reviewed', reviewed_by = $3, reviewed_at = clock_timestamp(), \
         updated_at = clock_timestamp() WHERE id = $1 AND project_id = $2 AND status = 'extracted'",
    )
    .bind(&source_id)
    .bind(ctx.project()?)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    if reviewed.rows_affected() == 0 {
        return Err(MISSING);
    }
    let kept = source(&mut change, &source_id).await?;
    let reply = Reply::json(&kept)?;
    Ok(done(change, reply, vec![row("requirement_spec_source", source_id, "review")]))
}

/// `SourceCheck`.
pub(crate) struct Check {
    profile_code: String,
    source_ref: String,
    source_hash: String,
}

impl Input for Check {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            profile_code: fields.get("profile_code", text(1, 40))?.required()?,
            source_ref: fields.get("source_ref", text(1, 500))?.required()?,
            source_hash: fields.get("source_hash", text(1, 64))?.required()?,
        })
    }
}

pub(crate) async fn check_source(ctx: Ctx, _: Principal, new: Check, mut change: Change) -> Result<Written, Stop> {
    let found: Option<Id> = sqlx::query_scalar(
        "SELECT s.id FROM oe_reqspec_source s JOIN oe_reqspec_profile p ON p.id = s.profile_id \
         WHERE p.project_id = $1 AND p.code = $2 AND s.source_ref = $3 FOR UPDATE OF s",
    )
    .bind(ctx.project()?)
    .bind(&new.profile_code)
    .bind(&new.source_ref)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let source_id = found.ok_or(MISSING)?.0;
    sqlx::query(
        "UPDATE oe_reqspec_source SET status = 'stale', updated_at = clock_timestamp() \
         WHERE id = $1 AND status IN ('extracted', 'reviewed') AND source_hash <> $2",
    )
    .bind(&source_id)
    .bind(&new.source_hash)
    .execute(change.db())
    .await?;
    let kept = source(&mut change, &source_id).await?;
    let reply = Reply::json(&kept)?;
    Ok(done(change, reply, Vec::new()))
}

#[derive(Serialize, FromRow)]
struct Target {
    id: Id,
    article_id: Id,
    requirement_id: Id,
    selector_kind: String,
    selector_ref: String,
    link_source: String,
    confidence: Option<Fraction>,
    confirmed: bool,
}

pub(crate) async fn confirm_target(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (project, target_id) = (ctx.project()?, ctx.id("target_id")?.to_owned());
    let confirmed = sqlx::query(
        "UPDATE oe_reqspec_target SET confirmed_by = $3, confirmed_at = clock_timestamp(), \
         updated_at = clock_timestamp() WHERE id = $1 AND project_id = $2 AND confirmed_by IS NULL",
    )
    .bind(&target_id)
    .bind(project)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let kept: Option<Target> = sqlx::query_as(
        "SELECT id, article_id, requirement_id, selector_kind, selector_ref, link_source, \
         confidence::float8 AS confidence, confirmed_by IS NOT NULL AS confirmed \
         FROM oe_reqspec_target WHERE id = $1 AND project_id = $2",
    )
    .bind(&target_id)
    .bind(project)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&kept.ok_or(MISSING)?)?;
    let rows = if confirmed.rows_affected() == 0 {
        Vec::new()
    } else {
        vec![row("requirement_spec_target", target_id, "confirm")]
    };
    Ok(done(change, reply, rows))
}

pub(crate) async fn remove_target(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let target_id = ctx.id("target_id")?.to_owned();
    let gone = sqlx::query("DELETE FROM oe_reqspec_target WHERE id = $1 AND project_id = $2")
        .bind(&target_id)
        .bind(ctx.project()?)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(MISSING);
    }
    Ok(done(change, Reply::nothing(), vec![row("requirement_spec_target", target_id, "delete")]))
}
