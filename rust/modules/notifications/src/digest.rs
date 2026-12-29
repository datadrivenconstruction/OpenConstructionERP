//! The settings of the grouped digest: a user's own and those of a project.

use oe_core::{Ctx, Outcome, Principal, Reply, json::texts, moment, text::id};
use serde::Serialize;

const CHANNELS: [&str; 7] = ["email", "inapp", "telegram", "slack", "teams", "discord", "whatsapp"];

#[derive(sqlx::FromRow)]
struct OwnRow {
    enabled: bool,
    frequency: String,
    channels: String,
    send_hour: i32,
    quiet_start: Option<i32>,
    quiet_end: Option<i32>,
    timezone: Option<String>,
    locale: Option<String>,
    ai_summary: bool,
    project_ids: String,
    last_sent_at: Option<String>,
    profile_timezone: Option<String>,
    profile_locale: Option<String>,
}

#[derive(Serialize)]
struct Own {
    enabled: bool,
    frequency: String,
    channels: Vec<String>,
    send_hour: i32,
    quiet_start: Option<i32>,
    quiet_end: Option<i32>,
    timezone: Option<String>,
    locale: Option<String>,
    ai_summary: bool,
    project_ids: Vec<String>,
    last_sent_at: Option<String>,
    profile_timezone: Option<String>,
    profile_locale: Option<String>,
    available_channels: [&'static str; 7],
}

/// Without a saved row the defaults of the Python router apply.
const OWN: &str = concat!(
    "SELECT COALESCE(s.enabled, false) AS enabled, COALESCE(s.frequency, 'daily') AS frequency, ",
    "CASE WHEN s.id IS NULL THEN '[\"email\"]' ELSE s.channels::text END AS channels, ",
    "COALESCE(s.send_hour, 8) AS send_hour, s.quiet_start, s.quiet_end, s.timezone, s.locale, ",
    "COALESCE(s.ai_summary, false) AS ai_summary, COALESCE(s.project_ids::text, '[]') AS project_ids, ",
    moment!("s.last_sent_at"),
    " AS last_sent_at, u.timezone AS profile_timezone, u.locale AS profile_locale ",
    "FROM oe_users_user u LEFT JOIN oe_notification_digest_setting s ON s.user_id = u.id WHERE u.id = $1"
);

pub async fn own(ctx: Ctx, user: Principal) -> Outcome {
    let row: OwnRow = sqlx::query_as(OWN).bind(&user.id).fetch_one(&ctx.pool).await?;
    Reply::json(&Own {
        enabled: row.enabled,
        frequency: row.frequency,
        channels: texts(&row.channels)?,
        send_hour: row.send_hour,
        quiet_start: row.quiet_start,
        quiet_end: row.quiet_end,
        timezone: row.timezone,
        locale: row.locale,
        ai_summary: row.ai_summary,
        project_ids: texts(&row.project_ids)?,
        last_sent_at: row.last_sent_at,
        profile_timezone: row.profile_timezone,
        profile_locale: row.profile_locale,
        available_channels: CHANNELS,
    })
}

#[derive(sqlx::FromRow)]
struct ProjectRow {
    enabled: bool,
    frequency: String,
    send_hour: i32,
    quiet_start: Option<i32>,
    quiet_end: Option<i32>,
    timezone: String,
    locale: String,
    ai_summary: bool,
    integration_ids: String,
    last_sent_at: Option<String>,
}

#[derive(sqlx::FromRow, Serialize)]
struct Connector {
    id: String,
    #[serde(rename = "type")]
    kind: String,
    name: String,
}

#[derive(Serialize)]
struct OfProject<'a> {
    project_id: &'a str,
    enabled: bool,
    frequency: String,
    send_hour: i32,
    quiet_start: Option<i32>,
    quiet_end: Option<i32>,
    timezone: String,
    locale: String,
    ai_summary: bool,
    integration_ids: Vec<String>,
    last_sent_at: Option<String>,
    connectors: Vec<Connector>,
}

const OF_PROJECT: &str = concat!(
    "SELECT COALESCE(s.enabled, false) AS enabled, COALESCE(s.frequency, 'daily') AS frequency, ",
    "COALESCE(s.send_hour, 8) AS send_hour, s.quiet_start, s.quiet_end, COALESCE(s.timezone, 'UTC') AS timezone, ",
    "COALESCE(s.locale, 'en') AS locale, COALESCE(s.ai_summary, false) AS ai_summary, ",
    "COALESCE(s.integration_ids::text, '[]') AS integration_ids, ",
    moment!("s.last_sent_at"),
    " AS last_sent_at FROM (SELECT $1::text AS id) p ",
    "LEFT JOIN oe_notification_project_digest s ON s.project_id = p.id"
);

const CONNECTORS: &str = "\
    SELECT id, integration_type AS kind, name FROM oe_integrations_config \
     WHERE project_id = $1 AND is_active \
       AND integration_type IN ('telegram', 'slack', 'teams', 'discord', 'whatsapp')";

pub async fn of_project(ctx: Ctx, _: Principal) -> Outcome {
    let project_id = ctx.project()?;
    let row: ProjectRow = sqlx::query_as(OF_PROJECT).bind(project_id).fetch_one(&ctx.pool).await?;
    let mut connectors: Vec<Connector> = sqlx::query_as(CONNECTORS).bind(project_id).fetch_all(&ctx.pool).await?;
    for connector in &mut connectors {
        connector.id = id(std::mem::take(&mut connector.id))?;
    }
    Reply::json(&OfProject {
        project_id,
        enabled: row.enabled,
        frequency: row.frequency,
        send_hour: row.send_hour,
        quiet_start: row.quiet_start,
        quiet_end: row.quiet_end,
        timezone: row.timezone,
        locale: row.locale,
        ai_summary: row.ai_summary,
        integration_ids: texts(&row.integration_ids)?,
        last_sent_at: row.last_sent_at,
        connectors,
    })
}
