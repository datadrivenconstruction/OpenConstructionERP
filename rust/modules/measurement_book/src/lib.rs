//! Measurement book: the dimensions taken on site against the positions of a bill.

mod book;
mod write;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, ask,
    num::Num,
    stored::{Id, failed},
};
use serde::Serialize;
use sqlx::FromRow;

const ENTRY: &str = "/api/v1/measurement-book/entries/{entry_id}";
const PERCENT: &str = "/api/v1/measurement-book/positions/{boq_position_id}/percent";
const CHECK: &str = "/api/v1/measurement-book/entries/{entry_id}/check";

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("measurement_book.read"), rule: Rule::Shared };
    let new = Access::ProjectInBody { permission: Some("measurement_book.write"), rule: Rule::Shared };
    let of_entry = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the entry's project",
    };
    let (write, check) = (of_entry("measurement_book.write"), of_entry("measurement_book.check"));
    Module::new("measurement_book")
        .get("list_entries", "/api/v1/measurement-book/entries/", of_project, State::On, entries)
        .reading(|ctx| ask::id(ctx, "boq_position_id").map(drop))
        .get("list_positions", "/api/v1/measurement-book/positions/", of_project, State::On, book::positions)
        .get("running_bill", "/api/v1/measurement-book/running-bill/", of_project, State::On, book::running_bill)
        .get("validate_book", "/api/v1/measurement-book/validation/", of_project, State::On, book::validation)
        .reading(|ctx| book::threshold(ctx).map(drop))
        .write_body("create_entry", Method::POST, "/api/v1/measurement-book/entries/", new, State::On, write::create)
        .write_body("set_position_percent", Method::POST, PERCENT, new, State::On, write::set_percent)
        .write_body("update_entry", Method::PATCH, ENTRY, write, State::On, write::update)
        .write("delete_entry", Method::DELETE, ENTRY, write, State::On, write::delete)
        .write_body("check_entry", Method::POST, CHECK, check, State::On, write::check)
}

#[derive(Serialize, FromRow)]
struct Entry {
    id: Id,
    project_id: Id,
    boq_position_id: Id,
    entry_date: String,
    location: String,
    description: String,
    length: Option<Num>,
    breadth: Option<Num>,
    height: Option<Num>,
    number: Option<Num>,
    direct_quantity: Option<Num>,
    quantity: Num,
    measured_by: String,
    check_status: String,
    check_quantity: Option<Num>,
    checked_by: Option<String>,
    checked_at: Option<String>,
    bill_ref: Option<String>,
    notes: Option<String>,
}

macro_rules! entry {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.project_id, t.boq_position_id, to_char(t.entry_date, 'YYYY-MM-DD') AS entry_date, \
             t.location, t.description, t.length::text AS length, t.breadth::text AS breadth, \
             t.height::text AS height, t.number::text AS number, t.direct_quantity::text AS direct_quantity, \
             t.quantity::text AS quantity, t.measured_by, t.check_status, t.check_quantity::text AS check_quantity, \
             t.checked_by, ",
            oe_core::moment!("t.checked_at"),
            " AS checked_at, t.bill_ref, t.notes FROM oe_measurement_book_entry t WHERE ",
            $rest
        )
    };
}
use entry;

const ENTRIES: &str =
    entry!("t.project_id = $1 AND ($2::text IS NULL OR t.boq_position_id = $2) ORDER BY t.entry_date, t.created_at");

async fn entries(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Entry> = sqlx::query_as(ENTRIES)
        .bind(ctx.project()?)
        .bind(ask::id(&ctx, "boq_position_id")?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}
