//! The programme: schedules, their activities and critical path, baselines, progress and work orders.
//!
//! Lists end their order in the id: equal dates or times would else change places between reads.

mod activity;
mod clean;
mod codes;
mod codes_assign;
mod codes_write;
mod events;
mod generated;
mod link_write;
mod plan_write;
mod profile_write;
mod reads;
mod stats;
mod wbs;

use http::Method;
use oe_core::{
    Access, Ctx, Events, History, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, ask, projects, room,
    stored::failed,
};
use serde::Serialize;

use activity::{ActivityRow, activity};
use generated::{
    BaselineResponse, ListProgressUpdates, ListSchedules, ProgressUpdateResponse, ScheduleListResponse,
    ScheduleResponse, baseline_response, progress_update_response, schedule_response,
};

#[must_use]
pub fn module() -> Module {
    let permission = Some("schedule.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_record = Access::NoProject { permission, reason: "the handler checks the project of the record" };
    let module = generated::declare(Module::new("schedule"))
        .get("get_schedule", "/api/v1/schedule/schedules/{schedule_id}", by_record, State::On, get_schedule)
        .get(
            "list_activities",
            "/api/v1/schedule/schedules/{schedule_id}/activities/",
            by_record,
            State::On,
            list_activities,
        )
        .get("critical_path", "/api/v1/schedule/critical-path/", by_record, State::On, critical_path)
        .reading(|ctx| Path::read(ctx).map(drop))
        .get("list_work_orders", "/api/v1/schedule/work-orders/", by_record, State::On, list_work_orders)
        .reading(|ctx| WorkOrders::read(ctx).map(drop))
        .get("stats", "/api/v1/schedule/stats/", of_project, State::On, stats::stats)
        .get(
            "activities_by_bim_element",
            "/api/v1/schedule/activities/by-bim-element/",
            of_project,
            State::On,
            activities_by_bim_element,
        )
        .reading(|ctx| element(ctx).map(drop))
        .get(
            "list_code_dictionaries",
            "/api/v1/schedule/projects/{project_id}/code-dictionaries/",
            of_project,
            State::On,
            codes::list_code_dictionaries,
        )
        .get(
            "list_library_dictionaries",
            "/api/v1/schedule/code-dictionaries/library/",
            Access::Permission("schedule.read"),
            State::On,
            codes::list_library_dictionaries,
        )
        .get(
            "list_code_values",
            "/api/v1/schedule/code-dictionaries/{dict_id}/values/",
            by_record,
            State::On,
            codes::list_code_values,
        )
        .get(
            "list_activity_codes",
            "/api/v1/schedule/activities/{activity_id}/codes/",
            by_record,
            State::On,
            codes::list_activity_codes,
        )
        .get(
            "list_relationships",
            "/api/v1/schedule/schedules/{schedule_id}/relationships/",
            by_record,
            State::On,
            relationships,
        )
        .get("list_udfs", "/api/v1/schedule/projects/{project_id}/udfs/", of_project, State::On, codes::list_udfs)
        .get("list_steps", "/api/v1/schedule/activities/{activity_id}/steps/", by_record, State::On, codes::list_steps)
        .get(
            "activity_revision",
            "/api/v1/schedule/activities/{activity_id}/revision/",
            by_record,
            State::On,
            reads::revision,
        )
        .get(
            "list_activity_udf_values",
            "/api/v1/schedule/activities/{activity_id}/udf-values/",
            by_record,
            State::On,
            reads::udf_values,
        )
        .get(
            "get_labor_cost_by_phase",
            "/api/v1/schedule/labor-cost-by-phase/",
            of_project,
            State::On,
            reads::labor_cost_by_phase,
        )
        .get(
            "clean_preview",
            "/api/v1/schedule/schedules/{schedule_id}/clean-preview",
            by_record,
            State::On,
            clean::preview,
        )
        .get(
            "schedule_delete_impact",
            "/api/v1/schedule/schedules/{schedule_id}/delete-impact/",
            by_record,
            State::On,
            reads::delete_impact,
        )
        .get(
            "list_evm_snapshots",
            "/api/v1/schedule/schedules/{schedule_id}/evm-snapshots/",
            by_record,
            State::On,
            reads::evm_snapshots,
        )
        .get(
            "get_import_source",
            "/api/v1/schedule/schedules/{schedule_id}/import-source",
            by_record,
            State::On,
            reads::import_source,
        )
        .get("list_layouts", "/api/v1/schedule/schedules/{schedule_id}/layouts/", by_record, State::On, reads::layouts)
        .get(
            "suggest_wbs_code",
            "/api/v1/schedule/schedules/{schedule_id}/next-wbs-code/",
            by_record,
            State::On,
            wbs::next_code,
        )
        .get(
            "get_schedule_profile",
            "/api/v1/schedule/schedules/{schedule_id}/scheduling-profile",
            by_record,
            State::On,
            reads::scheduling_profile,
        )
        .get(
            "get_snapshot_envelope",
            "/api/v1/schedule/schedules/{schedule_id}/snapshot-envelope",
            by_record,
            State::On,
            reads::snapshot_envelope,
        )
        .get("get_link", "/api/v2/eac/schedule-links/{link_id}", by_record, State::On, reads::link)
        .get(
            "list_progress_history",
            "/api/v2/schedules/tasks/{task_id}/progress-history",
            by_record,
            State::On,
            reads::progress_history,
        )
        .get(
            "get_plan_actual",
            "/api/v2/schedules/{schedule_id}/plan-actual",
            by_record,
            State::On,
            reads::plan_actual,
        );
    events::routes(changes(writes(module)))
}

/// Neither these changes nor their Python handlers leave a history row or an event.
const SILENT: (History, Events) =
    (History::Silent("Python writes no history for this change"), Events::Silent("nor does it publish an event"));

/// Links, codes and own values of activities, scheduling profiles and the imported dates.
fn changes(module: Module) -> Module {
    let permission = Some("schedule.update");
    let by_record = Access::NoProject { permission, reason: "the handler checks the project of the record" };
    let removal = Access::NoProject {
        permission: Some("schedule.delete"),
        reason: "the handler checks the project of the record",
    };
    module
        .write_body(
            "create_relationship",
            Method::POST,
            "/api/v1/schedule/schedules/{schedule_id}/relationships/",
            by_record,
            State::On,
            link_write::create_relationship,
        )
        .write(
            "delete_relationship_between",
            Method::DELETE,
            "/api/v1/schedule/schedules/{schedule_id}/relationships/",
            by_record,
            State::On,
            link_write::delete_relationship_between,
        )
        .write_body(
            "update_relationship",
            Method::PATCH,
            "/api/v1/schedule/relationships/{relationship_id}",
            by_record,
            State::On,
            link_write::update_relationship,
        )
        .write(
            "delete_relationship",
            Method::DELETE,
            "/api/v1/schedule/relationships/{relationship_id}",
            by_record,
            State::On,
            link_write::delete_relationship,
        )
        .write(
            "restore_import_source_dates",
            Method::POST,
            "/api/v1/schedule/schedules/{schedule_id}/import-source/restore",
            by_record,
            State::On,
            link_write::restore_import_source_dates,
        )
        .write_body(
            "set_percent_type",
            Method::PUT,
            "/api/v1/schedule/activities/{activity_id}/percent-type/",
            by_record,
            State::On,
            link_write::set_percent_type,
        )
        .write_body(
            "preview_percent_type",
            Method::POST,
            "/api/v1/schedule/activities/{activity_id}/percent-type/preview/",
            by_record,
            State::On,
            link_write::preview_percent_type,
        )
        .write(
            "delete_code_dictionary",
            Method::DELETE,
            "/api/v1/schedule/code-dictionaries/{dict_id}",
            removal,
            State::On,
            codes_assign::delete_code_dictionary,
        )
        .write(
            "delete_code_value",
            Method::DELETE,
            "/api/v1/schedule/code-values/{value_id}",
            removal,
            State::On,
            codes_assign::delete_code_value,
        )
        .write(
            "delete_udf",
            Method::DELETE,
            "/api/v1/schedule/udfs/{udf_id}",
            removal,
            State::On,
            codes_assign::delete_udf,
        )
        .write_body(
            "set_activity_codes",
            Method::PUT,
            "/api/v1/schedule/activities/{activity_id}/codes/",
            by_record,
            State::On,
            codes_assign::set_activity_codes,
        )
        .write_body(
            "bulk_assign_code",
            Method::POST,
            "/api/v1/schedule/schedules/{schedule_id}/codes/bulk-assign/",
            by_record,
            State::On,
            codes_assign::bulk_assign_code,
        )
        .write_body(
            "set_activity_udf_values",
            Method::PUT,
            "/api/v1/schedule/activities/{activity_id}/udf-values/",
            by_record,
            State::On,
            codes_assign::set_activity_udf_values,
        )
        .write_body(
            "create_profile",
            Method::POST,
            "/api/v1/schedule/scheduling-profiles/",
            Access::ProjectInBody { permission, rule: Rule::Shared },
            State::On,
            profile_write::create_profile,
        )
        .write(
            "delete_profile",
            Method::DELETE,
            "/api/v1/schedule/scheduling-profiles/{profile_id}",
            by_record,
            State::On,
            profile_write::delete_profile,
        )
        .write_body(
            "assign_schedule_profile",
            Method::PUT,
            "/api/v1/schedule/schedules/{schedule_id}/scheduling-profile",
            by_record,
            State::On,
            profile_write::assign_schedule_profile,
        )
}

fn writes(module: Module) -> Module {
    let update = Some("schedule.update");
    let in_project = Access::Project { permission: update, rule: Rule::Shared };
    let by_record = Access::NoProject { permission: update, reason: "the handler checks the project of the record" };
    let removal = Access::NoProject {
        permission: Some("schedule.delete"),
        reason: "the handler checks the project of the record",
    };
    module
        .write_body(
            "create_code_dictionary",
            Method::POST,
            "/api/v1/schedule/projects/{project_id}/code-dictionaries/",
            in_project,
            State::On,
            codes_write::create_code_dictionary,
        )
        .write_body(
            "patch_code_dictionary",
            Method::PATCH,
            "/api/v1/schedule/code-dictionaries/{dict_id}",
            by_record,
            State::On,
            codes_write::patch_code_dictionary,
        )
        .write_body(
            "import_library_dictionary",
            Method::POST,
            "/api/v1/schedule/projects/{project_id}/code-dictionaries/import-library",
            in_project,
            State::On,
            codes_write::import_library_dictionary,
        )
        .write_body(
            "add_code_value",
            Method::POST,
            "/api/v1/schedule/code-dictionaries/{dict_id}/values/",
            by_record,
            State::On,
            codes_write::add_code_value,
        )
        .write_body(
            "patch_code_value",
            Method::PATCH,
            "/api/v1/schedule/code-values/{value_id}",
            by_record,
            State::On,
            codes_write::patch_code_value,
        )
        .write_body(
            "create_udf",
            Method::POST,
            "/api/v1/schedule/projects/{project_id}/udfs/",
            in_project,
            State::On,
            codes_write::create_udf,
        )
        .write_body(
            "patch_udf",
            Method::PATCH,
            "/api/v1/schedule/udfs/{udf_id}",
            by_record,
            State::On,
            codes_write::patch_udf,
        )
        .write_body(
            "create_baseline",
            Method::POST,
            "/api/v1/schedule/baselines/",
            Access::ProjectInBody { permission: update, rule: Rule::Shared },
            State::On,
            plan_write::create_baseline,
        )
        .write_body(
            "update_baseline",
            Method::PATCH,
            "/api/v1/schedule/baselines/{baseline_id}",
            by_record,
            State::On,
            plan_write::update_baseline,
        )
        .write(
            "delete_baseline",
            Method::DELETE,
            "/api/v1/schedule/baselines/{baseline_id}",
            Access::NoProject {
                permission: Some("schedule.baselines.delete"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            plan_write::delete_baseline,
        )
        .write_body(
            "create_progress_update",
            Method::POST,
            "/api/v1/schedule/progress-updates/",
            // Python asks for the approval permission before the project, so the handler does both.
            Access::NoProject { permission: update, reason: "the handler checks the project of the body" },
            State::On,
            plan_write::create_progress_update,
        )
        .write_body(
            "update_progress_update",
            Method::PATCH,
            "/api/v1/schedule/progress-updates/{update_id}",
            by_record,
            State::On,
            plan_write::update_progress_update,
        )
        .write(
            "delete_progress_update",
            Method::DELETE,
            "/api/v1/schedule/progress-updates/{update_id}",
            removal,
            State::On,
            plan_write::delete_progress_update,
        )
        .write(
            "delete_layout",
            Method::DELETE,
            "/api/v1/schedule/layouts/{layout_id}",
            removal,
            State::On,
            plan_write::delete_layout,
        )
}

const OF_SCHEDULE: &str = "SELECT project_id FROM oe_schedule_schedule WHERE id = $1";

/// Let the user pass if the schedule is there and its project is open to them.
async fn opened(ctx: &Ctx, user: &Principal, schedule: &str) -> Result<(), Stop> {
    let project: Option<String> =
        sqlx::query_scalar(OF_SCHEDULE).bind(schedule).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let project = project.ok_or(Stop::Forward("no such schedule, which Python says"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await
}

async fn relationships(ctx: Ctx, user: Principal) -> Outcome {
    let schedule = ctx.id("schedule_id")?;
    opened(&ctx, &user, schedule).await?;
    let page = PageQuery::read(ctx.query("limit"), None, 200, 500)?;
    link_write::list(&ctx, schedule, page.limit).await
}

const SCHEDULES_WHERE: &str = "FROM oe_schedule_schedule t WHERE t.project_id = $1 \
    AND ($2 = 'all' OR (t.status = 'archived') = ($2 = 'archived'))";

async fn list_schedules(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let asked = ListSchedules::read(&ctx)?;
    let total: i64 = sqlx::query_scalar(sqlx::AssertSqlSafe(format!("SELECT count(*) {SCHEDULES_WHERE}")))
        .bind(project)
        .bind(asked.archive_state)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let rows = format!(
        "SELECT {} {SCHEDULES_WHERE} ORDER BY t.created_at DESC, t.id LIMIT $3 OFFSET $4",
        schedule_response!()
    );
    let items: Vec<ScheduleResponse> = sqlx::query_as(sqlx::AssertSqlSafe(rows))
        .bind(project)
        .bind(asked.archive_state)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&ScheduleListResponse { items, total, offset: asked.offset, limit: asked.limit })
}

const SCHEDULE: &str = concat!("SELECT ", schedule_response!(), "FROM oe_schedule_schedule t WHERE t.id = $1");

async fn get_schedule(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("schedule_id")?;
    opened(&ctx, &user, id).await?;
    let row: Option<ScheduleResponse> =
        sqlx::query_as(SCHEDULE).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such schedule, which Python says"))?)
}

const BASELINES: &str = concat!(
    "SELECT ",
    baseline_response!(),
    "FROM oe_schedule_baseline t WHERE t.project_id = $1 ORDER BY t.created_at DESC, t.id"
);
const BASELINE: &str = concat!("SELECT ", baseline_response!(), "FROM oe_schedule_baseline t WHERE t.id = $1");

async fn list_baselines(ctx: Ctx, _: Principal) -> Outcome {
    // A baseline carries the whole programme it froze.
    room::big().await?;
    let rows: Vec<BaselineResponse> =
        sqlx::query_as(BASELINES).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

async fn get_baseline(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<BaselineResponse> =
        sqlx::query_as(BASELINE).bind(ctx.id("baseline_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such baseline, which Python says in the user's language"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}

const PROGRESS: &str = concat!(
    "SELECT ",
    progress_update_response!(),
    "FROM oe_schedule_progress t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.activity_id = $2) \
     ORDER BY t.created_at DESC, t.id"
);
const ONE_PROGRESS: &str =
    concat!("SELECT ", progress_update_response!(), "FROM oe_schedule_progress t WHERE t.id = $1");

async fn list_progress_updates(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let asked = ListProgressUpdates::read(&ctx)?;
    let rows: Vec<ProgressUpdateResponse> =
        sqlx::query_as(PROGRESS).bind(project).bind(asked.activity_id).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

async fn get_progress_update(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<ProgressUpdateResponse> =
        sqlx::query_as(ONE_PROGRESS).bind(ctx.id("update_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such progress update, which Python says"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}

/// The order of `ordering.activity_order_terms`: by WBS code with its numbers read as numbers.
const WBS_ORDER: &str = r" ORDER BY t.sort_order, regexp_replace(regexp_replace(coalesce(t.wbs_code, ''), '(\d+)', '000000000000\1', 'g'), '\d*(\d{12})', '\1', 'g'), t.id";

#[derive(Serialize)]
struct Activities {
    items: Vec<activity::Activity>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn list_activities(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("schedule_id")?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 5000)?.unwrap_or(1000);
    opened(&ctx, &user, id).await?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_schedule_activity WHERE schedule_id = $1")
        .bind(id)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    if total.min(limit) > 500 {
        room::big().await?;
    }
    let sql = format!("{}WHERE t.schedule_id = $1{WBS_ORDER} LIMIT $2 OFFSET $3", activity::SELECT);
    let rows: Vec<ActivityRow> = sqlx::query_as(sqlx::AssertSqlSafe(sql))
        .bind(id)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let items = rows.into_iter().map(activity).collect::<Result<_, _>>()?;
    Reply::json(&Activities { items, total, offset, limit })
}

struct Path<'a> {
    project_id: Option<&'a str>,
    schedule_id: Option<&'a str>,
}

impl<'a> Path<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self { project_id: ask::id(ctx, "project_id")?, schedule_id: ask::id(ctx, "schedule_id")? })
    }
}

/// `int(early_start)` for the order; what is no number comes last.
fn start_of(early_start: Option<&str>) -> Result<i64, Stop> {
    const LAST: i64 = (1 << 31) - 1;
    let Some(text) = early_start else { return Ok(LAST) };
    let text = oe_core::text::py_strip(text);
    let digits = text.strip_prefix(['+', '-']).unwrap_or(text);
    if !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit()) {
        return text.parse().map_err(|_| Stop::Forward("a start beyond what is counted here"));
    }
    if text.contains('_') || !text.is_ascii() {
        return Err(Stop::Forward("a start that Python may read as a number"));
    }
    Ok(LAST)
}

async fn critical_path(ctx: Ctx, user: Principal) -> Outcome {
    let asked = Path::read(&ctx)?;
    let (within, id) = match (asked.schedule_id, asked.project_id) {
        (Some(schedule), _) => {
            opened(&ctx, &user, schedule).await?;
            ("t.schedule_id = $1", schedule)
        }
        (None, Some(project)) => {
            projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
            ("t.schedule_id IN (SELECT s.id FROM oe_schedule_schedule s WHERE s.project_id = $1)", project)
        }
        (None, None) => return Err(Stop::Forward("Python asks for a project or a schedule")),
    };
    let sql = format!("{}WHERE {within} AND t.is_critical ORDER BY t.sort_order, t.id", activity::SELECT);
    let rows: Vec<ActivityRow> =
        sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut keyed = rows
        .into_iter()
        .map(|row| Ok(((start_of(row.early_start.as_deref())?, row.sort_order), activity(row)?)))
        .collect::<Result<Vec<_>, Stop>>()?;
    keyed.sort_by_key(|(key, _)| *key);
    Reply::json(&keyed.into_iter().map(|(_, activity)| activity).collect::<Vec<_>>())
}

fn element(ctx: &Ctx) -> Result<&str, Stop> {
    ask::required(ctx.query("element_id"))
}

/// The activities of a project that are linked to one model element.
async fn activities_by_bim_element(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let element = element(&ctx)?;
    let sql = format!(
        "{}JOIN oe_schedule_schedule s ON s.id = t.schedule_id \
         WHERE s.project_id = $1 AND t.bim_element_ids::jsonb @> jsonb_build_array($2::text){WBS_ORDER}",
        activity::SELECT
    );
    let rows: Vec<ActivityRow> = sqlx::query_as(sqlx::AssertSqlSafe(sql))
        .bind(project)
        .bind(element)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows.into_iter().map(activity).collect::<Result<Vec<_>, _>>()?)
}

#[derive(Serialize, sqlx::FromRow)]
struct WorkOrderRow {
    id: String,
    activity_id: String,
    assembly_id: Option<String>,
    boq_position_id: Option<String>,
    code: String,
    description: String,
    assigned_to: String,
    planned_start: Option<String>,
    planned_end: Option<String>,
    actual_start: Option<String>,
    actual_end: Option<String>,
    planned_cost: String,
    actual_cost: String,
    status: String,
    #[serde(rename = "metadata_")]
    metadata: oe_core::stored::Stored<oe_core::stored::Record>,
    created_at: String,
    updated_at: String,
}

const WORK_ORDERS: &str = concat!(
    "SELECT w.id, w.activity_id, w.assembly_id, w.boq_position_id, w.code, w.description, w.assigned_to, ",
    "w.planned_start, w.planned_end, w.actual_start, w.actual_end, w.planned_cost, w.actual_cost, w.status, ",
    "w.metadata::text AS metadata, ",
    oe_core::moment!("w.created_at"),
    " AS created_at, ",
    oe_core::moment!("w.updated_at"),
    " AS updated_at FROM oe_schedule_work_order w JOIN oe_schedule_activity a ON a.id = w.activity_id ",
    "WHERE a.schedule_id = $1 ORDER BY w.created_at DESC, w.id LIMIT $2 OFFSET $3"
);

struct WorkOrders<'a> {
    schedule_id: &'a str,
    offset: i64,
    limit: i64,
}

impl<'a> WorkOrders<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            schedule_id: ask::required(ask::id(ctx, "schedule_id")?)?,
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50),
        })
    }
}

async fn list_work_orders(ctx: Ctx, user: Principal) -> Outcome {
    let asked = WorkOrders::read(&ctx)?;
    opened(&ctx, &user, asked.schedule_id).await?;
    let mut rows: Vec<WorkOrderRow> = sqlx::query_as(WORK_ORDERS)
        .bind(asked.schedule_id)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    for row in &mut rows {
        row.planned_cost = activity::cost(&row.planned_cost)?;
        row.actual_cost = activity::cost(&row.actual_cost)?;
    }
    Reply::json(&rows)
}
