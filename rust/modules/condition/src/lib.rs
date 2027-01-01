//! Condition assessments of a project's elements, the scales they are rated on and the actions that
//! follow from them, with the plan of what they cost.

mod checks;
mod plan;
mod records;
mod write;
mod write_more;

use std::sync::Arc;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask,
    stored::{Id, Record, Stored, failed},
};
use records::{ActionResponse, AssessmentResponse, action_response, assessment_response};
use serde::{Deserialize, Serialize};

/// The most rows either list reads.
const MOST: i64 = 5000;

/// Every row in one page, as these two lists answer.
#[derive(Serialize)]
struct All<T> {
    items: Vec<T>,
    total: usize,
    offset: i64,
    limit: usize,
}

impl<T: Serialize> All<T> {
    fn answer(items: Vec<T>) -> Outcome {
        let total = items.len();
        Reply::json(&Self { items, total, offset: 0, limit: total })
    }
}

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("condition.read"), rule: Rule::Shared };
    let by_id = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    let create = Access::ProjectInBody { permission: Some("condition.create"), rule: Rule::Shared };
    write_more::routes(Module::new("condition"))
        .get("validate_condition", "/api/v1/condition/validate", of_project, State::On, checks::validate)
        .get("list_scales", "/api/v1/condition/scales", of_project, State::On, scales)
        .get("assessments", "/api/v1/condition/assessments", of_project, State::On, assessments)
        .reading(|ctx| asked(ctx).map(drop))
        .get("actions", "/api/v1/condition/actions", of_project, State::On, actions)
        .reading(|ctx| wanted_status(ctx).map(drop))
        .get("get_plan", "/api/v1/condition/plan", of_project, State::On, plan::read)
        .reading(|ctx| plan::asked(ctx).map(drop))
        .write(
            "delete_assessment",
            Method::DELETE,
            "/api/v1/condition/assessments/{assessment_id}",
            by_id("condition.delete"),
            State::On,
            write::delete_assessment,
        )
        .write_body("create_action", Method::POST, "/api/v1/condition/actions", create, State::On, write::create)
        .write_body(
            "update_action",
            Method::PATCH,
            "/api/v1/condition/actions/{action_id}",
            by_id("condition.update"),
            State::On,
            write::update,
        )
        .write(
            "delete_action",
            Method::DELETE,
            "/api/v1/condition/actions/{action_id}",
            by_id("condition.delete"),
            State::On,
            write::delete,
        )
}

#[derive(Clone, Serialize, Deserialize)]
struct Scale {
    key: String,
    name: String,
    description: Option<String>,
    action_threshold: i32,
    levels: Vec<Record>,
    source: String,
    pack_slug: Option<String>,
    id: Option<String>,
}

#[derive(sqlx::FromRow)]
struct OwnScale {
    id: Id,
    key: String,
    name: String,
    description: Option<String>,
    action_threshold: i32,
    levels: Stored<Option<Vec<Record>>>,
}

/// The scales that come with the code, then those of the project. A shipped key cannot be replaced.
async fn all_scales(ctx: &Ctx, project: &str) -> Result<Vec<Scale>, Stop> {
    if ctx.state.active_pack()?.is_some() {
        return Err(Stop::Forward("the active pack may bring scales of its own"));
    }
    let shipped: Arc<Vec<Scale>> = ctx.registry("tables/condition_scales.json")?;
    let own: Vec<OwnScale> = sqlx::query_as(
        "SELECT id, key, name, description, action_threshold, levels::text AS levels \
           FROM oe_condition_scale WHERE project_id = $1 ORDER BY key",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut items = shipped.to_vec();
    for row in own {
        if shipped.iter().all(|scale| scale.key != row.key) {
            items.push(Scale {
                key: row.key,
                name: row.name,
                description: row.description,
                action_threshold: row.action_threshold,
                levels: row.levels.0.unwrap_or_default(),
                source: "custom".to_owned(),
                pack_slug: None,
                id: Some(row.id.0),
            });
        }
    }
    Ok(items)
}

async fn scales(ctx: Ctx, _: Principal) -> Outcome {
    All::answer(all_scales(&ctx, ctx.project()?).await?)
}

type Asked<'a> = (Option<&'a str>, Option<&'a str>, Option<&'a str>);

/// An empty text filters nothing.
fn asked(ctx: &Ctx) -> Result<Asked<'_>, Stop> {
    let some = |name, longest| ask::text(ctx, name, 0, longest).map(|text| text.filter(|text| !text.is_empty()));
    Ok((some("inspection_id", 36)?, some("asset_ref", 100)?, some("area", 255)?))
}

async fn assessments(ctx: Ctx, _: Principal) -> Outcome {
    let (inspection, asset, area) = asked(&ctx)?;
    let rows: Vec<AssessmentResponse> =
        ask::Select::new(concat!("SELECT ", assessment_response!(), "FROM oe_condition_assessment t"))
            .only("t.project_id =", Some(ctx.project()?))
            .only("t.inspection_id =", inspection)
            .only("t.asset_ref =", asset)
            .only("t.area =", area)
            .page("t.assessed_at DESC, t.created_at DESC", MOST, 0)
            .build_query_as()
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    All::answer(rows)
}

fn wanted_status(ctx: &Ctx) -> Result<Option<&str>, Stop> {
    ask::one_of(ctx, "status", &["proposed", "approved", "done", "rejected"])
}

async fn actions(ctx: Ctx, _: Principal) -> Outcome {
    let status = wanted_status(&ctx)?;
    let rows: Vec<ActionResponse> =
        ask::Select::new(concat!("SELECT ", action_response!(), "FROM oe_condition_action t"))
            .only("t.project_id =", Some(ctx.project()?))
            .only("t.status =", status)
            .page("t.first_year, t.priority", MOST, 0)
            .build_query_as()
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    All::answer(rows)
}
