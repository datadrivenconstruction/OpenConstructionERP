//! The portal as the staff of the firm administer it: the accounts, the access rules and the log of
//! opened documents. Invitations, sign-in and everything a portal user asks with a session stay in Python.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Refusal, Reply, Rule, State, Stop,
    Update, Written,
    body::{Moment, flag, id, moment, stripped},
    new_id,
    page::PageQuery,
    projects,
    stored::failed,
};
use serde::Serialize;
use sqlx::FromRow;

const READ: &str = "portal.admin.users.read";
const SUSPEND: &str = "portal.admin.users.suspend";
const RULES: &str = "portal.admin.access_rules.manage";
const AUDIT: &str = "portal.admin.audit.read";
const STATUSES: [&str; 4] = ["invited", "active", "suspended", "expired"];
const PERMISSIONS: [&str; 4] = ["view", "comment", "submit", "sign"];

macro_rules! users {
    ($tail:literal) => {
        concat!(
            "SELECT id, email, full_name, portal_role, language, timezone, status, ",
            oe_core::moment!("invited_at"),
            " AS invited, ",
            oe_core::moment!("last_login_at"),
            " AS last_login, failed_login_count, ",
            oe_core::moment!("locked_until"),
            " AS locked, notification_email_opt_in, ",
            oe_core::moment!("created_at"),
            " AS created, ",
            oe_core::moment!("updated_at"),
            " AS updated FROM oe_portal_user ",
            $tail
        )
    };
}

macro_rules! rules {
    ($tail:literal) => {
        concat!(
            "SELECT id, portal_user_id, resource_type, resource_id, permission, ",
            oe_core::moment!("granted_at"),
            " AS granted, granted_by, ",
            oe_core::moment!("expires_at"),
            " AS expires, ",
            oe_core::moment!("created_at"),
            " AS created, ",
            oe_core::moment!("updated_at"),
            " AS updated FROM oe_portal_access_rule ",
            $tail
        )
    };
}

#[derive(Serialize, FromRow)]
struct User {
    id: String,
    email: String,
    full_name: String,
    portal_role: String,
    language: String,
    timezone: String,
    status: String,
    #[serde(rename = "invited_at")]
    invited: Option<String>,
    #[serde(rename = "last_login_at")]
    last_login: Option<String>,
    failed_login_count: i32,
    #[serde(rename = "locked_until")]
    locked: Option<String>,
    notification_email_opt_in: bool,
    #[serde(rename = "created_at")]
    created: String,
    #[serde(rename = "updated_at")]
    updated: String,
}

#[derive(Serialize, FromRow)]
struct AccessRule {
    id: String,
    portal_user_id: String,
    resource_type: String,
    resource_id: String,
    permission: String,
    #[serde(rename = "granted_at")]
    granted: Option<String>,
    granted_by: Option<String>,
    #[serde(rename = "expires_at")]
    expires: Option<String>,
    #[serde(rename = "created_at")]
    created: String,
    #[serde(rename = "updated_at")]
    updated: String,
}

#[derive(Serialize, FromRow)]
struct Opened {
    id: String,
    portal_user_id: String,
    document_type: String,
    document_id: String,
    action: String,
    #[serde(rename = "occurred_at")]
    occurred: Option<String>,
    ip_address: Option<String>,
    #[serde(rename = "created_at")]
    created: String,
}

#[derive(Serialize)]
struct Listed<T> {
    items: Vec<T>,
    total: i64,
}

#[must_use]
pub fn module() -> Module {
    // These rows belong to no project: the permission is all Python asks.
    let of = |permission| Access::NoProject { permission: Some(permission), reason: "portal accounts have no project" };
    let user = "/api/v1/portal/admin/users/{portal_user_id}";
    let rules = "/api/v1/portal/admin/access-rules";
    Module::new("portal")
        .get("admin_list_users", "/api/v1/portal/admin/users", Access::Permission(READ), State::On, list_users)
        .get("admin_get_user", user, of(READ), State::On, get_user)
        .write_body("admin_patch_user", Method::PATCH, user, of(SUSPEND), State::On, patch_user)
        .get("admin_list_access_rules", rules, Access::Permission(RULES), State::On, list_rules)
        .write_body("admin_grant_access", Method::POST, rules, Access::Permission(RULES), State::On, grant)
        .write(
            "admin_revoke_access",
            Method::DELETE,
            "/api/v1/portal/admin/access-rules/{rule_id}",
            of(RULES),
            State::On,
            revoke,
        )
        .get(
            "admin_document_access_log",
            "/api/v1/portal/admin/document-access-log",
            Access::Permission(AUDIT),
            State::On,
            access_log,
        )
}

/// A filter that names an id is checked by Python, which words the refusal.
fn filter_id(ctx: &Ctx, name: &str) -> Result<Option<String>, Stop> {
    let Some(text) = ctx.query(name) else { return Ok(None) };
    let found = id(&serde_json::Value::from(text)).ok_or(Stop::Forward("a filter that is no id"))?;
    Ok(Some(found))
}

async fn list_users(ctx: Ctx, _: Principal) -> Outcome {
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 200)?;
    let (role, status) = (ctx.query("portal_role"), ctx.query("status"));
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_portal_user \
          WHERE ($1::text IS NULL OR portal_role = $1) AND ($2::text IS NULL OR status = $2)",
    )
    .bind(role)
    .bind(status)
    .fetch_one(&ctx.pool)
    .await?;
    let items: Vec<User> = sqlx::query_as(users!(
        "WHERE ($1::text IS NULL OR portal_role = $1) AND ($2::text IS NULL OR status = $2) \
         ORDER BY created_at DESC LIMIT $3 OFFSET $4"
    ))
    .bind(role)
    .bind(status)
    .bind(page.limit)
    .bind(page.offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Listed { items, total })
}

fn no_user() -> Stop {
    Refusal::new(http::StatusCode::NOT_FOUND, "Portal user not found").into()
}

async fn get_user(ctx: Ctx, _: Principal) -> Outcome {
    let found: Option<User> =
        sqlx::query_as(users!("WHERE id = $1")).bind(ctx.id("portal_user_id")?).fetch_optional(&ctx.pool).await?;
    Reply::json(&found.ok_or_else(no_user)?)
}

struct UserChange {
    status: Option<String>,
    full_name: Option<String>,
    language: Option<String>,
    timezone: Option<String>,
    opt_in: Option<bool>,
}

impl Input for UserChange {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        let status =
            |value: &serde_json::Value| stripped(0, 20)(value).filter(|text| STATUSES.contains(&text.as_str()));
        Ok(Self {
            status: body.get("status", status)?.optional(),
            full_name: body.get("full_name", stripped(0, 255))?.optional(),
            language: body.get("language", stripped(2, 10))?.optional(),
            timezone: body.get("timezone", stripped(0, 64))?.optional(),
            opt_in: body.get("notification_email_opt_in", flag)?.optional(),
        })
    }
}

async fn patch_user(ctx: Ctx, _: Principal, sent: UserChange, mut change: Change) -> Result<Written, Stop> {
    // Suspending ends the sessions of the account, which is Python's.
    if sent.status.as_deref() == Some("suspended") {
        return Err(Stop::Forward("a suspension ends sessions"));
    }
    let row = ctx.id("portal_user_id")?;
    let held: Option<String> = sqlx::query_scalar("SELECT id FROM oe_portal_user WHERE id = $1 FOR UPDATE")
        .bind(row)
        .fetch_optional(change.db())
        .await?;
    if held.is_none() {
        return Err(no_user());
    }
    let mut update = Update::new("oe_portal_user");
    let texts = [
        ("status", sent.status),
        ("full_name", sent.full_name),
        ("language", sent.language),
        ("timezone", sent.timezone),
    ];
    for (column, value) in texts {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    if let Some(opt_in) = sent.opt_in {
        update.put("notification_email_opt_in", opt_in, "");
    }
    update.run(row, change.db()).await?;
    let user: User = sqlx::query_as(users!("WHERE id = $1")).bind(row).fetch_one(change.db()).await?;
    let reply = Reply::json(&user)?;
    Ok(change.done(reply, History::Rows(Vec::new()), Events::Silent("the portal publishes nothing here")))
}

/// An administrator sees every rule, anybody else those whose resource lies in a project they can
/// open, as `accessible_project_ids` decides.
macro_rules! visible {
    () => {
        "($1::text IS NULL OR r.portal_user_id = $1) AND ($2::text IS NULL OR r.resource_type = $2) \
         AND ($3::bool OR CASE r.resource_type \
             WHEN 'project' THEN r.resource_id \
             WHEN 'document' THEN (SELECT project_id FROM oe_documents_document WHERE id = r.resource_id) \
             WHEN 'bim' THEN (SELECT project_id FROM oe_bim_model WHERE id = r.resource_id) \
             WHEN 'invoice' THEN (SELECT project_id FROM oe_finance_invoice WHERE id = r.resource_id) \
             WHEN 'contract' THEN (SELECT project_id FROM oe_contracts_contract WHERE id = r.resource_id) \
             WHEN 'agreement' THEN (SELECT project_id FROM oe_subcontractors_agreement WHERE id = r.resource_id) \
             WHEN 'service_contract' THEN (SELECT project_id FROM oe_service_contract WHERE id = r.resource_id) \
             WHEN 'po' THEN (SELECT project_id FROM oe_procurement_po WHERE id = r.resource_id) \
             END IN (SELECT j.id FROM oe_projects_project j WHERE j.owner_id = $4 \
                 OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                             WHERE m.user_id = $4) \
                 OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
                    IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $4)))"
    };
}

async fn list_rules(ctx: Ctx, user: Principal) -> Outcome {
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 200, 500)?;
    let holder = filter_id(&ctx, "portal_user_id")?;
    let kind = ctx.query("resource_type");
    let total: i64 = sqlx::query_scalar(concat!("SELECT count(*) FROM oe_portal_access_rule r WHERE ", visible!()))
        .bind(holder.as_deref())
        .bind(kind)
        .bind(user.is_admin())
        .bind(&user.id)
        .fetch_one(&ctx.pool)
        .await?;
    let items: Vec<AccessRule> = sqlx::query_as(concat!(
        "SELECT id, portal_user_id, resource_type, resource_id, permission, ",
        oe_core::moment!("granted_at"),
        " AS granted, granted_by, ",
        oe_core::moment!("expires_at"),
        " AS expires, ",
        oe_core::moment!("created_at"),
        " AS created, ",
        oe_core::moment!("updated_at"),
        " AS updated FROM oe_portal_access_rule r WHERE ",
        visible!(),
        " ORDER BY granted_at DESC LIMIT $5 OFFSET $6"
    ))
    .bind(holder.as_deref())
    .bind(kind)
    .bind(user.is_admin())
    .bind(&user.id)
    .bind(page.limit)
    .bind(page.offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Listed { items, total })
}

/// `_verify_resource_access`: nobody shares a resource of a project they cannot open.
async fn verify(ctx: &Ctx, user: &Principal, kind: &str, resource: &str) -> Result<(), Stop> {
    let sql = match kind {
        "project" => return projects::check(&ctx.pool, resource, user, Rule::Shared).await,
        "document" => "SELECT project_id FROM oe_documents_document WHERE id = $1",
        "bim" => "SELECT project_id FROM oe_bim_model WHERE id = $1",
        "invoice" => "SELECT project_id FROM oe_finance_invoice WHERE id = $1",
        "contract" => "SELECT project_id FROM oe_contracts_contract WHERE id = $1",
        "agreement" => "SELECT project_id FROM oe_subcontractors_agreement WHERE id = $1",
        "service_contract" => "SELECT project_id FROM oe_service_contract WHERE id = $1",
        "po" => "SELECT project_id FROM oe_procurement_po WHERE id = $1",
        _ => return Ok(()),
    };
    let found: Option<Option<String>> = sqlx::query_scalar(sql).bind(resource).fetch_optional(&ctx.pool).await?;
    match found.flatten() {
        Some(project) => projects::check(&ctx.pool, &project, user, Rule::Shared).await,
        None => Ok(()),
    }
}

struct Grant {
    holder: String,
    kind: String,
    resource: String,
    permission: String,
    expires: Option<Moment>,
}

impl Input for Grant {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        let permission =
            |value: &serde_json::Value| stripped(0, 20)(value).filter(|text| PERMISSIONS.contains(&text.as_str()));
        Ok(Self {
            holder: body.get("portal_user_id", id)?.required()?,
            kind: body.get("resource_type", stripped(1, 64))?.required()?,
            resource: body.get("resource_id", id)?.required()?,
            permission: body.get("permission", permission)?.or("view".to_owned())?,
            expires: body.get("expires_at", moment)?.optional(),
        })
    }
}

async fn grant(ctx: Ctx, user: Principal, new: Grant, mut change: Change) -> Result<Written, Stop> {
    verify(&ctx, &user, &new.kind, &new.resource).await?;
    // The account is locked, so that two grants at once do not both add a rule.
    let holder: Option<String> = sqlx::query_scalar("SELECT id FROM oe_portal_user WHERE id = $1 FOR UPDATE")
        .bind(&new.holder)
        .fetch_optional(change.db())
        .await?;
    if holder.is_none() {
        return Err(Stop::Forward("a grant to nobody"));
    }
    let held: Vec<String> = sqlx::query_scalar(
        "SELECT id FROM oe_portal_access_rule \
          WHERE portal_user_id = $1 AND resource_type = $2 AND resource_id = $3 FOR UPDATE",
    )
    .bind(&new.holder)
    .bind(&new.kind)
    .bind(&new.resource)
    .fetch_all(change.db())
    .await?;
    if held.len() > 1 {
        return Err(Stop::Forward("two rules for one resource"));
    }
    let expires = new.expires.as_ref().map(Moment::stored);
    let existing = held.into_iter().next();
    let fresh = existing.is_none();
    let row = existing.unwrap_or_else(new_id);
    let sql = if fresh {
        "INSERT INTO oe_portal_access_rule \
         (id, created_at, updated_at, portal_user_id, resource_type, resource_id, permission, granted_at, \
          granted_by, expires_at) \
         SELECT $1, t, t, $2, $3, $4, $5, t, $6, $7::text::timestamptz FROM clock_timestamp() t"
    } else {
        "UPDATE oe_portal_access_rule SET updated_at = t, permission = $5, granted_at = t, granted_by = $6, \
                expires_at = $7::text::timestamptz \
           FROM clock_timestamp() t WHERE id = $1 AND portal_user_id = $2 AND resource_type = $3 \
            AND resource_id = $4"
    };
    sqlx::query(sql)
        .bind(&row)
        .bind(&new.holder)
        .bind(&new.kind)
        .bind(&new.resource)
        .bind(&new.permission)
        .bind(&user.id)
        .bind(expires)
        .execute(change.db())
        .await?;
    let mut rule: AccessRule = sqlx::query_as(rules!("WHERE id = $1")).bind(&row).fetch_one(change.db()).await?;
    // A new rule answers the moment as it was sent, one read again answers it in UTC.
    if fresh {
        rule.expires = new.expires.as_ref().map(Moment::shown);
    }
    let reply = Reply::json(&rule)?.created();
    Ok(change.done(reply, History::Rows(Vec::new()), Events::Silent("the portal publishes nothing for a grant")))
}

async fn revoke(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("rule_id")?;
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT resource_type, resource_id FROM oe_portal_access_rule WHERE id = $1 FOR UPDATE")
            .bind(row)
            .fetch_optional(change.db())
            .await?;
    if let Some((kind, resource)) = found {
        verify(&ctx, &user, &kind, &resource).await?;
        sqlx::query("DELETE FROM oe_portal_access_rule WHERE id = $1").bind(row).execute(change.db()).await?;
    }
    Ok(change.done(
        Reply::nothing(),
        History::Rows(Vec::new()),
        Events::Silent("the portal publishes nothing for a revoked rule"),
    ))
}

async fn access_log(ctx: Ctx, _: Principal) -> Outcome {
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 100, 500)?;
    let holder = filter_id(&ctx, "portal_user_id")?;
    let items: Vec<Opened> = sqlx::query_as(concat!(
        "SELECT id, portal_user_id, document_type, document_id, action, ",
        oe_core::moment!("occurred_at"),
        " AS occurred, ip_address, ",
        oe_core::moment!("created_at"),
        " AS created FROM oe_portal_document_access_log \
          WHERE ($1::text IS NULL OR portal_user_id = $1) AND ($2::text IS NULL OR document_type = $2) \
          ORDER BY created_at DESC LIMIT $3 OFFSET $4"
    ))
    .bind(holder.as_deref())
    .bind(ctx.query("document_type"))
    .bind(page.limit)
    .bind(page.offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&items)
}
