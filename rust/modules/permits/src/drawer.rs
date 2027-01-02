//! One application with its clock, its decisions and what may be done to it.

use http::StatusCode;
use oe_core::{
    Ctx, Outcome, Principal, Refusal, Reply, Stop,
    stored::{Id, failed},
    text::day,
    workdays::Workdays,
};
use serde::Serialize;
use serde_json::json;
use sqlx::{FromRow, PgConnection};
use time::Date;

use crate::{
    Application, With, applications, caller,
    clock::{Filed, Reading, Spec, ticks},
    filings, guards,
    outlook::{NAMED, today},
    types::types,
};

/// The clock of an application under its requirement, `deemed_status`.
pub(crate) async fn clock(ctx: &Ctx, db: &mut PgConnection, row: &Application, today: Date) -> Result<Reading, Stop> {
    let project = ctx.project()?;
    let types = types(ctx).await?.ok_or_else(|| NAMED.not_found(ctx, "roadmap_missing"))?;
    let (code, variant): (String, String) = sqlx::query_as(
        "SELECT permit_type_code, coalesce(clock_variant, '') FROM oe_permits_requirement \
          WHERE project_id = $1 AND id = $2",
    )
    .bind(project)
    .bind(&row.requirement_id.0)
    .fetch_one(&mut *db)
    .await?;
    let kind = types.get(&code).ok_or(Stop::Forward("a permit type the catalogue does not have"))?;
    let ticks = ticks(db, project, &row.id.0).await?;
    let filed = Filed {
        kind: &row.kind,
        state: &row.state,
        received: row.received_at.as_deref().and_then(day),
        validated: row.validated_at.as_deref().and_then(day),
    };
    let days = Workdays::of_project(ctx).await?;
    Spec::for_filing(kind, &variant, &row.kind)?.read(filed, &ticks, today, &days, None)
}

#[derive(Serialize)]
struct Deemed<'a> {
    application_id: &'a str,
    proposal: Option<&'static str>,
    requires_notice: bool,
    clock: Reading,
}

pub(crate) async fn deemed(ctx: Ctx, _: Principal) -> Outcome {
    let (id, today) = (ctx.id("application_id")?, today(&ctx)?);
    if types(&ctx).await?.is_none() {
        return Err(NAMED.not_found(&ctx, "roadmap_missing"));
    }
    let mut db = ctx.pool.acquire().await?;
    let row = applications::found(&mut db, ctx.project()?, id).await?;
    let row = row.ok_or_else(|| NAMED.not_found(&ctx, "application_not_found"))?;
    let clock = clock(&ctx, &mut db, &row, today).await?;
    let (proposal, requires_notice) = (clock.deemed_proposal, clock.deemed_requires_notice);
    Reply::json(&Deemed { application_id: id, proposal, requires_notice, clock })
}

#[derive(Serialize, FromRow)]
struct Ticked {
    id: Id,
    application_id: Id,
    kind: String,
    at: String,
    period: Option<i32>,
    unit: Option<String>,
    reason: String,
}

#[derive(Serialize)]
struct Drawer<'a> {
    #[serde(flatten)]
    row: &'a Application,
    clock: Reading,
    clock_events: Vec<Ticked>,
    decisions: Vec<With<'a, filings::Decision, guards::DecisionCan>>,
    allowed_targets: Vec<&'static str>,
    can: guards::ApplicationCan,
}

pub(crate) async fn show(ctx: Ctx, user: Principal) -> Outcome {
    let (project, id, today) = (ctx.project()?, ctx.id("application_id")?, today(&ctx)?);
    let caller = caller(&ctx, &user)?;
    let mut db = ctx.pool.acquire().await?;
    let row = applications::found(&mut db, project, id).await?;
    let missing = || Refusal::new(StatusCode::NOT_FOUND, json!({"code": "application_not_found"}));
    let row = row.ok_or_else(missing)?;
    let clock = clock(&ctx, &mut db, &row, today).await?;
    let mut decisions = filings::decisions(&mut db, project).await?;
    decisions.retain(|decision| decision.application_id.0 == id);
    let internal_review: bool =
        sqlx::query_scalar("SELECT internal_review FROM oe_permits_roadmap WHERE project_id = $1")
            .bind(project)
            .fetch_one(&mut *db)
            .await?;
    let mut can = guards::application(&row.state, internal_review, &caller);
    if can.files()
        && let Some(code) = applications::not_yet(&ctx, &user, &mut db, &row).await?
    {
        can.not_yet(code);
    }
    let clock_events: Vec<Ticked> = sqlx::query_as(
        "SELECT id, application_id, kind, event_date::text AS at, period, unit, reason FROM oe_permits_clock_event e \
          WHERE project_id = $1 AND application_id = $2 ORDER BY e.event_date, e.created_at",
    )
    .bind(project)
    .bind(id)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let decisions = decisions
        .iter()
        .map(|row| With { can: guards::decision(row.newest, row.conditions_pending, &caller), row })
        .collect();
    Reply::json(&Drawer { row: &row, clock, clock_events, decisions, allowed_targets: can.offered(), can })
}
