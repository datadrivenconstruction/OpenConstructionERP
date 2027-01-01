//! What changes accounts, leads, deals, activities, stages, reasons and forecasts. Python keeps no
//! history of these changes but the erasure of a lead. The routes that publish an event stay in
//! Python.
//!
//! Python words some refusals of a new deal in the user's language; those are left to it.

use std::collections::BTreeMap;

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, State, Stop,
    Update, Written, ask,
    ask::Select,
    body::{amount, decimal, flag, id, list, one_of, stripped, whole},
    json::dumps,
    moment, new_id,
    num::Num,
    stored::failed,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{
    ACCOUNT, ACTIVITY, OPPORTUNITY, accounts,
    generated::{
        AccountResponse, ActivityResponse, OpportunityResponse, WinLossReasonResponse, win_loss_reason_response,
    },
    leads,
    views::{DEALS, Deal, Total, by_currency, cents, mixed},
};

const CREATE: &str = "crm.create";
const UPDATE: &str = "crm.update";
const DELETE: &str = "crm.delete";

const SOURCES: [&str; 6] = ["web", "referral", "event", "trade_show", "cold_outreach", "inbound"];
const LEAD_STATUSES: [&str; 5] = ["new", "qualifying", "qualified", "disqualified", "converted"];
pub(crate) const DEAL_STATUSES: [&str; 4] = ["open", "won", "lost", "abandoned"];
const SIZES: [&str; 3] = ["sme", "mid", "enterprise"];
const ACCOUNT_STATUSES: [&str; 3] = ["active", "dormant", "lost"];
const CATEGORIES: [&str; 6] = ["price", "timing", "relationship", "scope", "competitor", "other"];
const KINDS: [&str; 6] = ["call", "meeting", "email", "site_visit", "task", "note"];
const OUTCOMES: [&str; 5] = ["no_answer", "voicemail", "positive", "negative", "neutral"];
const ACCOUNT_TYPES: [&str; 9] = [
    "private_company",
    "private_person",
    "public_authority",
    "municipality",
    "public_utility",
    "housing_association",
    "nonprofit",
    "public_private_partnership",
    "other",
];
const SEGMENTS: [&str; 19] = [
    "residential",
    "commercial",
    "education",
    "healthcare",
    "national_government",
    "local_government",
    "manufacturing",
    "logistics",
    "retail",
    "hospitality",
    "data_centres",
    "renewable_energy",
    "conventional_energy",
    "water_wastewater",
    "transport_infrastructure",
    "defence",
    "agriculture",
    "mixed_use",
    "other",
];

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the records of a customer belong to no project, and the project of a deal is stored as sent",
    };
    let account = "/api/v1/crm/accounts/{account_id}";
    let lead = "/api/v1/crm/leads/{lead_id}";
    let deal = "/api/v1/crm/opportunities/{opportunity_id}";
    let activity = "/api/v1/crm/activities/{activity_id}";
    let stage = "/api/v1/crm/pipeline-stages/{stage_id}";
    let reason = "/api/v1/crm/win-loss-reasons/{reason_id}";
    let contacts = "/api/v1/crm/accounts/{account_id}/contacts";
    let link = "/api/v1/crm/accounts/{account_id}/contacts/{contact_id}";
    module
        .write_body("create_account", Method::POST, "/api/v1/crm/accounts/", of(CREATE), State::On, create_account)
        .write_body("update_account", Method::PATCH, account, of(UPDATE), State::On, update_account)
        .write("delete_account", Method::DELETE, account, of(DELETE), State::On, delete_account)
        .write_body(
            "bulk_delete_accounts",
            Method::POST,
            "/api/v1/crm/accounts/bulk-delete/",
            of(DELETE),
            State::On,
            bulk_delete_accounts,
        )
        .write_body(
            "set_account_parent",
            Method::PUT,
            "/api/v1/crm/accounts/{account_id}/parent",
            of(UPDATE),
            State::On,
            set_account_parent,
        )
        .write_body("link_account_contact", Method::POST, contacts, of(UPDATE), State::On, link_account_contact)
        .write("unlink_account_contact", Method::DELETE, link, of(UPDATE), State::On, unlink_account_contact)
        .write_body("create_lead", Method::POST, "/api/v1/crm/leads/", of(CREATE), State::On, create_lead)
        .write_body("update_lead", Method::PATCH, lead, of(UPDATE), State::On, update_lead)
        .write("delete_lead", Method::DELETE, lead, of(DELETE), State::On, delete_lead)
        .write(
            "disqualify_lead",
            Method::POST,
            "/api/v1/crm/leads/{lead_id}/disqualify",
            of("crm.qualify_lead"),
            State::On,
            disqualify_lead,
        )
        .write(
            "forget_lead",
            Method::POST,
            "/api/v1/crm/leads/{lead_id}/forget",
            of("crm.forget"),
            State::On,
            forget_lead,
        )
        .write_body(
            "create_opportunity",
            Method::POST,
            "/api/v1/crm/opportunities/",
            of(CREATE),
            State::On,
            create_opportunity,
        )
        .write("delete_opportunity", Method::DELETE, deal, of(DELETE), State::On, delete_opportunity)
        .write_body("create_activity", Method::POST, "/api/v1/crm/activities/", of(CREATE), State::On, create_activity)
        .write_body("update_activity", Method::PATCH, activity, of(UPDATE), State::On, update_activity)
        .write("delete_activity", Method::DELETE, activity, of(DELETE), State::On, delete_activity)
        .write_body("create_stage", Method::POST, "/api/v1/crm/pipeline-stages/", of(CREATE), State::On, create_stage)
        .write_body("update_stage", Method::PATCH, stage, of(UPDATE), State::On, update_stage)
        .write("delete_stage", Method::DELETE, stage, of(DELETE), State::On, delete_stage)
        .write_body(
            "create_reason",
            Method::POST,
            "/api/v1/crm/win-loss-reasons/",
            of(CREATE),
            State::On,
            create_reason,
        )
        .write_body("update_reason", Method::PATCH, reason, of(UPDATE), State::On, update_reason)
        .write("delete_reason", Method::DELETE, reason, of(DELETE), State::On, delete_reason)
        .write(
            "compute_forecast_endpoint",
            Method::POST,
            "/api/v1/crm/forecasts/compute",
            of("crm.compute_forecast"),
            State::On,
            compute_forecast,
        )
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python keeps no history of this change");
    change.done(reply, history, Events::Silent("nor does it publish an event"))
}

pub(crate) fn missing(what: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, what).into()
}

pub(crate) fn bad(detail: impl Into<Value>) -> Stop {
    Refusal::new(StatusCode::BAD_REQUEST, detail).into()
}

fn conflict(detail: impl Into<Value>) -> Stop {
    Refusal::new(StatusCode::CONFLICT, detail).into()
}

/// Whether the row is on file, and locked until the change ends.
async fn lock(change: &mut Change, sql: &'static str, id: &str) -> Result<bool, Stop> {
    let found: Option<String> = sqlx::query_scalar(sql).bind(id).fetch_optional(change.db()).await?;
    Ok(found.is_some())
}

// A change locks as an `UPDATE` does, which leaves foreign keys onto the row alone: `FOR UPDATE`
// would make two accounts that name each other as parent wait for one another.
const CHANGE_ACCOUNT: &str = "SELECT id::text FROM oe_crm_account WHERE id = $1 FOR NO KEY UPDATE";
const LOCK_ACCOUNT: &str = "SELECT id::text FROM oe_crm_account WHERE id = $1 FOR UPDATE";
const LOCK_OPPORTUNITY: &str = "SELECT status::text FROM oe_crm_opportunity WHERE id = $1 FOR UPDATE";
const LOCK_ACTIVITY: &str = "SELECT id::text FROM oe_crm_activity WHERE id = $1 FOR UPDATE";
const LOCK_STAGE: &str = "SELECT id::text FROM oe_crm_pipeline_stage WHERE id = $1 FOR UPDATE";
const LOCK_REASON: &str = "SELECT id::text FROM oe_crm_win_loss_reason WHERE id = $1 FOR UPDATE";

/// `datetime.now(UTC).isoformat()`.
pub(crate) async fn iso_now(change: &mut Change) -> Result<String, Stop> {
    Ok(sqlx::query_scalar(
        "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')",
    )
    .fetch_one(change.db())
    .await?)
}

/// A field of a column that takes no null, which Python would fail on in its own way.
pub(crate) fn filled<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(Stop::Forward("a null for a column that takes none")),
        sent => Ok(sent.flatten()),
    }
}

pub(crate) fn put<'t, T>(update: &mut Update, column: &'static str, value: Option<T>)
where
    T: sqlx::Encode<'t, sqlx::Postgres> + sqlx::Type<sqlx::Postgres>,
{
    if let Some(value) = value {
        update.put(column, value, "");
    }
}

pub(crate) fn words(value: &Value) -> Option<Vec<String>> {
    list(0, usize::MAX, stripped(0, usize::MAX))(value)
}

pub(crate) fn texts_json(words: &[String]) -> String {
    dumps(&Value::Array(words.iter().cloned().map(Value::String).collect()))
}

/// A code of a list, or blank, which Python stores as nothing.
fn code(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| stripped(0, usize::MAX)(value).filter(|code| code.is_empty() || allowed.contains(&code.as_str()))
}

pub(crate) fn source(value: &Value) -> Option<String> {
    one_of(&SOURCES)(value)
}

pub(crate) fn percent(value: &Value) -> Option<i64> {
    whole(0, 100)(value)
}

fn order(value: &Value) -> Option<i64> {
    whole(0, i64::from(i32::MAX))(value)
}

// Accounts.

pub struct NewAccount {
    name: String,
    industry: Option<String>,
    size: String,
    country: Option<String>,
    website: Option<String>,
    contact: Option<String>,
    description: String,
    status: String,
    owner: Option<String>,
    tags: Vec<String>,
    kind: Option<String>,
    segment: Option<String>,
}

impl Input for NewAccount {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            industry: fields.get("industry", stripped(0, 128))?.optional(),
            size: fields.get("size_category", one_of(&SIZES))?.or("sme".to_owned())?,
            country: fields.get("country", stripped(0, 64))?.optional(),
            website: fields.get("website", stripped(0, 500))?.optional(),
            contact: fields.get("primary_contact_id", id)?.optional(),
            description: fields.get("description", stripped(0, 10_000))?.or(String::new())?,
            status: fields.get("status", one_of(&ACCOUNT_STATUSES))?.or("active".to_owned())?,
            owner: fields.get("owner_user_id", id)?.optional(),
            tags: fields.get("tags", words)?.or(Vec::new())?,
            kind: fields.get("account_type", code(&ACCOUNT_TYPES))?.optional().filter(|code| !code.is_empty()),
            segment: fields.get("market_segment", code(&SEGMENTS))?.optional().filter(|code| !code.is_empty()),
        })
    }
}

async fn account_row(change: &mut Change, id: &str) -> Result<AccountResponse, Stop> {
    sqlx::query_as(ACCOUNT).bind(id).fetch_one(change.db()).await.map_err(failed)
}

async fn create_account(_: Ctx, _: Principal, new: NewAccount, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_crm_account (id, created_at, updated_at, name, industry, size_category, country, website, \
         primary_contact_id, description, status, owner_user_id, tags, role, account_type, market_segment) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::text::json, 'general_contractor', $12, $13 \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(new.name)
    .bind(new.industry)
    .bind(new.size)
    .bind(new.country)
    .bind(new.website)
    .bind(new.contact)
    .bind(new.description)
    .bind(new.status)
    .bind(new.owner)
    .bind(texts_json(&new.tags))
    .bind(new.kind)
    .bind(new.segment)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&account_row(&mut change, &id).await?)?.created();
    Ok(done(change, reply))
}

pub struct AccountSets {
    name: Option<String>,
    industry: Option<Option<String>>,
    size: Option<String>,
    country: Option<Option<String>>,
    website: Option<Option<String>>,
    contact: Option<Option<String>>,
    description: Option<String>,
    status: Option<String>,
    owner: Option<Option<String>>,
    tags: Option<Vec<String>>,
    kind: Option<Option<String>>,
    segment: Option<Option<String>>,
}

impl Input for AccountSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let blank = |sent: Option<Option<String>>| sent.map(|code| code.filter(|code| !code.is_empty()));
        Ok(Self {
            name: filled(fields.get("name", stripped(0, 255))?.sent())?,
            industry: fields.get("industry", stripped(0, 128))?.sent(),
            size: filled(fields.get("size_category", one_of(&SIZES))?.sent())?,
            country: fields.get("country", stripped(0, 64))?.sent(),
            website: fields.get("website", stripped(0, 500))?.sent(),
            contact: fields.get("primary_contact_id", id)?.sent(),
            description: filled(fields.get("description", stripped(0, 10_000))?.sent())?,
            status: filled(fields.get("status", one_of(&ACCOUNT_STATUSES))?.sent())?,
            owner: fields.get("owner_user_id", id)?.sent(),
            tags: filled(fields.get("tags", words)?.sent())?,
            kind: blank(fields.get("account_type", code(&ACCOUNT_TYPES))?.sent()),
            segment: blank(fields.get("market_segment", code(&SEGMENTS))?.sent()),
        })
    }
}

async fn update_account(ctx: Ctx, _: Principal, new: AccountSets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("account_id")?;
    if !lock(&mut change, CHANGE_ACCOUNT, id).await? {
        return Err(missing("Account not found"));
    }
    let mut update = Update::new("oe_crm_account");
    put(&mut update, "name", new.name);
    put(&mut update, "industry", new.industry);
    put(&mut update, "size_category", new.size);
    put(&mut update, "country", new.country);
    put(&mut update, "website", new.website);
    put(&mut update, "primary_contact_id", new.contact);
    put(&mut update, "description", new.description);
    put(&mut update, "status", new.status);
    put(&mut update, "owner_user_id", new.owner);
    if let Some(tags) = new.tags {
        update.put("tags", texts_json(&tags), "::text::json");
    }
    put(&mut update, "account_type", new.kind);
    put(&mut update, "market_segment", new.segment);
    update.run(id, change.db()).await?;
    let reply = Reply::json(&account_row(&mut change, id).await?)?;
    Ok(done(change, reply))
}

/// What uses each account, by kind, in Python's order of kinds.
type Holders = BTreeMap<String, Vec<(&'static str, i64)>>;

async fn holders(change: &mut Change, ids: &[String]) -> Result<Holders, Stop> {
    let rows: Vec<(i32, String, i64)> = sqlx::query_as(
        "SELECT k, a::text, count(*) FROM ( \
            SELECT 0 AS k, account_id AS a FROM oe_crm_opportunity WHERE account_id = ANY($1) \
            UNION ALL SELECT 1, account_id FROM oe_crm_lead WHERE account_id = ANY($1) \
            UNION ALL SELECT 2, parent_account_id FROM oe_crm_account WHERE parent_account_id = ANY($1) \
            UNION ALL SELECT 3, account_id FROM oe_crm_activity WHERE account_id = ANY($1) \
         ) held GROUP BY k, a ORDER BY k",
    )
    .bind(ids)
    .fetch_all(change.db())
    .await?;
    let mut held = Holders::new();
    for (kind, account, count) in rows {
        let kind = match kind {
            0 => "opportunity",
            1 => "lead",
            2 => "account",
            _ => "activity",
        };
        held.entry(account).or_default().push((kind, count));
    }
    Ok(held)
}

fn counted(holders: &[(&'static str, i64)]) -> Vec<Value> {
    holders.iter().map(|(kind, count)| json!({"kind": kind, "count": count})).collect()
}

fn account_noun(kind: &str, count: i64) -> &'static str {
    let (one, many) = match kind {
        "opportunity" => ("deal", "deals"),
        "lead" => ("lead", "leads"),
        "account" => ("sub-account", "sub-accounts"),
        _ => ("logged activity", "logged activities"),
    };
    if count == 1 { one } else { many }
}

const DROP_ACCOUNT: &str = "DELETE FROM oe_crm_account WHERE id = $1";

async fn delete_account(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("account_id")?.to_owned();
    if !lock(&mut change, LOCK_ACCOUNT, &id).await? {
        return Err(missing("Account not found"));
    }
    if let Some(held) = holders(&mut change, std::slice::from_ref(&id)).await?.remove(&id) {
        let described: Vec<String> =
            held.iter().map(|&(kind, count)| format!("{count} {}", account_noun(kind, count))).collect();
        return Err(conflict(json!({
            "code": "account_has_dependents",
            "rule": "crm.account_in_use",
            "message": format!("This account is in use ({}) and cannot be deleted.", described.join(", ")),
            "remediation": "Move or delete these records first, or set the account to dormant.",
            "holders": counted(&held),
        })));
    }
    sqlx::query(DROP_ACCOUNT).bind(&id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

pub struct Chosen(Vec<String>);

impl Input for Chosen {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("ids", list(1, 200, id))?.required()?))
    }
}

async fn bulk_delete_accounts(_: Ctx, _: Principal, new: Chosen, mut change: Change) -> Result<Written, Stop> {
    let mut remaining: Vec<(String, String)> =
        sqlx::query_as("SELECT id::text, name::text FROM oe_crm_account WHERE id = ANY($1) ORDER BY name, id")
            .bind(new.0.as_slice())
            .fetch_all(change.db())
            .await?;
    let mut deleted = Vec::new();
    let mut held = Holders::new();
    while !remaining.is_empty() {
        let ids: Vec<String> = remaining.iter().map(|(id, _)| id.clone()).collect();
        held = holders(&mut change, &ids).await?;
        let free: Vec<String> = ids.into_iter().filter(|id| !held.contains_key(id)).collect();
        if free.is_empty() {
            break;
        }
        for id in &free {
            sqlx::query(DROP_ACCOUNT).bind(id).execute(change.db()).await?;
        }
        remaining.retain(|(id, _)| !free.contains(id));
        deleted.extend(free);
    }
    let refused: Vec<Value> = remaining
        .iter()
        .map(|(id, name)| json!({"id": id, "name": name, "holders": counted(held.get(id).map_or(&[][..], Vec::as_slice))}))
        .collect();
    let reply = Reply::json(&json!({"deleted": deleted, "refused": refused}))?;
    Ok(done(change, reply))
}

/// The body is a plain record in Python, so any spelling of an id it takes is left to it.
pub struct Parent(Option<String>);

impl Input for Parent {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("parent_account_id", id)?.optional()))
    }
}

async fn parent_of(change: &mut Change, id: &str) -> Result<Option<Option<String>>, Stop> {
    Ok(sqlx::query_scalar("SELECT parent_account_id::text FROM oe_crm_account WHERE id = $1")
        .bind(id)
        .fetch_optional(change.db())
        .await?)
}

async fn set_account_parent(ctx: Ctx, _: Principal, new: Parent, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("account_id")?;
    let role: Option<String> =
        sqlx::query_scalar("SELECT role::text FROM oe_crm_account WHERE id = $1 FOR NO KEY UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let role = role.ok_or_else(|| missing("Account not found"))?;
    if let Some(parent) = &new.0 {
        if parent == id {
            return Err(bad("Account cannot be its own parent"));
        }
        if parent_of(&mut change, parent).await?.is_none() {
            return Err(missing("Account not found"));
        }
        let mut current = Some(parent.clone());
        let mut depth = 0;
        while let Some(at) = current.take().filter(|_| depth < 100) {
            let Some(above) = parent_of(&mut change, &at).await? else { break };
            if at == id {
                return Err(bad("Setting this parent would create a cycle"));
            }
            current = above;
            depth += 1;
        }
    }
    let mut update = Update::new("oe_crm_account");
    update.put("parent_account_id", new.0.clone(), "");
    update.run(id, change.db()).await?;
    let reply = Reply::json(&json!({"id": id, "parent_account_id": new.0, "role": role}))?;
    Ok(done(change, reply))
}

// Contacts of an account.

pub struct NewLink {
    contact: String,
    role: String,
    primary: bool,
}

impl Input for NewLink {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            contact: fields.get("contact_id", id)?.required()?,
            role: fields.get("role", stripped(0, 64))?.or(String::new())?,
            primary: fields.get("is_primary", flag)?.or(false)?,
        })
    }
}

async fn clear_primary(change: &mut Change, account: &str) -> Result<(), Stop> {
    sqlx::query(
        "UPDATE oe_crm_account_contact SET is_primary = false, updated_at = clock_timestamp() \
         WHERE account_id = $1 AND is_primary IS TRUE",
    )
    .bind(account)
    .execute(change.db())
    .await?;
    Ok(())
}

async fn primary_contact(change: &mut Change, account: &str, contact: Option<&str>) -> Result<(), Stop> {
    let mut update = Update::new("oe_crm_account");
    update.put("primary_contact_id", contact.map(str::to_owned), "");
    update.run(account, change.db()).await?;
    Ok(())
}

async fn link_account_contact(ctx: Ctx, _: Principal, new: NewLink, mut change: Change) -> Result<Written, Stop> {
    let account = ctx.id("account_id")?;
    // No lock on the account or the link: the links are written before the account, as `unlink` does,
    // and a lock taken first would turn the two against each other.
    let known = "SELECT id::text FROM oe_crm_account WHERE id = $1";
    if !lock(&mut change, known, account).await? {
        return Err(missing("Account not found"));
    }
    let known = "SELECT id::text FROM oe_contacts_contact WHERE id = $1";
    if !lock(&mut change, known, &new.contact).await? {
        return Err(missing("Contact not found"));
    }
    let existing: Option<(String, bool)> = sqlx::query_as(
        "SELECT id::text, is_primary FROM oe_crm_account_contact WHERE account_id = $1 AND contact_id = $2",
    )
    .bind(account)
    .bind(&new.contact)
    .fetch_optional(change.db())
    .await?;
    match existing {
        Some((link, false)) if new.primary => {
            clear_primary(&mut change, account).await?;
            let mut update = Update::new("oe_crm_account_contact");
            update.put("is_primary", true, "");
            update.run(&link, change.db()).await?;
            primary_contact(&mut change, account, Some(&new.contact)).await?;
        }
        Some(_) => {
            return Err(conflict("crm.account_contact_unique: this contact is already linked to the account"));
        }
        None => {
            // A link whose contact is gone counts too.
            let linked: bool =
                sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_crm_account_contact WHERE account_id = $1)")
                    .bind(account)
                    .fetch_one(change.db())
                    .await?;
            let primary = new.primary || !linked;
            if primary {
                clear_primary(&mut change, account).await?;
            }
            sqlx::query(
                "INSERT INTO oe_crm_account_contact (id, created_at, updated_at, account_id, contact_id, role, \
                 is_primary) SELECT $1, t, t, $2, $3, $4, $5 FROM clock_timestamp() t",
            )
            .bind(new_id())
            .bind(account)
            .bind(&new.contact)
            .bind(&new.role)
            .bind(primary)
            .execute(change.db())
            .await?;
            if primary {
                primary_contact(&mut change, account, Some(&new.contact)).await?;
            }
        }
    }
    let reply = Reply::json(&accounts::linked(change.db(), account).await?)?.created();
    Ok(done(change, reply))
}

async fn unlink_account_contact(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let account = ctx.id("account_id")?;
    let contact = ctx.id("contact_id")?;
    let removed: Option<bool> = sqlx::query_scalar(
        "DELETE FROM oe_crm_account_contact WHERE account_id = $1 AND contact_id = $2 RETURNING is_primary",
    )
    .bind(account)
    .bind(contact)
    .fetch_optional(change.db())
    .await?;
    if removed.ok_or_else(|| missing("Contact is not linked"))? {
        primary_contact(&mut change, account, None).await?;
    }
    Ok(done(change, Reply::nothing()))
}

// Leads.

/// A lead as it is when it is locked.
#[derive(FromRow)]
struct Held {
    status: String,
    contact_name: String,
    contact_email: Option<String>,
    converted: bool,
}

async fn held(change: &mut Change, id: &str) -> Result<Held, Stop> {
    let found: Option<Held> = sqlx::query_as(
        "SELECT status, contact_name, contact_email, converted_opportunity_id IS NOT NULL AS converted \
         FROM oe_crm_lead WHERE id = $1 FOR NO KEY UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    found.ok_or_else(|| missing("Lead not found"))
}

fn open_lead(status: &str) -> bool {
    matches!(status, "new" | "qualifying" | "qualified")
}

fn may_become(current: &str, target: &str) -> bool {
    match current {
        "new" => matches!(target, "qualifying" | "disqualified"),
        "qualifying" => matches!(target, "qualified" | "disqualified"),
        "qualified" => matches!(target, "converted" | "disqualified"),
        _ => false,
    }
}

fn check_transition(current: &str, target: &str) -> Result<(), Stop> {
    if may_become(current, target) {
        return Ok(());
    }
    Err(bad(format!("Invalid lead status transition: {current} → {target}")))
}

/// Refuse an address that another lead still being worked carries.
async fn free_email(change: &mut Change, email: &str, own: Option<&str>) -> Result<(), Stop> {
    let found: Option<(String, String)> = sqlx::query_as(
        "SELECT id::text, status::text FROM oe_crm_lead WHERE lower(contact_email) = $1 \
         ORDER BY created_at DESC LIMIT 1",
    )
    .bind(email)
    .fetch_optional(change.db())
    .await?;
    let Some((id, status)) = found else { return Ok(()) };
    if own == Some(id.as_str()) || !open_lead(&status) {
        return Ok(());
    }
    let shown = match email.split_once('@') {
        None => "<redacted>".to_owned(),
        Some((local, domain)) => {
            let first: String = local.chars().take(1).collect();
            format!("{first}***@{domain}")
        }
    };
    Err(conflict(format!("An active lead with email '{shown}' already exists (id={id}).")))
}

pub struct NewLead {
    account: Option<String>,
    name: String,
    email: Option<String>,
    phone: Option<String>,
    source: String,
    status: String,
    assigned: Option<String>,
    notes: String,
}

impl Input for NewLead {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            account: fields.get("account_id", id)?.optional(),
            name: fields.get("contact_name", stripped(1, 255))?.required()?,
            email: fields.get("contact_email", stripped(0, 255))?.optional(),
            phone: fields.get("contact_phone", stripped(0, 64))?.optional(),
            source: fields.get("source", source)?.or("inbound".to_owned())?,
            status: fields.get("status", one_of(&LEAD_STATUSES))?.or("new".to_owned())?,
            assigned: fields.get("assigned_to", id)?.optional(),
            notes: fields.get("qualification_notes", stripped(0, 10_000))?.or(String::new())?,
        })
    }
}

async fn create_lead(_: Ctx, user: Principal, new: NewLead, mut change: Change) -> Result<Written, Stop> {
    let email = new.email.filter(|email| !email.is_empty()).map(|email| email.to_lowercase());
    if let Some(email) = &email {
        free_email(&mut change, email, None).await?;
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_crm_lead (id, created_at, updated_at, account_id, contact_name, contact_email, \
         contact_phone, source, status, assigned_to, qualification_notes) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(new.account)
    .bind(new.name)
    .bind(email)
    .bind(new.phone)
    .bind(new.source)
    .bind(new.status)
    .bind(new.assigned)
    .bind(new.notes)
    .execute(change.db())
    .await?;
    let reply = leads::answered(change.db(), &id, &user).await?.created();
    Ok(done(change, reply))
}

pub struct LeadSets {
    account: Option<Option<String>>,
    name: Option<String>,
    email: Option<Option<String>>,
    phone: Option<Option<String>>,
    source: Option<String>,
    status: Option<String>,
    assigned: Option<Option<String>>,
    notes: Option<String>,
}

impl Input for LeadSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            account: fields.get("account_id", id)?.sent(),
            name: filled(fields.get("contact_name", stripped(0, 255))?.sent())?,
            email: fields.get("contact_email", stripped(0, 255))?.sent(),
            phone: fields.get("contact_phone", stripped(0, 64))?.sent(),
            source: filled(fields.get("source", source)?.sent())?,
            status: filled(fields.get("status", one_of(&LEAD_STATUSES))?.sent())?,
            assigned: fields.get("assigned_to", id)?.sent(),
            notes: filled(fields.get("qualification_notes", stripped(0, 10_000))?.sent())?,
        })
    }
}

async fn update_lead(ctx: Ctx, user: Principal, new: LeadSets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("lead_id")?;
    let held = held(&mut change, id).await?;
    if let Some(status) = new.status.as_deref().filter(|status| *status != held.status) {
        check_transition(&held.status, status)?;
    }
    let email = new.email.map(|email| email.map(|email| email.to_lowercase()));
    if let Some(Some(address)) = &email
        && !address.is_empty()
        && *address != held.contact_email.as_deref().unwrap_or_default().to_lowercase()
    {
        free_email(&mut change, address, Some(id)).await?;
    }
    let mut update = Update::new("oe_crm_lead");
    put(&mut update, "account_id", new.account);
    put(&mut update, "contact_name", new.name);
    put(&mut update, "contact_email", email);
    put(&mut update, "contact_phone", new.phone);
    put(&mut update, "source", new.source);
    put(&mut update, "status", new.status);
    put(&mut update, "assigned_to", new.assigned);
    put(&mut update, "qualification_notes", new.notes);
    update.run(id, change.db()).await?;
    let reply = leads::answered(change.db(), id, &user).await?;
    Ok(done(change, reply))
}

async fn delete_lead(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("lead_id")?;
    let held = held(&mut change, id).await?;
    let touches: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_crm_activity WHERE lead_id = $1")
        .bind(id)
        .fetch_one(change.db())
        .await?;
    let mut holders = Vec::new();
    let mut described = Vec::new();
    if held.converted {
        holders.push(("opportunity", 1));
        described.push("1 opportunity".to_owned());
    }
    if touches > 0 {
        holders.push(("activity", touches));
        described.push(format!("{touches} logged {}", if touches == 1 { "activity" } else { "activities" }));
    }
    if !holders.is_empty() {
        let message = format!("This lead is referenced by {} and cannot be deleted.", described.join(" and "));
        return Err(conflict(json!({
            "code": "lead_has_dependents",
            "message": message,
            "remediation": "Disqualify the lead to take it out of the pipeline, or use the erasure request \
                            if the contact asked to be forgotten - both keep the trail intact.",
            "holders": counted(&holders),
        })));
    }
    sqlx::query("DELETE FROM oe_crm_lead WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

async fn disqualify_lead(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("lead_id")?;
    check_transition(&held(&mut change, id).await?.status, "disqualified")?;
    let mut update = Update::new("oe_crm_lead");
    update.put("status", "disqualified", "");
    update.run(id, change.db()).await?;
    let reply = leads::answered(change.db(), id, &user).await?;
    Ok(done(change, reply))
}

/// The first name and the initial of the last, which is all the trail keeps of the person.
fn label(name: &str) -> Result<String, Stop> {
    // Python splits at these too.
    if name.contains(['\u{1c}', '\u{1d}', '\u{1e}', '\u{1f}']) {
        return Err(Stop::Forward("a name with separators Python splits at"));
    }
    let parts: Vec<&str> = name.split_whitespace().collect();
    let initial = |part: &str| part.chars().take(1).collect::<String>();
    Ok(match parts.as_slice() {
        [] => "<lead:?>".to_owned(),
        [only] => format!("<lead:{}>", initial(only)),
        [first, .., last] => format!("<lead:{first} {}>", initial(last)),
    })
}

#[derive(Serialize)]
struct Erased<'a> {
    lead_id: &'a str,
    activities_scrubbed: u64,
    erased_at: String,
}

async fn forget_lead(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("lead_id")?.to_owned();
    let label = label(&held(&mut change, &id).await?.contact_name)?;
    let now = iso_now(&mut change).await?;
    let marker = format!("<erased:{}>", now.get(..10).unwrap_or_default());
    let mut update = Update::new("oe_crm_lead");
    update.put("contact_name", marker.clone(), "");
    update.put("contact_email", None::<String>, "");
    update.put("contact_phone", None::<String>, "");
    update.put("source", marker.clone(), "");
    update.put("qualification_notes", "", "");
    update.run(&id, change.db()).await?;
    let scrubbed = sqlx::query(
        "UPDATE oe_crm_activity SET subject = $2, body = '', outcome = NULL, updated_at = clock_timestamp() \
         WHERE id IN (SELECT id FROM oe_crm_activity WHERE lead_id = $1 ORDER BY created_at DESC LIMIT 10000)",
    )
    .bind(&id)
    .bind(&marker)
    .execute(change.db())
    .await?
    .rows_affected();
    let details = Map::from_iter([
        ("label".to_owned(), Value::String(label)),
        ("activities_scrubbed".to_owned(), Value::from(scrubbed)),
        ("reason".to_owned(), Value::from("gdpr_art_17")),
    ]);
    sqlx::query(
        "INSERT INTO oe_core_audit_log (id, created_at, updated_at, action, entity_type, entity_id, user_id, details) \
         SELECT $1, now, now, 'forget', 'crm_lead', $2, $3, $4::text::json FROM clock_timestamp() now",
    )
    .bind(new_id())
    .bind(&id)
    .bind(&user.id)
    .bind(dumps(&Value::Object(details.clone())))
    .execute(change.db())
    .await?;
    let reply = Reply::json(&Erased { lead_id: &id, activities_scrubbed: scrubbed, erased_at: now })?;
    let entry = Activity {
        entity_type: "crm_lead",
        entity_id: id,
        action: "forget",
        module: Some("audit_legacy_shim"),
        metadata: details,
    };
    Ok(change.done(reply, History::Rows(vec![entry]), Events::Silent("and publishes no event")))
}

// Deals.

pub struct NewDeal {
    account: String,
    title: String,
    description: String,
    value: Num,
    currency: String,
    close: Option<String>,
    probability: i64,
    stage: String,
    source: String,
    owner: Option<String>,
    status: String,
    notes: String,
    contact: Option<String>,
    project: Option<String>,
    competitors: Vec<String>,
}

/// `Decimal18_2` from nothing to 1e15.
pub(crate) fn money(value: &Value) -> Option<Num> {
    let most = Num::new(10u128.pow(15), 0);
    amount(value)
        .filter(|sent| !sent.is_negative() && sent.compare(most).is_ok_and(std::cmp::Ordering::is_le))
        .and_then(|_| decimal(18, 2)(value))
}

pub(crate) fn currency(value: &Value) -> Option<String> {
    let code = stripped(0, 8)(value)?.to_uppercase();
    (code.is_empty() || (code.len() == 3 && code.bytes().all(|b| b.is_ascii_uppercase()))).then_some(code)
}

pub(crate) fn close_date(value: &Value) -> Option<String> {
    stripped(10, 10)(value).filter(|text| {
        text.bytes().enumerate().all(|(at, b)| if at == 4 || at == 7 { b == b'-' } else { b.is_ascii_digit() })
    })
}

impl Input for NewDeal {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            account: fields.get("account_id", id)?.required()?,
            title: fields.get("title", stripped(1, 500))?.required()?,
            description: fields.get("description", stripped(0, 10_000))?.or(String::new())?,
            value: fields.get("estimated_value", money)?.or(Num::ZERO)?,
            currency: fields.get("currency", currency)?.or(String::new())?,
            close: fields.get("expected_close_date", close_date)?.optional(),
            probability: fields.get("probability_percent", percent)?.or(0)?,
            stage: fields.get("stage_id", id)?.required()?,
            source: fields.get("source", source)?.or("inbound".to_owned())?,
            owner: fields.get("owner_user_id", id)?.optional(),
            status: fields.get("status", one_of(&DEAL_STATUSES))?.or("open".to_owned())?,
            notes: fields.get("notes", stripped(0, 20_000))?.or(String::new())?,
            contact: fields.get("primary_contact_id", id)?.optional(),
            project: fields.get("project_id", id)?.optional(),
            competitors: fields.get("competitor_names", words)?.or(Vec::new())?,
        })
    }
}

async fn create_opportunity(_: Ctx, user: Principal, new: NewDeal, mut change: Change) -> Result<Written, Stop> {
    if matches!(new.status.as_str(), "won" | "lost") {
        return Err(Stop::Forward("Python translates this refusal"));
    }
    let closing: Option<bool> = sqlx::query_scalar(
        "SELECT is_final AND (is_won OR is_lost) FROM oe_crm_pipeline_stage WHERE id = $1 FOR SHARE",
    )
    .bind(&new.stage)
    .fetch_optional(change.db())
    .await?;
    if closing.ok_or_else(|| bad("Invalid stage_id"))? {
        return Err(Stop::Forward("Python translates this refusal"));
    }
    let known = "SELECT id::text FROM oe_crm_account WHERE id = $1 FOR SHARE";
    if !lock(&mut change, known, &new.account).await? {
        return Err(bad("Invalid account_id for new opportunity"));
    }
    let weighted = new.value.times(Num::new(new.probability.unsigned_abs().into(), 0))?.over(Num::HUNDRED)?.round(2)?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_crm_opportunity (id, created_at, updated_at, account_id, title, description, \
         estimated_value, currency, expected_close_date, probability_percent, stage_id, weighted_value, source, \
         owner_user_id, status, notes, primary_contact_id, project_id, competitor_names) \
         SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6, $7, $8, $9, $10::text::numeric, $11, $12, $13, $14, \
         $15, $16, $17::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.account)
    .bind(new.title)
    .bind(new.description)
    .bind(new.value.to_string())
    .bind(new.currency)
    .bind(new.close)
    .bind(new.probability)
    .bind(&new.stage)
    .bind(weighted.to_string())
    .bind(new.source)
    .bind(new.owner)
    .bind(new.status)
    .bind(new.notes)
    .bind(new.contact)
    .bind(new.project)
    .bind(texts_json(&new.competitors))
    .execute(change.db())
    .await?;
    let now = iso_now(&mut change).await?;
    sqlx::query(
        "INSERT INTO oe_crm_opportunity_stage_history (id, created_at, updated_at, opportunity_id, to_stage_id, \
         changed_at, changed_by) SELECT $1, t, t, $2, $3, $4, $5 FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(&id)
    .bind(&new.stage)
    .bind(now)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let row: OpportunityResponse =
        sqlx::query_as(OPPORTUNITY).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    // Python answers with the value as it was sent, not as the column holds it.
    let mut answer =
        serde_json::to_value(&row).map_err(|_| Stop::Forward("the answer could not be written as JSON"))?;
    answer["estimated_value"] = Value::String(new.value.to_string());
    let reply = Reply::json(&answer)?.created();
    Ok(done(change, reply))
}

async fn delete_opportunity(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("opportunity_id")?;
    let status: Option<String> = sqlx::query_scalar(LOCK_OPPORTUNITY).bind(id).fetch_optional(change.db()).await?;
    if status.ok_or_else(|| missing("Opportunity not found"))? == "won" {
        let detail = json!({"code": "opportunity_won", "message": "A won deal stays on record and cannot be deleted."});
        return Err(conflict(detail));
    }
    sqlx::query("DELETE FROM oe_crm_opportunity WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

// Activities.

pub struct NewActivity {
    account: Option<String>,
    opportunity: Option<String>,
    lead: Option<String>,
    assigned: Option<String>,
    kind: String,
    subject: String,
    body: String,
    due: Option<String>,
    completed: Option<String>,
    outcome: Option<String>,
    calendar: Option<String>,
}

fn outcome(value: &Value) -> Option<String> {
    one_of(&OUTCOMES)(value)
}

impl Input for NewActivity {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Read and then dropped: a touch is always the caller's own.
        fields.get("owner_user_id", id)?;
        Ok(Self {
            account: fields.get("account_id", id)?.optional(),
            opportunity: fields.get("opportunity_id", id)?.optional(),
            lead: fields.get("lead_id", id)?.optional(),
            assigned: fields.get("assigned_user_id", id)?.optional(),
            kind: fields.get("kind", one_of(&KINDS))?.or("note".to_owned())?,
            subject: fields.get("subject", stripped(0, 500))?.or(String::new())?,
            body: fields.get("body", stripped(0, 20_000))?.or(String::new())?,
            due: fields.get("due_at", stripped(0, 40))?.optional(),
            completed: fields.get("completed_at", stripped(0, 40))?.optional(),
            outcome: fields.get("outcome", outcome)?.optional(),
            calendar: fields.get("external_calendar_event_id", stripped(0, 255))?.optional(),
        })
    }
}

async fn activity_row(change: &mut Change, id: &str) -> Result<ActivityResponse, Stop> {
    sqlx::query_as(ACTIVITY).bind(id).fetch_one(change.db()).await.map_err(failed)
}

async fn create_activity(_: Ctx, user: Principal, new: NewActivity, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_crm_activity (id, created_at, updated_at, owner_user_id, account_id, opportunity_id, \
         lead_id, assigned_user_id, kind, subject, body, due_at, completed_at, outcome, external_calendar_event_id) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&user.id)
    .bind(new.account)
    .bind(new.opportunity)
    .bind(new.lead)
    .bind(new.assigned)
    .bind(new.kind)
    .bind(new.subject)
    .bind(new.body)
    .bind(new.due)
    .bind(new.completed)
    .bind(new.outcome)
    .bind(new.calendar)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&activity_row(&mut change, &id).await?)?.created();
    Ok(done(change, reply))
}

pub struct ActivitySets {
    assigned: Option<Option<String>>,
    kind: Option<String>,
    subject: Option<String>,
    body: Option<String>,
    due: Option<Option<String>>,
    completed: Option<Option<String>>,
    outcome: Option<Option<String>>,
    calendar: Option<Option<String>>,
}

impl Input for ActivitySets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            assigned: fields.get("assigned_user_id", id)?.sent(),
            kind: filled(fields.get("kind", one_of(&KINDS))?.sent())?,
            subject: filled(fields.get("subject", stripped(0, 500))?.sent())?,
            body: filled(fields.get("body", stripped(0, 20_000))?.sent())?,
            due: fields.get("due_at", stripped(0, 40))?.sent(),
            completed: fields.get("completed_at", stripped(0, 40))?.sent(),
            outcome: fields.get("outcome", outcome)?.sent(),
            calendar: fields.get("external_calendar_event_id", stripped(0, 255))?.sent(),
        })
    }
}

async fn update_activity(ctx: Ctx, _: Principal, new: ActivitySets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("activity_id")?;
    if !lock(&mut change, LOCK_ACTIVITY, id).await? {
        return Err(missing("Activity not found"));
    }
    let mut update = Update::new("oe_crm_activity");
    put(&mut update, "assigned_user_id", new.assigned);
    put(&mut update, "kind", new.kind);
    put(&mut update, "subject", new.subject);
    put(&mut update, "body", new.body);
    put(&mut update, "due_at", new.due);
    put(&mut update, "completed_at", new.completed);
    put(&mut update, "outcome", new.outcome);
    put(&mut update, "external_calendar_event_id", new.calendar);
    update.run(id, change.db()).await?;
    let reply = Reply::json(&activity_row(&mut change, id).await?)?;
    Ok(done(change, reply))
}

async fn delete_activity(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("activity_id")?;
    if !lock(&mut change, LOCK_ACTIVITY, id).await? {
        return Err(missing("Activity not found"));
    }
    sqlx::query("DELETE FROM oe_crm_activity WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

// Stages and reasons.

#[derive(Serialize, FromRow)]
struct Stage {
    id: String,
    code: String,
    name: String,
    display_order: i32,
    default_probability_percent: i32,
    is_final: bool,
    is_won: bool,
    is_lost: bool,
    color: String,
    created_at: String,
    updated_at: String,
}

async fn stage_row(change: &mut Change, id: &str) -> Result<Stage, Stop> {
    const ONE: &str = concat!(
        "SELECT t.id, t.code, t.name, t.display_order, t.default_probability_percent, t.is_final, t.is_won, \
         t.is_lost, t.color, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_crm_pipeline_stage t WHERE t.id = $1"
    );
    Ok(sqlx::query_as(ONE).bind(id).fetch_one(change.db()).await?)
}

pub struct NewStage {
    code: String,
    name: String,
    order: i64,
    probability: i64,
    last: bool,
    won: bool,
    lost: bool,
    color: String,
}

impl Input for NewStage {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", stripped(1, 64))?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            order: fields.get("display_order", order)?.or(0)?,
            probability: fields.get("default_probability_percent", percent)?.or(0)?,
            last: fields.get("is_final", flag)?.or(false)?,
            won: fields.get("is_won", flag)?.or(false)?,
            lost: fields.get("is_lost", flag)?.or(false)?,
            color: fields.get("color", stripped(0, 16))?.or(String::new())?,
        })
    }
}

/// A code that is taken fails here, and Python answers it.
async fn create_stage(_: Ctx, _: Principal, new: NewStage, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_crm_pipeline_stage (id, created_at, updated_at, code, name, display_order, \
         default_probability_percent, is_final, is_won, is_lost, color) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(new.code)
    .bind(new.name)
    .bind(new.order)
    .bind(new.probability)
    .bind(new.last)
    .bind(new.won)
    .bind(new.lost)
    .bind(new.color)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&stage_row(&mut change, &id).await?)?.created();
    Ok(done(change, reply))
}

pub struct StageSets {
    name: Option<String>,
    order: Option<i64>,
    probability: Option<i64>,
    last: Option<bool>,
    won: Option<bool>,
    lost: Option<bool>,
    color: Option<String>,
}

impl Input for StageSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", stripped(0, 255))?.sent())?,
            order: filled(fields.get("display_order", order)?.sent())?,
            probability: filled(fields.get("default_probability_percent", percent)?.sent())?,
            last: filled(fields.get("is_final", flag)?.sent())?,
            won: filled(fields.get("is_won", flag)?.sent())?,
            lost: filled(fields.get("is_lost", flag)?.sent())?,
            color: filled(fields.get("color", stripped(0, 16))?.sent())?,
        })
    }
}

async fn update_stage(ctx: Ctx, _: Principal, new: StageSets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("stage_id")?;
    if !lock(&mut change, LOCK_STAGE, id).await? {
        return Err(missing("Pipeline stage not found"));
    }
    let mut update = Update::new("oe_crm_pipeline_stage");
    put(&mut update, "name", new.name);
    put(&mut update, "display_order", new.order);
    put(&mut update, "default_probability_percent", new.probability);
    put(&mut update, "is_final", new.last);
    put(&mut update, "is_won", new.won);
    put(&mut update, "is_lost", new.lost);
    put(&mut update, "color", new.color);
    update.run(id, change.db()).await?;
    let reply = Reply::json(&stage_row(&mut change, id).await?)?;
    Ok(done(change, reply))
}

/// A stage that deals sit in fails here, and Python answers it.
async fn delete_stage(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("stage_id")?;
    if !lock(&mut change, LOCK_STAGE, id).await? {
        return Err(missing("Pipeline stage not found"));
    }
    sqlx::query("DELETE FROM oe_crm_pipeline_stage WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

async fn reason_row(change: &mut Change, id: &str) -> Result<WinLossReasonResponse, Stop> {
    const ONE: &str = concat!("SELECT ", win_loss_reason_response!(), "FROM oe_crm_win_loss_reason t WHERE t.id = $1");
    sqlx::query_as(ONE).bind(id).fetch_one(change.db()).await.map_err(failed)
}

fn category(value: &Value) -> Option<String> {
    one_of(&CATEGORIES)(value)
}

pub struct NewReason {
    code: String,
    label: String,
    category: String,
    win: bool,
    loss: bool,
}

impl Input for NewReason {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", stripped(1, 64))?.required()?,
            label: fields.get("label", stripped(1, 255))?.required()?,
            category: fields.get("category", category)?.or("other".to_owned())?,
            win: fields.get("is_win_reason", flag)?.or(false)?,
            loss: fields.get("is_loss_reason", flag)?.or(true)?,
        })
    }
}

async fn create_reason(_: Ctx, _: Principal, new: NewReason, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_crm_win_loss_reason (id, created_at, updated_at, code, label, category, is_win_reason, \
         is_loss_reason) SELECT $1, t, t, $2, $3, $4, $5, $6 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(new.code)
    .bind(new.label)
    .bind(new.category)
    .bind(new.win)
    .bind(new.loss)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&reason_row(&mut change, &id).await?)?.created();
    Ok(done(change, reply))
}

pub struct ReasonSets {
    label: Option<String>,
    category: Option<String>,
    win: Option<bool>,
    loss: Option<bool>,
}

impl Input for ReasonSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            label: filled(fields.get("label", stripped(0, 255))?.sent())?,
            category: filled(fields.get("category", category)?.sent())?,
            win: filled(fields.get("is_win_reason", flag)?.sent())?,
            loss: filled(fields.get("is_loss_reason", flag)?.sent())?,
        })
    }
}

async fn update_reason(ctx: Ctx, _: Principal, new: ReasonSets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("reason_id")?;
    if !lock(&mut change, LOCK_REASON, id).await? {
        return Err(missing("Reason not found"));
    }
    let mut update = Update::new("oe_crm_win_loss_reason");
    put(&mut update, "label", new.label);
    put(&mut update, "category", new.category);
    put(&mut update, "is_win_reason", new.win);
    put(&mut update, "is_loss_reason", new.loss);
    update.run(id, change.db()).await?;
    let reply = Reply::json(&reason_row(&mut change, id).await?)?;
    Ok(done(change, reply))
}

async fn delete_reason(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("reason_id")?;
    if !lock(&mut change, LOCK_REASON, id).await? {
        return Err(missing("Reason not found"));
    }
    sqlx::query("DELETE FROM oe_crm_win_loss_reason WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

// Forecasts.

/// The first and last day of `YYYY-Qn`. Every other spelling is Python's to read or refuse.
fn quarter(period: &str) -> Option<(String, String)> {
    let (year, number) = period.split_once("-Q")?;
    let digits = year.len() == 4 && year.bytes().all(|b| b.is_ascii_digit());
    let (first, last) = match number {
        "1" => ("01-01", "03-31"),
        "2" => ("04-01", "06-30"),
        "3" => ("07-01", "09-30"),
        "4" => ("10-01", "12-31"),
        _ => return None,
    };
    digits.then(|| (format!("{year}-{first}"), format!("{year}-{last}")))
}

struct Sums {
    pipeline: Num,
    weighted: Num,
    won: Num,
    committed: Num,
    by_currency: Vec<Total>,
    mixed: bool,
}

fn summed(deals: &[Deal], start: &str, end: &str) -> Result<Sums, Stop> {
    let (mut pipeline, mut weighted, mut won, mut committed) = (Num::ZERO, Num::ZERO, Num::ZERO, Num::ZERO);
    let mut counted: Vec<&Deal> = Vec::new();
    for deal in deals {
        let day =
            deal.expected_close_date.as_deref().map(|day| day.char_indices().nth(10).map_or(day, |(at, _)| &day[..at]));
        if !day.is_some_and(|day| !day.is_empty() && start <= day && day <= end) {
            continue;
        }
        let value = deal.value()?;
        match deal.status.as_str() {
            "won" => {
                won = won.plus(value)?;
                weighted = weighted.plus(value)?;
                pipeline = pipeline.plus(value)?;
                committed = committed.plus(value)?;
            }
            "open" => {
                pipeline = pipeline.plus(value)?;
                weighted = weighted.plus(deal.weighted()?)?;
                if deal.probability_percent >= 80 {
                    committed = committed.plus(value)?;
                }
            }
            _ => continue,
        }
        counted.push(deal);
    }
    let by_currency = by_currency(counted.iter().map(|deal| (deal.currency(), deal.value())))?;
    let mixed = mixed(by_currency.iter().map(|total| total.currency.as_str()));
    Ok(Sums {
        pipeline: cents(pipeline)?,
        weighted: cents(weighted)?,
        won: cents(won)?,
        committed: cents(committed)?,
        by_currency,
        mixed,
    })
}

#[derive(Serialize)]
struct Forecast<'a> {
    id: &'a str,
    period: &'a str,
    owner_user_id: Option<&'a str>,
    pipeline_value: String,
    weighted_value: String,
    won_value: String,
    committed_value: String,
    computed_at: &'a str,
    created_at: String,
    updated_at: String,
    by_currency: Vec<Total>,
    mixed_currency: bool,
}

async fn compute_forecast(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let period = ask::required(ctx.query("period"))?;
    let owner = ask::id(&ctx, "owner_user_id")?;
    let (start, end) = quarter(period).ok_or(Stop::Forward("a period that Python reads or refuses itself"))?;
    let deals: Vec<Deal> = Select::new(DEALS)
        .only("t.owner_user_id =", owner)
        .page("t.created_at DESC, t.id", 100_000, 0)
        .build_query_as()
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let sums = summed(&deals, &start, &end)?;
    let computed_at = iso_now(&mut change).await?;
    let stored = serde_json::to_value(&sums.by_currency)
        .map_err(|_| Stop::Forward("the totals could not be written as JSON"))?;
    let found: Vec<String> = sqlx::query_scalar(
        "SELECT id::text FROM oe_crm_forecast WHERE period = $1 AND owner_user_id IS NOT DISTINCT FROM $2 FOR UPDATE",
    )
    .bind(period)
    .bind(owner)
    .fetch_all(change.db())
    .await?;
    let id = match found.as_slice() {
        [] => {
            let id = new_id();
            sqlx::query(
                "INSERT INTO oe_crm_forecast (id, created_at, updated_at, period, owner_user_id, pipeline_value, \
                 weighted_value, won_value, committed_value, computed_at, by_currency, mixed_currency) \
                 SELECT $1, t, t, $2, $3, $4::text::numeric, $5::text::numeric, $6::text::numeric, \
                 $7::text::numeric, $8, $9::text::json, $10 FROM clock_timestamp() t",
            )
            .bind(&id)
            .bind(period)
            .bind(owner)
            .bind(sums.pipeline.to_string())
            .bind(sums.weighted.to_string())
            .bind(sums.won.to_string())
            .bind(sums.committed.to_string())
            .bind(&computed_at)
            .bind(dumps(&stored))
            .bind(sums.mixed)
            .execute(change.db())
            .await?;
            id
        }
        [id] => {
            let mut update = Update::new("oe_crm_forecast");
            update.put("pipeline_value", sums.pipeline.to_string(), "::text::numeric");
            update.put("weighted_value", sums.weighted.to_string(), "::text::numeric");
            update.put("won_value", sums.won.to_string(), "::text::numeric");
            update.put("committed_value", sums.committed.to_string(), "::text::numeric");
            update.put("computed_at", computed_at.clone(), "");
            // Python leaves an unchanged column alone; the stored text stays as it was.
            update.put("by_currency", dumps(&stored), "::text::json");
            update.put("mixed_currency", sums.mixed, "");
            update.run(id, change.db()).await?;
            id.clone()
        }
        _ => return Err(Stop::Forward("a period filed twice, which Python fails on")),
    };
    let (created_at, updated_at): (String, String) = sqlx::query_as(concat!(
        "SELECT ",
        moment!("created_at"),
        ", ",
        moment!("updated_at"),
        " FROM oe_crm_forecast WHERE id = $1"
    ))
    .bind(&id)
    .fetch_one(change.db())
    .await?;
    let reply = Reply::json(&Forecast {
        id: &id,
        period,
        owner_user_id: owner,
        pipeline_value: sums.pipeline.to_string(),
        weighted_value: sums.weighted.to_string(),
        won_value: sums.won.to_string(),
        committed_value: sums.committed.to_string(),
        computed_at: &computed_at,
        created_at,
        updated_at,
        by_currency: sums.by_currency,
        mixed_currency: sums.mixed,
    })?;
    Ok(done(change, reply))
}
