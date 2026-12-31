//! A new entry, its steps of state, and the removal of an entry or an impact line.
//!
//! Every refusal but a broken rule is left to Python. The changes of an entry or of its impact lines
//! stay there too.

use oe_core::{
    Change, Ctx, Events, Field, Fields, History, Input, Principal, Reply, Rule, Stop, Written,
    body::{amount, id, record, text, whole},
    json, projects,
    stored::{Id, failed},
    write::{Activity, Entry as Row, Event, new_id},
};
use serde_json::{Map, Value, json};

use crate::{ENTRY, Entry, IMPACTS, Impact, rules};

const MISSING: Stop = Stop::Forward("Python words this refusal");

fn done(change: Change) -> Written {
    change.done(
        Reply::nothing(),
        History::Silent("Python logs no activity for these"),
        Events::Silent("and publishes no event"),
    )
}

/// The entry in the path, locked, of a project the caller can reach. Returns its status.
async fn entry(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, String), Stop> {
    let entry_id = ctx.id("entry_id")?.to_owned();
    let found: Option<(Id, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_moc_entry WHERE id = $1 FOR UPDATE")
            .bind(&entry_id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let (project, status) = found.ok_or(MISSING)?;
    projects::check(&ctx.pool, &project.0, user, Rule::Shared).await.map_err(|_| MISSING)?;
    Ok((entry_id, status))
}

pub(crate) async fn delete_moc_entry(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (entry_id, status) = entry(&ctx, &user, &mut change).await?;
    if status != "proposed" {
        return Err(MISSING);
    }
    sqlx::query("DELETE FROM oe_moc_impact WHERE moc_entry_id = $1").bind(&entry_id).execute(change.db()).await?;
    sqlx::query("DELETE FROM oe_moc_entry WHERE id = $1").bind(&entry_id).execute(change.db()).await?;
    Ok(done(change))
}

pub(crate) async fn delete_moc_impact(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (entry_id, _) = entry(&ctx, &user, &mut change).await?;
    let gone = sqlx::query("DELETE FROM oe_moc_impact WHERE id = $1 AND moc_entry_id = $2")
        .bind(ctx.id("impact_id")?)
        .bind(&entry_id)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(MISSING);
    }
    Ok(done(change))
}

fn event(name: &'static str, entry: &str, data: Value) -> Events {
    Events::Send(vec![Event { name, source_module: "oe_moc", object: format!("moc_entry:{entry}"), data }])
}

/// The entry as the API answers it, with its impacts.
async fn answer(change: &mut Change, entry_id: &str) -> Result<Entry, Stop> {
    let mut entry: Entry = sqlx::query_as(ENTRY).bind(entry_id).fetch_one(change.db()).await?;
    entry.impacts = sqlx::query_as::<_, Impact>(IMPACTS).bind([entry_id]).fetch_all(change.db()).await?;
    Ok(entry)
}

pub(crate) struct NewEntry {
    project: String,
    title: String,
    description: String,
    category: String,
    risk_level: String,
    cost: String,
    days: i64,
    currency: String,
    request: Option<String>,
    order: Option<String>,
    change_order: Option<String>,
    metadata: Map<String, Value>,
}

impl Input for NewEntry {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let words = |name, most, default: &str| fields.get(name, text(0, most))?.or(default.to_owned());
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            title: words("title", 500, "")?,
            description: words("description", usize::MAX, "")?,
            category: words("change_category", 40, "engineering")?,
            risk_level: words("risk_level", 20, "medium")?,
            // The validator turns a null into "0".
            cost: fields.get("cost_impact", amount)?.optional().map_or_else(|| "0".to_owned(), |cost| cost.to_string()),
            days: fields.get("schedule_delta_days", whole(i64::from(i32::MIN), i64::from(i32::MAX)))?.or(0)?,
            currency: words("currency", 10, "")?,
            request: fields.get("variation_request_id", id)?.optional(),
            order: fields.get("variation_order_id", id)?.optional(),
            change_order: fields.get("change_order_id", id)?.optional(),
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

const INSERT: &str = "INSERT INTO oe_moc_entry (id, created_at, updated_at, project_id, code, title, description, \
     change_category, risk_level, cost_impact, schedule_delta_days, currency, proposed_by, proposed_at, review_notes, \
     decision_notes, status, variation_request_id, variation_order_id, change_order_id, metadata) \
     SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8::text::numeric, $9, $10, $11, $12, '', '', 'proposed', $13, $14, \
     $15, $16::text::json FROM clock_timestamp() t ON CONFLICT DO NOTHING";

/// `_now_iso()`
const NOW_ISO: &str = "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')";

pub(crate) async fn create_moc_entry(
    ctx: Ctx,
    user: Principal,
    new: NewEntry,
    mut change: Change,
) -> Result<Written, Stop> {
    let subject = rules::Subject {
        id: String::new(),
        status: "proposed",
        previous: None,
        risk_level: new.risk_level.clone(),
        cost: rules::amount(&new.cost)?,
        currency: new.currency.clone(),
        days: Some(new.days),
        decision_notes: String::new(),
        impacts: Vec::new(),
    };
    let warnings = rules::RULES.gate(&ctx, &subject, None)?;
    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_moc_entry WHERE project_id = $1")
        .bind(&new.project)
        .fetch_one(change.db())
        .await?;
    let code = format!("MOC-{:04}", count + 1);
    let now: String = sqlx::query_scalar(NOW_ISO).fetch_one(change.db()).await?;
    let entry_id = new_id();
    let made = sqlx::query(INSERT)
        .bind(&entry_id)
        .bind(&new.project)
        .bind(&code)
        .bind(&new.title)
        .bind(&new.description)
        .bind(&new.category)
        .bind(&new.risk_level)
        .bind(&new.cost)
        .bind(i32::try_from(new.days).map_err(|_| MISSING)?)
        .bind(&new.currency)
        .bind(&user.id)
        .bind(&now)
        .bind(&new.request)
        .bind(&new.order)
        .bind(&new.change_order)
        .bind(json::dumps(&Value::Object(new.metadata)))
        .execute(change.db())
        .await?;
    if made.rows_affected() == 0 {
        return Err(Stop::Forward("a code that is taken"));
    }
    let mut entry = answer(&mut change, &entry_id).await?;
    entry.validation_warnings = warnings;
    let data = json!({
        "project_id": new.project,
        "entry_id": entry_id,
        "code": code,
        "risk_level": new.risk_level,
    });
    let events = event("moc.entry.proposed", &entry_id, data);
    Ok(change.done(Reply::json(&entry)?.created(), History::Silent("Python logs no activity for a new entry"), events))
}

/// `_TransitionBody`
pub(crate) struct Step {
    notes: Option<String>,
}

impl Input for Step {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let notes: Field<String> = fields.get("notes", text(0, usize::MAX))?;
        Ok(Self { notes: notes.optional() })
    }
}

const MOVE: &str = "UPDATE oe_moc_entry SET status = $2, updated_at = clock_timestamp(), \
     reviewed_by = CASE WHEN $2 = 'reviewed' THEN $3 ELSE reviewed_by END, \
     reviewed_at = CASE WHEN $2 = 'reviewed' THEN $4 ELSE reviewed_at END, \
     review_notes = CASE WHEN $2 = 'reviewed' THEN COALESCE($5, review_notes) ELSE review_notes END, \
     decided_by = CASE WHEN $2 IN ('accepted', 'declined') THEN $3 ELSE decided_by END, \
     decided_at = CASE WHEN $2 IN ('accepted', 'declined') THEN $4 ELSE decided_at END, \
     decision_notes = CASE WHEN $2 IN ('accepted', 'declined') THEN COALESCE($5, decision_notes) \
     ELSE decision_notes END, \
     implemented_by = CASE WHEN $2 = 'implemented' THEN $3 ELSE implemented_by END, \
     implemented_at = CASE WHEN $2 = 'implemented' THEN $4 ELSE implemented_at END \
     WHERE id = $1";

/// `MoCService.transition`
async fn step(
    ctx: Ctx,
    user: Principal,
    body: Step,
    mut change: Change,
    to: &'static str,
    name: &'static str,
) -> Result<Written, Stop> {
    let (entry_id, from) = entry(&ctx, &user, &mut change).await?;
    let allowed = match from.as_str() {
        "proposed" => to == "reviewed",
        "reviewed" => to == "accepted" || to == "declined",
        "accepted" => to == "implemented",
        _ => false,
    };
    if !allowed {
        return Err(MISSING);
    }
    let stored = answer(&mut change, &entry_id).await?;
    let decides = to == "accepted" || to == "declined";
    let impacts = stored
        .impacts
        .iter()
        .map(|line| {
            Ok(rules::Line {
                cost: rules::amount(&line.cost_impact.to_string())?,
                currency: line.currency.clone(),
                mitigation: line.mitigation.clone(),
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    let subject = rules::Subject {
        id: entry_id.clone(),
        status: to,
        previous: Some(from.clone()),
        risk_level: stored.risk_level.clone(),
        cost: rules::amount(&stored.cost_impact.to_string())?,
        currency: stored.currency.clone(),
        days: None,
        decision_notes: body.notes.clone().filter(|_| decides).unwrap_or(stored.decision_notes),
        impacts,
    };
    let warnings = rules::RULES.gate(&ctx, &subject, None)?;
    let now: String = sqlx::query_scalar(NOW_ISO).fetch_one(change.db()).await?;
    sqlx::query(MOVE).bind(&entry_id).bind(to).bind(&user.id).bind(&now).bind(&body.notes).execute(change.db()).await?;
    let mut entry = answer(&mut change, &entry_id).await?;
    entry.validation_warnings = warnings;
    let mut metadata = Map::new();
    metadata.insert("code".to_owned(), entry.code.clone().into());
    metadata.insert("risk_level".to_owned(), entry.risk_level.clone().into());
    let row = Activity {
        entity_type: "moc_entry",
        entity_id: entry_id.clone(),
        action: "status_changed",
        module: None,
        metadata,
    };
    let history =
        History::Full(Box::new(Row { from: Some(from), to: Some(to.to_owned()), reason: body.notes, ..Row::of(row) }));
    let data = json!({
        "project_id": entry.project_id.0,
        "entry_id": entry_id,
        "code": entry.code,
        "to_status": to,
        "actor_id": user.id,
    });
    let events = event(name, &entry_id, data);
    Ok(change.done(Reply::json(&entry)?, history, events))
}

pub(crate) async fn review_moc_entry(ctx: Ctx, user: Principal, body: Step, change: Change) -> Result<Written, Stop> {
    step(ctx, user, body, change, "reviewed", "moc.entry.reviewed").await
}

pub(crate) async fn accept_moc_entry(ctx: Ctx, user: Principal, body: Step, change: Change) -> Result<Written, Stop> {
    step(ctx, user, body, change, "accepted", "moc.entry.accepted").await
}

pub(crate) async fn decline_moc_entry(ctx: Ctx, user: Principal, body: Step, change: Change) -> Result<Written, Stop> {
    step(ctx, user, body, change, "declined", "moc.entry.declined").await
}

pub(crate) async fn implement_moc_entry(
    ctx: Ctx,
    user: Principal,
    body: Step,
    change: Change,
) -> Result<Written, Stop> {
    step(ctx, user, body, change, "implemented", "moc.entry.implemented").await
}
