//! Changes of delay analyses, their events and fragnets, and two additions: a location of a takt
//! schedule and a week's commitment of a schedule. Python keeps no history of any of them and
//! publishes no event.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Written,
    body::{decimal, flag, id, list, one_of, record, stripped, whole},
    json::dumps,
    new_id,
    num::Num,
    projects,
    stored::failed,
};
use serde_json::{Map, Value, json};

use crate::{
    delay,
    patch::Sets,
    takt,
    write::{TAKT_OF, date, done, missing, opened},
};

const SCHEDULE_OF: &str = "SELECT s.project_id FROM oe_schedule_schedule s WHERE s.id = $1";
const METHOD: [&str; 5] = ["tia", "windows", "as_planned_vs_as_built", "impacted_as_planned", "collapsed_as_built"];
const OOS_MODE: [&str; 2] = ["retained_logic", "progress_override"];
const APPORTIONMENT: [&str; 4] = ["none", "dominant_cause", "time_but_for", "malmaison"];
const RESPONSIBILITY: [&str; 4] = ["employer", "contractor", "neutral", "shared"];
const INSERT_MODE: [&str; 4] = ["lengthen_activity", "insert_after", "insert_parallel", "suspend_resume"];

fn conflict(detail: impl Into<String>) -> Stop {
    Refusal::new(StatusCode::CONFLICT, detail.into()).into()
}

fn workday(value: &Value) -> Option<i64> {
    whole(i64::from(i32::MIN), i64::from(i32::MAX))(value)
}

fn short(most: usize) -> impl Fn(&Value) -> Option<String> {
    stripped(0, most)
}

fn or_empty(fields: &Fields, name: &str, most: usize) -> Result<String, Stop> {
    fields.get(name, stripped(0, most))?.or(String::new())
}

/// An analysis of a project the user may open, locked until the change is committed.
#[derive(sqlx::FromRow)]
struct Held {
    project_id: String,
    status: String,
    name: String,
    method: String,
    total_entitlement_days: i32,
    eot_claim_id: Option<String>,
}

async fn held(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, Held), Stop> {
    let id = ctx.id("analysis_id")?.to_owned();
    let found: Option<Held> = sqlx::query_as(
        "SELECT project_id, status, name, method, total_entitlement_days, eot_claim_id \
         FROM oe_schedule_advanced_delay_analysis WHERE id = $1 FOR NO KEY UPDATE",
    )
    .bind(&id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let found = found.ok_or_else(|| missing("Delay analysis not found"))?;
    projects::check(&ctx.pool, &found.project_id, user, Rule::Shared).await?;
    Ok((id, found))
}

fn assert_draft(analysis: &Held) -> Result<(), Stop> {
    if analysis.status == "draft" {
        return Ok(());
    }
    Err(conflict(format!("Delay analysis is '{}'; only a draft can be edited.", analysis.status)))
}

async fn draft(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<String, Stop> {
    let (id, analysis) = held(ctx, user, change).await?;
    assert_draft(&analysis)?;
    Ok(id)
}

/// The event in the path, which belongs to the analysis.
async fn event_in(ctx: &Ctx, change: &mut Change, analysis: &str) -> Result<String, Stop> {
    let id = ctx.id("event_id")?.to_owned();
    let of: Option<String> =
        sqlx::query_scalar("SELECT analysis_id FROM oe_schedule_advanced_delay_event WHERE id = $1 FOR NO KEY UPDATE")
            .bind(&id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    if of.as_deref() != Some(analysis) {
        return Err(missing("Delay event not found"));
    }
    Ok(id)
}

/// A claim raised from the analysis, while it exists, keeps the analysis as it is.
async fn refuse_if_claimed(change: &mut Change, analysis: &Held, doing: &str) -> Result<(), Stop> {
    let Some(claim) = &analysis.eot_claim_id else { return Ok(()) };
    let found: Option<String> = sqlx::query_scalar("SELECT id FROM oe_variations_eot_claim WHERE id = $1")
        .bind(claim)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    match found {
        Some(id) => Err(conflict(format!(
            "An EOT claim was already raised from this analysis (id={id}), so it cannot {doing}. Work on that claim \
             instead."
        ))),
        None => Ok(()),
    }
}

// ── Analyses ─────────────────────────────────────────────────────────

pub struct NewAnalysis {
    name: String,
    method: String,
    schedule: Option<String>,
    description: String,
    planned: Option<String>,
    built: Option<String>,
    oos_mode: String,
    apportionment: String,
    data_date: Option<String>,
}

impl Input for NewAnalysis {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            method: fields.get("method", one_of(&METHOD))?.or("tia".to_owned())?,
            schedule: fields.get("schedule_id", id)?.optional(),
            description: or_empty(fields, "description", 8000)?,
            planned: fields.get("as_planned_baseline_id", id)?.optional(),
            built: fields.get("as_built_snapshot_id", id)?.optional(),
            oos_mode: fields.get("oos_mode", one_of(&OOS_MODE))?.or("retained_logic".to_owned())?,
            apportionment: fields.get("apportionment_method", one_of(&APPORTIONMENT))?.or("malmaison".to_owned())?,
            data_date: fields.get("data_date", short(40))?.optional(),
        })
    }
}

async fn create_analysis(ctx: Ctx, user: Principal, new: NewAnalysis, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    if let Some(schedule) = &new.schedule {
        let of: Option<String> =
            sqlx::query_scalar(SCHEDULE_OF).bind(schedule).fetch_optional(change.db()).await.map_err(failed)?;
        if of.as_deref() != Some(project.as_str()) {
            return Err(missing("Schedule not found"));
        }
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_schedule_advanced_delay_analysis (id, created_at, updated_at, project_id, schedule_id, \
         method, name, description, as_planned_baseline_id, as_built_snapshot_id, oos_mode, data_date, \
         apportionment_method, status, window_count, total_entitlement_days, concurrent_days, result_json, \
         signature_snapshot, created_by, metadata) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, 'draft', 0, 0, 0, '{}'::json, \
         '{}'::json, $12, '{}'::json FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&project)
    .bind(&new.schedule)
    .bind(&new.method)
    .bind(&new.name)
    .bind(&new.description)
    .bind(&new.planned)
    .bind(&new.built)
    .bind(&new.oos_mode)
    .bind(&new.data_date)
    .bind(&new.apportionment)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&delay::full(change.db(), &id).await?)?.created();
    Ok(done(change, reply))
}

pub struct AnalysisPatch(Sets);

impl Input for AnalysisPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        let listed = |allowed: &'static [&'static str]| move |value: &Value| one_of(allowed)(value);
        sets.value(fields, "name", stripped(1, 255), "")?;
        sets.value(fields, "method", listed(&METHOD), "")?;
        sets.value(fields, "description", short(8000), "")?;
        sets.nullable(fields, "as_planned_baseline_id", id, "")?;
        sets.nullable(fields, "as_built_snapshot_id", id, "")?;
        sets.value(fields, "oos_mode", listed(&OOS_MODE), "")?;
        sets.value(fields, "apportionment_method", listed(&APPORTIONMENT), "")?;
        sets.nullable(fields, "data_date", short(40), "")?;
        Ok(Self(sets))
    }
}

async fn patch_analysis(ctx: Ctx, user: Principal, new: AnalysisPatch, mut change: Change) -> Result<Written, Stop> {
    let id = draft(&ctx, &user, &mut change).await?;
    new.0.save(&mut change, "oe_schedule_advanced_delay_analysis", &id).await?;
    let reply = Reply::json(&delay::full(change.db(), &id).await?)?;
    Ok(done(change, reply))
}

async fn delete_analysis(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, analysis) = held(&ctx, &user, &mut change).await?;
    if analysis.status == "issued" {
        return Err(conflict("An issued analysis cannot be deleted."));
    }
    refuse_if_claimed(&mut change, &analysis, "be deleted").await?;
    for sql in [
        "DELETE FROM oe_schedule_advanced_delay_window WHERE analysis_id = $1",
        "DELETE FROM oe_schedule_advanced_fragnet f USING oe_schedule_advanced_delay_event e \
         WHERE e.id = f.delay_event_id AND e.analysis_id = $1",
        "DELETE FROM oe_schedule_advanced_delay_event WHERE analysis_id = $1",
        "DELETE FROM oe_schedule_advanced_delay_analysis WHERE id = $1",
    ] {
        sqlx::query(sql).bind(&id).execute(change.db()).await?;
    }
    Ok(done(change, Reply::nothing()))
}

/// The claim and its link to the analysis. The lock on the analysis lets one claim through.
async fn raise_eot_claim(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, analysis) = held(&ctx, &user, &mut change).await?;
    if !matches!(analysis.status.as_str(), "computed" | "issued") {
        return Err(conflict("Compute the analysis before raising an EOT claim."));
    }
    refuse_if_claimed(&mut change, &analysis, "raise another").await?;
    let claim = new_id();
    let days = analysis.total_entitlement_days;
    let description = format!("Raised from forensic delay analysis '{}' ({}).", analysis.name, analysis.method);
    sqlx::query(
        "INSERT INTO oe_variations_eot_claim (id, created_at, updated_at, project_id, raised_at, raised_by, \
         description, root_cause_category, requested_days, critical_path_impact, status, decision_notes, \
         affected_activity_ref, tia_delta_days, tia_computed_at, delay_analysis_id) \
         SELECT $1, now, now, $2, iso, $3, $4, 'employer', $5, $6, 'draft', '', '', $5, iso, $7 \
         FROM clock_timestamp() now, \
         LATERAL (SELECT to_char(now AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"') AS iso) spelled",
    )
    .bind(&claim)
    .bind(&analysis.project_id)
    .bind(&user.id)
    .bind(&description)
    .bind(days)
    .bind(days > 0)
    .bind(&id)
    .execute(change.db())
    .await?;
    sqlx::query(
        "UPDATE oe_schedule_advanced_delay_analysis SET eot_claim_id = $2, updated_at = clock_timestamp() \
         WHERE id = $1",
    )
    .bind(&id)
    .bind(&claim)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&json!({"eot_claim_id": claim, "delay_analysis_id": id, "requested_days": days}))?;
    Ok(done(change, reply))
}

// ── Events and fragnets ──────────────────────────────────────────────

pub struct NewEvent {
    title: String,
    code: String,
    description: String,
    root_cause: String,
    responsibility: String,
    category: String,
    concurrent: bool,
    group: String,
    pacing: bool,
    source_type: Option<String>,
    source: Option<String>,
    activity: String,
    start: Option<String>,
    end: Option<String>,
    first_day: Option<i64>,
    last_day: Option<i64>,
}

impl Input for NewEvent {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            title: fields.get("title", stripped(1, 500))?.required()?,
            code: or_empty(fields, "code", 40)?,
            description: or_empty(fields, "description", 8000)?,
            root_cause: or_empty(fields, "root_cause", 8000)?,
            responsibility: fields.get("responsibility", one_of(&RESPONSIBILITY))?.or("employer".to_owned())?,
            category: or_empty(fields, "risk_event_category", 120)?,
            concurrent: fields.get("is_concurrent", flag)?.or(false)?,
            group: or_empty(fields, "concurrency_group", 80)?,
            pacing: fields.get("is_pacing", flag)?.or(false)?,
            source_type: fields.get("source_ref_type", short(40))?.optional(),
            source: fields.get("source_ref_id", id)?.optional(),
            activity: or_empty(fields, "insert_at_activity_ref", 255)?,
            start: fields.get("event_start", short(40))?.optional(),
            end: fields.get("event_end", short(40))?.optional(),
            first_day: fields.get("start_workday", workday)?.optional(),
            last_day: fields.get("end_workday", workday)?.optional(),
        })
    }
}

async fn add_event(ctx: Ctx, user: Principal, new: NewEvent, mut change: Change) -> Result<Written, Stop> {
    let analysis = draft(&ctx, &user, &mut change).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_schedule_advanced_delay_event (id, created_at, updated_at, analysis_id, code, title, \
         description, root_cause, responsibility, risk_event_category, is_concurrent, concurrency_group, is_pacing, \
         source_ref_type, source_ref_id, insert_at_activity_ref, event_start, event_end, start_workday, \
         end_workday, metadata) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, \
         $17::text::int, $18::text::int, '{}'::json FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&analysis)
    .bind(&new.code)
    .bind(&new.title)
    .bind(&new.description)
    .bind(&new.root_cause)
    .bind(&new.responsibility)
    .bind(&new.category)
    .bind(new.concurrent)
    .bind(&new.group)
    .bind(new.pacing)
    .bind(&new.source_type)
    .bind(&new.source)
    .bind(&new.activity)
    .bind(&new.start)
    .bind(&new.end)
    .bind(new.first_day.map(|day| day.to_string()))
    .bind(new.last_day.map(|day| day.to_string()))
    .execute(change.db())
    .await?;
    let reply = Reply::json(&delay::event_of(change.db(), &id).await?)?.created();
    Ok(done(change, reply))
}

pub struct EventPatch(Sets);

impl Input for EventPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sets = Sets::default();
        sets.value(fields, "title", stripped(1, 500), "")?;
        sets.value(fields, "code", short(40), "")?;
        sets.value(fields, "description", short(8000), "")?;
        sets.value(fields, "root_cause", short(8000), "")?;
        sets.value(fields, "responsibility", |value: &Value| one_of(&RESPONSIBILITY)(value), "")?;
        sets.value(fields, "risk_event_category", short(120), "")?;
        sets.value(fields, "is_concurrent", flag, "::text::boolean")?;
        sets.value(fields, "concurrency_group", short(80), "")?;
        sets.value(fields, "is_pacing", flag, "::text::boolean")?;
        sets.value(fields, "insert_at_activity_ref", short(255), "")?;
        sets.nullable(fields, "event_start", short(40), "")?;
        sets.nullable(fields, "event_end", short(40), "")?;
        sets.nullable(fields, "start_workday", workday, "::text::int")?;
        sets.nullable(fields, "end_workday", workday, "::text::int")?;
        Ok(Self(sets))
    }
}

async fn patch_event(ctx: Ctx, user: Principal, new: EventPatch, mut change: Change) -> Result<Written, Stop> {
    let analysis = draft(&ctx, &user, &mut change).await?;
    let id = event_in(&ctx, &mut change, &analysis).await?;
    new.0.save(&mut change, "oe_schedule_advanced_delay_event", &id).await?;
    let reply = Reply::json(&delay::event_of(change.db(), &id).await?)?;
    Ok(done(change, reply))
}

const DROP_FRAGNETS: &str = "DELETE FROM oe_schedule_advanced_fragnet WHERE delay_event_id = $1";

async fn delete_event(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let analysis = draft(&ctx, &user, &mut change).await?;
    let id = event_in(&ctx, &mut change, &analysis).await?;
    for sql in [DROP_FRAGNETS, "DELETE FROM oe_schedule_advanced_delay_event WHERE id = $1"] {
        sqlx::query(sql).bind(&id).execute(change.db()).await?;
    }
    Ok(done(change, Reply::nothing()))
}

pub struct NewFragnet {
    mode: String,
    activity: String,
    days: i64,
    activities: Vec<Map<String, Value>>,
    rewires: Vec<Map<String, Value>>,
    window: Option<i64>,
}

impl Input for NewFragnet {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            mode: fields.get("insert_mode", one_of(&INSERT_MODE))?.or("lengthen_activity".to_owned())?,
            activity: fields.get("insert_at_activity_ref", stripped(1, 255))?.required()?,
            days: fields.get("added_duration_days", whole(0, 100_000))?.or(0)?,
            activities: fields.get("fragnet_activities", list(0, usize::MAX, record))?.or(Vec::new())?,
            rewires: fields.get("rewires", list(0, usize::MAX, record))?.or(Vec::new())?,
            window: fields.get("applies_in_window", workday)?.optional(),
        })
    }
}

/// An event has one fragnet: the new one takes the place of what was there.
async fn set_fragnet(ctx: Ctx, user: Principal, new: NewFragnet, mut change: Change) -> Result<Written, Stop> {
    let analysis = draft(&ctx, &user, &mut change).await?;
    let event = event_in(&ctx, &mut change, &analysis).await?;
    sqlx::query(DROP_FRAGNETS).bind(&event).execute(change.db()).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_schedule_advanced_fragnet (id, created_at, updated_at, delay_event_id, insert_mode, \
         insert_at_activity_ref, added_duration_days, fragnet_activities, rewires, applies_in_window, metadata) \
         SELECT $1, now, now, $2, $3, $4, $5::text::int, $6::text::json, $7::text::json, $8::text::int, \
         '{}'::json FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&event)
    .bind(&new.mode)
    .bind(&new.activity)
    .bind(new.days.to_string())
    .bind(dumps(&json!(new.activities)))
    .bind(dumps(&json!(new.rewires)))
    .bind(new.window.map(|window| window.to_string()))
    .execute(change.db())
    .await?;
    let stored = delay::fragnet_of(change.db(), &id).await?;
    let reply = Reply::json(&stored)?.ordered_as(&new.activities)?.ordered_as(&new.rewires)?;
    Ok(done(change, reply))
}

// ── Takt locations and weekly commitments ────────────────────────────

pub struct NewLocation {
    order: i64,
    name: String,
    description: String,
    area: Option<Num>,
}

impl Input for NewLocation {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            order: fields.get("sequence_order", whole(1, i64::from(i32::MAX)))?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            description: or_empty(fields, "description", usize::MAX)?,
            area: fields.get("work_area_sqm", decimal(12, 2))?.optional(),
        })
    }
}

async fn add_location(ctx: Ctx, user: Principal, new: NewLocation, mut change: Change) -> Result<Written, Stop> {
    let takt = ctx.id("takt_id")?.to_owned();
    opened(&ctx, &user, &mut change, TAKT_OF, &takt, "TaktSchedule not found").await?;
    // The lock keeps the count right when two locations arrive at once.
    let found: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_schedule_advanced_takt_schedule WHERE id = $1 FOR NO KEY UPDATE")
            .bind(&takt)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    if found.is_none() {
        return Err(missing("TaktSchedule not found"));
    }
    let id = new_id();
    let area = new.area.map(|area| area.to_string());
    sqlx::query(
        "INSERT INTO oe_schedule_advanced_takt_location (id, created_at, updated_at, takt_schedule_id, \
         sequence_order, name, description, work_area_sqm) \
         SELECT $1, now, now, $2, $3::text::int, $4, $5, $6::text::numeric FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&takt)
    .bind(new.order.to_string())
    .bind(&new.name)
    .bind(&new.description)
    .bind(&area)
    .execute(change.db())
    .await?;
    sqlx::query(
        "UPDATE oe_schedule_advanced_takt_schedule SET location_sequence_count = \
         (SELECT count(*) FROM oe_schedule_advanced_takt_location WHERE takt_schedule_id = $1), \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&takt)
    .execute(change.db())
    .await?;
    let row = takt::location_of(change.db(), &id).await?;
    let mut body = serde_json::to_value(&row).map_err(|_| Stop::Forward("an answer that is no JSON"))?;
    // Python answers with the number as it was read, not as the column spells it.
    body["work_area_sqm"] = json!(area);
    let reply = Reply::json(&body)?.created();
    Ok(done(change, reply))
}

/// A share from 0 to 1 with four decimals. Zero is written `0`, however it was sent.
fn share(value: &Value) -> Option<Num> {
    let within = |number: &Num| !number.is_negative() && number.compare(Num::new(1, 0)).is_ok_and(|o| o.is_le());
    oe_core::body::amount(value).filter(within)?;
    let number = decimal(6, 4)(value).filter(within)?;
    Some(if number.is_zero() { Num::new(0, 0) } else { number })
}

pub struct NewWeek {
    activity: String,
    week: String,
    planned: Num,
    actual: Num,
}

impl Input for NewWeek {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            activity: fields.get("activity_id", id)?.required()?,
            week: fields.get("week_start", date)?.required()?,
            planned: fields.get("planned_complete_pct", share)?.or(Num::new(0, 0))?,
            actual: fields.get("actual_complete_pct", share)?.or(Num::new(0, 0))?,
        })
    }
}

/// What was done of what was promised, at most the whole, to four decimals.
fn reliability(planned: Num, actual: Num) -> Result<Num, Stop> {
    let ratio = if planned.is_positive() {
        let ratio = actual.over(planned)?;
        if ratio.compare(Num::new(1, 0))?.is_gt() { Num::new(1, 0) } else { ratio }
    } else {
        Num::new(0, 0)
    };
    ratio.round_even(4)
}

async fn create_week(ctx: Ctx, user: Principal, new: NewWeek, mut change: Change) -> Result<Written, Stop> {
    let schedule = ctx.id("schedule_id")?.to_owned();
    opened(&ctx, &user, &mut change, SCHEDULE_OF, &schedule, "Schedule not found").await?;
    let ppc = reliability(new.planned, new.actual)?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_schedule_advanced_weekly_commitment (id, created_at, updated_at, schedule_id, activity_id, \
         week_start, committed_by, planned_complete_pct, actual_complete_pct, ppc) \
         SELECT $1, now, now, $2, $3, $4::text::date, $5, $6::text::numeric, $7::text::numeric, $8::text::numeric \
         FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&schedule)
    .bind(&new.activity)
    .bind(&new.week)
    .bind(&user.id)
    .bind(new.planned.to_string())
    .bind(new.actual.to_string())
    .bind(ppc.to_string())
    .execute(change.db())
    .await?;
    let reply = Reply::json(&json!({
        "id": id,
        "schedule_id": schedule,
        "activity_id": new.activity,
        "week_start": new.week,
        "committed_by": user.id,
        "planned_complete_pct": new.planned,
        "actual_complete_pct": new.actual,
        "ppc": ppc,
    }))?
    .created();
    Ok(done(change, reply))
}

pub(crate) fn declare(module: Module) -> Module {
    let of_record = "the handler checks the project of the record";
    let change = Access::NoProject { permission: Some("schedule_advanced.update"), reason: of_record };
    let remove = Access::NoProject { permission: Some("schedule_advanced.delete"), reason: of_record };
    let commit = Access::NoProject { permission: Some("schedule_advanced.commit"), reason: of_record };
    let in_project = Access::Project { permission: Some("schedule_advanced.create"), rule: Rule::Shared };
    module
        .write_body(
            "create_delay_analysis",
            Method::POST,
            "/api/v1/schedule-advanced/delay-analyses",
            in_project,
            State::On,
            create_analysis,
        )
        .write_body(
            "patch_delay_analysis",
            Method::PATCH,
            "/api/v1/schedule-advanced/delay-analyses/{analysis_id}",
            change,
            State::On,
            patch_analysis,
        )
        .write(
            "delete_delay_analysis",
            Method::DELETE,
            "/api/v1/schedule-advanced/delay-analyses/{analysis_id}",
            remove,
            State::On,
            delete_analysis,
        )
        .write(
            "raise_eot_claim",
            Method::POST,
            "/api/v1/schedule-advanced/delay-analyses/{analysis_id}/raise-eot-claim",
            change,
            State::On,
            raise_eot_claim,
        )
        .write_body(
            "add_delay_event",
            Method::POST,
            "/api/v1/schedule-advanced/delay-analyses/{analysis_id}/events",
            change,
            State::On,
            add_event,
        )
        .write_body(
            "patch_delay_event",
            Method::PATCH,
            "/api/v1/schedule-advanced/delay-analyses/{analysis_id}/events/{event_id}",
            change,
            State::On,
            patch_event,
        )
        .write(
            "delete_delay_event",
            Method::DELETE,
            "/api/v1/schedule-advanced/delay-analyses/{analysis_id}/events/{event_id}",
            change,
            State::On,
            delete_event,
        )
        .write_body(
            "set_delay_fragnet",
            Method::PUT,
            "/api/v1/schedule-advanced/delay-analyses/{analysis_id}/events/{event_id}/fragnet",
            change,
            State::On,
            set_fragnet,
        )
        .write_body(
            "add_takt_location",
            Method::POST,
            "/api/v1/schedule-advanced/takt-schedules/{takt_id}/locations",
            change,
            State::On,
            add_location,
        )
        .write_body(
            "create_weekly_commitment",
            Method::POST,
            "/api/v1/schedule-advanced/{schedule_id}/commitments",
            commit,
            State::On,
            create_week,
        )
}
