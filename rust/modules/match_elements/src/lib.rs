//! Matching elements to cost positions: the stored templates, prompts and the models to match.

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, projects,
    stored::{Fraction, Id, Record, Stored},
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

mod groups;
mod labels;
mod sessions;
mod sources;
mod symbols;
mod write;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: None, rule: Rule::Shared };
    let own = Access::NoProject { permission: None, reason: "a prompt is shown to its author only" };
    let of_session = Access::NoProject { permission: None, reason: "the handler checks the project of the session" };
    let reads = Module::new("match_elements")
        .get("get_session_endpoint", "/api/v1/match-elements/sessions/{session_id}", of_session, State::On, get_session)
        .get("list_templates", "/api/v1/match-elements/templates", Access::SignedIn, State::On, list_templates)
        .get(
            "get_prompt_template",
            "/api/v1/match-elements/prompt-templates/{template_id}",
            own,
            State::On,
            get_prompt_template,
        )
        .get(
            "list_project_bim_models",
            "/api/v1/match-elements/projects/{project_id}/bim-models",
            of_project,
            State::On,
            list_project_bim_models,
        );
    let reads = reads.get(
        "list_prompt_templates",
        "/api/v1/match-elements/prompt-templates",
        Access::SignedIn,
        State::On,
        list_prompt_templates,
    );
    sessions::routes(symbols::routes(writes(reads)))
}

fn writes(module: Module) -> Module {
    let prompt = |permission| Access::NoProject { permission: Some(permission), reason: "a prompt has an author" };
    let template = Access::NoProject { permission: Some("match_elements.delete"), reason: "a template has an owner" };
    let looked_up = Access::NoProject { permission: None, reason: "each user finds their own templates" };
    let touched = Access::NoProject { permission: None, reason: "the handler checks the project of the session" };
    let one = "/api/v1/match-elements/prompt-templates/{template_id}";
    module
        .write_body(
            "create_prompt_template",
            Method::POST,
            "/api/v1/match-elements/prompt-templates",
            Access::Permission("match_elements.create"),
            State::On,
            write::create_prompt_template,
        )
        .write_body(
            "update_prompt_template",
            Method::PATCH,
            one,
            prompt("match_elements.update"),
            State::On,
            write::update_prompt_template,
        )
        .write(
            "delete_prompt_template",
            Method::DELETE,
            one,
            prompt("match_elements.delete"),
            State::On,
            write::delete_prompt_template,
        )
        .write(
            "delete_template",
            Method::DELETE,
            "/api/v1/match-elements/templates/{template_id}",
            template,
            State::On,
            write::delete_template,
        )
        .write_body(
            "lookup_templates",
            Method::POST,
            "/api/v1/match-elements/templates/lookup",
            looked_up,
            State::On,
            write::lookup_templates,
        )
        .write(
            "touch_session",
            Method::POST,
            "/api/v1/match-elements/sessions/{session_id}/touch",
            touched,
            State::On,
            write::touch_session,
        )
}

#[derive(Debug, Serialize, FromRow)]
struct Template {
    id: Id,
    tenant_id: Option<Id>,
    signature: String,
    label: Option<String>,
    cwicr_position_id: Id,
    source_fields: Stored<Vec<String>>,
    use_count: i32,
    last_used_at: Option<String>,
    created_at: String,
}

macro_rules! template_rows {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.tenant_id, t.signature, t.label, t.cwicr_position_id, ",
            "t.source_fields::text AS source_fields, t.use_count, ",
            oe_core::moment!("t.last_used_at"),
            " AS last_used_at, ",
            oe_core::moment!("t.created_at"),
            " AS created_at FROM oe_match_elements_template t WHERE ",
            $rest
        )
    };
}

const TEMPLATES: &str = template_rows!("$1 OR t.created_by = $2 ORDER BY t.use_count DESC LIMIT 500");
const TEMPLATES_BY_SIGNATURE: &str = template_rows!("t.signature = ANY($1) AND ($2 OR t.created_by = $3)");

/// An administrator sees every template, anyone else their own.
async fn list_templates(ctx: Ctx, user: Principal) -> Outcome {
    let rows: Vec<Template> =
        sqlx::query_as(TEMPLATES).bind(user.is_admin()).bind(&user.id).fetch_all(&ctx.pool).await?;
    Reply::json(&rows)
}

#[derive(Debug, Serialize, FromRow)]
struct Prompt {
    id: Id,
    key: String,
    name: String,
    description: Option<String>,
    system_prompt: String,
    user_template: String,
    allowed_providers: Option<String>,
    version: i32,
    is_system: bool,
    created_by: Option<Id>,
    forked_from_id: Option<Id>,
    created_at: String,
    updated_at: String,
}

macro_rules! prompt_rows {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.key, t.name, t.description, t.system_prompt, t.user_template, t.allowed_providers, ",
            "t.version, t.is_system, t.created_by, t.forked_from_id, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at FROM oe_match_elements_prompt_template t WHERE ",
            $rest
        )
    };
}

const PROMPT: &str = prompt_rows!("t.id = $1");
const PROMPT_SEEN: &str = prompt_rows!("t.id = $1 AND (t.is_system OR t.created_by = $2)");

async fn get_prompt_template(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Prompt> =
        sqlx::query_as(PROMPT_SEEN).bind(ctx.id("template_id")?).bind(&user.id).fetch_optional(&ctx.pool).await?;
    // Python refuses in the language of the request.
    Reply::json(&row.ok_or(Stop::Forward("no such prompt for this user"))?)
}

const PROMPTS: &str = prompt_rows!(
    "(t.is_system OR t.created_by = $1) AND ($2::text IS NULL OR t.key = $2) \
     ORDER BY t.key, t.is_system DESC, t.version DESC"
);

/// The rows `pipeline.SYSTEM_PROMPT_SEEDS` writes on the first listing: how many are there.
const SEEDED: &str = "SELECT count(DISTINCT t.key) FROM oe_match_elements_prompt_template t WHERE t.created_by IS NULL \
     AND (t.key, t.name) IN (('schema.header_aggregation', 'Header aggregation (sum / mean / first)'), \
     ('filter.building_classifier', 'Building vs non-building filter'), \
     ('group.key_picker', 'Group-by key picker'), ('match.cost_agent', 'AI cost agent'))";

async fn list_prompt_templates(ctx: Ctx, user: Principal) -> Outcome {
    let key = ask::text(&ctx, "key", 0, 64)?.filter(|key| !key.is_empty());
    let seeded: i64 = sqlx::query_scalar(SEEDED).fetch_one(&ctx.pool).await?;
    if seeded < 4 {
        return Err(Stop::Forward("Python writes the system prompts first"));
    }
    let rows: Vec<Prompt> = sqlx::query_as(PROMPTS).bind(&user.id).bind(key).fetch_all(&ctx.pool).await?;
    Reply::json(&rows)
}

#[derive(Debug, Serialize, FromRow)]
struct Model {
    id: Id,
    name: String,
    model_format: Option<String>,
    element_count: i32,
    storey_count: i32,
    status: String,
    created_at: String,
}

async fn list_project_bim_models(ctx: Ctx, _user: Principal) -> Outcome {
    let rows: Vec<Model> = sqlx::query_as(concat!(
        "SELECT t.id, t.name, t.model_format, t.element_count, t.storey_count, t.status, ",
        oe_core::moment!("t.created_at"),
        " AS created_at FROM oe_bim_model t WHERE t.project_id = $1 ORDER BY t.created_at DESC"
    ))
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await?;
    Reply::json(&rows)
}

const SOURCES: [&str; 8] = ["bim", "dwg", "boq", "text", "pdf", "photo", "image", "design"];
#[rustfmt::skip]
const STAGES: [&str; 12] = [
    "02_Demolition", "03_Earthwork", "04_Foundations", "05_Substructure", "06_Superstructure", "07_Envelope",
    "08_Interior", "09_MEP", "10_Finishes", "11_FixedFurnishings", "12_Equipment", "13_Sitework",
];

#[derive(Debug, FromRow)]
struct SessionRow {
    id: Id,
    project_id: Id,
    bim_model_id: Option<Id>,
    source: String,
    name: Option<String>,
    group_by: Stored<Vec<String>>,
    filters: Stored<Record>,
    excluded_categories: Stored<Vec<String>>,
    auto_confirm_threshold: String,
    use_net_quantities: bool,
    catalogue_id: Option<String>,
    region: String,
    is_archived: bool,
    construction_stage: Option<String>,
    last_active_at: Option<String>,
    created_at: String,
    updated_at: String,
}

#[derive(Debug, Serialize)]
struct Session {
    id: Id,
    project_id: Id,
    bim_model_id: Option<Id>,
    source: String,
    name: Option<String>,
    group_by: Stored<Vec<String>>,
    filters: Stored<Record>,
    excluded_categories: Stored<Vec<String>>,
    auto_confirm_threshold: Fraction,
    use_net_quantities: bool,
    catalogue_id: Option<String>,
    is_archived: bool,
    construction_stage: Option<String>,
    last_active_at: Option<String>,
    created_at: String,
    updated_at: String,
}

/// The catalogue region a session keeps beside an id that names none.
fn region(metadata: &str) -> Option<String> {
    let value: Value = serde_json::from_str(metadata).ok()?;
    let region = py_strip(value.get("catalogue_region")?.as_str()?);
    (!region.is_empty()).then(|| region.to_owned())
}

const SESSION: &str = concat!(
    "SELECT t.id, t.project_id, t.bim_model_id, t.source, t.name, ",
    "COALESCE(NULLIF(t.group_by::text, 'null'), '[]') AS group_by, ",
    "COALESCE(NULLIF(t.filters::text, 'null'), '{}') AS filters, ",
    "COALESCE(NULLIF(t.excluded_categories::text, 'null'), '[]') AS excluded_categories, ",
    "t.auto_confirm_threshold, t.use_net_quantities, t.catalogue_id, ",
    "COALESCE(t.metadata::text, '{}') AS region, t.is_archived, ",
    "NULLIF(t.construction_stage, '') AS construction_stage, ",
    oe_core::moment!("t.last_active_at"),
    " AS last_active_at, ",
    oe_core::moment!("t.created_at"),
    " AS created_at, ",
    oe_core::moment!("t.updated_at"),
    " AS updated_at FROM oe_match_elements_session t WHERE t.id = $1"
);

async fn get_session(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<SessionRow> = sqlx::query_as(SESSION).bind(ctx.id("session_id")?).fetch_optional(&ctx.pool).await?;
    let row = row.ok_or(Stop::Forward("no such session"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    session_read(row)
}

/// `_to_session_read`
fn session_read(row: SessionRow) -> Outcome {
    // Python refuses to write out a source or a stage it does not know.
    let known = |names: &[&str], name: &str| names.contains(&name);
    if !known(&SOURCES, &row.source) || row.construction_stage.as_deref().is_some_and(|name| !known(&STAGES, name)) {
        return Err(Stop::Forward("a session that Python refuses"));
    }
    let threshold: f64 =
        row.auto_confirm_threshold.parse().map_err(|_| Stop::Forward("a threshold that Python reads"))?;
    Reply::json(&Session {
        auto_confirm_threshold: Fraction(oe_core::num::sure(threshold)?),
        catalogue_id: row.catalogue_id.or_else(|| region(&row.region)),
        id: row.id,
        project_id: row.project_id,
        bim_model_id: row.bim_model_id,
        source: row.source,
        name: row.name,
        group_by: row.group_by,
        filters: row.filters,
        excluded_categories: row.excluded_categories,
        use_net_quantities: row.use_net_quantities,
        is_archived: row.is_archived,
        construction_stage: row.construction_stage,
        last_active_at: row.last_active_at,
        created_at: row.created_at,
        updated_at: row.updated_at,
    })
}
