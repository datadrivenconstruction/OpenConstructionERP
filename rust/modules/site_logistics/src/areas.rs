//! Writing the areas of the site and what each stage takes of them. A polygon is Python's: it measures
//! the area from it.

use std::{cmp::Ordering, collections::HashSet};

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Fields, Input, Principal, Reply, Stop, Update, Written,
    body::{id, list, one_of, stripped},
    new_id,
    num::Num,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{
    NAME,
    plan::{Flag, may},
    planned,
    registers::{audit, catalogue, code, needed, some},
    values::{bounded, same_number, start},
};

#[derive(Serialize)]
struct Changes {
    edit: Flag,
    delete: Flag,
}

#[derive(Serialize, FromRow)]
struct Area {
    id: Id,
    code: String,
    name: String,
    area_kind: String,
    geometry: Option<String>,
    frame: String,
    area_m2: Option<String>,
    area_m2_declared: Option<String>,
    #[sqlx(skip)]
    effective_m2: Option<String>,
    geo_overlay_id: Option<Id>,
    takt_location_id: Option<Id>,
    owner_party: String,
    #[sqlx(skip)]
    can: Option<Changes>,
}

impl Area {
    fn allow(&mut self) {
        self.effective_m2 = self.area_m2.clone().or_else(|| self.area_m2_declared.clone());
        self.can = Some(Changes { edit: may(true), delete: may(true) });
    }
}

/// The fields of an area. The outer `Option` says whether a field was sent, the inner one is its `null`.
pub struct AreaFields {
    code: Option<Option<String>>,
    name: Option<Option<String>>,
    area_kind: Option<Option<String>>,
    geometry: Option<Option<()>>,
    frame: Option<Option<String>>,
    area_m2_declared: Option<Option<Num>>,
    geo_overlay_id: Option<Option<()>>,
    takt_location_id: Option<Option<String>>,
    owner_party: Option<Option<String>>,
}

impl Input for AreaFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "code",
            "name",
            "area_kind",
            "geometry",
            "frame",
            "area_m2_declared",
            "geo_overlay_id",
            "takt_location_id",
            "owner_party",
        ])?;
        Ok(Self {
            code: fields.get("code", stripped(1, 40))?.sent(),
            name: fields.get("name", stripped(0, 255))?.sent(),
            area_kind: fields.get("area_kind", code)?.sent(),
            // Only a `null` of these two: a polygon and a map overlay are Python's.
            geometry: fields.get("geometry", |_| None::<()>)?.sent(),
            frame: fields.get("frame", one_of(&["local", "wgs84"]))?.sent(),
            area_m2_declared: fields.get("area_m2_declared", bounded(14, 2))?.sent(),
            geo_overlay_id: fields.get("geo_overlay_id", |_| None::<()>)?.sent(),
            takt_location_id: fields.get("takt_location_id", id)?.sent(),
            owner_party: fields.get("owner_party", stripped(0, 255))?.sent(),
        })
    }
}

async fn takt_location(ctx: &Ctx, change: &mut Change, sent: Option<&String>) -> Result<(), Stop> {
    let Some(sent) = sent else { return Ok(()) };
    let owner: Option<String> = sqlx::query_scalar(
        "SELECT m.project_id FROM oe_schedule_advanced_takt_location l \
           JOIN oe_schedule_advanced_takt_schedule k ON k.id = l.takt_schedule_id \
           JOIN oe_schedule_advanced_master_schedule m ON m.id = k.master_schedule_id WHERE l.id = $1",
    )
    .bind(sent)
    .fetch_optional(change.db())
    .await?;
    if owner.as_deref() == Some(ctx.project()?) {
        Ok(())
    } else {
        Err(planned(StatusCode::NOT_FOUND, "takt_location_not_found", ctx.language))
    }
}

async fn free_code(ctx: &Ctx, change: &mut Change, code: &str, own: &str) -> Result<(), Stop> {
    let other: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_site_logistics_area WHERE project_id = $1 AND code = $2")
            .bind(ctx.project()?)
            .bind(code)
            .fetch_optional(change.db())
            .await?;
    match other {
        Some(other) if other != own => Err(planned(StatusCode::CONFLICT, "code_taken", ctx.language)),
        _ => Ok(()),
    }
}

fn balance_changed(project: &str, area: &str) -> Events {
    Events::Send(vec![Event {
        name: "site_logistics.area_balance.changed",
        source_module: NAME,
        object: format!("logistics_area:{area}"),
        data: json!({"project_id": project, "area_id": area}),
    }])
}

pub async fn create_area(ctx: Ctx, _: Principal, fields: AreaFields, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    start(&ctx, &mut change).await?;
    if fields.geometry.is_some() || fields.geo_overlay_id.is_some() {
        return Err(Stop::Forward("Python writes a JSON null or a link it checks here"));
    }
    let body = catalogue(&ctx).await?;
    let area_kind = some(fields.area_kind.flatten())?;
    needed(&body, "area_kinds", &area_kind)?;
    let takt = fields.takt_location_id.flatten();
    takt_location(&ctx, &mut change, takt.as_ref()).await?;
    let text = |value: Option<Option<String>>, default: &str| value.map_or(Ok(default.to_owned()), some);
    let mut row = Area {
        id: Id(new_id()),
        code: fields.code.flatten().ok_or(Stop::Forward("Python says that a code is required"))?,
        name: text(fields.name, "")?,
        area_kind,
        geometry: None,
        frame: text(fields.frame, "local")?,
        area_m2: None,
        area_m2_declared: fields.area_m2_declared.flatten().map(|number| number.to_string()),
        effective_m2: None,
        geo_overlay_id: None,
        takt_location_id: takt.map(Id),
        owner_party: text(fields.owner_party, "")?,
        can: None,
    };
    free_code(&ctx, &mut change, &row.code, &row.id.0).await?;
    sqlx::query(
        "INSERT INTO oe_site_logistics_area (id, created_at, updated_at, project_id, code, name, area_kind, frame, \
         area_m2_declared, takt_location_id, owner_party) \
         VALUES ($1, clock_timestamp(), clock_timestamp(), $2, $3, $4, $5, $6, $7::text::numeric, $8, $9)",
    )
    .bind(&row.id.0)
    .bind(project)
    .bind(&row.code)
    .bind(&row.name)
    .bind(&row.area_kind)
    .bind(&row.frame)
    .bind(&row.area_m2_declared)
    .bind(row.takt_location_id.as_ref().map(|v| &v.0))
    .bind(&row.owner_party)
    .execute(change.db())
    .await?;
    row.allow();
    let metadata = Map::from_iter([("code".to_owned(), json!(row.code))]);
    let history = audit("logistics_area", &row.id.0, "area_created", metadata);
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, history, Events::Silent("a new area publishes no event")))
}

macro_rules! area {
    () => {
        "SELECT id, code, name, area_kind, geometry::text AS geometry, frame, area_m2::text AS area_m2, \
                area_m2_declared::text AS area_m2_declared, geo_overlay_id, takt_location_id, owner_party \
           FROM oe_site_logistics_area WHERE id = $1 AND project_id = $2 FOR UPDATE"
    };
}

/// The area of the path, locked until the change is done.
async fn area(ctx: &Ctx, change: &mut Change) -> Result<Area, Stop> {
    sqlx::query_as(area!())
        .bind(ctx.id("area_id")?)
        .bind(ctx.project()?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(|| planned(StatusCode::NOT_FOUND, "area_not_found", ctx.language))
}

pub async fn update_area(ctx: Ctx, _: Principal, fields: AreaFields, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let body = catalogue(&ctx).await?;
    let mut row = area(&ctx, &mut change).await?;
    if fields.geometry.is_some() || fields.geo_overlay_id.is_some() {
        return Err(Stop::Forward("Python writes a JSON null or a link it checks here"));
    }
    if row.geometry.as_deref().is_some_and(|geometry| geometry != "null") {
        return Err(Stop::Forward("Python measures the polygon of the area"));
    }
    row.geometry = None;
    if let Some(kind) = &fields.area_kind {
        needed(&body, "area_kinds", some(kind.as_deref())?)?;
    }
    takt_location(&ctx, &mut change, fields.takt_location_id.as_ref().and_then(Option::as_ref)).await?;
    let id = row.id.0.clone();
    if let Some(code) = &fields.code {
        let code = code.as_deref().ok_or(Stop::Forward("Python says that a code is required"))?;
        free_code(&ctx, &mut change, code, &id).await?;
    }
    let mut update = Update::new("oe_site_logistics_area");
    let mut changed = Map::new();
    for (column, value, held) in [
        ("code", fields.code, &mut row.code),
        ("name", fields.name, &mut row.name),
        ("area_kind", fields.area_kind, &mut row.area_kind),
        ("frame", fields.frame, &mut row.frame),
        ("owner_party", fields.owner_party, &mut row.owner_party),
    ] {
        if let Some(value) = value {
            let value = some(value)?;
            changed.insert(column.to_owned(), json!(value));
            update.set(column, held, value.clone());
            *held = value;
        }
    }
    if let Some(value) = fields.area_m2_declared {
        let value = value.map(|number| number.to_string());
        changed.insert("area_m2_declared".to_owned(), json!(value));
        if !same_number(row.area_m2_declared.as_deref(), value.as_deref())? {
            update.put("area_m2_declared", value.clone(), "::text::numeric");
        }
        row.area_m2_declared = value;
    }
    if let Some(value) = fields.takt_location_id {
        changed.insert("takt_location_id".to_owned(), json!(value));
        if value.as_ref() != row.takt_location_id.as_ref().map(|link| &link.0) {
            update.put("takt_location_id", value.clone(), "");
        }
        row.takt_location_id = value.map(Id);
    }
    // Without a polygon the measured area is empty.
    if row.area_m2.take().is_some() {
        update.put("area_m2", None::<String>, "::text::numeric");
    }
    row.allow();
    if let Some(effective) = row.effective_m2.clone() {
        let over: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_site_logistics_area_allocation \
              WHERE project_id = $1 AND site_area_id = $2 AND allocated_m2 > $3::text::numeric)",
        )
        .bind(project)
        .bind(&id)
        .bind(effective)
        .fetch_one(change.db())
        .await?;
        if over {
            return Err(Stop::Forward("Python says that an allocation exceeds the area"));
        }
    }
    update.run(&id, change.db()).await?;
    let history = audit("logistics_area", &id, "area_updated", changed);
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, history, balance_changed(project, &id)))
}

struct Share {
    stage_id: String,
    area_kind: Option<String>,
    allocated_m2: Option<Num>,
    use_note: String,
}

/// One item of the list. A `null` counts as not sent (`exclude_none`).
fn share(value: &Value) -> Option<Share> {
    let fields = Fields::of(value)?;
    fields.only_known(&["stage_id", "area_kind", "allocated_m2", "use_note"]).ok()?;
    Some(Share {
        stage_id: fields.get("stage_id", id).ok()?.required().ok()?,
        area_kind: fields.get("area_kind", code).ok()?.optional(),
        allocated_m2: fields.get("allocated_m2", bounded(14, 2)).ok()?.optional(),
        use_note: fields.get("use_note", stripped(0, 2000)).ok()?.optional().unwrap_or_default(),
    })
}

pub struct Shares(Vec<Share>);

impl Input for Shares {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["items"])?;
        let items = fields.get("items", list(0, 100, share))?.sent();
        Ok(Self(items.map_or(Ok(Vec::new()), some)?))
    }
}

#[derive(Serialize)]
struct Allocation {
    id: Id,
    site_area_id: Id,
    stage_id: Id,
    area_kind: String,
    allocated_m2: String,
    use_note: String,
}

pub async fn put_allocations(ctx: Ctx, _: Principal, shares: Shares, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let body = catalogue(&ctx).await?;
    let mut row = area(&ctx, &mut change).await?;
    row.allow();
    let area = row.id.0.clone();
    let size = row.effective_m2.as_deref().map(Num::read).transpose()?.flatten();
    let mut seen = HashSet::new();
    let mut items = Vec::new();
    for item in shares.0 {
        let found: Option<i32> =
            sqlx::query_scalar("SELECT 1 FROM oe_site_logistics_stage WHERE id = $1 AND project_id = $2")
                .bind(&item.stage_id)
                .bind(project)
                .fetch_optional(change.db())
                .await?;
        if found.is_none() {
            return Err(planned(StatusCode::NOT_FOUND, "stage_not_found", ctx.language));
        }
        if !seen.insert(item.stage_id.clone()) {
            return Err(planned(StatusCode::UNPROCESSABLE_ENTITY, "duplicate_stage", ctx.language));
        }
        let area_kind = item.area_kind.filter(|kind| !kind.is_empty()).unwrap_or_else(|| row.area_kind.clone());
        needed(&body, "area_kinds", &area_kind)?;
        let allocated = item.allocated_m2.unwrap_or_else(|| size.filter(|size| !size.is_zero()).unwrap_or(Num::ZERO));
        if let Some(size) = size
            && allocated.compare(size)? == Ordering::Greater
        {
            return Err(Stop::Forward("Python says that the allocation exceeds the area"));
        }
        items.push(Allocation {
            id: Id(new_id()),
            site_area_id: Id(area.clone()),
            stage_id: Id(item.stage_id),
            area_kind,
            allocated_m2: allocated.to_string(),
            use_note: item.use_note,
        });
    }
    sqlx::query("DELETE FROM oe_site_logistics_area_allocation WHERE project_id = $1 AND site_area_id = $2")
        .bind(project)
        .bind(&area)
        .execute(change.db())
        .await?;
    for item in &items {
        sqlx::query(
            "INSERT INTO oe_site_logistics_area_allocation (id, created_at, updated_at, project_id, site_area_id, \
             stage_id, area_kind, allocated_m2, use_note) \
             VALUES ($1, clock_timestamp(), clock_timestamp(), $2, $3, $4, $5, $6::text::numeric, $7)",
        )
        .bind(&item.id.0)
        .bind(project)
        .bind(&area)
        .bind(&item.stage_id.0)
        .bind(&item.area_kind)
        .bind(&item.allocated_m2)
        .bind(&item.use_note)
        .execute(change.db())
        .await?;
    }
    #[derive(Serialize)]
    struct Page {
        items: Vec<Allocation>,
        total: usize,
        offset: usize,
        limit: usize,
    }
    let total = items.len();
    let metadata = Map::from_iter([("count".to_owned(), json!(total))]);
    let history = audit("logistics_area", &area, "allocations_set", metadata);
    let reply = Reply::json(&Page { items, total, offset: 0, limit: total })?;
    Ok(change.done(reply, history, balance_changed(project, &area)))
}
