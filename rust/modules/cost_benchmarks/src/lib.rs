//! Cost benchmarks: the records a user keeps, adding one, deleting one and comparing an estimate with them.

mod compare;
mod write;

use std::sync::LazyLock;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, State, Stop, ask,
    stored::{Id, failed},
};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    // `project_type` in the query is a kind of building.
    let own = Access::NoProject {
        permission: Some("cost_benchmarks.read"),
        reason: "the query takes the user's own records only and names no project",
    };
    let changes = Access::NoProject {
        permission: Some("cost_benchmarks.write"),
        reason: "a record belongs to the user who keeps it",
    };
    let path = "/api/v1/cost-benchmarks/records/";
    Module::new("cost_benchmarks")
        .get("list_records", path, own, State::On, list_records)
        .get(
            "reference",
            "/api/v1/cost-benchmarks/reference/",
            Access::Permission("cost_benchmarks.read"),
            State::On,
            reference,
        )
        .write_body("compare", Method::POST, "/api/v1/cost-benchmarks/compare/", own, State::On, compare::compare)
        .write_body("create_record", Method::POST, path, changes, State::On, write::create)
        .write(
            "delete_record",
            Method::DELETE,
            "/api/v1/cost-benchmarks/records/{record_id}",
            changes,
            State::On,
            write::delete,
        )
}

/// The open reference bands, as the file Python reads has them.
static REFERENCE: LazyLock<serde_json::Value> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../../backend/app/core/country_data/cost_benchmark_reference.json"))
        .expect("the file Python reads is JSON")
});

async fn reference(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&*REFERENCE)
}

#[derive(Serialize, sqlx::FromRow)]
struct Element {
    #[serde(skip)]
    record_id: Id,
    code: String,
    label: String,
    amount: Money,
}

#[derive(Serialize, sqlx::FromRow)]
struct Benchmark {
    id: Id,
    kind: String,
    project_id: Option<Id>,
    name: String,
    project_type: String,
    country: String,
    region: String,
    currency: String,
    #[sqlx(rename = "day")]
    cost_date: String,
    standard: String,
    gfa_m2: Option<Money>,
    functional_unit: String,
    functional_units: Option<Money>,
    total_cost: Money,
    is_synthetic: bool,
    source: String,
    #[sqlx(skip)]
    elements: Vec<Element>,
}

#[derive(Serialize)]
struct Benchmarks {
    items: Vec<Benchmark>,
    total: i64,
    offset: i64,
    limit: i64,
}

macro_rules! narrowed {
    () => {
        " FROM oe_cost_benchmarks_record t WHERE t.tenant_id = $1 AND ($2::text IS NULL OR t.kind = $2) \
          AND ($3::text IS NULL OR t.project_type = $3) AND ($4::text IS NULL OR upper(t.country) = $4)"
    };
}

const COUNT: &str = concat!("SELECT count(*)", narrowed!());
const LIST: &str = concat!(
    "SELECT t.id, t.kind, t.project_id, t.name, t.project_type, t.country, t.region, t.currency, \
     to_char(t.cost_date, 'YYYY-MM-DD') AS day, t.standard, t.gfa_m2, t.functional_unit, t.functional_units, \
     t.total_cost, t.is_synthetic, t.source",
    narrowed!(),
    " ORDER BY t.cost_date DESC, t.id LIMIT $5 OFFSET $6"
);
const ELEMENTS: &str = "SELECT t.record_id, t.code, t.label, t.amount FROM oe_cost_benchmarks_element t \
     WHERE t.record_id = ANY($1) ORDER BY t.code, t.id";

async fn list_records(ctx: Ctx, user: Principal) -> Outcome {
    // An empty filter is none in Python.
    let filter = |name| Ok::<_, Stop>(ask::text(&ctx, name, 0, usize::MAX)?.filter(|text| !text.is_empty()));
    let (kind, project_type) = (filter("kind")?, filter("project_type")?);
    let country = filter("country")?.map(str::to_uppercase);
    if country.as_ref().is_some_and(|country| !country.is_ascii()) {
        return Err(Stop::Forward("a country in letters whose capitals are not certain"));
    }
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 100)?.unwrap_or(50);
    let total = sqlx::query_scalar(COUNT).bind(&user.id).bind(kind).bind(project_type).bind(&country);
    let total = total.fetch_one(&ctx.pool).await.map_err(failed)?;
    let mut items: Vec<Benchmark> = sqlx::query_as(LIST)
        .bind(&user.id)
        .bind(kind)
        .bind(project_type)
        .bind(&country)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let ids: Vec<&str> = items.iter().map(|item| item.id.0.as_str()).collect();
    let elements: Vec<Element> = sqlx::query_as(ELEMENTS).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    for element in elements {
        if let Some(item) = items.iter_mut().find(|item| item.id.0 == element.record_id.0) {
            item.elements.push(element);
        }
    }
    Reply::json(&Benchmarks { items, total, offset, limit })
}
