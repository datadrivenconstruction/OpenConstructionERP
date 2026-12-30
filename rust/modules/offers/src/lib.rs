//! Offers: the offers of a project, the value of its contract and whether a number is taken.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask,
    stored::{Id, failed},
};
use serde::Serialize;

mod contract;
mod settings;
mod write_more;

const READ: &str = "boq.read";

mod write;

#[must_use]
pub fn module() -> Module {
    let listed = Access::Project { permission: Some(READ), rule: Rule::Shared };
    write_more::declare(write::declare(settings::declare(Module::new("offers"))))
        .get("list_offers", "/api/v1/offers/", listed, State::On, list_offers)
        .get("number_check", "/api/v1/offers/number-check", Access::Permission(READ), State::On, number_check)
        .get(
            "contract_value",
            "/api/v1/offers/projects/{project_id}/contract-value",
            listed,
            State::On,
            contract::contract_value,
        )
}

#[derive(Debug, Serialize, sqlx::FromRow)]
struct Summary {
    id: Id,
    project_id: Id,
    boq_id: Option<Id>,
    number: String,
    revision: String,
    status: String,
    customer_name: String,
    currency: String,
    gross: String,
    valid_until: Option<String>,
    issue_date: String,
    /// A stored value Python would word by its own rules.
    #[serde(skip)]
    odd: bool,
}

#[derive(Serialize)]
struct Page {
    items: Vec<Summary>,
    total: i64,
    offset: i64,
    limit: i64,
}

const OFFERS: &str = "SELECT t.id, t.project_id, t.boq_id, t.number, t.revision, t.status, \
     coalesce(t.customer::jsonb ->> 'name', '') AS customer_name, t.currency, \
     coalesce(t.totals::jsonb ->> 'gross', '0') AS gross, to_char(t.valid_until, 'YYYY-MM-DD') AS valid_until, \
     to_char(t.issue_date, 'YYYY-MM-DD') AS issue_date, \
     coalesce(jsonb_typeof(t.customer::jsonb -> 'name') NOT IN ('string', 'null'), false) \
     OR coalesce(jsonb_typeof(t.totals::jsonb -> 'gross') <> 'string', false) AS odd \
     FROM oe_offers_offer t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.boq_id = $2) \
     ORDER BY t.created_at DESC, t.id LIMIT $3 OFFSET $4";
const COUNT: &str =
    "SELECT count(*) FROM oe_offers_offer t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.boq_id = $2)";
const TAKEN: &str = "SELECT EXISTS (SELECT 1 FROM oe_offers_offer WHERE number = $1 \
     AND ($2::text IS NULL OR group_id <> $2))";

async fn list_offers(ctx: Ctx, _: Principal) -> Outcome {
    let boq = ask::id(&ctx, "boq_id")?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(50);
    let project = ctx.project()?;
    let total: i64 = sqlx::query_scalar(COUNT).bind(project).bind(boq).fetch_one(&ctx.pool).await?;
    let items: Vec<Summary> = sqlx::query_as(OFFERS)
        .bind(project)
        .bind(boq)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    if items.iter().any(|item| item.odd) {
        return Err(Stop::Forward("a stored value that is no text"));
    }
    Reply::json(&Page { items, total, offset, limit })
}

#[derive(Serialize)]
struct NumberCheck<'a> {
    number: &'a str,
    taken: bool,
}

async fn number_check(ctx: Ctx, _: Principal) -> Outcome {
    let number = ask::required(ask::text(&ctx, "number", 0, usize::MAX)?)?;
    let group = ask::id(&ctx, "group_id")?;
    let taken: bool = sqlx::query_scalar(TAKEN).bind(number).bind(group).fetch_one(&ctx.pool).await?;
    Reply::json(&NumberCheck { number, taken })
}
