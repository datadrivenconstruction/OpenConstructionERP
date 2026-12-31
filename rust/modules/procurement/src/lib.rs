//! Procurement: purchase orders, goods receipts and what was released of retention.

mod decisions;
mod money;
mod order_writes;
mod orders;
mod otif;
mod receipts;
mod requests;
mod requisitions;
mod rollups;

use http::Method;
use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, stored::failed};
use serde::Serialize;
use sqlx::PgExecutor;

const PERMISSION: Option<&str> = Some("procurement.read");

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: PERMISSION, rule: Rule::Shared };
    let by_order = Access::NoProject { permission: PERMISSION, reason: "the handler checks the project of the order" };
    let by_query = Access::NoProject {
        permission: PERMISSION,
        reason: "the handler checks the project named in the query, or that of the order",
    };
    let module = Module::new("procurement")
        .get("list", "/api/v1/procurement/", of_project, State::On, orders::list)
        .reading(|ctx| {
            orders::page(ctx)?;
            orders::search(ctx).map(drop)
        })
        .get(
            "committed_by_position",
            "/api/v1/procurement/project/{project_id}/committed-by-position/",
            of_project,
            State::On,
            rollups::committed,
        )
        .get(
            "schedule_activities",
            "/api/v1/procurement/requisitions/schedule-activities",
            of_project,
            State::On,
            rollups::activities,
        )
        .get(
            "requisition_settings",
            "/api/v1/procurement/requisitions/settings",
            of_project,
            State::On,
            requisitions::settings,
        )
        .get(
            "requisition_coverage",
            "/api/v1/procurement/requisitions/coverage",
            of_project,
            State::On,
            requisitions::coverage,
        )
        .get("requisition_feed", "/api/v1/procurement/requisitions/feed", of_project, State::On, requisitions::feed)
        .get(
            "trace_position",
            "/api/v1/procurement/requisitions/trace/position/{boq_position_id}",
            Access::NoProject { permission: PERMISSION, reason: "the handler checks the project the query names" },
            State::On,
            requisitions::trace_position,
        )
        .get(
            "trace_purchase_order",
            "/api/v1/procurement/requisitions/trace/purchase-order/{po_id}",
            by_order,
            State::On,
            requisitions::trace_order,
        )
        .get("delivery_performance", "/api/v1/procurement/delivery-performance/", of_project, State::On, otif::delivery)
        .get("stats", "/api/v1/procurement/stats/", of_project, State::On, rollups::stats)
        .get("next_number", "/api/v1/procurement/next-number/", of_project, State::On, next_number)
        .get(
            "certificate_types",
            "/api/v1/procurement/certificate-types/",
            Access::Permission("procurement.read"),
            State::On,
            certificate_types,
        )
        .write(
            "delete_goods_receipt_certificate",
            Method::DELETE,
            "/api/v1/procurement/goods-receipts/{gr_id}/certificates/{certificate_id}/",
            Access::NoProject {
                permission: Some("procurement.create"),
                reason: "the handler checks the project of the order behind the receipt",
            },
            State::On,
            receipts::delete_certificate,
        )
        .get("receipts", "/api/v1/procurement/goods-receipts/", by_query, State::On, receipts::list)
        .get("detail", "/api/v1/procurement/{po_id}", by_order, State::On, orders::detail)
        .get("releases", "/api/v1/procurement/{po_id}/retainage-releases/", by_order, State::On, orders::releases);
    receipts::declare(order_writes::declare(decisions::declare(module)))
}

async fn certificate_types(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&*ctx.registry::<serde_json::Value>("tables/certificate_types.json")?)
}

#[derive(Serialize)]
struct Next {
    po_number: String,
}

async fn next_number(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&Next { po_number: next_free(&ctx.pool, ctx.project()?).await? })
}

/// The largest number as a number, so that PO-1000 comes after PO-999.
async fn next_free(db: impl PgExecutor<'_>, project: &str) -> Result<String, Stop> {
    let largest: i64 = sqlx::query_scalar(
        "SELECT COALESCE(max(CAST(substr(po_number, 4) AS integer)), 0)::bigint FROM oe_procurement_po \
          WHERE project_id = $1 AND po_number ~ '^PO-[0-9]+$'",
    )
    .bind(project)
    .fetch_one(db)
    .await
    .map_err(failed)?;
    let next = largest.checked_add(1).ok_or(Stop::Forward("a number beyond counting"))?;
    Ok(format!("PO-{next:03}"))
}
