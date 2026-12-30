//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, State, Stop, ask,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct RFIActivityEntry {
    pub id: Id,
    pub actor_id: Option<Id>,
    pub action: String,
    pub from_status: Option<String>,
    pub to_status: Option<String>,
    pub reason: Option<String>,
    pub module: Option<String>,
    pub metadata: Stored<Record>,
    pub created_at: String,
}

/// The columns of [`RFIActivityEntry`], from `oe_activity_log t`.
macro_rules! rfiactivity_entry {
    () => {
        concat!(
            "t.id, ",
            "t.actor_id, ",
            "t.action, ",
            "t.from_status, ",
            "t.to_status, ",
            "t.reason, ",
            "t.module, ",
            "t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at ",
        )
    };
}
pub(crate) use rfiactivity_entry;

#[derive(Debug, Serialize)]
pub struct RFIActivityListResponse {
    pub items: Vec<RFIActivityEntry>,
    pub total: i64,
    pub offset: i64,
    pub limit: i64,
}

/// The query of [`super::get_rfi_activity`].
#[derive(Debug)]
pub struct GetRfiActivity {
    pub limit: i64,
    pub offset: i64,
}

impl GetRfiActivity {
    pub fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self {
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(50),
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
        })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module.get(
        "get_rfi_activity",
        "/api/v1/rfi/{rfi_id}/activity/",
        Access::NoProject { permission: Some("rfi.read"), reason: "the handler checks the project of the record" },
        State::On,
        super::get_rfi_activity,
    )
}
