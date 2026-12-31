//! Markups: the stamp templates, the reads of `reads`, the changes of `write` and `changes`. The
//! list of scales, removing a markup and binding one to a bill stay in Python.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, ask, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;

mod changes;
mod reads;
mod write_more;

#[must_use]
pub fn module() -> Module {
    let module = write_more::routes(Module::new("markups")).get(
        "list_stamp_templates",
        "/api/v1/markups/stamps/templates/",
        Access::NoProject { permission: None, reason: "the project is optional and checked when named" },
        State::On,
        list_stamp_templates,
    );
    changes::routes(reads::routes(write::routes(module)))
}

#[derive(Serialize, FromRow)]
struct Stamp {
    id: Id,
    project_id: Option<Id>,
    owner_id: String,
    name: String,
    category: String,
    text: String,
    color: String,
    background_color: Option<String>,
    icon: Option<String>,
    include_date: bool,
    include_name: bool,
    is_active: bool,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! stamp {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.project_id, t.owner_id, t.name, t.category, t.text, t.color, t.background_color, ",
            "t.icon, t.include_date, t.include_name, t.is_active, t.metadata::text AS metadata, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at FROM oe_markups_stamp_template t ",
            $rest
        )
    };
}

mod write;

async fn list_stamp_templates(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?;
    if let Some(project) = project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    // Without a project Python's comparison becomes `IS NULL`: every template of no project.
    let rows: Vec<Stamp> = sqlx::query_as(stamp!(
        "WHERE t.is_active AND ((t.category = 'predefined' AND t.project_id IS NULL) \
         OR t.project_id IS NOT DISTINCT FROM $1) ORDER BY t.category, t.name, t.id"
    ))
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}
