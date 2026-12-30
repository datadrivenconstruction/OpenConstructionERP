//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, State, Stop, ask,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct WebhookSourceResponse {
    pub id: Id,
    pub name: String,
    pub slug: String,
    pub auth_method: String,
    pub project_id: Option<String>,
    pub ip_allowlist: Stored<Vec<String>>,
    pub is_active: bool,
    pub rate_limit_per_min: i32,
    pub default_lead_source: String,
    pub created_by: Option<Id>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`WebhookSourceResponse`], from `oe_webhook_leads_source t`.
macro_rules! webhook_source_response {
    () => {
        concat!(
            "t.id, ",
            "t.name, ",
            "t.slug, ",
            "t.auth_method, ",
            "t.project_id, ",
            "t.ip_allowlist::text AS ip_allowlist, ",
            "t.is_active, ",
            "t.rate_limit_per_min, ",
            "t.default_lead_source, ",
            "t.created_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use webhook_source_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct WebhookLogResponse {
    pub id: Id,
    pub source_id: Option<Id>,
    pub source_slug: String,
    pub received_at: Option<String>,
    pub remote_ip: String,
    pub status: String,
    pub http_status: i32,
    pub payload: Stored<Record>,
    pub error_message: String,
    pub created_lead_id: Option<Id>,
    pub created_at: String,
}

/// The columns of [`WebhookLogResponse`], from `oe_webhook_leads_log t`.
macro_rules! webhook_log_response {
    () => {
        concat!(
            "t.id, ",
            "t.source_id, ",
            "t.source_slug, ",
            "t.received_at, ",
            "t.remote_ip, ",
            "t.status, ",
            "t.http_status, ",
            "t.payload::text AS payload, ",
            "t.error_message, ",
            "t.created_lead_id, ",
            oe_core::moment!("t.created_at"),
            " AS created_at ",
        )
    };
}
pub(crate) use webhook_log_response;

/// The query of [`super::list_sources`].
#[derive(Debug)]
pub struct ListSources {
    pub is_active: Option<bool>,
    pub offset: i64,
    pub limit: i64,
}

impl ListSources {
    pub fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self {
            is_active: ask::flag(ctx, "is_active")?,
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50),
        })
    }
}

/// The query of [`super::list_logs`].
#[derive(Debug)]
pub struct ListLogs<'a> {
    pub source_id: Option<&'a str>,
    pub status: Option<&'a str>,
    pub offset: i64,
    pub limit: i64,
}

impl<'a> ListLogs<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            source_id: ask::id(ctx, "source_id")?,
            status: ask::text(ctx, "status", 0, usize::MAX)?,
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50),
        })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "list_sources",
            "/api/v1/webhook-leads/sources/",
            Access::Permission("webhook_leads.read"),
            State::On,
            super::list_sources,
        )
        .get(
            "list_logs",
            "/api/v1/webhook-leads/logs/",
            Access::Permission("webhook_leads.read"),
            State::On,
            super::list_logs,
        )
}
