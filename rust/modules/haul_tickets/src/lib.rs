//! Haul tickets: the ticket register of a project, one ticket, the totals, what is expected today,
//! haulier invoices, rates, materials and settings.

mod findings;
mod registers;
mod tickets;

use oe_core::{Access, Module, PageQuery, Rule, State, Stop, ask};

const PERMISSION: Option<&str> = Some("haul_tickets.read");

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: PERMISSION, rule: Rule::Shared };
    let by_row = Access::NoProject { permission: PERMISSION, reason: "the handler checks the project of the row" };
    let shipped = Access::NoProject { permission: PERMISSION, reason: "a list that ships with the platform" };
    Module::new("haul_tickets")
        .get("list_tickets", "/api/v1/haul-tickets/projects/{project_id}/tickets", of_project, State::On, tickets::list)
        .reading(|ctx| tickets::asked(ctx).map(drop))
        .get("get_ticket", "/api/v1/haul-tickets/tickets/{ticket_id}", by_row, State::On, tickets::detail)
        .get("scan", "/api/v1/haul-tickets/projects/{project_id}/scan", of_project, State::On, tickets::scan)
        .reading(|ctx| tickets::code(ctx).map(drop))
        .get(
            "expected",
            "/api/v1/haul-tickets/projects/{project_id}/expected",
            of_project,
            State::On,
            tickets::expected,
        )
        .reading(|ctx| {
            ask::day(ctx, "day")?;
            paged(ctx, 200).map(drop)
        })
        .get("summary", "/api/v1/haul-tickets/projects/{project_id}/summary", of_project, State::On, tickets::summary)
        .reading(|ctx| tickets::grouping(ctx).map(drop))
        .get(
            "list_invoices",
            "/api/v1/haul-tickets/projects/{project_id}/invoices",
            of_project,
            State::On,
            registers::invoices,
        )
        .reading(|ctx| paged(ctx, 100).map(drop))
        .get("get_invoice", "/api/v1/haul-tickets/invoices/{invoice_id}", by_row, State::On, registers::invoice)
        .get("list_rates", "/api/v1/haul-tickets/projects/{project_id}/rates", of_project, State::On, registers::rates)
        .reading(|ctx| paged(ctx, 200).map(drop))
        .get(
            "list_materials",
            "/api/v1/haul-tickets/projects/{project_id}/materials",
            of_project,
            State::On,
            registers::materials,
        )
        .reading(|ctx| paged(ctx, 200).map(drop))
        .get(
            "get_settings",
            "/api/v1/haul-tickets/projects/{project_id}/settings",
            of_project,
            State::On,
            registers::settings,
        )
        .get("waste_catalogues", "/api/v1/haul-tickets/waste-catalogues", shipped, State::On, registers::catalogues)
}

fn paged(ctx: &oe_core::Ctx, default: i64) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), default, 500)
}
