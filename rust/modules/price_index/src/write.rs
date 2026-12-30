//! The writes of the reference data: series, regional factors, quarterly indices and norms.
//! None of them leaves a history row or an event.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Stop, Update, Written,
    body::{amount, decimal, one_of, stripped},
    moment, new_id,
    num::{Num, Plain},
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::{IndexValue, Norm, Series, quarter};

pub(crate) const SILENT: (History, Events) =
    (History::Silent("Python writes no history for this change"), Events::Silent("nor does it publish an event"));
const GROUPS: [&str; 4] = ["labor", "machine", "operator_wages", "material"];
/// The notes the seeder puts on its sample rows.
const SAMPLE_INDEX_NOTE: &str = "SAMPLE for demonstration only, not an official value. Replace it with the \
     value from the Minstroy quarterly letter for your region and quarter.";
const SAMPLE_NORM_NOTE: &str = "SAMPLE for demonstration only, not an official value. Replace it with the \
     percentages Minstroy orders 812/pr (NR) and 774/pr (SP) give for this type of work.";

macro_rules! index_columns {
    () => {
        concat!(
            "t.id, t.region_code, t.quarter, t.resource_group, t.index_value, t.source, t.is_sample, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at"
        )
    };
}

macro_rules! norm_columns {
    () => {
        concat!(
            "t.id, t.work_type_code, t.label, t.nr_pct, t.sp_pct, t.source, t.is_sample, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at"
        )
    };
}

pub(crate) fn absent(detail: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, detail).into()
}

pub(crate) fn differs(old: Num, new: Num) -> Result<bool, Stop> {
    Ok(new.compare(old)?.is_ne())
}

/// `Decimal18_6` above zero.
pub(crate) fn factor(value: &Value) -> Option<Num> {
    decimal(18, 6)(value).filter(|number| number.is_positive())
}

/// A bare `Decimal` above zero.
fn index_value(value: &Value) -> Option<Num> {
    amount(value).filter(|number| {
        number.is_positive() && number.compare(Num::new(1_000_000_000_000, 0)).is_ok_and(std::cmp::Ordering::is_le)
    })
}

/// A bare `Decimal` of a percentage, from 0 to 10000.
fn percent(value: &Value) -> Option<Num> {
    amount(value).filter(|number| {
        !number.is_negative() && number.compare(Num::new(10_000, 0)).is_ok_and(std::cmp::Ordering::is_le)
    })
}

// ── Series ──────────────────────────────────────────────────────────────────

pub struct NewSeries {
    name: String,
    description: String,
    source_attribution: String,
    source_url: String,
}

impl Input for NewSeries {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            description: fields.get("description", stripped(0, 5000))?.or(String::new())?,
            source_attribution: fields.get("source_attribution", stripped(0, 2000))?.or(String::new())?,
            source_url: fields.get("source_url", stripped(0, 500))?.or(String::new())?,
        })
    }
}

macro_rules! one_series {
    () => {
        concat!(
            "SELECT t.id, t.name, t.description, t.source_attribution, t.source_url, ",
            "(SELECT count(*) FROM oe_price_index_point p WHERE p.series_id = t.id) AS point_count, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_price_index_series t WHERE t.id = $1"
        )
    };
}

/// A name that is taken breaks the unique key, and Python answers that.
pub async fn create_series(_: Ctx, _: Principal, new: NewSeries, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_price_index_series (id, created_at, updated_at, name, description, source_attribution, \
         source_url) SELECT $1, c, c, $2, $3, $4, $5 FROM clock_timestamp() c",
    )
    .bind(&id)
    .bind(&new.name)
    .bind(&new.description)
    .bind(&new.source_attribution)
    .bind(&new.source_url)
    .execute(change.db())
    .await?;
    let row: Series = sqlx::query_as(one_series!()).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub struct SeriesPatch {
    name: Option<String>,
    description: Option<String>,
    source_attribution: Option<String>,
    source_url: Option<String>,
}

impl Input for SeriesPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // A null is sent and ignored.
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.optional(),
            description: fields.get("description", stripped(0, 5000))?.optional(),
            source_attribution: fields.get("source_attribution", stripped(0, 2000))?.optional(),
            source_url: fields.get("source_url", stripped(0, 500))?.optional(),
        })
    }
}

#[derive(FromRow)]
struct StoredSeries {
    name: String,
    description: String,
    source_attribution: String,
    source_url: String,
}

pub async fn update_series(ctx: Ctx, _: Principal, patch: SeriesPatch, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("series_id")?;
    let old: Option<StoredSeries> = sqlx::query_as(
        "SELECT name, description, source_attribution, source_url FROM oe_price_index_series WHERE id = $1 \
         FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let old = old.ok_or_else(|| absent("Cost-index series not found"))?;
    let mut update = Update::new("oe_price_index_series");
    for (column, old, new) in [
        ("name", old.name, patch.name),
        ("description", old.description, patch.description),
        ("source_attribution", old.source_attribution, patch.source_attribution),
        ("source_url", old.source_url, patch.source_url),
    ] {
        if let Some(new) = new {
            update.set(column, &old, new);
        }
    }
    update.run(id, change.db()).await?;
    let row: Series = sqlx::query_as(one_series!()).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn delete_series(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("series_id")?;
    let found: Option<String> = sqlx::query_scalar("SELECT id FROM oe_price_index_series WHERE id = $1 FOR UPDATE")
        .bind(id)
        .fetch_optional(change.db())
        .await?;
    found.ok_or_else(|| absent("Cost-index series not found"))?;
    sqlx::query("DELETE FROM oe_price_index_point WHERE series_id = $1").bind(id).execute(change.db()).await?;
    sqlx::query("DELETE FROM oe_price_index_series WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

pub async fn delete_point(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let (series, point) = (ctx.id("series_id")?, ctx.id("point_id")?);
    let gone = sqlx::query("DELETE FROM oe_price_index_point WHERE id = $1 AND series_id = $2")
        .bind(point)
        .bind(series)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(absent("Cost-index point not found"));
    }
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

// ── Location factors ────────────────────────────────────────────────────────

/// A factor just written is echoed as it was sent, not as the column keeps it.
#[derive(Serialize)]
struct WrittenFactor {
    id: Id,
    region_code: String,
    label: String,
    factor: String,
    created_at: String,
    updated_at: String,
}

#[derive(FromRow)]
struct StoredFactor {
    id: Id,
    region_code: String,
    label: String,
    factor: Num,
    created_at: String,
    updated_at: String,
}

pub struct NewFactor {
    region_code: String,
    label: String,
    factor: Num,
}

impl Input for NewFactor {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            region_code: fields.get("region_code", stripped(1, 64))?.required()?,
            label: fields.get("label", stripped(0, 255))?.or(String::new())?,
            factor: fields.get("factor", factor)?.required()?,
        })
    }
}

macro_rules! stored_factor {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, t.region_code, t.label, t.factor::text AS factor, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_price_index_location_factor t WHERE t.id = $1",
            $tail
        )
    };
}

/// A region that has a factor breaks the unique key, and Python answers that.
pub async fn create_location_factor(_: Ctx, _: Principal, new: NewFactor, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_price_index_location_factor (id, created_at, updated_at, region_code, label, factor) \
         SELECT $1, c, c, $2, $3, $4::text::numeric FROM clock_timestamp() c",
    )
    .bind(&id)
    .bind(&new.region_code)
    .bind(&new.label)
    .bind(new.factor.to_string())
    .execute(change.db())
    .await?;
    let row: StoredFactor =
        sqlx::query_as(stored_factor!("")).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&WrittenFactor {
        id: row.id,
        region_code: row.region_code,
        label: row.label,
        factor: Plain(new.factor).to_string(),
        created_at: row.created_at,
        updated_at: row.updated_at,
    })?
    .created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub struct FactorPatch {
    region_code: Option<String>,
    label: Option<String>,
    factor: Option<Num>,
}

impl Input for FactorPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            region_code: fields.get("region_code", stripped(1, 64))?.optional(),
            label: fields.get("label", stripped(0, 255))?.optional(),
            factor: fields.get("factor", factor)?.optional(),
        })
    }
}

pub async fn update_location_factor(
    ctx: Ctx,
    _: Principal,
    patch: FactorPatch,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("factor_id")?;
    let old: Option<StoredFactor> =
        sqlx::query_as(stored_factor!(" FOR UPDATE")).bind(id).fetch_optional(change.db()).await?;
    let old = old.ok_or_else(|| absent("Location factor not found"))?;
    let mut update = Update::new("oe_price_index_location_factor");
    let region_code = patch.region_code.unwrap_or_else(|| old.region_code.clone());
    let label = patch.label.unwrap_or_else(|| old.label.clone());
    update.set("region_code", &old.region_code, region_code.clone());
    update.set("label", &old.label, label.clone());
    if let Some(factor) = patch.factor
        && differs(old.factor, factor)?
    {
        update.put("factor", factor.to_string(), "::text::numeric");
    }
    let updated_at = update.run(id, change.db()).await?;
    let reply = Reply::json(&WrittenFactor {
        id: old.id,
        region_code,
        label,
        factor: Plain(patch.factor.unwrap_or(old.factor)).to_string(),
        created_at: old.created_at,
        updated_at: updated_at.unwrap_or(old.updated_at),
    })?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn delete_location_factor(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let gone = sqlx::query("DELETE FROM oe_price_index_location_factor WHERE id = $1")
        .bind(ctx.id("factor_id")?)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(absent("Location factor not found"));
    }
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

// ── Index values ────────────────────────────────────────────────────────────

pub struct NewIndex {
    region_code: String,
    quarter: String,
    resource_group: String,
    index_value: Num,
    source: String,
}

impl Input for NewIndex {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let period = |value: &Value| value.as_str().and_then(|raw| quarter(raw).ok());
        Ok(Self {
            region_code: fields.get("region_code", stripped(1, 64))?.required()?.to_uppercase(),
            quarter: fields.get("quarter", period)?.required()?,
            resource_group: fields.get("resource_group", one_of(&GROUPS))?.required()?,
            index_value: fields.get("index_value", index_value)?.required()?,
            source: fields.get("source", stripped(0, 2000))?.or(String::new())?,
        })
    }
}

/// A second index for a group, region and quarter breaks the unique key, and Python words that.
pub async fn create_index(_: Ctx, _: Principal, new: NewIndex, mut change: Change) -> Result<Written, Stop> {
    let row: IndexValue = sqlx::query_as(concat!(
        "INSERT INTO oe_price_index_resource_index AS t (id, created_at, updated_at, region_code, quarter, \
         resource_group, index_value, source, is_sample) \
         SELECT $1, c, c, $2, $3, $4, $5::text::numeric, $6, false FROM clock_timestamp() c RETURNING ",
        index_columns!()
    ))
    .bind(new_id())
    .bind(&new.region_code)
    .bind(&new.quarter)
    .bind(&new.resource_group)
    .bind(new.index_value.to_string())
    .bind(&new.source)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub struct IndexPatch {
    index_value: Option<Num>,
    source: Option<String>,
}

impl Input for IndexPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            index_value: fields.get("index_value", index_value)?.optional(),
            source: fields.get("source", stripped(0, 2000))?.optional(),
        })
    }
}

pub async fn update_index(ctx: Ctx, _: Principal, patch: IndexPatch, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("index_id")?;
    let old: Option<(Num, String, bool)> = sqlx::query_as(
        "SELECT index_value::text, source, is_sample FROM oe_price_index_resource_index WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let (value, source, sample) = old.ok_or_else(|| absent("Index value not found"))?;
    let mut update = Update::new("oe_price_index_resource_index");
    if let Some(new) = patch.index_value
        && differs(value, new)?
    {
        update.put("index_value", new.to_string(), "::text::numeric");
    }
    if let Some(new) = &patch.source {
        update.set("source", &source, new.clone());
    }
    // A row a person has changed is no sample any more, and loses the sample's note.
    if update.changes() {
        update.set("is_sample", &sample, false);
        if patch.source.is_none() && source == SAMPLE_INDEX_NOTE {
            update.put("source", String::new(), "");
        }
    }
    update.run(id, change.db()).await?;
    let row: IndexValue =
        sqlx::query_as(concat!("SELECT ", index_columns!(), " FROM oe_price_index_resource_index t WHERE t.id = $1"))
            .bind(id)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn delete_index(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let gone = sqlx::query("DELETE FROM oe_price_index_resource_index WHERE id = $1")
        .bind(ctx.id("index_id")?)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(absent("Index value not found"));
    }
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

// ── Norms ───────────────────────────────────────────────────────────────────

pub struct NewNorm {
    work_type_code: String,
    label: String,
    nr_pct: Num,
    sp_pct: Num,
    source: String,
}

impl Input for NewNorm {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            work_type_code: fields.get("work_type_code", stripped(1, 64))?.required()?,
            label: fields.get("label", stripped(0, 255))?.or(String::new())?,
            nr_pct: fields.get("nr_pct", percent)?.required()?,
            sp_pct: fields.get("sp_pct", percent)?.required()?,
            source: fields.get("source", stripped(0, 2000))?.or(String::new())?,
        })
    }
}

/// A second norm for a type of work breaks the unique key, and Python words that.
pub async fn create_norm(_: Ctx, _: Principal, new: NewNorm, mut change: Change) -> Result<Written, Stop> {
    let row: Norm = sqlx::query_as(concat!(
        "INSERT INTO oe_price_index_overhead_norm AS t (id, created_at, updated_at, work_type_code, label, nr_pct, \
         sp_pct, source, is_sample) SELECT $1, c, c, $2, $3, $4::text::numeric, $5::text::numeric, $6, false \
         FROM clock_timestamp() c RETURNING ",
        norm_columns!()
    ))
    .bind(new_id())
    .bind(&new.work_type_code)
    .bind(&new.label)
    .bind(new.nr_pct.to_string())
    .bind(new.sp_pct.to_string())
    .bind(&new.source)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub struct NormPatch {
    label: Option<String>,
    nr_pct: Option<Num>,
    sp_pct: Option<Num>,
    source: Option<String>,
}

impl Input for NormPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            label: fields.get("label", stripped(0, 255))?.optional(),
            nr_pct: fields.get("nr_pct", percent)?.optional(),
            sp_pct: fields.get("sp_pct", percent)?.optional(),
            source: fields.get("source", stripped(0, 2000))?.optional(),
        })
    }
}

#[derive(FromRow)]
struct StoredNorm {
    label: String,
    nr_pct: Num,
    sp_pct: Num,
    source: String,
    is_sample: bool,
}

pub async fn update_norm(ctx: Ctx, _: Principal, patch: NormPatch, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("norm_id")?;
    let old: Option<StoredNorm> = sqlx::query_as(
        "SELECT label, nr_pct::text AS nr_pct, sp_pct::text AS sp_pct, source, is_sample \
         FROM oe_price_index_overhead_norm WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let old = old.ok_or_else(|| absent("Norm not found"))?;
    let mut update = Update::new("oe_price_index_overhead_norm");
    if let Some(label) = patch.label {
        update.set("label", &old.label, label);
    }
    for (column, stored, new) in [("nr_pct", old.nr_pct, patch.nr_pct), ("sp_pct", old.sp_pct, patch.sp_pct)] {
        if let Some(new) = new
            && differs(stored, new)?
        {
            update.put(column, new.to_string(), "::text::numeric");
        }
    }
    if let Some(source) = &patch.source {
        update.set("source", &old.source, source.clone());
    }
    if update.changes() {
        update.set("is_sample", &old.is_sample, false);
        if patch.source.is_none() && old.source == SAMPLE_NORM_NOTE {
            update.put("source", String::new(), "");
        }
    }
    update.run(id, change.db()).await?;
    let row: Norm =
        sqlx::query_as(concat!("SELECT ", norm_columns!(), " FROM oe_price_index_overhead_norm t WHERE t.id = $1"))
            .bind(id)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn delete_norm(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let gone = sqlx::query("DELETE FROM oe_price_index_overhead_norm WHERE id = $1")
        .bind(ctx.id("norm_id")?)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(absent("Norm not found"));
    }
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}
