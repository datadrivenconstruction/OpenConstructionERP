//! Design management: who receives which drawings of a project, and what its country says about the
//! reports of the catalogue.

mod write;

mod completeness;
mod left;
mod numbering;
mod numbers;
mod options;
mod release_rules;
mod wbs;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop,
    catalogues::{self, Named, Pin},
    stored::{Id, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, PgConnection};

const NAMED: Named = Named { module: "design_management", prefix: "design.errors" };

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("design.read"), rule: Rule::Shared };
    releases::routes(sheets::routes(numbers::routes(options::routes(wbs::routes(registers::routes(write::routes(
        Module::new("design_management"),
    )))))))
    .write_body(
        "wbs_close",
        Method::POST,
        "/api/v1/design-management/projects/{project_id}/wbs/{node_id}/close",
        Access::Project { permission: Some("design.edit"), rule: Rule::Shared },
        State::On,
        left::close_node,
    )
    .get(
        "dist_list",
        "/api/v1/design-management/projects/{project_id}/distribution-rules",
        of_project,
        State::On,
        distribution_rules,
    )
    .get(
        "report_hints",
        "/api/v1/design-management/projects/{project_id}/catalogue/hints",
        of_project,
        State::On,
        report_hints,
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

mod registers;
mod releases;
mod sheets;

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
struct Page<T> {
    items: Vec<T>,
    total: usize,
    offset: usize,
    limit: usize,
}

async fn distribution_rules(ctx: Ctx, _: Principal) -> Outcome {
    let items: Vec<Distribution> =
        sqlx::query_as(RULES).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    page(items)
}

fn page<T: Serialize>(items: Vec<T>) -> Outcome {
    let total = items.len();
    Reply::json(&Page { items, total, offset: 0, limit: total })
}

#[derive(Serialize)]
struct Hint {
    kind_code: Value,
    region: Value,
    text_key: Value,
    condition_key: Value,
    source_url: Value,
    review_status: Value,
}

#[derive(FromRow)]
struct Setup {
    #[sqlx(flatten)]
    pin: Pin,
    country: String,
    region: String,
}

/// What the pinned reports say for the country of the project, and for its region where it has one.
async fn report_hints(ctx: Ctx, _: Principal) -> Outcome {
    let setup: Option<Setup> = sqlx::query_as(
        "SELECT s.reports_source AS catalogue_source, s.reports_id AS catalogue_id, \
                s.reports_version AS catalogue_version, coalesce(p.country_code, '') AS country, \
                coalesce(p.subdivision_code, '') AS region \
           FROM oe_design_setup s JOIN oe_projects_project p ON p.id = s.project_id WHERE s.project_id = $1",
    )
    .bind(ctx.project()?)
    .fetch_optional(&ctx.pool)
    .await?;
    let setup = setup.ok_or_else(|| NAMED.not_found(&ctx, "setup_missing"))?;
    let (country, region) = (setup.country.to_uppercase(), setup.region.to_uppercase());
    let body = catalogues::pinned(&ctx, "design_reports", &setup.pin, NAMED)?;
    let list = |value: Option<&Value>| value.and_then(Value::as_array).cloned().unwrap_or_default();
    let mut hints = Vec::new();
    for kind in list(body.get("report_kinds")) {
        for rule in list(kind.get("country_rules")) {
            let text = |name| rule.get(name).and_then(Value::as_str).unwrap_or_default();
            let elsewhere = !region.is_empty() && !region.ends_with(text("region"));
            if text("country") != country || elsewhere {
                continue;
            }
            let field = |name| rule.get(name).cloned().unwrap_or_default();
            hints.push(Hint {
                kind_code: kind.get("code").cloned().unwrap_or_default(),
                region: field("region"),
                text_key: field("text_key"),
                condition_key: field("condition_key"),
                source_url: field("source_url"),
                review_status: field("review_status"),
            });
        }
    }
    page(hints)
}
