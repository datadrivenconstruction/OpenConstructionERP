//! Bills of quantities: the reads behind the bill list, the editor and its side panels, and part of
//! its writes.

mod access;
mod bill_edits;
mod bill_writes;
mod bills;
mod branches;
mod cards;
mod columns;
mod composition;
mod copy;
mod edit;
mod feed;
mod flags;
mod guard;
mod insights;
mod layouts;
mod links;
mod log;
mod lookup;
mod markup_writes;
mod markups;
mod panels;
mod position_writes;
mod positions;
mod reads;
mod remove;
mod state;
mod stored;
mod summary;
mod supplier;
mod templates;
mod totals;
mod versions;
mod widgets;
mod write;

use oe_core::bill as money;
use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, State};
use serde::Serialize;

const READ: Access = Access::Permission("boq.read");
/// The project is found through the bill or the line in the path, and checked in `access`.
const BILL: Access =
    Access::NoProject { permission: Some("boq.read"), reason: "the handler checks the project of the bill" };
/// A template has no project; the handler looks for its owner.
const TEMPLATE: Access =
    Access::NoProject { permission: Some("boq.read"), reason: "the handler checks the owner of the template" };
/// The check of `dependencies.verify_project_access`.
const PROJECT_SHARED: Access = Access::Project { permission: Some("boq.read"), rule: Rule::Shared };
const PROJECT: Access = Access::Project { permission: Some("boq.read"), rule: Rule::Live };

#[must_use]
pub fn module() -> Module {
    let module = Module::new("boq")
        .shipped("list_price_analysis_presets", "/api/v1/boq/price-analysis/presets/", READ)
        .get("layouts", "/api/v1/boq/boq-layouts/", READ, State::On, layouts::list)
        .reading(|ctx| layouts::page(ctx).map(drop))
        .get("limits", "/api/v1/boq/limits/", READ, State::On, limits)
        .get("get_template", "/api/v1/boq/boqs/templates/{template_id}/", TEMPLATE, State::On, templates::one)
        .get(
            "get_pdf_details",
            "/api/v1/boq/projects/{project_id}/pdf-details/",
            PROJECT_SHARED,
            State::On,
            edit::read_pdf_details,
        )
        .get("list_trade_template_infos", "/api/v1/boq/boqs/trade-templates/", READ, State::On, panels::trade_templates)
        .get(
            "quantity_history",
            "/api/v1/boq/positions/{position_id}/quantity-history/",
            BILL,
            State::On,
            panels::history,
        )
        .get(
            "list_position_copilot_messages",
            "/api/v1/boq/positions/{position_id}/copilot/",
            BILL,
            State::On,
            panels::copilot,
        )
        .get("list", "/api/v1/boq/boqs/", PROJECT, State::Off, bills::list)
        .get("detail", "/api/v1/boq/boqs/{boq_id}", BILL, State::Off, bills::detail)
        .get("structured", "/api/v1/boq/boqs/{boq_id}/structured/", BILL, State::Off, bills::structured)
        .get("statistics", "/api/v1/boq/boqs/{boq_id}/statistics/", BILL, State::Off, bills::statistics)
        .get("markups", "/api/v1/boq/boqs/{boq_id}/markups/", BILL, State::On, markups::list)
        .get("list_snapshots", "/api/v1/boq/boqs/{boq_id}/snapshots/", BILL, State::On, versions::list)
        .get("get_snapshot", "/api/v1/boq/boqs/{boq_id}/snapshots/{snapshot_id}", BILL, State::On, versions::one)
        .get("list_exchange_reports", "/api/v1/boq/boqs/{boq_id}/exchange-reports/", BILL, State::On, versions::reports)
        .get(
            "get_exchange_report",
            "/api/v1/boq/boqs/{boq_id}/exchange-reports/{report_id}/",
            BILL,
            State::On,
            versions::report,
        )
        .get("list_rate_cards", "/api/v1/boq/rate-cards/", READ, State::On, cards::list)
        .get("client_view", "/api/v1/boq/boqs/{boq_id}/client-view/", BILL, State::On, widgets::client_view)
        .get(
            "get_classification",
            "/api/v1/boq/boqs/{boq_id}/classification/",
            BILL,
            State::On,
            insights::classification,
        )
        .get(
            "get_cost_breakdown",
            "/api/v1/boq/boqs/{boq_id}/cost-breakdown/",
            BILL,
            State::On,
            insights::cost_breakdown,
        )
        .get("compare_boqs", "/api/v1/boq/boqs/{boq_id}/compare/{other_id}", BILL, State::On, insights::compare)
        .get(
            "get_resource_summary",
            "/api/v1/boq/boqs/{boq_id}/resource-summary/",
            BILL,
            State::On,
            summary::resource_summary,
        )
        .get("get_line_items", "/api/v1/boq/line-items/", PROJECT_SHARED, State::On, widgets::line_items)
        .get("get_anomalies", "/api/v1/boq/anomalies/", PROJECT_SHARED, State::On, widgets::anomalies)
        .get(
            "compare_branches",
            "/api/v1/boq/boqs/{boq_id}/branches/compare/{other_id}",
            BILL,
            State::On,
            branches::compare,
        )
        .get(
            "get_suggested_supplier",
            "/api/v1/boq/positions/{position_id}/suggested-supplier",
            BILL,
            State::On,
            supplier::suggested,
        )
        .get("change_flags", "/api/v1/boq/boqs/{boq_id}/change-flags/", BILL, State::On, flags::list)
        .get("change_flag_summary", "/api/v1/boq/boqs/{boq_id}/change-flags/summary/", BILL, State::On, flags::summary)
        .get("columns", "/api/v1/boq/boqs/{boq_id}/columns/", BILL, State::On, bills::columns)
        .get("variables", "/api/v1/boq/boqs/{boq_id}/variables/", BILL, State::On, bills::variables)
        .get("activity", "/api/v1/boq/boqs/{boq_id}/activity/", BILL, State::On, feed::of_bill)
        .get("quantity_links", "/api/v1/boq/boqs/{boq_id}/quantity-links/", BILL, State::On, links::of_bill)
        .get("position", "/api/v1/boq/positions/{position_id}", BILL, State::On, positions::detail)
        .get("composition", "/api/v1/boq/positions/{position_id}/composition/", BILL, State::On, composition::check)
        .get("same_code", "/api/v1/boq/positions/{position_id}/links/", BILL, State::On, links::same_code)
        .get(
            "position_quantity_links",
            "/api/v1/boq/positions/{position_id}/quantity-links/",
            BILL,
            State::On,
            links::of_position,
        )
        .get("project_activity", "/api/v1/boq/projects/{project_id}/activity/", PROJECT, State::On, feed::of_project)
        .get(
            "resource_by_code",
            "/api/v1/boq/projects/{project_id}/resource-by-code/",
            PROJECT,
            State::On,
            lookup::resource,
        )
        .get("get_cost_rollup", "/api/v1/boq/cost-rollup/", PROJECT_SHARED, State::On, reads::cost_rollup)
        .get("get_abc_report", "/api/v1/boq/boqs/{boq_id}/abc-report/", BILL, State::On, reads::abc)
        .get("get_branch_tree", "/api/v1/boq/boqs/{boq_id}/branches/", BILL, State::On, reads::branch_tree)
        .get("get_revision_lineage", "/api/v1/boq/boqs/{boq_id}/revisions/", BILL, State::On, reads::lineage);
    write::declare(module)
}

#[derive(Serialize)]
struct Limits {
    max_nesting_depth: u8,
}

async fn limits(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&Limits { max_nesting_depth: 8 })
}
