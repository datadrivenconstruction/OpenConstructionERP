//! The gallery with its filters and cursor, the timeline by day and the map.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask,
    stored::{self, Stored, failed},
};
use serde::Serialize;
use serde_json::{Value, json};

use crate::reads::photos;

pub(crate) fn declare(module: Module) -> Module {
    let listed = Access::Project { permission: Some("photos.read"), rule: Rule::Shared };
    module
        .get("list_photos", "/api/v1/photos/", listed, State::On, list_photos)
        .get("photo_timeline", "/api/v1/photos/timeline/", listed, State::On, timeline)
        .get("photo_map", "/api/v1/photos/map/", listed, State::On, map)
}

const SOURCES: [&str; 5] = ["documents", "daily_diary", "punchlist", "fieldreports", "progress"];
const ODD: Stop = Stop::Forward("a filter Python reads its own way");

#[derive(Default)]
struct Filters {
    project: String,
    archived: bool,
    like: Option<String>,
    source: Option<String>,
    category: Option<String>,
    from: Option<String>,
    to: Option<String>,
    location: Option<String>,
    gps: Option<bool>,
    album: Option<String>,
    kind: Option<String>,
    target: Option<String>,
    tag: Option<String>,
}

/// A moment in the one form that is read alike on both sides; the database refuses a false one.
fn instant(ctx: &Ctx, name: &str) -> Result<Option<String>, Stop> {
    let Some(value) = ctx.query(name) else { return Ok(None) };
    let form = b"0000-00-00T00:00:00Z";
    let alike = value.len() == form.len()
        && value.bytes().zip(form).all(|(sent, &at)| if at == b'0' { sent.is_ascii_digit() } else { sent == at })
        && !value.starts_with("0000");
    if alike { Ok(Some(value.to_owned())) } else { Err(ODD) }
}

/// Lowercasing is certain to agree only for plain letters.
fn lowered(value: &str) -> Result<String, Stop> {
    if value.is_ascii() { Ok(value.trim().to_ascii_lowercase()) } else { Err(ODD) }
}

fn filters(ctx: &Ctx) -> Result<Filters, Stop> {
    let source = ask::text(ctx, "source", 0, usize::MAX)?;
    if source.is_some_and(|source| !SOURCES.contains(&source)) {
        return Err(ODD);
    }
    let given = |value: Option<&str>| value.filter(|text| !text.is_empty()).map(str::to_owned);
    let q = given(ask::text(ctx, "q", 0, 200)?);
    let like = q.map(|q| lowered(&q).map(|q| format!("%{q}%"))).transpose()?;
    let tag = given(ask::text(ctx, "tag", 0, 100)?).map(|tag| lowered(&tag)).transpose()?;
    Ok(Filters {
        project: ctx.project()?.to_owned(),
        like,
        source: source.map(str::to_owned),
        category: given(ask::text(ctx, "category", 0, 100)?),
        from: instant(ctx, "from")?,
        to: instant(ctx, "to")?,
        album: ask::id(ctx, "album")?.map(str::to_owned),
        tag,
        ..Filters::default()
    })
}

#[derive(sqlx::FromRow)]
struct Found {
    id: String,
    day: String,
    undated: bool,
    at: String,
    tags: Stored<Option<Vec<String>>>,
}

macro_rules! matching {
    () => {
        " FROM oe_documents_photo p WHERE p.project_id = $1 AND ($2 OR p.is_archived IS FALSE) \
         AND ($3::text IS NULL OR lower(p.filename) LIKE $3 OR lower(coalesce(p.caption, '')) LIKE $3 \
         OR lower(coalesce(p.zone, '')) LIKE $3) \
         AND ($4::text IS NULL OR p.source_module = $4) AND ($5::text IS NULL OR p.category = $5) \
         AND ($6::text IS NULL OR coalesce(p.taken_at, p.created_at) >= $6::text::timestamptz) \
         AND ($7::text IS NULL OR coalesce(p.taken_at, p.created_at) <= $7::text::timestamptz) \
         AND ($8::text IS NULL OR p.location_id = $8) \
         AND ($9::boolean IS NULL OR (p.gps_lat IS NOT NULL AND p.gps_lon IS NOT NULL) = $9) \
         AND ($10::text IS NULL OR p.id IN (SELECT photo_id FROM oe_photos_album_item WHERE album_id = $10)) \
         AND ($11::text IS NULL OR p.id IN \
         (SELECT photo_id FROM oe_photos_link WHERE target_kind = $11 AND target_id = $12))"
    };
}

const FOUND: &str = concat!(
    "SELECT p.id::text AS id, p.tags::text AS tags, p.taken_at IS NULL AS undated, \
     to_char(coalesce(p.taken_at, p.created_at) AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS day, ",
    "replace(to_char(coalesce(p.taken_at, p.created_at) AT TIME ZONE 'UTC', \
     'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), '.000000+', '+') AS at",
    matching!(),
    " AND ($13::text IS NULL OR coalesce(p.taken_at, p.created_at) < $13::text::timestamptz \
     OR (coalesce(p.taken_at, p.created_at) = $13::text::timestamptz AND p.id < $14)) \
     ORDER BY coalesce(p.taken_at, p.created_at) DESC, p.id DESC LIMIT $15"
);

/// The matching photos, newest first, past the cursor. A tag is matched here, over all of them.
async fn found(ctx: &Ctx, f: &Filters, after: Option<&(String, String)>, limit: i64) -> Result<Vec<Found>, Stop> {
    let rows: Vec<Found> = sqlx::query_as(FOUND)
        .bind(&f.project)
        .bind(f.archived)
        .bind(&f.like)
        .bind(&f.source)
        .bind(&f.category)
        .bind(&f.from)
        .bind(&f.to)
        .bind(&f.location)
        .bind(f.gps)
        .bind(&f.album)
        .bind(&f.kind)
        .bind(&f.target)
        .bind(after.map(|(at, _)| at))
        .bind(after.map(|(_, id)| id))
        .bind(f.tag.is_none().then_some(limit))
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Ok(match &f.tag {
        None => rows,
        Some(wanted) => rows
            .into_iter()
            .filter(|row| row.tags.0.iter().flatten().any(|tag| &tag.to_lowercase() == wanted))
            .collect(),
    })
}

async fn count(ctx: &Ctx, f: &Filters) -> Result<i64, Stop> {
    if f.tag.is_some() {
        return Ok(i64::try_from(found(ctx, f, None, 0).await?.len()).unwrap_or(i64::MAX));
    }
    Ok(sqlx::query_scalar(concat!("SELECT count(*)", matching!()))
        .bind(&f.project)
        .bind(f.archived)
        .bind(&f.like)
        .bind(&f.source)
        .bind(&f.category)
        .bind(&f.from)
        .bind(&f.to)
        .bind(&f.location)
        .bind(f.gps)
        .bind(&f.album)
        .bind(&f.kind)
        .bind(&f.target)
        .fetch_one(&ctx.pool)
        .await?)
}

/// Where the last page ended. A cursor that does not read this way is Python's.
async fn decoded(ctx: &Ctx, cursor: &str) -> Result<(String, String), Stop> {
    let text: String = sqlx::query_scalar(
        "SELECT convert_from(decode(translate($1, '-_', '+/') || repeat('=', (4 - length($1) % 4) % 4), \
         'base64'), 'UTF8')",
    )
    .bind(cursor)
    .fetch_one(&ctx.pool)
    .await?;
    let value: Value = serde_json::from_str(&text).map_err(|_| ODD)?;
    let at = value.get("t").and_then(Value::as_str).ok_or(ODD)?;
    let id = value.get("i").and_then(Value::as_str).ok_or(ODD)?;
    let form = at.len() > 19 && at.ends_with("+00:00") && at.as_bytes()[10] == b'T' && at.is_ascii();
    if !form || !oe_core::text::is_id(id) {
        return Err(ODD);
    }
    Ok((at.to_owned(), id.to_owned()))
}

async fn encoded(ctx: &Ctx, last: &Found) -> Result<String, Stop> {
    let raw = json!({ "t": last.at, "i": last.id }).to_string();
    Ok(sqlx::query_scalar(
        "SELECT rtrim(translate(replace(encode(convert_to($1, 'UTF8'), 'base64'), chr(10), ''), '+/', '-_'), '=')",
    )
    .bind(raw)
    .fetch_one(&ctx.pool)
    .await?)
}

#[derive(Serialize)]
struct Gallery {
    items: Vec<Value>,
    next_cursor: Option<String>,
    total: i64,
}

async fn list_photos(ctx: Ctx, _: Principal) -> Outcome {
    let mut f = filters(&ctx)?;
    f.kind = ask::text(&ctx, "target_kind", 0, usize::MAX)?.filter(|text| !text.is_empty()).map(str::to_owned);
    f.target = ask::text(&ctx, "target_id", 0, usize::MAX)?.filter(|text| !text.is_empty()).map(str::to_owned);
    if f.kind.is_none() || f.target.is_none() {
        (f.kind, f.target) = (None, None);
    }
    f.gps = ask::flag(&ctx, "has_gps")?;
    f.archived = ask::flag(&ctx, "include_archived")?.unwrap_or(false);
    f.location = ask::id(&ctx, "location_id")?.map(str::to_owned);
    let limit = ask::whole(&ctx, "limit", 1, 200)?.unwrap_or(60);
    let after = match ask::text(&ctx, "cursor", 0, 400)?.filter(|cursor| !cursor.is_empty()) {
        Some(cursor) => Some(decoded(&ctx, cursor).await?),
        None => None,
    };
    let mut rows = found(&ctx, &f, after.as_ref(), limit + 1).await?;
    let page = usize::try_from(limit).map_err(|_| ODD)?;
    let more = rows.len() > page;
    rows.truncate(page);
    let next_cursor = match rows.last() {
        Some(last) if more => Some(encoded(&ctx, last).await?),
        _ => None,
    };
    let total = count(&ctx, &f).await?;
    let ids: Vec<String> = rows.into_iter().map(|row| row.id).collect();
    let mut db = ctx.pool.acquire().await?;
    let items = photos(&mut db, &ids).await?;
    Reply::json(&Gallery { items, next_cursor, total })
}

async fn timeline(ctx: Ctx, _: Principal) -> Outcome {
    let mut f = filters(&ctx)?;
    f.gps = ask::flag(&ctx, "has_gps")?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 1000)?.unwrap_or(500);
    let rows = found(&ctx, &f, None, i64::MAX).await?;
    // The rows come newest first, so the photos of one day stand together.
    let mut days: Vec<(String, Vec<Found>)> = Vec::new();
    for row in rows {
        match days.last_mut() {
            Some((day, held)) if *day == row.day => held.push(row),
            _ => days.push((row.day.clone(), vec![row])),
        }
    }
    let total = days.len();
    let skip = usize::try_from(offset).map_err(|_| ODD)?;
    let take = usize::try_from(limit).map_err(|_| ODD)?;
    let page: Vec<(String, Vec<Found>)> = days.into_iter().skip(skip).take(take).collect();
    let ids: Vec<String> = page.iter().flat_map(|(_, held)| held.iter().map(|row| row.id.clone())).collect();
    let mut db = ctx.pool.acquire().await?;
    let mut outs = photos(&mut db, &ids).await?.into_iter();
    let items: Vec<Value> = page
        .iter()
        .map(|(day, held)| {
            json!({
                "date": day,
                "count": held.len(),
                "undated": held.iter().filter(|row| row.undated).count(),
                "photos": outs.by_ref().take(held.len()).collect::<Vec<Value>>(),
            })
        })
        .collect();
    Reply::json(&json!({ "items": items, "total": total, "offset": offset, "limit": limit }))
}

#[derive(sqlx::FromRow)]
struct Spot {
    id: String,
    lat: Option<f64>,
    lon: Option<f64>,
    caption: String,
    filename: String,
    taken_at: Option<String>,
    source_module: String,
    accuracy_m: Option<f64>,
    category: String,
}

/// Seven places, as Python rounds: on the exact value of the binary number, ties to even.
fn seven(value: f64) -> Result<f64, Stop> {
    let rounded: f64 = format!("{value:.7}").parse().map_err(|_| ODD)?;
    if stored::plain(rounded) { Ok(rounded) } else { Err(Stop::Forward("a position Python writes its own way")) }
}

async fn map(ctx: Ctx, _: Principal) -> Outcome {
    let mut f = filters(&ctx)?;
    f.gps = Some(true);
    let ids: Vec<String> = found(&ctx, &f, None, i64::MAX).await?.into_iter().map(|row| row.id).collect();
    let spots: Vec<Spot> = sqlx::query_as(
        "SELECT p.id::text AS id, p.gps_lat AS lat, p.gps_lon AS lon, coalesce(p.caption, '') AS caption, \
         coalesce(p.filename, '') AS filename, \
         replace(to_char(p.taken_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), '.000000+', '+') \
         AS taken_at, coalesce(nullif(p.source_module, ''), 'documents') AS source_module, \
         p.gps_accuracy_m AS accuracy_m, coalesce(nullif(p.category, ''), 'site') AS category \
         FROM unnest($1::text[]) WITH ORDINALITY sent (id, at) JOIN oe_documents_photo p ON p.id = sent.id \
         ORDER BY sent.at",
    )
    .bind(&ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut features = Vec::new();
    for spot in spots {
        let (Some(lat), Some(lon)) = (spot.lat, spot.lon) else { continue };
        // The place where no site is: both zero.
        if !((-90.0..=90.0).contains(&lat) && (-180.0..=180.0).contains(&lon)) || (lat == 0.0 && lon == 0.0) {
            continue;
        }
        if spot.accuracy_m.is_some_and(|metres| !stored::plain(metres)) {
            return Err(Stop::Forward("an accuracy Python writes its own way"));
        }
        features.push(json!({
            "type": "Feature",
            "id": spot.id,
            "geometry": { "type": "Point", "coordinates": [seven(lon)?, seven(lat)?] },
            "properties": {
                "id": spot.id,
                "caption": spot.caption,
                "filename": spot.filename,
                "taken_at": spot.taken_at,
                "source_module": spot.source_module,
                "accuracy_m": spot.accuracy_m,
                "category": spot.category,
            },
        }));
    }
    let mut out = json!({ "type": "FeatureCollection", "features": features });
    let anchor: Option<(f64, f64)> =
        sqlx::query_as("SELECT lat::float8, lon::float8 FROM oe_geo_hub_anchor WHERE project_id = $1")
            .bind(&f.project)
            .fetch_optional(&ctx.pool)
            .await?;
    if let Some((lat, lon)) = anchor {
        if !(stored::plain(lat) && stored::plain(lon)) {
            return Err(Stop::Forward("an anchor Python writes its own way"));
        }
        out["anchor"] = json!({ "lat": lat, "lon": lon });
    }
    Reply::json(&out)
}
