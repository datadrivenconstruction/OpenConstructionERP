//! Staffing: the staffing models a project can pin, the one it has pinned and the handovers between
//! fills, the positions of the plan and what review asks of it, and the personnel files.

use std::sync::Arc;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop,
    catalogues::{self, Named},
    stored::{Id, Record, failed},
};
use serde::Serialize;
use serde_json::{Value, json};

const KIND: &str = "staffing_model";
const NAMED: Named = Named { module: "staffing", prefix: "staffing.errors" };
/// The phases of a position, `staffing/catalogue.py`.
const PHASES: [&str; 3] = ["development", "execution", "operation"];
/// The document that says whether a person is fit for the work.
const HEALTH: &str = "occupational_health_certificate";

mod absence;
mod files;
mod plan;
mod positions;
mod review;
mod write;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("staffing.read"), rule: Rule::Shared };
    let reads = Module::new("staffing")
        .get(
            "pinned_catalogue",
            "/api/v1/staffing/projects/{project_id}/catalogue",
            of_project,
            State::On,
            pinned_catalogue,
        )
        .get("list_handovers", "/api/v1/staffing/projects/{project_id}/handovers", of_project, State::On, handovers)
        .get(
            "list_catalogues",
            "/api/v1/staffing/catalogues",
            Access::Permission("staffing.read"),
            State::On,
            list_catalogues,
        );
    review::declare(files::declare(positions::declare(plan::declare(absence::declare(write::declare(reads))))))
}

async fn list_catalogues(ctx: Ctx, user: Principal) -> Outcome {
    catalogues::page(&catalogues::available(&ctx, &user, KIND, None).await?)
}

/// What the phases of the project's governance model enable. Without a model that resolves, nothing.
async fn enabled(ctx: &Ctx) -> Result<Vec<String>, Stop> {
    let Some(pin) = catalogues::pin(ctx, "oe_governance_model").await? else { return Ok(Vec::new()) };
    if pin.catalogue_source != "shipped" {
        return Err(Stop::Forward("a phase model that does not come with the code"));
    }
    let Some(model) = catalogues::body(ctx, "phase_model", &pin.catalogue_id, Some(pin.catalogue_version.into()))?
    else {
        return Ok(Vec::new());
    };
    let phases = model.get("phases").and_then(Value::as_array).ok_or(Stop::Forward("a phase model without phases"))?;
    let tags = phases.iter().filter_map(|phase| phase.get("enables").and_then(Value::as_array)).flatten();
    Ok(tags.filter_map(Value::as_str).map(str::to_owned).collect())
}

/// The staffing model of the project, with the words a plan offers beside it.
async fn pinned_catalogue(ctx: Ctx, _: Principal) -> Outcome {
    let pin = catalogues::pin(&ctx, "oe_staffing_plan").await?;
    let pin = pin.ok_or_else(|| NAMED.not_found(&ctx, "plan_missing"))?;
    let mut body = Record::clone(&*catalogues::pinned(&ctx, KIND, &pin, NAMED)?);
    let kinds = body.get_mut("document_kinds").and_then(Value::as_array_mut);
    for kind in kinds.ok_or(Stop::Forward("a staffing model without documents"))? {
        let fit = kind.get("code").and_then(Value::as_str) == Some(HEALTH);
        let kind = kind.as_object_mut().ok_or(Stop::Forward("a document that is no object"))?;
        kind.insert("takes_fit_flag".to_owned(), fit.into());
    }
    let enabled = enabled(&ctx).await?;
    let tags: Arc<Vec<String>> = ctx.registry("tables/phase_capabilities.json")?;
    let options = tags.iter().map(|tag| json!({"tag": tag, "resolvable": enabled.contains(tag)})).collect();
    body.insert("phases".to_owned(), json!(PHASES));
    body.insert("custom_role_code".to_owned(), "custom".into());
    body.insert("required_before_options".to_owned(), Value::Array(options));
    catalogues::answer(&body)
}

#[derive(Serialize, sqlx::FromRow)]
struct Handover {
    id: Id,
    from_fill_id: Id,
    to_position_id: Id,
    overlap_days: i32,
    scope: String,
    status: String,
}

#[derive(Serialize)]
struct Page {
    items: Vec<Handover>,
    total: usize,
    offset: usize,
    limit: usize,
}

async fn handovers(ctx: Ctx, _: Principal) -> Outcome {
    let items: Vec<Handover> = sqlx::query_as(
        "SELECT id, from_fill_id, to_position_id, overlap_days, scope, status FROM oe_staffing_handover \
          WHERE project_id = $1 ORDER BY created_at",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total = items.len();
    Reply::json(&Page { items, total, offset: 0, limit: total })
}
