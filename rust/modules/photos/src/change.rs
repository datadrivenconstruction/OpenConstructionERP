//! Changing a photo, the albums it is in and linking it. These tell the subscribers once stored.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update,
    Written,
    body::{flag, id, list, one_of, text},
    json::dumps,
    moment, new_id, projects,
    stored::{self, Record},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Value, json};

use crate::reads::photos;

const ABSENT: Stop = Stop::Forward("Python words this refusal");
const CATEGORIES: [&str; 7] = ["site", "progress", "defect", "delivery", "safety", "aerial", "other"];

pub(crate) fn declare(module: Module) -> Module {
    let record =
        Access::NoProject { permission: Some("photos.edit"), reason: "the handler checks the project of the record" };
    module
        .write_body("patch_photo", Method::PATCH, "/api/v1/photos/{photo_id}/", record, State::On, patch_photo)
        .write_body(
            "set_photo_albums",
            Method::PUT,
            "/api/v1/photos/{photo_id}/albums/",
            record,
            State::On,
            set_photo_albums,
        )
        .write_body("add_link", Method::POST, "/api/v1/photos/{photo_id}/links/", record, State::On, add_link)
}

fn told(change: Change, reply: Reply, events: Events) -> Result<Written, Stop> {
    Ok(change.done(reply, History::Silent("photos keep no history of this"), events))
}

fn event(name: &'static str, photo: &str, data: Value) -> Events {
    Events::Send(vec![Event { name, source_module: "oe_photos", object: format!("photo:{photo}"), data }])
}

/// The project of the photo in the path, once locked and open to the user.
async fn opened(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<String, Stop> {
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id::text FROM oe_documents_photo WHERE id = $1 FOR UPDATE")
            .bind(ctx.id("photo_id")?)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or(ABSENT)?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(project)
}

/// A position in degrees that both sides store and write alike.
fn degrees(most: f64) -> impl Fn(&Value) -> Option<f64> {
    move |value| value.as_f64().filter(|at| (-most..=most).contains(at) && stored::plain(*at))
}

fn tags(value: &Value) -> Option<Vec<String>> {
    let mut out: Vec<String> = Vec::new();
    for tag in value.as_array()? {
        let tag = py_strip(tag.as_str()?);
        if tag.contains('\0') {
            return None;
        }
        if !tag.is_empty() && !out.iter().any(|held| held == tag) {
            out.push(tag.to_owned());
        }
    }
    out.truncate(50);
    Some(out)
}

/// A moment in the one form that is read alike; the database refuses a false one.
fn instant(value: &Value) -> Option<String> {
    let form = b"0000-00-00T00:00:00Z";
    let sent = value.as_str()?;
    let alike = sent.len() == form.len()
        && sent.bytes().zip(form).all(|(byte, &at)| if at == b'0' { byte.is_ascii_digit() } else { byte == at })
        && !sent.starts_with("0000");
    alike.then(|| sent.to_owned())
}

struct PhotoPatch {
    caption: Option<Option<String>>,
    category: Option<String>,
    tags: Option<Vec<String>>,
    taken_at: Option<Option<String>>,
    lat: Option<Option<f64>>,
    lon: Option<Option<f64>>,
    zone: Option<Option<String>>,
    location: Option<Option<String>>,
    panorama: Option<bool>,
    projection: Option<Option<String>>,
}

impl Input for PhotoPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // A null in a column that takes none fails in Python.
        let full = Stop::Forward("a null Python fails on");
        let category = match fields.get("category", one_of(&CATEGORIES))?.sent() {
            None => None,
            Some(category) => Some(category.ok_or(full)?),
        };
        let tags = match fields.get("tags", tags)?.sent() {
            None => None,
            Some(tags) => Some(tags.ok_or(Stop::Forward("tags of null"))?),
        };
        let lat = fields.get("gps_lat", degrees(90.0))?.sent();
        let lon = fields.get("gps_lon", degrees(180.0))?.sent();
        if lat.is_some() != lon.is_some() {
            return Err(ABSENT);
        }
        Ok(Self {
            caption: fields.get("caption", text(0, 2000))?.sent(),
            category,
            tags,
            taken_at: fields.get("taken_at", instant)?.sent(),
            lat,
            lon,
            zone: fields.get("zone", text(0, 128))?.sent(),
            location: fields.get("location_id", id)?.sent(),
            panorama: fields.get("is_panorama", flag)?.optional(),
            projection: fields.get("projection", one_of(&["equirectangular", "cylindrical", "cubemap"]))?.sent(),
        })
    }
}

#[derive(sqlx::FromRow)]
struct Held {
    caption: Option<String>,
    category: String,
    tags: String,
    taken_at: Option<String>,
    metadata: String,
    gps_lat: Option<f64>,
    gps_lon: Option<f64>,
    gps_accuracy_m: Option<f64>,
    zone: Option<String>,
    location_id: Option<String>,
    is_panorama: Option<bool>,
    projection: Option<String>,
}

async fn patch_photo(ctx: Ctx, user: Principal, sent: PhotoPatch, mut change: Change) -> Result<Written, Stop> {
    let project = opened(&ctx, &user, &mut change).await?;
    let photo = ctx.id("photo_id")?.to_owned();
    let held: Held = sqlx::query_as(concat!(
        "SELECT caption, category, tags::text AS tags, ",
        moment!("taken_at"),
        " AS taken_at, metadata::text AS metadata, gps_lat, gps_lon, gps_accuracy_m, zone, \
         location_id::text AS location_id, is_panorama, projection FROM oe_documents_photo WHERE id = $1"
    ))
    .bind(&photo)
    .fetch_one(change.db())
    .await?;
    let mut meta: Record = stored::read(&held.metadata).ok_or(Stop::Forward("metadata of another shape"))?;
    let before = meta.clone();
    let mut fields: Vec<&str> = Vec::new();
    let mut update = Update::new("oe_documents_photo");

    if let Some(caption) = sent.caption {
        fields.push("caption");
        update.set("caption", &held.caption, caption);
    }
    if let Some(category) = sent.category {
        fields.push("category");
        update.set("category", &held.category, category);
    }
    if let Some(tags) = sent.tags {
        fields.push("tags");
        if stored::read::<Vec<String>>(&held.tags).as_ref() != Some(&tags) {
            update.put("tags", dumps(&json!(tags)), "::text::json");
        }
    }
    if let Some(taken) = sent.taken_at {
        fields.push("taken_at");
        if taken.is_some() {
            meta.insert("taken_at_source".to_owned(), json!("manual"));
        }
        let moved: bool = sqlx::query_scalar(
            "SELECT taken_at IS DISTINCT FROM $2::text::timestamptz FROM oe_documents_photo WHERE id = $1",
        )
        .bind(&photo)
        .bind(&taken)
        .fetch_one(change.db())
        .await?;
        if moved {
            update.put("taken_at", taken, "::text::timestamptz");
        }
    }
    if let (Some(lat), Some(lon)) = (sent.lat, sent.lon) {
        fields.extend(["gps_lat", "gps_lon"]);
        update.set("gps_lat", &held.gps_lat, lat);
        update.set("gps_lon", &held.gps_lon, lon);
        update.set("gps_accuracy_m", &held.gps_accuracy_m, None);
    }
    if let Some(zone) = sent.zone {
        fields.push("zone");
        update.set("zone", &held.zone, zone);
    }
    if let Some(location) = sent.location {
        fields.push("location_id");
        update.set("location_id", &held.location_id, location);
    }
    let mut projection = sent.projection;
    if let Some(panorama) = sent.panorama {
        fields.push("is_panorama");
        let mut source = match meta.get("panorama") {
            Some(Value::Object(held)) => held.clone(),
            _ => Record::new(),
        };
        source.insert("source".to_owned(), json!("manual"));
        meta.insert("panorama".to_owned(), Value::Object(source));
        let chosen = matches!(projection, Some(Some(_)));
        if panorama && !chosen && held.projection.as_deref().is_none_or(str::is_empty) {
            projection = Some(Some("equirectangular".to_owned()));
        }
        if !panorama {
            projection = Some(None);
        }
        update.set("is_panorama", &held.is_panorama, Some(panorama));
    }
    if let Some(projection) = projection {
        fields.push("projection");
        update.set("projection", &held.projection, projection);
    }
    if meta != before {
        update.put("metadata", dumps(&Value::Object(meta)), "::text::json");
    }
    update.run(&photo, change.db()).await?;
    fields.sort_unstable();
    let out = photos(change.db(), std::slice::from_ref(&photo)).await?;
    let reply = Reply::json(out.first().ok_or(ABSENT)?)?;
    let data = json!({ "photo_id": photo, "project_id": project, "fields": fields });
    told(change, reply, event("photos.photo.updated", &photo, data))
}

struct Albums {
    wanted: Vec<String>,
}

impl Input for Albums {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut wanted: Vec<String> = Vec::new();
        for album in fields.get("album_ids", list(0, 50, id))?.or(Vec::new())? {
            if !wanted.contains(&album) {
                wanted.push(album);
            }
        }
        Ok(Self { wanted })
    }
}

async fn set_photo_albums(ctx: Ctx, user: Principal, sent: Albums, mut change: Change) -> Result<Written, Stop> {
    let project = opened(&ctx, &user, &mut change).await?;
    let photo = ctx.id("photo_id")?.to_owned();
    // The answer lists the albums in an order only Python knows.
    if sent.wanted.len() > 1 {
        return Err(Stop::Forward("several albums at once"));
    }
    for album in &sent.wanted {
        let of: Option<String> =
            sqlx::query_scalar("SELECT project_id::text FROM oe_photos_album WHERE id = $1 FOR UPDATE")
                .bind(album)
                .fetch_optional(change.db())
                .await?;
        if of.as_ref() != Some(&project) {
            return Err(ABSENT);
        }
    }
    let current: Vec<String> =
        sqlx::query_scalar("SELECT album_id::text FROM oe_photos_album_item WHERE photo_id = $1")
            .bind(&photo)
            .fetch_all(change.db())
            .await?;
    for album in current.iter().filter(|album| !sent.wanted.contains(album)) {
        sqlx::query("DELETE FROM oe_photos_album_item WHERE album_id = $1 AND photo_id = $2")
            .bind(album)
            .bind(&photo)
            .execute(change.db())
            .await?;
        sqlx::query(
            "UPDATE oe_photos_album SET cover_photo_id = (SELECT photo_id FROM oe_photos_album_item \
             WHERE album_id = $1 ORDER BY position LIMIT 1), updated_at = clock_timestamp() \
             WHERE id = $1 AND cover_photo_id = $2",
        )
        .bind(album)
        .bind(&photo)
        .execute(change.db())
        .await?;
    }
    for album in sent.wanted.iter().filter(|album| !current.contains(album)) {
        sqlx::query(
            "INSERT INTO oe_photos_album_item (album_id, photo_id, position) \
             SELECT $1, $2, count(*) FROM oe_photos_album_item WHERE album_id = $1",
        )
        .bind(album)
        .bind(&photo)
        .execute(change.db())
        .await?;
        sqlx::query(
            "UPDATE oe_photos_album SET cover_photo_id = $2, updated_at = clock_timestamp() \
             WHERE id = $1 AND cover_photo_id IS NULL",
        )
        .bind(album)
        .bind(&photo)
        .execute(change.db())
        .await?;
    }
    let out = photos(change.db(), std::slice::from_ref(&photo)).await?;
    let reply = Reply::json(out.first().ok_or(ABSENT)?)?;
    let data = json!({ "photo_id": photo, "project_id": project, "fields": ["albums"] });
    told(change, reply, event("photos.photo.updated", &photo, data))
}

const TARGETS: [&str; 11] = [
    "boq_position",
    "schedule_activity",
    "location",
    "punch_item",
    "inspection",
    "diary",
    "field_report",
    "safety_obs",
    "progress_entry",
    "ncr",
    "rfi",
];

/// The project of a linked record, by kind.
fn owner(kind: &str) -> Option<&'static str> {
    Some(match kind {
        "boq_position" => {
            "SELECT b.project_id::text FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id WHERE p.id = $1"
        }
        "schedule_activity" => {
            "SELECT s.project_id::text FROM oe_schedule_activity a \
             JOIN oe_schedule_schedule s ON s.id = a.schedule_id WHERE a.id = $1"
        }
        "location" => {
            "SELECT m.project_id::text FROM oe_schedule_advanced_takt_location l \
             JOIN oe_schedule_advanced_takt_schedule ts ON ts.id = l.takt_schedule_id \
             JOIN oe_schedule_advanced_master_schedule m ON m.id = ts.master_schedule_id WHERE l.id = $1"
        }
        "punch_item" => "SELECT project_id::text FROM oe_punchlist_item WHERE id = $1",
        "inspection" => "SELECT project_id::text FROM oe_inspections_inspection WHERE id = $1",
        "diary" => "SELECT project_id::text FROM oe_daily_diary_diary WHERE id = $1",
        "field_report" => "SELECT project_id::text FROM oe_fieldreports_report WHERE id = $1",
        "safety_obs" => "SELECT project_id::text FROM oe_safety_observation WHERE id = $1",
        "progress_entry" => "SELECT project_id::text FROM oe_progress_entry WHERE id = $1",
        "ncr" => "SELECT project_id::text FROM oe_ncr_ncr WHERE id = $1",
        "rfi" => "SELECT project_id::text FROM oe_rfi_rfi WHERE id = $1",
        _ => return None,
    })
}

struct NewLink {
    kind: String,
    target: String,
}

impl Input for NewLink {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            kind: fields.get("target_kind", one_of(&TARGETS))?.required()?,
            target: fields.get("target_id", text(1, 64))?.required()?,
        })
    }
}

#[derive(Serialize, sqlx::FromRow)]
struct Link {
    id: String,
    photo_id: String,
    target_kind: String,
    target_id: String,
    created_by: Option<String>,
    created_at: Option<String>,
}

async fn link_of(photo: &str, new: &NewLink, change: &mut Change) -> Result<Option<Link>, Stop> {
    let link = sqlx::query_as(concat!(
        "SELECT id::text AS id, photo_id::text AS photo_id, target_kind, target_id, created_by, ",
        moment!("created_at"),
        " AS created_at FROM oe_photos_link WHERE photo_id = $1 AND target_kind = $2 AND target_id = $3"
    ))
    .bind(photo)
    .bind(&new.kind)
    .bind(&new.target)
    .fetch_optional(change.db())
    .await?;
    Ok(link)
}

async fn add_link(ctx: Ctx, user: Principal, new: NewLink, mut change: Change) -> Result<Written, Stop> {
    let project = opened(&ctx, &user, &mut change).await?;
    let photo = ctx.id("photo_id")?.to_owned();
    let of: Option<String> =
        sqlx::query_scalar(owner(&new.kind).ok_or(ABSENT)?).bind(&new.target).fetch_optional(change.db()).await?;
    if of.as_ref() != Some(&project) {
        return Err(ABSENT);
    }
    let held = link_of(&photo, &new, &mut change).await?;
    let added = held.is_none();
    let link = match held {
        Some(link) => link,
        None => {
            sqlx::query(
                "INSERT INTO oe_photos_link \
                 (id, created_at, updated_at, photo_id, target_kind, target_id, created_by) \
                 SELECT $1, now, now, $2, $3, $4, $5 FROM clock_timestamp() now",
            )
            .bind(new_id())
            .bind(&photo)
            .bind(&new.kind)
            .bind(&new.target)
            .bind(&user.id)
            .execute(change.db())
            .await?;
            link_of(&photo, &new, &mut change).await?.ok_or(ABSENT)?
        }
    };
    let reply = Reply::json(&link)?.created();
    let events = if added {
        let data = json!({
            "photo_id": photo, "project_id": project, "target_kind": new.kind, "target_id": new.target,
        });
        event("photos.link.added", &photo, data)
    } else {
        Events::Silent("the link was there already")
    };
    told(change, reply, events)
}
