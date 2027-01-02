//! BIM: the reads that are counts and records in the database. What reads model files stays in Python.
//!
//! Python words a refusal of its own here in the language of the caller, so a project that may not be
//! opened, or a record that is not there, is left to Python.

mod assets;
mod coordination;
mod elements;
mod left;
mod models;
mod reports;
mod smart;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Fraction, Id, Record, Stored, failed},
    text::is_id,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let listed = Access::Permission("bim.read");
    let permission = Some("bim.read");
    let asked = "the handler checks the project named in the query";
    write::routes(Module::new("bim_hub"))
        .write(
            "cleanup_stale_processing",
            Method::POST,
            "/api/v1/bim-hub/cleanup-stale/",
            Access::NoProject { permission: Some("bim.update"), reason: asked },
            State::On,
            left::cleanup_stale,
        )
        .get(
            "list_models",
            "/api/v1/bim-hub/",
            Access::NoProject { permission, reason: asked },
            State::On,
            models::list,
        )
        .get(
            "get_model",
            "/api/v1/bim-hub/{model_id}",
            Access::NoProject { permission, reason: "the handler checks the project of the model" },
            State::On,
            models::get,
        )
        .get(
            "get_smart_view_property_catalog",
            "/api/v1/bim-hub/smart-views/properties",
            Access::NoProject { permission, reason: "the handler checks the project of the model" },
            State::On,
            smart::properties,
        )
        .write_body(
            "preview_smart_view",
            Method::POST,
            "/api/v1/bim-hub/smart-views/preview",
            Access::NoProject { permission, reason: "the handler checks the project named in the body" },
            State::On,
            smart::preview,
        )
        .get("list_links", "/api/v1/bim-hub/links/", listed, State::On, list_links)
        .get("list_quantity_maps", "/api/v1/bim-hub/quantity-maps/", listed, State::On, list_quantity_maps)
        .get(
            "list_element_groups",
            "/api/v1/bim-hub/element-groups/",
            Access::NoProject { permission, reason: asked },
            State::On,
            list_element_groups,
        )
        .get(
            "bim_coverage_summary",
            "/api/v1/bim-hub/coverage-summary/",
            Access::NoProject { permission, reason: asked },
            State::On,
            bim_coverage_summary,
        )
        .get(
            "list_federations",
            "/api/v1/bim-hub/federations/",
            Access::NoProject { permission, reason: asked },
            State::On,
            list_federations,
        )
        .get(
            "list_federation_clash_runs",
            "/api/v1/bim-hub/federations/{federation_id}/clash-runs",
            Access::NoProject {
                permission: Some("clash.read"),
                reason: "the handler checks the project of the federation",
            },
            State::On,
            coordination::clash_runs,
        )
        .write_body(
            "update_asset_info",
            Method::PATCH,
            "/api/v1/bim-hub/assets/{element_id}/asset-info",
            Access::NoProject {
                permission: Some("bim.update"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            elements::asset_info,
        )
        .get(
            "get_federation",
            "/api/v1/bim-hub/federations/{federation_id}",
            Access::NoProject { permission, reason: "the handler checks the project of the federation" },
            State::On,
            get_federation,
        )
        .get(
            "list_federation_versions",
            "/api/v1/bim-hub/federations/{federation_id}/versions",
            Access::NoProject { permission, reason: "the handler checks the project of the federation" },
            State::On,
            list_federation_versions,
        )
        .get(
            "list_assets",
            "/api/v1/bim-hub/assets",
            Access::NoProject { permission, reason: asked },
            State::On,
            assets::list,
        )
        .get(
            "list_elements",
            "/api/v1/bim-hub/models/{model_id}/elements/",
            Access::NoProject { permission, reason: "the handler checks the project of the model" },
            State::On,
            elements::list,
        )
        .get(
            "get_element",
            "/api/v1/bim-hub/elements/{element_id}",
            Access::NoProject { permission, reason: "the handler checks the project of the element" },
            State::On,
            elements::get,
        )
        .get(
            "get_element_context",
            "/api/v1/bim-hub/elements/{element_id}/context",
            Access::NoProject { permission, reason: "the handler checks the project of the element" },
            State::On,
            elements::context,
        )
        .get(
            "list_model_boq_links",
            "/api/v1/bim-hub/models/{model_id}/boq-links/",
            Access::NoProject { permission, reason: "the handler checks the project of the model" },
            State::On,
            reports::boq_links,
        )
        .get(
            "model_unlinked_elements",
            "/api/v1/bim-hub/models/{model_id}/unlinked-elements/",
            Access::NoProject { permission, reason: "the handler checks the project of the model" },
            State::On,
            reports::unlinked_elements,
        )
        .get(
            "project_completeness",
            "/api/v1/bim-hub/projects/{project_id}/completeness/",
            Access::Project { permission, rule: Rule::Shared },
            State::On,
            reports::completeness,
        )
        .get(
            "find_upload_duplicates",
            "/api/v1/bim-hub/upload-duplicates/",
            Access::NoProject { permission, reason: "the handler checks the project named in the query" },
            State::On,
            reports::upload_duplicates,
        )
        .get(
            "get_quantity_rule_offer",
            "/api/v1/bim-hub/models/{model_id}/quantity-rule-offer/",
            Access::NoProject { permission, reason: "the handler checks the project of the model" },
            State::On,
            reports::rule_offer,
        )
        .get(
            "get_model_schema",
            "/api/v1/bim-hub/models/{model_id}/schema/",
            Access::NoProject { permission, reason: "the handler checks the project of the model" },
            State::On,
            reports::schema,
        )
        .get(
            "get_diff",
            "/api/v1/bim-hub/diffs/{diff_id}",
            Access::NoProject { permission, reason: "the handler checks the project of the newer model" },
            State::On,
            reports::diff,
        )
        .get(
            "get_federation_type_tree",
            "/api/v1/bim-hub/federations/{federation_id}/type-tree",
            Access::NoProject { permission, reason: "the handler checks the project of the federation" },
            State::On,
            coordination::type_tree,
        )
        .get(
            "get_federation_health",
            "/api/v1/bim-hub/federations/{federation_id}/health",
            Access::NoProject { permission, reason: "the handler checks the project of the federation" },
            State::On,
            coordination::health,
        )
        .get(
            "get_federation_snapshot",
            "/api/v1/bim-hub/federations/{federation_id}/snapshot",
            Access::NoProject { permission, reason: "the handler checks the project of the federation" },
            State::On,
            coordination::snapshot,
        )
        .get(
            "get_federation_version",
            "/api/v1/bim-hub/federations/{federation_id}/versions/{version_number}",
            Access::NoProject { permission, reason: "the handler checks the project of the federation" },
            State::On,
            coordination::version,
        )
        .get(
            "get_federation_context",
            "/api/v1/bim-hub/federations/{federation_id}/context",
            Access::NoProject { permission, reason: "the handler checks the project of the federation" },
            State::On,
            coordination::context,
        )
        .get(
            "get_federation_alignment",
            "/api/v1/bim-hub/federations/{federation_id}/alignment",
            Access::NoProject { permission, reason: "the handler checks the project of the federation" },
            State::On,
            coordination::alignment,
        )
        .get(
            "validate_federation",
            "/api/v1/bim-hub/federations/{federation_id}/validation",
            Access::NoProject { permission, reason: "the handler checks the project of the federation" },
            State::On,
            coordination::validation,
        )
        .get(
            "get_federation_updates",
            "/api/v1/bim-hub/federations/{federation_id}/updates",
            Access::NoProject { permission, reason: "the handler checks the project of the federation" },
            State::On,
            coordination::updates,
        )
        .write_body(
            "get_elements_by_ids",
            Method::POST,
            "/api/v1/bim-hub/models/{model_id}/elements/by-ids/",
            Access::NoProject { permission, reason: "the handler checks the project of the model" },
            State::On,
            elements::by_ids,
        )
}

async fn may_open(ctx: &Ctx, user: &Principal, project: &str) -> Result<(), Stop> {
    match projects::check(&ctx.pool, project, user, Rule::Shared).await {
        Err(Stop::Refuse(_)) => Err(Stop::Forward("a refusal Python words in the language of the caller")),
        other => other,
    }
}

#[derive(Serialize, FromRow)]
struct Link {
    id: Id,
    boq_position_id: Id,
    bim_element_id: Id,
    link_type: String,
    confidence: Option<String>,
    rule_id: Option<String>,
    created_by: Option<Id>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Listed<T> {
    items: Vec<T>,
    total: i64,
}

async fn list_links(ctx: Ctx, user: Principal) -> Outcome {
    let position = ask::required(ask::id(&ctx, "boq_position_id")?)?;
    let project: Option<String> = sqlx::query_scalar(
        "SELECT b.project_id FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id WHERE p.id = $1",
    )
    .bind(position)
    .fetch_optional(&ctx.pool)
    .await?;
    may_open(&ctx, &user, &project.ok_or(Stop::Forward("no such position"))?).await?;
    let items: Vec<Link> = sqlx::query_as(concat!(
        "SELECT t.id, t.boq_position_id, t.bim_element_id, t.link_type, t.confidence, t.rule_id, t.created_by, ",
        "COALESCE(NULLIF(t.metadata::text, 'null'), '{}') AS metadata, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_bim_boq_link t WHERE t.boq_position_id = $1 ORDER BY t.created_at, t.id"
    ))
    .bind(position)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total = i64::try_from(items.len()).unwrap_or(i64::MAX);
    Reply::json(&Listed { items, total })
}

#[derive(Serialize, FromRow)]
struct QuantityMap {
    id: Id,
    org_id: Option<Id>,
    project_id: Option<Id>,
    name: String,
    name_translations: Option<Stored<Option<Record>>>,
    element_type_filter: Option<String>,
    property_filter: Option<Stored<Option<Record>>>,
    quantity_source: String,
    multiplier: String,
    unit: Option<String>,
    waste_factor_pct: String,
    boq_target: Option<Stored<Option<Record>>>,
    is_active: bool,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

/// Rules of the projects the caller may open, and the templates that belong to none.
macro_rules! scoped {
    () => {
        " FROM oe_bim_quantity_map t WHERE $1 OR t.project_id IS NULL OR t.project_id IN ( \
           SELECT j.id FROM oe_projects_project j WHERE j.owner_id = $2 \
              OR j.id IN (SELECT m.project_id FROM oe_teams_team m JOIN oe_teams_membership s ON s.team_id = m.id \
                           WHERE s.user_id = $2) \
              OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
                 IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $2))"
    };
}

async fn list_quantity_maps(ctx: Ctx, user: Principal) -> Outcome {
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(100);
    let items: Vec<QuantityMap> = sqlx::query_as(concat!(
        "SELECT t.id, t.org_id, t.project_id, t.name, t.name_translations::text AS name_translations, ",
        "t.element_type_filter, t.property_filter::text AS property_filter, t.quantity_source, t.multiplier, ",
        "t.unit, t.waste_factor_pct, t.boq_target::text AS boq_target, t.is_active, ",
        "COALESCE(NULLIF(t.metadata::text, 'null'), '{}') AS metadata, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at",
        scoped!(),
        " ORDER BY t.created_at DESC, t.id LIMIT $3 OFFSET $4"
    ))
    .bind(user.is_admin())
    .bind(&user.id)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let translated = |map: &QuantityMap| {
        let names = map.name_translations.as_ref().and_then(|names| names.0.as_ref());
        names.is_none_or(|names| names.values().all(Value::is_string))
    };
    if !items.iter().all(translated) {
        return Err(Stop::Forward("a translation that is no text"));
    }
    let total: i64 = sqlx::query_scalar(concat!("SELECT count(*)", scoped!()))
        .bind(user.is_admin())
        .bind(&user.id)
        .fetch_one(&ctx.pool)
        .await?;
    Reply::json(&Listed { items, total })
}

#[derive(FromRow)]
struct GroupRow {
    id: Id,
    project_id: Id,
    model_id: Option<Id>,
    name: String,
    description: Option<String>,
    folder: Option<String>,
    is_dynamic: bool,
    filter_criteria: Stored<Record>,
    element_ids: Stored<Vec<String>>,
    element_count: i32,
    color: Option<String>,
    created_by: Option<Id>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Group {
    id: Id,
    project_id: Id,
    model_id: Option<Id>,
    name: String,
    description: Option<String>,
    folder: Option<String>,
    is_dynamic: bool,
    filter_criteria: Record,
    element_ids: Vec<String>,
    element_count: i32,
    color: Option<String>,
    created_by: Option<Id>,
    metadata: Record,
    created_at: String,
    updated_at: String,
    member_element_ids: Vec<String>,
}

/// A group that follows a filter is resolved on every read, which is left to Python.
async fn list_element_groups(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::required(ask::id(&ctx, "project_id")?)?;
    let model = ask::id(&ctx, "model_id")?;
    may_open(&ctx, &user, project).await?;
    let found: Vec<GroupRow> = sqlx::query_as(concat!(
        "SELECT t.id, t.project_id, t.model_id, t.name, t.description, t.folder, t.is_dynamic, ",
        "COALESCE(NULLIF(t.filter_criteria::text, 'null'), '{}') AS filter_criteria, ",
        "COALESCE(NULLIF(t.element_ids::text, 'null'), '[]') AS element_ids, t.element_count, t.color, ",
        "t.created_by, COALESCE(NULLIF(t.metadata::text, 'null'), '{}') AS metadata, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_bim_element_group t WHERE t.project_id = $1 ",
        "AND ($2::text IS NULL OR t.model_id = $2 OR t.model_id IS NULL) ORDER BY t.created_at, t.id"
    ))
    .bind(project)
    .bind(model)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut groups = Vec::with_capacity(found.len());
    for row in found {
        if row.is_dynamic && !row.filter_criteria.0.is_empty() {
            return Err(Stop::Forward("a group that follows a filter"));
        }
        let ids = row.element_ids.0;
        if !ids.iter().all(|id| is_id(id)) {
            return Err(Stop::Forward("a member id in another spelling"));
        }
        groups.push(Group {
            id: row.id,
            project_id: row.project_id,
            model_id: row.model_id,
            name: row.name,
            description: row.description,
            folder: row.folder,
            is_dynamic: row.is_dynamic,
            filter_criteria: row.filter_criteria.0,
            member_element_ids: ids.clone(),
            element_ids: ids,
            element_count: row.element_count,
            color: row.color,
            created_by: row.created_by,
            metadata: row.metadata.0,
            created_at: row.created_at,
            updated_at: row.updated_at,
        });
    }
    Reply::json(&groups)
}

/// How many elements of the project one join reaches.
macro_rules! reached {
    ($join:literal) => {
        concat!(
            "(SELECT count(DISTINCT x.bim_element_id) FROM ",
            $join,
            " x JOIN oe_bim_element e ON e.id = x.bim_element_id JOIN oe_bim_model m ON m.id = e.model_id"
        )
    };
}

/// The distinct non-empty texts in a column that holds a list of element ids.
macro_rules! named {
    ($from:literal) => {
        concat!(
            "(SELECT count(DISTINCT x #>> '{}') FROM ",
            $from,
            " CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(t.bim_element_ids::jsonb) = 'array' \
             THEN t.bim_element_ids::jsonb ELSE '[]' END) y(x) WHERE jsonb_typeof(x) = 'string' AND x #>> '{}' <> '' AND "
        )
    };
}

const COVERAGE: &str = concat!(
    "SELECT (SELECT count(*) FROM oe_bim_element e JOIN oe_bim_model m ON m.id = e.model_id \
             WHERE m.project_id = $1) AS total, ",
    reached!("oe_bim_boq_link"),
    " WHERE m.project_id = $1) AS linked, ",
    reached!("oe_bim_boq_link"),
    " JOIN oe_boq_position p ON p.id = x.boq_position_id \
       WHERE m.project_id = $1 AND p.unit_rate <> '0' AND p.unit_rate <> '') AS costed, ",
    // The element of a result is its `element_ref`, or its `element_id` when that one holds nothing.
    "(SELECT count(DISTINCT ref #>> '{}') FROM (SELECT CASE \
        WHEN COALESCE(x -> 'element_ref', 'null') IN ('null', '\"\"', '0', 'false', '[]', '{}') \
        THEN x -> 'element_id' ELSE x -> 'element_ref' END AS ref \
        FROM oe_validation_report v CROSS JOIN LATERAL jsonb_array_elements( \
          CASE WHEN jsonb_typeof(v.results::jsonb) = 'array' THEN v.results::jsonb ELSE '[]' END) y(x) \
       WHERE v.project_id = $1 AND v.target_type = 'bim' AND jsonb_typeof(x) = 'object') r \
      WHERE jsonb_typeof(ref) = 'string' AND ref #>> '{}' <> '') AS validated, ",
    reached!("oe_documents_bim_link"),
    " WHERE m.project_id = $1) AS documented, ",
    named!("oe_tasks_task t"),
    "t.project_id = $1) AS tasked, ",
    named!("oe_schedule_activity t JOIN oe_schedule_schedule s ON s.id = t.schedule_id"),
    "s.project_id = $1) AS planned"
);

#[derive(FromRow)]
struct Counted {
    total: i64,
    linked: i64,
    costed: i64,
    validated: i64,
    documented: i64,
    tasked: i64,
    planned: i64,
}

#[derive(Serialize)]
struct Coverage<'a> {
    project_id: &'a str,
    elements_total: i64,
    elements_linked_to_boq: i64,
    elements_costed: i64,
    elements_validated: i64,
    elements_with_documents: i64,
    elements_with_tasks: i64,
    elements_with_activities: i64,
    percent_linked_to_boq: f64,
    percent_costed: f64,
    percent_validated: f64,
    percent_with_documents: f64,
    percent_with_tasks: f64,
    percent_with_activities: f64,
}

/// Python's `round(x, places)`: the nearest decimal of the binary number.
fn rounded(value: f64, places: usize) -> Result<f64, Stop> {
    format!("{value:.places$}").parse().map_err(|_| Stop::Forward("a share that is no number"))
}

#[allow(clippy::cast_precision_loss)]
fn share(part: i64, whole: i64) -> Result<f64, Stop> {
    if whole <= 0 { Ok(0.0) } else { rounded((part as f64 / whole as f64).min(1.0), 4) }
}

async fn bim_coverage_summary(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::required(ask::id(&ctx, "project_id")?)?;
    may_open(&ctx, &user, project).await?;
    let found: Counted = sqlx::query_as(COVERAGE).bind(project).fetch_one(&ctx.pool).await.map_err(failed)?;
    let total = found.total;
    Reply::json(&Coverage {
        project_id: project,
        elements_total: total,
        elements_linked_to_boq: found.linked,
        elements_costed: found.costed,
        elements_validated: found.validated,
        elements_with_documents: found.documented,
        elements_with_tasks: found.tasked,
        elements_with_activities: found.planned,
        percent_linked_to_boq: share(found.linked, total)?,
        percent_costed: share(found.costed, total)?,
        percent_validated: share(found.validated, total)?,
        percent_with_documents: share(found.documented, total)?,
        percent_with_tasks: share(found.tasked, total)?,
        percent_with_activities: share(found.planned, total)?,
    })
}

#[derive(Serialize, FromRow)]
struct Federation {
    id: Id,
    project_id: Id,
    name: String,
    description: Option<String>,
    origin_offset: Stored<Record>,
    shared_units: String,
    member_count: i64,
    version_number: i32,
    created_at: String,
    updated_at: String,
}

macro_rules! federations {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, t.project_id, t.name, t.description, ",
            "COALESCE(NULLIF(t.origin_offset::text, 'null'), '{}') AS origin_offset, t.shared_units, ",
            "(SELECT count(*) FROM oe_bim_federation_model m WHERE m.federation_id = t.id) AS member_count, ",
            "t.version_number, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_bim_federation t ",
            $tail
        )
    };
}

#[derive(Serialize, FromRow)]
struct Member {
    id: Id,
    federation_id: Id,
    bim_model_id: Id,
    discipline: String,
    color_hint: Option<String>,
    visible: bool,
    z_order: i32,
    opacity: Fraction,
    pin_mode: String,
    cde_container_id: Option<Id>,
    cde_revision_id: Option<Id>,
    cde_revision_code: Option<String>,
    update_notice: Option<Stored<Option<Record>>>,
    created_at: String,
    updated_at: String,
}

async fn list_federations(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::required(ask::id(&ctx, "project_id")?)?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(100);
    may_open(&ctx, &user, project).await?;
    let items: Vec<Federation> =
        sqlx::query_as(federations!("WHERE t.project_id = $1 ORDER BY t.created_at DESC, t.id LIMIT $2 OFFSET $3"))
            .bind(project)
            .bind(limit)
            .bind(offset)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_bim_federation WHERE project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;
    Reply::json(&Listed { items, total })
}

#[derive(Serialize)]
struct FullFederation {
    #[serde(flatten)]
    federation: Federation,
    members: Vec<Member>,
}

async fn get_federation(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("federation_id")?;
    let federation: Option<Federation> =
        sqlx::query_as(federations!("WHERE t.id = $1")).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let federation = federation.ok_or(Stop::Forward("no such federation"))?;
    may_open(&ctx, &user, &federation.project_id.0).await?;
    let members: Vec<Member> = sqlx::query_as(concat!(
        "SELECT t.id, t.federation_id, t.bim_model_id, t.discipline, t.color_hint, t.visible, t.z_order, t.opacity, ",
        "t.pin_mode, t.cde_container_id, t.cde_revision_id, t.cde_revision_code, ",
        "t.update_notice::text AS update_notice, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_bim_federation_model t WHERE t.federation_id = $1 ",
        "ORDER BY t.z_order, t.created_at, t.id"
    ))
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&FullFederation { federation, members })
}

#[derive(Serialize, FromRow)]
struct Version {
    id: Id,
    federation_id: Id,
    version_number: i32,
    label: Option<String>,
    note: Option<String>,
    created_by: Option<String>,
    created_at: String,
    member_count: i32,
}

#[derive(Serialize)]
struct Versions {
    items: Vec<Version>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn list_federation_versions(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("federation_id")?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(500);
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_bim_federation WHERE id = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await?;
    may_open(&ctx, &user, &project.ok_or(Stop::Forward("no such federation"))?).await?;
    // A composition whose members are no list has no count here, and Python answers it.
    let items: Vec<Version> = sqlx::query_as(concat!(
        "SELECT t.id, t.federation_id, t.version_number, t.label, t.note, t.created_by, ",
        moment!("t.created_at"),
        " AS created_at, CASE WHEN t.composition::jsonb -> 'members' IS NULL THEN 0 ",
        "WHEN jsonb_typeof(t.composition::jsonb -> 'members') = 'array' ",
        "THEN jsonb_array_length(t.composition::jsonb -> 'members') END AS member_count ",
        "FROM oe_bim_federation_version t WHERE t.federation_id = $1 ",
        "ORDER BY t.version_number DESC LIMIT $2 OFFSET $3"
    ))
    .bind(id)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_bim_federation_version WHERE federation_id = $1")
        .bind(id)
        .fetch_one(&ctx.pool)
        .await?;
    Reply::json(&Versions { items, total, offset, limit })
}

mod write;
