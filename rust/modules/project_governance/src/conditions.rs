//! The conditions of a go: what each is today, what the caller may do with it, and the writes on it.

use oe_core::{
    Change, Ctx, Entry, Events, Fields, History, Input, Principal, Reply, Stop, Written, ask,
    body::{day, id, one_of, stripped, text},
    moment, new_id,
    notice::{self, Notice},
    stored::{Id, failed},
    write::Update,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::common::{self, Area, Model, Rights, audit, between, event, unfit};

const NOT_PUBLISHED: &str = "Python publishes no event";

#[derive(Serialize, FromRow)]
struct Condition {
    id: Id,
    decision_id: Id,
    gate_id: Id,
    gate_code: String,
    area_code: Option<String>,
    document_type: Option<String>,
    text: String,
    owner_user_id: Option<Id>,
    due_date: String,
    severity: String,
    status: String,
    evidence: String,
    cleared_by: Option<Id>,
    cleared_at: Option<String>,
    waiver_rationale: String,
    waived_by: Option<Id>,
    waived_at: Option<String>,
    escalated_at: Option<String>,
    #[sqlx(skip)]
    can: Map<String, Value>,
}

const CONDITION: &str = concat!(
    "SELECT id, decision_id, gate_id, gate_code, area_code, document_type, text, owner_user_id, due_date, \
     severity, status, evidence, cleared_by, ",
    moment!("cleared_at"),
    " AS cleared_at, waiver_rationale, waived_by, ",
    moment!("waived_at"),
    " AS waived_at, ",
    moment!("escalated_at"),
    " AS escalated_at FROM oe_governance_condition WHERE project_id = $1"
);

/// An open condition whose day has passed, as the filter of the list reads it.
const LATE: &str = "(due_date <> '' AND due_date < $3)";

async fn one(ctx: &Ctx, db: &mut PgConnection, id: &str, lock: bool) -> Result<Condition, Stop> {
    let sql = format!("{CONDITION} AND id = $2{}", if lock { " FOR UPDATE" } else { "" });
    let found = sqlx::query_as(sqlx::AssertSqlSafe(sql))
        .bind(ctx.project()?)
        .bind(id)
        .fetch_optional(db)
        .await
        .map_err(failed)?;
    found.ok_or_else(|| common::not_found(ctx, "condition_not_found"))
}

/// `server_today`
pub async fn today(db: &mut PgConnection) -> Result<String, Stop> {
    sqlx::query_scalar("SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD')")
        .fetch_one(db)
        .await
        .map_err(failed)
}

/// `effective_condition_status`
fn effective(row: &Condition, today: &str) -> Result<&'static str, Stop> {
    match row.status.as_str() {
        "cleared" => Ok("cleared"),
        "waived" => Ok("waived"),
        _ if row.due_date.is_empty() => Ok("open"),
        _ => {
            oe_core::text::day(&row.due_date).ok_or(Stop::Forward("a due date that is not a day"))?;
            Ok(if row.due_date.as_str() < today { "overdue" } else { "open" })
        }
    }
}

const fn running(status: &str) -> bool {
    matches!(status.as_bytes(), b"open" | b"overdue")
}

/// `condition_clear_violation`
fn clear_refusal(row: &Condition, rights: &Rights) -> Option<&'static str> {
    if !running(&row.status) {
        Some("condition_not_open")
    } else if !rights.manage && row.owner_user_id.as_ref().is_none_or(|owner| owner.0 != rights.user) {
        Some("not_condition_owner")
    } else {
        None
    }
}

/// `_Authority`: who decided what, and the owners that four eyes keep out.
struct Authority {
    deciders: Vec<(String, Option<String>)>,
    areas: Vec<Area>,
}

impl Authority {
    async fn of(db: &mut PgConnection, model: &Model) -> Result<Self, Stop> {
        let deciders = sqlx::query_as("SELECT id, decided_by FROM oe_governance_decision WHERE project_id = $1")
            .bind(&model.project_id.0)
            .fetch_all(&mut *db)
            .await
            .map_err(failed)?;
        Ok(Self { deciders, areas: common::areas(db, &model.project_id.0, false).await? })
    }

    /// `over`
    async fn over(&self, db: &mut PgConnection, model: &Model, decision: &str, user: &str) -> Result<bool, Stop> {
        let decided = self.deciders.iter().any(|(id, by)| id == decision && by.as_deref() == Some(user));
        Ok(decided || common::route_entitled(db, model).await?)
    }

    /// `condition_waive_violation`
    async fn waive_refusal(
        &self,
        db: &mut PgConnection,
        model: &Model,
        row: &Condition,
        user: &str,
    ) -> Result<Option<&'static str>, Stop> {
        if !running(&row.status) {
            return Ok(Some("condition_not_open"));
        }
        if !self.over(db, model, &row.decision_id.0, user).await? {
            return Ok(Some("decider_not_entitled"));
        }
        let concerned = |area: &&Area| row.area_code.as_ref().is_none_or(|code| *code == area.code);
        let held =
            model.four_eyes && self.areas.iter().filter(concerned).any(|area| area.applicable && area.held_by(user));
        Ok(held.then_some("decider_is_area_owner"))
    }
}

/// `_conditions_out`
async fn answered(
    ctx: &Ctx,
    db: &mut PgConnection,
    rights: &Rights,
    mut rows: Vec<Condition>,
) -> Result<Vec<Condition>, Stop> {
    let model = common::model(db, ctx.project()?, false).await?;
    let authority = match &model {
        Some(model) if rights.decide && !rows.is_empty() => Some((model, Authority::of(db, model).await?)),
        _ => None,
    };
    let today = today(db).await?;
    for row in &mut rows {
        let clear = if rights.edit { clear_refusal(row, rights) } else { Some("missing_permission") };
        let waive = match &authority {
            Some((model, authority)) => authority.waive_refusal(db, model, row, &rights.user).await?,
            None => Some("missing_permission"),
        };
        for (name, code) in [("clear", clear), ("waive", waive)] {
            row.can.insert(name.to_owned(), code.is_none().into());
            row.can.insert(format!("{name}_reason"), json!(code));
        }
        effective(row, &today)?.clone_into(&mut row.status);
    }
    Ok(rows)
}

#[derive(Serialize)]
struct Page {
    items: Vec<Condition>,
    total: i64,
    offset: i64,
    limit: i64,
}

fn page(items: Vec<Condition>, total: i64, offset: i64, limit: i64) -> Result<Reply, Stop> {
    let limit =
        if limit == 0 { i64::try_from(items.len()).map_err(|_| Stop::Forward("too many rows"))? } else { limit };
    Reply::json(&Page { items, total, offset, limit })
}

pub async fn list_conditions(ctx: Ctx, user: Principal) -> oe_core::Outcome {
    let status = ask::one_of(&ctx, "status", &["open", "cleared", "waived", "overdue"])?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(100);
    let rights = Rights::of(&ctx, &user)?;
    let mut db = ctx.pool.acquire().await?;
    let today = today(&mut db).await?;
    // $2 and $3 are read by every form of the filter, so that the binds stay the same.
    let filter = match status {
        Some("overdue") => format!("(status = $2 OR (status = 'open' AND {LATE}))"),
        Some("open") => format!("(status = $2 AND NOT {LATE})"),
        Some(_) => "(status = $2 AND $3::text IS NOT NULL)".to_owned(),
        None => "($2::text IS NULL AND $3::text IS NOT NULL)".to_owned(),
    };
    let count = format!("SELECT count(*) FROM oe_governance_condition WHERE project_id = $1 AND {filter}");
    let total: i64 = sqlx::query_scalar(sqlx::AssertSqlSafe(count))
        .bind(ctx.project()?)
        .bind(status)
        .bind(&today)
        .fetch_one(&mut *db)
        .await?;
    let list = format!("{CONDITION} AND {filter} ORDER BY due_date, created_at OFFSET $4 LIMIT $5");
    let rows: Vec<Condition> = sqlx::query_as(sqlx::AssertSqlSafe(list))
        .bind(ctx.project()?)
        .bind(status)
        .bind(&today)
        .bind(offset)
        .bind(limit)
        .fetch_all(&mut *db)
        .await?;
    let items = answered(&ctx, &mut db, &rights, rows).await?;
    page(items, total, offset, limit)
}

async fn reply(ctx: &Ctx, change: &mut Change, rights: &Rights, id: &str) -> Result<Reply, Stop> {
    let row = one(ctx, change.db(), id, false).await?;
    let out = answered(ctx, change.db(), rights, vec![row]).await?;
    Reply::json(out.first().ok_or(Stop::Forward("a condition that is gone"))?)
}

pub struct Proposed {
    area: Option<String>,
    document_type: Option<String>,
    text: String,
    owner: Option<String>,
    due: Option<String>,
    severity: String,
}

impl Input for Proposed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let severities = ["critical", "essential", "recommended"];
        Ok(Self {
            area: fields.get("area_code", stripped(0, 64))?.optional(),
            document_type: fields.get("document_type", stripped(0, 64))?.optional(),
            text: fields.get("text", stripped(0, 4000))?.required()?,
            owner: fields.get("owner_user_id", id)?.optional(),
            due: fields.get("due_date", day)?.optional().map(|day| day.to_string()),
            severity: fields.get("severity", one_of(&severities))?.or("essential".to_owned())?,
        })
    }
}

pub async fn add_condition(ctx: Ctx, user: Principal, sent: Proposed, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let rights = Rights::of(&ctx, &user)?;
    let model = common::require_model(&ctx, change.db(), false).await?;
    let gate = common::gate(&ctx, change.db(), ctx.id("gate_id")?, false).await?;
    let authority = Authority::of(change.db(), &model).await?;
    if gate.historic {
        return Err(common::conflict(&ctx, "gate_historic"));
    }
    let decision: Option<String> = sqlx::query_scalar(
        "SELECT id FROM oe_governance_decision WHERE project_id = $1 AND gate_id = $2 \
          AND outcome = 'go_with_conditions' ORDER BY decided_at DESC, attempt_no DESC LIMIT 1",
    )
    .bind(&project)
    .bind(&gate.id.0)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let decision = decision.ok_or_else(|| common::conflict(&ctx, "conditions_not_allowed"))?;
    if !authority.over(change.db(), &model, &decision, &user.id).await? {
        return Err(common::forbidden(&ctx, "decider_not_entitled"));
    }
    if sent.text.is_empty() {
        return Err(unfit(&ctx, "condition_text_required"));
    }
    if sent.area.as_ref().is_some_and(|code| !authority.areas.iter().any(|area| area.code == *code)) {
        return Err(unfit(&ctx, "condition_unknown_area"));
    }
    if let Some(owner) = &sent.owner
        && !common::can_open(change.db(), &project, owner).await?
    {
        return Err(unfit(&ctx, "owner_not_project_member"));
    }
    let new = new_id();
    sqlx::query(
        "INSERT INTO oe_governance_condition (id, created_at, updated_at, project_id, decision_id, gate_id, \
         gate_code, area_code, document_type, text, owner_user_id, due_date, severity, status, evidence, \
         waiver_rationale) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, 'open', '', '' FROM clock_timestamp() t",
    )
    .bind(&new)
    .bind(&project)
    .bind(&decision)
    .bind(&gate.id.0)
    .bind(&gate.code)
    .bind(&sent.area)
    .bind(&sent.document_type)
    .bind(&sent.text)
    .bind(&sent.owner)
    .bind(sent.due.unwrap_or_default())
    .bind(&sent.severity)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let row = audit("governance_condition", &new, "created", json!({}));
    let row = Entry { to: Some("open".to_owned()), ..row };
    let reply = reply(&ctx, &mut change, &rights, &new).await?.created();
    Ok(change.done(reply, History::Each(vec![row]), Events::Silent(NOT_PUBLISHED)))
}

pub struct Evidence {
    evidence: String,
}

impl Input for Evidence {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { evidence: fields.get("evidence", text(0, 8000))?.or(String::new())? })
    }
}

pub async fn clear_condition(ctx: Ctx, user: Principal, sent: Evidence, mut change: Change) -> Result<Written, Stop> {
    let rights = Rights::of(&ctx, &user)?;
    let old = one(&ctx, change.db(), ctx.id("condition_id")?, true).await?;
    match clear_refusal(&old, &rights) {
        Some("condition_not_open") => return Err(common::conflict(&ctx, "condition_not_open")),
        Some(code) => return Err(common::forbidden(&ctx, code)),
        None => {}
    }
    let mut update = Update::new("oe_governance_condition");
    update.put("status", "cleared".to_owned(), "");
    update.put("evidence", sent.evidence, "");
    update.put("cleared_by", user.id.clone(), "");
    let now = change.now().await?;
    update.put("cleared_at", now, "::text::timestamptz");
    update.run(&old.id.0, change.db()).await?;
    let row = between(audit("governance_condition", &old.id.0, "cleared", json!({})), &old.status, "cleared");
    let reply = reply(&ctx, &mut change, &rights, &old.id.0).await?;
    Ok(change.done(reply, History::Each(vec![row]), Events::Silent(NOT_PUBLISHED)))
}

pub struct Waiver {
    rationale: String,
}

impl Input for Waiver {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { rationale: fields.get("rationale", text(0, 8000))?.required()? })
    }
}

pub async fn waive_condition(ctx: Ctx, user: Principal, sent: Waiver, mut change: Change) -> Result<Written, Stop> {
    let reason = oe_core::text::py_strip(&sent.rationale).to_owned();
    if reason.is_empty() {
        return Err(unfit(&ctx, "waiver_needs_rationale"));
    }
    let rights = Rights::of(&ctx, &user)?;
    let model = common::require_model(&ctx, change.db(), false).await?;
    let old = one(&ctx, change.db(), ctx.id("condition_id")?, true).await?;
    let authority = Authority::of(change.db(), &model).await?;
    match authority.waive_refusal(change.db(), &model, &old, &user.id).await? {
        Some("condition_not_open") => return Err(common::conflict(&ctx, "condition_not_open")),
        Some(code) => return Err(common::forbidden(&ctx, code)),
        None => {}
    }
    let mut update = Update::new("oe_governance_condition");
    update.put("status", "waived".to_owned(), "");
    update.put("waiver_rationale", reason, "");
    update.put("waived_by", user.id.clone(), "");
    let now = change.now().await?;
    update.put("waived_at", now, "::text::timestamptz");
    update.run(&old.id.0, change.db()).await?;
    let row = between(audit("governance_condition", &old.id.0, "waived", json!({})), &old.status, "waived");
    let row = Entry { reason: Some(sent.rationale), ..row };
    let reply = reply(&ctx, &mut change, &rights, &old.id.0).await?;
    Ok(change.done(reply, History::Each(vec![row]), Events::Silent(NOT_PUBLISHED)))
}

pub async fn escalate_conditions(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let rights = Rights::of(&ctx, &user)?;
    let today = today(change.db()).await?;
    let sql = format!("{CONDITION} AND status = 'open' ORDER BY due_date, created_at FOR UPDATE");
    let open: Vec<Condition> =
        sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(&project).fetch_all(change.db()).await.map_err(failed)?;
    let now = change.now().await?;
    let mut rows = Vec::new();
    let mut events = Vec::new();
    let mut late = Vec::new();
    for condition in open {
        if effective(&condition, &today)? != "overdue" {
            continue;
        }
        let id = condition.id.0.clone();
        let mut update = Update::new("oe_governance_condition");
        update.put("status", "overdue".to_owned(), "");
        update.put("escalated_at", now.clone(), "::text::timestamptz");
        update.run(&id, change.db()).await?;
        let escalated = between(audit("governance_condition", &id, "escalated", json!({})), "open", "overdue");
        // Python writes nobody as the actor here.
        rows.push(Entry { actor: Some(String::new()), ..escalated });
        let decider: Option<Option<String>> =
            sqlx::query_scalar("SELECT decided_by FROM oe_governance_decision WHERE id = $1 AND project_id = $2")
                .bind(&condition.decision_id.0)
                .bind(&project)
                .fetch_optional(change.db())
                .await
                .map_err(failed)?;
        if let Some(decider) = decider.flatten() {
            let words: Map<String, Value> =
                [("project_id".to_owned(), json!(project)), ("gate".to_owned(), json!(condition.gate_code))]
                    .into_iter()
                    .collect();
            let told = Notice {
                kind: "governance_condition_overdue",
                about: ("governance_condition", &id),
                title: "notifications.governance.condition_overdue.title",
                body: "notifications.governance.condition_overdue.body",
                words: words.clone(),
                link: Some(format!("/projects/{project}/governance")),
            };
            events.push(notice::tell_with(change.db(), &decider, told, words).await?);
        }
        events.push(event(
            "project_governance.condition.overdue",
            format!("governance_condition:{id}"),
            json!({"project_id": project, "condition_id": id}),
        ));
        late.push(one(&ctx, change.db(), &id, false).await?);
    }
    let items = answered(&ctx, change.db(), &rights, late).await?;
    let total = i64::try_from(items.len()).map_err(|_| Stop::Forward("too many rows"))?;
    let reply = page(items, total, 0, 0)?;
    Ok(change.done(reply, History::Each(rows), Events::Send(events)))
}
