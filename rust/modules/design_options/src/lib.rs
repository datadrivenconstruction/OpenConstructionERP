//! Design options: the sets of a project and one set, each with its options.

mod write;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: None, rule: Rule::Shared };
    let of_set = Access::NoProject { permission: None, reason: "the handler checks the project of the set" };
    let record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    Module::new("design_options")
        .get("list_sets", "/api/v1/design-options/sets/", of_project, State::On, list_sets)
        .get("get_set", "/api/v1/design-options/sets/{set_id}", of_set, State::On, get_set)
        .write_body(
            "create_set",
            Method::POST,
            "/api/v1/design-options/sets/",
            Access::ProjectInBody { permission: Some("design_options.create"), rule: Rule::Shared },
            State::On,
            write::create_set,
        )
        .write_body(
            "create_option",
            Method::POST,
            "/api/v1/design-options/sets/{set_id}/options/",
            record("design_options.create"),
            State::On,
            write::create_option,
        )
        .write_body(
            "set_baseline",
            Method::POST,
            "/api/v1/design-options/sets/{set_id}/baseline/",
            record("design_options.update"),
            State::On,
            write::set_baseline,
        )
        .write(
            "delete_set",
            Method::DELETE,
            "/api/v1/design-options/sets/{set_id}",
            record("design_options.delete"),
            State::On,
            write::delete_set,
        )
        .write(
            "delete_option",
            Method::DELETE,
            "/api/v1/design-options/options/{option_id}",
            record("design_options.delete"),
            State::On,
            write::delete_option,
        )
}

#[derive(Serialize, sqlx::FromRow)]
struct DesignOption {
    id: Id,
    set_id: Id,
    project_id: Id,
    name: String,
    sort_order: i32,
    source_document_id: Option<Id>,
    bim_model_id: Option<Id>,
    boq_id: Option<Id>,
    match_session_id: Option<Id>,
    schedule_id: Option<Id>,
    carbon_inventory_id: Option<Id>,
    boq_source: String,
    status: String,
    error: String,
    direct_cost: String,
    markups_total: String,
    grand_total: String,
    cost_per_m2: String,
    duration_days: String,
    finish_date: String,
    embodied_carbon_kg: String,
    carbon_per_m2: String,
    gfa: String,
    gfa_unit: String,
    currency: String,
    element_count: i32,
    position_count: i32,
    breakdown: Stored<Vec<Value>>,
    validation_status: String,
    validation_score: Option<String>,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(rename = "updated")]
    updated_at: String,
}

#[derive(Serialize, sqlx::FromRow)]
struct Set {
    id: Id,
    project_id: Id,
    name: String,
    status: String,
    baseline_option_id: Option<Id>,
    comparison_currency: String,
    decision_criteria: Stored<Record>,
    created_by: Option<Id>,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(rename = "updated")]
    updated_at: String,
    #[sqlx(skip)]
    options: Vec<DesignOption>,
}

macro_rules! sets {
    () => {
        concat!(
            "SELECT t.id, t.project_id, t.name, t.status, t.baseline_option_id, t.comparison_currency, \
             t.decision_criteria::text AS decision_criteria, t.created_by, ",
            moment!("t.created_at"),
            " AS created, ",
            moment!("t.updated_at"),
            " AS updated FROM oe_design_options_set t WHERE "
        )
    };
}

const LIST: &str = concat!(sets!(), "t.project_id = $1 ORDER BY t.created_at DESC, t.id");
const SET: &str = concat!(sets!(), "t.id = $1");
macro_rules! options {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, t.set_id, t.project_id, t.name, t.sort_order, t.source_document_id, t.bim_model_id, t.boq_id, \
             t.match_session_id, t.schedule_id, t.carbon_inventory_id, t.boq_source, t.status, t.error, t.direct_cost, \
             t.markups_total, t.grand_total, t.cost_per_m2, t.duration_days, t.finish_date, t.embodied_carbon_kg, \
             t.carbon_per_m2, t.gfa, t.gfa_unit, t.currency, t.element_count, t.position_count, t.validation_status, \
             t.validation_score, \
             t.breakdown::text AS breakdown, ",
            moment!("t.created_at"),
            " AS created, ",
            moment!("t.updated_at"),
            " AS updated FROM oe_design_options_option t WHERE ",
            $tail
        )
    };
}

const OPTIONS: &str = options!("t.set_id = ANY($1) ORDER BY t.sort_order, t.ctid");
const OPTION: &str = options!("t.id = $1");

/// Give every set its options, read at once.
async fn fill(ctx: &Ctx, sets: &mut [Set]) -> Result<(), Stop> {
    let ids: Vec<&str> = sets.iter().map(|set| set.id.0.as_str()).collect();
    let options: Vec<DesignOption> = sqlx::query_as(OPTIONS).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    for option in options {
        if let Some(set) = sets.iter_mut().find(|set| set.id.0 == option.set_id.0) {
            set.options.push(option);
        }
    }
    Ok(())
}

async fn list_sets(ctx: Ctx, _: Principal) -> Outcome {
    let rows = sqlx::query_as(LIST).bind(ctx.project()?).fetch_all(&ctx.pool);
    let mut rows: Vec<Set> = rows.await.map_err(failed)?;
    fill(&ctx, &mut rows).await?;
    Reply::json(&rows)
}

async fn get_set(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Set> =
        sqlx::query_as(SET).bind(ctx.id("set_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let mut rows = [row.ok_or(Stop::Forward("no such set"))?];
    projects::check(&ctx.pool, &rows[0].project_id.0, &user, Rule::Shared)
        .await
        .map_err(|_| Stop::Forward("Python words this refusal"))?;
    fill(&ctx, &mut rows).await?;
    Reply::json(&rows[0])
}
