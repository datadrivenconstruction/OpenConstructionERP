//! Procurement concept: the catalogues, the framework agreements, the rules of a jurisdiction, and
//! what the pickers of a package offer. The concept itself is judged in Python.

mod frameworks;
mod plan;
mod profiles;
mod reads;
mod write;
mod write_more;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop,
    catalogues::{self, Named, Pin},
    text::id,
};
use serde::Serialize;
use serde_json::{Map, Value};

const KIND: &str = "procurement_procedures";
const NAMED: Named = Named { module: "procurement_concept", prefix: "procurement_concept.errors" };

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("procurement_concept.read"), rule: Rule::Shared };
    let of_company = Access::NoProject {
        permission: Some("procurement_concept.read"),
        reason: "an agreement belongs to the company that made it, and only that company finds it",
    };
    write_more::routes(write::declare(Module::new("procurement_concept")))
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
        .get(
            "list_catalogues",
            "/api/v1/procurement-concept/catalogues",
            Access::Permission("procurement_concept.read"),
            State::On,
            list_catalogues,
        )
        .get(
            "pinned_catalogue",
            "/api/v1/procurement-concept/projects/{project_id}/catalogue",
            of_project,
            State::On,
            pinned_catalogue,
        )
        .get(
            "list_frameworks",
            "/api/v1/procurement-concept/frameworks",
            Access::Permission("procurement_concept.read"),
            State::On,
            frameworks::list,
        )
        .get(
            "get_framework",
            "/api/v1/procurement-concept/frameworks/{framework_id}",
            of_company,
            State::On,
            frameworks::one,
        )
        .get(
            "framework_ledger",
            "/api/v1/procurement-concept/frameworks/{framework_id}/ledger",
            of_company,
            State::On,
            frameworks::ledger,
        )
        .get(
            "project_frameworks",
            "/api/v1/procurement-concept/projects/{project_id}/frameworks",
            of_project,
            State::On,
            frameworks::of_project,
        )
        .get(
            "profile_values",
            "/api/v1/procurement-concept/profiles/{code}/values",
            Access::NoProject {
                permission: Some("procurement_concept.read"),
                reason: "the rules of a jurisdiction are the same for everybody, the confirmations are the user's own",
            },
            State::On,
            profiles::values,
        )
        .get(
            "list_gates",
            "/api/v1/procurement-concept/projects/{project_id}/gates",
            of_project,
            State::On,
            plan::gates,
        )
        .get(
            "rule_snapshots",
            "/api/v1/procurement-concept/projects/{project_id}/packages/{package_id}/rule-snapshots",
            of_project,
            State::On,
            plan::snapshots,
        )
        .get(
            "list_profiles",
            "/api/v1/procurement-concept/projects/{project_id}/prequal-profiles",
            of_project,
            State::On,
            plan::prequal,
        )
        .get(
            "list_soundings",
            "/api/v1/procurement-concept/projects/{project_id}/market-soundings",
            of_project,
            State::On,
            reads::soundings,
        )
        .get(
            "list_permit_conditions",
            "/api/v1/procurement-concept/projects/{project_id}/permit-conditions",
            of_project,
            State::On,
            reads::permit_conditions,
        )
}

/// `_jurisdictions_out` of a shipped catalogue.
fn jurisdictions(ctx: &Ctx, id: &str) -> Result<Value, Stop> {
    const ODD: Stop = Stop::Forward("a catalogue without jurisdictions");
    const FIELDS: [&str; 5] = ["code", "name_key", "labels", "client_types", "private_client_type"];
    let body = catalogues::body(ctx, KIND, id, None)?.ok_or(ODD)?;
    let all = body.get("jurisdictions").and_then(Value::as_array).ok_or(ODD)?;
    let of = |one: &Value| {
        let fields = FIELDS.iter().map(|field| Some(((*field).to_owned(), one.get(field)?.clone())));
        fields.collect::<Option<Map<_, _>>>().map(Value::Object)
    };
    all.iter().map(of).collect::<Option<_>>().ok_or(ODD)
}

async fn list_catalogues(ctx: Ctx, user: Principal) -> Outcome {
    let mut items = catalogues::available(&ctx, &user, KIND, None).await?;
    for item in &mut items {
        let found = match (item.get("source").and_then(Value::as_str), item.get("id").and_then(Value::as_str)) {
            (Some("shipped"), Some(id)) => jurisdictions(&ctx, id)?,
            _ if item.get("latest_version").is_some_and(Value::is_null) => Value::Array(Vec::new()),
            _ => return Err(Stop::Forward("a published catalogue of a company is read by its model")),
        };
        item.insert("jurisdictions".to_owned(), found);
    }
    catalogues::page(&items)
}

async fn pinned_catalogue(ctx: Ctx, _: Principal) -> Outcome {
    let pin: Option<Pin> = sqlx::query_as(
        "SELECT catalogue_source, catalogue_id, catalogue_version FROM oe_procurement_concept_concept \
          WHERE project_id = $1",
    )
    .bind(ctx.project()?)
    .fetch_optional(&ctx.pool)
    .await?;
    let pin = pin.ok_or_else(|| NAMED.not_found(&ctx, "concept_missing"))?;
    let body = catalogues::pinned(&ctx, KIND, &pin, NAMED)?;
    catalogues::answer(&body)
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

/// `_answer`.
fn answer(reason: Option<&'static str>) -> Flag {
    Flag { allowed: reason.is_none(), reason, applies: true }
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
