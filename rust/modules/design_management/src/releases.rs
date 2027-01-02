//! Releases: the list with what may be done, drafts, and the preview of who gets what.
//!
//! Issuing writes transmittals and cancelling a running approval is another engine: both stay in Python.

use std::collections::{HashMap, HashSet};

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule, State,
    Stop, Update, Written, approval,
    body::{id, list, one_of, stripped},
    json::dumps,
    new_id,
    stored::{Id, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{
    NAMED, page,
    registers::{code, moved, next_code, unique},
    release_rules::{self, Revision},
    sheets::{self, Judged},
};

const REFUSED: Stop = Stop::Forward("a refusal that Python translates");
const PURPOSES: [&str; 6] =
    ["for_approval", "for_review", "for_information", "for_construction", "for_tender", "for_record"];
const TABLE: &str = "oe_design_release";

pub(crate) fn routes(module: Module) -> Module {
    let of_project = |permission| Access::Project { permission: Some(permission), rule: Rule::Shared };
    let read = of_project("design.read");
    let edit = of_project("design.edit");
    macro_rules! path {
        ($tail:literal) => {
            concat!("/api/v1/design-management/projects/{project_id}/", $tail)
        };
    }
    module
        .get("rel_list", path!("releases"), read, State::On, releases)
        .get("rel_preview", path!("releases/{rid}/preview"), read, State::On, preview)
        .write_body("rel_create", Method::POST, path!("releases"), edit, State::On, create)
        .write_body("rel_transition", Method::POST, path!("releases/{rid}/transition"), edit, State::On, transition)
        .write_body("rel_patch", Method::PATCH, path!("releases/{rid}"), edit, State::On, patch)
}

#[derive(Serialize, FromRow)]
struct Release {
    project_id: Id,
    code: String,
    title: String,
    purpose: String,
    revision_ids: Stored<Value>,
    status: String,
    transmittal_ids: Stored<Value>,
    issue_plan: Stored<Value>,
    duplicate_reason: String,
    approval_instance_id: Option<Id>,
    prepared_by: Option<Id>,
    content_changed_by: Option<Id>,
    approval_status: String,
    approved_by: Option<Id>,
    approved_at: Option<String>,
    issued_by: Option<Id>,
    issued_at: Option<String>,
    id: Id,
    created_at: String,
    updated_at: String,
}

macro_rules! releases {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, ",
            isoformat!("t.created_at"),
            " AS created_at, ",
            isoformat!("t.updated_at"),
            " AS updated_at, ",
            isoformat!("t.approved_at"),
            " AS approved_at, ",
            isoformat!("t.issued_at"),
            " AS issued_at, t.project_id, t.code, t.title, t.purpose, t.revision_ids::text AS revision_ids, \
             t.status, t.transmittal_ids::text AS transmittal_ids, t.issue_plan::text AS issue_plan, \
             t.duplicate_reason, t.approval_instance_id, t.prepared_by, t.content_changed_by, t.approval_status, \
             t.approved_by, t.issued_by FROM oe_design_release t ",
            $tail
        )
    };
}

fn strings(value: &Value) -> Result<Vec<String>, Stop> {
    match value {
        Value::Null => Ok(Vec::new()),
        value => serde_json::from_value(value.clone()).map_err(|_| REFUSED),
    }
}

#[derive(FromRow)]
struct Found {
    id: String,
    suitability_code: Option<String>,
    discipline_code: Option<String>,
    form_code: Option<String>,
    current: Option<String>,
    phase_code: Option<String>,
    wbs_node_id: Option<String>,
}

/// The current revisions of this project's containers in the order sent, or the code of the refusal.
async fn revisions(
    db: &mut PgConnection,
    project: &str,
    ids: &[String],
) -> Result<Result<Vec<Revision>, &'static str>, Stop> {
    if ids.is_empty() {
        return Ok(Ok(Vec::new()));
    }
    let rows: Vec<Found> = sqlx::query_as(
        "SELECT r.id::text AS id, c.suitability_code, c.discipline_code, c.form_code, \
                c.current_revision_id::text AS current, d.phase_code, d.wbs_node_id::text AS wbs_node_id \
           FROM oe_cde_revision r JOIN oe_cde_container c ON c.id = r.container_id \
           LEFT JOIN oe_design_drawing d ON d.container_id = c.id \
          WHERE r.id = ANY($1) AND c.project_id = $2",
    )
    .bind(ids)
    .bind(project)
    .fetch_all(db)
    .await?;
    // The last place of an id that is sent twice is where it goes.
    let order: HashMap<&str, usize> = ids.iter().enumerate().map(|(at, id)| (id.as_str(), at)).collect();
    let mut found: HashMap<String, Found> = rows.into_iter().map(|row| (row.id.clone(), row)).collect();
    if found.len() != order.len() {
        return Ok(Err("revision_not_found"));
    }
    if found.values().any(|row| row.current.as_deref() != Some(row.id.as_str())) {
        return Ok(Err("revision_not_current"));
    }
    let mut wanted: Vec<(&str, usize)> = order.into_iter().collect();
    wanted.sort_by_key(|(_, at)| *at);
    let mut out = Vec::new();
    for (id, _) in wanted {
        let row = found.remove(id).ok_or(REFUSED)?;
        out.push(Revision {
            id: row.id,
            suitability: row.suitability_code,
            discipline: row.discipline_code,
            form: row.form_code,
            phase: row.phase_code,
            node: row.wbs_node_id,
        });
    }
    Ok(Ok(out))
}

/// What the flags of every release of one request depend on.
#[allow(clippy::struct_excessive_bools)]
struct Gates {
    actor: String,
    edit: bool,
    may_release: bool,
    four_eyes: bool,
    mode: &'static str,
    route: bool,
    judged: Judged,
}

async fn gates(db: &mut PgConnection, ctx: &Ctx, user: &Principal, project: &str) -> Result<Gates, Stop> {
    let setup: Option<(bool, Option<String>)> =
        sqlx::query_as("SELECT four_eyes_release, release_route_id::text FROM oe_design_setup WHERE project_id = $1")
            .bind(project)
            .fetch_optional(&mut *db)
            .await?;
    let (four_eyes, pinned) = setup.unwrap_or((false, None));
    let route: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_approval_routes_route WHERE target_kind = 'design_release' AND is_active \
         AND (project_id IS NULL OR project_id = $1) AND ($2::text IS NULL OR id = $2))",
    )
    .bind(project)
    .bind(pinned)
    .fetch_one(&mut *db)
    .await?;
    Ok(Gates {
        actor: user.id.clone(),
        edit: ctx.holds(user, "design.edit")?,
        may_release: ctx.holds(user, "design.release")?,
        four_eyes,
        mode: sheets::gate_mode(db, project).await?,
        route,
        judged: Judged::default(),
    })
}

fn flag(reason: Option<&str>, applies: bool) -> Value {
    json!({"allowed": applies && reason.is_none(), "applies": applies, "reason": reason})
}

/// Why the release cannot become `ready` now.
async fn ready_refusal(db: &mut PgConnection, gates: &mut Gates, row: &Release) -> Result<Option<&'static str>, Stop> {
    let ids = strings(&row.revision_ids.0)?;
    if ids.is_empty() {
        return Ok(Some("release_empty"));
    }
    let project = &row.project_id.0;
    let views = match revisions(db, project, &ids).await? {
        Ok(views) => views,
        Err(code) => return Ok(Some(code)),
    };
    if let Some((_, code)) = release_rules::content_errors(&views, &row.purpose).into_iter().next() {
        return Ok(Some(code));
    }
    if gates.judged.blocks(db, project, gates.mode, &ids).await? {
        return Ok(Some("package_incomplete"));
    }
    Ok((gates.four_eyes && !gates.route).then_some("no_approval_route"))
}

#[derive(Serialize)]
struct Shown<'a> {
    #[serde(flatten)]
    row: &'a Release,
    state: &'a str,
    can: Value,
}

async fn shown<'a>(db: &mut PgConnection, gates: &mut Gates, row: &'a Release) -> Result<Shown<'a>, Stop> {
    let moves: &[&str] = match row.status.as_str() {
        "draft" => &["cancelled", "ready"],
        "ready" => &["cancelled", "draft"],
        _ => &[],
    };
    let mut transitions = Map::new();
    for &target in moves {
        let refused = if target == "ready" { ready_refusal(db, gates, row).await? } else { None };
        let reason = if gates.edit { refused } else { Some("forbidden") };
        transitions.insert(target.to_owned(), flag(reason, true));
    }
    let pending = row.status == "ready" && row.approval_status == "pending";
    let mut issue = if !gates.may_release {
        Some("forbidden")
    } else if row.status != "ready" {
        Some("release_not_ready")
    } else if gates.four_eyes && row.approval_status != "approved" {
        Some("release_not_approved")
    } else {
        None
    };
    if issue.is_none() {
        let ids = strings(&row.revision_ids.0)?;
        if gates.judged.blocks(db, &row.project_id.0, gates.mode, &ids).await? {
            issue = Some("package_incomplete");
        }
    }
    let changer = row.content_changed_by.as_ref().map(|id| id.0.as_str());
    let approve = if !pending {
        Some("release_not_pending")
    } else {
        (changer == Some(gates.actor.as_str())).then_some("release_four_eyes")
    };
    let live = matches!(row.status.as_str(), "draft" | "ready");
    // Python sets `applies` after the flag is made, so `allowed` does not depend on it.
    let issue = json!({"allowed": issue.is_none(), "applies": live, "reason": issue});
    let can = json!({"transitions": transitions, "issue": issue, "approve": flag(approve, pending)});
    Ok(Shown { row, state: &row.status, can })
}

async fn releases(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let mut db = ctx.pool.acquire().await?;
    // Python applies the verdict of a route whose event never arrived before it lists.
    let behind: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM (SELECT approval_instance_id FROM oe_design_release \
           WHERE project_id = $1 AND status = 'ready' AND approval_status = 'pending' \
         UNION ALL SELECT approval_instance_id FROM oe_design_approval_point \
           WHERE project_id = $1 AND status = 'in_review') w \
         LEFT JOIN oe_approval_routes_instance i ON i.id = w.approval_instance_id \
         WHERE w.approval_instance_id IS NOT NULL AND i.status IS DISTINCT FROM 'pending')",
    )
    .bind(project)
    .fetch_one(&mut *db)
    .await?;
    if behind {
        return Err(Stop::Forward("a route verdict is waiting to be applied"));
    }
    let rows: Vec<Release> = sqlx::query_as(releases!("WHERE t.project_id = $1 ORDER BY t.code"))
        .bind(project)
        .fetch_all(&mut *db)
        .await
        .map_err(failed)?;
    let mut gates = gates(&mut db, &ctx, &user, project).await?;
    let mut items = Vec::new();
    for row in &rows {
        items.push(shown(&mut db, &mut gates, row).await?);
    }
    page(items)
}

#[derive(FromRow)]
struct Matrix {
    recipient: Option<String>,
    list: bool,
    disciplines: Option<String>,
    forms: Option<String>,
    phases: Option<String>,
    nodes: Option<String>,
    minimum: Option<String>,
    purpose: Option<String>,
}

async fn preview(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let mut db = ctx.pool.acquire().await?;
    let row: Option<Release> = sqlx::query_as(releases!("WHERE t.id = $1 AND t.project_id = $2"))
        .bind(ctx.id("rid")?)
        .bind(project)
        .fetch_optional(&mut *db)
        .await
        .map_err(failed)?;
    let row = row.ok_or_else(|| NAMED.not_found(&ctx, "release_not_found"))?;
    // In the order the table gives them, as Python reads them.
    let matrix: Vec<Matrix> = sqlx::query_as(
        "SELECT coalesce(recipient_list_id, recipient_role_id)::text AS recipient, \
                recipient_list_id IS NOT NULL AS list, discipline_codes::text AS disciplines, \
                form_codes::text AS forms, phase_codes::text AS phases, wbs_node_ids::text AS nodes, \
                min_suitability AS minimum, purpose FROM oe_design_dist_rule WHERE project_id = $1 AND active",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    let codes = |text: Option<String>| -> Result<Vec<String>, Stop> {
        let read = |text: String| serde_json::from_str::<Option<Vec<String>>>(&text).map_err(|_| REFUSED);
        Ok(text.map(read).transpose()?.flatten().unwrap_or_default())
    };
    let mut rules = Vec::new();
    for m in matrix {
        let kind = if m.list { "list" } else { "role" };
        rules.push(release_rules::Rule {
            recipient: format!("{kind}:{}", m.recipient.as_deref().unwrap_or("None")),
            disciplines: codes(m.disciplines)?,
            forms: codes(m.forms)?,
            phases: codes(m.phases)?,
            nodes: codes(m.nodes)?,
            minimum: m.minimum,
            purpose: m.purpose.unwrap_or_default(),
        });
    }
    let ids = strings(&row.revision_ids.0)?;
    let views = revisions(&mut db, project, &ids).await?.map_err(|_| REFUSED)?;
    let plans: Vec<String> = sqlx::query_scalar(
        "SELECT issue_plan::text FROM oe_design_release WHERE project_id = $1 AND status = 'issued' AND id <> $2",
    )
    .bind(project)
    .bind(&row.id.0)
    .fetch_all(&mut *db)
    .await?;
    let mut issued = HashSet::new();
    for text in plans {
        let entries: Option<Vec<Value>> = serde_json::from_str(&text).map_err(|_| REFUSED)?;
        for entry in entries.unwrap_or_default() {
            let key = entry.get("recipient_key").and_then(Value::as_str).unwrap_or_default();
            for revision in strings(entry.get("revision_ids").unwrap_or(&Value::Null))? {
                issued.insert((key.to_owned(), revision));
            }
        }
    }
    page(release_rules::plan(&rules, &views, &row.purpose, &issued))
}

/// `ReleaseIn`.
struct Body {
    code: Option<String>,
    title: Option<String>,
    purpose: Option<String>,
    revisions: Option<Vec<String>>,
    sent: Vec<&'static str>,
}

impl Input for Body {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const NAMES: [&str; 4] = ["code", "purpose", "revision_ids", "title"];
        fields.only_known(&NAMES)?;
        let mut sent = Vec::new();
        for name in NAMES {
            match fields.get(name, |_| Some(()))?.sent() {
                Some(None) => return Err(REFUSED),
                Some(Some(())) => sent.push(name),
                None => {}
            }
        }
        Ok(Self {
            code: fields.get("code", code)?.optional(),
            title: fields.get("title", stripped(0, 255))?.optional(),
            purpose: fields.get("purpose", one_of(&PURPOSES))?.optional(),
            revisions: fields.get("revision_ids", list(0, usize::MAX, id))?.optional(),
            sent,
        })
    }
}

fn audit(id: &str, action: &'static str, metadata: Value) -> History {
    let metadata = match metadata {
        Value::Object(map) => map,
        _ => Map::new(),
    };
    let entity_type = "design_release";
    History::Rows(vec![Activity { entity_type, entity_id: id.to_owned(), action, module: None, metadata }])
}

async fn answer(ctx: &Ctx, user: &Principal, change: &mut Change, id: &str) -> Result<Reply, Stop> {
    let project = ctx.project()?;
    let row: Release =
        sqlx::query_as(releases!("WHERE t.id = $1")).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let mut gates = gates(change.db(), ctx, user, project).await?;
    let shown = shown(change.db(), &mut gates, &row).await?;
    Reply::json(&shown)
}

async fn create(ctx: Ctx, user: Principal, new: Body, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let purpose = match new.purpose.filter(|purpose| !purpose.is_empty()) {
        Some(purpose) => purpose,
        None => {
            let pinned: Option<String> =
                sqlx::query_scalar("SELECT default_distribution_purpose FROM oe_design_setup WHERE project_id = $1")
                    .bind(project)
                    .fetch_optional(change.db())
                    .await?;
            pinned.unwrap_or_else(|| "for_information".to_owned())
        }
    };
    let views = revisions(change.db(), project, &new.revisions.unwrap_or_default()).await?.map_err(|_| REFUSED)?;
    let code = match new.code {
        Some(code) => code,
        None => next_code(change.db(), TABLE, project, "REL").await?,
    };
    unique(change.db(), TABLE, project, &code, "").await?;
    let title = new.title.filter(|title| !title.is_empty()).unwrap_or_else(|| code.clone());
    let revision_ids: Vec<String> = views.into_iter().map(|view| view.id).collect();
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_design_release (id, created_at, updated_at, project_id, code, title, purpose, revision_ids, \
         status, transmittal_ids, issue_plan, duplicate_reason, prepared_by, content_changed_by, approval_status) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::json, 'draft', '[]', '[]', '', $7, $7, 'none' \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(&code)
    .bind(&title)
    .bind(&purpose)
    .bind(dumps(&json!(revision_ids)))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = answer(&ctx, &user, &mut change, &id).await?.created();
    let history = audit(&id, "created", json!({"code": code}));
    Ok(change.done(reply, history, Events::Silent("Python publishes none")))
}

async fn patch(ctx: Ctx, user: Principal, new: Body, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let rid = ctx.id("rid")?;
    let row: Option<Release> = sqlx::query_as(releases!("WHERE t.id = $1 AND t.project_id = $2 FOR UPDATE"))
        .bind(rid)
        .bind(project)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let row = row.ok_or_else(|| NAMED.not_found(&ctx, "release_not_found"))?;
    if row.status != "draft" {
        return Err(REFUSED);
    }
    let mut update = Update::new(TABLE);
    let content = new.revisions.is_some() || new.purpose.is_some();
    if let Some(ids) = new.revisions {
        let views = revisions(change.db(), project, &ids).await?.map_err(|_| REFUSED)?;
        let ids = json!(views.into_iter().map(|view| view.id).collect::<Vec<_>>());
        if ids != row.revision_ids.0 {
            update.put("revision_ids", dumps(&ids), "::text::json");
        }
    }
    if let Some(title) = new.title {
        update.set("title", &row.title, title);
    }
    if let Some(purpose) = new.purpose {
        update.set("purpose", &row.purpose, purpose);
    }
    if content {
        update.set(
            "content_changed_by",
            &row.content_changed_by.as_ref().map(|id| id.0.clone()),
            Some(user.id.clone()),
        );
    }
    update.run(rid, change.db()).await?;
    let reply = answer(&ctx, &user, &mut change, rid).await?;
    let history = audit(rid, "updated", json!({"fields": new.sent}));
    Ok(change.done(reply, history, Events::Silent("Python publishes none")))
}

/// `Transition`.
struct Move(String);

impl Input for Move {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["target", "rationale"])?;
        // A release keeps no reason, and one of `null` is refused.
        if matches!(fields.get("rationale", stripped(0, 4000))?.sent(), Some(None)) {
            return Err(REFUSED);
        }
        fields.get("target", stripped(1, 30))?.required().map(Self)
    }
}

async fn transition(ctx: Ctx, user: Principal, new: Move, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let rid = ctx.id("rid")?;
    let row: Option<Release> = sqlx::query_as(releases!("WHERE t.id = $1 AND t.project_id = $2 FOR UPDATE"))
        .bind(rid)
        .bind(project)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let row = row.ok_or_else(|| NAMED.not_found(&ctx, "release_not_found"))?;
    let target = new.0.as_str();
    let description = match (row.status.as_str(), target) {
        ("draft", "ready") => "content checked",
        ("ready", "draft") => "reopened for changes",
        ("draft" | "ready", "cancelled") => "cancelled",
        _ => return Err(REFUSED),
    };
    let mut history = vec![moved("design_release", rid, project, &row.status, target, description)];
    let mut events = Vec::new();
    let mut update = Update::new(TABLE);
    update.put("status", target.to_owned(), "");
    let mut instance = None;
    if target == "ready" {
        let ids = strings(&row.revision_ids.0)?;
        let views = revisions(change.db(), project, &ids).await?.map_err(|_| REFUSED)?;
        if ids.is_empty() || !release_rules::content_errors(&views, &row.purpose).is_empty() {
            return Err(REFUSED);
        }
        let (blocked, refreshed) = sheets::refreshed_block(&mut change, project, &ids).await?;
        if blocked {
            return Err(REFUSED);
        }
        events = refreshed;
        let setup: Option<(bool, Option<String>)> = sqlx::query_as(
            "SELECT four_eyes_release, release_route_id::text FROM oe_design_setup WHERE project_id = $1",
        )
        .bind(project)
        .fetch_optional(change.db())
        .await?;
        if let Some((true, pinned)) = setup {
            let route: Option<String> = sqlx::query_scalar(
                "SELECT id::text FROM oe_approval_routes_route WHERE is_active AND target_kind = 'design_release' \
                 AND (project_id IS NULL OR project_id = $1) AND ($2::text IS NULL OR id = $2) \
                 ORDER BY project_id IS NULL, created_at LIMIT 1",
            )
            .bind(project)
            .bind(pinned)
            .fetch_optional(change.db())
            .await?;
            let route = route.ok_or(REFUSED)?;
            let (started, began, event) = approval::start(&mut change, &user, &route, "design_release", rid).await?;
            history.push(began);
            events.push(event);
            instance = Some(started.id);
        }
        update.put("content_changed_by", user.id.clone(), "");
    } else if row.approval_instance_id.is_some() && row.approval_status == "pending" {
        return Err(Stop::Forward("a running approval that Python cancels"));
    }
    let approval_status = if instance.is_some() { "pending" } else { "none" };
    update.put("approval_status", approval_status, "");
    update.put("approval_instance_id", instance, "");
    update.put("approved_by", None::<String>, "");
    update.put("approved_at", None::<String>, "::text::timestamptz");
    update.run(rid, change.db()).await?;
    let reply = answer(&ctx, &user, &mut change, rid).await?;
    let events = if events.is_empty() { Events::Silent("Python publishes none") } else { Events::Send(events) };
    Ok(change.done(reply, History::Several(history), events))
}
