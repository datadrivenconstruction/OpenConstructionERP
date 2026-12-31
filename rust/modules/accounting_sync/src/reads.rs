//! The connections, their mappings and sync log, and the tile that counts them. Stored secrets are
//! only asked whether they are there.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask, moment,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;
use time::OffsetDateTime;

use crate::{TaxCode, Template, codes, usable};

pub(crate) fn declare(module: Module) -> Module {
    let read = || Access::NoProject {
        permission: Some("accounting_sync.read"),
        reason: "a connection belongs to the installation",
    };
    module
        .get("sync_status", "/api/v1/accounting-sync/status", read(), State::On, status)
        .get("list_connections", "/api/v1/accounting-sync/connections", read(), State::On, connections)
        .get("get_connection", "/api/v1/accounting-sync/connections/{connection_id}", read(), State::On, connection)
        .get(
            "get_mappings",
            "/api/v1/accounting-sync/connections/{connection_id}/mappings",
            read(),
            State::On,
            mappings,
        )
        .get("sync_log", "/api/v1/accounting-sync/connections/{connection_id}/log", read(), State::On, log)
}

#[derive(FromRow, Serialize)]
struct Connection {
    id: Id,
    name: String,
    provider: String,
    country_code: Option<String>,
    chart_template: String,
    base_currency: String,
    status: String,
    is_sandbox: bool,
    client_id: Option<String>,
    has_client_secret: bool,
    is_authorised: bool,
    external_tenant_id: Option<String>,
    lock_date: Option<String>,
    project_ids: Stored<Vec<String>>,
    settings: Stored<Record>,
    last_sync_at: Option<String>,
    last_sync_status: Option<String>,
    created_at: Option<String>,
}

/// `_out`. `intacct` is the one live provider that needs no consent.
macro_rules! connection {
    ($rest:literal) => {
        concat!(
            "SELECT c.id, c.name, c.provider, c.country_code, c.chart_template, c.base_currency, c.status, \
             c.is_sandbox, c.client_id, COALESCE(c.client_secret_enc, '') <> '' AS has_client_secret, \
             COALESCE(c.tokens_enc, '') <> '' OR c.provider = 'intacct' AS is_authorised, c.external_tenant_id, \
             left(c.lock_date::text, 10) AS lock_date, c.project_ids::text AS project_ids, \
             (SELECT COALESCE(json_object_agg(s.key, s.value), '{}'::json) FROM json_each(c.settings::json) s \
              WHERE s.key !~ 'secret|token')::text AS settings, c.last_sync_at, c.last_sync_status, ",
            moment!("c.created_at"),
            " AS created_at FROM oe_acctsync_connection c ",
            $rest
        )
    };
}

async fn one(ctx: &Ctx) -> Result<Connection, Stop> {
    let found = sqlx::query_as(connection!("WHERE c.id::text = $1"))
        .bind(ctx.id("connection_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    found.ok_or(Stop::Forward("no such connection, which Python says in its own words"))
}

async fn connections(ctx: Ctx, _: Principal) -> Outcome {
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 200)?.unwrap_or(50);
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_acctsync_connection").fetch_one(&ctx.pool).await?;
    let items: Vec<Connection> = sqlx::query_as(connection!("ORDER BY c.name OFFSET $1 LIMIT $2"))
        .bind(offset)
        .bind(limit)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    #[derive(Serialize)]
    struct Listed {
        items: Vec<Connection>,
        total: i64,
        offset: i64,
        limit: i64,
    }
    Reply::json(&Listed { items, total, offset, limit })
}

async fn connection(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&one(&ctx).await?)
}

// ── Mappings ─────────────────────────────────────────────────────────────────

#[derive(FromRow, Serialize)]
struct Account {
    category: String,
    account_code: String,
    account_name: String,
}

#[derive(FromRow, Serialize)]
struct Tax {
    tax_code: String,
    direction: String,
    external_code: String,
    rate_pct: Option<String>,
}

async fn mappings(ctx: Ctx, _: Principal) -> Outcome {
    let found = one(&ctx).await?;
    let country = found.country_code.unwrap_or_default();
    if !country.is_ascii() {
        return Err(Stop::Forward("capitals of another alphabet, which Python writes"));
    }
    let wanted = country.to_ascii_uppercase();
    let accounts: Vec<Account> = sqlx::query_as(
        "SELECT category, account_code, account_name FROM oe_acctsync_account_map WHERE connection_id::text = $1 \
         ORDER BY category",
    )
    .bind(&found.id.0)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let taxes: Vec<Tax> = sqlx::query_as(
        "SELECT tax_code, direction, external_code, rate_pct::text AS rate_pct FROM oe_acctsync_tax_map \
         WHERE connection_id::text = $1 ORDER BY direction, tax_code",
    )
    .bind(&found.id.0)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    #[derive(Serialize)]
    struct Mappings<'a> {
        chart_template: String,
        templates: Vec<Template<'a>>,
        tax_codes: Vec<TaxCode>,
        accounts: Vec<Account>,
        taxes: Vec<Tax>,
    }
    let tax_codes = codes(&wanted, &OffsetDateTime::now_utc().date().to_string());
    Reply::json(&Mappings {
        chart_template: found.chart_template,
        templates: usable(&wanted)?,
        tax_codes,
        accounts,
        taxes,
    })
}

// ── Sync log ─────────────────────────────────────────────────────────────────

#[derive(FromRow, Serialize)]
struct Entry {
    id: Id,
    connection_id: Id,
    project_id: Option<Id>,
    action: String,
    record_type: String,
    record_id: String,
    record_label: String,
    status: String,
    attempt: i32,
    error_reason: Option<String>,
    external_id: Option<String>,
    amount: Option<String>,
    resolved: bool,
    created_at: Option<String>,
}

/// The entries the caller may see: those of no project and of the projects within reach.
macro_rules! visible {
    () => {
        "FROM oe_acctsync_log e WHERE e.connection_id::text = $1 AND ($2::text IS NULL OR e.status = $2) \
         AND ($4::bool OR e.project_id IS NULL OR e.project_id::text IN (SELECT j.id::text FROM oe_projects_project j \
         WHERE j.owner_id::text = $3 OR j.id IN (SELECT t.project_id FROM oe_teams_membership m \
         JOIN oe_teams_team t ON t.id = m.team_id WHERE m.user_id::text = $3) \
         OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
         IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id::text = $3))) "
    };
}

const ENTRIES: &str = concat!(
    "SELECT e.id, e.connection_id, e.project_id, e.action, e.record_type, e.record_id, e.record_label, e.status, \
     e.attempt, e.error_reason, e.external_id, e.amount::text AS amount, e.resolved, ",
    moment!("e.created_at"),
    " AS created_at ",
    visible!(),
    "ORDER BY e.created_at DESC LIMIT $5 OFFSET $6"
);

const ENTRY_COUNT: &str = concat!("SELECT count(*) ", visible!());

async fn log(ctx: Ctx, user: Principal) -> Outcome {
    let status = ask::text(&ctx, "status", 0, 20)?.filter(|status| !status.is_empty());
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(100);
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let found = one(&ctx).await?;
    let total: i64 = sqlx::query_scalar(ENTRY_COUNT)
        .bind(&found.id.0)
        .bind(status)
        .bind(&user.id)
        .bind(user.is_admin())
        .fetch_one(&ctx.pool)
        .await?;
    let items: Vec<Entry> = sqlx::query_as(ENTRIES)
        .bind(&found.id.0)
        .bind(status)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    #[derive(Serialize)]
    struct Log {
        items: Vec<Entry>,
        total: i64,
    }
    Reply::json(&Log { items, total })
}

// ── Status tile ──────────────────────────────────────────────────────────────

#[derive(FromRow, Serialize)]
struct Tile {
    id: Id,
    name: String,
    provider: String,
    status: String,
    last_sync_at: Option<String>,
    last_sync_status: Option<String>,
    success: i64,
    failed: i64,
    open_failures: i64,
}

#[derive(Serialize)]
struct Providers {
    api: [&'static str; 3],
    file: [&'static str; 3],
}

async fn status(ctx: Ctx, _: Principal) -> Outcome {
    let connections: Vec<Tile> = sqlx::query_as(
        "SELECT c.id, c.name, c.provider, c.status, c.last_sync_at, c.last_sync_status, \
         count(e.id) FILTER (WHERE e.status = 'success') AS success, \
         count(e.id) FILTER (WHERE e.status = 'failed') AS failed, \
         count(e.id) FILTER (WHERE e.status = 'failed' AND NOT e.resolved) AS open_failures \
         FROM oe_acctsync_connection c LEFT JOIN oe_acctsync_log e ON e.connection_id = c.id \
         GROUP BY c.id ORDER BY c.name",
    )
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    #[derive(Serialize)]
    struct Status {
        connections: Vec<Tile>,
        open_failures: i64,
        providers: Providers,
    }
    let open_failures = connections.iter().map(|tile| tile.open_failures).sum();
    let providers = Providers { api: ["xero", "qbo", "intacct"], file: ["datev", "journal", "saft"] };
    Reply::json(&Status { connections, open_failures, providers })
}
