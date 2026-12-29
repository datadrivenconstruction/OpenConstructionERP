//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, Money, State, Stop, ask,
    stored::{Id, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct AccountResponse {
    pub id: Id,
    pub name: String,
    pub industry: Option<String>,
    pub size_category: String,
    pub country: Option<String>,
    pub website: Option<String>,
    pub primary_contact_id: Option<Id>,
    pub description: String,
    pub status: String,
    pub owner_user_id: Option<Id>,
    pub tags: Stored<Vec<String>>,
    pub account_type: Option<String>,
    pub market_segment: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`AccountResponse`], from `oe_crm_account t`.
macro_rules! account_response {
    () => {
        concat!(
            "t.id, ",
            "t.name, ",
            "t.industry, ",
            "t.size_category, ",
            "t.country, ",
            "t.website, ",
            "t.primary_contact_id, ",
            "t.description, ",
            "t.status, ",
            "t.owner_user_id, ",
            "t.tags::text AS tags, ",
            "t.account_type, ",
            "t.market_segment, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use account_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct ActivityResponse {
    pub id: Id,
    pub owner_user_id: Option<Id>,
    pub account_id: Option<Id>,
    pub opportunity_id: Option<Id>,
    pub lead_id: Option<Id>,
    pub assigned_user_id: Option<Id>,
    pub kind: String,
    pub subject: String,
    pub body: String,
    pub due_at: Option<String>,
    pub completed_at: Option<String>,
    pub outcome: Option<String>,
    pub external_calendar_event_id: Option<String>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`ActivityResponse`], from `oe_crm_activity t`.
macro_rules! activity_response {
    () => {
        concat!(
            "t.id, ",
            "t.owner_user_id, ",
            "t.account_id, ",
            "t.opportunity_id, ",
            "t.lead_id, ",
            "t.assigned_user_id, ",
            "t.kind, ",
            "t.subject, ",
            "t.body, ",
            "t.due_at, ",
            "t.completed_at, ",
            "t.outcome, ",
            "t.external_calendar_event_id, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use activity_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct OpportunityResponse {
    pub id: Id,
    pub account_id: Id,
    pub title: String,
    pub description: String,
    pub estimated_value: Money,
    pub currency: String,
    pub expected_close_date: Option<String>,
    pub probability_percent: i32,
    pub stage_id: Id,
    pub weighted_value: Money,
    pub source: String,
    pub owner_user_id: Option<Id>,
    pub status: String,
    pub won_at: Option<String>,
    pub lost_at: Option<String>,
    pub lost_reason_code: Option<String>,
    pub notes: String,
    pub primary_contact_id: Option<Id>,
    pub project_id: Option<Id>,
    pub competitor_names: Stored<Vec<String>>,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`OpportunityResponse`], from `oe_crm_opportunity t`.
macro_rules! opportunity_response {
    () => {
        concat!(
            "t.id, ",
            "t.account_id, ",
            "t.title, ",
            "t.description, ",
            "t.estimated_value, ",
            "t.currency, ",
            "t.expected_close_date, ",
            "t.probability_percent, ",
            "t.stage_id, ",
            "t.weighted_value, ",
            "t.source, ",
            "t.owner_user_id, ",
            "t.status, ",
            "t.won_at, ",
            "t.lost_at, ",
            "t.lost_reason_code, ",
            "t.notes, ",
            "t.primary_contact_id, ",
            "t.project_id, ",
            "t.competitor_names::text AS competitor_names, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use opportunity_response;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct WinLossReasonResponse {
    pub id: Id,
    pub code: String,
    pub label: String,
    pub category: String,
    pub is_win_reason: bool,
    pub is_loss_reason: bool,
    pub created_at: String,
    pub updated_at: String,
}

/// The columns of [`WinLossReasonResponse`], from `oe_crm_win_loss_reason t`.
macro_rules! win_loss_reason_response {
    () => {
        concat!(
            "t.id, ",
            "t.code, ",
            "t.label, ",
            "t.category, ",
            "t.is_win_reason, ",
            "t.is_loss_reason, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use win_loss_reason_response;

/// The query of [`super::list_accounts`].
#[derive(Debug)]
pub struct ListAccounts<'a> {
    pub industry: Option<&'a str>,
    pub owner_user_id: Option<&'a str>,
    pub status: Option<&'a str>,
    pub offset: i64,
    pub limit: i64,
}

impl<'a> ListAccounts<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            industry: ask::text(ctx, "industry", 0, usize::MAX)?,
            owner_user_id: ask::id(ctx, "owner_user_id")?,
            status: ask::text(ctx, "status", 0, usize::MAX)?,
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50),
        })
    }
}

/// The query of [`super::list_activities`].
#[derive(Debug)]
pub struct ListActivities<'a> {
    pub owner_user_id: Option<&'a str>,
    pub opportunity_id: Option<&'a str>,
    pub account_id: Option<&'a str>,
    pub lead_id: Option<&'a str>,
    pub kind: Option<&'a str>,
    pub due_before: Option<&'a str>,
    pub offset: i64,
    pub limit: i64,
}

impl<'a> ListActivities<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            owner_user_id: ask::id(ctx, "owner_user_id")?,
            opportunity_id: ask::id(ctx, "opportunity_id")?,
            account_id: ask::id(ctx, "account_id")?,
            lead_id: ask::id(ctx, "lead_id")?,
            kind: ask::text(ctx, "kind", 0, usize::MAX)?,
            due_before: ask::text(ctx, "due_before", 0, usize::MAX)?,
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50),
        })
    }
}

/// The query of [`super::list_opportunities`].
#[derive(Debug)]
pub struct ListOpportunities<'a> {
    pub owner_user_id: Option<&'a str>,
    pub stage_id: Option<&'a str>,
    pub status: Option<&'a str>,
    pub account_id: Option<&'a str>,
    pub offset: i64,
    pub limit: i64,
}

impl<'a> ListOpportunities<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            owner_user_id: ask::id(ctx, "owner_user_id")?,
            stage_id: ask::id(ctx, "stage_id")?,
            status: ask::text(ctx, "status", 0, usize::MAX)?,
            account_id: ask::id(ctx, "account_id")?,
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50),
        })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get("list_accounts", "/api/v1/crm/accounts/", Access::Permission("crm.read"), State::On, super::list_accounts)
        .get(
            "get_account",
            "/api/v1/crm/accounts/{account_id}",
            Access::NoProject { permission: Some("crm.read"), reason: "the record belongs to no project" },
            State::On,
            super::get_account,
        )
        .get(
            "list_activities",
            "/api/v1/crm/activities/",
            Access::Permission("crm.read"),
            State::On,
            super::list_activities,
        )
        .get(
            "list_opportunities",
            "/api/v1/crm/opportunities/",
            Access::Permission("crm.read"),
            State::On,
            super::list_opportunities,
        )
        .get(
            "list_reasons",
            "/api/v1/crm/win-loss-reasons/",
            Access::Permission("crm.read"),
            State::On,
            super::list_reasons,
        )
}
