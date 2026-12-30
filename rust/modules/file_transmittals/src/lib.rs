//! The list of file transmittals of a project with its counts.

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State,
    stored::{Id, failed},
};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let read = Access::Project { permission: Some("file_transmittals.read"), rule: Rule::Shared };
    let write = Access::NoProject {
        permission: Some("file_transmittals.write"),
        reason: "the handler checks the project of the transmittal",
    };
    Module::new("file_transmittals")
        .get("list_transmittals", "/api/v1/file-transmittals/", read, State::On, list)
        .write_body(
            "add_recipient",
            Method::POST,
            "/api/v1/file-transmittals/{transmittal_id}/recipients/",
            write,
            State::On,
            write::add_recipient,
        )
        .write(
            "remove_item",
            Method::DELETE,
            "/api/v1/file-transmittals/{transmittal_id}/items/{item_id}/",
            write,
            State::On,
            write::remove_item,
        )
}

#[derive(sqlx::FromRow, Serialize)]
struct Transmittal {
    id: Id,
    project_id: Id,
    number: String,
    subject: String,
    reason_code: String,
    sender_id: Option<Id>,
    sent_at: String,
    status: String,
    item_count: i64,
    recipient_count: i64,
    acknowledged_count: i64,
    created_at: String,
    updated_at: String,
}

async fn list(ctx: Ctx, _: Principal) -> Outcome {
    // A transmittal without a send date is refused by the Python model; the row fails here too.
    let rows: Vec<Transmittal> = sqlx::query_as(concat!(
        "SELECT t.id, t.project_id, t.number, t.subject, t.reason_code, t.sender_id, ",
        oe_core::moment!("t.sent_at"),
        " AS sent_at, t.status, ",
        "(SELECT count(*) FROM oe_file_transmittal_item i WHERE i.transmittal_id = t.id) AS item_count, ",
        "(SELECT count(*) FROM oe_file_transmittal_recipient r WHERE r.transmittal_id = t.id) AS recipient_count, ",
        "(SELECT count(r.acknowledged_at) FROM oe_file_transmittal_recipient r WHERE r.transmittal_id = t.id) ",
        "AS acknowledged_count, ",
        oe_core::moment!("t.created_at"),
        " AS created_at, ",
        oe_core::moment!("t.updated_at"),
        " AS updated_at FROM oe_file_transmittal t WHERE t.project_id::text = $1 ORDER BY t.created_at DESC"
    ))
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

// Last, so that the macros above are in scope.
mod write;
