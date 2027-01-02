//! Work zones on the plan: one zone with the parcels it touches, making and moving it, and the
//! parcels and zones in grid metres for the plan editor.

use oe_core::{
    Change, Ctx, Fields, Input, Outcome, Principal, Reply, Rule, Stop, Update, Written, ask,
    body::{list, text},
    json::dumps,
    markets, new_id, plan_edit, projects,
    stored::{Id, failed},
    text::py_strip,
    write::{Activity, Events, History},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::{PgConnection, PgExecutor};

use crate::{geometry, geometry::Pt, read, write};

const MISSING: Stop = Stop::Forward("Python words this refusal");
/// `validators.MIN_OVERLAP_M2`.
const MIN_OVERLAP_M2: f64 = 0.01;

#[derive(Serialize)]
struct Touched {
    parcel_id: String,
    parcel_ref: String,
    status: String,
    overlap_m2: f64,
    blocking: bool,
}

#[derive(Serialize)]
struct Detail {
    id: Id,
    name: String,
    epsg: Option<i32>,
    source_filename: String,
    vertex_count: usize,
    ring: Vec<Pt>,
    touched: Vec<Touched>,
    findings: Vec<read::Told>,
}

#[derive(sqlx::FromRow)]
struct Zone {
    id: Id,
    project_id: Id,
    name: String,
    epsg: Option<i32>,
    source_filename: String,
    ring: String,
}

/// `round(value, places)` of a float.
fn rounded(value: f64, places: usize) -> Result<f64, Stop> {
    format!("{value:.places$}").parse().map_err(|_| Stop::Forward("a number that cannot be rounded"))
}

/// The zone in the path, checked against the projects of the caller.
async fn zone(ctx: &Ctx, db: impl PgExecutor<'_>, user: &Principal) -> Result<Zone, Stop> {
    let found: Option<Zone> = sqlx::query_as(
        "SELECT id, project_id, name, epsg, source_filename, ring::text AS ring FROM oe_land_work_zone WHERE id = $1",
    )
    .bind(ctx.id("zone_id")?)
    .fetch_optional(db)
    .await
    .map_err(failed)?;
    let zone = found.ok_or(MISSING)?;
    projects::check(&ctx.pool, &zone.project_id.0, user, Rule::Shared).await.map_err(|_| MISSING)?;
    Ok(zone)
}

/// `zone_detail`: the parcels the ring enters and what PAR-003 says about them.
async fn detail(
    ctx: &Ctx,
    db: &mut PgConnection,
    markets: &[String],
    zone: Zone,
    language: &str,
) -> Result<Detail, Stop> {
    let register = read::register(ctx, db, markets, &zone.project_id.0).await?;
    let ring = read::ring(&zone.ring)?;
    let mut touched = Vec::new();
    for parcel in register.parcels.iter().filter(|p| !p.superseded) {
        let points = register.points(&parcel.id.0);
        if points.len() < 3 {
            continue;
        }
        let at: Vec<Pt> = points.iter().map(|pt| Ok((pt.e.float()?, pt.n.float()?))).collect::<Result<_, Stop>>()?;
        let area = geometry::intersection_area(&ring, &at);
        if area >= MIN_OVERLAP_M2 {
            touched.push(Touched {
                parcel_id: parcel.id.0.clone(),
                parcel_ref: parcel.parcel_ref.clone(),
                status: parcel.status.clone(),
                overlap_m2: rounded(area, 2)?,
                blocking: parcel.status != "acquired",
            });
        }
    }
    let findings = register
        .report(ctx, language)?
        .into_findings()
        .into_iter()
        .filter(|f| f.is("PAR-003") && touched.iter().any(|t| t.blocking && f.element() == t.parcel_id))
        .collect();
    Ok(Detail {
        id: zone.id,
        name: zone.name,
        epsg: zone.epsg,
        source_filename: zone.source_filename,
        vertex_count: geometry::open_ring(&ring).len(),
        ring,
        touched,
        findings,
    })
}

pub(crate) async fn get(ctx: Ctx, user: Principal) -> Outcome {
    let language = read::locale(&ctx)?;
    let zone = zone(&ctx, &ctx.pool, &user).await?;
    let markets = markets::active(&ctx, &user).await?;
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&detail(&ctx, &mut db, &markets, zone, language).await?)
}

#[derive(Serialize)]
struct Corner<'a> {
    label: &'a str,
    e: f64,
    n: f64,
    mark: &'a str,
}

#[derive(Serialize)]
struct GridZone {
    id: String,
    name: String,
    ring: Vec<Pt>,
}

#[derive(Serialize)]
struct Grid<'a> {
    epsg: Option<i32>,
    id_pattern: &'a str,
    gap_tolerance_m: String,
    parcels: Vec<read::PlanRow>,
    zones: Vec<GridZone>,
}

/// `plan_grid`.
pub(crate) async fn plan_grid(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let markets = markets::active(&ctx, &user).await?;
    let mut db = ctx.pool.acquire().await?;
    let register = read::register(&ctx, &mut db, &markets, project).await?;
    let epsg: Option<Option<i32>> =
        sqlx::query_scalar("SELECT horizontal_epsg FROM oe_survey_project_crs WHERE project_id = $1")
            .bind(project)
            .fetch_optional(&mut *db)
            .await
            .map_err(failed)?;
    let zones: Vec<(Id, String, String)> =
        sqlx::query_as("SELECT id, name, ring::text FROM oe_land_work_zone WHERE project_id = $1 ORDER BY created_at")
            .bind(project)
            .fetch_all(&mut *db)
            .await
            .map_err(failed)?;
    let mut shown = Vec::new();
    for (id, name, ring) in zones {
        shown.push(GridZone { id: id.0, name, ring: read::ring(&ring)? });
    }
    let mut parcels = Vec::new();
    for parcel in register.parcels.iter().filter(|p| !p.superseded) {
        let corners: Vec<Corner> = register
            .points(&parcel.id.0)
            .iter()
            .map(|pt| Ok(Corner { label: &pt.label, e: pt.e.float()?, n: pt.n.float()?, mark: &pt.mark }))
            .collect::<Result<_, Stop>>()?;
        let row = register.plan_row(parcel)?;
        let points = serde_json::to_value(corners).map_err(|_| MISSING)?;
        parcels.push(row.with_points(points));
    }
    Reply::json(&Grid {
        epsg: epsg.flatten(),
        id_pattern: &register.profile.id_pattern,
        gap_tolerance_m: register.gap_tolerance(),
        parcels,
        zones: shown,
    })
}

/// `WorkZoneIn`.
pub(crate) struct Body {
    name: String,
    ring: Vec<Pt>,
}

fn pair(value: &Value) -> Option<Pt> {
    match value.as_array()?.as_slice() {
        [e, n] => {
            let grid = |v: &Value| v.as_f64().filter(|number| number.abs() < 1e12);
            Some((grid(e)?, grid(n)?))
        }
        _ => None,
    }
}

impl Input for Body {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", text(1, 255))?.required()?,
            ring: fields.get("ring", list(3, 5000, pair))?.required()?,
        })
    }
}

/// `_ring_of`: without a closing corner, to a tenth of a millimetre.
fn ring_of(raw: &[Pt]) -> Result<Vec<Pt>, Stop> {
    let ring = geometry::open_ring(raw)
        .iter()
        .map(|&(e, n)| Ok((rounded(e, 4)?, rounded(n, 4)?)))
        .collect::<Result<Vec<_>, Stop>>()?;
    if ring.len() < 3 {
        return Err(MISSING);
    }
    Ok(ring)
}

async fn answer(
    ctx: &Ctx,
    user: &Principal,
    mut change: Change,
    id: &str,
    language: &str,
    rows: Vec<Activity>,
    created: bool,
) -> Result<Written, Stop> {
    let found: Zone = sqlx::query_as(
        "SELECT id, project_id, name, epsg, source_filename, ring::text AS ring FROM oe_land_work_zone WHERE id = $1",
    )
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&detail(ctx, change.db(), &markets::active(ctx, user).await?, found, language).await?)?;
    let reply = if created { reply.created() } else { reply };
    Ok(change.done(reply, History::Rows(rows), Events::Silent("Python publishes no event")))
}

pub(crate) async fn create(ctx: Ctx, user: Principal, new: Body, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let language = read::locale(&ctx)?.to_owned();
    let found: Option<(Option<i32>, bool)> =
        sqlx::query_as("SELECT horizontal_epsg, is_local_grid FROM oe_survey_project_crs WHERE project_id = $1")
            .bind(&project)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let (epsg, local) = found.unwrap_or((None, false));
    if epsg.is_none() && !local {
        return Err(MISSING);
    }
    let ring = ring_of(&new.ring)?;
    let name = py_strip(&new.name).to_owned();
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_land_work_zone (id, project_id, name, ring, epsg, source_filename, created_at, updated_at) \
         SELECT $1, $2, $3, $4::text::json, $5, '', t, t FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&project)
    .bind(&name)
    .bind(dumps(&json!(ring)))
    .bind(epsg)
    .execute(change.db())
    .await?;
    let details = json!({ "name": name, "vertices": ring.len() });
    let first = write::audited(&mut change, &user, "create", "land_work_zone", &id, details).await?;
    let edit = plan_edit::Edit {
        project: &project,
        kind: "work_zone",
        logged_as: "survey_work_zone",
        entity_id: &id,
        op: "create",
        action: "plan_create",
        before: Value::Null,
        after: json!({ "name": name, "ring": ring }),
    };
    let second = plan_edit::record(&mut change, &user, edit, None).await?;
    answer(&ctx, &user, change, &id, &language, vec![first, second], true).await
}

pub(crate) async fn put(ctx: Ctx, user: Principal, new: Body, mut change: Change) -> Result<Written, Stop> {
    let language = read::locale(&ctx)?.to_owned();
    let base_rev = ask::whole(&ctx, "base_rev", 0, i64::MAX)?;
    let id = ctx.id("zone_id")?.to_owned();
    sqlx::query("SELECT id FROM oe_land_work_zone WHERE id = $1 FOR UPDATE").bind(&id).execute(change.db()).await?;
    let found = zone(&ctx, change.db(), &user).await?;
    let project = found.project_id.0.clone();
    let ring = ring_of(&new.ring)?;
    let name = py_strip(&new.name).to_owned();
    let stored: Value = serde_json::from_str(&found.ring).map_err(|_| MISSING)?;
    let before = json!({ "name": found.name, "ring": stored });
    let after = json!({ "name": name, "ring": ring });
    let mut update = Update::new("oe_land_work_zone");
    update.set("name", &found.name, name.clone());
    if read::ring(&found.ring)? != ring {
        update.put("ring", Some(dumps(&json!(ring))), "::text::json");
    }
    update.run(&id, change.db()).await?;
    let details = json!({ "old": before, "new": after });
    let first = write::audited(&mut change, &user, "update", "land_work_zone", &id, details).await?;
    let edit = plan_edit::Edit {
        project: &project,
        kind: "work_zone",
        logged_as: "survey_work_zone",
        entity_id: &id,
        op: "update",
        action: "plan_update",
        before,
        after,
    };
    let second = plan_edit::record(&mut change, &user, edit, base_rev).await?;
    answer(&ctx, &user, change, &id, &language, vec![first, second], false).await
}
