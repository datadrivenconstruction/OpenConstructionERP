//! What is read of photos, sheets, model links and share links. A record that is not there or not
//! for the user is left to Python, as in the rest of this module.

use std::collections::{HashMap, HashSet};

use http::{HeaderName, HeaderValue};
use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, ask,
    json::one_decimal,
    moment,
    stored::{Id, Record, Stored, failed},
    text,
};
use serde::Serialize;
use serde_json::{Map, Value};

use crate::{Link, Photo, REFUSED, link_columns, photo_columns, reachable};

pub(crate) fn add(module: Module) -> Module {
    let of_project = Access::Project { permission: None, rule: Rule::Shared };
    let by_record = Access::NoProject {
        permission: Some("documents.read"),
        reason: "the handler checks the project of the record",
    };
    module
        .get("summary", "/api/v1/documents/summary/", of_project, State::On, summary)
        .get("photos", "/api/v1/documents/photos/", of_project, State::On, photos)
        .reading(|ctx| Wanted::read(ctx).map(drop))
        .get("photo_timeline", "/api/v1/documents/photos/timeline/", of_project, State::On, timeline)
        .get(
            "recent_photos",
            "/api/v1/documents/photos/recent/",
            Access::NoProject {
                permission: Some("documents.read"),
                reason: "the query shows the photos of projects within reach only",
            },
            State::On,
            recent,
        )
        .reading(|ctx| latest(ctx).map(drop))
        .get("photo", "/api/v1/documents/photos/{photo_id}", by_record, State::On, photo)
        .get("sheets", "/api/v1/documents/sheets/", of_project, State::On, sheets)
        .reading(|ctx| Shown::read(ctx).map(drop))
        .get("disciplines", "/api/v1/documents/sheets/disciplines/", of_project, State::On, disciplines)
        .get("sheet", "/api/v1/documents/sheets/{sheet_id}", by_record, State::On, sheet)
        .get("sheet_versions", "/api/v1/documents/sheets/{sheet_id}/versions/", by_record, State::On, versions)
        .get("bim_links", "/api/v1/documents/bim-links/", by_record, State::On, bim_links)
        .reading(|ctx| End::read(ctx).map(drop))
        .get(
            "folder_share_links",
            "/api/v1/documents/folders/{folder_id}/share-links/",
            by_record,
            State::On,
            share_links,
        )
        .reading(|ctx| page(ctx, 500).map(drop))
        .get(
            "share_link_events",
            "/api/v1/documents/share-links/by-id/{link_id}/events/",
            by_record,
            State::On,
            share_link_events,
        )
        .reading(|ctx| page(ctx, 500).map(drop))
}

#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

fn page(ctx: &Ctx, default: i64) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), default, 500)
}

fn filter<'a>(ctx: &'a Ctx, name: &str) -> Result<Option<&'a str>, Stop> {
    ask::text(ctx, name, 0, usize::MAX)
}

fn number(items: usize) -> i64 {
    i64::try_from(items).unwrap_or(i64::MAX)
}

/// Check the project that owns a record.
async fn open(ctx: &Ctx, user: &Principal, query: &'static str, key: &str) -> Result<(), Stop> {
    let project: Option<Option<String>> = sqlx::query_scalar(query).bind(key).fetch_optional(&ctx.pool).await?;
    reachable(ctx, user, &project.flatten().ok_or(REFUSED)?).await
}

/// `VALID_CATEGORIES`. A row of another category counts as "other".
const KINDS: [&str; 7] =
    ["drawing", "contract", "specification", "photo", "correspondence", "reality_capture", "other"];

/// Work in progress of an organisation is for its own people, the owner of the project and administrators.
const SEES_ALL: &str = "\
    SELECT EXISTS (SELECT 1 FROM oe_users_user u WHERE u.id = $2 AND u.role = 'admin') \
        OR EXISTS (SELECT 1 FROM oe_projects_project p WHERE p.id = $1 AND p.owner_id = $2)";
macro_rules! seen {
    () => {
        " AND $2::text IS NOT NULL"
    };
}
macro_rules! seen_by_others {
    () => {
        " AND (d.owner_org_id IS NULL \
          OR (coalesce(d.cde_state, '') <> 'wip' AND d.id NOT IN (SELECT r.document_id FROM oe_cde_revision r \
              JOIN oe_cde_container c ON c.id = r.container_id \
              WHERE c.cde_state = 'wip' AND r.document_id IS NOT NULL)) \
          OR d.owner_org_id IN (SELECT o.id FROM oe_cde_project_org o \
              JOIN oe_teams_membership m ON m.team_id = o.team_id \
              WHERE o.project_id = $1 AND o.status IN ('invited', 'active') AND m.user_id = $2))"
    };
}
/// The groups come in the order of the database, so the query is shaped as Python's.
macro_rules! by_category {
    ($seen:ident) => {
        concat!(
            "SELECT d.category, count(d.id), coalesce(sum(d.file_size), 0)::bigint FROM oe_documents_document d \
              WHERE d.project_id = $1",
            $seen!(),
            " GROUP BY d.category"
        )
    };
}
macro_rules! recent_uploads {
    ($seen:ident) => {
        concat!(
            "SELECT d.name, ",
            moment!("d.created_at"),
            " AS uploaded_at, coalesce(d.file_size, 0)::bigint AS size FROM oe_documents_document d \
              WHERE d.project_id = $1",
            $seen!(),
            " ORDER BY d.created_at DESC LIMIT 5"
        )
    };
}

#[derive(Serialize, sqlx::FromRow)]
struct Upload {
    name: String,
    uploaded_at: String,
    size: i64,
}

#[derive(Serialize)]
struct Summary {
    total: i64,
    total_documents: i64,
    total_size_bytes: i64,
    total_size_mb: f64,
    /// In the order the database gives, as in Python.
    by_category: Map<String, Value>,
    recent_uploads: Vec<Upload>,
}

#[allow(clippy::cast_precision_loss)]
fn megabytes(bytes: i64) -> f64 {
    one_decimal(bytes as f64 / 1_048_576.0)
}

async fn summary(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let all: bool = sqlx::query_scalar(SEES_ALL).bind(project).bind(&user.id).fetch_one(&ctx.pool).await?;
    let (by_category, uploads) = if all {
        (by_category!(seen), recent_uploads!(seen))
    } else {
        (by_category!(seen_by_others), recent_uploads!(seen_by_others))
    };
    let groups: Vec<(Option<String>, i64, i64)> =
        sqlx::query_as(by_category).bind(project).bind(&user.id).fetch_all(&ctx.pool).await?;
    let mut recent_uploads: Vec<Upload> =
        sqlx::query_as(uploads).bind(project).bind(&user.id).fetch_all(&ctx.pool).await?;
    for upload in &mut recent_uploads {
        upload.uploaded_at = upload.uploaded_at.replace('Z', "+00:00");
    }
    let (mut total, mut bytes, mut by_category) = (0, 0, Map::new());
    for (category, documents, size) in groups {
        total += documents;
        bytes += size;
        let known = category.filter(|name| KINDS.contains(&name.as_str())).unwrap_or_else(|| "other".to_owned());
        let before = by_category.get(&known).and_then(Value::as_i64).unwrap_or_default();
        by_category.insert(known, (before + documents).into());
    }
    Reply::json(&Summary {
        total,
        total_documents: total,
        total_size_bytes: bytes,
        total_size_mb: megabytes(bytes),
        by_category,
        recent_uploads,
    })
}

/// The filters of the photo list.
struct Wanted<'a> {
    page: PageQuery,
    category: Option<&'a str>,
    tag: Option<&'a str>,
    search: Option<String>,
    location: Option<&'a str>,
}

impl<'a> Wanted<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        // Python reads a time without a zone in the zone of its machine.
        if ["date_from", "date_to"].iter().any(|name| ctx.query(name).is_some_and(|day| !day.is_empty())) {
            return Err(Stop::Forward("Python reads the times of this filter"));
        }
        let search = filter(ctx, "search")?;
        if search.is_some_and(|word| word.contains('\\')) {
            return Err(Stop::Forward("a search the database may refuse"));
        }
        Ok(Self {
            page: page(ctx, 100)?,
            category: filter(ctx, "category")?,
            tag: filter(ctx, "tag")?.filter(|tag| !tag.is_empty()),
            search: search.map(|word| format!("%{word}%")),
            location: ask::id(ctx, "location_id")?,
        })
    }
}

macro_rules! photos_of_project {
    ($($what:tt)*) => {
        concat!(
            "SELECT ",
            $($what)*,
            " FROM oe_documents_photo p WHERE p.project_id = $1 AND ($2::text IS NULL OR p.category = $2) \
              AND ($3::text IS NULL OR p.caption ILIKE $3 OR p.filename ILIKE $3) \
              AND ($4::text IS NULL OR p.location_id = $4)"
        )
    };
}
const PHOTOS: &str = concat!(photos_of_project!(photo_columns!()), " ORDER BY p.created_at DESC LIMIT $5 OFFSET $6");
const PHOTO_COUNT: &str = photos_of_project!("count(*)");

async fn photos_page(ctx: &Ctx, wanted: Wanted<'_>) -> Outcome {
    let project = ctx.project()?;
    let Wanted { page: PageQuery { limit, offset }, category, tag, search, location } = wanted;
    let total: i64 = sqlx::query_scalar(PHOTO_COUNT)
        .bind(project)
        .bind(category)
        .bind(&search)
        .bind(location)
        .fetch_one(&ctx.pool)
        .await?;
    let mut items: Vec<Photo> = sqlx::query_as(PHOTOS)
        .bind(project)
        .bind(category)
        .bind(&search)
        .bind(location)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    // As in Python, a tag narrows the page and leaves the total alone.
    if let Some(tag) = tag {
        items.retain(|photo| photo.tags.0.iter().any(|name| name == tag));
    }
    Reply::json(&Page { items, total, offset, limit })
}

async fn photos(ctx: Ctx, _: Principal) -> Outcome {
    let wanted = Wanted::read(&ctx)?;
    photos_page(&ctx, wanted).await
}

async fn timeline(ctx: Ctx, _: Principal) -> Outcome {
    let page = PageQuery { limit: 500, offset: 0 };
    photos_page(&ctx, Wanted { page, category: None, tag: None, search: None, location: None }).await
}

fn latest(ctx: &Ctx) -> Result<(i64, Option<&str>), Stop> {
    Ok((ask::whole(ctx, "limit", 1, 48)?.unwrap_or(12), ask::id(ctx, "project_id")?))
}

#[derive(Serialize, sqlx::FromRow)]
struct Recent {
    id: Id,
    project_id: Id,
    project_name: String,
    caption: Option<String>,
    category: String,
    taken_at: Option<String>,
    created_at: String,
    file_url: String,
}

/// Of the projects the user may open, without the archived ones.
const RECENT: &str = concat!(
    "SELECT p.id, p.project_id, j.name AS project_name, p.caption, p.category, ",
    moment!("p.taken_at"),
    " AS taken_at, ",
    moment!("p.created_at"),
    " AS created_at, '/api/v1/documents/photos/' || p.id || '/thumb/' AS file_url \
      FROM oe_documents_photo p JOIN oe_projects_project j ON j.id = p.project_id \
      WHERE j.status <> 'archived' AND ($3::text IS NULL OR j.id = $3) AND ($2::bool OR j.owner_id = $1 \
         OR EXISTS (SELECT 1 FROM oe_teams_membership m JOIN oe_teams_team x ON x.id = m.team_id \
                    WHERE x.project_id = j.id AND m.user_id = $1) \
         OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
            IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $1)) \
      ORDER BY coalesce(p.taken_at, p.created_at) DESC, p.created_at DESC LIMIT $4"
);

async fn recent(ctx: Ctx, user: Principal) -> Outcome {
    let (limit, project) = latest(&ctx)?;
    let rows: Vec<Recent> = sqlx::query_as(RECENT)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(project)
        .bind((limit * 8).max(48))
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    // One photo per caption. Those without one are all shown.
    let mut seen = HashSet::new();
    let shown = rows.into_iter().filter(|photo| {
        let caption = text::py_strip(photo.caption.as_deref().unwrap_or_default()).to_lowercase();
        caption.is_empty() || seen.insert(caption)
    });
    Reply::json(&shown.take(usize::try_from(limit).unwrap_or_default()).collect::<Vec<_>>())
}

const PHOTO: &str = concat!("SELECT ", photo_columns!(), " FROM oe_documents_photo p WHERE p.id = $1");

async fn photo(ctx: Ctx, user: Principal) -> Outcome {
    let key = ctx.id("photo_id")?;
    let photo: Option<Photo> = sqlx::query_as(PHOTO).bind(key).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let photo = photo.ok_or(REFUSED)?;
    reachable(&ctx, &user, &photo.project_id.0).await?;
    Reply::json(&photo)
}

#[derive(Serialize, sqlx::FromRow)]
struct Sheet {
    id: Id,
    project_id: Id,
    document_id: String,
    page_number: i32,
    sheet_number: Option<String>,
    sheet_title: Option<String>,
    discipline: Option<String>,
    revision: Option<String>,
    revision_date: Option<String>,
    scale: Option<String>,
    is_current: bool,
    previous_version_id: Option<Id>,
    thumbnail_path: Option<String>,
    metadata: Stored<Record>,
    created_by: String,
    created_at: String,
    updated_at: String,
}

macro_rules! sheet_columns {
    () => {
        concat!(
            "s.id, s.project_id, s.document_id, s.page_number, s.sheet_number, s.sheet_title, s.discipline, \
             s.revision, ",
            moment!("s.revision_date"),
            " AS revision_date, s.scale, s.is_current, s.previous_version_id, s.thumbnail_path, \
             s.metadata::text AS metadata, s.created_by, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at"
        )
    };
}

/// The filters of the sheet list.
struct Shown<'a> {
    page: PageQuery,
    discipline: Option<&'a str>,
    revision: Option<&'a str>,
    document: Option<&'a str>,
    current_only: bool,
    needs_review: Option<bool>,
}

impl<'a> Shown<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            page: page(ctx, 100)?,
            discipline: filter(ctx, "discipline")?,
            revision: filter(ctx, "revision")?,
            document: filter(ctx, "document_id")?,
            current_only: ask::flag(ctx, "current_only")?.unwrap_or_default(),
            needs_review: ask::flag(ctx, "needs_review")?,
        })
    }
}

/// A sheet that was never read needs no review.
macro_rules! sheets_of_project {
    ($($what:tt)*) => {
        concat!(
            "SELECT ",
            $($what)*,
            " FROM oe_documents_sheet s WHERE s.project_id = $1 AND ($2::text IS NULL OR s.discipline = $2) \
              AND ($3::text IS NULL OR s.revision = $3) AND ($4::text IS NULL OR s.document_id = $4) \
              AND (NOT $5::bool OR s.is_current) AND CASE WHEN $6::bool IS NULL THEN true \
              ELSE coalesce((s.metadata -> 'extraction' ->> 'needs_review')::boolean, false) = $6 END"
        )
    };
}
const SHEETS: &str =
    concat!(sheets_of_project!(sheet_columns!()), " ORDER BY s.page_number, s.created_at, s.id LIMIT $7 OFFSET $8");
const SHEET_COUNT: &str = sheets_of_project!("count(*)");

async fn sheets(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let shown = Shown::read(&ctx)?;
    let PageQuery { limit, offset } = shown.page;
    let total: i64 = sqlx::query_scalar(SHEET_COUNT)
        .bind(project)
        .bind(shown.discipline)
        .bind(shown.revision)
        .bind(shown.document)
        .bind(shown.current_only)
        .bind(shown.needs_review)
        .fetch_one(&ctx.pool)
        .await?;
    let items: Vec<Sheet> = sqlx::query_as(SHEETS)
        .bind(project)
        .bind(shown.discipline)
        .bind(shown.revision)
        .bind(shown.document)
        .bind(shown.current_only)
        .bind(shown.needs_review)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut reply = Reply::json(&Page { items, total, offset, limit })?;
    reply.headers.push((HeaderName::from_static("x-total-count"), HeaderValue::from(total)));
    Ok(reply)
}

async fn disciplines(ctx: Ctx, _: Principal) -> Outcome {
    let names: Vec<String> = sqlx::query_scalar(
        "SELECT DISTINCT discipline FROM oe_documents_sheet \
          WHERE project_id = $1 AND discipline IS NOT NULL ORDER BY discipline",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&names)
}

const SHEET: &str = concat!("SELECT ", sheet_columns!(), " FROM oe_documents_sheet s WHERE s.id = $1");

async fn sheet(ctx: Ctx, user: Principal) -> Outcome {
    let key = ctx.id("sheet_id")?;
    let sheet: Option<Sheet> = sqlx::query_as(SHEET).bind(key).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let sheet = sheet.ok_or(REFUSED)?;
    reachable(&ctx, &user, &sheet.project_id.0).await?;
    Reply::json(&sheet)
}

/// Every sheet that the links between revisions join to this one, however far.
const CHAIN: &str = concat!(
    "WITH RECURSIVE chain (id, previous) AS ( \
         SELECT id, previous_version_id FROM oe_documents_sheet WHERE id = $1 \
         UNION SELECT n.id, n.previous_version_id FROM chain c \
               JOIN oe_documents_sheet n ON n.id = c.previous OR n.previous_version_id = c.id) \
     SELECT ",
    sheet_columns!(),
    " FROM oe_documents_sheet s WHERE s.id IN (SELECT id FROM chain) ORDER BY s.created_at, s.id"
);

/// How many revisions lie below each one. Links in a circle have no such number.
fn depths<'a>(links: &[(&'a str, Option<&'a str>)]) -> Option<HashMap<&'a str, usize>> {
    let previous: HashMap<&str, Option<&str>> = links.iter().copied().collect();
    let mut depths = HashMap::new();
    for &(id, _) in links {
        let (mut node, mut depth) = (id, 0);
        while let Some(below) = previous[node].filter(|below| previous.contains_key(below)) {
            depth += 1;
            if depth > links.len() {
                return None;
            }
            node = below;
        }
        depths.insert(id, depth);
    }
    Some(depths)
}

#[derive(Serialize)]
struct Versions<'a> {
    current: &'a Sheet,
    history: Vec<&'a Sheet>,
}

async fn versions(ctx: Ctx, user: Principal) -> Outcome {
    let key = ctx.id("sheet_id")?;
    open(&ctx, &user, "SELECT project_id FROM oe_documents_sheet WHERE id = $1", key).await?;
    let chain: Vec<Sheet> = sqlx::query_as(CHAIN).bind(key).fetch_all(&ctx.pool).await.map_err(failed)?;
    let links: Vec<_> = chain
        .iter()
        .map(|sheet| (sheet.id.0.as_str(), sheet.previous_version_id.as_ref().map(|id| id.0.as_str())))
        .collect();
    let depths = depths(&links).ok_or(Stop::Forward("revisions linked in a circle"))?;
    let current = chain.iter().find(|sheet| sheet.id.0 == key).ok_or(REFUSED)?;
    let mut history: Vec<&Sheet> = chain.iter().filter(|sheet| sheet.id.0 != key).collect();
    history.sort_by_key(|sheet| depths[sheet.id.0.as_str()]);
    Reply::json(&Versions { current, history })
}

/// The end of the links that is asked for: an element or a document, never both.
enum End<'a> {
    Element(&'a str),
    Document(&'a str),
}

impl<'a> End<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        match (ask::id(ctx, "element_id")?, ask::id(ctx, "document_id")?) {
            (Some(element), None) => Ok(Self::Element(element)),
            (None, Some(document)) => Ok(Self::Document(document)),
            _ => Err(REFUSED),
        }
    }
}

macro_rules! links_of {
    ($end:literal) => {
        concat!(
            "SELECT ",
            link_columns!(),
            " FROM oe_documents_bim_link l WHERE l.",
            $end,
            " = $1 ORDER BY l.created_at DESC"
        )
    };
}

#[derive(Serialize)]
struct Links {
    items: Vec<Link>,
    total: i64,
}

async fn bim_links(ctx: Ctx, user: Principal) -> Outcome {
    let (owner, links, key) = match End::read(&ctx)? {
        End::Element(key) => (
            "SELECT m.project_id FROM oe_bim_element e JOIN oe_bim_model m ON m.id = e.model_id WHERE e.id = $1",
            links_of!("bim_element_id"),
            key,
        ),
        End::Document(key) => {
            ("SELECT project_id FROM oe_documents_document WHERE id = $1", links_of!("document_id"), key)
        }
    };
    open(&ctx, &user, owner, key).await?;
    let items: Vec<Link> = sqlx::query_as(links).bind(key).fetch_all(&ctx.pool).await.map_err(failed)?;
    let total = number(items.len());
    Reply::json(&Links { items, total })
}

#[derive(Serialize, sqlx::FromRow)]
struct ShareLink {
    id: Id,
    token: String,
    url: String,
    scope: String,
    permission: String,
    label: Option<String>,
    requires_password: bool,
    expires_at: Option<String>,
    created_at: String,
    last_accessed_at: Option<String>,
    download_count: i32,
    revoked: bool,
}

const SHARE_LINKS: &str = concat!(
    "SELECT k.id, k.token, '/share/' || k.token AS url, k.scope, k.permission, k.label, \
     coalesce(k.password_hash, '') <> '' AS requires_password, ",
    moment!("k.expires_at"),
    " AS expires_at, ",
    moment!("k.created_at"),
    " AS created_at, ",
    moment!("k.last_accessed_at"),
    " AS last_accessed_at, k.download_count, k.revoked \
      FROM oe_documents_share_link k WHERE k.folder_id = $1 AND NOT k.revoked \
      ORDER BY k.created_at DESC LIMIT $2 OFFSET $3"
);

async fn share_links(ctx: Ctx, user: Principal) -> Outcome {
    let (PageQuery { limit, offset }, folder) = (page(&ctx, 500)?, ctx.id("folder_id")?);
    open(&ctx, &user, "SELECT project_id FROM oe_documents_folder WHERE id = $1", folder).await?;
    let total: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_documents_share_link WHERE folder_id = $1 AND NOT revoked")
            .bind(folder)
            .fetch_one(&ctx.pool)
            .await?;
    let items: Vec<ShareLink> =
        sqlx::query_as(SHARE_LINKS).bind(folder).bind(limit).bind(offset).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Page { items, total, offset, limit })
}

#[derive(Serialize, sqlx::FromRow)]
struct Event {
    id: Id,
    action: String,
    target_kind: Option<String>,
    target_id: Option<String>,
    guest_name: Option<String>,
    guest_email: Option<String>,
    created_at: String,
}

/// Python reads no more than the newest 500, and counts those.
const EVENTS: &str = concat!(
    "SELECT v.id, v.action, v.target_kind, v.target_id, v.guest_name, v.guest_email, ",
    moment!("v.created_at"),
    " AS created_at FROM oe_documents_share_link_event v WHERE v.link_id = $1 ORDER BY v.created_at DESC LIMIT 500"
);

async fn share_link_events(ctx: Ctx, user: Principal) -> Outcome {
    let (PageQuery { limit, offset }, link) = (page(&ctx, 500)?, ctx.id("link_id")?);
    open(&ctx, &user, "SELECT project_id FROM oe_documents_share_link WHERE id = $1", link).await?;
    let events: Vec<Event> = sqlx::query_as(EVENTS).bind(link).fetch_all(&ctx.pool).await.map_err(failed)?;
    let total = number(events.len());
    let rows = |count: i64| usize::try_from(count).unwrap_or(usize::MAX);
    let items = events.into_iter().skip(rows(offset)).take(rows(limit)).collect();
    Reply::json(&Page { items, total, offset, limit })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn revisions_by_their_links() {
        let found = depths(&[("c", Some("b")), ("a", Some("gone")), ("b", Some("a")), ("b2", Some("a"))]).unwrap();
        assert_eq!([found["a"], found["b"], found["b2"], found["c"]], [0, 1, 1, 2]);
        assert_eq!(depths(&[("a", Some("b")), ("b", Some("a"))]), None);
    }

    #[test]
    fn sizes() {
        assert_eq!([megabytes(0), megabytes(1_048_576), megabytes(1_363_149)], [0.0, 1.0, 1.3]);
    }
}
