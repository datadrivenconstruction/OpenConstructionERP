//! Finance: earned value snapshots, the chart of accounts, accounting connectors and the invoice
//! inbox, the invoice and payment
//! lists and the plain writes of the ledger. Files, sheets and approvals stay with Python.

mod aged;
mod books;
mod committed;
mod dashboard;
mod inbox;
mod invoices;
mod ledger;
mod lists;
pub mod payments;
pub mod posting;
mod reads;
mod runs;
mod write_more;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::json;
use sha1::{Digest, Sha1};
use sqlx::FromRow;

const MISSING: Stop = Stop::Forward("Python words this refusal");

#[must_use]
pub fn module() -> Module {
    let by = |permission, reason| Access::NoProject { permission: Some(permission), reason };
    let record = "the handler checks the project the record belongs to";
    let named = "the handler checks the project when one is named";
    let connector = by("finance.connector.read", record);
    let mailbox = Access::Project { permission: Some("finance.capture.configure"), rule: Rule::Shared };
    let module = write_more::declare(Module::new("finance"))
        .get("list_evm_snapshots", "/api/v1/finance/evm/", by("finance.read", named), State::On, snapshots)
        .get("list_ledger_accounts", "/api/v1/finance/gaap/accounts", by("finance.gl.read", named), State::On, accounts)
        .get("get_connector_log", "/api/v1/finance/connectors/logs/{log_id}/", connector, State::On, sync_log)
        .get("get_connector", "/api/v1/finance/connectors/{config_id}/", connector, State::On, config)
        .get("intake_info", "/api/v1/finance/inbox/intake/info", by("finance.capture.read", named), State::On, intake)
        .get("get_mailbox", "/api/v1/finance/inbox/mailbox", mailbox, State::On, mailbox_settings)
        .get(
            "read_invoice_tr_einvoice_fields",
            "/api/v1/finance/invoices/{invoice_id}/einvoice/tr",
            by("finance.read", record),
            State::On,
            tr_fields,
        );
    let module = reads::routes(module);
    let module = books::routes(module);
    let module = lists::routes(module);
    let module = ledger::routes(module);
    let module = runs::routes(module);
    let module = aged::routes(module);
    let module = committed::routes(module);
    let module = dashboard::routes(module);
    let module = payments::routes(module);
    let module = inbox::routes(module);
    let module = invoices::routes(module);
    posting::routes(module)
}

/// The project named in the query, checked.
async fn named<'a>(ctx: &'a Ctx, user: &Principal) -> Result<Option<&'a str>, Stop> {
    let project = ask::id(ctx, "project_id")?;
    if let Some(project) = project {
        projects::check(&ctx.pool, project, user, Rule::Shared).await?;
    }
    Ok(project)
}

#[derive(Serialize, FromRow)]
struct Snapshot {
    id: Id,
    project_id: Id,
    snapshot_date: String,
    bac: String,
    pv: String,
    ev: String,
    ac: String,
    sv: String,
    cv: String,
    spi: String,
    cpi: String,
    eac: String,
    vac: String,
    etc: String,
    tcpi: String,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

/// `$1` the named project; without one `$2` the caller and `$3` whether an administrator.
const SNAPSHOTS: &str = concat!(
    "SELECT s.id, s.project_id, s.snapshot_date, s.bac, s.pv, s.ev, s.ac, s.sv, s.cv, s.spi, s.cpi, s.eac, ",
    "s.vac, s.etc, s.tcpi, s.metadata::text AS metadata, ",
    moment!("s.created_at"),
    " AS created_at, ",
    moment!("s.updated_at"),
    " AS updated_at FROM oe_finance_evm_snapshot s WHERE CASE WHEN $1::text IS NOT NULL THEN s.project_id = $1 ",
    "ELSE $3 OR s.project_id IN (SELECT j.id FROM oe_projects_project j WHERE j.owner_id = $2 ",
    "OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id ",
    "WHERE m.user_id = $2) ",
    "OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) ",
    "IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $2)) END ",
    "ORDER BY s.snapshot_date DESC, s.created_at DESC"
);

async fn snapshots(ctx: Ctx, user: Principal) -> Outcome {
    let project = named(&ctx, &user).await?;
    let items: Vec<Snapshot> = sqlx::query_as(SNAPSHOTS)
        .bind(project)
        .bind(&user.id)
        .bind(user.is_admin())
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let total = items.len();
    Reply::json(&json!({ "items": items, "total": total }))
}

#[derive(Serialize, FromRow)]
struct Account {
    id: Id,
    project_id: Option<Id>,
    account_code: String,
    name: String,
    account_type: String,
    normal_balance: String,
    parent_id: Option<Id>,
    statement_section: Option<String>,
    is_cash: bool,
    is_active: bool,
    currency_code: String,
    created_at: String,
    updated_at: String,
}

/// `SELECT` of ledger accounts from `a`, with what follows it.
macro_rules! ledger_accounts {
    ($($tail:literal),+) => {
        concat!(
            "SELECT a.id, a.project_id, a.account_code, a.name, a.account_type, a.normal_balance, a.parent_id, ",
            "a.statement_section, a.is_cash, a.is_active, a.currency_code, ",
            moment!("a.created_at"),
            " AS created_at, ",
            moment!("a.updated_at"),
            " AS updated_at FROM oe_finance_ledger_account a ",
            $($tail),+
        )
    };
}

const ACCOUNTS: &str = ledger_accounts!(
    "WHERE ($1::text IS NULL OR a.project_id = $1 OR a.project_id IS NULL) ",
    "AND ($2::text IS NULL OR a.account_type = $2) AND (NOT $3 OR a.is_active) ORDER BY a.account_code"
);

const LEDGER_ACCOUNT: &str = ledger_accounts!("WHERE a.id = $1");

async fn accounts(ctx: Ctx, user: Principal) -> Outcome {
    let project = named(&ctx, &user).await?;
    // The books of every project at once are the administrator's.
    if project.is_none() && !user.is_admin() {
        return Err(MISSING);
    }
    let active = ask::flag(&ctx, "active_only")?.unwrap_or(false);
    let items: Vec<Account> = sqlx::query_as(ACCOUNTS)
        .bind(project)
        .bind(ctx.query("account_type"))
        .bind(active)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let total = items.len();
    Reply::json(&json!({ "items": items, "total": total }))
}

#[derive(Serialize, FromRow)]
struct Config {
    id: Id,
    project_id: Option<Id>,
    name: String,
    connector_type: String,
    direction: String,
    is_active: bool,
    auto_push: bool,
    auto_push_events: Stored<Vec<String>>,
    settings: Stored<Record>,
    has_credentials: bool,
    last_sync_at: Option<String>,
    last_sync_status: Option<String>,
    created_at: String,
    updated_at: String,
}

const CONFIG: &str = concat!(
    "SELECT c.id, c.project_id, c.name, c.connector_type, c.direction, c.is_active, c.auto_push, ",
    "COALESCE(NULLIF(c.auto_push_events::text, 'null'), '[]') AS auto_push_events, ",
    "COALESCE(NULLIF(c.settings::text, 'null'), '{}') AS settings, ",
    "COALESCE(c.credentials <> '', false) AS has_credentials, c.last_sync_at, c.last_sync_status, ",
    moment!("c.created_at"),
    " AS created_at, ",
    moment!("c.updated_at"),
    " AS updated_at FROM oe_finance_connector_config c WHERE c.id = $1"
);

/// A record of a project is read by those who may open it.
async fn guard(ctx: &Ctx, project: Option<&Id>, user: &Principal) -> Result<(), Stop> {
    match project {
        Some(project) => projects::check(&ctx.pool, &project.0, user, Rule::Shared).await,
        None => Ok(()),
    }
}

async fn config(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Config> =
        sqlx::query_as(CONFIG).bind(ctx.id("config_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(MISSING)?;
    guard(&ctx, row.project_id.as_ref(), &user).await?;
    Reply::json(&row)
}

#[derive(Serialize, FromRow)]
struct SyncLog {
    id: Id,
    connector_config_id: Id,
    project_id: Option<Id>,
    direction: String,
    trigger: String,
    triggered_by_event: Option<String>,
    status: String,
    is_dry_run: bool,
    records_in: i32,
    records_out: i32,
    file_keys: Stored<Vec<String>>,
    warnings: Stored<Vec<String>>,
    errors: Stored<Vec<String>>,
    details: Stored<Record>,
    job_run_id: Option<Id>,
    started_at: String,
    finished_at: Option<String>,
    created_at: String,
    updated_at: String,
}

const SYNC_LOG: &str = concat!(
    "SELECT l.id, l.connector_config_id, l.project_id, l.direction, l.trigger, l.triggered_by_event, l.status, ",
    "l.is_dry_run, l.records_in, l.records_out, ",
    "COALESCE(NULLIF(l.file_keys::text, 'null'), '[]') AS file_keys, ",
    "COALESCE(NULLIF(l.warnings::text, 'null'), '[]') AS warnings, ",
    "COALESCE(NULLIF(l.errors::text, 'null'), '[]') AS errors, ",
    "COALESCE(NULLIF(l.details::text, 'null'), '{}') AS details, l.job_run_id, l.started_at, l.finished_at, ",
    moment!("l.created_at"),
    " AS created_at, ",
    moment!("l.updated_at"),
    " AS updated_at FROM oe_finance_sync_log l WHERE l.id = $1"
);

async fn sync_log(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<SyncLog> =
        sqlx::query_as(SYNC_LOG).bind(ctx.id("log_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(MISSING)?;
    guard(&ctx, row.project_id.as_ref(), &user).await?;
    Reply::json(&row)
}

async fn intake(ctx: Ctx, user: Principal) -> Outcome {
    let project = named(&ctx, &user).await?.ok_or(Stop::Forward("the address of the whole server is a setting"))?;
    let address: Option<String> =
        sqlx::query_scalar("SELECT intake_address FROM oe_finance_invoice_mailbox WHERE project_id = $1")
            .bind(project)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let address = address.filter(|a| !a.is_empty()).ok_or(Stop::Forward("the server's own address is a setting"))?;
    Reply::json(&json!({ "address": address }))
}

#[derive(Serialize, FromRow)]
struct Mailbox {
    project_id: Option<Id>,
    enabled: bool,
    host: String,
    port: i32,
    use_ssl: bool,
    username: String,
    has_password: bool,
    folder: String,
    processed_folder: String,
    intake_address: String,
    last_polled_at: Option<String>,
    last_error: Option<String>,
}

const MAILBOX: &str = "SELECT b.project_id, b.enabled, b.host, b.port, b.use_ssl, b.username, \
    COALESCE(b.password_encrypted <> '', false) AS has_password, b.folder, b.processed_folder, b.intake_address, \
    b.last_polled_at, b.last_error FROM oe_finance_invoice_mailbox b WHERE b.project_id = $1";

async fn mailbox_settings(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let row: Option<Mailbox> = sqlx::query_as(MAILBOX).bind(project).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row.unwrap_or_else(|| Mailbox {
        project_id: Some(Id(project.to_owned())),
        enabled: false,
        host: String::new(),
        port: 993,
        use_ssl: true,
        username: String::new(),
        has_password: false,
        folder: "INBOX".to_owned(),
        processed_folder: String::new(),
        intake_address: String::new(),
        last_polled_at: None,
        last_error: None,
    }))
}

/// `einvoice.tr_mapper.TR_UUID_NAMESPACE`.
const TR_NAMESPACE: [u8; 16] =
    [0x6f, 0x1d, 0x0c, 0x52, 0x7a, 0x3e, 0x5b, 0x0e, 0x9c, 0x41, 0x2d, 0x8e, 0x4f, 0x6a, 0x1b, 0x70];

/// `uuid5(namespace, name)`.
fn uuid5(name: &str) -> String {
    let digest = Sha1::new().chain_update(TR_NAMESPACE).chain_update(name.as_bytes()).finalize();
    let mut bytes = [0_u8; 16];
    bytes.copy_from_slice(&digest[..16]);
    bytes[6] = (bytes[6] & 0x0f) | 0x50;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    let hex: String = bytes.iter().map(|b| format!("{b:02x}")).collect();
    format!("{}-{}-{}-{}-{}", &hex[..8], &hex[8..12], &hex[12..16], &hex[16..20], &hex[20..])
}

#[derive(FromRow)]
struct Invoice {
    project_id: Id,
    source_claim_id: Option<Id>,
    block: bool,
}

async fn tr_fields(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("invoice_id")?;
    let invoice: Invoice = sqlx::query_as(
        "SELECT i.project_id, i.source_claim_id, \
         COALESCE(json_typeof(i.metadata::json -> 'einvoice' -> 'tr') <> 'null', false) AS block \
         FROM oe_finance_invoice i WHERE i.id = $1",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?
    .ok_or(MISSING)?;
    projects::check(&ctx.pool, &invoice.project_id.0, &user, Rule::Shared).await?;
    // A stored block is validated field by field, which is Python's model.
    if invoice.block {
        return Err(Stop::Forward("a stored block is read by Python's model"));
    }
    let lines: Vec<Id> = sqlx::query_scalar("SELECT id FROM oe_finance_invoice_item WHERE invoice_id = $1")
        .bind(id)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let (kind, source) = match &invoice.source_claim_id {
        Some(claim) => ("progress_claim", claim.0.as_str()),
        None => ("invoice", id),
    };
    Reply::json(&json!({
        "invoice_id": id,
        "uuid": uuid5(id),
        "fields": {
            "profile_id": "",
            "invoice_type": "",
            "document_id": "",
            "series": "",
            "issue_time": "",
            "exchange_rate": "",
            "exchange_rate_date": "",
            "exemption_reason_code": "",
            "exemption_reason": "",
            "original_invoice": null,
            "original_invoice_id": "",
            "line_withholding": {},
            "tax_total_convention": "",
            "customization_id": "",
            "amount_in_words": true,
            "notes": [],
        },
        "unreadable": "",
        "tax_source": { "source_kind": kind, "source_id": source, "project_id": invoice.project_id },
        "line_ids": lines,
    }))
}
