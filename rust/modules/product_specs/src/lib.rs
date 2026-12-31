//! Product specs: the specs with their history, the lines derived from them, the cost still open,
//! the specs of each BOQ position and the default settings.
//! Stored settings stay in Python, whose schema reads them.
//!
//! The position links of a spec have no order in Python and are read without one.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, json, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::{Serialize, Serializer, ser::SerializeMap};
use sqlx::FromRow;

mod exposure;
mod links;
mod specs;
mod write;
mod write_more;

#[must_use]
pub fn module() -> Module {
    let read = "product_specs.read";
    let of_project = Access::Project { permission: Some(read), rule: Rule::Shared };
    let by_record = Access::NoProject { permission: Some(read), reason: "the handler checks the project of the spec" };
    write::declare(write_more::declare(Module::new("product_specs")))
        .get("list_specs", "/api/v1/product-specs/specs/", of_project, State::On, specs::list)
        .get("get_spec", "/api/v1/product-specs/specs/{spec_id}", by_record, State::On, specs::one)
        .get("list_events", "/api/v1/product-specs/specs/{spec_id}/events", by_record, State::On, events)
        .get("derived_lines", "/api/v1/product-specs/specs/{spec_id}/derived", by_record, State::On, exposure::derived)
        .get("exposure", "/api/v1/product-specs/exposure", of_project, State::On, exposure::exposure)
        .get("specs_by_position", "/api/v1/product-specs/positions/specs", of_project, State::On, positions)
        .get("get_settings", "/api/v1/product-specs/settings", of_project, State::On, settings)
        .get(
            "derived_items",
            "/api/v1/product-specs/elements/{element_id}/derived-items",
            by_record,
            State::On,
            links::derived_items,
        )
        .get(
            "position_elements",
            "/api/v1/product-specs/positions/{position_id}/elements",
            by_record,
            State::On,
            links::position_elements,
        )
        .get(
            "component_elements",
            "/api/v1/product-specs/components/{component_id}/elements",
            by_record,
            State::On,
            links::component_elements,
        )
}

#[derive(FromRow, Serialize)]
struct Event {
    id: Id,
    action: String,
    from_item_id: Option<Id>,
    to_item_id: Option<Id>,
    unit_rate: Option<String>,
    reason: Option<String>,
    actor_id: Option<String>,
    payload: Stored<Record>,
    created_at: String,
}

#[derive(Serialize)]
struct History {
    items: Vec<Event>,
    total: usize,
    offset: u8,
    limit: usize,
}

async fn events(ctx: Ctx, user: Principal) -> Outcome {
    let spec: Option<(String, String)> =
        sqlx::query_as("SELECT id, project_id FROM oe_product_specs_spec WHERE id = $1")
            .bind(ctx.id("spec_id")?)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let (spec, project) = spec.ok_or(Stop::Forward("Python translates this refusal"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let sql = concat!(
        "SELECT id, action, from_item_id, to_item_id, unit_rate::text AS unit_rate, reason, actor_id, \
         payload::text AS payload, ",
        moment!("e.created_at"),
        " AS created_at FROM oe_product_specs_event e WHERE spec_id = $1 ORDER BY e.created_at DESC"
    );
    let items: Vec<Event> = sqlx::query_as(sql).bind(spec).fetch_all(&ctx.pool).await.map_err(failed)?;
    let total = items.len();
    Reply::json(&History { items, total, offset: 0, limit: total })
}

#[derive(Clone, Serialize)]
struct Linked {
    id: String,
    code: String,
    status: String,
}

/// A dictionary by position in the order the positions were first met.
struct ByPosition(Vec<(String, Vec<Linked>)>);

impl Serialize for ByPosition {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut map = serializer.serialize_map(Some(self.0.len()))?;
        for (position, specs) in &self.0 {
            map.serialize_entry(position, specs)?;
        }
        map.end()
    }
}

async fn positions(ctx: Ctx, _: Principal) -> Outcome {
    let specs: Vec<(String, String, String)> =
        sqlx::query_as("SELECT id, code, status FROM oe_product_specs_spec WHERE project_id = $1 ORDER BY code")
            .bind(ctx.project()?)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    let ids: Vec<&str> = specs.iter().map(|spec| spec.0.as_str()).collect();
    let links: Vec<(String, String)> =
        sqlx::query_as("SELECT spec_id, boq_position_id FROM oe_product_specs_position_link WHERE spec_id = ANY($1)")
            .bind(&ids)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    let mut found = ByPosition(Vec::new());
    for (id, code, status) in &specs {
        let spec = Linked { id: id.clone(), code: code.clone(), status: status.clone() };
        for (_, position) in links.iter().filter(|link| link.0 == *id) {
            match found.0.iter_mut().find(|entry| entry.0 == *position) {
                Some(entry) => entry.1.push(spec.clone()),
                None => found.0.push((position.clone(), vec![spec.clone()])),
            }
        }
    }
    Reply::json(&found)
}

#[derive(Serialize)]
struct Settings {
    price_unconfirmed_at_benchmark: bool,
    cutoff_stage: &'static str,
    client_approval_threshold_pct: &'static str,
    public_procurement: bool,
}

async fn settings(ctx: Ctx, _: Principal) -> Outcome {
    let metadata: Option<String> = sqlx::query_scalar("SELECT metadata::text FROM oe_projects_project WHERE id = $1")
        .bind(ctx.project()?)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let stored = metadata.as_deref().map(json::record).transpose()?;
    if stored.and_then(|fields| fields.get("product_specs").map(json::truthy)) == Some(true) {
        return Err(Stop::Forward("Python's schema reads the stored settings"));
    }
    Reply::json(&Settings {
        price_unconfirmed_at_benchmark: true,
        cutoff_stage: "tender",
        client_approval_threshold_pct: "3",
        public_procurement: false,
    })
}
