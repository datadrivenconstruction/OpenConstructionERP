//! Lean planning: master programmes, phases, look-aheads, constraints, weekly plans and calendars.
//!
//! Lists end their order in the id: equal dates or times would else change places between reads.

mod critical;
mod dashboard;
mod delay;
mod delay_check;
mod delay_write;
mod generated;
mod leveling;
mod lps;
mod quality;
#[macro_use]
mod records;
mod patch;
mod signals;
mod takt;
mod write;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, projects,
    stored::{Id, failed},
};
use records::Calendar;
use serde::Serialize;
use sqlx::{FromRow, postgres::PgRow};
use std::collections::HashSet;

use generated::{
    CommitmentResponse, ConstraintResponse, ListCommitments, ListConstraints, ListLookAheads, ListMasterSchedules,
    ListPhasePlans, ListRncs, ListWeeklyWorkPlans, LookAheadResponse, MasterScheduleResponse, PhasePlanResponse,
    RNCResponse, WeeklyWorkPlanResponse, commitment_response, constraint_response, look_ahead_response,
    master_schedule_response, phase_plan_response, rncresponse, weekly_work_plan_response,
};

const READ: &str = "schedule_advanced.read";

#[must_use]
pub fn module() -> Module {
    let by_query = Access::Project { permission: None, rule: Rule::Shared };
    let by_record = Access::NoProject { permission: None, reason: "the handler checks the project of the record" };
    let reads = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let records = Access::NoProject { permission: Some(READ), reason: "the handler checks the project of the record" };
    delay_write::declare(patch::declare(writes(generated::declare(Module::new("schedule_advanced")))))
        .get("list_delay_analyses", "/api/v1/schedule-advanced/delay-analyses", reads, State::On, delay::analyses)
        .get(
            "get_delay_analysis",
            "/api/v1/schedule-advanced/delay-analyses/{analysis_id}",
            records,
            State::On,
            delay::analysis,
        )
        .get("get_weekly_ppc", "/api/v1/schedule-advanced/{schedule_id}/ppc", records, State::On, delay::week)
        .reading(|ctx| ask::required(ask::day(ctx, "week")?).map(drop))
        .get("list_calendars", "/api/v1/schedule-advanced/calendars/", by_query, State::On, list_calendars)
        .get("get_calendar", "/api/v1/schedule-advanced/calendars/{cid}", by_record, State::On, get_calendar)
        .get(
            "current_look_ahead",
            "/api/v1/schedule-advanced/look-aheads/current",
            Access::SignedIn,
            State::On,
            current_look_ahead,
        )
        .reading(|ctx| Current::read(ctx).map(drop))
        .get(
            "constraints_log",
            "/api/v1/schedule-advanced/master-schedules/{master_id}/constraints-log",
            by_record,
            State::On,
            lps::constraints_log,
        )
        .reading(|ctx| lps::LogQuery::read(ctx).map(drop))
        .get(
            "ppc_history",
            "/api/v1/schedule-advanced/master-schedules/{master_id}/ppc-history",
            by_record,
            State::On,
            lps::ppc_history,
        )
        .get(
            "look_ahead_board",
            "/api/v1/schedule-advanced/look-aheads/{la_id}/board",
            by_record,
            State::On,
            lps::board,
        )
        .write_body(
            "run_cpm",
            Method::POST,
            "/api/v1/schedule-advanced/cpm",
            Access::Permission(READ),
            State::On,
            critical::run,
        )
        .write_body(
            "run_tia",
            Method::POST,
            "/api/v1/schedule-advanced/tia",
            Access::Permission(READ),
            State::On,
            critical::impact,
        )
        .write_body(
            "run_evm",
            Method::POST,
            "/api/v1/schedule-advanced/evm",
            Access::Permission(READ),
            State::On,
            critical::value,
        )
        .write(
            "compute_cpm_for_schedule",
            Method::POST,
            "/api/v1/schedule-advanced/{schedule_id}/compute-cpm",
            Access::NoProject {
                permission: Some("schedule_advanced.update"),
                reason: "the handler checks the project of the schedule",
            },
            State::On,
            critical::compute,
        )
        .write_body(
            "level_resources_for_schedule",
            Method::POST,
            "/api/v1/schedule-advanced/{schedule_id}/level-resources",
            Access::NoProject {
                permission: Some("schedule_advanced.update"),
                reason: "the handler checks the project of the schedule",
            },
            State::On,
            leveling::resources,
        )
        .write_body(
            "level_preview_for_schedule",
            Method::POST,
            "/api/v1/schedule-advanced/{schedule_id}/level-preview",
            records,
            State::On,
            leveling::preview,
        )
        .write(
            "schedule_quality_for_schedule",
            Method::POST,
            "/api/v1/schedule-advanced/{schedule_id}/schedule-quality",
            records,
            State::On,
            quality::report,
        )
        .write_rows(
            "baseline_delta",
            Method::POST,
            "/api/v1/schedule-advanced/baselines/{bid}/delta",
            records,
            State::On,
            critical::baseline_delta,
        )
        .get(
            "preview_delay_windows",
            "/api/v1/schedule-advanced/delay-analyses/{analysis_id}/windows/preview",
            records,
            State::On,
            critical::preview_windows,
        )
        .reading(|ctx| critical::mode(ctx).map(drop))
        .get(
            "validate_delay_analysis",
            "/api/v1/schedule-advanced/delay-analyses/{analysis_id}/validation",
            records,
            State::On,
            delay_check::validate,
        )
        .get(
            "look_ahead_readiness",
            "/api/v1/schedule-advanced/look-aheads/{la_id}/readiness",
            by_record,
            State::On,
            look_ahead_readiness,
        )
        .get(
            "master_schedule_dashboard",
            "/api/v1/schedule-advanced/master-schedules/{master_id}/dashboard",
            by_record,
            State::On,
            master_dashboard,
        )
        .get(
            "project_dashboard",
            "/api/v1/schedule-advanced/dashboard/project/{project_id}",
            by_query,
            State::On,
            dashboard::project_dashboard,
        )
        .get(
            "project_ppc_trend",
            "/api/v1/schedule-advanced/dashboard/project/{project_id}/ppc-trend",
            by_query,
            State::On,
            dashboard::ppc_trend,
        )
        .reading(|ctx| dashboard::TrendQuery::read(ctx).map(drop))
        .get(
            "project_rnc_pareto",
            "/api/v1/schedule-advanced/dashboard/project/{project_id}/rnc-pareto",
            by_query,
            State::On,
            dashboard::rnc_chart,
        )
        .reading(|ctx| dashboard::Period::read(ctx).map(drop))
        .get("rnc_pareto", "/api/v1/schedule-advanced/rncs/pareto", by_query, State::On, dashboard::rnc_counts)
        .reading(|ctx| dashboard::Period::read(ctx).map(drop))
        .get("list_baselines", "/api/v1/schedule-advanced/baselines/", by_record, State::On, takt::list_baselines)
        .get("get_baseline", "/api/v1/schedule-advanced/baselines/{bid}", by_record, State::On, takt::get_baseline)
        .get(
            "list_takt_schedules",
            "/api/v1/schedule-advanced/masters/{master_id}/takt-schedules",
            by_record,
            State::On,
            takt::list_takt_schedules,
        )
        .get(
            "get_takt_schedule",
            "/api/v1/schedule-advanced/takt-schedules/{takt_id}",
            by_record,
            State::On,
            takt::get_takt_schedule,
        )
        .get(
            "list_takt_activities",
            "/api/v1/schedule-advanced/takt-schedules/{takt_id}/activities",
            by_record,
            State::On,
            takt::list_takt_activities,
        )
}

/// What changes a programme. See `write`.
fn writes(module: Module) -> Module {
    let create = Some("schedule_advanced.create");
    let in_project = Access::ProjectInBody { permission: create, rule: Rule::Shared };
    let under = Access::NoProject { permission: create, reason: "the handler checks the project of the parent" };
    let of_record = "the handler checks the project of the record";
    let change = Access::NoProject { permission: Some("schedule_advanced.update"), reason: of_record };
    let remove = Access::NoProject { permission: Some("schedule_advanced.delete"), reason: of_record };
    let lean = |permission| Access::NoProject { permission: Some(permission), reason: of_record };
    module
        .write_body(
            "create_master_schedule",
            Method::POST,
            "/api/v1/schedule-advanced/master-schedules/",
            in_project,
            State::On,
            write::create_master,
        )
        .write_body(
            "update_master_schedule",
            Method::PATCH,
            "/api/v1/schedule-advanced/master-schedules/{master_id}",
            change,
            State::On,
            write::update_master,
        )
        .write(
            "delete_master_schedule",
            Method::DELETE,
            "/api/v1/schedule-advanced/master-schedules/{master_id}",
            remove,
            State::On,
            write::delete_master,
        )
        .write_body(
            "create_phase_plan",
            Method::POST,
            "/api/v1/schedule-advanced/phase-plans/",
            under,
            State::On,
            write::create_phase,
        )
        .write(
            "delete_phase_plan",
            Method::DELETE,
            "/api/v1/schedule-advanced/phase-plans/{phase_id}",
            remove,
            State::On,
            write::delete_phase,
        )
        .write(
            "pull_phase",
            Method::POST,
            "/api/v1/schedule-advanced/phase-plans/{phase_id}/pull",
            lean("schedule_advanced.pull_phase"),
            State::On,
            signals::pull_phase,
        )
        .write(
            "clear_constraint_endpoint",
            Method::POST,
            "/api/v1/schedule-advanced/constraints/{cid}/clear",
            lean("schedule_advanced.clear_constraint"),
            State::On,
            signals::clear_constraint,
        )
        .write(
            "commit_commitment_endpoint",
            Method::POST,
            "/api/v1/schedule-advanced/commitments/{cid}/commit",
            lean("schedule_advanced.commit"),
            State::On,
            signals::commit_commitment,
        )
        .write_body(
            "complete_commitment_endpoint",
            Method::POST,
            "/api/v1/schedule-advanced/commitments/{cid}/complete",
            lean("schedule_advanced.update"),
            State::On,
            signals::complete_commitment,
        )
        .write_body(
            "miss_commitment_endpoint",
            Method::POST,
            "/api/v1/schedule-advanced/commitments/{cid}/miss",
            lean("schedule_advanced.update"),
            State::On,
            signals::miss_commitment,
        )
        .write(
            "close_weekly_plan_endpoint",
            Method::POST,
            "/api/v1/schedule-advanced/weekly-work-plans/{wp_id}/close",
            lean("schedule_advanced.close_weekly"),
            State::On,
            signals::close_week,
        )
        .write_body(
            "create_baseline",
            Method::POST,
            "/api/v1/schedule-advanced/baselines/",
            lean("schedule_advanced.capture_baseline"),
            State::On,
            signals::capture_baseline,
        )
        .write_body(
            "capture_baseline_endpoint",
            Method::POST,
            "/api/v1/schedule-advanced/baselines/capture",
            lean("schedule_advanced.capture_baseline"),
            State::On,
            signals::capture_baseline,
        )
        .write(
            "compute_takt_line_of_balance",
            Method::POST,
            "/api/v1/schedule-advanced/takt-schedules/{takt_id}/compute-lob",
            lean("schedule_advanced.update"),
            State::On,
            signals::line_of_balance,
        )
        .write(
            "start_phase",
            Method::POST,
            "/api/v1/schedule-advanced/phase-plans/{phase_id}/start",
            change,
            State::On,
            write::start_phase,
        )
        .write_body(
            "create_look_ahead",
            Method::POST,
            "/api/v1/schedule-advanced/look-aheads/",
            under,
            State::On,
            write::create_look_ahead,
        )
        .write(
            "delete_look_ahead",
            Method::DELETE,
            "/api/v1/schedule-advanced/look-aheads/{la_id}",
            remove,
            State::On,
            write::delete_look_ahead,
        )
        .write_body(
            "create_constraint",
            Method::POST,
            "/api/v1/schedule-advanced/constraints/",
            under,
            State::On,
            write::create_constraint,
        )
        .write(
            "delete_constraint",
            Method::DELETE,
            "/api/v1/schedule-advanced/constraints/{cid}",
            remove,
            State::On,
            write::delete_constraint,
        )
        .write_body(
            "create_weekly_work_plan",
            Method::POST,
            "/api/v1/schedule-advanced/weekly-work-plans/",
            under,
            State::On,
            write::create_week,
        )
        .write(
            "delete_weekly_work_plan",
            Method::DELETE,
            "/api/v1/schedule-advanced/weekly-work-plans/{wp_id}",
            remove,
            State::On,
            write::delete_week,
        )
        .write_body(
            "create_commitment",
            Method::POST,
            "/api/v1/schedule-advanced/commitments/",
            under,
            State::On,
            write::create_commitment,
        )
        .write(
            "delete_commitment",
            Method::DELETE,
            "/api/v1/schedule-advanced/commitments/{cid}",
            remove,
            State::On,
            write::delete_commitment,
        )
        .write_body("create_rnc", Method::POST, "/api/v1/schedule-advanced/rncs/", under, State::On, write::create_rnc)
        .write(
            "delete_rnc",
            Method::DELETE,
            "/api/v1/schedule-advanced/rncs/{rid}",
            remove,
            State::On,
            write::delete_rnc,
        )
        .write_body(
            "create_calendar",
            Method::POST,
            "/api/v1/schedule-advanced/calendars/",
            in_project,
            State::On,
            write::create_calendar,
        )
        .write(
            "delete_calendar",
            Method::DELETE,
            "/api/v1/schedule-advanced/calendars/{cid}",
            remove,
            State::On,
            write::delete_calendar,
        )
        .write(
            "delete_takt_schedule",
            Method::DELETE,
            "/api/v1/schedule-advanced/takt-schedules/{takt_id}",
            remove,
            State::On,
            write::delete_takt,
        )
        .write(
            "delete_baseline",
            Method::DELETE,
            "/api/v1/schedule-advanced/baselines/{bid}",
            remove,
            State::On,
            write::delete_baseline,
        )
        .write(
            "delete_takt_activity",
            Method::DELETE,
            "/api/v1/schedule-advanced/takt-schedules/{takt_id}/activities/{activity_id}",
            remove,
            State::On,
            write::delete_takt_activity,
        )
}

// The project a record belongs to, by the chain Python walks.
const OF_MASTER: &str = "SELECT m.project_id FROM oe_schedule_advanced_master_schedule m WHERE m.id = $1";
const OF_PHASE: &str = "SELECT m.project_id FROM oe_schedule_advanced_phase_plan c \
    JOIN oe_schedule_advanced_master_schedule m ON m.id = c.master_schedule_id WHERE c.id = $1";
const OF_LOOK_AHEAD: &str = "SELECT m.project_id FROM oe_schedule_advanced_look_ahead c \
    JOIN oe_schedule_advanced_master_schedule m ON m.id = c.master_schedule_id WHERE c.id = $1";
const OF_CONSTRAINT: &str = "SELECT m.project_id FROM oe_schedule_advanced_constraint k \
    JOIN oe_schedule_advanced_look_ahead c ON c.id = k.look_ahead_id \
    JOIN oe_schedule_advanced_master_schedule m ON m.id = c.master_schedule_id WHERE k.id = $1";
const OF_WEEK: &str = "SELECT m.project_id FROM oe_schedule_advanced_weekly_plan c \
    JOIN oe_schedule_advanced_master_schedule m ON m.id = c.master_schedule_id WHERE c.id = $1";
const OF_COMMITMENT: &str = "SELECT m.project_id FROM oe_schedule_advanced_commitment k \
    JOIN oe_schedule_advanced_weekly_plan c ON c.id = k.week_plan_id \
    JOIN oe_schedule_advanced_master_schedule m ON m.id = c.master_schedule_id WHERE k.id = $1";
const OF_RNC: &str = "SELECT m.project_id FROM oe_schedule_advanced_rnc r \
    JOIN oe_schedule_advanced_commitment k ON k.id = r.commitment_id \
    JOIN oe_schedule_advanced_weekly_plan c ON c.id = k.week_plan_id \
    JOIN oe_schedule_advanced_master_schedule m ON m.id = c.master_schedule_id WHERE r.id = $1";
const OF_CALENDAR: &str = "SELECT c.project_id FROM oe_schedule_advanced_calendar c WHERE c.id = $1";

/// Let the user pass if the record is there and its project is open to them. A broken chain is
/// Python's to word.
async fn opened(ctx: &Ctx, user: &Principal, of_project: &'static str, id: &str) -> Result<(), Stop> {
    let project: Option<String> =
        sqlx::query_scalar(of_project).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let project = project.ok_or(Stop::Forward("no such record, which Python says"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await
}

/// The rows of `$1`.
async fn rows<T>(ctx: &Ctx, sql: &'static str, id: &str) -> Outcome
where
    T: for<'r> FromRow<'r, PgRow> + Serialize + Send + Unpin,
{
    let rows: Vec<T> = sqlx::query_as(sql).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

/// The one record `$1`.
async fn record<T>(ctx: &Ctx, sql: &'static str, id: &str) -> Outcome
where
    T: for<'r> FromRow<'r, PgRow> + Serialize + Send + Unpin,
{
    let row: Option<T> = sqlx::query_as(sql).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such record, which Python says"))?)
}

macro_rules! select {
    ($columns:ident, $rest:literal) => {
        concat!("SELECT ", $columns!(), $rest)
    };
}

const MASTERS: &str = select!(
    master_schedule_response,
    "FROM oe_schedule_advanced_master_schedule t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) \
     ORDER BY t.created_at DESC, t.id LIMIT $3 OFFSET $4"
);
const MASTER: &str = select!(master_schedule_response, "FROM oe_schedule_advanced_master_schedule t WHERE t.id = $1");
const PHASES: &str = select!(
    phase_plan_response,
    "FROM oe_schedule_advanced_phase_plan t WHERE t.master_schedule_id = $1 \
     ORDER BY t.planned_start ASC NULLS LAST, t.id"
);
const PHASE: &str = select!(phase_plan_response, "FROM oe_schedule_advanced_phase_plan t WHERE t.id = $1");
const LOOK_AHEADS: &str = select!(
    look_ahead_response,
    "FROM oe_schedule_advanced_look_ahead t WHERE t.master_schedule_id = $1 ORDER BY t.period_start DESC, t.id"
);
const LOOK_AHEAD: &str = select!(look_ahead_response, "FROM oe_schedule_advanced_look_ahead t WHERE t.id = $1");
const CURRENT: &str = select!(
    look_ahead_response,
    "FROM oe_schedule_advanced_look_ahead t WHERE t.master_schedule_id = $1 \
     AND t.period_start <= COALESCE($2::date, (now() AT TIME ZONE 'UTC')::date) \
     AND t.period_end >= COALESCE($2::date, (now() AT TIME ZONE 'UTC')::date) \
     ORDER BY t.generated_at DESC NULLS LAST, t.id LIMIT 1"
);
const CONSTRAINTS: &str = select!(
    constraint_response,
    "FROM oe_schedule_advanced_constraint t WHERE t.look_ahead_id = $1 ORDER BY t.created_at DESC, t.id"
);
const CONSTRAINT: &str = select!(constraint_response, "FROM oe_schedule_advanced_constraint t WHERE t.id = $1");
const WEEKS: &str = select!(
    weekly_work_plan_response,
    "FROM oe_schedule_advanced_weekly_plan t WHERE t.master_schedule_id = $1 \
     ORDER BY t.week_start_date DESC, t.id LIMIT $2"
);
const WEEK: &str = select!(weekly_work_plan_response, "FROM oe_schedule_advanced_weekly_plan t WHERE t.id = $1");
const COMMITMENTS: &str = select!(
    commitment_response,
    "FROM oe_schedule_advanced_commitment t WHERE t.week_plan_id = $1 ORDER BY t.created_at, t.id"
);
const COMMITMENT: &str = select!(commitment_response, "FROM oe_schedule_advanced_commitment t WHERE t.id = $1");
const RNCS: &str =
    select!(rncresponse, "FROM oe_schedule_advanced_rnc t WHERE t.commitment_id = $1 ORDER BY t.created_at DESC, t.id");
const RNC: &str = select!(rncresponse, "FROM oe_schedule_advanced_rnc t WHERE t.id = $1");

async fn list_master_schedules(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let asked = ListMasterSchedules::read(&ctx)?;
    let rows: Vec<MasterScheduleResponse> = sqlx::query_as(MASTERS)
        .bind(project)
        .bind(asked.status)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_master_schedule(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("master_id")?;
    opened(&ctx, &user, OF_MASTER, id).await?;
    record::<MasterScheduleResponse>(&ctx, MASTER, id).await
}

async fn list_phase_plans(ctx: Ctx, user: Principal) -> Outcome {
    let id = ListPhasePlans::read(&ctx)?.master_schedule_id;
    opened(&ctx, &user, OF_MASTER, id).await?;
    rows::<PhasePlanResponse>(&ctx, PHASES, id).await
}

async fn get_phase_plan(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("phase_id")?;
    opened(&ctx, &user, OF_PHASE, id).await?;
    record::<PhasePlanResponse>(&ctx, PHASE, id).await
}

async fn list_look_aheads(ctx: Ctx, user: Principal) -> Outcome {
    let id = ListLookAheads::read(&ctx)?.master_schedule_id;
    opened(&ctx, &user, OF_MASTER, id).await?;
    rows::<LookAheadResponse>(&ctx, LOOK_AHEADS, id).await
}

async fn get_look_ahead(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("la_id")?;
    opened(&ctx, &user, OF_LOOK_AHEAD, id).await?;
    record::<LookAheadResponse>(&ctx, LOOK_AHEAD, id).await
}

struct Current<'a> {
    master_schedule_id: &'a str,
    today: Option<&'a str>,
}

impl<'a> Current<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let master_schedule_id = ask::required(ask::id(ctx, "master_schedule_id")?)?;
        ask::day(ctx, "today")?;
        Ok(Self { master_schedule_id, today: ctx.query("today") })
    }
}

/// The plan whose window holds the day, or `null`.
async fn current_look_ahead(ctx: Ctx, user: Principal) -> Outcome {
    let asked = Current::read(&ctx)?;
    opened(&ctx, &user, OF_MASTER, asked.master_schedule_id).await?;
    let row: Option<LookAheadResponse> = sqlx::query_as(CURRENT)
        .bind(asked.master_schedule_id)
        .bind(asked.today)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&row)
}

async fn master_dashboard(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("master_id")?;
    let project: Option<String> =
        sqlx::query_scalar(OF_MASTER).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let project = project.ok_or(Stop::Forward("no such programme, which Python says"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    dashboard::of_project(&ctx.pool, &project).await
}

#[derive(Serialize)]
struct Blocker<'a> {
    id: &'a Id,
    #[serde(rename = "type")]
    kind: &'a str,
    description: &'a str,
    owner_user_id: Option<&'a Id>,
    target_clear_date: Option<&'a str>,
}

#[derive(Serialize)]
struct Readiness<'a> {
    task_ref: &'a str,
    is_ready: bool,
    open_count: usize,
    blockers: Vec<Blocker<'a>>,
}

/// One summary for each task the window holds a constraint of, in the order of the newest.
async fn look_ahead_readiness(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("la_id")?;
    opened(&ctx, &user, OF_LOOK_AHEAD, id).await?;
    let held: Vec<ConstraintResponse> =
        sqlx::query_as(CONSTRAINTS).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut seen = HashSet::new();
    let tasks = held.iter().map(|one| one.task_ref.0.as_str()).filter(|task| seen.insert(*task));
    let summaries = tasks.map(|task| {
        let blockers: Vec<_> = held
            .iter()
            .filter(|one| one.task_ref.0 == task && !["cleared", "cannot_clear"].contains(&one.status.as_str()))
            .map(|one| Blocker {
                id: &one.id,
                kind: &one.constraint_type,
                description: &one.description,
                owner_user_id: one.owner_user_id.as_ref(),
                target_clear_date: one.target_clear_date.as_deref(),
            })
            .collect();
        Readiness { task_ref: task, is_ready: blockers.is_empty(), open_count: blockers.len(), blockers }
    });
    Reply::json(&summaries.collect::<Vec<_>>())
}

async fn list_constraints(ctx: Ctx, user: Principal) -> Outcome {
    let id = ListConstraints::read(&ctx)?.look_ahead_id;
    opened(&ctx, &user, OF_LOOK_AHEAD, id).await?;
    rows::<ConstraintResponse>(&ctx, CONSTRAINTS, id).await
}

async fn get_constraint(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("cid")?;
    opened(&ctx, &user, OF_CONSTRAINT, id).await?;
    record::<ConstraintResponse>(&ctx, CONSTRAINT, id).await
}

async fn list_weekly_work_plans(ctx: Ctx, user: Principal) -> Outcome {
    let asked = ListWeeklyWorkPlans::read(&ctx)?;
    opened(&ctx, &user, OF_MASTER, asked.master_schedule_id).await?;
    let rows: Vec<WeeklyWorkPlanResponse> = sqlx::query_as(WEEKS)
        .bind(asked.master_schedule_id)
        .bind(asked.limit)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_weekly_work_plan(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("wp_id")?;
    opened(&ctx, &user, OF_WEEK, id).await?;
    record::<WeeklyWorkPlanResponse>(&ctx, WEEK, id).await
}

async fn list_commitments(ctx: Ctx, user: Principal) -> Outcome {
    let id = ListCommitments::read(&ctx)?.week_plan_id;
    opened(&ctx, &user, OF_WEEK, id).await?;
    rows::<CommitmentResponse>(&ctx, COMMITMENTS, id).await
}

async fn get_commitment(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("cid")?;
    opened(&ctx, &user, OF_COMMITMENT, id).await?;
    record::<CommitmentResponse>(&ctx, COMMITMENT, id).await
}

async fn list_rncs(ctx: Ctx, user: Principal) -> Outcome {
    let id = ListRncs::read(&ctx)?.commitment_id;
    opened(&ctx, &user, OF_COMMITMENT, id).await?;
    rows::<RNCResponse>(&ctx, RNCS, id).await
}

async fn get_rnc(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("rid")?;
    opened(&ctx, &user, OF_RNC, id).await?;
    record::<RNCResponse>(&ctx, RNC, id).await
}

const CALENDARS: &str = concat!(calendar!(), "WHERE c.project_id = $1 ORDER BY c.is_default DESC, c.name, c.id");
const CALENDAR: &str = concat!(calendar!(), "WHERE c.id = $1");

async fn list_calendars(ctx: Ctx, _: Principal) -> Outcome {
    let found: Vec<records::Row> =
        sqlx::query_as(CALENDARS).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&found.into_iter().map(Calendar::new).collect::<Result<Vec<_>, _>>()?)
}

async fn get_calendar(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("cid")?;
    opened(&ctx, &user, OF_CALENDAR, id).await?;
    let found: Option<records::Row> =
        sqlx::query_as(CALENDAR).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Calendar::new(found.ok_or(Stop::Forward("no such calendar, which Python says"))?)?)
}
