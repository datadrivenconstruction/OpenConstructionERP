//! The rate cards: the list, a change of a draft, a new version and the withdrawal.

use oe_core::{
    Change, Ctx, Fields, Input, Outcome, Principal, Reply, Stop, Written,
    body::day,
    json::dumps,
    moment, new_id,
    stored::{Id, Stored, failed},
    text::{self, py_strip},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;
use time::Date;

use crate::{edit::Card, write::done};

#[derive(FromRow, Serialize)]
pub(crate) struct RateCard {
    id: Id,
    family_id: Id,
    version: i32,
    name: String,
    issuer: String,
    source: String,
    category: String,
    currency: String,
    valid_from: String,
    valid_to: Option<String>,
    bands: Stored<Vec<Value>>,
    rounding_step: String,
    minimum_amount: String,
    notes: String,
    status: String,
    reviewed_at: Option<String>,
    in_force: bool,
}

macro_rules! columns {
    () => {
        concat!(
            "c.id, c.family_id, c.version, c.name, c.issuer, c.source, c.category, c.currency, ",
            "c.valid_from::text AS valid_from, c.valid_to::text AS valid_to, c.bands::text AS bands, ",
            "c.rounding_step, c.minimum_amount, c.notes, c.status, ",
            moment!("c.reviewed_at"),
            " AS reviewed_at"
        )
    };
}

/// The latest version that has started counts, and it alone.
const LISTED: &str = concat!(
    "WITH day AS (SELECT COALESCE($1, (now() AT TIME ZONE 'utc')::date) AS d), ",
    "latest AS (SELECT DISTINCT ON (family_id) id, valid_to FROM oe_boq_rate_card, day ",
    "WHERE status = 'reviewed' AND valid_from <= day.d ORDER BY family_id, valid_from DESC, version DESC) ",
    "SELECT ",
    columns!(),
    ", COALESCE(l.id IS NOT NULL AND (l.valid_to IS NULL OR l.valid_to >= day.d), false) AS in_force ",
    "FROM oe_boq_rate_card c CROSS JOIN day LEFT JOIN latest l ON l.id = c.id ",
    "ORDER BY lower(c.name), c.family_id, c.version DESC"
);

/// One card as a write answers it, which never says that it is in force.
const ONE: &str = concat!("SELECT ", columns!(), ", false AS in_force FROM oe_boq_rate_card c WHERE c.id = $1");

#[derive(Serialize)]
struct Cards {
    items: Vec<RateCard>,
    can_edit: bool,
    can_review: bool,
}

pub(crate) async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let on: Option<Date> = match ctx.query("on_date") {
        Some(sent) => Some(text::day(sent).ok_or(Stop::Forward("a day Python reads or refuses"))?),
        None => None,
    };
    let items: Vec<RateCard> = sqlx::query_as(LISTED).bind(on).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Cards {
        items,
        can_edit: ctx.holds(&user, "boq.rate_card_edit")?,
        can_review: ctx.holds(&user, "boq.rate_card_review")?,
    })
}

async fn read(change: &mut Change, id: &str) -> Result<RateCard, Stop> {
    Ok(sqlx::query_as(ONE).bind(id).fetch_one(change.db()).await?)
}

pub(crate) async fn update(ctx: Ctx, _: Principal, new: Card, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("card_id")?;
    let bands = serde_json::to_value(&new.bands).map_err(|_| Stop::Forward("tiers that are not written"))?;
    let changed = sqlx::query(
        "UPDATE oe_boq_rate_card SET name = $2, issuer = $3, source = $4, category = $5, currency = $6, \
         valid_from = $7, valid_to = $8, bands = $9::text::json, rounding_step = $10, minimum_amount = $11, \
         notes = $12, updated_at = clock_timestamp() WHERE id = $1 AND status = 'draft'",
    )
    .bind(id)
    .bind(&new.name)
    .bind(&new.issuer)
    .bind(&new.source)
    .bind(&new.category)
    .bind(&new.currency)
    .bind(new.valid_from)
    .bind(new.valid_to)
    .bind(dumps(&bands))
    .bind(&new.rounding_step)
    .bind(&new.minimum_amount)
    .bind(&new.notes)
    .execute(change.db())
    .await?;
    if changed.rows_affected() == 0 {
        return Err(Stop::Forward("no such card, or no draft"));
    }
    let reply = Reply::json(&read(&mut change, id).await?)?;
    done(change, reply)
}

pub(crate) struct Version {
    valid_from: Date,
    valid_to: Option<Date>,
}

impl Input for Version {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let version = Self {
            valid_from: fields.get("valid_from", day)?.required()?,
            valid_to: fields.get("valid_to", day)?.optional(),
        };
        if version.valid_to.is_some_and(|to| to < version.valid_from) {
            return Err(Stop::Forward("days that Python refuses"));
        }
        Ok(version)
    }
}

pub(crate) async fn version(ctx: Ctx, user: Principal, new: Version, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("card_id")?;
    sqlx::query(
        "SELECT id FROM oe_boq_rate_card WHERE family_id = (SELECT family_id FROM oe_boq_rate_card WHERE id = $1) \
         ORDER BY id FOR UPDATE",
    )
    .bind(id)
    .fetch_all(change.db())
    .await?;
    let draft = new_id();
    let made = sqlx::query(
        "INSERT INTO oe_boq_rate_card (id, family_id, version, name, issuer, source, category, currency, \
         valid_from, valid_to, bands, rounding_step, minimum_amount, notes, status, created_by, created_at, \
         updated_at) SELECT $2, c.family_id, \
         (SELECT max(f.version) FROM oe_boq_rate_card f WHERE f.family_id = c.family_id) + 1, c.name, c.issuer, \
         c.source, c.category, c.currency, $3, $4, c.bands, c.rounding_step, c.minimum_amount, c.notes, 'draft', $5, \
         clock_timestamp(), clock_timestamp() FROM oe_boq_rate_card c WHERE c.id = $1",
    )
    .bind(id)
    .bind(&draft)
    .bind(new.valid_from)
    .bind(new.valid_to)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    if made.rows_affected() == 0 {
        return Err(Stop::Forward("no such card"));
    }
    let reply = Reply::json(&read(&mut change, &draft).await?)?;
    done(change, reply.created())
}

/// A draft with a source starts to count, unless its day is taken. Python words each refusal.
pub(crate) async fn review(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("card_id")?;
    sqlx::query(
        "SELECT id FROM oe_boq_rate_card WHERE family_id = (SELECT family_id FROM oe_boq_rate_card WHERE id = $1) \
         ORDER BY id FOR UPDATE",
    )
    .bind(id)
    .fetch_all(change.db())
    .await?;
    let held: Option<(String, String, bool)> = sqlx::query_as(
        "SELECT c.status, c.source, EXISTS (SELECT 1 FROM oe_boq_rate_card o WHERE o.family_id = c.family_id \
         AND o.status = 'reviewed' AND o.valid_from = c.valid_from) FROM oe_boq_rate_card c WHERE c.id = $1",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let ready =
        held.is_some_and(|(status, source, taken)| status == "draft" && !py_strip(&source).is_empty() && !taken);
    if !ready {
        return Err(Stop::Forward("a card that cannot be reviewed"));
    }
    sqlx::query(
        "UPDATE oe_boq_rate_card SET status = 'reviewed', reviewed_by = $2, reviewed_at = clock_timestamp(), \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&read(&mut change, id).await?)?;
    done(change, reply)
}

pub(crate) async fn withdraw(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("card_id")?;
    let changed = sqlx::query(
        "UPDATE oe_boq_rate_card SET status = 'withdrawn', updated_at = clock_timestamp() \
         WHERE id = $1 AND status = 'reviewed'",
    )
    .bind(id)
    .execute(change.db())
    .await?;
    if changed.rows_affected() == 0 {
        return Err(Stop::Forward("no such card, or none that was reviewed"));
    }
    let reply = Reply::json(&read(&mut change, id).await?)?;
    done(change, reply)
}
