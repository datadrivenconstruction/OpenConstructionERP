//! Removing a document of the registry. The other changes publish events and stay with Python.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, History, Module, Principal, Refusal, Reply, State, Stop, Written, stored::failed,
};

pub fn declare(module: Module) -> Module {
    module.write(
        "delete_document",
        Method::DELETE,
        "/api/v1/norms-registry/documents/{document_id}",
        Access::Permission("norms_registry.delete"),
        State::On,
        delete_document,
    )
}

/// The clauses, their links and the selections go with the document, by the foreign keys.
async fn delete_document(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("document_id")?;
    // A token that names a tenant never gets here, so only what belongs to none is visible.
    let found: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_norms_registry_document WHERE id = $1 AND tenant_id IS NULL FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    if found.is_none() {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "document_not_found").into());
    }
    sqlx::query("DELETE FROM oe_norms_registry_document WHERE id = $1")
        .bind(id)
        .execute(change.db())
        .await
        .map_err(failed)?;
    let history = History::Silent("Python writes no history for the registry");
    Ok(change.done(Reply::nothing(), history, Events::Silent("nor does it publish an event here")))
}
