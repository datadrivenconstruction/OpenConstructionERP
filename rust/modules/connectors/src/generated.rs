//! Written by rust/port.py.

use oe_core::{
    Access, Module, Rule, State,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ConnectorSourceOut {
    pub id: Id,
    pub project_id: Id,
    pub kind: String,
    pub name: String,
    pub root_path: String,
    pub enabled: bool,
    pub last_synced_at: Option<String>,
    pub last_result: Option<Stored<Option<Record>>>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ConnectorSourceOut`], from `oe_connectors_source t`.
macro_rules! connector_source_out {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.kind, ",
            "t.name, ",
            "t.root_path, ",
            "t.enabled, ",
            "t.last_synced_at, ",
            "t.last_result::text AS last_result, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use connector_source_out;

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "list_sources",
            "/api/v1/connectors/sources/",
            Access::Project { permission: None, rule: Rule::Shared },
            State::On,
            super::list_sources,
        )
        .get(
            "get_source",
            "/api/v1/connectors/sources/{source_id}",
            Access::NoProject { permission: None, reason: "the handler checks the project of the record" },
            State::On,
            super::get_source,
        )
}
