//! Document tables: the column mappings saved for a project, read and changed. Table sets are read with the file
//! checks of the documents module, and the workbooks are files, so those stay in Python.

mod write;

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment};
use serde_json::{Value, json};

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("document_tables.read"), rule: Rule::Shared };
    let module = Module::new("document_tables")
        .get("mappings", "/api/v1/document-tables/mappings/", of_project, State::On, mappings)
        .reading(|ctx| Window::read(ctx).map(drop));
    write::routes(module)
}

struct Window<'a> {
    target: Option<&'a str>,
    offset: i64,
    limit: i64,
}

impl<'a> Window<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            target: ask::one_of(ctx, "target", &["boq", "requirements", "procurement"])?,
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 500)?.unwrap_or(500),
        })
    }
}

async fn mappings(ctx: Ctx, _user: Principal) -> Outcome {
    let window = Window::read(&ctx)?;
    // The flag says whether every header in the map is a text, as Python requires.
    let rows: Vec<(String, bool)> = sqlx::query_as(concat!(
        "SELECT json_build_object('id', t.id, 'project_id', t.project_id, 'name', t.name, 'target', t.target, ",
        "'column_map', t.column_map, 'created_at', ",
        moment!("t.created_at"),
        ")::text, CASE WHEN json_typeof(t.column_map::json) = 'object' THEN NOT EXISTS ",
        "(SELECT 1 FROM json_each(t.column_map::json) e WHERE json_typeof(e.value) <> 'string') ELSE false END ",
        "FROM oe_document_tables_mapping t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.target = $2) ",
        "ORDER BY t.name"
    ))
    .bind(ctx.project()?)
    .bind(window.target)
    .fetch_all(&ctx.pool)
    .await?;
    let total = rows.len();
    let items = rows
        .into_iter()
        .skip(usize::try_from(window.offset).unwrap_or(usize::MAX))
        .take(usize::try_from(window.limit).unwrap_or(0))
        .map(|(body, sound)| {
            let read = sound.then(|| serde_json::from_str::<Value>(&body).ok()).flatten();
            read.ok_or(Stop::Forward("a mapping that Python reads its own way"))
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&json!({"items": items, "total": total, "offset": window.offset, "limit": window.limit}))
}
