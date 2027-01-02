//! Roles, approval points, internal reviews with their comments, and expert reports.
//!
//! Every refusal is translated, so Python gives it. A change of a role in a project with a binding
//! frame document, and a phase named in a project with a phase model, are left to Python too.

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule,
    State, Stop, Update, Written, approval,
    body::{flag, id, list, one_of, stripped},
    catalogues::{self, Pin},
    json::dumps,
    new_id,
    stored::{Id, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{NAMED, write::not_binding};

const REFUSED: Stop = Stop::Forward("a refusal that Python translates");
const PARTY_KINDS: [&str; 7] =
    ["owner", "lead_designer", "discipline_designer", "specialist", "checker", "authority", "contractor_designer"];
const ROLE_STATES: [&str; 4] = ["planned", "appointed", "active", "released"];
const AP_KINDS: [&str; 5] = ["owner_approval", "user_signoff", "cost_check", "authority", "internal_review"];
const OUTCOMES: [&str; 3] = ["accepted", "accepted_with_comments", "rework"];
const CHECKS: [&str; 3] = ["none", "optional", "required_by_rule"];
const FROZEN: [&str; 5] = ["submitted", "under_check", "remarks", "accepted", "rejected"];

/// From, to and what the history calls the move, in the order of the Python state machines.
type Machine = &'static [(&'static str, &'static str, &'static str)];

const ROLE: Machine = &[
    ("planned", "appointed", "appointed"),
    ("appointed", "active", "started"),
    ("planned", "active", "started without separate appointment"),
    ("active", "released", "released from the project"),
    ("appointed", "released", "released before start"),
];
const POINT: Machine = &[("rejected", "open", "reworked"), ("open", "in_review", "submitted to the approval route")];
const REVIEW: Machine = &[
    ("planned", "open", "review opened"),
    ("open", "comments_closed", "every comment answered and closed"),
    ("comments_closed", "open", "comment reopened"),
    ("comments_closed", "concluded", "outcome recorded"),
];
const COMMENT: Machine = &[
    ("open", "answered", "answered by the designer"),
    ("answered", "closed", "accepted by the reviewer"),
    ("answered", "open", "answer not accepted"),
    ("open", "rejected", "comment rejected"),
    ("answered", "rejected", "comment rejected"),
];
const REPORT: Machine = &[
    ("required", "commissioned", "commissioned"),
    ("commissioned", "in_progress", "work started"),
    ("in_progress", "submitted", "submitted"),
    ("submitted", "under_check", "under check"),
    ("submitted", "accepted", "accepted without independent check"),
    ("under_check", "remarks", "remarks issued"),
    ("remarks", "in_progress", "reworked"),
    ("under_check", "accepted", "accepted"),
    ("under_check", "rejected", "rejected"),
    ("rejected", "in_progress", "reworked after rejection"),
    ("required", "not_required", "not required, with rationale"),
    ("not_required", "required", "required again"),
];

/// `EntityFSM.allowed_from`, which sorts.
fn targets(machine: Machine, from: &str) -> impl Iterator<Item = &'static str> {
    let mut next: Vec<_> = machine.iter().filter(|edge| edge.0 == from).map(|edge| edge.1).collect();
    next.sort_unstable();
    next.into_iter()
}

fn edge(machine: Machine, from: &str, to: &str) -> Result<&'static str, Stop> {
    machine.iter().find(|edge| edge.0 == from && edge.1 == to).map(|edge| edge.2).ok_or(REFUSED)
}

pub fn routes(module: Module) -> Module {
    let module = permits::routes(module);
    let of_project = |permission| Access::Project { permission: Some(permission), rule: Rule::Shared };
    let read = of_project("design.read");
    let edit = of_project("design.edit");
    macro_rules! path {
        ($tail:literal) => {
            concat!("/api/v1/design-management/projects/{project_id}/", $tail)
        };
    }
    module
        .get("roles_list", path!("roles"), read, State::On, roles_list)
        .write_body("roles_create", Method::POST, path!("roles"), edit, State::On, roles_create)
        .write_body("roles_patch", Method::PATCH, path!("roles/{role_id}"), edit, State::On, roles_patch)
        .write("roles_delete", Method::DELETE, path!("roles/{role_id}"), edit, State::On, roles_delete)
        .get("ap_list", path!("approval-points"), read, State::On, ap_list)
        .write_body("ap_create", Method::POST, path!("approval-points"), edit, State::On, ap_create)
        .write_body("ap_patch", Method::PATCH, path!("approval-points/{ap_id}"), edit, State::On, ap_patch)
        .write("ap_submit", Method::POST, path!("approval-points/{ap_id}/submit"), edit, State::On, ap_submit)
        .write("ap_reopen", Method::POST, path!("approval-points/{ap_id}/reopen"), edit, State::On, ap_reopen)
        .get("rev_list", path!("reviews"), read, State::On, rev_list)
        .write_body("rev_create", Method::POST, path!("reviews"), edit, State::On, rev_create)
        .write_body("rev_transition", Method::POST, path!("reviews/{rid}/transition"), edit, State::On, rev_transition)
        .write_body("rev_conclude", Method::POST, path!("reviews/{rid}/conclude"), edit, State::On, rev_conclude)
        .get("rev_comments", path!("reviews/{rid}/comments"), read, State::On, rev_comments)
        .write_body("rev_comment_add", Method::POST, path!("reviews/{rid}/comments"), edit, State::On, comment_add)
        .write_body("comment_move", Method::POST, path!("comments/{cid}/transition"), edit, State::On, comment_move)
        .get("rpt_list", path!("reports"), read, State::On, rpt_list)
        .write_body("rpt_create", Method::POST, path!("reports"), edit, State::On, rpt_create)
        .write_body("rpt_patch", Method::PATCH, path!("reports/{rid}"), edit, State::On, rpt_patch)
        .write_body("rpt_transition", Method::POST, path!("reports/{rid}/transition"), edit, State::On, rpt_transition)
        .write("rpt_sync", Method::POST, path!("reports/{rid}/sync"), edit, State::On, rpt_sync)
}

/// What the caller may do, as `Caller` of the Python router has it.
#[derive(Clone, Copy)]
struct Caller {
    edit: bool,
    manage: bool,
}

fn caller(ctx: &Ctx, user: &Principal) -> Result<Caller, Stop> {
    Ok(Caller { edit: ctx.holds(user, "design.edit")?, manage: ctx.holds(user, "design.manage")? })
}

fn can(applies: bool, reason: Option<&str>) -> Value {
    json!({"allowed": applies && reason.is_none(), "applies": applies, "reason": reason})
}

impl Caller {
    /// One action that needs `design.edit`, with what would refuse it.
    fn edit(self, refused: Option<&str>, applies: bool) -> Value {
        can(applies, if self.edit { refused } else { Some("forbidden") })
    }
}

#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: usize,
    offset: usize,
    limit: usize,
}

fn page<T: Serialize>(items: Vec<T>) -> Outcome {
    let total = items.len();
    Reply::json(&Page { items, total, offset: 0, limit: total })
}

/// The rows of a table with their timestamps, as `_out` writes them.
macro_rules! select {
    ($columns:expr, $table:literal, $tail:literal) => {
        concat!(
            "SELECT t.id, ",
            isoformat!("t.created_at"),
            " AS created_at, ",
            isoformat!("t.updated_at"),
            " AS updated_at, t.project_id, ",
            $columns,
            " FROM ",
            $table,
            " t WHERE t.project_id = $1 ",
            $tail
        )
    };
}

fn audit(entity_type: &'static str, id: &str, action: &'static str, metadata: Value) -> History {
    let metadata = match metadata {
        Value::Object(map) => map,
        _ => Map::new(),
    };
    History::Rows(vec![Activity { entity_type, entity_id: id.to_owned(), action, module: None, metadata }])
}

/// The row `EntityFSM.apply` adds for one move.
pub(crate) fn moved(
    entity_type: &'static str,
    id: &str,
    project: &str,
    from: &str,
    to: &str,
    description: &str,
) -> History {
    let mut metadata = Map::new();
    metadata.insert("project_id".to_owned(), Value::from(project));
    metadata.insert("transition_description".to_owned(), Value::from(description));
    let row = Activity { entity_type, entity_id: id.to_owned(), action: "status_changed", module: None, metadata };
    History::Moved { row, from: from.to_owned(), to: to.to_owned() }
}

fn silent() -> History {
    History::Silent("Python keeps no history of this change")
}

fn quiet() -> Events {
    Events::Silent("Python publishes no event for this change")
}

fn event(name: &'static str, object: String, data: Value) -> Events {
    Events::Send(vec![Event { name, source_module: "oe_design_management", object, data }])
}

/// A field that may be left out but never sent as `null`.
fn kept<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(REFUSED),
        sent => Ok(sent.flatten()),
    }
}

/// `Field(max_length=most)` of a schema that strips.
fn short(most: usize) -> impl Fn(&Value) -> Option<String> {
    stripped(0, most)
}

/// The pattern of a record code.
pub(crate) fn code(value: &Value) -> Option<String> {
    stripped(1, 40)(value).filter(|code| {
        code.starts_with(|first: char| first.is_ascii_alphanumeric())
            && code.chars().all(|c| c.is_ascii_alphanumeric() || "._-".contains(c))
    })
}

async fn lock(db: &mut PgConnection, project: &str, scope: &str) -> Result<(), Stop> {
    sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))")
        .bind(format!("design_management:{scope}:{project}"))
        .execute(db)
        .await?;
    Ok(())
}

/// `_next_code`: the count plus one, or the first free number after it.
pub(crate) async fn next_code(
    db: &mut PgConnection,
    table: &'static str,
    project: &str,
    prefix: &str,
) -> Result<String, Stop> {
    lock(db, project, table).await?;
    let taken: Vec<String> = sqlx::query_scalar(match table {
        "oe_design_role" => "SELECT code FROM oe_design_role WHERE project_id = $1",
        "oe_design_approval_point" => "SELECT code FROM oe_design_approval_point WHERE project_id = $1",
        "oe_design_review" => "SELECT code FROM oe_design_review WHERE project_id = $1",
        "oe_design_permit" => "SELECT code FROM oe_design_permit WHERE project_id = $1",
        "oe_design_deliverable" => "SELECT code FROM oe_design_deliverable WHERE project_id = $1",
        "oe_design_release" => "SELECT code FROM oe_design_release WHERE project_id = $1",
        _ => "SELECT code FROM oe_design_report WHERE project_id = $1",
    })
    .bind(project)
    .fetch_all(db)
    .await?;
    let mut number = taken.len() + 1;
    loop {
        let code = format!("{prefix}-{number:03}");
        if !taken.contains(&code) {
            return Ok(code);
        }
        number += 1;
    }
}

/// `_unique_code`; `but` is the row that may hold it, `""` for none.
pub(crate) async fn unique(
    db: &mut PgConnection,
    table: &'static str,
    project: &str,
    code: &str,
    but: &str,
) -> Result<(), Stop> {
    let taken: bool = sqlx::query_scalar(match table {
        "oe_design_role" => {
            "SELECT EXISTS (SELECT 1 FROM oe_design_role WHERE project_id = $1 AND code = $2 AND id <> $3)"
        }
        "oe_design_approval_point" => {
            "SELECT EXISTS (SELECT 1 FROM oe_design_approval_point WHERE project_id = $1 AND code = $2 AND id <> $3)"
        }
        "oe_design_review" => {
            "SELECT EXISTS (SELECT 1 FROM oe_design_review WHERE project_id = $1 AND code = $2 AND id <> $3)"
        }
        "oe_design_permit" => {
            "SELECT EXISTS (SELECT 1 FROM oe_design_permit WHERE project_id = $1 AND code = $2 AND id <> $3)"
        }
        "oe_design_deliverable" => {
            "SELECT EXISTS (SELECT 1 FROM oe_design_deliverable WHERE project_id = $1 AND code = $2 AND id <> $3)"
        }
        "oe_design_release" => {
            "SELECT EXISTS (SELECT 1 FROM oe_design_release WHERE project_id = $1 AND code = $2 AND id <> $3)"
        }
        _ => "SELECT EXISTS (SELECT 1 FROM oe_design_report WHERE project_id = $1 AND code = $2 AND id <> $3)",
    })
    .bind(project)
    .bind(code)
    .bind(but)
    .fetch_one(db)
    .await?;
    if taken { Err(REFUSED) } else { Ok(()) }
}

/// `_get` of a record another one points at.
async fn exists(db: &mut PgConnection, sql: &'static str, id: &str, project: &str) -> Result<(), Stop> {
    let found: bool = sqlx::query_scalar(sql).bind(id).bind(project).fetch_one(db).await?;
    if found { Ok(()) } else { Err(REFUSED) }
}

const A_ROLE: &str = "SELECT EXISTS (SELECT 1 FROM oe_design_role WHERE id = $1 AND project_id = $2)";

/// Without a phase model every phase goes and none is required; with one Python judges.
async fn no_phase_model(db: &mut PgConnection, project: &str) -> Result<(), Stop> {
    let pinned: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_governance_model WHERE project_id = $1)")
        .bind(project)
        .fetch_one(db)
        .await?;
    if pinned { Err(Stop::Forward("the project has a phase model")) } else { Ok(()) }
}

// Roles.

#[derive(Serialize, FromRow)]
struct Role {
    project_id: Id,
    code: String,
    title: String,
    party_kind: String,
    discipline_code: Option<String>,
    contact_id: Option<Id>,
    user_id: Option<Id>,
    originator_code: Option<String>,
    contract_package_id: Option<Id>,
    responsible_wbs_ids: Stored<Vec<String>>,
    status: String,
    id: Id,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    state: String,
    #[sqlx(skip)]
    can: Value,
}

macro_rules! roles {
    ($tail:literal) => {
        select!(
            "t.code, t.title, t.party_kind, t.discipline_code, t.contact_id, t.user_id, t.originator_code, \
             t.contract_package_id, t.responsible_wbs_ids::text AS responsible_wbs_ids, t.status",
            "oe_design_role",
            $tail
        )
    };
}

fn role_can(mut role: Role, who: Caller) -> Role {
    let moves: Map<String, Value> =
        targets(ROLE, &role.status).map(|to| (to.to_owned(), who.edit(None, true))).collect();
    role.state.clone_from(&role.status);
    role.can = json!({"transitions": moves});
    role
}

async fn roles_list(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let mut db = ctx.pool.acquire().await?;
    let rows: Vec<Role> =
        sqlx::query_as(roles!("ORDER BY t.code")).bind(project).fetch_all(&mut *db).await.map_err(failed)?;
    if !rows.is_empty() {
        not_bound(&mut db, project).await?;
    }
    let who = caller(&ctx, &user)?;
    page(rows.into_iter().map(|row| role_can(row, who)).collect::<Vec<_>>())
}

/// The `can` flags of a role read the binding state, which Python decides.
async fn not_bound(db: &mut PgConnection, project: &str) -> Result<(), Stop> {
    let bound: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_governance_document WHERE project_id = $1 AND status = 'binding')",
    )
    .bind(project)
    .fetch_one(db)
    .await?;
    if bound { Err(Stop::Forward("the project has a binding frame document")) } else { Ok(()) }
}

async fn role_reply(ctx: &Ctx, user: &Principal, db: &mut PgConnection, id: &str) -> Result<Reply, Stop> {
    let row: Role =
        sqlx::query_as(roles!("AND t.id = $2")).bind(ctx.project()?).bind(id).fetch_one(db).await.map_err(failed)?;
    Reply::json(&role_can(row, caller(ctx, user)?))
}

struct RoleBody {
    code: Option<String>,
    title: Option<String>,
    party: Option<String>,
    discipline: Option<Option<String>>,
    contact: Option<Option<String>>,
    user: Option<Option<String>>,
    originator: Option<Option<String>>,
    package: Option<Option<String>>,
    nodes: Option<Vec<String>>,
    state: Option<String>,
}

impl Input for RoleBody {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "code",
            "title",
            "party_kind",
            "discipline_code",
            "contact_id",
            "user_id",
            "originator_code",
            "contract_package_id",
            "responsible_wbs_ids",
            "state",
        ])?;
        let originator =
            |value: &Value| short(20)(value).filter(|text| text.chars().all(|c| c.is_ascii_alphanumeric()));
        Ok(Self {
            code: kept(fields.get("code", code)?.sent())?,
            title: kept(fields.get("title", short(255))?.sent())?,
            party: kept(fields.get("party_kind", one_of(&PARTY_KINDS))?.sent())?,
            discipline: fields.get("discipline_code", short(20))?.sent(),
            contact: fields.get("contact_id", id)?.sent(),
            user: fields.get("user_id", id)?.sent(),
            originator: fields.get("originator_code", originator)?.sent(),
            package: fields.get("contract_package_id", id)?.sent(),
            nodes: kept(fields.get("responsible_wbs_ids", list(0, usize::MAX, id))?.sent())?,
            state: kept(fields.get("state", one_of(&ROLE_STATES))?.sent())?,
        })
    }
}

/// The nodes exist in the project and none is closed.
async fn usable(db: &mut PgConnection, project: &str, nodes: &[String]) -> Result<(), Stop> {
    for node in nodes {
        let found: Option<Option<String>> =
            sqlx::query_scalar("SELECT metadata::text FROM oe_projects_wbs WHERE id = $1 AND project_id = $2")
                .bind(node)
                .bind(project)
                .fetch_optional(&mut *db)
                .await?;
        let stored = found.ok_or(REFUSED)?;
        let meta: Value = stored.and_then(|text| serde_json::from_str(&text).ok()).unwrap_or_default();
        match meta.get("closed") {
            None | Some(Value::Null | Value::Bool(false)) => {}
            Some(_) => return Err(REFUSED),
        }
    }
    Ok(())
}

/// A discipline designer has an originator code of their own.
async fn check_originator(
    db: &mut PgConnection,
    project: &str,
    id: &str,
    party: &str,
    originator: Option<&str>,
) -> Result<(), Stop> {
    if party != "discipline_designer" {
        return Ok(());
    }
    let originator = originator.filter(|text| !text.trim().is_empty()).ok_or(REFUSED)?;
    lock(db, project, "originator").await?;
    let taken: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_design_role WHERE project_id = $1 AND upper(originator_code) = $2 \
         AND id <> $3 AND party_kind = 'discipline_designer' AND status <> 'released')",
    )
    .bind(project)
    .bind(originator.to_uppercase())
    .bind(id)
    .fetch_one(db)
    .await?;
    if taken { Err(REFUSED) } else { Ok(()) }
}

/// `(originator_code or "").strip().upper() or None`
fn upper(originator: Option<String>) -> Option<String> {
    originator.map(|text| text.trim().to_uppercase()).filter(|text| !text.is_empty())
}

fn texts(values: Vec<String>) -> String {
    dumps(&Value::from(values))
}

async fn roles_create(ctx: Ctx, user: Principal, new: RoleBody, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let party = new.party.ok_or(REFUSED)?;
    not_binding(&mut change, project).await?;
    // The contact of the caller's tenant is Python's to check.
    if new.contact.flatten().is_some() {
        return Err(Stop::Forward("a contact is named"));
    }
    let nodes = new.nodes.unwrap_or_default();
    usable(change.db(), project, &nodes).await?;
    let code = match new.code {
        Some(code) => code,
        None => next_code(change.db(), "oe_design_role", project, "ROLE").await?,
    };
    let id = new_id();
    let originator = upper(new.originator.flatten());
    lock(change.db(), project, "oe_design_role").await?;
    check_originator(change.db(), project, &id, &party, originator.as_deref()).await?;
    unique(change.db(), "oe_design_role", project, &code, "").await?;
    sqlx::query(
        "INSERT INTO oe_design_role (id, created_at, updated_at, project_id, code, title, party_kind, \
         discipline_code, user_id, originator_code, contract_package_id, responsible_wbs_ids, status) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10::text::json, 'planned' FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(&code)
    .bind(new.title.unwrap_or_default())
    .bind(&party)
    .bind(new.discipline.flatten().filter(|text| !text.is_empty()))
    .bind(new.user.flatten())
    .bind(originator)
    .bind(new.package.flatten())
    .bind(texts(nodes))
    .execute(change.db())
    .await?;
    let reply = role_reply(&ctx, &user, change.db(), &id).await?.created();
    let history = audit("design_role", &id, "created", json!({"code": code}));
    Ok(change.done(reply, history, quiet()))
}

#[derive(FromRow)]
struct HeldRole {
    code: String,
    title: String,
    party_kind: String,
    discipline_code: Option<String>,
    contact_id: Option<String>,
    user_id: Option<String>,
    originator_code: Option<String>,
    contract_package_id: Option<String>,
    responsible_wbs_ids: String,
    status: String,
}

async fn roles_patch(ctx: Ctx, user: Principal, new: RoleBody, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("role_id")?;
    not_binding(&mut change, project).await?;
    if new.contact.as_ref().is_some_and(Option::is_some) {
        return Err(Stop::Forward("a contact is named"));
    }
    let held: Option<HeldRole> = sqlx::query_as(
        "SELECT code, title, party_kind, discipline_code, contact_id::text, user_id::text, originator_code, \
         contract_package_id::text, responsible_wbs_ids::text, status \
         FROM oe_design_role WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(id)
    .bind(project)
    .fetch_optional(change.db())
    .await?;
    let held = held.ok_or(REFUSED)?;
    let mut history = Vec::new();
    let mut update = Update::new("oe_design_role");
    if let Some(state) = new.state.filter(|state| *state != held.status) {
        let description = edge(ROLE, &held.status, &state)?;
        history.push(moved("design_role", id, project, &held.status, &state, description));
        update.put("status", state, "");
    }
    if let Some(title) = new.title {
        update.set("title", &held.title, title);
    }
    if let Some(discipline) = new.discipline {
        update.set("discipline_code", &held.discipline_code, discipline);
    }
    let party = new.party.clone().unwrap_or_else(|| held.party_kind.clone());
    if let Some(party) = new.party {
        update.set("party_kind", &held.party_kind, party);
    }
    if let Some(contact) = new.contact {
        update.set("contact_id", &held.contact_id, contact);
    }
    if let Some(person) = new.user {
        update.set("user_id", &held.user_id, person);
    }
    if let Some(package) = new.package {
        update.set("contract_package_id", &held.contract_package_id, package);
    }
    let originator = match new.originator {
        Some(sent) => {
            let sent = upper(sent);
            update.set("originator_code", &held.originator_code, sent.clone());
            sent
        }
        None => held.originator_code.clone(),
    };
    if let Some(nodes) = new.nodes {
        usable(change.db(), project, &nodes).await?;
        let nodes = Value::from(nodes);
        if serde_json::from_str::<Value>(&held.responsible_wbs_ids).ok().as_ref() != Some(&nodes) {
            update.put("responsible_wbs_ids", dumps(&nodes), "::text::json");
        }
    }
    if let Some(code) = new.code {
        unique(change.db(), "oe_design_role", project, &code, id).await?;
        update.set("code", &held.code, code);
    }
    check_originator(change.db(), project, id, &party, originator.as_deref()).await?;
    update.run(id, change.db()).await?;
    let reply = role_reply(&ctx, &user, change.db(), id).await?;
    history.push(audit("design_role", id, "updated", Value::Null));
    Ok(change.done(reply, History::Several(history), quiet()))
}

async fn roles_delete(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("role_id")?;
    not_binding(&mut change, project).await?;
    exists(change.db(), A_ROLE, id, project).await?;
    sqlx::query("SELECT id FROM oe_design_role WHERE id = $1 FOR UPDATE").bind(id).execute(change.db()).await?;
    let used: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_design_drawing WHERE project_id = $1 AND role_id = $2) \
         OR EXISTS (SELECT 1 FROM oe_design_deliverable WHERE project_id = $1 AND role_id = $2) \
         OR EXISTS (SELECT 1 FROM oe_design_approval_point WHERE project_id = $1 AND approver_role_id = $2) \
         OR EXISTS (SELECT 1 FROM oe_design_report \
                     WHERE project_id = $1 AND (author_role_id = $2 OR checker_role_id = $2)) \
         OR EXISTS (SELECT 1 FROM oe_design_dist_rule WHERE project_id = $1 AND recipient_role_id = $2) \
         OR EXISTS (SELECT 1 FROM oe_design_review_comment WHERE project_id = $1 AND answered_by_role_id = $2) \
         OR EXISTS (SELECT 1 FROM oe_design_setup WHERE project_id = $1 AND lead_designer_role_id = $2) \
         OR EXISTS (SELECT 1 FROM oe_design_review \
                     WHERE project_id = $1 AND strpos(reviewer_role_ids::text, $2) > 0)",
    )
    .bind(project)
    .bind(id)
    .fetch_one(change.db())
    .await?;
    if used {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_design_role WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = audit("design_role", id, "deleted", Value::Null);
    Ok(change.done(Reply::empty(), history, quiet()))
}

// Approval points.

#[derive(Serialize, FromRow)]
struct Point {
    project_id: Id,
    code: String,
    title: String,
    phase_code: Option<String>,
    kind: String,
    governance_gate_id: Option<Id>,
    approver_role_id: Option<Id>,
    status: String,
    approval_instance_id: Option<Id>,
    submitted_by: Option<Id>,
    decided_by: Option<Id>,
    decided_at: Option<String>,
    note: String,
    id: Id,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    state: String,
    #[sqlx(skip)]
    can: Value,
}

macro_rules! points {
    ($tail:literal) => {
        select!(
            concat!(
                "t.code, t.title, t.phase_code, t.kind, t.governance_gate_id, t.approver_role_id, t.status, \
                 t.approval_instance_id, t.submitted_by, t.decided_by, ",
                isoformat!("t.decided_at"),
                " AS decided_at, t.note"
            ),
            "oe_design_approval_point",
            $tail
        )
    };
}

/// Whether `_pinned_route` finds a route for approval points.
async fn has_route(db: &mut PgConnection, project: &str) -> Result<bool, Stop> {
    Ok(sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_approval_routes_route r WHERE r.is_active \
         AND r.target_kind = 'design_approval_point' AND (r.project_id = $1 OR r.project_id IS NULL) \
         AND COALESCE((SELECT approval_route_id::text FROM oe_design_setup WHERE project_id = $1), r.id::text) \
             = r.id::text)",
    )
    .bind(project)
    .fetch_one(db)
    .await?)
}

fn point_can(mut point: Point, who: Caller, route: bool) -> Point {
    let submits = matches!(point.status.as_str(), "open" | "rejected");
    let refused = (submits && !route).then_some("no_approval_route");
    point.can = json!({
        "transitions": {},
        "submit": who.edit(refused, submits),
        "reopen": who.edit(None, point.status == "rejected"),
    });
    point.state.clone_from(&point.status);
    point
}

async fn ap_list(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let mut db = ctx.pool.acquire().await?;
    // A verdict whose event never arrived is applied by the Python read.
    let behind: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM (\
             SELECT approval_instance_id AS i FROM oe_design_approval_point \
              WHERE project_id = $1 AND status = 'in_review' AND approval_instance_id IS NOT NULL \
             UNION ALL SELECT approval_instance_id FROM oe_design_release \
              WHERE project_id = $1 AND status = 'ready' AND approval_status = 'pending' \
                AND approval_instance_id IS NOT NULL) w \
           LEFT JOIN oe_approval_routes_instance n ON n.id::text = w.i::text \
          WHERE n.status IS DISTINCT FROM 'pending')",
    )
    .bind(project)
    .fetch_one(&mut *db)
    .await?;
    if behind {
        return Err(Stop::Forward("an approval verdict is waiting to be applied"));
    }
    let rows: Vec<Point> =
        sqlx::query_as(points!("ORDER BY t.code")).bind(project).fetch_all(&mut *db).await.map_err(failed)?;
    let route = has_route(&mut db, project).await?;
    let who = caller(&ctx, &user)?;
    page(rows.into_iter().map(|row| point_can(row, who, route)).collect::<Vec<_>>())
}

async fn point_reply(ctx: &Ctx, user: &Principal, db: &mut PgConnection, id: &str) -> Result<Reply, Stop> {
    let project = ctx.project()?;
    let row: Point =
        sqlx::query_as(points!("AND t.id = $2")).bind(project).bind(id).fetch_one(&mut *db).await.map_err(failed)?;
    let route = has_route(db, project).await?;
    Reply::json(&point_can(row, caller(ctx, user)?, route))
}

struct PointBody {
    code: Option<String>,
    title: Option<String>,
    phase: Option<Option<String>>,
    kind: Option<String>,
    gate: Option<Option<String>>,
    role: Option<Option<String>>,
    note: Option<String>,
}

impl Input for PointBody {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "code",
            "title",
            "phase_code",
            "kind",
            "governance_gate_id",
            "approver_role_id",
            "note",
        ])?;
        Ok(Self {
            code: kept(fields.get("code", code)?.sent())?,
            title: kept(fields.get("title", short(255))?.sent())?,
            phase: fields.get("phase_code", stripped(1, 64))?.sent(),
            kind: kept(fields.get("kind", one_of(&AP_KINDS))?.sent())?,
            gate: fields.get("governance_gate_id", id)?.sent(),
            role: fields.get("approver_role_id", id)?.sent(),
            note: kept(fields.get("note", short(4000))?.sent())?,
        })
    }
}

async fn ap_create(ctx: Ctx, user: Principal, new: PointBody, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let kind = new.kind.ok_or(REFUSED)?;
    let (phase, role) = (new.phase.flatten(), new.role.flatten());
    if phase.is_some() {
        no_phase_model(change.db(), project).await?;
    }
    if let Some(role) = &role {
        exists(change.db(), A_ROLE, role, project).await?;
    }
    if new.gate.flatten().is_some() {
        return Err(Stop::Forward("a governance gate is named"));
    }
    let code = match new.code {
        Some(code) => code,
        None => next_code(change.db(), "oe_design_approval_point", project, "AP").await?,
    };
    unique(change.db(), "oe_design_approval_point", project, &code, "").await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_design_approval_point (id, created_at, updated_at, project_id, code, title, phase_code, \
         kind, approver_role_id, status, note) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, 'open', $8 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(&code)
    .bind(new.title.unwrap_or_default())
    .bind(phase)
    .bind(kind)
    .bind(role)
    .bind(new.note.unwrap_or_default())
    .execute(change.db())
    .await?;
    let reply = point_reply(&ctx, &user, change.db(), &id).await?.created();
    let history = audit("design_approval_point", &id, "created", json!({"code": code}));
    Ok(change.done(reply, history, quiet()))
}

#[derive(FromRow)]
struct HeldPoint {
    title: String,
    phase_code: Option<String>,
    kind: String,
    governance_gate_id: Option<String>,
    approver_role_id: Option<String>,
    status: String,
    note: String,
}

async fn held_point(db: &mut PgConnection, project: &str, id: &str) -> Result<HeldPoint, Stop> {
    let held: Option<HeldPoint> = sqlx::query_as(
        "SELECT title, phase_code, kind, governance_gate_id::text, approver_role_id::text, status, note \
         FROM oe_design_approval_point WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(id)
    .bind(project)
    .fetch_optional(db)
    .await?;
    held.ok_or(REFUSED)
}

async fn ap_patch(ctx: Ctx, user: Principal, new: PointBody, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("ap_id")?;
    let held = held_point(change.db(), project, id).await?;
    if !matches!(held.status.as_str(), "open" | "rejected") {
        return Err(REFUSED);
    }
    if new.phase.as_ref().is_some_and(Option::is_some) {
        no_phase_model(change.db(), project).await?;
    }
    if let Some(Some(role)) = &new.role {
        exists(change.db(), A_ROLE, role, project).await?;
    }
    if new.gate.as_ref().is_some_and(Option::is_some) {
        return Err(Stop::Forward("a governance gate is named"));
    }
    let mut update = Update::new("oe_design_approval_point");
    if let Some(title) = new.title {
        update.set("title", &held.title, title);
    }
    if let Some(phase) = new.phase {
        update.set("phase_code", &held.phase_code, phase);
    }
    if let Some(kind) = new.kind {
        update.set("kind", &held.kind, kind);
    }
    if let Some(note) = new.note {
        update.set("note", &held.note, note);
    }
    if let Some(gate) = new.gate {
        update.set("governance_gate_id", &held.governance_gate_id, gate);
    }
    if let Some(role) = new.role {
        update.set("approver_role_id", &held.approver_role_id, role);
    }
    update.run(id, change.db()).await?;
    let reply = point_reply(&ctx, &user, change.db(), id).await?;
    Ok(change.done(reply, silent(), quiet()))
}

async fn ap_reopen(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("ap_id")?;
    let held = held_point(change.db(), project, id).await?;
    let description = edge(POINT, &held.status, "open")?;
    sqlx::query(
        "UPDATE oe_design_approval_point SET status = 'open', approval_instance_id = NULL, decided_by = NULL, \
         decided_at = NULL, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .execute(change.db())
    .await?;
    let reply = point_reply(&ctx, &user, change.db(), id).await?;
    let history = History::Because {
        reason: "reopened after rejection".to_owned(),
        history: Box::new(moved("design_approval_point", id, project, &held.status, "open", description)),
    };
    let events = event(
        "design_management.approval_point.open",
        format!("design_approval_point:{id}"),
        json!({"project_id": project, "approval_point_id": id}),
    );
    Ok(change.done(reply, history, events))
}

/// `_pinned_route` for approval points, then the moves to `in_review` and the start of the route.
async fn ap_submit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("ap_id")?;
    let held = held_point(change.db(), project, id).await?;
    let mut history = Vec::new();
    let from = if held.status == "rejected" {
        let description = edge(POINT, &held.status, "open")?;
        history.push(moved("design_approval_point", id, project, &held.status, "open", description));
        "open"
    } else {
        held.status.as_str()
    };
    let description = edge(POINT, from, "in_review")?;
    history.push(moved("design_approval_point", id, project, from, "in_review", description));
    let route: Option<String> = sqlx::query_scalar(
        "SELECT r.id::text FROM oe_approval_routes_route r WHERE r.is_active \
         AND r.target_kind = 'design_approval_point' AND (r.project_id = $1 OR r.project_id IS NULL) \
         AND COALESCE((SELECT approval_route_id::text FROM oe_design_setup WHERE project_id = $1), r.id::text) \
             = r.id::text ORDER BY r.project_id IS NULL, r.created_at LIMIT 1",
    )
    .bind(project)
    .fetch_optional(change.db())
    .await?;
    let route = route.ok_or(REFUSED)?;
    let (started, began, instance) = approval::start(&mut change, &user, &route, "design_approval_point", id).await?;
    history.push(began);
    sqlx::query(
        "UPDATE oe_design_approval_point SET status = 'in_review', approval_instance_id = $2, submitted_by = $3, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .bind(&started.id)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = point_reply(&ctx, &user, change.db(), id).await?;
    let submitted = Event {
        name: "design_management.approval_point.submitted",
        source_module: "oe_design_management",
        object: format!("design_approval_point:{id}"),
        data: json!({"project_id": project, "approval_point_id": id}),
    };
    Ok(change.done(reply, History::Several(history), Events::Send(vec![instance, submitted])))
}

// Internal reviews.

#[derive(Serialize, FromRow)]
struct Review {
    project_id: Id,
    code: String,
    title: String,
    phase_code: Option<String>,
    deliverable_ids: Stored<Vec<String>>,
    reviewer_role_ids: Stored<Vec<String>>,
    status: String,
    outcome: Option<String>,
    concluded_by: Option<Id>,
    concluded_at: Option<String>,
    id: Id,
    created_at: String,
    updated_at: String,
    /// Comments not yet settled, and those of them above `minor`.
    #[serde(skip)]
    open: i64,
    #[serde(skip)]
    major: i64,
    #[sqlx(skip)]
    state: String,
    #[sqlx(skip)]
    can: Value,
    #[sqlx(skip)]
    #[serde(skip_serializing_if = "Option::is_none")]
    comments_open: Option<i64>,
    #[sqlx(skip)]
    #[serde(skip_serializing_if = "Option::is_none")]
    comments_major_open: Option<i64>,
}

macro_rules! reviews {
    ($tail:literal) => {
        select!(
            concat!(
                "t.code, t.title, t.phase_code, t.deliverable_ids::text AS deliverable_ids, \
                 t.reviewer_role_ids::text AS reviewer_role_ids, t.status, t.outcome, t.concluded_by, ",
                isoformat!("t.concluded_at"),
                " AS concluded_at, \
                 (SELECT count(*) FROM oe_design_review_comment c WHERE c.project_id = t.project_id \
                    AND c.review_id = t.id AND c.status IN ('open', 'answered')) AS open, \
                 (SELECT count(*) FROM oe_design_review_comment c WHERE c.project_id = t.project_id \
                    AND c.review_id = t.id AND c.status IN ('open', 'answered') AND c.severity <> 'minor') AS major"
            ),
            "oe_design_review",
            $tail
        )
    };
}

fn review_can(mut review: Review, who: Caller) -> Review {
    let moves: Map<String, Value> = targets(REVIEW, &review.status)
        .filter(|to| *to != "concluded")
        .map(|to| {
            let refused = (to == "comments_closed" && review.open > 0).then_some("review_comments_open");
            (to.to_owned(), who.edit(refused, true))
        })
        .collect();
    review.can = json!({
        "transitions": moves,
        "conclude": who.edit(None, review.status == "comments_closed"),
    });
    review.state.clone_from(&review.status);
    review
}

async fn rev_list(ctx: Ctx, user: Principal) -> Outcome {
    let rows: Vec<Review> =
        sqlx::query_as(reviews!("ORDER BY t.code")).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    let who = caller(&ctx, &user)?;
    let rows = rows.into_iter().map(|row| {
        let mut row = review_can(row, who);
        (row.comments_open, row.comments_major_open) = (Some(row.open), Some(row.major));
        row
    });
    page(rows.collect::<Vec<_>>())
}

async fn review_reply(ctx: &Ctx, user: &Principal, db: &mut PgConnection, id: &str) -> Result<Reply, Stop> {
    let row: Review =
        sqlx::query_as(reviews!("AND t.id = $2")).bind(ctx.project()?).bind(id).fetch_one(db).await.map_err(failed)?;
    Reply::json(&review_can(row, caller(ctx, user)?))
}

struct ReviewBody {
    code: Option<String>,
    title: Option<String>,
    phase: Option<String>,
    deliverables: Vec<String>,
    roles: Vec<String>,
}

impl Input for ReviewBody {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["code", "title", "phase_code", "deliverable_ids", "reviewer_role_ids"])?;
        Ok(Self {
            code: fields.get("code", code)?.optional(),
            title: fields.get("title", short(255))?.optional(),
            phase: fields.get("phase_code", stripped(1, 64))?.optional(),
            deliverables: kept(fields.get("deliverable_ids", list(0, usize::MAX, id))?.sent())?.unwrap_or_default(),
            roles: kept(fields.get("reviewer_role_ids", list(0, usize::MAX, id))?.sent())?.unwrap_or_default(),
        })
    }
}

async fn rev_create(ctx: Ctx, user: Principal, new: ReviewBody, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    no_phase_model(change.db(), project).await?;
    for deliverable in &new.deliverables {
        let sql = "SELECT EXISTS (SELECT 1 FROM oe_design_deliverable WHERE id = $1 AND project_id = $2)";
        exists(change.db(), sql, deliverable, project).await?;
    }
    for role in &new.roles {
        exists(change.db(), A_ROLE, role, project).await?;
    }
    let code = match new.code {
        Some(code) => code,
        None => next_code(change.db(), "oe_design_review", project, "REV").await?,
    };
    unique(change.db(), "oe_design_review", project, &code, "").await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_design_review (id, created_at, updated_at, project_id, code, title, phase_code, \
         deliverable_ids, reviewer_role_ids, status) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::json, $7::text::json, 'planned' FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(&code)
    .bind(new.title.filter(|title| !title.is_empty()).unwrap_or_else(|| code.clone()))
    .bind(new.phase)
    .bind(texts(new.deliverables))
    .bind(texts(new.roles))
    .execute(change.db())
    .await?;
    let reply = review_reply(&ctx, &user, change.db(), &id).await?.created();
    let history = audit("design_review", &id, "created", json!({"code": code}));
    Ok(change.done(reply, history, quiet()))
}

/// The state of a review, locked.
async fn review_state(db: &mut PgConnection, project: &str, id: &str) -> Result<String, Stop> {
    let status: Option<String> =
        sqlx::query_scalar("SELECT status FROM oe_design_review WHERE id = $1 AND project_id = $2 FOR UPDATE")
            .bind(id)
            .bind(project)
            .fetch_optional(db)
            .await?;
    status.ok_or(REFUSED)
}

async fn set_status(db: &mut PgConnection, table: &'static str, id: &str, status: &str) -> Result<(), Stop> {
    let mut update = Update::new(table);
    update.put("status", status.to_owned(), "");
    update.run(id, db).await?;
    Ok(())
}

/// `Transition`
struct Move {
    target: String,
    rationale: String,
}

impl Input for Move {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["target", "rationale"])?;
        Ok(Self {
            target: fields.get("target", stripped(1, 30))?.required()?,
            rationale: fields.get("rationale", short(4000))?.or(String::new())?,
        })
    }
}

async fn rev_transition(ctx: Ctx, user: Principal, new: Move, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("rid")?;
    let status = review_state(change.db(), project, id).await?;
    if new.target == "concluded" {
        return Err(REFUSED);
    }
    let description = edge(REVIEW, &status, &new.target)?;
    if new.target == "comments_closed" {
        let open: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_design_review_comment \
             WHERE project_id = $1 AND review_id = $2 AND status IN ('open', 'answered'))",
        )
        .bind(project)
        .bind(id)
        .fetch_one(change.db())
        .await?;
        if open {
            return Err(REFUSED);
        }
    }
    set_status(change.db(), "oe_design_review", id, &new.target).await?;
    let reply = review_reply(&ctx, &user, change.db(), id).await?;
    let history = moved("design_review", id, project, &status, &new.target, description);
    Ok(change.done(reply, history, quiet()))
}

struct Verdict(String);

impl Input for Verdict {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["outcome"])?;
        Ok(Self(fields.get("outcome", one_of(&OUTCOMES))?.required()?))
    }
}

async fn rev_conclude(ctx: Ctx, user: Principal, new: Verdict, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("rid")?;
    let status = review_state(change.db(), project, id).await?;
    let description = edge(REVIEW, &status, "concluded")?;
    sqlx::query(
        "UPDATE oe_design_review SET status = 'concluded', outcome = $2, concluded_by = $3, \
         concluded_at = clock_timestamp(), updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .bind(&new.0)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = review_reply(&ctx, &user, change.db(), id).await?;
    let history = moved("design_review", id, project, &status, "concluded", description);
    let events = event(
        "design_management.review.concluded",
        format!("design_review:{id}"),
        json!({"project_id": project, "review_id": id, "outcome": new.0}),
    );
    Ok(change.done(reply, history, events))
}

// Review comments.

#[derive(Serialize, FromRow)]
struct Comment {
    project_id: Id,
    review_id: Id,
    container_id: Option<Id>,
    revision_id: Option<Id>,
    text: String,
    severity: String,
    status: String,
    answer: String,
    answered_by_role_id: Option<Id>,
    created_by: Option<Id>,
    id: Id,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    state: String,
    #[sqlx(skip)]
    can: Value,
}

macro_rules! comments {
    ($tail:literal) => {
        select!(
            "t.review_id, t.container_id, t.revision_id, t.text, t.severity, t.status, t.answer, \
             t.answered_by_role_id, t.created_by",
            "oe_design_review_comment",
            $tail
        )
    };
}

fn comment_can(mut comment: Comment, who: Caller) -> Comment {
    let moves: Map<String, Value> =
        targets(COMMENT, &comment.status).map(|to| (to.to_owned(), who.edit(None, true))).collect();
    comment.can = json!({"transitions": moves});
    comment.state.clone_from(&comment.status);
    comment
}

async fn rev_comments(ctx: Ctx, user: Principal) -> Outcome {
    let (project, review) = (ctx.project()?, ctx.id("rid")?);
    let mut db = ctx.pool.acquire().await?;
    let sql = "SELECT EXISTS (SELECT 1 FROM oe_design_review WHERE id = $1 AND project_id = $2)";
    exists(&mut db, sql, review, project).await?;
    let rows: Vec<Comment> = sqlx::query_as(comments!("AND t.review_id = $2 ORDER BY t.created_at"))
        .bind(project)
        .bind(review)
        .fetch_all(&mut *db)
        .await
        .map_err(failed)?;
    let who = caller(&ctx, &user)?;
    page(rows.into_iter().map(|row| comment_can(row, who)).collect::<Vec<_>>())
}

async fn comment_reply(ctx: &Ctx, user: &Principal, db: &mut PgConnection, id: &str) -> Result<Reply, Stop> {
    let row: Comment =
        sqlx::query_as(comments!("AND t.id = $2")).bind(ctx.project()?).bind(id).fetch_one(db).await.map_err(failed)?;
    Reply::json(&comment_can(row, caller(ctx, user)?))
}

struct NewComment {
    revision: Option<String>,
    text: String,
    severity: String,
}

impl Input for NewComment {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["revision_id", "text", "severity"])?;
        Ok(Self {
            revision: fields.get("revision_id", id)?.optional(),
            text: fields.get("text", stripped(1, 8000))?.required()?,
            severity: fields.get("severity", one_of(&["minor", "major", "critical"]))?.or("minor".to_owned())?,
        })
    }
}

async fn comment_add(ctx: Ctx, user: Principal, new: NewComment, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let review = ctx.id("rid")?;
    let status = review_state(change.db(), project, review).await?;
    if !matches!(status.as_str(), "planned" | "open") {
        return Err(REFUSED);
    }
    // Which container a revision belongs to, and who may see it, the CDE module says.
    if new.revision.is_some() {
        return Err(Stop::Forward("a revision is named"));
    }
    let mut history = silent();
    if status == "planned" {
        let description = edge(REVIEW, &status, "open")?;
        set_status(change.db(), "oe_design_review", review, "open").await?;
        history = moved("design_review", review, project, &status, "open", description);
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_design_review_comment (id, created_at, updated_at, project_id, review_id, text, severity, \
         status, answer, created_by) SELECT $1, t, t, $2, $3, $4, $5, 'open', '', $6 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(review)
    .bind(new.text)
    .bind(new.severity)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = comment_reply(&ctx, &user, change.db(), &id).await?.created();
    Ok(change.done(reply, history, quiet()))
}

struct Answer {
    target: String,
    answer: String,
    role: Option<String>,
}

impl Input for Answer {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["target", "answer", "role_id"])?;
        Ok(Self {
            target: fields.get("target", one_of(&["answered", "closed", "open", "rejected"]))?.required()?,
            answer: fields.get("answer", short(8000))?.or(String::new())?,
            role: fields.get("role_id", id)?.optional(),
        })
    }
}

#[derive(FromRow)]
struct HeldComment {
    status: String,
    answer: String,
    answered_by_role_id: Option<String>,
}

async fn comment_move(ctx: Ctx, user: Principal, new: Answer, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("cid")?;
    let held: Option<HeldComment> = sqlx::query_as(
        "SELECT status, answer, answered_by_role_id::text FROM oe_design_review_comment \
         WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(id)
    .bind(project)
    .fetch_optional(change.db())
    .await?;
    let held = held.ok_or(REFUSED)?;
    let description = edge(COMMENT, &held.status, &new.target)?;
    let mut update = Update::new("oe_design_review_comment");
    if new.target == "answered" {
        if new.answer.trim().is_empty() {
            return Err(REFUSED);
        }
        update.set("answer", &held.answer, new.answer);
        if let Some(role) = new.role {
            exists(change.db(), A_ROLE, &role, project).await?;
            update.set("answered_by_role_id", &held.answered_by_role_id, Some(role));
        }
    }
    update.put("status", new.target.clone(), "");
    update.run(id, change.db()).await?;
    let reply = comment_reply(&ctx, &user, change.db(), id).await?;
    let history = moved("design_review_comment", id, project, &held.status, &new.target, description);
    Ok(change.done(reply, history, quiet()))
}

// Expert reports.

#[derive(Serialize, FromRow)]
struct Report {
    project_id: Id,
    code: String,
    kind_code: String,
    title: String,
    phase_code: Option<String>,
    author_role_id: Option<Id>,
    container_id: Option<Id>,
    checker_role_id: Option<Id>,
    external_check: bool,
    review_cycle_id: Option<Id>,
    required: bool,
    required_reason: String,
    independent_check: String,
    hint_overridden: bool,
    rationale: String,
    status: String,
    conditions_text: String,
    governance_condition_ids: Stored<Vec<String>>,
    id: Id,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    state: String,
    #[sqlx(skip)]
    can: Value,
}

macro_rules! reports {
    ($tail:literal) => {
        select!(
            "t.code, t.kind_code, t.title, t.phase_code, t.author_role_id, t.container_id, t.checker_role_id, \
             t.external_check, t.review_cycle_id, t.required, t.required_reason, t.independent_check, \
             t.hint_overridden, t.rationale, t.status, t.conditions_text, \
             t.governance_condition_ids::text AS governance_condition_ids",
            "oe_design_report",
            $tail
        )
    };
}

#[derive(FromRow)]
struct Party {
    project_id: String,
    contact_id: Option<String>,
    originator_code: Option<String>,
}

/// Who a role of the report belongs to.
async fn party(db: &mut PgConnection, project: &str, role: Option<&Id>) -> Result<Option<String>, Stop> {
    let Some(role) = role else { return Ok(None) };
    let found: Option<Party> =
        sqlx::query_as("SELECT project_id::text, contact_id::text, originator_code FROM oe_design_role WHERE id = $1")
            .bind(&role.0)
            .fetch_optional(db)
            .await?;
    let Some(found) = found.filter(|found| found.project_id == project) else { return Ok(None) };
    let contact = found.contact_id.filter(|text| !text.is_empty()).map(|contact| format!("contact:{contact}"));
    let originator = || {
        found.originator_code.filter(|text| !text.is_empty()).map(|code| format!("originator:{}", code.to_uppercase()))
    };
    Ok(Some(contact.or_else(originator).unwrap_or_else(|| format!("role:{}", role.0))))
}

async fn cycle_state(db: &mut PgConnection, cycle: Option<&Id>) -> Result<Option<String>, Stop> {
    let Some(cycle) = cycle else { return Ok(None) };
    Ok(sqlx::query_scalar("SELECT status FROM oe_review_authority_cycle WHERE id = $1")
        .bind(&cycle.0)
        .fetch_optional(db)
        .await?)
}

/// Why the report cannot be accepted now.
async fn acceptance(db: &mut PgConnection, report: &Report) -> Result<Option<&'static str>, Stop> {
    if report.independent_check != "required_by_rule" {
        return Ok(None);
    }
    let project = report.project_id.0.as_str();
    let Some(author) = party(db, project, report.author_role_id.as_ref()).await? else {
        return Ok(Some("report_author_required"));
    };
    let Some(checker) = party(db, project, report.checker_role_id.as_ref()).await? else {
        return Ok(Some("report_checker_required"));
    };
    if checker == author {
        return Ok(Some("report_checker_same_party"));
    }
    if report.external_check && cycle_state(db, report.review_cycle_id.as_ref()).await?.as_deref() != Some("approved") {
        return Ok(Some("report_external_check_not_approved"));
    }
    Ok(None)
}

async fn report_can(db: &mut PgConnection, mut report: Report, who: Caller) -> Result<Report, Stop> {
    let mut moves = Map::new();
    for to in targets(REPORT, &report.status) {
        let refused = if to == "accepted" { acceptance(db, &report).await? } else { None };
        moves.insert(to.to_owned(), who.edit(refused, true));
    }
    let reason = if !who.manage {
        Some("manage_required")
    } else {
        FROZEN.contains(&report.status.as_str()).then_some("report_fields_frozen")
    };
    report.can = json!({"transitions": moves, "edit_gate_fields": can(true, reason)});
    report.state.clone_from(&report.status);
    Ok(report)
}

async fn rpt_list(ctx: Ctx, user: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    let rows: Vec<Report> =
        sqlx::query_as(reports!("ORDER BY t.code")).bind(ctx.project()?).fetch_all(&mut *db).await.map_err(failed)?;
    let who = caller(&ctx, &user)?;
    let mut items = Vec::with_capacity(rows.len());
    for row in rows {
        items.push(report_can(&mut db, row, who).await?);
    }
    page(items)
}

async fn report(db: &mut PgConnection, project: &str, id: &str) -> Result<Report, Stop> {
    sqlx::query_as(reports!("AND t.id = $2")).bind(project).bind(id).fetch_one(db).await.map_err(failed)
}

async fn report_reply(ctx: &Ctx, user: &Principal, db: &mut PgConnection, id: &str) -> Result<Reply, Stop> {
    let row = report(db, ctx.project()?, id).await?;
    let row = report_can(db, row, caller(ctx, user)?).await?;
    Reply::json(&row)
}

struct ReportBody {
    code: Option<String>,
    kind: Option<String>,
    title: Option<String>,
    phase: Option<Option<String>>,
    author: Option<Option<String>>,
    checker: Option<Option<String>>,
    container: Option<Option<String>>,
    external: Option<bool>,
    cycle: Option<Option<String>>,
    required: Option<bool>,
    check: Option<String>,
    rationale: Option<String>,
    conditions: Option<String>,
    from_catalogue: bool,
    /// The names of the fields that were sent, sorted.
    sent: Vec<&'static str>,
}

const REPORT_FIELDS: [&str; 14] = [
    "author_role_id",
    "checker_role_id",
    "code",
    "conditions_text",
    "container_id",
    "external_check",
    "from_catalogue",
    "independent_check",
    "kind_code",
    "phase_code",
    "rationale",
    "required",
    "review_cycle_id",
    "title",
];

impl Input for ReportBody {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&REPORT_FIELDS)?;
        let mut sent = Vec::new();
        for name in REPORT_FIELDS {
            if fields.get(name, |value: &Value| Some(value.clone()))?.sent().is_some() {
                sent.push(name);
            }
        }
        Ok(Self {
            code: kept(fields.get("code", code)?.sent())?,
            kind: kept(fields.get("kind_code", short(40))?.sent())?,
            title: kept(fields.get("title", short(255))?.sent())?,
            phase: fields.get("phase_code", stripped(1, 64))?.sent(),
            author: fields.get("author_role_id", id)?.sent(),
            checker: fields.get("checker_role_id", id)?.sent(),
            container: fields.get("container_id", id)?.sent(),
            external: kept(fields.get("external_check", flag)?.sent())?,
            cycle: fields.get("review_cycle_id", id)?.sent(),
            required: kept(fields.get("required", flag)?.sent())?,
            check: kept(fields.get("independent_check", one_of(&CHECKS))?.sent())?,
            rationale: kept(fields.get("rationale", short(4000))?.sent())?,
            conditions: kept(fields.get("conditions_text", short(8000))?.sent())?,
            from_catalogue: fields.get("from_catalogue", flag)?.or(false)?,
            sent,
        })
    }
}

const A_CONTAINER: &str = "SELECT EXISTS (SELECT 1 FROM oe_cde_container WHERE id = $1 AND project_id = $2)";

#[derive(FromRow)]
struct Reports {
    #[sqlx(flatten)]
    pin: Pin,
}

async fn rpt_create(ctx: Ctx, user: Principal, new: ReportBody, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let kind_code = new.kind.filter(|kind| !kind.is_empty()).ok_or(REFUSED)?;
    let setup: Option<Reports> = sqlx::query_as(
        "SELECT reports_source AS catalogue_source, reports_id AS catalogue_id, reports_version AS catalogue_version \
         FROM oe_design_setup WHERE project_id = $1",
    )
    .bind(project)
    .fetch_optional(change.db())
    .await?;
    let setup = setup.ok_or(REFUSED)?;
    let body = catalogues::pinned(&ctx, "design_reports", &setup.pin, NAMED)?;
    let hint = body
        .get("report_kinds")
        .and_then(Value::as_array)
        .and_then(|kinds| kinds.iter().find(|kind| kind.get("code").and_then(Value::as_str) == Some(&kind_code)))
        .ok_or(REFUSED)?
        .get("independent_check")
        .and_then(Value::as_str)
        .ok_or(Stop::Forward("a report kind without a check level"))?
        .to_owned();
    let check = new.check.unwrap_or_else(|| hint.clone());
    let overridden = check != hint;
    let rationale = new.rationale.unwrap_or_default();
    if overridden && rationale.trim().is_empty() {
        return Err(REFUSED);
    }
    let (phase, author, checker) = (new.phase.flatten(), new.author.flatten(), new.checker.flatten());
    if phase.is_some() {
        no_phase_model(change.db(), project).await?;
    }
    for role in [&author, &checker].into_iter().flatten() {
        exists(change.db(), A_ROLE, role, project).await?;
    }
    let container = new.container.flatten();
    if let Some(container) = &container {
        exists(change.db(), A_CONTAINER, container, project).await?;
    }
    let code = match new.code {
        Some(code) => code,
        None => next_code(change.db(), "oe_design_report", project, "RPT").await?,
    };
    unique(change.db(), "oe_design_report", project, &code, "").await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_design_report (id, created_at, updated_at, project_id, code, kind_code, title, phase_code, \
         author_role_id, checker_role_id, container_id, external_check, required, required_reason, \
         independent_check, hint_overridden, rationale, status, conditions_text, governance_condition_ids) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, 'required', '', \
         '[]'::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(&code)
    .bind(&kind_code)
    .bind(new.title.filter(|title| !title.is_empty()).unwrap_or_else(|| code.clone()))
    .bind(phase)
    .bind(author)
    .bind(checker)
    .bind(container)
    .bind(new.external.unwrap_or(false))
    .bind(new.required.unwrap_or(true))
    .bind(if new.from_catalogue { "catalogue" } else { "manual" })
    .bind(check)
    .bind(overridden)
    .bind(rationale)
    .execute(change.db())
    .await?;
    let reply = report_reply(&ctx, &user, change.db(), &id).await?.created();
    let history = audit("design_report", &id, "created", json!({"kind": kind_code}));
    Ok(change.done(reply, history, quiet()))
}

#[derive(FromRow)]
struct HeldReport {
    title: String,
    phase_code: Option<String>,
    author_role_id: Option<String>,
    checker_role_id: Option<String>,
    container_id: Option<String>,
    review_cycle_id: Option<String>,
    external_check: bool,
    required: bool,
    rationale: String,
    conditions_text: String,
    status: String,
}

async fn held_report(db: &mut PgConnection, project: &str, id: &str) -> Result<HeldReport, Stop> {
    let held: Option<HeldReport> = sqlx::query_as(
        "SELECT title, phase_code, author_role_id::text, checker_role_id::text, container_id::text, \
         review_cycle_id::text, external_check, required, rationale, conditions_text, status \
         FROM oe_design_report WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(id)
    .bind(project)
    .fetch_optional(db)
    .await?;
    held.ok_or(REFUSED)
}

async fn rpt_patch(ctx: Ctx, user: Principal, new: ReportBody, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("rid")?;
    let held = held_report(change.db(), project, id).await?;
    // Fields a gate reads: whether each changes, and whether it had a value.
    let gate = [
        (new.author.as_ref().map(|new| *new != held.author_role_id), held.author_role_id.is_some(), true),
        (new.checker.as_ref().map(|new| *new != held.checker_role_id), held.checker_role_id.is_some(), true),
        (new.external.map(|new| new != held.external_check), true, false),
        (new.cycle.as_ref().map(|new| *new != held.review_cycle_id), held.review_cycle_id.is_some(), true),
        (new.required.map(|new| new != held.required), true, false),
    ];
    let changed: Vec<_> = gate.into_iter().filter(|field| field.0 == Some(true)).collect();
    if !changed.is_empty() {
        let frozen = FROZEN.contains(&held.status.as_str());
        if !ctx.holds(&user, "design.manage")? || (frozen && changed.iter().any(|field| !field.2 || field.1)) {
            return Err(REFUSED);
        }
    }
    let worded = new.rationale.as_ref().is_some_and(|text| !text.trim().is_empty());
    if new.required == Some(false) && held.required && !worded {
        return Err(REFUSED);
    }
    for role in [&new.author, &new.checker].into_iter().flatten().flatten() {
        exists(change.db(), A_ROLE, role, project).await?;
    }
    if let Some(Some(container)) = &new.container {
        exists(change.db(), A_CONTAINER, container, project).await?;
    }
    if let Some(Some(cycle)) = &new.cycle {
        let sql = "SELECT EXISTS (SELECT 1 FROM oe_review_authority_cycle WHERE id = $1 AND project_id = $2)";
        exists(change.db(), sql, cycle, project).await?;
    }
    if new.phase.as_ref().is_some_and(Option::is_some) {
        no_phase_model(change.db(), project).await?;
    }
    let mut update = Update::new("oe_design_report");
    if let Some(rationale) = new.rationale {
        update.set("rationale", &held.rationale, rationale);
    }
    if let Some(author) = new.author {
        update.set("author_role_id", &held.author_role_id, author);
    }
    if let Some(checker) = new.checker {
        update.set("checker_role_id", &held.checker_role_id, checker);
    }
    if let Some(container) = new.container {
        update.set("container_id", &held.container_id, container);
    }
    if let Some(cycle) = new.cycle {
        update.set("review_cycle_id", &held.review_cycle_id, cycle);
    }
    if let Some(title) = new.title {
        update.set("title", &held.title, title);
    }
    if let Some(phase) = new.phase {
        update.set("phase_code", &held.phase_code, phase);
    }
    if let Some(external) = new.external {
        update.set("external_check", &held.external_check, external);
    }
    if let Some(conditions) = new.conditions {
        update.set("conditions_text", &held.conditions_text, conditions);
    }
    if let Some(required) = new.required {
        update.set("required", &held.required, required);
    }
    update.run(id, change.db()).await?;
    let reply = report_reply(&ctx, &user, change.db(), id).await?;
    let history = audit("design_report", id, "updated", json!({"fields": new.sent}));
    Ok(change.done(reply, history, quiet()))
}

fn state_changed(project: &str, id: &str, state: &str) -> Events {
    event(
        "design_management.report.state_changed",
        format!("design_report:{id}"),
        json!({"project_id": project, "report_id": id, "state": state}),
    )
}

/// `report_transition` for a move that is judged here, without a rationale of its own.
async fn accept_or_refuse(db: &mut PgConnection, project: &str, id: &str) -> Result<(), Stop> {
    let row = report(db, project, id).await?;
    if acceptance(db, &row).await?.is_some() { Err(REFUSED) } else { Ok(()) }
}

async fn rpt_transition(ctx: Ctx, user: Principal, new: Move, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("rid")?;
    let held = held_report(change.db(), project, id).await?;
    let description = edge(REPORT, &held.status, &new.target)?;
    if new.target == "accepted" {
        accept_or_refuse(change.db(), project, id).await?;
    }
    let mut update = Update::new("oe_design_report");
    if new.target == "not_required" {
        if new.rationale.trim().is_empty() {
            return Err(REFUSED);
        }
        update.set("rationale", &held.rationale, new.rationale.clone());
    }
    update.put("status", new.target.clone(), "");
    update.run(id, change.db()).await?;
    let reply = report_reply(&ctx, &user, change.db(), id).await?;
    let mut history = moved("design_report", id, project, &held.status, &new.target, description);
    if !new.rationale.is_empty() {
        history = History::Because { reason: new.rationale, history: Box::new(history) };
    }
    Ok(change.done(reply, history, state_changed(project, id, &new.target)))
}

/// `permit_path`: the shortest chain of moves, empty when there is none.
fn path(machine: Machine, from: &str, to: &str) -> Vec<&'static str> {
    let mut frontier: Vec<(Option<&'static str>, Vec<&'static str>)> = vec![(None, Vec::new())];
    let mut seen = vec![from.to_owned()];
    let mut at = 0;
    while at < frontier.len() {
        let (end, steps) = frontier[at].clone();
        at += 1;
        for next in targets(machine, end.unwrap_or(from)) {
            if seen.iter().any(|state| state == next) {
                continue;
            }
            let mut longer = steps.clone();
            longer.push(next);
            if next == to {
                return longer;
            }
            seen.push(next.to_owned());
            frontier.push((Some(next), longer));
        }
    }
    Vec::new()
}

async fn rpt_sync(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("rid")?;
    let held = held_report(change.db(), project, id).await?;
    let cycle = held.review_cycle_id.clone().map(Id);
    let target = match cycle_state(change.db(), cycle.as_ref()).await?.as_deref() {
        Some("submitted" | "under_review" | "resubmitted") => Some("under_check"),
        Some("remarks_issued" | "responding") => Some("remarks"),
        Some("approved") => Some("accepted"),
        Some("rejected") => Some("rejected"),
        _ => None,
    };
    let mut history = Vec::new();
    let mut events = quiet();
    let mut status = held.status.clone();
    for step in
        target.filter(|target| *target != held.status).map_or_else(Vec::new, |to| path(REPORT, &held.status, to))
    {
        let description = edge(REPORT, &status, step)?;
        let row = moved("design_report", id, project, &status, step, description);
        if step == "accepted" {
            accept_or_refuse(change.db(), project, id).await?;
            history.push(row);
            events = state_changed(project, id, step);
        } else {
            history.push(History::Because { reason: "review cycle".to_owned(), history: Box::new(row) });
        }
        status = step.to_owned();
    }
    if status != held.status {
        set_status(change.db(), "oe_design_report", id, &status).await?;
    }
    let reply = report_reply(&ctx, &user, change.db(), id).await?;
    let history = if history.is_empty() { silent() } else { History::Several(history) };
    Ok(change.done(reply, history, events))
}

mod permits;
