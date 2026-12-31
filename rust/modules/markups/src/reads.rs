//! The markups of a project: the list, one of them, its comments and the counts.

use std::collections::BTreeMap;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, party, projects,
    stored::{Fraction, Id, Record, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use sqlx::FromRow;

const UNSURE: Stop = Stop::Forward("Python words or reads this");

#[derive(Serialize, FromRow)]
pub(crate) struct Markup {
    id: Id,
    project_id: Id,
    document_id: Option<String>,
    file_version_id: Option<Id>,
    page: i32,
    r#type: String,
    geometry: Stored<Record>,
    text: Option<String>,
    color: String,
    line_width: i32,
    opacity: Fraction,
    author_id: String,
    #[sqlx(skip)]
    author_name: Option<String>,
    assignee_id: Option<Id>,
    status: String,
    label: Option<String>,
    pub(crate) measurement_value: Option<String>,
    measurement_unit: Option<String>,
    stamp_template_id: Option<Id>,
    linked_boq_position_id: Option<String>,
    layer: String,
    metadata: Stored<Record>,
    created_by: String,
    created_at: String,
    updated_at: String,
    /// The rules run when a markup is written; a read carries none.
    #[sqlx(skip)]
    warnings: [(); 0],
}

macro_rules! markups {
    ($rest:literal) => {
        concat!(
            "SELECT m.id, m.project_id, m.document_id, m.file_version_id, m.page, m.type, ",
            "m.geometry::text AS geometry, m.text, m.color, m.line_width, m.opacity::float8 AS opacity, ",
            "m.author_id, m.assignee_id, m.status, m.label, m.measurement_value::text AS measurement_value, ",
            "m.measurement_unit, m.stamp_template_id, m.linked_boq_position_id, m.layer, ",
            "m.metadata::text AS metadata, m.created_by, ",
            oe_core::moment!("m.created_at"),
            " AS created_at, ",
            oe_core::moment!("m.updated_at"),
            " AS updated_at FROM oe_markups_markup m WHERE ",
            $rest
        )
    };
}

pub(crate) use markups;

pub fn routes(module: Module) -> Module {
    let by_query = Access::NoProject { permission: None, reason: "the handler checks the project asked for" };
    let by_markup =
        Access::NoProject { permission: None, reason: "the handler checks the project the markup belongs to" };
    module
        .get("list_markups", "/api/v1/markups/", by_query, State::On, list)
        .reading(|ctx| asked(ctx).map(drop))
        .get("get_summary", "/api/v1/markups/summary/", by_query, State::On, summary)
        .get("get_markup", "/api/v1/markups/{markup_id}", by_markup, State::On, get)
        .get("list_markup_comments", "/api/v1/markups/{markup_id}/comments/", by_markup, State::On, comments)
}

/// Names the person each markup is attributed to: `created_by`, else `author_id`.
pub(crate) async fn attributed(ctx: &Ctx, rows: &mut [Markup]) -> Result<(), Stop> {
    let holder = |row: &Markup| {
        [&row.created_by, &row.author_id].into_iter().map(|v| py_strip(v)).find(|v| !v.is_empty()).map(str::to_owned)
    };
    let held: Vec<Option<String>> = rows.iter().map(holder).collect();
    let names = party::names(&ctx.pool, held.iter().flatten().map(String::as_str)).await?;
    for (row, held) in rows.iter_mut().zip(held) {
        row.author_name = held.and_then(|id| names.get(&id).cloned());
    }
    Ok(())
}

struct Asked<'a> {
    project: &'a str,
    document: Option<&'a str>,
    page: Option<i64>,
    kind: Option<&'a str>,
    status: Option<&'a str>,
    layer: Option<&'a str>,
    assignee: Option<&'a str>,
    unassigned: bool,
    words: Option<&'a str>,
    offset: i64,
    limit: i64,
}

fn asked(ctx: &Ctx) -> Result<Asked<'_>, Stop> {
    let any = |name| ask::text(ctx, name, 0, usize::MAX);
    let older = ask::whole(ctx, "page", 1, i64::from(i32::MAX))?;
    let assignee = ask::id(ctx, "assignee_id")?;
    Ok(Asked {
        project: ask::id(ctx, "project_id")?.ok_or(UNSURE)?,
        document: any("document_id")?,
        page: ask::whole(ctx, "document_page", 1, i64::from(i32::MAX))?.or(older),
        kind: any("type")?,
        status: any("status")?,
        layer: any("layer")?,
        assignee,
        unassigned: ask::flag(ctx, "unassigned")?.unwrap_or(false) && assignee.is_none(),
        words: any("query")?.filter(|words| !words.is_empty()),
        offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
        limit: ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50),
    })
}

async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let asked = asked(&ctx)?;
    projects::check(&ctx.pool, asked.project, &user, Rule::Shared).await?;
    let mut rows: Vec<Markup> = if let Some(words) = asked.words {
        // A search takes no other filter and is not paged.
        sqlx::query_as(markups!(
            "m.project_id = $1 AND (m.label ILIKE $2 OR m.text ILIKE $2) ORDER BY m.created_at DESC"
        ))
        .bind(asked.project)
        .bind(format!("%{words}%"))
        .fetch_all(&ctx.pool)
        .await
    } else {
        sqlx::query_as(markups!(
            "m.project_id = $1 AND ($2::text IS NULL OR m.document_id = $2) AND ($3::bigint IS NULL OR m.page = $3) \
             AND ($4::text IS NULL OR m.type = $4) AND ($5::text IS NULL OR m.status = $5) \
             AND ($6::text IS NULL OR m.layer = $6) AND (NOT $7 OR m.assignee_id IS NULL) \
             AND ($8::text IS NULL OR m.assignee_id = $8) ORDER BY m.created_at DESC OFFSET $9 LIMIT $10"
        ))
        .bind(asked.project)
        .bind(asked.document)
        .bind(asked.page)
        .bind(asked.kind)
        .bind(asked.status)
        .bind(asked.layer)
        .bind(asked.unassigned)
        .bind(asked.assignee)
        .bind(asked.offset)
        .bind(asked.limit)
        .fetch_all(&ctx.pool)
        .await
    }
    .map_err(failed)?;
    attributed(&ctx, &mut rows).await?;
    Reply::json(&rows)
}

/// The markup of the path, after its project is checked.
async fn found(ctx: &Ctx, user: &Principal) -> Result<Markup, Stop> {
    let row: Option<Markup> = sqlx::query_as(markups!("m.id = $1"))
        .bind(ctx.id("markup_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let row = row.ok_or(UNSURE)?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    Ok(row)
}

async fn get(ctx: Ctx, user: Principal) -> Outcome {
    let mut rows = [found(&ctx, &user).await?];
    attributed(&ctx, &mut rows).await?;
    Reply::json(&rows[0])
}

#[derive(Serialize, FromRow)]
struct Comment {
    id: Id,
    markup_id: Id,
    user_id: String,
    body: String,
    created_at: String,
    updated_at: String,
}

async fn comments(ctx: Ctx, user: Principal) -> Outcome {
    let parent = found(&ctx, &user).await?;
    let rows: Vec<Comment> = sqlx::query_as(concat!(
        "SELECT c.id, c.markup_id, c.user_id, c.body, ",
        moment!("c.created_at"),
        " AS created_at, ",
        moment!("c.updated_at"),
        " AS updated_at FROM oe_markups_comment c WHERE c.markup_id = $1 ORDER BY c.created_at ASC"
    ))
    .bind(&parent.id.0)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

async fn summary(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?.ok_or(UNSURE)?;
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    let counted: Vec<(String, String, i64)> = sqlx::query_as(
        "SELECT type, status, count(*) FROM oe_markups_markup WHERE project_id = $1 GROUP BY type, status",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let (mut by_type, mut by_status, mut total) = (BTreeMap::new(), BTreeMap::new(), 0);
    for (kind, status, count) in counted {
        *by_type.entry(kind).or_insert(0) += count;
        *by_status.entry(status).or_insert(0) += count;
        total += count;
    }
    Reply::json(&serde_json::json!({"total_markups": total, "by_type": by_type, "by_status": by_status}))
}
