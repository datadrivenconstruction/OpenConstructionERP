//! Variations of a subcontract: raised, edited, passed down from a change of the client's, billed.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Money, Principal, Refusal, Reply, State, Stop, Written,
    body::{Field, flag, id, list, one_of, stripped, text, whole},
    json::{dumps, truthy},
    new_id,
    num::Num,
    stored::failed,
    text::py_strip,
};
use serde_json::Value;

use crate::{
    of_agreement, of_project,
    records::{Change as Variation, change},
    write::{done, exact_decimal, filled, missing, object},
};

const UPDATE: &str = "subcontractors.update";
const APPROVE: &str = "subcontractors.approve_change";
const OWNERS: [&str; 2] = ["variation_order", "change_order"];

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject { permission: Some(permission), reason: "the handler checks the project" };
    module
        .write_body(
            "create_subcontract_change",
            Method::POST,
            "/api/v1/subcontractors/changes/",
            of(UPDATE),
            State::On,
            create_one,
        )
        .write_body(
            "spawn_subcontract_changes",
            Method::POST,
            "/api/v1/subcontractors/changes/from-owner-change/",
            of(UPDATE),
            State::On,
            spawn,
        )
        .write_body(
            "update_subcontract_change",
            Method::PATCH,
            "/api/v1/subcontractors/changes/{change_id}",
            of(UPDATE),
            State::On,
            update,
        )
        .write_body(
            "mark_subcontract_change_billed",
            Method::POST,
            "/api/v1/subcontractors/changes/{change_id}/mark-billed/",
            of(APPROVE),
            State::On,
            mark_billed,
        )
}

fn invalid(detail: &str) -> Stop {
    Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into()
}

/// A `Decimal(18, 2)` of pydantic, which refuses a third decimal.
fn price(value: &Value) -> Option<Num> {
    exact_decimal(18, 2)(value)
}

fn share(value: &Value) -> Option<Num> {
    exact_decimal(7, 3)(value)
        .filter(|number| !number.is_negative() && number.compare(Num::HUNDRED).is_ok_and(std::cmp::Ordering::is_le))
}

fn days(value: &Value) -> Option<i64> {
    whole(-3650, 3650)(value)
}

pub(crate) async fn money_of(change: &mut Change, sent: &str) -> Result<Money, Stop> {
    Ok(sqlx::query_scalar("SELECT $1::text::numeric").bind(sent).fetch_one(change.db()).await?)
}

async fn row(change: &mut Change, id: &str) -> Result<Variation, Stop> {
    sqlx::query_as(concat!("SELECT ", change!(), "FROM oe_subcontractors_change t WHERE t.id = $1"))
        .bind(id)
        .fetch_one(change.db())
        .await
        .map_err(failed)
}

/// The client's change: what a variation passed down takes from it.
#[derive(sqlx::FromRow)]
struct Owner {
    project_id: String,
    value: String,
    code: String,
    title: String,
    days: Option<i32>,
}

async fn owner(change: &mut Change, kind: &str, id: &str) -> Result<Option<Owner>, Stop> {
    // `value or 0` of Python turns a stored zero of any scale into a bare one.
    let sql = if kind == "variation_order" {
        "SELECT project_id, CASE WHEN COALESCE(final_cost_impact, 0) = 0 THEN '0' ELSE final_cost_impact::text END \
         AS value, code, title, COALESCE(final_schedule_days, 0) AS days FROM oe_variations_order WHERE id = $1"
    } else {
        "SELECT project_id, CASE WHEN COALESCE(approved_amount, cost_impact, 0) = 0 THEN '0' \
         ELSE COALESCE(approved_amount, cost_impact)::text END AS value, code, title, \
         COALESCE(approved_time_days, time_impact_days) AS days FROM oe_changeorders_order WHERE id = $1"
    };
    Ok(sqlx::query_as(sql).bind(id).fetch_optional(change.db()).await?)
}

/// Both halves of the link or neither, and the client's change on the same project.
async fn linked(change: &mut Change, kind: Option<&str>, id: Option<&str>, project: &str) -> Result<(), Stop> {
    let (kind, id) = match (kind, id) {
        (None, None) => return Ok(()),
        (Some(kind), Some(id)) => (kind, id),
        _ => return Err(invalid("owner_change_type and owner_change_id go together")),
    };
    if !OWNERS.contains(&kind) {
        return Err(Stop::Forward("a stored link of another kind"));
    }
    if owner(change, kind, id).await?.is_none_or(|found| found.project_id != project) {
        return Err(invalid("The owner change must exist on the agreement's project"));
    }
    Ok(())
}

/// `SubcontractChangeCreate`, the numbers as the text the answer repeats.
pub struct Draft {
    agreement: String,
    title: String,
    description: String,
    amount: String,
    back_to_back: bool,
    owner_type: Option<String>,
    owner_id: Option<String>,
    owner_amount: Option<String>,
    markup: String,
    days: i64,
    owner_days: Option<i64>,
}

impl Input for Draft {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            agreement: fields.get("agreement_id", id)?.required()?,
            title: fields.get("title", stripped(1, 500))?.required()?,
            description: fields.get("description", stripped(0, 10_000))?.or(String::new())?,
            amount: fields.get("amount", price)?.required()?.to_string(),
            back_to_back: fields.get("back_to_back", flag)?.or(true)?,
            owner_type: fields.get("owner_change_type", one_of(&OWNERS))?.optional(),
            owner_id: fields.get("owner_change_id", id)?.optional(),
            owner_amount: fields.get("owner_amount", price)?.optional().map(|number| number.to_string()),
            markup: fields.get("markup_pct", share)?.or(Num::ZERO)?.to_string(),
            days: fields.get("time_impact_days", days)?.or(0)?,
            owner_days: fields.get("owner_time_days", days)?.optional(),
        })
    }
}

async fn insert(change: &mut Change, user: &Principal, new: Draft) -> Result<Variation, Stop> {
    let agreement: Option<(String, String, Option<String>)> = sqlx::query_as(
        "SELECT status, project_id, currency FROM oe_subcontractors_agreement WHERE id = $1 FOR NO KEY UPDATE",
    )
    .bind(&new.agreement)
    .fetch_optional(change.db())
    .await?;
    let Some((status, project, currency)) = agreement else {
        return Err(missing("Subcontract agreement not found"));
    };
    if matches!(status.as_str(), "completed" | "terminated") {
        let detail = format!("Cannot change a '{status}' agreement");
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    linked(change, new.owner_type.as_deref(), new.owner_id.as_deref(), &project).await?;
    let mut owner_amount = new.owner_amount;
    let mut owner_days = new.owner_days;
    if let (Some(kind), Some(of)) = (&new.owner_type, &new.owner_id)
        && (owner_amount.is_none() || owner_days.is_none())
    {
        let found = owner(change, kind, of).await?;
        let taken: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_subcontractors_change \
             WHERE owner_change_type = $1 AND owner_change_id = $2)",
        )
        .bind(kind)
        .bind(of)
        .fetch_one(change.db())
        .await?;
        // Only the first variation under a change of the client's takes over its figures.
        if let Some(found) = found.filter(|_| !taken) {
            owner_amount = owner_amount.or(Some(found.value));
            owner_days = owner_days.or(found.days.map(i64::from));
        }
    }
    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_subcontractors_change WHERE agreement_id = $1")
        .bind(&new.agreement)
        .fetch_one(change.db())
        .await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_subcontractors_change (id, created_at, updated_at, agreement_id, project_id, code, title, \
         description, amount, currency, status, back_to_back, owner_change_type, owner_change_id, decision_note, \
         owner_amount, markup_pct, time_impact_days, owner_time_days, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::numeric, $8, 'draft', $9, $10, $11, '', \
         $12::text::numeric, $13::text::numeric, $14, $15, $16, '{}'::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.agreement)
    .bind(&project)
    .bind(format!("SCO-{:03}", count + 1))
    .bind(&new.title)
    .bind(&new.description)
    .bind(&new.amount)
    .bind(currency.unwrap_or_default())
    .bind(new.back_to_back)
    .bind(&new.owner_type)
    .bind(&new.owner_id)
    .bind(&owner_amount)
    .bind(&new.markup)
    .bind(new.days)
    .bind(owner_days)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let mut made = row(change, &id).await?;
    // Python answers with the numbers as they came, not with what the columns made of them.
    made.amount = money_of(change, &new.amount).await?;
    made.markup_pct = money_of(change, &new.markup).await?;
    if let Some(sent) = &owner_amount {
        made.owner_amount = Some(money_of(change, sent).await?);
    }
    Ok(made)
}

async fn create_one(ctx: Ctx, user: Principal, new: Draft, mut change: Change) -> Result<Written, Stop> {
    of_agreement(&ctx, &user, &new.agreement).await?;
    let made = insert(&mut change, &user, new).await?;
    let reply = Reply::json(&made)?.created();
    done(change, reply)
}

struct Line {
    agreement: String,
    amount: Option<Num>,
    share: Option<Num>,
    markup: Num,
    days: i64,
    title: String,
    back_to_back: bool,
}

fn line(value: &Value) -> Option<Line> {
    let fields = Fields::of(value)?;
    Some(Line {
        agreement: fields.get("agreement_id", id).ok()?.required().ok()?,
        amount: fields.get("amount", price).ok()?.optional(),
        share: fields.get("owner_share", price).ok()?.optional(),
        markup: fields.get("markup_pct", share).ok()?.or(Num::ZERO).ok()?,
        days: fields.get("time_impact_days", days).ok()?.or(0).ok()?,
        title: fields.get("title", text(0, 500)).ok()?.or(String::new()).ok()?,
        back_to_back: fields.get("back_to_back", flag).ok()?.or(true).ok()?,
    })
}

pub struct Spawn {
    kind: String,
    owner: String,
    lines: Vec<Line>,
}

impl Input for Spawn {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            kind: fields.get("owner_change_type", one_of(&OWNERS))?.required()?,
            owner: fields.get("owner_change_id", id)?.required()?,
            lines: fields.get("lines", list(1, 50, line))?.required()?,
        })
    }
}

/// The client's value less the markup, to the cent, half away from zero.
fn passed(value: Num, markup: Num) -> Result<Num, Stop> {
    let factor = Num::ONE.minus(markup.over(Num::HUNDRED)?)?;
    let result = value.times(factor)?.round(2)?;
    if result.is_zero() && value.is_negative() {
        return Err(Stop::Forward("a zero that Python writes with a sign"));
    }
    Ok(result)
}

async fn spawn(ctx: Ctx, user: Principal, new: Spawn, mut change: Change) -> Result<Written, Stop> {
    for line in &new.lines {
        of_agreement(&ctx, &user, &line.agreement).await?;
    }
    let Some(found) = owner(&mut change, &new.kind, &new.owner).await? else {
        return Err(missing("Owner change not found"));
    };
    let value = Num::read(&found.value)?.ok_or(Stop::Forward("a value that is no number"))?;
    let time = found.days.map(i64::from);
    let alone = new.lines.len() == 1;
    // All locked in one order, so two requests naming them the other way round cannot deadlock.
    let agreements: Vec<&str> = new.lines.iter().map(|line| line.agreement.as_str()).collect();
    sqlx::query("SELECT id FROM oe_subcontractors_agreement WHERE id = ANY($1) ORDER BY id FOR NO KEY UPDATE")
        .bind(agreements)
        .execute(change.db())
        .await?;
    let mut made = Vec::with_capacity(new.lines.len());
    for line in new.lines {
        let taken = line.share.or_else(|| alone.then_some(value));
        let amount = match (line.amount, taken) {
            (Some(amount), _) => amount,
            (None, Some(taken)) if line.back_to_back => passed(taken, line.markup)?,
            _ => return Err(invalid("A line needs an amount, or an owner_share to pass down")),
        };
        let title = if line.title.is_empty() {
            py_strip(&format!("{} {}", found.code, found.title)).to_owned()
        } else {
            line.title
        };
        let title: String = title.chars().take(500).collect();
        let title = py_strip(if title.is_empty() { &found.code } else { &title }).to_owned();
        // Python checks each variation again and fails in its own way on what its schema refuses.
        if title.is_empty()
            || taken.is_some_and(|taken| taken.places() > 2)
            || time.is_some_and(|time| !(-3650..=3650).contains(&time))
        {
            return Err(Stop::Forward("a figure of the client's change that the schema refuses"));
        }
        let draft = Draft {
            agreement: line.agreement,
            title,
            description: String::new(),
            amount: amount.to_string(),
            back_to_back: line.back_to_back,
            owner_type: Some(new.kind.clone()),
            owner_id: Some(new.owner.clone()),
            owner_amount: taken.map(|number| number.to_string()),
            markup: line.markup.to_string(),
            days: line.days,
            owner_days: time,
        };
        made.push(insert(&mut change, &user, draft).await?);
    }
    let reply = Reply::json(&made)?.created();
    done(change, reply)
}

pub struct Sets {
    title: Option<String>,
    description: Option<String>,
    amount: Option<String>,
    back_to_back: Option<bool>,
    owner_type: Option<Option<String>>,
    owner_id: Option<Option<String>>,
    owner_amount: Option<Option<String>>,
    markup: Option<String>,
    /// The client amount or the markup was named, a null included.
    repriced: bool,
    days: Option<i64>,
    owner_days: Option<Option<i64>>,
}

impl Input for Sets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let written = |sent: Option<Option<Num>>| sent.map(|value| value.map(|number| number.to_string()));
        // A null for these two is skipped, one for a column that takes none is Python's.
        let kept = |sent: Field<Num>| sent.optional().map(|number| number.to_string());
        let markup = fields.get("markup_pct", share)?;
        let client = fields.get("owner_amount", price)?.sent();
        Ok(Self {
            repriced: client.is_some() || !matches!(markup, Field::Absent),
            title: filled(fields.get("title", stripped(1, 500))?.sent())?,
            description: filled(fields.get("description", stripped(0, 10_000))?.sent())?,
            amount: filled(written(fields.get("amount", price)?.sent()))?,
            back_to_back: filled(fields.get("back_to_back", flag)?.sent())?,
            owner_type: fields.get("owner_change_type", one_of(&OWNERS))?.sent(),
            owner_id: fields.get("owner_change_id", id)?.sent(),
            owner_amount: written(client),
            markup: kept(markup),
            days: fields.get("time_impact_days", days)?.optional(),
            owner_days: fields.get("owner_time_days", days)?.sent(),
        })
    }
}

#[derive(sqlx::FromRow)]
struct Held {
    status: String,
    project_id: String,
    owner_change_type: Option<String>,
    owner_change_id: Option<String>,
    back_to_back: bool,
    owner_amount: Option<String>,
    markup_pct: String,
}

/// The project check that comes before anything else is read of a variation.
async fn of_change(ctx: &Ctx, user: &Principal, id: &str) -> Result<(), Stop> {
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_subcontractors_change WHERE id = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await?;
    let Some(project) = project else { return Err(missing("Subcontract change not found")) };
    of_project(ctx, user, &project).await
}

async fn update(ctx: Ctx, user: Principal, new: Sets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("change_id")?;
    of_change(&ctx, &user, id).await?;
    let held: Option<Held> = sqlx::query_as(
        "SELECT status, project_id, owner_change_type, owner_change_id, back_to_back, \
         owner_amount::text AS owner_amount, COALESCE(markup_pct, 0)::text AS markup_pct \
         FROM oe_subcontractors_change WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let Some(held) = held else { return Err(missing("Subcontract change not found")) };
    if !matches!(held.status.as_str(), "draft" | "rejected") {
        let detail = format!("A '{}' change cannot be edited", held.status);
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    if new.owner_type.is_some() || new.owner_id.is_some() {
        let kind = new.owner_type.as_ref().unwrap_or(&held.owner_change_type);
        let of = new.owner_id.as_ref().unwrap_or(&held.owner_change_id);
        linked(&mut change, kind.as_deref(), of.as_deref(), &held.project_id).await?;
    }
    let mut amount = new.amount;
    if amount.is_none()
        && new.repriced
        && new.back_to_back.unwrap_or(held.back_to_back)
        && let Some(value) = new.owner_amount.as_ref().unwrap_or(&held.owner_amount)
    {
        let read =
            |text: &str| -> Result<Num, Stop> { Num::read(text)?.ok_or(Stop::Forward("a value that is no number")) };
        let markup = read(new.markup.as_deref().unwrap_or(&held.markup_pct))?;
        amount = Some(passed(read(value)?, markup)?.to_string());
    }
    let columns = "title, description, amount, back_to_back, owner_change_type, owner_change_id, owner_amount, \
                   markup_pct, time_impact_days, owner_time_days";
    let sql = format!(
        "UPDATE oe_subcontractors_change c SET ({columns}, updated_at) = \
         (n.title, n.description, n.amount, n.back_to_back, n.owner_change_type, n.owner_change_id, \
         n.owner_amount, n.markup_pct, n.time_impact_days, n.owner_time_days, clock_timestamp()) \
         FROM (SELECT COALESCE($2, title) AS title, COALESCE($3, description) AS description, \
         COALESCE($4::text::numeric, amount)::numeric(18, 2) AS amount, \
         COALESCE($5, back_to_back) AS back_to_back, \
         CASE WHEN $6 THEN $7 ELSE owner_change_type END AS owner_change_type, \
         CASE WHEN $8 THEN $9 ELSE owner_change_id END AS owner_change_id, \
         CASE WHEN $10 THEN $11::text::numeric(18, 2) ELSE owner_amount END AS owner_amount, \
         COALESCE($12::text::numeric, markup_pct)::numeric(7, 3) AS markup_pct, \
         COALESCE($13, time_impact_days) AS time_impact_days, \
         CASE WHEN $14 THEN $15 ELSE owner_time_days END AS owner_time_days \
         FROM oe_subcontractors_change WHERE id = $1) n \
         WHERE c.id = $1 AND (c.title, c.description, c.amount, c.back_to_back, c.owner_change_type, \
         c.owner_change_id, c.owner_amount, c.markup_pct, c.time_impact_days, c.owner_time_days) \
         IS DISTINCT FROM (n.title, n.description, n.amount, n.back_to_back, n.owner_change_type, \
         n.owner_change_id, n.owner_amount, n.markup_pct, n.time_impact_days, n.owner_time_days)"
    );
    sqlx::query(sqlx::AssertSqlSafe(sql))
        .bind(id)
        .bind(&new.title)
        .bind(&new.description)
        .bind(&amount)
        .bind(new.back_to_back)
        .bind(new.owner_type.is_some())
        .bind(new.owner_type.clone().flatten())
        .bind(new.owner_id.is_some())
        .bind(new.owner_id.clone().flatten())
        .bind(new.owner_amount.is_some())
        .bind(new.owner_amount.clone().flatten())
        .bind(&new.markup)
        .bind(new.days)
        .bind(new.owner_days.is_some())
        .bind(new.owner_days.flatten())
        .execute(change.db())
        .await?;
    let mut made = row(&mut change, id).await?;
    if let Some(sent) = &amount {
        made.amount = money_of(&mut change, sent).await?;
    }
    if let Some(Some(sent)) = &new.owner_amount {
        made.owner_amount = Some(money_of(&mut change, sent).await?);
    }
    if let Some(sent) = &new.markup {
        made.markup_pct = money_of(&mut change, sent).await?;
    }
    let reply = Reply::json(&made)?;
    done(change, reply)
}

pub struct Billed {
    application: String,
}

impl Input for Billed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { application: fields.get("application_id", id)?.required()? })
    }
}

async fn mark_billed(ctx: Ctx, user: Principal, new: Billed, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("change_id")?;
    of_change(&ctx, &user, id).await?;
    let held: Option<(String, bool, String, String)> = sqlx::query_as(
        "SELECT status, applied_amount IS NOT NULL, agreement_id, COALESCE(NULLIF(metadata::text, 'null'), '{}') \
         FROM oe_subcontractors_change WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let Some((status, applied, agreement, metadata)) = held else {
        return Err(missing("Subcontract change not found"));
    };
    if status != "approved" || !applied {
        return Err(Refusal::new(StatusCode::CONFLICT, "Only an approved change can be billed").into());
    }
    let of: Option<String> =
        sqlx::query_scalar("SELECT agreement_id FROM oe_subcontractors_payment_application WHERE id = $1")
            .bind(&new.application)
            .fetch_optional(change.db())
            .await?;
    if of != Some(agreement) {
        return Err(invalid("The payment application must belong to the same agreement"));
    }
    let mut metadata = object(&metadata)?;
    let billed = metadata.get("billed_in");
    if billed.and_then(Value::as_str) != Some(new.application.as_str()) {
        if billed.is_some_and(truthy) {
            let detail = "This change is already billed in another application";
            return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
        }
        metadata.insert("billed_in".to_owned(), Value::String(new.application));
        sqlx::query(
            "UPDATE oe_subcontractors_change SET metadata = $2::text::json, updated_at = clock_timestamp() \
             WHERE id = $1",
        )
        .bind(id)
        .bind(dumps(&Value::Object(metadata)))
        .execute(change.db())
        .await?;
    }
    let made = row(&mut change, id).await?;
    let reply = Reply::json(&made)?;
    done(change, reply)
}
