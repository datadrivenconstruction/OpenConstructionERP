//! What a concrete member can be linked to: the current drawing sheets and the inspections.

use oe_core::{Ctx, Outcome, Principal, Reply, stored::Id, stored::failed};
use serde::Serialize;

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Sheet {
    id: Id,
    sheet_number: Option<String>,
    sheet_title: Option<String>,
    revision: Option<String>,
}

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Inspection {
    id: Id,
    inspection_number: String,
    title: String,
    status: String,
    result: Option<String>,
    performed_at: Option<String>,
}

#[derive(Serialize)]
struct Options {
    sheets: Vec<Sheet>,
    inspections: Vec<Inspection>,
}

pub(crate) async fn members(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let sheets = sqlx::query_as(
        "SELECT id, sheet_number, sheet_title, revision FROM oe_documents_sheet \
         WHERE project_id = $1 AND is_current ORDER BY sheet_number, page_number, id LIMIT 1000",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let inspections = sqlx::query_as(
        "SELECT id, inspection_number, title, status, result, performed_at FROM oe_cc_inspection \
         WHERE project_id = $1 ORDER BY inspection_number DESC, id LIMIT 1000",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Options { sheets, inspections })
}
