//! Carbon: the registers and summaries of a project, of an inventory and of the company, and the
//! writes of the registers.
//!
//! Every paged order ends in the id. A list Python does not order comes in the order the database
//! holds the rows, as it does there.

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Refusal, Reply, Rule, State, Stop, ask::Select, projects, stored::failed,
};

mod alternatives;
mod analysis;
mod company;
mod generated;
mod records;
mod register;
mod summaries;
mod units;
mod write;

use generated::{
    CarbonInventoryResponse, CarbonTargetResponse, EmbodiedCarbonEntryResponse, LifeCycleCostEntryResponse,
    ListEmbodied, ListFactors, ListInventories, ListReports, MaterialCarbonFactorResponse,
    OperationalCarbonEntryResponse, ReportListResponse, ReportOut, Scope1EntryResponse, Scope2EntryResponse,
    Scope3EntryResponse, carbon_inventory_response, carbon_target_response, embodied_carbon_entry_response,
    life_cycle_cost_entry_response, material_carbon_factor_response, operational_carbon_entry_response, report_out,
    scope1_entry_response, scope2_entry_response, scope3_entry_response,
};
use records::{SustainabilityReportResponse, sustainability_report_response};

#[must_use]
pub fn module() -> Module {
    writes(reads())
}

fn reads() -> Module {
    let project = Access::Project { permission: None, rule: Rule::Shared };
    let record = |reason| Access::NoProject { permission: None, reason };
    summaries::declare(generated::declare(Module::new("carbon")).get(
        "list_sustainability_reports",
        "/api/v1/carbon/reports",
        Access::Project { permission: None, rule: Rule::Shared },
        State::On,
        list_sustainability_reports,
    ))
    .get("budget", "/api/v1/carbon/projects/{project_id}/budget", project, State::On, analysis::budget)
    .get("widget", "/api/v1/carbon/projects/{project_id}/widget", project, State::On, analysis::widget)
    .get(
        "hotspots",
        "/api/v1/carbon/inventories/{inventory_id}/hotspots",
        record("the handler checks the project of the inventory"),
        State::On,
        analysis::hotspots,
    )
    .get(
        "swap",
        "/api/v1/carbon/embodied/{entry_id}/swap",
        record("the handler checks the project of the entry"),
        State::On,
        analysis::swap,
    )
    .get(
        "whole_life",
        "/api/v1/carbon/inventories/{inventory_id}/whole-life",
        record("the handler checks the project of the inventory"),
        State::On,
        analysis::whole_life,
    )
    .get("checks", "/api/v1/carbon/projects/{project_id}/checks", project, State::On, register::checks)
    .get(
        "grid_factor",
        "/api/v1/carbon/grid-factor",
        Access::Permission("carbon.read"),
        State::On,
        register::grid_factor,
    )
}

/// The writes of the registers, and the removal of an inventory's entries.
fn writes(module: Module) -> Module {
    let project = |permission| Access::ProjectInBody { permission: Some(permission), rule: Rule::Shared };
    let record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    let register = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "a register without a project, the handler checks whose record it is",
    };
    module
        .write(
            "finalize_inventory",
            Method::POST,
            "/api/v1/carbon/inventories/{inventory_id}/finalize",
            record("carbon.finalize_inventory"),
            State::On,
            write::finalize_inventory,
        )
        .write_body(
            "add_transport",
            Method::POST,
            "/api/v1/carbon/inventories/{inventory_id}/a4-transport",
            record("carbon.create"),
            State::On,
            write::add_transport,
        )
        .write_body(
            "add_waste",
            Method::POST,
            "/api/v1/carbon/inventories/{inventory_id}/a5-waste",
            record("carbon.create"),
            State::On,
            write::add_waste,
        )
        .write_body(
            "add_site_energy",
            Method::POST,
            "/api/v1/carbon/inventories/{inventory_id}/a5-site-energy",
            record("carbon.create"),
            State::On,
            write::add_site_energy,
        )
        .write_body(
            "add_equipment_fuel",
            Method::POST,
            "/api/v1/carbon/inventories/{inventory_id}/a5-equipment-fuel",
            record("carbon.create"),
            State::On,
            write::add_equipment_fuel,
        )
        .write(
            "fleet_fuel",
            Method::POST,
            "/api/v1/carbon/company/activities/fleet-fuel",
            Access::Permission("carbon.create"),
            State::On,
            write::fleet_fuel,
        )
        .write_body(
            "confirm_activity",
            Method::POST,
            "/api/v1/carbon/company/activities/{activity_id}/confirm",
            register("carbon.update"),
            State::On,
            write::confirm_activity,
        )
        .write_body(
            "assign_boq_position",
            Method::POST,
            "/api/v1/carbon/inventories/{inventory_id}/assign-boq-position",
            record("carbon.create"),
            State::On,
            write::assign_boq_position,
        )
        .write_body(
            "create_epd",
            Method::POST,
            "/api/v1/carbon/epd",
            Access::Permission("carbon.import_epd"),
            State::On,
            write::create_epd,
        )
        .write_body(
            "update_epd",
            Method::PATCH,
            "/api/v1/carbon/epd/{epd_id}",
            register("carbon.update"),
            State::On,
            write::update_epd,
        )
        .write(
            "delete_epd",
            Method::DELETE,
            "/api/v1/carbon/epd/{epd_id}",
            register("carbon.delete"),
            State::On,
            write::delete_epd,
        )
        .write_body(
            "create_factor",
            Method::POST,
            "/api/v1/carbon/material-factors",
            Access::Permission("carbon.create"),
            State::On,
            write::create_factor,
        )
        .write_body(
            "update_factor",
            Method::PATCH,
            "/api/v1/carbon/material-factors/{factor_id}",
            register("carbon.update"),
            State::On,
            write::update_factor,
        )
        .write(
            "delete_factor",
            Method::DELETE,
            "/api/v1/carbon/material-factors/{factor_id}",
            register("carbon.delete"),
            State::On,
            write::delete_factor,
        )
        .write_body(
            "create_inventory",
            Method::POST,
            "/api/v1/carbon/inventories",
            project("carbon.create"),
            State::On,
            write::create_inventory,
        )
        .write_body(
            "update_inventory",
            Method::PATCH,
            "/api/v1/carbon/inventories/{inventory_id}",
            record("carbon.update"),
            State::On,
            write::update_inventory,
        )
        .write(
            "delete_inventory",
            Method::DELETE,
            "/api/v1/carbon/inventories/{inventory_id}",
            record("carbon.delete"),
            State::On,
            write::delete_inventory,
        )
        .write_body(
            "create_target",
            Method::POST,
            "/api/v1/carbon/targets",
            project("carbon.set_targets"),
            State::On,
            write::create_target,
        )
        .write_body(
            "update_target",
            Method::PATCH,
            "/api/v1/carbon/targets/{target_id}",
            record("carbon.set_targets"),
            State::On,
            write::update_target,
        )
        .write(
            "delete_target",
            Method::DELETE,
            "/api/v1/carbon/targets/{target_id}",
            record("carbon.delete"),
            State::On,
            write::delete_target,
        )
        .write_body(
            "create_report",
            Method::POST,
            "/api/v1/carbon/reports",
            project("carbon.generate_report"),
            State::On,
            write::create_report,
        )
        .write_body(
            "update_report",
            Method::PATCH,
            "/api/v1/carbon/reports/{report_id}",
            record("carbon.update"),
            State::On,
            write::update_report,
        )
        .write(
            "delete_report",
            Method::DELETE,
            "/api/v1/carbon/reports/{report_id}",
            record("carbon.delete"),
            State::On,
            write::delete_report,
        )
        .write(
            "delete_embodied",
            Method::DELETE,
            "/api/v1/carbon/embodied/{entry_id}",
            record("carbon.delete"),
            State::On,
            write::delete_embodied,
        )
        .write(
            "delete_scope1",
            Method::DELETE,
            "/api/v1/carbon/scope1/{entry_id}",
            record("carbon.delete"),
            State::On,
            write::delete_scope1,
        )
        .write(
            "delete_operational_carbon",
            Method::DELETE,
            "/api/v1/carbon/operational-carbon/{entry_id}",
            record("carbon.delete"),
            State::On,
            write::delete_operational_carbon,
        )
        .write(
            "delete_life_cycle_cost",
            Method::DELETE,
            "/api/v1/carbon/life-cycle-cost/{entry_id}",
            record("carbon.delete"),
            State::On,
            write::delete_life_cycle_cost,
        )
        .write(
            "delete_activity",
            Method::DELETE,
            "/api/v1/carbon/company/activities/{activity_id}",
            register("carbon.delete"),
            State::On,
            write::delete_activity,
        )
        .write_body(
            "create_embodied",
            Method::POST,
            "/api/v1/carbon/inventories/{inventory_id}/embodied",
            record("carbon.create"),
            State::On,
            write::create_embodied,
        )
        .write_body(
            "bulk_create_embodied",
            Method::POST,
            "/api/v1/carbon/inventories/{inventory_id}/embodied/bulk",
            record("carbon.create"),
            State::On,
            write::bulk_create_embodied,
        )
        .write_body(
            "update_embodied",
            Method::PATCH,
            "/api/v1/carbon/embodied/{entry_id}",
            record("carbon.update"),
            State::On,
            write::update_embodied,
        )
        .write_body(
            "create_scope1",
            Method::POST,
            "/api/v1/carbon/scope1",
            record("carbon.create"),
            State::On,
            write::create_scope1,
        )
        .write_body(
            "update_scope1",
            Method::PATCH,
            "/api/v1/carbon/scope1/{entry_id}",
            record("carbon.update"),
            State::On,
            write::update_scope1,
        )
        .write_body(
            "create_scope2",
            Method::POST,
            "/api/v1/carbon/scope2",
            record("carbon.create"),
            State::On,
            write::create_scope2,
        )
        .write_body(
            "update_scope2",
            Method::PATCH,
            "/api/v1/carbon/scope2/{entry_id}",
            record("carbon.update"),
            State::On,
            write::update_scope2,
        )
        .write(
            "delete_scope2",
            Method::DELETE,
            "/api/v1/carbon/scope2/{entry_id}",
            record("carbon.delete"),
            State::On,
            write::delete_scope2,
        )
        .write_body(
            "create_scope3",
            Method::POST,
            "/api/v1/carbon/scope3",
            record("carbon.create"),
            State::On,
            write::create_scope3,
        )
        .write_body(
            "update_scope3",
            Method::PATCH,
            "/api/v1/carbon/scope3/{entry_id}",
            record("carbon.update"),
            State::On,
            write::update_scope3,
        )
        .write(
            "delete_scope3",
            Method::DELETE,
            "/api/v1/carbon/scope3/{entry_id}",
            record("carbon.delete"),
            State::On,
            write::delete_scope3,
        )
        .write(
            "confirm_operational_carbon",
            Method::POST,
            "/api/v1/carbon/operational-carbon/{entry_id}/confirm",
            record("carbon.update"),
            State::On,
            write::confirm_operational_carbon,
        )
        .write(
            "confirm_life_cycle_cost",
            Method::POST,
            "/api/v1/carbon/life-cycle-cost/{entry_id}/confirm",
            record("carbon.update"),
            State::On,
            write::confirm_life_cycle_cost,
        )
        .write_body(
            "create_activity",
            Method::POST,
            "/api/v1/carbon/company/activities",
            Access::NoProject {
                permission: Some("carbon.create"),
                reason: "the handler checks the project when one is named",
            },
            State::On,
            write::create_activity,
        )
}

/// The stages of EN 15978 as they are stored. Python reads more spellings and refuses the rest.
const STAGES: [&str; 20] = [
    "a1", "a2", "a3", "a1a3", "a4", "a5", "b1", "b2", "b3", "b4", "b5", "b6", "b7", "b", "c1", "c2", "c3", "c4", "c",
    "d",
];

const INVENTORIES: &str = concat!(
    "SELECT ",
    carbon_inventory_response!(),
    "FROM oe_carbon_inventory t WHERE t.project_id = $1 ORDER BY t.created_at DESC, t.id LIMIT $2 OFFSET $3"
);
const INVENTORY: &str = concat!("SELECT ", carbon_inventory_response!(), "FROM oe_carbon_inventory t WHERE t.id = $1");
const PROJECT_OF: &str = "SELECT project_id FROM oe_carbon_inventory WHERE id = $1";
const EMBODIED: &str = concat!(
    "SELECT ",
    embodied_carbon_entry_response!(),
    // The page is cut first, so only its rows are written out.
    "FROM (SELECT * FROM oe_carbon_embodied_entry WHERE inventory_id = $1 AND ($2::text IS NULL OR stage = $2) \
     ORDER BY created_at DESC, id LIMIT $3 OFFSET $4) t ORDER BY t.created_at DESC, t.id"
);
const LIFE_CYCLE: &str = concat!(
    "SELECT ",
    life_cycle_cost_entry_response!(),
    "FROM oe_carbon_lcc_entry t WHERE t.inventory_id = $1 ORDER BY t.created_at DESC, t.id"
);
const OPERATIONAL: &str = concat!(
    "SELECT ",
    operational_carbon_entry_response!(),
    "FROM oe_carbon_operational_entry t WHERE t.inventory_id = $1 ORDER BY t.created_at DESC, t.id"
);
const SCOPE1: &str = concat!(
    "SELECT ",
    scope1_entry_response!(),
    "FROM oe_carbon_scope1_entry t WHERE t.inventory_id = $1 ORDER BY t.ctid"
);
const SCOPE2: &str = concat!(
    "SELECT ",
    scope2_entry_response!(),
    "FROM oe_carbon_scope2_entry t WHERE t.inventory_id = $1 ORDER BY t.ctid"
);
const SCOPE3: &str = concat!(
    "SELECT ",
    scope3_entry_response!(),
    "FROM oe_carbon_scope3_entry t WHERE t.inventory_id = $1 ORDER BY t.ctid"
);
const FACTORS: &str = concat!("SELECT ", material_carbon_factor_response!(), "FROM oe_carbon_material_factor t");
const FACTOR: &str =
    concat!("SELECT ", material_carbon_factor_response!(), "FROM oe_carbon_material_factor t WHERE t.id = $1");
/// `$1` is whether the user is an administrator, who sees every report.
const COMPANY_REPORTS: &str = concat!(
    "SELECT ",
    report_out!(),
    "FROM oe_carbon_company_report t WHERE $1 OR t.created_by = $2 \
     ORDER BY t.reporting_year DESC, t.ctid LIMIT $3 OFFSET $4"
);
const COMPANY_COUNT: &str = "SELECT count(*) FROM oe_carbon_company_report t WHERE $1 OR t.created_by = $2";
const TARGETS: &str = concat!(
    "SELECT ",
    carbon_target_response!(),
    "FROM oe_carbon_target t WHERE t.project_id = $1 ORDER BY t.created_at DESC, t.id"
);
const REPORTS: &str = concat!(
    "SELECT ",
    sustainability_report_response!(),
    "FROM oe_carbon_report t WHERE t.project_id = $1 ORDER BY t.created_at DESC, t.id"
);

/// The inventory of the path, if the user may open its project.
async fn inventory<'a>(ctx: &'a Ctx, user: &Principal) -> Result<&'a str, Stop> {
    let id = ctx.id("inventory_id")?;
    let project: Option<String> = sqlx::query_scalar(PROJECT_OF).bind(id).fetch_optional(&ctx.pool).await?;
    let project = project.ok_or_else(|| Refusal::new(http::StatusCode::NOT_FOUND, "Inventory not found"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(id)
}

/// Every row of one inventory or project.
async fn all<T>(ctx: &Ctx, sql: &'static str, of: &str) -> Outcome
where
    T: serde::Serialize + Send + Unpin + for<'r> sqlx::FromRow<'r, sqlx::postgres::PgRow>,
{
    let rows: Vec<T> = sqlx::query_as(sql).bind(of).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

async fn list_inventories(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListInventories::read(&ctx)?;
    let rows: Vec<CarbonInventoryResponse> = sqlx::query_as(INVENTORIES)
        .bind(ctx.project()?)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_inventory(ctx: Ctx, user: Principal) -> Outcome {
    let id = inventory(&ctx, &user).await?;
    let row: Option<CarbonInventoryResponse> =
        sqlx::query_as(INVENTORY).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such inventory"))?)
}

async fn list_embodied(ctx: Ctx, user: Principal) -> Outcome {
    let asked = ListEmbodied::read(&ctx)?;
    if asked.stage.is_some_and(|stage| !STAGES.contains(&stage)) {
        return Err(Stop::Forward("a stage that Python reads or refuses"));
    }
    let id = inventory(&ctx, &user).await?;
    let rows: Vec<EmbodiedCarbonEntryResponse> = sqlx::query_as(EMBODIED)
        .bind(id)
        .bind(asked.stage)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn list_life_cycle_cost(ctx: Ctx, user: Principal) -> Outcome {
    all::<LifeCycleCostEntryResponse>(&ctx, LIFE_CYCLE, inventory(&ctx, &user).await?).await
}

async fn list_operational_carbon(ctx: Ctx, user: Principal) -> Outcome {
    all::<OperationalCarbonEntryResponse>(&ctx, OPERATIONAL, inventory(&ctx, &user).await?).await
}

async fn list_scope1(ctx: Ctx, user: Principal) -> Outcome {
    all::<Scope1EntryResponse>(&ctx, SCOPE1, inventory(&ctx, &user).await?).await
}

async fn list_scope2(ctx: Ctx, user: Principal) -> Outcome {
    all::<Scope2EntryResponse>(&ctx, SCOPE2, inventory(&ctx, &user).await?).await
}

async fn list_scope3(ctx: Ctx, user: Principal) -> Outcome {
    all::<Scope3EntryResponse>(&ctx, SCOPE3, inventory(&ctx, &user).await?).await
}

async fn list_factors(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListFactors::read(&ctx)?;
    let rows: Vec<MaterialCarbonFactorResponse> = Select::new(FACTORS)
        .only("t.cost_item_id =", asked.cost_item_id)
        .only("t.region =", asked.region)
        .page("t.created_at DESC, t.id", asked.limit, asked.offset)
        .build_query_as()
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_factor(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<MaterialCarbonFactorResponse> =
        sqlx::query_as(FACTOR).bind(ctx.id("factor_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such factor"))?)
}

/// The company reports, paged in the database.
async fn list_reports(ctx: Ctx, user: Principal) -> Outcome {
    let asked = ListReports::read(&ctx)?;
    let total: i64 =
        sqlx::query_scalar(COMPANY_COUNT).bind(user.is_admin()).bind(&user.id).fetch_one(&ctx.pool).await?;
    let items: Vec<ReportOut> = sqlx::query_as(COMPANY_REPORTS)
        .bind(user.is_admin())
        .bind(&user.id)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&ReportListResponse { items, total, offset: asked.offset, limit: asked.limit })
}

async fn list_targets(ctx: Ctx, _: Principal) -> Outcome {
    all::<CarbonTargetResponse>(&ctx, TARGETS, ctx.project()?).await
}

async fn list_sustainability_reports(ctx: Ctx, _: Principal) -> Outcome {
    all::<SustainabilityReportResponse>(&ctx, REPORTS, ctx.project()?).await
}
