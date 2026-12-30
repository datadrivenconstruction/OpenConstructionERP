//! Changes of the tags of a project and of the files they are on. Python keeps no history of these
//! and publishes no event.

use std::collections::HashSet;

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written,
    body::{id, list, one_of, stripped},
    moment, new_id, projects,
    stored::failed,
};
use serde::Serialize;
use serde_json::Value;

use super::Tag;

const CATEGORIES: [&str; 4] = ["discipline", "phase", "package", "custom"];
const FILE_KINDS: [&str; 8] = ["document", "photo", "sheet", "bim_model", "dwg_drawing", "takeoff", "report", "markup"];
const PLAIN_COLOR: &str = "#94a3b8";
const NO_TAG: &str = "Tag not found";
/// Name, category and colour of the tags every project may start with.
const DEFAULT_TAGS: [(&str, &str, &str); 8] = [
    ("Architecture", "discipline", "#3b82f6"),
    ("Structural", "discipline", "#ef4444"),
    ("MEP", "discipline", "#f59e0b"),
    ("Civil", "discipline", "#10b981"),
    ("Design", "phase", "#6366f1"),
    ("Procurement", "phase", "#8b5cf6"),
    ("Construction", "phase", "#f97316"),
    ("Closeout", "phase", "#64748b"),
];

pub fn declare(module: Module) -> Module {
    let create = Access::ProjectInBody { permission: Some("file_tags.write"), rule: Rule::Shared };
    let of_project = Access::Project { permission: Some("file_tags.write"), rule: Rule::Shared };
    let change = Access::NoProject {
        permission: Some("file_tags.write"),
        reason: "the handler checks the project the query names",
    };
    let assign = Access::NoProject {
        permission: Some("file_tags.assign"),
        reason: "the handler checks the project the query names",
    };
    module
        .write_body("create_project_tag", Method::POST, "/api/v1/file-tags/", create, State::On, create_tag)
        .write_body("update_project_tag", Method::PATCH, "/api/v1/file-tags/{tag_id}/", change, State::On, update_tag)
        .write("delete_project_tag", Method::DELETE, "/api/v1/file-tags/{tag_id}/", change, State::On, delete_tag)
        .write_body(
            "assign_tag_route",
            Method::POST,
            "/api/v1/file-tags/{tag_id}/assign/",
            assign,
            State::On,
            assign_tag,
        )
        .write_body(
            "unassign_tag_route",
            Method::POST,
            "/api/v1/file-tags/{tag_id}/unassign/",
            assign,
            State::On,
            unassign_tag,
        )
        .write(
            "seed_default_route",
            Method::POST,
            "/api/v1/file-tags/seed-defaults/",
            of_project,
            State::On,
            seed_defaults,
        )
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("Python writes no history for file tags");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

fn refused(status: StatusCode, detail: &str) -> Stop {
    Refusal::new(status, detail).into()
}

const TAG: &str = concat!(
    "SELECT t.id, t.project_id, t.name, t.display_name, t.color, t.category, ",
    moment!("t.created_at"),
    " AS created_at, ",
    moment!("t.updated_at"),
    " AS updated_at, t.created_by_id, ",
    "(SELECT count(*) FROM oe_file_tag_assignment a WHERE a.tag_id = t.id) AS assignment_count ",
    "FROM oe_file_tag t WHERE t.id = $1"
);

async fn tag(change: &mut Change, id: &str) -> Result<Tag, Stop> {
    sqlx::query_as(TAG).bind(id).fetch_one(change.db()).await.map_err(failed)
}

/// The tag of the path, in the project of the query, locked until the change ends.
async fn lock<'a>(ctx: &'a Ctx, user: &Principal, change: &mut Change, absent: bool) -> Result<&'a str, Stop> {
    let project = ctx.project()?;
    projects::check(&ctx.pool, project, user, Rule::Shared).await?;
    let id = ctx.id("tag_id")?;
    let found: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_file_tag WHERE id = $1 AND project_id = $2 FOR UPDATE")
            .bind(id)
            .bind(project)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    if found.is_some() {
        return Ok(id);
    }
    let detail = if absent { format!("Tag {id} not found in project {project}") } else { NO_TAG.to_owned() };
    Err(refused(StatusCode::NOT_FOUND, &detail))
}

async fn insert(
    change: &mut Change,
    project: &str,
    name: &str,
    display: &str,
    color: &str,
    category: Option<&str>,
    by: &str,
) -> Result<String, Stop> {
    let row_id = new_id();
    sqlx::query(
        "INSERT INTO oe_file_tag (id, created_at, updated_at, project_id, name, display_name, color, category, \
         created_by_id) SELECT $1, t, t, $2, $3, $4, $5, $6, $7 FROM clock_timestamp() t",
    )
    .bind(&row_id)
    .bind(project)
    .bind(name)
    .bind(display)
    .bind(color)
    .bind(category)
    .bind(by)
    .execute(change.db())
    .await
    .map_err(failed)?;
    Ok(row_id)
}

async fn named(change: &mut Change, project: &str, name: &str) -> Result<Option<String>, Stop> {
    sqlx::query_scalar("SELECT id FROM oe_file_tag WHERE project_id = $1 AND name = $2")
        .bind(project)
        .bind(name)
        .fetch_optional(change.db())
        .await
        .map_err(failed)
}

/// `slugify`
fn slug(text: &str) -> String {
    let lower = text.to_lowercase();
    let words: Vec<&str> = lower
        .split(|c: char| !(c.is_ascii_lowercase() || c.is_ascii_digit()))
        .filter(|word| !word.is_empty())
        .collect();
    if words.is_empty() { "tag".to_owned() } else { words.join("_") }
}

/// `#abc` or `#aabbcc`, stored lowercase and in the long form.
fn color(value: &Value) -> Option<String> {
    let text = stripped(0, 7)(value)?;
    let hex = text.strip_prefix('#')?;
    if !matches!(hex.len(), 3 | 6) || !hex.bytes().all(|b| b.is_ascii_hexdigit()) {
        return None;
    }
    let long: String = if hex.len() == 3 { hex.chars().flat_map(|c| [c, c]).collect() } else { hex.to_owned() };
    Some(format!("#{}", long.to_ascii_lowercase()))
}

struct NewTag {
    project: String,
    name: String,
    display: String,
    color: String,
    category: Option<String>,
}

impl Input for NewTag {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let project = fields.get("project_id", id)?.required()?;
        let display = fields.get("display_name", stripped(1, 128))?.required()?;
        let sent = fields.get("name", stripped(0, 64))?.optional().filter(|name| !name.is_empty());
        let name = slug(&sent.unwrap_or_else(|| slug(&display)));
        if name.len() > 64 {
            return Err(Stop::Forward("a name the column does not take"));
        }
        Ok(Self {
            project,
            name,
            display,
            color: fields.get("color", color)?.or(PLAIN_COLOR.to_owned())?,
            category: fields.get("category", one_of(&CATEGORIES))?.optional(),
        })
    }
}

async fn create_tag(_: Ctx, user: Principal, new: NewTag, mut change: Change) -> Result<Written, Stop> {
    if named(&mut change, &new.project, &new.name).await?.is_some() {
        let detail = format!("Tag '{}' already exists in this project", new.name);
        return Err(refused(StatusCode::CONFLICT, &detail));
    }
    let row_id =
        insert(&mut change, &new.project, &new.name, &new.display, &new.color, new.category.as_deref(), &user.id)
            .await?;
    let reply = Reply::json(&tag(&mut change, &row_id).await?)?.created();
    done(change, reply)
}

struct TagPatch {
    display: Option<String>,
    color: Option<String>,
    category: Option<String>,
}

impl Input for TagPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            display: fields.get("display_name", stripped(1, 128))?.optional(),
            color: fields.get("color", color)?.optional(),
            category: fields.get("category", one_of(&CATEGORIES))?.optional(),
        })
    }
}

async fn update_tag(ctx: Ctx, user: Principal, new: TagPatch, mut change: Change) -> Result<Written, Stop> {
    let id = lock(&ctx, &user, &mut change, false).await?;
    let row = tag(&mut change, id).await?;
    let mut update = Update::new("oe_file_tag");
    if let Some(display) = new.display {
        update.set("display_name", &row.display_name, display);
    }
    if let Some(color) = new.color {
        update.set("color", &row.color, color);
    }
    if let Some(category) = new.category {
        update.set("category", &row.category, Some(category));
    }
    update.run(id, change.db()).await?;
    let reply = Reply::json(&tag(&mut change, id).await?)?;
    done(change, reply)
}

/// The assignments go with the tag, by the foreign key.
async fn delete_tag(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = lock(&ctx, &user, &mut change, false).await?;
    sqlx::query("DELETE FROM oe_file_tag WHERE id = $1").bind(id).execute(change.db()).await.map_err(failed)?;
    done(change, Reply::nothing())
}

struct Files {
    kind: String,
    files: Vec<String>,
}

impl Input for Files {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let file = |value: &Value| value.as_str().filter(|text| text.chars().count() <= 64).map(str::to_owned);
        let kind = fields.get("file_kind", one_of(&FILE_KINDS))?.required()?;
        let files = fields.get("file_ids", list(1, 500, file))?.required()?;
        // Python counts a repeated id its own way.
        if files.iter().collect::<HashSet<_>>().len() != files.len() {
            return Err(Stop::Forward("a file named twice"));
        }
        Ok(Self { kind, files })
    }
}

#[derive(Serialize)]
struct Done<'a> {
    tag_id: &'a str,
    file_kind: &'a str,
    requested: usize,
    changed: usize,
    already_done: usize,
}

async fn assign_tag(ctx: Ctx, user: Principal, new: Files, mut change: Change) -> Result<Written, Stop> {
    let id = lock(&ctx, &user, &mut change, true).await?;
    let there: Vec<String> = sqlx::query_scalar(
        "SELECT file_id FROM oe_file_tag_assignment WHERE tag_id = $1 AND file_kind = $2 AND file_id = ANY($3)",
    )
    .bind(id)
    .bind(&new.kind)
    .bind(&new.files)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let there: HashSet<String> = there.into_iter().collect();
    let (ids, files): (Vec<String>, Vec<&str>) =
        new.files.iter().filter(|file| !there.contains(*file)).map(|file| (new_id(), file.as_str())).unzip();
    sqlx::query(
        "WITH c AS MATERIALIZED (SELECT clock_timestamp() AS t) \
         INSERT INTO oe_file_tag_assignment (id, created_at, updated_at, tag_id, file_kind, file_id, assigned_at, \
         assigned_by_id) SELECT x.id, c.t, c.t, $3, $4, x.file, c.t, $5 \
         FROM c, unnest($1::text[], $2::text[]) AS x (id, file)",
    )
    .bind(&ids)
    .bind(&files)
    .bind(id)
    .bind(&new.kind)
    .bind(&user.id)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&Done {
        tag_id: id,
        file_kind: &new.kind,
        requested: new.files.len(),
        changed: files.len(),
        already_done: new.files.len() - files.len(),
    })?;
    done(change, reply)
}

async fn unassign_tag(ctx: Ctx, user: Principal, new: Files, mut change: Change) -> Result<Written, Stop> {
    let id = lock(&ctx, &user, &mut change, true).await?;
    let removed: Vec<String> = sqlx::query_scalar(
        "DELETE FROM oe_file_tag_assignment WHERE tag_id = $1 AND file_kind = $2 AND file_id = ANY($3) RETURNING id",
    )
    .bind(id)
    .bind(&new.kind)
    .bind(&new.files)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&Done {
        tag_id: id,
        file_kind: &new.kind,
        requested: new.files.len(),
        changed: removed.len(),
        already_done: new.files.len() - removed.len(),
    })?;
    done(change, reply)
}

#[derive(Serialize)]
struct Seeded<'a> {
    project_id: &'a str,
    created: usize,
    existing: usize,
    total: usize,
    tags: Vec<Tag>,
}

async fn seed_defaults(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let mut created = 0;
    let mut tags = Vec::with_capacity(DEFAULT_TAGS.len());
    for (display, category, color) in DEFAULT_TAGS {
        let name = slug(display);
        let row_id = if let Some(row_id) = named(&mut change, project, &name).await? {
            row_id
        } else {
            created += 1;
            insert(&mut change, project, &name, display, color, Some(category), &user.id).await?
        };
        tags.push(tag(&mut change, &row_id).await?);
    }
    let reply =
        Reply::json(&Seeded { project_id: project, created, existing: tags.len() - created, total: tags.len(), tags })?;
    done(change, reply)
}
