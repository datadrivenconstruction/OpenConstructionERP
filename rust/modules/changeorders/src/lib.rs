//! Change orders: the register of a project, one order with its lines and approvals, and the totals.

mod moves;
mod outside;
mod rules;
mod scenario;
mod summary;
mod write;

use http::Method;
use http::StatusCode;
use oe_core::{
    Access, Ctx, Module, Money, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State, Stop, moment, party,
    projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{Postgres, QueryBuilder};

use crate::outside::Outside;

#[must_use]
pub fn module() -> Module {
    let permission = Some("changeorders.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project the order belongs to" };
    let removal = Access::NoProject {
        permission: Some("changeorders.delete"),
        reason: "the handler checks the project of the record",
    };
    let change = Access::NoProject {
        permission: Some("changeorders.update"),
        reason: "the handler checks the project of the order",
    };
    let creation = Access::ProjectInBody { permission: Some("changeorders.create"), rule: Rule::Shared };
    let module = scenario::declare(Module::new("changeorders"))
        .get("list", "/api/v1/changeorders/", of_project, State::On, list)
        .reading(|ctx| page(ctx).map(drop))
        .get("summary", "/api/v1/changeorders/summary/", of_project, State::On, summary::answer)
        .get("preflight", "/api/v1/changeorders/standalone-preflight", of_project, State::On, preflight)
        .get("detail", "/api/v1/changeorders/{order_id}", by_id, State::On, detail)
        .get("approvals", "/api/v1/changeorders/{order_id}/approvals", by_id, State::On, approvals)
        .write_body("create_change_order", Method::POST, "/api/v1/changeorders/", creation, State::On, write::create)
        .write(
            "delete_change_order",
            Method::DELETE,
            "/api/v1/changeorders/{order_id}",
            removal,
            State::On,
            write::delete,
        )
        .write_body(
            "update_change_order",
            Method::PATCH,
            "/api/v1/changeorders/{order_id}",
            change,
            State::On,
            write::update_order,
        )
        .write_body(
            "update_item",
            Method::PATCH,
            "/api/v1/changeorders/{order_id}/items/{item_id}",
            change,
            State::On,
            write::update_item,
        )
        .write(
            "delete_item",
            Method::DELETE,
            "/api/v1/changeorders/{order_id}/items/{item_id}",
            change,
            State::On,
            write::delete_item,
        );
    moves::declare(module)
}

#[derive(Serialize, sqlx::FromRow)]
struct Order {
    id: Id,
    project_id: Id,
    code: String,
    title: String,
    description: String,
    reason_category: String,
    variation_type: Option<String>,
    status: String,
    submitted_by: Option<String>,
    #[sqlx(skip)]
    submitted_by_name: Option<String>,
    approved_by: Option<String>,
    #[sqlx(skip)]
    approved_by_name: Option<String>,
    rejected_by: Option<String>,
    #[sqlx(skip)]
    rejected_by_name: Option<String>,
    submitted_at: Option<String>,
    approved_at: Option<String>,
    rejected_at: Option<String>,
    #[sqlx(skip)]
    external_approval: Option<Outside>,
    cost_impact: Money,
    schedule_impact_days: i32,
    currency: String,
    metadata: Stored<Record>,
    /// A write does not pass on what it finds either.
    #[sqlx(skip)]
    validation_warnings: [(); 0],
    #[sqlx(rename = "created")]
    created_at: String,
    updated_at: String,
    item_count: i64,
    linked_po_ids: Stored<Vec<String>>,
    linked_rfi_ids: Stored<Vec<String>>,
    commitment_allocations: Stored<Vec<Record>>,
    current_approval_step: Option<i32>,
    ball_in_court: Option<String>,
    response_due_date: Option<String>,
}

/// The lines are only counted, where Python loads them all.
macro_rules! rows {
    ($rest:literal) => {
        concat!(
            "SELECT o.id, o.project_id, o.code, o.title, o.description, o.reason_category, o.variation_type, ",
            "o.status, o.submitted_by, o.approved_by, o.rejected_by, o.submitted_at, o.approved_at, o.rejected_at, ",
            "o.cost_impact, o.schedule_impact_days, o.currency, o.metadata::text AS metadata, ",
            moment!("o.created_at"),
            " AS created, ",
            moment!("o.updated_at"),
            " AS updated_at, ",
            "(SELECT count(*) FROM oe_changeorders_item i WHERE i.change_order_id = o.id) AS item_count, ",
            "COALESCE(NULLIF(o.linked_po_ids::text, 'null'), '[]') AS linked_po_ids, ",
            "COALESCE(NULLIF(o.linked_rfi_ids::text, 'null'), '[]') AS linked_rfi_ids, ",
            "COALESCE(NULLIF(o.commitment_allocations::text, 'null'), '[]') AS commitment_allocations, ",
            "o.current_approval_step, o.ball_in_court, o.response_due_date FROM oe_changeorders_order o WHERE ",
            $rest
        )
    };
}

const ROWS: &str = rows!("o.project_id = ");
const ONE: &str = rows!("o.id = $1");

/// An allocation as Python shows it: three texts, whatever else is stored.
fn allocation(stored: &Record) -> Option<Record> {
    let text = |name: &str| match stored.get(name)? {
        Value::String(text) => Some(Value::String(text.clone())),
        Value::Number(number) => Some(Value::String(number.to_string())),
        _ => None,
    };
    ["kind", "id", "amount"].into_iter().map(|name| Some((name.to_owned(), text(name)?))).collect()
}

/// Add who stands behind the stored ids, and the approval given outside the program.
async fn finished(ctx: &Ctx, mut orders: Vec<Order>) -> Result<Vec<Order>, Stop> {
    for order in &mut orders {
        if ["approved", "executed"].contains(&order.status.as_str()) {
            order.external_approval = outside::read(&order.metadata.0)?;
        }
        for stored in &mut order.commitment_allocations.0 {
            *stored = allocation(stored).ok_or(Stop::Forward("a stored allocation of another shape"))?;
        }
    }
    let mut people: Vec<&str> = Vec::new();
    for order in &orders {
        let recorder = order.external_approval.as_ref().and_then(|outside| outside.recorded_by.as_deref());
        people.extend(recorder);
        people.extend(
            [&order.submitted_by, &order.approved_by, &order.rejected_by].into_iter().flatten().map(String::as_str),
        );
    }
    let names = party::names(&ctx.pool, people.into_iter()).await?;
    let name = |id: &Option<String>| id.as_ref().and_then(|id| names.get(id).cloned());
    for order in &mut orders {
        order.submitted_by_name = name(&order.submitted_by);
        order.approved_by_name = name(&order.approved_by);
        order.rejected_by_name = name(&order.rejected_by);
        if let Some(outside) = &mut order.external_approval {
            outside.recorded_by_name = name(&outside.recorded_by);
        }
    }
    Ok(orders)
}

fn page(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)
}

/// The orders of one project. Those of every project of a user are left to Python. The query names only
/// the conditions that are asked for, as in Python, because the plan decides the order of ties.
async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let page = page(&ctx)?;
    let mut query = QueryBuilder::<Postgres>::new(ROWS);
    query.push_bind(ctx.project()?);
    if let Some(status) = ctx.query("status") {
        query.push(" AND o.status = ").push_bind(status);
    }
    query.push(" ORDER BY o.created_at DESC LIMIT ").push_bind(page.limit);
    query.push(" OFFSET ").push_bind(page.offset);
    let rows = query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&finished(&ctx, rows).await?)
}

#[derive(Serialize, sqlx::FromRow)]
struct Line {
    id: Id,
    change_order_id: Id,
    description: String,
    change_type: String,
    original_quantity: Money,
    new_quantity: Money,
    original_rate: Money,
    new_rate: Money,
    cost_delta: Money,
    unit: String,
    sort_order: i32,
    cost_line_id: Option<Id>,
    cost_line_source: Option<String>,
    metadata: Stored<Record>,
    #[sqlx(skip)]
    validation_warnings: [(); 0],
    created_at: String,
    updated_at: String,
}

macro_rules! lines {
    ($rest:literal) => {
        concat!(
            "SELECT id, change_order_id, description, change_type, original_quantity, new_quantity, original_rate, ",
            "new_rate, cost_delta, unit, sort_order, cost_line_id, cost_line_source, metadata::text AS metadata, ",
            moment!("created_at"),
            " AS created_at, ",
            moment!("updated_at"),
            " AS updated_at FROM oe_changeorders_item WHERE ",
            $rest
        )
    };
}

const LINES: &str = lines!("change_order_id = $1 ORDER BY sort_order");
const LINE: &str = lines!("id = $1");

#[derive(Serialize)]
struct WithLines {
    #[serde(flatten)]
    order: Order,
    items: Vec<Line>,
}

fn missing() -> Refusal {
    Refusal::new(StatusCode::NOT_FOUND, "Change order not found")
}

async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("order_id")?;
    let row: Option<Order> = sqlx::query_as(ONE).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or_else(missing)?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    let items: Vec<Line> = sqlx::query_as(LINES).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut order = finished(&ctx, vec![row]).await?.remove(0);
    order.item_count = i64::try_from(items.len()).unwrap_or(i64::MAX);
    Reply::json(&WithLines { order, items })
}

#[derive(Serialize, sqlx::FromRow)]
struct Step {
    id: Id,
    change_order_id: Id,
    step_order: i32,
    approver_user_id: Option<Id>,
    decision: String,
    decided_at: Option<String>,
    comments: Option<String>,
    created_at: String,
}

const STEPS: &str = concat!(
    "SELECT id, change_order_id, step_order, approver_user_id, decision, ",
    moment!("decided_at"),
    " AS decided_at, comments, ",
    moment!("created_at"),
    " AS created_at FROM oe_changeorder_approval WHERE change_order_id = $1 ORDER BY step_order",
);

async fn approvals(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("order_id")?;
    let project: Option<Id> = sqlx::query_scalar("SELECT project_id FROM oe_changeorders_order WHERE id = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    projects::check(&ctx.pool, &project.ok_or_else(missing)?.0, &user, Rule::Shared).await?;
    let rows: Vec<Step> = sqlx::query_as(STEPS).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

#[derive(Serialize, sqlx::FromRow)]
struct Variation {
    id: Id,
    code: String,
    title: String,
    status: String,
    linked_change_order_id: Option<Id>,
    linked_change_order_status: Option<String>,
    can_link: bool,
}

/// A variation can take a change order while it has none, or one that came to nothing.
const VARIATIONS: &str = "\
    SELECT v.id, v.code, v.title, v.status, v.reference_change_order_id AS linked_change_order_id, \
           o.status AS linked_change_order_status, \
           COALESCE(o.status IN ('rejected', 'cancelled', 'withdrawn'), true) AS can_link \
      FROM (SELECT id, code, title, status, reference_change_order_id FROM oe_variations_order \
             WHERE project_id = $1 AND status NOT IN ('rejected', 'cancelled', 'voided') \
             ORDER BY code LIMIT 100) v \
      LEFT JOIN oe_changeorders_order o ON o.id = v.reference_change_order_id \
     ORDER BY v.code";

/// Python writes the offset before the limit here.
#[derive(Serialize)]
struct Variations {
    items: Vec<Variation>,
    total: usize,
    offset: usize,
    limit: usize,
}

async fn preflight(ctx: Ctx, _: Principal) -> Outcome {
    let items: Vec<Variation> =
        sqlx::query_as(VARIATIONS).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    let total = items.len();
    Reply::json(&Variations { items, total, offset: 0, limit: total.max(50) })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn allocations_are_texts() {
        let read = |value: Value| allocation(value.as_object().unwrap()).map(|row| Value::Object(row).to_string());
        assert_eq!(
            read(json!({"amount": 5, "x": 1, "id": "a", "kind": "subcontract"})).unwrap(),
            r#"{"kind":"subcontract","id":"a","amount":"5"}"#
        );
        assert!(read(json!({"kind": "subcontract", "id": "a"})).is_none());
        assert!(read(json!({"kind": "subcontract", "id": null, "amount": "1"})).is_none());
    }
}
