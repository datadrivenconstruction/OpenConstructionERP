//! Design management: who receives which drawings of a project.

mod write;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop,
    stored::{Id, Stored, failed},
};
use serde::Serialize;
use sqlx::{FromRow, PgConnection};

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("design.read"), rule: Rule::Shared };
    write::routes(Module::new("design_management")).get(
        "dist_list",
        "/api/v1/design-management/projects/{project_id}/distribution-rules",
        of_project,
        State::On,
        distribution_rules,
    )
}

/// A column as `datetime.isoformat()` writes it.
macro_rules! isoformat {
    ($column:literal) => {
        concat!(
            "replace(to_char(",
            $column,
            r#" AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"+00:00"'), '.000000+00:00', '+00:00')"#
        )
    };
}

#[derive(Serialize, FromRow)]
struct Distribution {
    project_id: Id,
    recipient_list_id: Option<Id>,
    recipient_role_id: Option<Id>,
    discipline_codes: Stored<Vec<String>>,
    form_codes: Stored<Vec<String>>,
    phase_codes: Stored<Vec<String>>,
    wbs_node_ids: Stored<Vec<String>>,
    min_suitability: Option<String>,
    purpose: String,
    format: String,
    copies_paper: i32,
    ack_required: bool,
    active: bool,
    id: Id,
    created_at: String,
    updated_at: String,
}

/// `SELECT` of rules from `t`, with what follows it.
macro_rules! rules {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, ",
            isoformat!("t.created_at"),
            " AS created_at, ",
            isoformat!("t.updated_at"),
            " AS updated_at, t.project_id, t.recipient_list_id, t.recipient_role_id, \
     t.discipline_codes::text AS discipline_codes, t.form_codes::text AS form_codes, \
     t.phase_codes::text AS phase_codes, t.wbs_node_ids::text AS wbs_node_ids, t.min_suitability, t.purpose, \
     t.format, t.copies_paper, t.ack_required, t.active \
     FROM oe_design_dist_rule t ",
            $tail
        )
    };
}

const RULES: &str = rules!("WHERE t.project_id = $1 ORDER BY t.created_at");

/// One rule, as a change answers it.
async fn distribution(db: &mut PgConnection, id: &str) -> Result<Reply, Stop> {
    let row: Distribution = sqlx::query_as(rules!("WHERE t.id = $1")).bind(id).fetch_one(db).await.map_err(failed)?;
    Reply::json(&row)
}

#[derive(Serialize)]
struct Page {
    items: Vec<Distribution>,
    total: usize,
    offset: usize,
    limit: usize,
}

async fn distribution_rules(ctx: Ctx, _: Principal) -> Outcome {
    let items: Vec<Distribution> =
        sqlx::query_as(RULES).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    let total = items.len();
    Reply::json(&Page { items, total, offset: 0, limit: total })
}
