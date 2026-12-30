//! The map of one project: what the viewer opens with, the legend counts and the pins that other
//! registers put on it.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, ask, moment, stored, stored::Id, stored::failed};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::{FromRow, Postgres, QueryBuilder, postgres::PgRow};

use super::{
    ANCHORS, Anchor, IMAGERY, Imagery, JOBS, Job, OVERLAYS, Overlay, TERRAIN, TILESETS, Terrain, Tileset, VIEWPOINTS,
    Viewpoint, may_see, of_project,
};

/// The project in the path, once the user may see it.
async fn mapped<'a>(ctx: &'a Ctx, user: &Principal) -> Result<&'a str, Stop> {
    let project = ctx.id("project_id")?;
    may_see(ctx, user, project).await?;
    Ok(project)
}

async fn rows<T>(ctx: &Ctx, select: &str, project: &str, tail: &str) -> Result<Vec<T>, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    let mut query: QueryBuilder<Postgres> = of_project(select, project);
    query.push(tail);
    query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)
}

/// What the project's address says about where it is.
#[derive(Debug, PartialEq, Eq)]
enum Address {
    Nowhere,
    Point,
}

/// `Decimal(str(value))` within the bounds, or `None` where Python keeps no point.
fn coordinate(value: Option<&Value>, bound: f64) -> Result<Option<f64>, Stop> {
    let number = match value {
        Some(Value::Number(number)) => number.as_f64(),
        Some(Value::String(text)) => {
            let text = text.trim();
            // Python's Decimal knows more spellings than these, and compares more digits.
            let plain = (1..=20).contains(&text.len()) && text.bytes().all(|b| b"0123456789+-.".contains(&b));
            match text.parse::<f64>() {
                Ok(number) if plain => Some(number),
                _ => return Err(Stop::Forward("a coordinate in another spelling")),
            }
        }
        _ => None,
    };
    Ok(number.filter(|number| (-bound..=bound).contains(number)))
}

fn address(text: Option<&str>) -> Result<Address, Stop> {
    let Some(text) = text else { return Ok(Address::Nowhere) };
    let stored: Value = serde_json::from_str(text).map_err(|_| Stop::Forward("an address Rust cannot read"))?;
    let lng = stored.get("lng").filter(|value| !value.is_null()).or_else(|| stored.get("lon"));
    let lat = coordinate(stored.get("lat"), 90.0)?;
    let lon = coordinate(lng, 180.0)?;
    Ok(if lat.is_some() && lon.is_some() { Address::Point } else { Address::Nowhere })
}

/// Whether the project has an anchor, and whether that anchor is more than the placeholder at 0/0.
async fn anchored(ctx: &Ctx, project: &str) -> Result<bool, Stop> {
    let real: Option<bool> =
        sqlx::query_scalar("SELECT NOT (lat = 0 AND lon = 0) FROM oe_geo_hub_anchor WHERE project_id = $1 LIMIT 1")
            .bind(project)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    Ok(real == Some(true))
}

async fn derived(ctx: &Ctx, project: &str) -> Result<bool, Stop> {
    let stored: Option<Option<String>> =
        sqlx::query_scalar("SELECT address::text FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    Ok(address(stored.flatten().as_deref())? == Address::Point)
}

#[derive(Serialize)]
struct Config<'a> {
    project_id: &'a str,
    anchor: Option<Anchor>,
    imagery_layers: Vec<Imagery>,
    terrain_source: Option<Terrain>,
    tilesets: Vec<Tileset>,
    overlays: Vec<Overlay>,
    viewpoints: Vec<Viewpoint>,
    active_jobs: Vec<Job>,
}

pub async fn config(ctx: Ctx, user: Principal) -> Outcome {
    if ask::id(&ctx, "development_id")?.is_some() {
        return Err(Stop::Forward("the map of one development"));
    }
    let project = mapped(&ctx, &user).await?;
    // An anchor made up from the address carries the moment of the answer.
    if !anchored(&ctx, project).await? && derived(&ctx, project).await? {
        return Err(Stop::Forward("an anchor Python derives from the address"));
    }
    let anchor = rows::<Anchor>(&ctx, ANCHORS, project, " LIMIT 1").await?.pop();
    let terrain: Option<Terrain> =
        sqlx::query_as(sqlx::AssertSqlSafe(format!("{TERRAIN}WHERE t.is_default ORDER BY t.created_at LIMIT 1")))
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    Reply::json(&Config {
        project_id: project,
        anchor,
        imagery_layers: rows(&ctx, IMAGERY, project, " ORDER BY t.default_for_project DESC, t.created_at LIMIT 100")
            .await?,
        terrain_source: terrain,
        tilesets: rows(&ctx, TILESETS, project, " ORDER BY t.created_at DESC LIMIT 50").await?,
        overlays: rows(&ctx, OVERLAYS, project, " ORDER BY t.created_at LIMIT 200").await?,
        viewpoints: rows(&ctx, VIEWPOINTS, project, " ORDER BY t.created_at LIMIT 100").await?,
        active_jobs: rows(&ctx, JOBS, project, " AND t.state IN ('queued', 'running') ORDER BY t.created_at DESC")
            .await?,
    })
}

#[derive(Serialize)]
struct Layer {
    total: i64,
    breakdown: Map<String, Value>,
}

/// The values of one column, counted in the order in which Python meets them.
async fn tally(ctx: &Ctx, sql: &'static str, project: &str) -> Result<Layer, Stop> {
    let values: Vec<String> = sqlx::query_scalar(sql).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let total = i64::try_from(values.len()).unwrap_or(i64::MAX);
    let mut breakdown = Map::new();
    for value in values {
        let counted = breakdown.get(&value).and_then(Value::as_i64).unwrap_or(0);
        breakdown.insert(value, Value::from(counted + 1));
    }
    Ok(Layer { total, breakdown })
}

/// Counts per value of the pins of one register. A later group of the same name replaces the
/// earlier one, as Python's dictionary does, and the total counts what is left.
async fn grouped(ctx: &Ctx, sql: &'static str, project: &str) -> Result<Layer, Stop> {
    let groups: Vec<(Option<String>, i64)> =
        sqlx::query_as(sql).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut breakdown = Map::new();
    for (value, count) in groups {
        let name = value.filter(|value| !value.is_empty()).unwrap_or_else(|| "unknown".to_owned());
        breakdown.insert(name, Value::from(count));
    }
    let total = breakdown.values().filter_map(Value::as_i64).sum();
    Ok(Layer { total, breakdown })
}

async fn count(ctx: &Ctx, sql: &'static str, project: &str) -> Result<i64, Stop> {
    sqlx::query_scalar(sql).bind(project).fetch_one(&ctx.pool).await.map_err(failed)
}

#[derive(Serialize)]
struct Summary<'a> {
    project_id: &'a str,
    has_anchor: bool,
    anchor_is_derived: bool,
    tilesets: Layer,
    overlays: Layer,
    raster_overlays: Layer,
    viewpoints: Layer,
    hse_pins: Layer,
    punchlist_pins: Layer,
    diary_pins: Layer,
    active_jobs: i64,
    total_features: i64,
}

fn plainly(total: i64) -> Layer {
    Layer { total, breakdown: Map::new() }
}

pub async fn summary(ctx: Ctx, user: Principal) -> Outcome {
    let project = mapped(&ctx, &user).await?;
    let real = anchored(&ctx, project).await?;
    let made_up = !real && derived(&ctx, project).await?;
    let tilesets = tally(
        &ctx,
        "SELECT status FROM oe_geo_hub_tileset WHERE project_id = $1 ORDER BY created_at DESC LIMIT 500",
        project,
    )
    .await?;
    let overlays = tally(
        &ctx,
        "SELECT kind FROM oe_geo_hub_overlay WHERE project_id = $1 ORDER BY created_at LIMIT 1000",
        project,
    )
    .await?;
    let rasters = tally(
        &ctx,
        "SELECT source_kind FROM oe_geo_hub_raster_overlay WHERE project_id = $1 AND deleted_at IS NULL \
         ORDER BY z_order, created_at LIMIT 200",
        project,
    )
    .await?;
    let viewpoints = count(
        &ctx,
        "SELECT count(*) FROM (SELECT 1 FROM oe_geo_hub_viewpoint WHERE project_id = $1 LIMIT 100) v",
        project,
    )
    .await?;
    let jobs = count(
        &ctx,
        "SELECT count(*) FROM oe_geo_hub_tile_job WHERE project_id = $1 AND state IN ('queued', 'running')",
        project,
    )
    .await?;
    let hse = grouped(
        &ctx,
        "SELECT severity, count(*) FROM oe_safety_incident \
         WHERE project_id = $1 AND geo_lat IS NOT NULL AND geo_lon IS NOT NULL GROUP BY severity",
        project,
    )
    .await?;
    let punch = grouped(
        &ctx,
        "SELECT priority, count(*) FROM oe_punchlist_item \
         WHERE project_id = $1 AND geo_lat IS NOT NULL AND geo_lon IS NOT NULL GROUP BY priority",
        project,
    )
    .await?;
    let photos = count(
        &ctx,
        "SELECT count(*) FROM oe_daily_diary_photo \
         WHERE project_id = $1 AND lat IS NOT NULL AND lng IS NOT NULL AND is_archived IS FALSE",
        project,
    )
    .await?;
    let total_features =
        tilesets.total + overlays.total + rasters.total + viewpoints + hse.total + punch.total + photos;
    Reply::json(&Summary {
        project_id: project,
        has_anchor: real || made_up,
        anchor_is_derived: made_up,
        tilesets,
        overlays,
        raster_overlays: rasters,
        viewpoints: plainly(viewpoints),
        hse_pins: hse,
        punchlist_pins: punch,
        diary_pins: plainly(photos),
        active_jobs: jobs,
        total_features,
    })
}

fn limit(ctx: &Ctx) -> Result<i64, Stop> {
    Ok(ask::whole(ctx, "limit", 1, 2000)?.unwrap_or(500))
}

/// A pin whose coordinates both sides write alike.
trait Pin: Serialize + for<'r> FromRow<'r, PgRow> + Send + Unpin {
    fn point(&self) -> (f64, f64);
}

async fn pins<T: Pin>(ctx: &Ctx, user: &Principal, sql: &'static str) -> Outcome {
    let limit = limit(ctx)?;
    let project = mapped(ctx, user).await?;
    let found: Vec<T> = sqlx::query_as(sql).bind(project).bind(limit).fetch_all(&ctx.pool).await.map_err(failed)?;
    if found.iter().any(|pin| !(stored::plain(pin.point().0) && stored::plain(pin.point().1))) {
        return Err(Stop::Forward("a coordinate Python writes with an exponent"));
    }
    Reply::json(&found)
}

#[derive(Serialize, FromRow)]
struct Incident {
    incident_id: Id,
    incident_number: String,
    title: Option<String>,
    incident_type: String,
    severity: String,
    status: String,
    lat: f64,
    lon: f64,
}

impl Pin for Incident {
    fn point(&self) -> (f64, f64) {
        (self.lat, self.lon)
    }
}

pub async fn incidents(ctx: Ctx, user: Principal) -> Outcome {
    pins::<Incident>(
        &ctx,
        &user,
        "SELECT id AS incident_id, incident_number, NULLIF(title, '') AS title, incident_type, severity, status, \
         geo_lat AS lat, geo_lon AS lon FROM oe_safety_incident \
         WHERE project_id = $1 AND geo_lat IS NOT NULL AND geo_lon IS NOT NULL ORDER BY incident_number LIMIT $2",
    )
    .await
}

#[derive(Serialize, FromRow)]
struct Snag {
    item_id: Id,
    title: String,
    priority: String,
    status: String,
    category: Option<String>,
    lat: f64,
    lon: f64,
}

impl Pin for Snag {
    fn point(&self) -> (f64, f64) {
        (self.lat, self.lon)
    }
}

pub async fn snags(ctx: Ctx, user: Principal) -> Outcome {
    pins::<Snag>(
        &ctx,
        &user,
        "SELECT id AS item_id, title, priority, status, category, geo_lat AS lat, geo_lon AS lon \
         FROM oe_punchlist_item WHERE project_id = $1 AND geo_lat IS NOT NULL AND geo_lon IS NOT NULL \
         ORDER BY created_at DESC LIMIT $2",
    )
    .await
}

#[derive(Serialize, FromRow)]
struct Photo {
    photo_id: Id,
    diary_id: Option<Id>,
    taken_at: String,
    thumbnail_url: Option<String>,
    file_url: String,
    is_360: bool,
    is_drone: bool,
    lat: f64,
    lon: f64,
}

impl Pin for Photo {
    fn point(&self) -> (f64, f64) {
        (self.lat, self.lon)
    }
}

pub async fn photos(ctx: Ctx, user: Principal) -> Outcome {
    pins::<Photo>(
        &ctx,
        &user,
        concat!(
            "SELECT id AS photo_id, diary_id, ",
            moment!("taken_at"),
            " AS taken_at, thumbnail_url, file_url, is_360, is_drone, lat, lng AS lon FROM oe_daily_diary_photo \
             WHERE project_id = $1 AND lat IS NOT NULL AND lng IS NOT NULL AND is_archived IS FALSE \
             ORDER BY oe_daily_diary_photo.taken_at DESC LIMIT $2"
        ),
    )
    .await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_address_gives_a_point() {
        let point = |text| address(Some(text)).unwrap();
        assert_eq!(point(r#"{"lat": 48.1, "lng": 11}"#), Address::Point);
        assert_eq!(point(r#"{"lat": "-33.8", "lon": "151.2"}"#), Address::Point);
        assert_eq!(point(r#"{"lat": 91, "lng": 0}"#), Address::Nowhere);
        assert_eq!(point(r#"{"city": "Berlin"}"#), Address::Nowhere);
        assert!(address(Some(r#"{"lat": "NaN", "lng": "1"}"#)).is_err());
    }
}
