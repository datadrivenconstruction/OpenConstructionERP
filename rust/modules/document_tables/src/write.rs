//! The writes on saved column mappings for tables read from a document. Every refusal is left to Python to word.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Written,
    body::{id, one_of, record, stripped},
    json, moment, new_id, projects,
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};

const SILENT: (History, Events) = (History::Silent("Python keeps none"), Events::Silent("and publishes no event"));

/// The fields of a target that a column can be mapped to.
const TARGETS: [(&str, &[&str]); 3] = [
    ("boq", &["ordinal", "description", "unit", "quantity", "unit_rate"]),
    ("requirements", &["entity", "attribute", "constraint_type", "constraint_value", "unit", "category", "source_ref"]),
    ("procurement", &["description", "unit", "quantity", "unit_rate"]),
];

pub(crate) fn routes(module: Module) -> Module {
    let in_project = Access::ProjectInBody { permission: Some("document_tables.create"), rule: Rule::Shared };
    let mapping = Access::NoProject {
        permission: Some("document_tables.delete"),
        reason: "the handler checks the project of the mapping",
    };
    module
        .write_body(
            "save_mapping",
            Method::POST,
            "/api/v1/document-tables/mappings/",
            in_project,
            State::On,
            save_mapping,
        )
        .write(
            "delete_mapping",
            Method::DELETE,
            "/api/v1/document-tables/mappings/{template_id}",
            mapping,
            State::On,
            delete_mapping,
        )
}

struct Mapping {
    project: String,
    name: String,
    target: String,
    columns: Map<String, Value>,
}

impl Input for Mapping {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["project_id", "name", "target", "column_map"])?;
        let target = fields.get("target", one_of(&["boq", "requirements", "procurement"]))?.required()?;
        let columns = fields.get("column_map", record)?.or(Map::new())?;
        let allowed = TARGETS.iter().find(|(name, _)| *name == target).map_or(&[][..], |(_, fields)| *fields);
        // `{field of the target: header of the table}`, both stripped by the schema.
        let sure = columns.iter().all(|(field, header)| {
            allowed.contains(&field.as_str())
                && header.as_str().is_some_and(|header| header.trim() == header && py_strip(header) == header)
        });
        if !sure {
            return Err(Stop::Forward("a column Python may refuse or strip"));
        }
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            target,
            columns,
        })
    }
}

#[derive(Serialize)]
struct Saved {
    id: String,
    project_id: String,
    name: String,
    target: String,
    column_map: Map<String, Value>,
    created_at: String,
}

async fn save_mapping(_: Ctx, user: Principal, new: Mapping, mut change: Change) -> Result<Written, Stop> {
    let old: Option<(String, String, String)> = sqlx::query_as(concat!(
        "SELECT t.id, t.column_map::text, ",
        moment!("t.created_at"),
        " FROM oe_document_tables_mapping t WHERE t.project_id = $1 AND t.target = $2 AND t.name = $3 FOR UPDATE"
    ))
    .bind(&new.project)
    .bind(&new.target)
    .bind(&new.name)
    .fetch_optional(change.db())
    .await?;
    let columns = json::dumps(&Value::Object(new.columns.clone()));
    let (id, created_at) = if let Some((id, stored, created_at)) = old {
        let stored: Option<Map<String, Value>> = serde_json::from_str(&stored).ok();
        if stored.as_ref() != Some(&new.columns) {
            sqlx::query(
                "UPDATE oe_document_tables_mapping SET column_map = $2::text::json, updated_at = clock_timestamp() \
                 WHERE id = $1",
            )
            .bind(&id)
            .bind(&columns)
            .execute(change.db())
            .await?;
        }
        (id, created_at)
    } else {
        let id = new_id();
        let created: Option<String> = sqlx::query_scalar(concat!(
            "INSERT INTO oe_document_tables_mapping AS t \
             (id, created_at, updated_at, project_id, name, target, column_map, created_by) \
             SELECT $1, now, now, $2, $3, $4, $5::text::json, $6 FROM clock_timestamp() now \
             ON CONFLICT DO NOTHING RETURNING ",
            moment!("t.created_at")
        ))
        .bind(&id)
        .bind(&new.project)
        .bind(&new.name)
        .bind(&new.target)
        .bind(&columns)
        .bind(&user.id)
        .fetch_optional(change.db())
        .await?;
        (id, created.ok_or(Stop::Forward("saved by another request"))?)
    };
    let saved =
        Saved { id, project_id: new.project, name: new.name, target: new.target, column_map: new.columns, created_at };
    let reply = Reply::json(&saved)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

async fn delete_mapping(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("template_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_document_tables_mapping WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or(Stop::Forward("no such mapping"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_document_tables_mapping WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::empty(), SILENT.0, SILENT.1))
}
