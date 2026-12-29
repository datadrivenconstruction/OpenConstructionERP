//! Procurement concept: what the link pickers of a package offer. The concept itself is judged
//! against shipped catalogues and stays in Python.

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, text::id};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("procurement_concept.read"), rule: Rule::Shared };
    Module::new("procurement_concept")
        .get(
            "cost_refs",
            "/api/v1/procurement-concept/projects/{project_id}/cost-refs",
            of_project,
            State::On,
            cost_refs,
        )
        .get(
            "tender_packages",
            "/api/v1/procurement-concept/projects/{project_id}/tender-packages",
            of_project,
            State::On,
            tender_packages,
        )
}

#[derive(Serialize)]
struct Listed<T> {
    items: Vec<T>,
    total: usize,
    offset: usize,
    limit: usize,
}

fn all<T: Serialize>(items: Vec<T>) -> Outcome {
    let total = items.len();
    Reply::json(&Listed { items, total, offset: 0, limit: total })
}

#[derive(Serialize, sqlx::FromRow)]
struct CostRef {
    kind: String,
    id: String,
    code: String,
    title: String,
    boq_id: String,
    boq_name: String,
    positions: i64,
}

/// The section headers of the project's bills, each with the number of positions under it.
const COST_REFS: &str = "\
    WITH sections AS ( \
        SELECT p.id, p.ordinal, p.description, p.boq_id, p.sort_order, b.name \
          FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id \
         WHERE b.project_id = $1 AND lower(trim(p.unit)) IN ('', 'section')), \
    children AS ( \
        SELECT parent_id, count(*) AS n FROM oe_boq_position \
         WHERE parent_id IN (SELECT id FROM sections) GROUP BY parent_id) \
    SELECT 'boq_section' AS kind, s.id, s.ordinal AS code, s.description AS title, s.boq_id, s.name AS boq_name, \
           coalesce(c.n, 0) AS positions \
      FROM sections s LEFT JOIN children c ON c.parent_id = s.id \
     ORDER BY s.name, s.sort_order, s.ordinal";

async fn cost_refs(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<CostRef> = sqlx::query_as(COST_REFS).bind(ctx.project()?).fetch_all(&ctx.pool).await?;
    for row in &rows {
        id(row.id.clone())?;
        id(row.boq_id.clone())?;
    }
    all(rows)
}

#[derive(sqlx::FromRow)]
struct TenderRow {
    id: String,
    name: String,
    status: String,
    deadline: Option<String>,
    linked_package_id: Option<String>,
    linked_package_code: Option<String>,
}

#[derive(Serialize)]
struct Flag {
    allowed: bool,
    reason: Option<&'static str>,
    applies: bool,
}

#[derive(Serialize)]
struct Can {
    link: Flag,
}

#[derive(Serialize)]
struct Tender {
    id: String,
    name: String,
    status: String,
    deadline: Option<String>,
    linked_package_id: Option<String>,
    linked_package_code: Option<String>,
    can: Can,
}

/// Where two packages name one tender package, the later one in plan order counts, as in Python.
const TENDERS: &str = "\
    SELECT t.id, t.name, t.status, t.deadline, p.id AS linked_package_id, p.code AS linked_package_code \
      FROM oe_tendering_package t \
      LEFT JOIN (SELECT DISTINCT ON (link_id) link_id, id, code FROM oe_delivery_model_package \
                  WHERE project_id = $1 AND link_kind = 'tender_package' AND link_id IS NOT NULL \
                  ORDER BY link_id, sort_order DESC, code DESC) p ON p.link_id = t.id \
     WHERE t.project_id = $1 ORDER BY t.name";

async fn tender_packages(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<TenderRow> = sqlx::query_as(TENDERS).bind(ctx.project()?).fetch_all(&ctx.pool).await?;
    let items = rows
        .into_iter()
        .map(|row| {
            let linked = row.linked_package_id.is_some();
            Ok(Tender {
                id: id(row.id)?,
                name: row.name,
                status: row.status,
                deadline: row.deadline,
                linked_package_id: row.linked_package_id.map(id).transpose()?,
                linked_package_code: row.linked_package_code,
                can: Can {
                    link: Flag { allowed: !linked, reason: linked.then_some("execution_exists"), applies: !linked },
                },
            })
        })
        .collect::<Result<Vec<_>, oe_core::Stop>>()?;
    all(items)
}
