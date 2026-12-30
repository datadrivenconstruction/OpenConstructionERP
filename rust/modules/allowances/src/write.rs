//! The writes of the register, with the rules of the module. Python keeps no history of any of them
//! and publishes no event. The allowance is locked, so that two of them are judged one after the other.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, Finding, History, Input, Money, Principal, Refusal, Reply, Rule, Stop, Update,
    Written,
    body::{amount, one_of, stripped},
    new_id,
    num::Num,
    projects,
    stored::{Id, failed},
};
use serde_json::Value;
use sqlx::FromRow;

use crate::{
    TYPES,
    register::{Allowance, Drawdown, Stored},
    rules::{Drawn, RULES, Subject},
};

const SILENT: (History, Events) =
    (History::Silent("Python writes none for this"), Events::Silent("and publishes no event"));

fn absent(detail: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, detail).into()
}

/// A bare `Decimal` from zero on, rounded to cents as the service does.
fn cents(value: &Value) -> Option<Num> {
    amount(value).filter(|number| !number.is_negative())?.round(2).ok()
}

fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored amount that is no number"))
}

/// The amount with the decimals it was calculated with, not those of the column.
fn money(value: Num) -> Result<Money, Stop> {
    let amount = value.to_string().parse().map_err(|_| Stop::Forward("an amount with too many digits"))?;
    Ok(Money(amount))
}

#[derive(FromRow)]
struct Held {
    project_id: String,
    label: String,
    allowance_type: String,
    held_amount: String,
    currency: String,
    notes: Option<String>,
}

#[derive(FromRow)]
struct Taken {
    id: Id,
    amount: String,
    kind: String,
}

/// The allowance, locked, and as the rules see it. The user may see its project.
async fn opened(ctx: &Ctx, user: &Principal, id: &str, change: &mut Change) -> Result<(Held, Subject), Stop> {
    let row: Held = sqlx::query_as(
        "SELECT project_id, label, allowance_type, held_amount::text, currency, notes \
         FROM oe_allowances_allowance WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?
    .ok_or_else(|| absent("Allowance not found"))?;
    projects::check(&ctx.pool, &row.project_id, user, Rule::Shared).await?;
    let drawn: Vec<Taken> = sqlx::query_as(
        "SELECT id, amount::text, kind FROM oe_allowances_drawdown WHERE allowance_id = $1 ORDER BY created_at",
    )
    .bind(id)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let one = |row: Taken| -> Result<Drawn, Stop> {
        Ok(Drawn { id: row.id.0, amount: number(&row.amount)?, release: row.kind == "release" })
    };
    let subject = Subject {
        id: id.to_owned(),
        project: row.project_id.clone(),
        label: row.label.clone(),
        held: number(&row.held_amount)?,
        currency: row.currency.clone(),
        drawn: drawn.into_iter().map(one).collect::<Result<_, Stop>>()?,
    };
    Ok((row, subject))
}

/// The answer. An amount that was sent keeps the decimals of the service.
async fn shown(id: &str, sent: Option<Num>, found: Vec<Finding>, change: &mut Change) -> Result<Allowance, Stop> {
    let row: Stored = sqlx::query_as(concat!(crate::register::allowances!(), "WHERE a.id = $1"))
        .bind(id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let mut answer = Allowance::from(row);
    if let Some(sent) = sent {
        answer.held_amount = money(sent)?;
    }
    answer.validation_warnings = found;
    Ok(answer)
}

pub struct NewAllowance {
    label: String,
    allowance_type: String,
    held: Num,
    currency: String,
    notes: Option<String>,
}

impl Input for NewAllowance {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            label: fields.get("label", stripped(0, 255))?.or(String::new())?,
            allowance_type: fields.get("allowance_type", one_of(&TYPES))?.or(TYPES[0].to_owned())?,
            held: fields.get("held_amount", cents)?.or(Num::new(0, 2))?,
            currency: fields.get("currency", stripped(0, 3))?.or(String::new())?.to_uppercase(),
            notes: fields.get("notes", stripped(0, 5000))?.optional(),
        })
    }
}

pub async fn create_allowance(
    ctx: Ctx,
    user: Principal,
    new: NewAllowance,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let subject = Subject {
        id: String::new(),
        project: project.to_owned(),
        label: new.label,
        held: new.held,
        currency: new.currency,
        drawn: Vec::new(),
    };
    let warnings = RULES.gate_money(&ctx, "create", &subject, None)?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_allowances_allowance (id, created_at, updated_at, project_id, label, allowance_type, \
         held_amount, currency, notes, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6, $7, $8 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(&subject.label)
    .bind(&new.allowance_type)
    .bind(new.held.to_string())
    .bind(&subject.currency)
    .bind(&new.notes)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&shown(&id, Some(new.held), warnings, &mut change).await?)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub struct AllowancePatch {
    label: Option<String>,
    allowance_type: Option<String>,
    held: Option<Num>,
    currency: Option<String>,
    notes: Option<Option<String>>,
}

impl Input for AllowancePatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // A null is ignored, but for the notes.
        Ok(Self {
            label: fields.get("label", stripped(0, 255))?.optional(),
            allowance_type: fields.get("allowance_type", one_of(&TYPES))?.optional(),
            held: fields.get("held_amount", cents)?.optional(),
            currency: fields.get("currency", stripped(0, 3))?.optional().map(|code| code.to_uppercase()),
            notes: fields.get("notes", stripped(0, 5000))?.sent(),
        })
    }
}

pub async fn update_allowance(
    ctx: Ctx,
    user: Principal,
    patch: AllowancePatch,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("allowance_id")?;
    let (row, before) = opened(&ctx, &user, id, &mut change).await?;
    let after = Subject {
        label: patch.label.unwrap_or_else(|| before.label.clone()),
        held: patch.held.unwrap_or(before.held),
        currency: patch.currency.unwrap_or_else(|| before.currency.clone()),
        ..before.clone()
    };
    let warnings = RULES.gate_money(&ctx, "update", &after, Some(&before))?;
    let mut update = Update::new("oe_allowances_allowance");
    update.set("label", &row.label, after.label);
    update.set("currency", &row.currency, after.currency);
    if let Some(kind) = patch.allowance_type {
        update.set("allowance_type", &row.allowance_type, kind);
    }
    if after.held.compare(before.held)?.is_ne() {
        update.put("held_amount", after.held.to_string(), "::text::numeric");
    }
    if let Some(notes) = patch.notes {
        update.set("notes", &row.notes, notes);
    }
    update.run(id, change.db()).await?;
    let reply = Reply::json(&shown(id, patch.held, warnings, &mut change).await?)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("allowance_id")?;
    let project: String = sqlx::query_scalar("SELECT project_id FROM oe_allowances_allowance WHERE id = $1 FOR UPDATE")
        .bind(id)
        .fetch_optional(change.db())
        .await?
        .ok_or_else(|| absent("Allowance not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_allowances_allowance WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

pub struct NewDrawdown {
    amount: Num,
    note: Option<String>,
}

impl Input for NewDrawdown {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            amount: fields.get("amount", cents)?.or(Num::new(0, 2))?,
            note: fields.get("note", stripped(0, 2000))?.optional(),
        })
    }
}

pub async fn create_drawdown(ctx: Ctx, user: Principal, new: NewDrawdown, mut change: Change) -> Result<Written, Stop> {
    let allowance = ctx.id("allowance_id")?;
    let (_, before) = opened(&ctx, &user, allowance, &mut change).await?;
    let mut after = before.clone();
    after.drawn.push(Drawn { id: String::new(), amount: new.amount, release: false });
    let warnings = RULES.gate_money(&ctx, "drawdown", &after, Some(&before))?;
    let mut row: Drawdown = sqlx::query_as(concat!(
        "INSERT INTO oe_allowances_drawdown AS d (id, created_at, updated_at, allowance_id, amount, note, kind, \
         created_by) SELECT $1, t, t, $2, $3::text::numeric, $4, 'drawdown', $5 FROM clock_timestamp() t \
         RETURNING d.id, d.allowance_id, d.amount, d.note, d.kind, d.created_by, ",
        oe_core::moment!("d.created_at"),
        " AS created"
    ))
    .bind(new_id())
    .bind(allowance)
    .bind(new.amount.to_string())
    .bind(&new.note)
    .bind(&user.id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    row.validation_warnings = warnings;
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn delete_drawdown(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("drawdown_id")?;
    let gone = || absent("Drawdown not found");
    let allowance: String = sqlx::query_scalar("SELECT allowance_id FROM oe_allowances_drawdown WHERE id = $1")
        .bind(id)
        .fetch_optional(change.db())
        .await?
        .ok_or_else(gone)?;
    let (_, before) = opened(&ctx, &user, &allowance, &mut change).await?;
    let mut after = before.clone();
    after.drawn.retain(|drawn| drawn.id != id);
    // Another request may have removed it while this one waited for the lock.
    if after.drawn.len() == before.drawn.len() {
        return Err(gone());
    }
    RULES.gate_money(&ctx, "delete_drawdown", &after, Some(&before))?;
    sqlx::query("DELETE FROM oe_allowances_drawdown WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}
