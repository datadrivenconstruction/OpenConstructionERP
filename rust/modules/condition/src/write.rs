//! Planning, changing and removing a maintenance action, and removing a rating. Python keeps no
//! history of these and publishes no event.

use std::cmp::Ordering;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Field, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{amount, id, stripped, whole},
    new_id,
    num::Num,
    projects,
    stored::failed,
};
use serde_json::Value;

use crate::records::{ActionResponse, action_response};

const TABLE: &str = "oe_condition_action";
const ASSETS: [&str; 3] = ["bim_element", "plant_item", "element"];
const TYPES: [&str; 4] = ["inspect", "maintain", "repair", "replace"];
const STATUSES: [&str; 4] = ["proposed", "approved", "done", "rejected"];
const SILENT: (History, Events) =
    (History::Silent("condition records keep no history"), Events::Silent("and publish no event"));

fn missing(what: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, what).into()
}

/// A text that is stripped and then matches one of the words.
fn word(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| stripped(0, 100)(value).filter(|text| allowed.contains(&text.as_str()))
}

fn currency(value: &Value) -> Option<String> {
    stripped(3, 3)(value).filter(|text| text.bytes().all(|b| b.is_ascii_uppercase()))
}

/// `Decimal` with `ge=0`, `max_digits` and `decimal_places`. What has more places is left to Python.
fn measure(digits: u32, places: u32) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        let limit = Num::new(10u128.pow(digits - places), 0);
        amount(value).filter(|number| {
            !number.is_negative() && number.places() <= places && number.compare(limit).is_ok_and(Ordering::is_lt)
        })
    }
}

fn number(value: &Value, least: i64, most: i64) -> Option<i32> {
    whole(least, most)(value).and_then(|number| i32::try_from(number).ok())
}

fn year(value: &Value) -> Option<i32> {
    number(value, 1900, 2300)
}

fn interval(value: &Value) -> Option<i32> {
    number(value, 1, 100)
}

fn priority(value: &Value) -> Option<i32> {
    number(value, 1, 4)
}

pub struct NewAction {
    project: String,
    assessment: Option<String>,
    kind: String,
    asset: Option<String>,
    element: String,
    area: Option<String>,
    action: String,
    description: String,
    first_year: i32,
    interval: Option<i32>,
    quantity: Option<Num>,
    unit: Option<String>,
    unit_cost: Option<Num>,
    currency: Option<String>,
    priority: i32,
    notes: Option<String>,
}

impl Input for NewAction {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            assessment: fields.get("assessment_id", id)?.optional(),
            kind: fields.get("asset_kind", word(&ASSETS))?.or("element".to_owned())?,
            asset: fields.get("asset_ref", stripped(0, 100))?.optional(),
            element: fields.get("element_name", stripped(1, 255))?.required()?,
            area: fields.get("area", stripped(0, 255))?.optional(),
            action: fields.get("action_type", word(&TYPES))?.required()?,
            description: fields.get("description", stripped(0, 500))?.or(String::new())?,
            first_year: fields.get("first_year", year)?.required()?,
            interval: fields.get("interval_years", interval)?.optional(),
            quantity: fields.get("quantity", measure(18, 4))?.optional(),
            unit: fields.get("unit", stripped(0, 20))?.optional(),
            unit_cost: fields.get("unit_cost", measure(18, 2))?.optional(),
            currency: fields.get("currency", currency)?.optional(),
            priority: fields.get("priority", priority)?.or(3)?,
            notes: fields.get("notes", stripped(0, 5000))?.optional(),
        })
    }
}

fn shown(number: Option<Num>) -> Option<String> {
    number.map(|number| number.to_string())
}

/// The action as the database holds it.
async fn stored(id: &str, change: &mut Change) -> Result<Option<ActionResponse>, Stop> {
    sqlx::query_as(concat!("SELECT ", action_response!(), "FROM oe_condition_action t WHERE t.id = $1"))
        .bind(id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)
}

pub async fn create(_: Ctx, user: Principal, new: NewAction, mut change: Change) -> Result<Written, Stop> {
    if let Some(assessment) = &new.assessment {
        let project: Option<String> =
            sqlx::query_scalar("SELECT project_id::text FROM oe_condition_assessment WHERE id = $1")
                .bind(assessment)
                .fetch_optional(change.db())
                .await?;
        if project.as_ref() != Some(&new.project) {
            return Err(missing("Assessment not found"));
        }
    }
    let action = new_id();
    sqlx::query(
        "INSERT INTO oe_condition_action (id, created_at, updated_at, project_id, assessment_id, asset_kind, \
         asset_ref, element_name, area, action_type, description, first_year, interval_years, quantity, unit, \
         unit_cost, currency, priority, notes, status, source, decided_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12::text::numeric, $13, $14::text::numeric, \
         $15, $16, $17, 'approved', 'manual', $18, '{}'::json FROM clock_timestamp() t",
    )
    .bind(&action)
    .bind(&new.project)
    .bind(&new.assessment)
    .bind(&new.kind)
    .bind(&new.asset)
    .bind(&new.element)
    .bind(&new.area)
    .bind(&new.action)
    .bind(&new.description)
    .bind(new.first_year)
    .bind(new.interval)
    .bind(shown(new.quantity))
    .bind(&new.unit)
    .bind(shown(new.unit_cost))
    .bind(&new.currency)
    .bind(new.priority)
    .bind(&new.notes)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let row = stored(&action, &mut change).await?.ok_or(Stop::Forward("an action that has just gone"))?;
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

/// The action in the path, locked, if the user may open its project.
async fn locked(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<ActionResponse, Stop> {
    let row: Option<ActionResponse> =
        sqlx::query_as(concat!("SELECT ", action_response!(), "FROM oe_condition_action t WHERE t.id = $1 FOR UPDATE"))
            .bind(ctx.id("action_id")?)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let row = row.ok_or_else(|| missing("Action not found"))?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    Ok(row)
}

/// Sent fields only. `None` of a column that takes none makes Python fail, so it is left to it.
pub struct ActionChange {
    action: Option<String>,
    description: Option<String>,
    first_year: Option<i32>,
    interval: Option<Option<i32>>,
    quantity: Option<Option<Num>>,
    unit: Option<Option<String>>,
    unit_cost: Option<Option<Num>>,
    currency: Option<Option<String>>,
    priority: Option<i32>,
    status: Option<String>,
    notes: Option<Option<String>>,
}

fn kept<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Is(value) => Ok(Some(value)),
        Field::Absent => Ok(None),
        Field::Null => Err(Stop::Forward("a null for a column that takes none")),
    }
}

impl Input for ActionChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            action: kept(fields.get("action_type", word(&TYPES))?)?,
            description: kept(fields.get("description", stripped(0, 500))?)?,
            first_year: kept(fields.get("first_year", year)?)?,
            interval: fields.get("interval_years", interval)?.sent(),
            quantity: fields.get("quantity", measure(18, 4))?.sent(),
            unit: fields.get("unit", stripped(0, 20))?.sent(),
            unit_cost: fields.get("unit_cost", measure(18, 2))?.sent(),
            currency: fields.get("currency", currency)?.sent(),
            priority: kept(fields.get("priority", priority)?)?,
            status: kept(fields.get("status", word(&STATUSES))?)?,
            notes: fields.get("notes", stripped(0, 5000))?.sent(),
        })
    }
}

/// Note a number that is another one, not one with other digits.
fn renumber(update: &mut Update, column: &'static str, old: Option<&str>, new: Option<Num>) -> Result<(), Stop> {
    let same = match (old, new) {
        (Some(old), Some(new)) => {
            let old = Num::read(old)?.ok_or(Stop::Forward("a stored number that is none"))?;
            old.compare(new)? == Ordering::Equal
        }
        (None, None) => true,
        _ => false,
    };
    if !same {
        update.put(column, shown(new), "::text::numeric");
    }
    Ok(())
}

pub async fn update(ctx: Ctx, user: Principal, new: ActionChange, mut change: Change) -> Result<Written, Stop> {
    let row = locked(&ctx, &user, &mut change).await?;
    let decides = new
        .status
        .as_deref()
        .is_some_and(|status| status != row.status && (status == "approved" || status == "rejected"));
    if decides && !ctx.holds(&user, "condition.approve")? {
        return Err(Stop::Forward("Python refuses who may not decide"));
    }
    let mut update = Update::new(TABLE);
    if let Some(value) = new.action {
        update.set("action_type", &row.action_type, value);
    }
    if let Some(value) = new.description {
        update.set("description", &row.description, value);
    }
    if let Some(value) = new.first_year {
        update.set("first_year", &row.first_year, value);
    }
    if let Some(value) = new.interval {
        update.set("interval_years", &row.interval_years, value);
    }
    if let Some(value) = new.quantity {
        renumber(&mut update, "quantity", row.quantity.as_deref(), value)?;
    }
    if let Some(value) = new.unit {
        update.set("unit", &row.unit, value);
    }
    if let Some(value) = new.unit_cost {
        renumber(&mut update, "unit_cost", row.unit_cost.as_deref(), value)?;
    }
    if let Some(value) = new.currency {
        update.set("currency", &row.currency, value);
    }
    if let Some(value) = new.priority {
        update.set("priority", &row.priority, value);
    }
    if let Some(value) = new.status {
        update.set("status", &row.status, value);
        update.set("decided_by", &row.decided_by, Some(user.id.clone()));
    }
    if let Some(value) = new.notes {
        update.set("notes", &row.notes, value);
    }
    update.run(&row.id.0, change.db()).await?;
    let row = stored(&row.id.0, &mut change).await?.ok_or(Stop::Forward("an action that has just gone"))?;
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = locked(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_condition_action WHERE id = $1").bind(&row.id.0).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

/// The actions that came from the rating keep their figures, the database takes the link away.
pub async fn delete_assessment(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("assessment_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id::text FROM oe_condition_assessment WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or_else(|| missing("Assessment not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_condition_assessment WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}
