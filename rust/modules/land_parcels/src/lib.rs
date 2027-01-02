//! Land parcels: the parties, the rights they hold, the tolerances of a project and removals.

mod calc;
mod geometry;
mod points;
mod points_register;
mod profiles;
mod read;
mod rules;
mod send;
mod write;
mod zones;

use http::Method;
use oe_core::{Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop, ask, stored::Id};
use serde::Serialize;
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("survey.read"), rule: Rule::Shared };
    let writing = Access::Project { permission: Some("survey.write"), rule: Rule::Shared };
    let by_record =
        Access::NoProject { permission: Some("survey.write"), reason: "the handler checks the project of the record" };
    let of_record =
        Access::NoProject { permission: Some("survey.read"), reason: "the handler checks the project of the record" };
    Module::new("land_parcels")
        .write_body(
            "create_party",
            Method::POST,
            "/api/v1/land-parcels/projects/{project_id}/parties",
            writing,
            State::On,
            write::create_party,
        )
        .write_body(
            "update_party",
            Method::PATCH,
            "/api/v1/land-parcels/parties/{party_id}",
            by_record,
            State::On,
            write::update_party,
        )
        .write(
            "delete_party",
            Method::DELETE,
            "/api/v1/land-parcels/parties/{party_id}",
            by_record,
            State::On,
            write::delete_party,
        )
        .write(
            "delete_right",
            Method::DELETE,
            "/api/v1/land-parcels/rights/{right_id}",
            by_record,
            State::On,
            write::delete_right,
        )
        .write(
            "delete_parcel",
            Method::DELETE,
            "/api/v1/land-parcels/parcels/{parcel_id}",
            by_record,
            State::On,
            write::delete_parcel,
        )
        .write(
            "delete_zone",
            Method::DELETE,
            "/api/v1/land-parcels/work-zones/{zone_id}",
            by_record,
            State::On,
            write::delete_zone,
        )
        .write_body(
            "add_right",
            Method::POST,
            "/api/v1/land-parcels/parcels/{parcel_id}/rights",
            by_record,
            State::On,
            write::add_right,
        )
        .write_body(
            "put_settings",
            Method::PUT,
            "/api/v1/land-parcels/projects/{project_id}/settings",
            writing,
            State::On,
            write::put_settings,
        )
        .get("list_parties", "/api/v1/land-parcels/projects/{project_id}/parties", of_project, State::On, list_parties)
        .reading(|ctx| page(ctx).map(drop))
        .get("list_rights", "/api/v1/land-parcels/projects/{project_id}/rights", of_project, State::On, list_rights)
        .reading(|ctx| page(ctx).map(drop))
        .get("get_settings", "/api/v1/land-parcels/projects/{project_id}/settings", of_project, State::On, get_settings)
        .get("list_zones", "/api/v1/land-parcels/projects/{project_id}/work-zones", of_project, State::On, list_zones)
        .reading(|ctx| page(ctx).map(drop))
        .get(
            "get_profile",
            "/api/v1/land-parcels/projects/{project_id}/profile",
            of_project,
            State::On,
            read::get_profile,
        )
        .get(
            "list_parcels",
            "/api/v1/land-parcels/projects/{project_id}/parcels",
            of_project,
            State::On,
            read::list_parcels,
        )
        .reading(|ctx| read::listing(ctx).map(drop))
        .get("summary", "/api/v1/land-parcels/projects/{project_id}/summary", of_project, State::On, read::summary)
        .write(
            "validate",
            Method::POST,
            "/api/v1/land-parcels/projects/{project_id}/validate",
            of_project,
            State::On,
            write::validate,
        )
        .get("get_parcel", "/api/v1/land-parcels/parcels/{parcel_id}", of_record, State::On, read::get_parcel)
        .get("get_zone", "/api/v1/land-parcels/work-zones/{zone_id}", of_record, State::On, zones::get)
        .write_body(
            "put_zone",
            Method::PUT,
            "/api/v1/land-parcels/work-zones/{zone_id}",
            by_record,
            State::On,
            zones::put,
        )
        .write_body(
            "create_zone",
            Method::POST,
            "/api/v1/land-parcels/projects/{project_id}/work-zones",
            writing,
            State::On,
            zones::create,
        )
        .get(
            "plan_grid",
            "/api/v1/land-parcels/projects/{project_id}/plan-grid",
            of_project,
            State::On,
            zones::plan_grid,
        )
        .get(
            "boundary_points",
            "/api/v1/land-parcels/projects/{project_id}/boundary-points",
            of_project,
            State::On,
            points_register::boundary_points,
        )
        .get("get_corners", "/api/v1/land-parcels/parcels/{parcel_id}/corners", of_record, State::On, calc::corners)
        .write_body(
            "patch_corner",
            Method::PATCH,
            "/api/v1/land-parcels/parcels/{parcel_id}/corners/{seq}",
            by_record,
            State::On,
            calc::patch,
        )
        .write_body(
            "send_to_boq",
            Method::POST,
            "/api/v1/land-parcels/parcels/{parcel_id}/send-to-boq",
            by_record,
            State::On,
            send::send,
        )
        .write_body(
            "check_setback",
            Method::POST,
            "/api/v1/land-parcels/parcels/{parcel_id}/setback",
            of_record,
            State::On,
            calc::setback,
        )
        .write_body(
            "create_parcel",
            Method::POST,
            "/api/v1/land-parcels/projects/{project_id}/parcels",
            writing,
            State::On,
            points::create,
        )
        .write_body(
            "update_parcel",
            Method::PATCH,
            "/api/v1/land-parcels/parcels/{parcel_id}",
            by_record,
            State::On,
            points::update,
        )
        .write_body(
            "put_points",
            Method::PUT,
            "/api/v1/land-parcels/parcels/{parcel_id}/points",
            by_record,
            State::On,
            points::put,
        )
}

fn page(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    let offset = ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    Ok((offset, ask::whole(ctx, "limit", 1, 5000)?.unwrap_or(1000)))
}

#[derive(Debug, Serialize, FromRow)]
struct Party {
    name: String,
    kind: String,
    reference: String,
    note: String,
    id: Id,
}

#[derive(Debug, Serialize, FromRow)]
pub(crate) struct Right {
    party_id: Option<Id>,
    kind: String,
    share: String,
    description: String,
    registry_ref: String,
    valid_from: Option<String>,
    valid_to: Option<String>,
    id: Id,
    parcel_id: Id,
    party_name: String,
}

#[derive(Debug, Serialize)]
struct Paged<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn list_parties(ctx: Ctx, _user: Principal) -> Outcome {
    let (offset, limit) = page(&ctx)?;
    let project = ctx.project()?;
    let items: Vec<Party> = sqlx::query_as(
        "SELECT t.name, t.kind, t.reference, t.note, t.id FROM oe_land_party t \
         WHERE t.project_id = $1 ORDER BY t.name, t.id LIMIT $2 OFFSET $3",
    )
    .bind(project)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_land_party WHERE project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;
    Reply::json(&Paged { items, total, offset, limit })
}

/// A right names its party only when the party belongs to the same project.
async fn list_rights(ctx: Ctx, _user: Principal) -> Outcome {
    let (offset, limit) = page(&ctx)?;
    let project = ctx.project()?;
    let items: Vec<Right> = sqlx::query_as(
        "SELECT t.party_id, t.kind, t.share, t.description, t.registry_ref, t.valid_from::text AS valid_from, \
         t.valid_to::text AS valid_to, t.id, t.parcel_id, COALESCE(p.name, '') AS party_name \
         FROM oe_land_right t \
         LEFT JOIN oe_land_party p ON p.id = t.party_id AND p.project_id = t.project_id \
         WHERE t.project_id = $1 ORDER BY t.created_at, t.id LIMIT $2 OFFSET $3",
    )
    .bind(project)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_land_right WHERE project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;
    Reply::json(&Paged { items, total, offset, limit })
}

/// Both are written without the zeros that end them.
#[derive(Debug, Serialize)]
struct Tolerances {
    area_tolerance_pct: String,
    gap_tolerance_m: String,
}

async fn tolerances<'e>(db: impl sqlx::PgExecutor<'e>, project: &str) -> Result<Tolerances, Stop> {
    let row: Option<(Money, Money)> =
        sqlx::query_as("SELECT area_tolerance_pct, gap_tolerance_m FROM oe_land_parcel_settings WHERE project_id = $1")
            .bind(project)
            .fetch_optional(db)
            .await?;
    let (area, gap) = match row {
        Some((area, gap)) => (area.0.normalize().to_string(), gap.0.normalize().to_string()),
        None => ("1".to_owned(), "0.05".to_owned()),
    };
    Ok(Tolerances { area_tolerance_pct: area, gap_tolerance_m: gap })
}

async fn get_settings(ctx: Ctx, _user: Principal) -> Outcome {
    Reply::json(&tolerances(&ctx.pool, ctx.project()?).await?)
}

#[derive(Debug, Serialize)]
struct Zone {
    id: Id,
    name: String,
    epsg: Option<i32>,
    source_filename: String,
    vertex_count: usize,
}

/// The corners of a ring, without a closing one that repeats the first.
fn corners(ring: &str) -> Result<usize, Stop> {
    let unreadable = || Stop::Forward("a ring that Python reads");
    let points: Vec<Vec<f64>> = serde_json::from_str(ring).map_err(|_| unreadable())?;
    let (Some(first), Some(last)) = (points.first(), points.last()) else { return Ok(0) };
    let (&[a, b, ..], &[c, d, ..]) = (first.as_slice(), last.as_slice()) else { return Err(unreadable()) };
    let closed = points.len() > 1 && (a - c).abs() <= 1e-4 && (b - d).abs() <= 1e-4;
    Ok(points.len() - usize::from(closed))
}

async fn list_zones(ctx: Ctx, _user: Principal) -> Outcome {
    let (offset, limit) = page(&ctx)?;
    let rows: Vec<(String, String, Option<i32>, String, String)> = sqlx::query_as(
        "SELECT t.id, t.name, t.epsg, t.source_filename, t.ring::text FROM oe_land_work_zone t \
         WHERE t.project_id = $1 ORDER BY t.created_at",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await?;
    let total = i64::try_from(rows.len()).map_err(|_| Stop::Forward("too many rows"))?;
    let mut items = Vec::new();
    for (id, name, epsg, source_filename, ring) in rows
        .into_iter()
        .skip(usize::try_from(offset).unwrap_or(usize::MAX))
        .take(usize::try_from(limit).unwrap_or(usize::MAX))
    {
        items.push(Zone { id: Id(id), name, epsg, source_filename, vertex_count: corners(&ring)? });
    }
    Reply::json(&Paged { items, total, offset, limit })
}
