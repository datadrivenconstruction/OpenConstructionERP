//! The library of waste factors.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask,
    stored::{Id, failed},
};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let library = Access::NoProject { permission: None, reason: "the library belongs to no project" };
    let module = Module::new("waste_factors")
        .get("list_factors", "/api/v1/waste-factors/factors/", Access::SignedIn, State::On, list_factors)
        .get("get_factor", "/api/v1/waste-factors/factors/{factor_id}", library, State::On, get_factor);
    write::routes(module)
}

#[derive(sqlx::FromRow, Serialize)]
struct Factor {
    id: Id,
    category: String,
    label: String,
    factor: String,
    note: Option<String>,
    tenant_id: Option<Id>,
    created_at: String,
    updated_at: String,
}

macro_rules! factor {
    ($rest:literal) => {
        concat!(
            "SELECT f.id, f.category, f.label, f.factor::text AS factor, f.note, f.tenant_id, ",
            oe_core::moment!("f.created_at"),
            " AS created_at, ",
            oe_core::moment!("f.updated_at"),
            " AS updated_at FROM oe_waste_factors_factor f ",
            $rest
        )
    };
}

mod write;

async fn list_factors(ctx: Ctx, _: Principal) -> Outcome {
    let category = ctx.query("category").filter(|category| !category.is_empty());
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(200);
    let factors: Vec<Factor> =
        sqlx::query_as(factor!("WHERE ($1::text IS NULL OR f.category = $1) ORDER BY f.category OFFSET $2 LIMIT $3"))
            .bind(category)
            .bind(offset)
            .bind(limit)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    Reply::json(&factors)
}

async fn get_factor(ctx: Ctx, _: Principal) -> Outcome {
    let factor: Option<Factor> = sqlx::query_as(factor!("WHERE f.id::text = $1"))
        .bind(ctx.id("factor_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&factor.ok_or(Stop::Forward("no such factor, which Python says"))?)
}
