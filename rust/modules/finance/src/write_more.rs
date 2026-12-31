//! Removal of an accounting connector and the change of a ledger account.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    body::{flag, id, record, stripped},
    json::dumps,
    projects,
    stored::failed,
};
use serde_json::{Map, Value};

use super::{Account, LEDGER_ACCOUNT};

pub fn declare(module: Module) -> Module {
    let by = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project the record belongs to",
    };
    module
        .write(
            "delete_connector",
            Method::DELETE,
            "/api/v1/finance/connectors/{config_id}/",
            by("finance.connector.manage"),
            State::On,
            delete_connector,
        )
        .write_body(
            "update_ledger_account",
            Method::PATCH,
            "/api/v1/finance/gaap/accounts/{account_id}",
            by("finance.gl.manage_accounts"),
            State::On,
            update_account,
        )
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python writes no history for this change");
    change.done(reply, history, Events::Silent("nor does it publish an event"))
}

const UNKNOWN: Stop = Stop::Forward("Python words the refusal of an unknown record");

/// The project of a record, whose row is held.
async fn held(change: &mut Change, query: &'static str, id: &str) -> Result<Option<String>, Stop> {
    let row: Option<Option<String>> =
        sqlx::query_scalar(query).bind(id).fetch_optional(change.db()).await.map_err(failed)?;
    row.ok_or(UNKNOWN)
}

/// The sync log of the connector goes with it.
async fn delete_connector(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("config_id")?;
    let query = "SELECT project_id::text FROM oe_finance_connector_config WHERE id = $1 FOR UPDATE";
    if let Some(project) = held(&mut change, query, id).await? {
        projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    }
    sqlx::query("DELETE FROM oe_finance_connector_config WHERE id = $1")
        .bind(id)
        .execute(change.db())
        .await
        .map_err(failed)?;
    Ok(done(change, Reply::nothing()))
}

struct AccountSets {
    name: Option<String>,
    section: Option<Option<String>>,
    cash: Option<bool>,
    active: Option<bool>,
    currency: Option<String>,
    parent: Option<Option<String>>,
    metadata: Option<Map<String, Value>>,
}

/// A field of a column that takes no null, which Python would fail on in its own way.
fn filled<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(Stop::Forward("a null for a column that takes none")),
        sent => Ok(sent.flatten()),
    }
}

impl Input for AccountSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", stripped(1, 255))?.sent())?,
            section: fields.get("statement_section", stripped(0, 50))?.sent(),
            cash: filled(fields.get("is_cash", flag)?.sent())?,
            active: filled(fields.get("is_active", flag)?.sent())?,
            currency: filled(fields.get("currency_code", stripped(0, 10))?.sent())?,
            parent: fields.get("parent_id", id)?.sent(),
            metadata: filled(fields.get("metadata", record)?.sent())?,
        })
    }
}

async fn update_account(ctx: Ctx, user: Principal, new: AccountSets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("account_id")?;
    let query = "SELECT project_id::text FROM oe_finance_ledger_account WHERE id = $1 FOR NO KEY UPDATE";
    match held(&mut change, query, id).await? {
        Some(project) => projects::check(&ctx.pool, &project, &user, Rule::Shared).await?,
        // The accounts of the whole company are the administrator's.
        None if !user.is_admin() => return Err(Stop::Forward("Python words this refusal")),
        None => {}
    }
    let mut update = Update::new("oe_finance_ledger_account");
    if let Some(name) = new.name {
        update.put("name", name, "");
    }
    if let Some(section) = new.section {
        update.put("statement_section", section, "");
    }
    if let Some(cash) = new.cash {
        update.put("is_cash", cash, "");
    }
    if let Some(active) = new.active {
        update.put("is_active", active, "");
    }
    if let Some(currency) = new.currency {
        update.put("currency_code", currency, "");
    }
    if let Some(parent) = new.parent {
        update.put("parent_id", parent, "");
    }
    let written = new.metadata.clone();
    if let Some(metadata) = new.metadata {
        update.put("metadata", dumps(&Value::Object(metadata)), "::text::json");
    }
    update.run(id, change.db()).await?;
    let row: Account = sqlx::query_as(LEDGER_ACCOUNT).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?.ordered_as(&written)?;
    Ok(done(change, reply))
}
