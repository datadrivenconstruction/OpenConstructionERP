//! The writes of a bill that publish no event, and what they share. `boq_writes` of the port notes
//! what the other writes still need.
//!
//! A refusal that Python translates is forwarded: the transaction is rolled back and Python answers.

use http::Method;
use oe_core::{Access, Change, Events, History, Module, Reply, Rule, State, Stop, Written};

use crate::{edit, remove};

/// The project is found through the row in the path, and checked by the handler.
const fn by_row(permission: &'static str) -> Access {
    Access::NoProject {
        permission: Some(permission),
        reason: "a rate card has no project; for the rest the handler checks the project or the owner",
    }
}

pub(crate) fn declare(module: Module) -> Module {
    let update = by_row("boq.update");
    let of_project = Access::Project { permission: Some("boq.update"), rule: Rule::Shared };
    module
        .write(
            "delete_layout",
            Method::DELETE,
            "/api/v1/boq/boq-layouts/{layout_id}/",
            update,
            State::On,
            remove::layout,
        )
        .write(
            "delete_template",
            Method::DELETE,
            "/api/v1/boq/boqs/templates/{template_id}/",
            update,
            State::On,
            remove::template,
        )
        .write(
            "delete_rate_card",
            Method::DELETE,
            "/api/v1/boq/rate-cards/{card_id}",
            by_row("boq.rate_card_edit"),
            State::On,
            remove::rate_card,
        )
        .write(
            "delete_snapshot",
            Method::DELETE,
            "/api/v1/boq/boqs/{boq_id}/snapshots/{snapshot_id}",
            update,
            State::On,
            remove::snapshot,
        )
        .write(
            "delete_quantity_link",
            Method::DELETE,
            "/api/v1/boq/positions/{position_id}/quantity-links/{link_id}",
            update,
            State::On,
            remove::quantity_link,
        )
        .write_body(
            "move_boq_position",
            Method::POST,
            "/api/v1/boq/boqs/{boq_id}/positions/move/",
            update,
            State::On,
            edit::move_position,
        )
        .write_body(
            "put_pdf_details",
            Method::PUT,
            "/api/v1/boq/projects/{project_id}/pdf-details/",
            of_project,
            State::On,
            edit::pdf_details,
        )
        .write_body(
            "create_rate_card",
            Method::POST,
            "/api/v1/boq/rate-cards/",
            by_row("boq.rate_card_edit"),
            State::On,
            edit::create_rate_card,
        )
}

/// The end of a write that Python records nowhere.
pub(crate) fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("Python writes no activity row for this change");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

/// Stop before a locked bill is changed. The row stays locked until the write ends.
pub(crate) async fn writable(change: &mut Change, bill: &str) -> Result<(), Stop> {
    let locked: Option<bool> = sqlx::query_scalar("SELECT is_locked FROM oe_boq_boq WHERE id = $1 FOR NO KEY UPDATE")
        .bind(bill)
        .fetch_optional(change.db())
        .await?;
    match locked {
        Some(false) => Ok(()),
        _ => Err(Stop::Forward("a bill that is locked or gone")),
    }
}
