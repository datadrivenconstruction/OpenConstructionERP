//! Writing what somebody was promised. Refusals other than "not found" are Python's to say.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, Input, Module, Principal, Rule, State, Stop, Written,
    body::{day, id, list, one_of, stripped},
    stored::failed,
    write::{Update, new_id},
};
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};
use time::Date;

use crate::{
    commitments::answer,
    framework::context,
    parties::{of_project, require_member},
    write::{logged, refuse},
};

const UNSURE: Stop = Stop::Forward("a body that Python judges");
const REFUSED: Stop = Stop::Forward("a promise that Python refuses");
const NOTHING: &str = "Python publishes nothing for this change of a promise";
const CATEGORIES: [&str; 9] = [
    "noise",
    "traffic",
    "working_hours",
    "information",
    "compensation",
    "design_change",
    "access",
    "environment",
    "other",
];

/// A field that the client may leave out, send as `null`, or send.
type Sent<T> = Option<Option<T>>;

#[derive(Default)]
struct Promise {
    stakeholder_ids: Sent<Vec<String>>,
    source_kind: Sent<String>,
    source_ref: Sent<String>,
    text: Sent<String>,
    category: Sent<String>,
    owner_user_id: Sent<String>,
    due_date: Sent<Date>,
    verification: Sent<String>,
    cost_estimate: Sent<String>,
    currency: Sent<String>,
    release_item_id: Sent<String>,
    task_id: Sent<String>,
    risk_id: Sent<String>,
    requirement_id: Sent<String>,
}

impl Input for Promise {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "stakeholder_ids",
            "source_kind",
            "source_ref",
            "text",
            "category",
            "owner_user_id",
            "due_date",
            "verification",
            "cost_estimate",
            "currency",
            "release_item_id",
            "task_id",
            "risk_id",
            "requirement_id",
        ])?;
        let kinds = ["event", "meeting", "correspondence", "permit_condition", "manual"];
        Ok(Self {
            stakeholder_ids: fields.get("stakeholder_ids", list(0, 1000, id))?.sent(),
            source_kind: fields.get("source_kind", one_of(&kinds))?.sent(),
            source_ref: fields.get("source_ref", stripped(0, 255))?.sent(),
            text: fields.get("text", stripped(0, 10_000))?.sent(),
            category: fields.get("category", stripped(0, 32))?.sent(),
            owner_user_id: fields.get("owner_user_id", id)?.sent(),
            due_date: fields.get("due_date", day)?.sent(),
            verification: fields.get("verification", stripped(0, 10_000))?.sent(),
            cost_estimate: fields.get("cost_estimate", stripped(0, 40))?.sent(),
            currency: fields.get("currency", stripped(0, 3))?.sent(),
            release_item_id: fields.get("release_item_id", id)?.sent(),
            task_id: fields.get("task_id", id)?.sent(),
            risk_id: fields.get("risk_id", id)?.sent(),
            requirement_id: fields.get("requirement_id", id)?.sent(),
        })
    }
}

/// An amount that `str(Decimal(text))` spells as it was sent.
fn money(text: &str) -> Result<Option<String>, Stop> {
    if text.is_empty() {
        return Ok(None);
    }
    let (whole, part) = text.split_once('.').map_or((text, None), |(whole, part)| (whole, Some(part)));
    let digits = |of: &str| !of.is_empty() && of.bytes().all(|b| b.is_ascii_digit());
    let plain = digits(whole)
        && whole.len() <= 14
        && (whole == "0" || !whole.starts_with('0'))
        && part.is_none_or(|part| digits(part) && part.len() <= 4);
    if plain { Ok(Some(text.to_owned())) } else { Err(Stop::Forward("an amount that Python reads or refuses")) }
}

/// The values `_commitment_fields` makes of what was sent: `None` not sent.
#[derive(Default)]
struct Checked {
    stakeholder_ids: Option<Vec<String>>,
    category: Option<String>,
    owner_user_id: Sent<String>,
    due_date: Sent<Date>,
    text: Option<String>,
    verification: Option<String>,
    cost_estimate: Sent<String>,
    currency: Option<String>,
    risk_id: Sent<String>,
    task_id: Sent<String>,
    requirement_id: Sent<String>,
    release_item_id: Sent<String>,
}

async fn checked(ctx: &Ctx, db: &mut PgConnection, sent: &Promise) -> Result<Checked, Stop> {
    let mut out = Checked::default();
    if let Some(ids) = &sent.stakeholder_ids {
        const PARTY: &str = "SELECT 1 FROM oe_stakeholders_stakeholder WHERE id = $1 AND project_id = $2";
        let mut kept: Vec<String> = Vec::new();
        for id in ids.iter().flatten() {
            of_project(ctx, db, PARTY, id).await?;
            if !kept.contains(id) {
                kept.push(id.clone());
            }
        }
        if kept.is_empty() {
            return Err(REFUSED);
        }
        out.stakeholder_ids = Some(kept);
    }
    if let Some(Some(category)) = &sent.category {
        if !CATEGORIES.contains(&category.as_str()) {
            return Err(REFUSED);
        }
        out.category = Some(category.clone());
    }
    if let Some(Some(owner)) = &sent.owner_user_id {
        require_member(ctx, db, owner).await?;
    }
    out.owner_user_id.clone_from(&sent.owner_user_id);
    out.due_date = sent.due_date;
    out.text = sent.text.clone().flatten();
    out.verification = sent.verification.clone().flatten();
    if let Some(cost) = &sent.cost_estimate {
        out.cost_estimate = Some(match cost {
            Some(text) => money(text)?,
            None => None,
        });
    }
    if let Some(Some(currency)) = &sent.currency {
        if currency.len() != 3 || !currency.bytes().all(|b| b.is_ascii_alphabetic()) {
            return Err(REFUSED);
        }
        out.currency = Some(currency.to_ascii_uppercase());
    }
    let links = [
        (&sent.risk_id, "SELECT 1 FROM oe_risk_register WHERE id = $1 AND project_id = $2"),
        (&sent.task_id, "SELECT 1 FROM oe_tasks_task WHERE id = $1 AND project_id = $2"),
        (
            &sent.requirement_id,
            "SELECT 1 FROM oe_requirements_item r JOIN oe_requirements_set s ON s.id = r.requirement_set_id \
             WHERE r.id = $1 AND s.project_id = $2",
        ),
    ];
    for (link, sql) in links {
        if let Some(Some(row)) = link {
            of_project(ctx, db, sql, row).await?;
        }
    }
    out.risk_id.clone_from(&sent.risk_id);
    out.task_id.clone_from(&sent.task_id);
    out.requirement_id.clone_from(&sent.requirement_id);
    if let Some(Some(_)) = &sent.release_item_id {
        return Err(Stop::Forward("a release item, which the hook of another module checks"));
    }
    out.release_item_id.clone_from(&sent.release_item_id);
    Ok(out)
}

/// `_project_currency`
async fn project_currency(ctx: &Ctx, db: &mut PgConnection) -> Result<String, Stop> {
    let found: Option<String> =
        sqlx::query_scalar("SELECT COALESCE(currency, '') FROM oe_projects_project WHERE id = $1")
            .bind(ctx.project()?)
            .fetch_optional(db)
            .await?;
    let currency = found.unwrap_or_default().trim().to_ascii_uppercase();
    if currency.len() == 3 && currency.is_ascii() { Ok(currency) } else { Err(REFUSED) }
}

/// `_source`: the reference as stored, the title and the date.
async fn source(
    ctx: &Ctx,
    db: &mut PgConnection,
    kind: &str,
    reference: &str,
) -> Result<(String, String, Option<String>), Stop> {
    let sql = match kind {
        "event" => {
            "SELECT title, COALESCE(held_on, occurrence_date)::text FROM oe_stakeholders_event \
             WHERE id = $1 AND project_id = $2 AND deleted_at IS NULL"
        }
        "meeting" => {
            "SELECT title, NULLIF(left(meeting_date, 10), '') FROM oe_meetings_meeting \
             WHERE id = $1 AND project_id = $2"
        }
        "correspondence" => {
            "SELECT subject, COALESCE(NULLIF(date_received, ''), to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD')) \
             FROM oe_correspondence_correspondence WHERE id = $1 AND project_id = $2"
        }
        "permit_condition" => {
            if reference.is_empty() {
                return Err(REFUSED);
            }
            return Ok((reference.to_owned(), reference.to_owned(), None));
        }
        _ => return Ok((String::new(), String::new(), None)),
    };
    if !oe_core::text::is_id(reference) {
        return Err(REFUSED);
    }
    let found: Option<(String, Option<String>)> =
        sqlx::query_as(sql).bind(reference).bind(ctx.project()?).fetch_optional(db).await?;
    let (title, date) = found.ok_or(REFUSED)?;
    Ok((reference.to_owned(), title, date))
}

/// The next `C-001`, after the highest number in use.
fn next_code(codes: &[String]) -> Result<String, Stop> {
    let mut last = 0_i64;
    for rest in codes.iter().filter_map(|code| code.strip_prefix("C-")) {
        if !rest.is_empty() && rest.bytes().all(|b| b.is_ascii_digit()) {
            last = last.max(rest.parse().map_err(|_| UNSURE)?);
        } else if !rest.is_ascii() {
            return Err(Stop::Forward("a number that Python may read"));
        }
    }
    Ok(format!("C-{:03}", last.checked_add(1).ok_or(UNSURE)?))
}

const ADD: &str = "INSERT INTO oe_stakeholders_commitment \
     (id, created_at, updated_at, project_id, code, stakeholder_ids, source_kind, source_ref, source_snapshot, text, \
      category, owner_user_id, due_date, verification, cost_estimate, currency, task_id, risk_id, requirement_id, \
      status, decision_ref, pending_rationale, withdraw_rationale, breach_rationale, loop_not_required_rationale, \
      created_by) \
     SELECT $1, t, t, $2, $3, $4::text::json, $5, $6, $7::text::json, $8, $9, $10, $11, $12, $13::text::numeric, $14, \
            $15, $16, $17, 'proposed', '{}'::json, '', '', '', '', $18 FROM clock_timestamp() t \
     ON CONFLICT (project_id, code) DO NOTHING";

fn listed(ids: &[String]) -> String {
    oe_core::json::dumps(&json!(ids))
}

async fn create_commitment(ctx: Ctx, user: Principal, sent: Promise, mut change: Change) -> Result<Written, Stop> {
    context(&ctx).await?;
    let text = sent.text.clone().flatten().unwrap_or_default();
    if text.is_empty() || sent.stakeholder_ids.clone().flatten().is_none_or(|ids| ids.is_empty()) {
        return Err(REFUSED);
    }
    let kind = sent.source_kind.clone().flatten().unwrap_or_else(|| "manual".to_owned());
    let reference = sent.source_ref.clone().flatten().unwrap_or_default();
    let (reference, title, date) = source(&ctx, change.db(), &kind, &reference).await?;
    let fields = checked(&ctx, change.db(), &sent).await?;
    let cost = fields.cost_estimate.clone().flatten();
    let mut currency = fields.currency.clone().unwrap_or_default();
    if cost.is_some() && currency.is_empty() {
        currency = project_currency(&ctx, change.db()).await?;
    }
    let project = ctx.project()?;
    let codes: Vec<String> = sqlx::query_scalar("SELECT code FROM oe_stakeholders_commitment WHERE project_id = $1")
        .bind(project)
        .fetch_all(change.db())
        .await?;
    let code = next_code(&codes)?;
    let mut snapshot = Map::new();
    snapshot.insert("title".to_owned(), json!(title));
    snapshot.insert("date".to_owned(), json!(date));
    let made = new_id();
    let added = sqlx::query(ADD)
        .bind(&made)
        .bind(project)
        .bind(&code)
        .bind(listed(fields.stakeholder_ids.as_deref().unwrap_or_default()))
        .bind(&kind)
        .bind(&reference)
        .bind(oe_core::json::dumps(&Value::Object(snapshot.clone())))
        .bind(&text)
        .bind(fields.category.as_deref().unwrap_or("other"))
        .bind(fields.owner_user_id.flatten())
        .bind(fields.due_date.flatten())
        .bind(fields.verification.unwrap_or_default())
        .bind(&cost)
        .bind(currency)
        .bind(fields.task_id.flatten())
        .bind(fields.risk_id.flatten())
        .bind(fields.requirement_id.flatten())
        .bind(&user.id)
        .execute(change.db())
        .await?;
    if added.rows_affected() == 0 {
        return Err(Stop::Forward("a code taken at the same moment"));
    }
    let reply = answer(&ctx, &user, change.db(), &made, Some(snapshot), Some(cost)).await?.created();
    let mut metadata = Map::new();
    metadata.insert("code".to_owned(), json!(code));
    metadata.insert("source".to_owned(), json!(kind));
    let history = logged("stakeholder_commitment", &made, "created", metadata);
    Ok(change.done(reply, history, Events::Silent(NOTHING)))
}

#[derive(FromRow)]
struct Old {
    status: String,
    pending: bool,
    category: String,
    owner_user_id: Option<String>,
    due_date: Option<Date>,
    text: String,
    verification: String,
    currency: String,
    task_id: Option<String>,
    risk_id: Option<String>,
    requirement_id: Option<String>,
    release_item_id: Option<String>,
    priced: bool,
    cost_changes: bool,
    stakeholder_ids: String,
}

const OLD: &str = "SELECT status, COALESCE(pending_target, '') <> '' AS pending, category, owner_user_id, due_date, \
     text, verification, currency, task_id, risk_id, requirement_id, release_item_id, \
     cost_estimate IS NOT NULL AS priced, cost_estimate IS DISTINCT FROM $3::text::numeric AS cost_changes, \
     COALESCE(stakeholder_ids::text, '[]') AS stakeholder_ids \
     FROM oe_stakeholders_commitment WHERE id = $1 AND project_id = $2 FOR UPDATE";

async fn update_commitment(ctx: Ctx, user: Principal, sent: Promise, mut change: Change) -> Result<Written, Stop> {
    if sent.source_kind.is_some() || sent.source_ref.is_some() {
        return Err(Stop::Forward("a source sent with a change"));
    }
    let id = ctx.id("commitment_id")?;
    let wanted = match &sent.cost_estimate {
        Some(Some(text)) => money(text)?,
        _ => None,
    };
    let old: Option<Old> = sqlx::query_as(OLD)
        .bind(id)
        .bind(ctx.project()?)
        .bind(&wanted)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let Some(old) = old else { return refuse(&ctx, StatusCode::NOT_FOUND, "commitment_not_found") };
    if matches!(old.status.as_str(), "verified" | "withdrawn") || old.pending {
        return Err(REFUSED);
    }
    let fields = checked(&ctx, change.db(), &sent).await?;
    let cost_changes = fields.cost_estimate.is_some() && old.cost_changes;
    if old.status != "proposed" {
        let frozen = fields.text.as_ref().is_some_and(|text| *text != old.text)
            || fields.currency.as_ref().is_some_and(|currency| *currency != old.currency)
            || cost_changes;
        let owner = fields.owner_user_id.as_ref().is_some_and(|owner| *owner != old.owner_user_id);
        if frozen || owner {
            return Err(REFUSED);
        }
    }
    let priced = fields.cost_estimate.as_ref().map_or(old.priced, Option::is_some);
    let mut currency = fields.currency.clone();
    if priced && currency.as_ref().unwrap_or(&old.currency).is_empty() {
        currency = Some(project_currency(&ctx, change.db()).await?);
    }
    let mut update = Update::new("oe_stakeholders_commitment");
    let mut out = Map::new();
    if let Some(ids) = &fields.stakeholder_ids {
        out.insert("stakeholder_ids".to_owned(), json!(ids));
        let stored: Vec<String> = serde_json::from_str(&old.stakeholder_ids).map_err(|_| UNSURE)?;
        if stored != *ids {
            update.put("stakeholder_ids", listed(ids), "::text::json");
        }
    }
    if let Some(category) = fields.category {
        out.insert("category".to_owned(), json!(category));
        update.set("category", &old.category, category);
    }
    if let Some(owner) = fields.owner_user_id {
        out.insert("owner_user_id".to_owned(), json!(owner));
        update.set("owner_user_id", &old.owner_user_id, owner);
    }
    if let Some(due) = fields.due_date {
        out.insert("due_date".to_owned(), json!(due.map(|due| due.to_string())));
        update.set("due_date", &old.due_date, due);
    }
    if let Some(text) = fields.text {
        out.insert("text".to_owned(), json!(text));
        update.set("text", &old.text, text);
    }
    if let Some(verification) = fields.verification {
        out.insert("verification".to_owned(), json!(verification));
        update.set("verification", &old.verification, verification);
    }
    if let Some(cost) = &fields.cost_estimate {
        out.insert("cost_estimate".to_owned(), json!(cost));
        if cost_changes {
            update.put("cost_estimate", cost.clone(), "::text::numeric");
        }
    }
    if let Some(currency) = currency {
        out.insert("currency".to_owned(), json!(currency));
        update.set("currency", &old.currency, currency);
    }
    for (column, old, new) in [
        ("risk_id", &old.risk_id, fields.risk_id),
        ("task_id", &old.task_id, fields.task_id),
        ("requirement_id", &old.requirement_id, fields.requirement_id),
        ("release_item_id", &old.release_item_id, fields.release_item_id),
    ] {
        if let Some(new) = new {
            out.insert(column.to_owned(), json!(new));
            update.set(column, old, new);
        }
    }
    update.run(id, change.db()).await?;
    let reply = answer(&ctx, &user, change.db(), id, None, fields.cost_estimate).await?;
    let history = logged("stakeholder_commitment", id, "updated", out);
    Ok(change.done(reply, history, Events::Silent(NOTHING)))
}

pub fn declare(module: Module) -> Module {
    let edit = Access::Project { permission: Some("stakeholders.edit"), rule: Rule::Shared };
    let all = "/api/v1/stakeholders/projects/{project_id}/commitments";
    let one = "/api/v1/stakeholders/projects/{project_id}/commitments/{commitment_id}";
    module.write_body("create_commitment", Method::POST, all, edit, State::On, create_commitment).write_body(
        "update_commitment",
        Method::PATCH,
        one,
        edit,
        State::On,
        update_commitment,
    )
}
