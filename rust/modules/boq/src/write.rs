//! The writes of a bill that publish no event.
//!
//! A refusal that Python translates is forwarded: the transaction is rolled back and Python answers.

use http::Method;
use oe_core::{Access, Change, Events, History, Module, Reply, Rule, State, Stop, Written};

use crate::{
    bill_edits, bill_writes, bills, cards, columns, copy, edit, flags, layouts, markup_writes, position_writes, remove,
    state, templates, versions,
};

/// The project is found through the row in the path, and checked by the handler.
const fn by_row(permission: &'static str) -> Access {
    Access::NoProject {
        permission: Some(permission),
        reason: "a rate card has no project; for the rest the handler checks the project or the owner",
    }
}

pub(crate) fn declare(module: Module) -> Module {
    let update = by_row("boq.update");
    let new_copy = by_row("boq.create");
    let of_project = Access::Project { permission: Some("boq.update"), rule: Rule::Shared };
    // No archived project, as `_verify_project_owner_for_boq`.
    let new_bill = Access::ProjectInBody { permission: Some("boq.create"), rule: Rule::Live };
    let markups = "/api/v1/boq/boqs/{boq_id}/markups/";
    let markup = "/api/v1/boq/boqs/{boq_id}/markups/{markup_id}";
    let bill = "/api/v1/boq/boqs/{boq_id}";
    // The author of a bill removes it without the right, so the handler looks at both.
    let own = Access::NoProject { permission: None, reason: "the handler checks the project and the author" };
    let read =
        Access::NoProject { permission: Some("boq.read"), reason: "the handler leaves out what may not be read" };
    module
        // Off with the register of one project, which it shares its sums with.
        .write_body(
            "list_boqs_by_projects",
            Method::POST,
            "/api/v1/boq/boqs/by-projects/",
            read,
            State::Off,
            bills::by_projects,
        )
        .write_body("create_boq", Method::POST, "/api/v1/boq/boqs/", new_bill, State::On, bill_writes::create)
        .write_body("update_boq", Method::PATCH, bill, update, State::On, bill_writes::update)
        .write("delete_boq", Method::DELETE, bill, own, State::On, bill_writes::delete)
        .write(
            "duplicate_boq",
            Method::POST,
            "/api/v1/boq/boqs/{boq_id}/duplicate/",
            new_copy,
            State::On,
            copy::duplicate,
        )
        .write(
            "create_revision",
            Method::POST,
            "/api/v1/boq/boqs/{boq_id}/create-revision/",
            new_copy,
            State::On,
            copy::revision,
        )
        .write_body(
            "create_section",
            Method::POST,
            "/api/v1/boq/boqs/{boq_id}/sections/",
            update,
            State::On,
            bill_writes::section,
        )
        .write_body("add_markup", Method::POST, markups, update, State::On, markup_writes::add)
        .write_body("update_markup", Method::PATCH, markup, update, State::On, markup_writes::update)
        .write(
            "delete_position",
            Method::DELETE,
            "/api/v1/boq/positions/{position_id}",
            by_row("boq.delete"),
            State::On,
            position_writes::delete,
        )
        .write("delete_markup", Method::DELETE, markup, by_row("boq.delete"), State::On, markup_writes::delete)
        .write_body(
            "update_rate_card",
            Method::PUT,
            "/api/v1/boq/rate-cards/{card_id}",
            by_row("boq.rate_card_edit"),
            State::On,
            cards::update,
        )
        .write_body(
            "create_rate_card_version",
            Method::POST,
            "/api/v1/boq/rate-cards/{card_id}/versions/",
            by_row("boq.rate_card_edit"),
            State::On,
            cards::version,
        )
        .write(
            "review_rate_card",
            Method::POST,
            "/api/v1/boq/rate-cards/{card_id}/review/",
            by_row("boq.rate_card_review"),
            State::On,
            cards::review,
        )
        .write(
            "withdraw_rate_card",
            Method::POST,
            "/api/v1/boq/rate-cards/{card_id}/withdraw/",
            by_row("boq.rate_card_review"),
            State::On,
            cards::withdraw,
        )
        .write_body(
            "review_change_flags",
            Method::POST,
            "/api/v1/boq/boqs/{boq_id}/change-flags/review/",
            update,
            State::On,
            flags::review,
        )
        .write_body(
            "add_custom_column",
            Method::POST,
            "/api/v1/boq/boqs/{boq_id}/columns/",
            update,
            State::On,
            columns::add,
        )
        .write(
            "delete_custom_column",
            Method::DELETE,
            "/api/v1/boq/boqs/{boq_id}/columns/{column_name}",
            update,
            State::On,
            columns::remove,
        )
        .write_body(
            "reorder_positions",
            Method::POST,
            "/api/v1/boq/boqs/{boq_id}/positions/reorder/",
            update,
            State::On,
            columns::reorder,
        )
        .write("unlock_boq", Method::POST, "/api/v1/boq/boqs/{boq_id}/unlock/", update, State::On, state::unlock)
        .write_body(
            "create_snapshot",
            Method::POST,
            "/api/v1/boq/boqs/{boq_id}/snapshots/",
            update,
            State::On,
            state::create_snapshot,
        )
        .write_body(
            "compare_snapshots",
            Method::POST,
            "/api/v1/boq/boqs/{boq_id}/snapshots/compare",
            read,
            State::On,
            versions::compare,
        )
        .write_body(
            "validate_template_body",
            Method::POST,
            "/api/v1/boq/boqs/templates/validate/",
            by_row("boq.read"),
            State::On,
            templates::check,
        )
        .write_body(
            "create_template",
            Method::POST,
            "/api/v1/boq/boqs/templates/",
            by_row("boq.create"),
            State::On,
            templates::create,
        )
        .write_body(
            "update_template",
            Method::PUT,
            "/api/v1/boq/boqs/templates/{template_id}/",
            update,
            State::On,
            templates::update,
        )
        .write(
            "duplicate_template",
            Method::POST,
            "/api/v1/boq/boqs/templates/{template_id}/duplicate/",
            new_copy,
            State::On,
            templates::duplicate,
        )
        .write_body(
            "create_template_from_boq",
            Method::POST,
            "/api/v1/boq/boqs/templates/from-boq/",
            new_copy,
            State::On,
            templates::from_bill,
        )
        .write_rows(
            "replace_variables",
            Method::PUT,
            "/api/v1/boq/boqs/{boq_id}/variables/",
            update,
            State::On,
            bill_edits::replace_variables,
        )
        .write_body(
            "renumber",
            Method::POST,
            "/api/v1/boq/boqs/{boq_id}/renumber/",
            update,
            State::On,
            bill_edits::renumber,
        )
        .write_body("save_layout", Method::POST, "/api/v1/boq/boq-layouts/", update, State::On, layouts::save)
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
