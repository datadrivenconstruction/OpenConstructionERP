//! The invoice list, under both of its paths, and the payments of an invoice or a project.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::json;
use sqlx::FromRow;

use crate::{
    MISSING, named,
    reads::{Invoice, complete, select_invoices},
};

const CATEGORIES: [&str; 4] = ["material", "equipment", "subcontractor", "other"];

pub(crate) fn routes(module: Module) -> Module {
    let read = Access::NoProject {
        permission: Some("finance.read"),
        reason: "the handler checks the project of the query or keeps to those the caller can open",
    };
    module
        .get("list_invoices", "/api/v1/finance/", read, State::On, invoices)
        .get("list_invoices_alias", "/api/v1/finance/invoices/", read, State::On, alias)
        .get("list_payments", "/api/v1/finance/payments/", read, State::On, payments)
}

/// `$1` project, `$2` caller, `$3` administrator, `$4` legal entity, `$5` direction, `$6` status,
/// `$7` category.
macro_rules! listed {
    () => {
        "WHERE CASE WHEN $1::text IS NOT NULL THEN i.project_id = $1 ELSE $3 OR i.project_id IN \
         (SELECT j.id FROM oe_projects_project j WHERE j.owner_id = $2 \
         OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
         WHERE m.user_id = $2) \
         OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
         IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $2)) END \
         AND ($4::text IS NULL OR i.project_id IN (SELECT e.id FROM oe_projects_project e \
         WHERE e.legal_entity_id = $4 OR (e.legal_entity_id IS NULL \
         AND $4 = (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)))) \
         AND ($5::text IS NULL OR i.invoice_direction = $5) AND ($6::text IS NULL OR i.status = $6) \
         AND ($7::text IS NULL OR i.category = $7) "
    };
}

const PAGE: &str = select_invoices!(listed!(), "ORDER BY i.created_at DESC, i.id LIMIT $8 OFFSET $9");
const COUNT: &str = concat!("SELECT count(*) FROM oe_finance_invoice i ", listed!());

async fn invoices(ctx: Ctx, user: Principal) -> Outcome {
    let category = ask::one_of(&ctx, "category", &CATEGORIES)?;
    page(ctx, user, category).await
}

/// The alias takes no category.
async fn alias(ctx: Ctx, user: Principal) -> Outcome {
    page(ctx, user, None).await
}

async fn page(ctx: Ctx, user: Principal, category: Option<&'static str>) -> Outcome {
    let entity = ask::id(&ctx, "legal_entity_id")?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 100)?.unwrap_or(50);
    let project = named(&ctx, &user).await?;
    let (direction, status) = (ctx.query("direction"), ctx.query("status"));
    let total: i64 = sqlx::query_scalar(COUNT)
        .bind(project)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(entity)
        .bind(direction)
        .bind(status)
        .bind(category)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut items: Vec<Invoice> = sqlx::query_as(PAGE)
        .bind(project)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(entity)
        .bind(direction)
        .bind(status)
        .bind(category)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    complete(&ctx, &mut items).await?;
    Reply::json(&json!({ "items": items, "total": total, "offset": offset, "limit": limit }))
}

#[derive(Serialize, FromRow)]
struct Payment {
    id: Id,
    invoice_id: Id,
    payment_date: String,
    amount: String,
    currency_code: String,
    exchange_rate_snapshot: String,
    reference: Option<String>,
    idempotency_key: Option<String>,
    is_refund: bool,
    withholding_amount: String,
    withholding_release_date: Option<String>,
    source_claim_id: Option<Id>,
    invoice_number: Option<String>,
    status: String,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

const PAYMENTS: &str = concat!(
    "SELECT p.id, p.invoice_id, p.payment_date, p.amount::text AS amount, p.currency_code, ",
    "p.exchange_rate_snapshot::text AS exchange_rate_snapshot, p.reference, p.idempotency_key, p.is_refund, ",
    "p.withholding_amount::text AS withholding_amount, p.withholding_release_date, p.source_claim_id, ",
    "i.invoice_number, CASE WHEN p.is_refund THEN 'refunded' ELSE 'completed' END AS status, ",
    "COALESCE(NULLIF(p.metadata::text, 'null'), '{}') AS metadata, ",
    moment!("p.created_at"),
    " AS created_at, ",
    moment!("p.updated_at"),
    " AS updated_at FROM oe_finance_payment p JOIN oe_finance_invoice i ON i.id = p.invoice_id ",
    "WHERE ($1::text IS NULL OR p.invoice_id = $1) AND ($2::text IS NULL OR i.project_id = $2) ",
    "ORDER BY p.created_at DESC, p.id LIMIT $3 OFFSET $4"
);

async fn payments(ctx: Ctx, user: Principal) -> Outcome {
    let invoice = ask::id(&ctx, "invoice_id")?;
    let project = ask::id(&ctx, "project_id")?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 100)?.unwrap_or(50);
    // With an invoice named, its project decides; a project named beside it only filters.
    let checked: String = match (invoice, project) {
        (Some(invoice), _) => sqlx::query_scalar("SELECT project_id FROM oe_finance_invoice WHERE id = $1")
            .bind(invoice)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?
            .ok_or(MISSING)?,
        (None, Some(project)) => project.to_owned(),
        (None, None) => return Err(Stop::Forward("Python words the missing filter")),
    };
    projects::check(&ctx.pool, &checked, &user, Rule::Shared).await?;
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_finance_payment p JOIN oe_finance_invoice i ON i.id = p.invoice_id \
         WHERE ($1::text IS NULL OR p.invoice_id = $1) AND ($2::text IS NULL OR i.project_id = $2)",
    )
    .bind(invoice)
    .bind(project)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    let items: Vec<Payment> = sqlx::query_as(PAYMENTS)
        .bind(invoice)
        .bind(project)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&json!({ "items": items, "total": total }))
}
