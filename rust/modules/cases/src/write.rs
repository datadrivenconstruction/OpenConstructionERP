//! Pinning, unpinning and sorting cases, and deleting and copying one. Python keeps no history of
//! this and publishes no event.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Stop, Update, Written, ask,
    body::{id, list, one_of, stripped, whole},
    json, new_id,
    stored::{Id, alike, failed},
};
use serde_json::Value;

use crate::{Pin, Row, case, cases, pin};

const SILENT: (History, Events) = (History::Silent("cases have no history"), Events::Silent("and publish no event"));

fn missing() -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, "Case not found").into()
}

pub struct NewPin {
    project: String,
    source: String,
    case: String,
    order: i32,
    note: String,
}

impl Input for NewPin {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let order = fields.get("sort_order", whole(0, 999))?.or(0)?;
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            source: fields.get("case_source", one_of(&["builtin", "custom"]))?.required()?,
            case: fields.get("case_id", stripped(1, 128))?.required()?,
            order: i32::try_from(order).map_err(|_| Stop::Forward("a large place"))?,
            note: fields.get("note", stripped(0, 500))?.or(String::new())?,
        })
    }
}

pub async fn pin(_: Ctx, user: Principal, new: NewPin, mut change: Change) -> Result<Written, Stop> {
    if new.source == "custom" {
        if !oe_core::text::is_id(&new.case) {
            return Err(Stop::Forward("a case id that may be none"));
        }
        let readable: Option<i32> =
            sqlx::query_scalar("SELECT 1 FROM oe_cases_user_case WHERE id = $1 AND (owner_id = $2 OR is_shared)")
                .bind(&new.case)
                .bind(&user.id)
                .fetch_optional(change.db())
                .await?;
        readable.ok_or_else(missing)?;
    }
    // The key of the table decides which of two requests at once is the first.
    let added: Option<Pin> = sqlx::query_as(pin!(
        "INSERT INTO oe_cases_pin AS t \
         (id, created_at, updated_at, user_id, project_id, case_source, case_id, sort_order, note) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7 FROM clock_timestamp() now \
         ON CONFLICT (user_id, project_id, case_source, case_id) DO NOTHING RETURNING",
        ""
    ))
    .bind(new_id())
    .bind(&user.id)
    .bind(&new.project)
    .bind(&new.source)
    .bind(&new.case)
    .bind(new.order)
    .bind(&new.note)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    if let Some(pin) = added {
        let reply = Reply::json(&pin)?.created();
        return Ok(change.done(reply, SILENT.0, SILENT.1));
    }
    let mut pin: Pin = sqlx::query_as(pin!(
        "SELECT",
        "FROM oe_cases_pin t WHERE t.user_id = $1 AND t.project_id = $2 AND t.case_source = $3 AND t.case_id = $4 \
         FOR UPDATE"
    ))
    .bind(&user.id)
    .bind(&new.project)
    .bind(&new.source)
    .bind(&new.case)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?
    .ok_or(Stop::Forward("a pin that has just gone"))?;
    if !new.note.is_empty() {
        let mut update = Update::new("oe_cases_pin");
        update.set("note", &pin.note, new.note.clone());
        pin.note = new.note;
        if let Some(at) = update.run(&pin.id.0, change.db()).await? {
            pin.updated_at = at;
        }
    }
    let reply = Reply::json(&pin)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

/// The source and the id of the case in the query.
pub fn named(ctx: &Ctx) -> Result<(String, String), Stop> {
    let source = ask::required(ask::text(ctx, "case_source", 1, 16)?)?;
    let case = ask::required(ask::text(ctx, "case_id", 1, 128)?)?;
    Ok((source.to_owned(), case.to_owned()))
}

pub async fn unpin(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (source, case) = named(&ctx)?;
    sqlx::query(
        "DELETE FROM oe_cases_pin WHERE user_id = $1 AND project_id = $2 AND case_source = $3 AND case_id = $4",
    )
    .bind(&user.id)
    .bind(ctx.project()?)
    .bind(source)
    .bind(case)
    .execute(change.db())
    .await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

pub struct Order {
    project: String,
    pins: Vec<String>,
}

impl Input for Order {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            pins: fields.get("pin_ids", list(1, 200, id))?.required()?,
        })
    }
}

/// The named pins first, then the others as they were. An id that is no pin of the user is skipped.
fn sorted(pins: Vec<Pin>, order: &[String]) -> Vec<Pin> {
    let mut left: Vec<Option<Pin>> = pins.into_iter().map(Some).collect();
    let mut sorted = Vec::with_capacity(left.len());
    for id in order {
        let found = left.iter_mut().find(|pin| pin.as_ref().is_some_and(|pin| pin.id.0 == *id));
        sorted.extend(found.and_then(Option::take));
    }
    sorted.extend(left.into_iter().flatten());
    sorted
}

pub async fn reorder(_: Ctx, user: Principal, order: Order, mut change: Change) -> Result<Written, Stop> {
    let pins: Vec<Pin> = sqlx::query_as(pin!(
        "SELECT",
        "FROM oe_cases_pin t WHERE t.user_id = $1 AND t.project_id = $2 ORDER BY t.sort_order, t.created_at FOR UPDATE"
    ))
    .bind(&user.id)
    .bind(&order.project)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let mut pins = sorted(pins, &order.pins);
    for (place, pin) in (0..).zip(&mut pins) {
        let mut update = Update::new("oe_cases_pin");
        update.set("sort_order", &pin.sort_order, place);
        pin.sort_order = place;
        if let Some(at) = update.run(&pin.id.0, change.db()).await? {
            pin.updated_at = at;
        }
    }
    let reply = Reply::json(&pins)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

/// The case in the path, if the user may read it.
async fn readable(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Row, Stop> {
    sqlx::query_as(cases!("t.id = $1 AND (t.owner_id = $2 OR t.is_shared) FOR UPDATE"))
        .bind(ctx.id("case_id")?)
        .bind(&user.id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(missing)
}

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = readable(&ctx, &user, &mut change).await?;
    if row.owner_id.0 != user.id {
        let detail = "A shared case can be read and copied, but only its author can delete it.";
        return Err(Refusal::new(StatusCode::FORBIDDEN, detail).into());
    }
    for sql in [
        "DELETE FROM oe_cases_pin WHERE case_source = 'custom' AND case_id = $1",
        "DELETE FROM oe_cases_user_case WHERE id = $1",
    ] {
        sqlx::query(sql).bind(&row.id.0).execute(change.db()).await?;
    }
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

pub struct Fork {
    title: Option<String>,
}

impl Input for Fork {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { title: fields.get("title", stripped(0, 200))?.optional().filter(|title| !title.is_empty()) })
    }
}

/// A stored list as Python stores it again.
fn again(text: &str) -> Result<String, Stop> {
    let value: Value = serde_json::from_str(text).map_err(|_| Stop::Forward("a stored list that is none"))?;
    if alike(&value) { Ok(json::dumps(&value)) } else { Err(Stop::Forward("a stored number Python writes otherwise")) }
}

pub async fn duplicate(ctx: Ctx, user: Principal, fork: Fork, mut change: Change) -> Result<Written, Stop> {
    let mut row = readable(&ctx, &user, &mut change).await?;
    row.title = fork.title.unwrap_or_else(|| format!("{} (copy)", row.title));
    row.id = Id(new_id());
    row.owner_id = Id(user.id.clone());
    row.is_shared = false;
    let times: (String, String) = sqlx::query_as(concat!(
        "INSERT INTO oe_cases_user_case AS t (id, created_at, updated_at, owner_id, title, description, \
         long_description, category, company_types, roles, stage, est_minutes, icon, steps, source_playbook_id, \
         is_shared) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7::text::json, $8::text::json, $9, $10, $11, $12::text::json, $13, \
         false FROM clock_timestamp() now RETURNING ",
        oe_core::moment!("t.created_at"),
        ", ",
        oe_core::moment!("t.updated_at"),
    ))
    .bind(&row.id.0)
    .bind(&row.owner_id.0)
    .bind(&row.title)
    .bind(&row.description)
    .bind(&row.long_description)
    .bind(&row.category)
    .bind(again(&row.company_types)?)
    .bind(again(&row.roles)?)
    .bind(&row.stage)
    .bind(row.est_minutes)
    .bind(&row.icon)
    .bind(again(&row.steps)?)
    .bind(&row.source_playbook_id)
    .fetch_one(change.db())
    .await?;
    (row.created_at, row.updated_at) = times;
    let reply = Reply::json(&case(row, &user.id)?)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn named_pins_come_first() {
        let pin = |id: &str| Pin {
            id: Id(id.into()),
            user_id: Id("u".into()),
            project_id: Id("p".into()),
            case_source: "builtin".into(),
            case_id: id.into(),
            sort_order: 0,
            note: String::new(),
            created_at: String::new(),
            updated_at: String::new(),
        };
        let order = ["c", "x", "a", "c"].map(str::to_owned);
        let pins = sorted(["a", "b", "c", "d"].map(pin).into(), &order);
        assert_eq!(pins.iter().map(|pin| pin.id.0.as_str()).collect::<Vec<_>>(), ["c", "a", "b", "d"]);
    }
}
