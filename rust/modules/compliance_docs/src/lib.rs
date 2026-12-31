//! Compliance documents: certificates and policies of a project and when they run out.

mod write;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop, ask, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;

const PERMISSION: Option<&str> = Some("compliance_docs.read");

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: PERMISSION, rule: Rule::Shared };
    let by_row = Access::NoProject { permission: PERMISSION, reason: "the handler checks the project of the row" };
    let removal = Access::NoProject {
        permission: Some("compliance_docs.delete"),
        reason: "the handler checks the project of the record",
    };
    Module::new("compliance_docs")
        .get("list_compliance_docs", "/api/v1/compliance-docs/", of_project, State::On, documents)
        .get("list_expiring_soon", "/api/v1/compliance-docs/expiring-soon/", of_project, State::On, expiring)
        .reading(|ctx| most(ctx).map(drop))
        .get("get_compliance_doc", "/api/v1/compliance-docs/{doc_id}/", by_row, State::On, document)
        .write_body(
            "create_compliance_doc",
            Method::POST,
            "/api/v1/compliance-docs/",
            Access::ProjectInBody { permission: Some("compliance_docs.create"), rule: Rule::Shared },
            State::On,
            write::create,
        )
        .write_body(
            "update_compliance_doc",
            Method::PATCH,
            "/api/v1/compliance-docs/{doc_id}/",
            Access::NoProject {
                permission: Some("compliance_docs.update"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            write::update,
        )
        .write(
            "delete_compliance_doc",
            Method::DELETE,
            "/api/v1/compliance-docs/{doc_id}/",
            removal,
            State::On,
            write::delete,
        )
}

#[derive(Serialize, FromRow)]
struct Document {
    id: Id,
    project_id: Id,
    doc_type: String,
    name: String,
    issuer: Option<String>,
    policy_number: Option<String>,
    coverage_amount: Option<Money>,
    currency: String,
    effective_date: String,
    expires_at: String,
    notify_days_before: i32,
    status: String,
    attachment_document_id: Option<Id>,
    notes: String,
    metadata: Stored<Record>,
    created_by: Option<String>,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(rename = "updated")]
    updated_at: String,
    days_until_expiry: i32,
}

macro_rules! selected {
    () => {
        concat!(
            "SELECT t.id, t.project_id, t.doc_type, t.name, t.issuer, t.policy_number, t.coverage_amount, \
             t.currency, to_char(t.effective_date, 'YYYY-MM-DD') AS effective_date, \
             to_char(t.expires_at, 'YYYY-MM-DD') AS expires_at, t.notify_days_before, t.status, \
             t.attachment_document_id, t.notes, t.metadata::text AS metadata, t.created_by, ",
            oe_core::moment!("t.created_at"),
            " AS created, ",
            oe_core::moment!("t.updated_at"),
            " AS updated, t.expires_at - (now() AT TIME ZONE 'UTC')::date AS days_until_expiry \
             FROM oe_compliance_docs_doc t "
        )
    };
}

pub(crate) use selected;

async fn documents(ctx: Ctx, _: Principal) -> Outcome {
    let sql = concat!(
        selected!(),
        "WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) \
           AND ($3::text IS NULL OR t.doc_type = $3) ORDER BY t.expires_at"
    );
    let rows: Vec<Document> = sqlx::query_as(sql)
        .bind(ctx.project()?)
        .bind(ctx.query("status"))
        .bind(ctx.query("doc_type"))
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

fn most(ctx: &Ctx) -> Result<i64, Stop> {
    Ok(ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50))
}

async fn expiring(ctx: Ctx, _: Principal) -> Outcome {
    let sql = concat!(
        selected!(),
        "WHERE t.project_id = $1 AND t.status IN ('expiring_soon', 'expired') ORDER BY t.expires_at LIMIT $2"
    );
    let rows: Vec<Document> =
        sqlx::query_as(sql).bind(ctx.project()?).bind(most(&ctx)?).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

async fn document(ctx: Ctx, user: Principal) -> Outcome {
    let row: Document = sqlx::query_as(concat!(selected!(), "WHERE t.id = $1"))
        .bind(ctx.id("doc_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?
        .ok_or(Stop::Forward("Python says what was not found"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}
