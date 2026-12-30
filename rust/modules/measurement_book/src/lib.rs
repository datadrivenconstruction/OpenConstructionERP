//! Measurement book: the dimensions taken on site against the positions of a bill.

mod book;

use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, ask, moment,
    stored::{Id, failed},
};
use serde::Serialize;
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("measurement_book.read"), rule: Rule::Shared };
    Module::new("measurement_book")
        .get("list_entries", "/api/v1/measurement-book/entries/", of_project, State::On, entries)
        .reading(|ctx| ask::id(ctx, "boq_position_id").map(drop))
        .get("list_positions", "/api/v1/measurement-book/positions/", of_project, State::On, book::positions)
        .get("running_bill", "/api/v1/measurement-book/running-bill/", of_project, State::On, book::running_bill)
        .get("validate_book", "/api/v1/measurement-book/validation/", of_project, State::On, book::validation)
        .reading(|ctx| book::threshold(ctx).map(drop))
}

#[derive(Serialize, FromRow)]
struct Entry {
    id: Id,
    project_id: Id,
    boq_position_id: Id,
    entry_date: String,
    location: String,
    description: String,
    length: Option<Money>,
    breadth: Option<Money>,
    height: Option<Money>,
    number: Option<Money>,
    direct_quantity: Option<Money>,
    quantity: Money,
    measured_by: String,
    check_status: String,
    check_quantity: Option<Money>,
    checked_by: Option<String>,
    checked_at: Option<String>,
    bill_ref: Option<String>,
    notes: Option<String>,
}

const ENTRIES: &str = concat!(
    "SELECT t.id, t.project_id, t.boq_position_id, to_char(t.entry_date, 'YYYY-MM-DD') AS entry_date, \
     t.location, t.description, t.length, t.breadth, t.height, t.number, t.direct_quantity, t.quantity, \
     t.measured_by, t.check_status, t.check_quantity, t.checked_by, ",
    moment!("t.checked_at"),
    " AS checked_at, t.bill_ref, t.notes FROM oe_measurement_book_entry t \
     WHERE t.project_id = $1 AND ($2::text IS NULL OR t.boq_position_id = $2) \
     ORDER BY t.entry_date, t.created_at"
);

async fn entries(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Entry> = sqlx::query_as(ENTRIES)
        .bind(ctx.project()?)
        .bind(ask::id(&ctx, "boq_position_id")?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}
