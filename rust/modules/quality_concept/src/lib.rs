//! Quality concept: the registers that are plain rows. What resolves a phase model or a quality
//! catalogue, or evaluates evidence, stays in Python, and so does a project whose answer depends on
//! the gates or areas of its phase model.
//!
//! The rows are written with the fields in the order of the ORM mapper: its own columns first, then
//! the id and the two timestamps.

use std::collections::HashMap;

use oe_core::{
    Access, Ctx, Db, Module, Outcome, Principal, Reply, Rule, State, Stop, ask,
    catalogues::{self, Named, Pin},
    json::{self, record},
    stored::{Record, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::PgExecutor;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("quality_concept.read"), rule: Rule::Shared };
    let reads = Module::new("quality_concept")
        .get("standards", "/api/v1/quality-concept/projects/{project_id}/standards", of_project, State::On, standards)
        .get("stages", "/api/v1/quality-concept/projects/{project_id}/stages", of_project, State::On, stages)
        .get(
            "expert_reports",
            "/api/v1/quality-concept/projects/{project_id}/expert-reports",
            of_project,
            State::On,
            expert_reports,
        )
        .get(
            "revisions",
            "/api/v1/quality-concept/projects/{project_id}/concept/revisions",
            of_project,
            State::On,
            revisions,
        )
        .get(
            "requirements",
            "/api/v1/quality-concept/projects/{project_id}/requirements",
            of_project,
            State::On,
            requirements,
        )
        .get(
            "get_catalogue",
            "/api/v1/quality-concept/projects/{project_id}/concept/catalogue",
            of_project,
            State::On,
            catalogue,
        )
        .get(
            "list_catalogues",
            "/api/v1/quality-concept/projects/{project_id}/catalogues",
            of_project,
            State::On,
            list_catalogues,
        )
        .get(
            "permit_conditions",
            "/api/v1/quality-concept/projects/{project_id}/permit-conditions",
            of_project,
            State::On,
            permit_conditions::list,
        )
        .get("options", "/api/v1/quality-concept/projects/{project_id}/options", of_project, State::On, options)
        .reading(|ctx| ask::required(ask::one_of(ctx, "kind", OPTION_KINDS)?).map(drop));
    write::routes(reads)
}

const KIND: &str = "quality_concept";
const NAMED: Named = Named { module: "quality_concept", prefix: "quality_concept.errors" };

/// The pinned catalogue; before there is a concept, the one it would start with.
async fn catalogue(ctx: Ctx, _: Principal) -> Outcome {
    let pin: Option<Pin> = sqlx::query_as(
        "SELECT catalogue_source, catalogue_id, catalogue_version FROM oe_qconcept_concept WHERE project_id = $1",
    )
    .bind(ctx.project()?)
    .fetch_optional(&ctx.pool)
    .await?;
    let body = match pin {
        Some(pin) => catalogues::pinned(&ctx, KIND, &pin, NAMED)?,
        None => catalogues::body(&ctx, KIND, "neutral", None)?.ok_or(Stop::Forward("no neutral catalogue"))?,
    };
    catalogues::answer(&body)
}

/// A timestamp as `datetime.isoformat` writes it, which is what these rows carry.
macro_rules! iso {
    ($column:literal) => {
        concat!(
            "replace(to_char(",
            $column,
            r#" AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US+00:00'), '.000000+', '+')"#
        )
    };
}

/// `_page` of a list that is not cut.
#[derive(Serialize)]
struct Paged<T> {
    items: Vec<T>,
    total: usize,
    offset: u8,
    limit: usize,
}

impl<T: Serialize> Paged<T> {
    fn answer(items: Vec<T>) -> Outcome {
        let total = items.len();
        Reply::json(&Self { items, total, offset: 0, limit: total.max(1) })
    }
}

/// `_page` with what the rules found, each naming what it is about.
#[derive(Serialize)]
struct Found<T> {
    items: Vec<T>,
    total: usize,
    offset: u8,
    limit: usize,
    findings: Vec<Finding>,
}

impl<T: Serialize> Found<T> {
    fn answer(items: Vec<T>, findings: Vec<Finding>) -> Outcome {
        let total = items.len();
        Reply::json(&Self { items, total, offset: 0, limit: total.max(1), findings })
    }
}

#[derive(Serialize)]
struct Finding {
    code: &'static str,
    severity: &'static str,
    #[serde(rename = "ref")]
    on: String,
    params: Value,
    label: Option<String>,
}

/// `references.contact_names`.
async fn contact_names(pool: &Db, ids: Vec<String>) -> Result<HashMap<String, String>, Stop> {
    let contacts: Vec<Contact> = sqlx::query_as(
        "SELECT id, first_name, last_name, company_name, primary_email FROM oe_contacts_contact WHERE id = ANY($1)",
    )
    .bind(ids)
    .fetch_all(pool)
    .await?;
    Ok(contacts.into_iter().map(|c| (c.id.clone(), c.name())).collect())
}

/// `_may_manage` for a read: the permission, and where there is no phase model nobody else.
async fn manages(ctx: &Ctx, user: &Principal) -> Result<bool, Stop> {
    if ctx.holds(user, "quality_concept.manage")? {
        return Ok(true);
    }
    let modelled: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_governance_model WHERE project_id = $1)")
        .bind(ctx.project()?)
        .fetch_one(&ctx.pool)
        .await?;
    if modelled { Err(Stop::Forward("the areas of the phase model decide who manages")) } else { Ok(false) }
}

/// The catalogues the caller may pin, and which one is pinned.
async fn list_catalogues(ctx: Ctx, user: Principal) -> Outcome {
    let can = plan_row(&ctx, &user).await?.can.edit;
    let mut items = catalogues::available(&ctx, &user, KIND, None).await?;
    let pin = catalogues::pin(&ctx, "oe_qconcept_concept").await?;
    let starts = |item: &Record| item.get("default") == Some(&Value::Bool(true));
    let unclaimed = !items.iter().any(starts);
    for item in &mut items {
        let named = |key: &str| item.get(key).and_then(Value::as_str);
        let pinned = pin.as_ref().is_some_and(|pin| {
            named("source") == Some(&pin.catalogue_source) && named("id") == Some(&pin.catalogue_id)
        });
        let neutral = named("source") == Some("shipped") && named("id") == Some("neutral");
        if unclaimed && neutral {
            item.insert("default".to_owned(), true.into());
        }
        item.insert("pinned".to_owned(), pinned.into());
        // The mapping of phases belongs to the model picker of governance.
        item.shift_remove("phases");
    }
    let total = items.len();
    Reply::json(&json!({"items": items, "total": total, "offset": 0, "limit": total.max(1), "can": {"pin": can}}))
}

#[derive(Serialize)]
struct Offer {
    id: String,
    label: String,
}

#[derive(Serialize)]
struct Offered {
    items: Vec<Offer>,
    total: usize,
    available: bool,
    reason: Option<&'static str>,
    offset: u8,
    limit: usize,
}

const OPTION_KINDS: &[&str] = &[
    "contact",
    "plant_item",
    "cx_system",
    "schedule_activity",
    "handover_package",
    "certificate_document",
    "retest_of",
];
const OWNER_KINDS: &[&str] = &["proof", "credit", "stage_progress", "preservation", "expert_report"];

/// `str.casefold` for the letters a name is likely to hold.
fn folded(text: &str) -> String {
    text.to_lowercase().replace('ß', "ss").replace('ς', "σ")
}

/// `references.options` for the kinds that are a list of plain rows.
async fn options(ctx: Ctx, user: Principal) -> Outcome {
    let kind = ask::required(ask::one_of(&ctx, "kind", OPTION_KINDS)?)?;
    let q = ask::text(&ctx, "q", 0, 120)?.unwrap_or_default();
    let limit = ask::whole(&ctx, "limit", 1, 200)?.unwrap_or(50);
    let limit = usize::try_from(limit).map_err(|_| Stop::Forward("a limit out of range"))?;
    ask::one_of(&ctx, "owner_kind", OWNER_KINDS)?;
    ask::id(&ctx, "owner_id")?;
    let mut offered: Vec<Offer> = match kind {
        "plant_item" => {
            let reason = Some("plant_listing_unavailable");
            return Reply::json(&Offered { items: Vec::new(), total: 0, available: false, reason, offset: 0, limit });
        }
        "contact" => {
            let rows: Vec<Contact> = sqlx::query_as(
                "SELECT id, first_name, last_name, company_name, primary_email FROM oe_contacts_contact \
                  WHERE is_active AND ($1 OR tenant_id = $2 OR created_by = $2) LIMIT 2000",
            )
            .bind(user.is_admin())
            .bind(&user.id)
            .fetch_all(&ctx.pool)
            .await?;
            if rows.len() == 2000 {
                return Err(Stop::Forward("more contacts than the list holds"));
            }
            let mut all: Vec<Offer> = rows.into_iter().map(|c| Offer { id: c.id.clone(), label: c.name() }).collect();
            all.sort_by_cached_key(|offer| folded(&offer.label));
            all
        }
        "schedule_activity" => {
            let rows: Vec<(String, Option<String>, Option<String>)> = sqlx::query_as(
                "SELECT a.id, a.wbs_code, a.name FROM oe_schedule_activity a \
                   JOIN oe_schedule_schedule s ON s.id = a.schedule_id \
                  WHERE s.project_id = $1 ORDER BY a.wbs_code, a.name LIMIT 5000",
            )
            .bind(ctx.project()?)
            .fetch_all(&ctx.pool)
            .await?;
            rows.into_iter()
                .map(|(id, wbs, name)| {
                    let parts: Vec<String> = [wbs, name].into_iter().flatten().filter(|p| !p.is_empty()).collect();
                    Offer { id, label: parts.join(" ") }
                })
                .collect()
        }
        _ => return Err(Stop::Forward("Python reads the records of other modules")),
    };
    let needle = folded(q.trim());
    if !needle.is_empty() {
        offered.retain(|offer| folded(&offer.label).contains(&needle));
    }
    let total = offered.len();
    offered.truncate(limit);
    Reply::json(&Offered { items: offered, total, available: true, reason: None, offset: 0, limit })
}

#[derive(Clone, Copy, Serialize)]
struct Allowed {
    edit: bool,
    delete: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    link_evidence: Option<bool>,
}

#[derive(Clone, Copy, Serialize)]
struct Reasons {
    #[serde(skip_serializing_if = "Option::is_none")]
    edit: Option<&'static str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    delete: Option<&'static str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    link_evidence: Option<&'static str>,
}

#[derive(Clone, Copy, Serialize)]
struct Flags {
    can: Allowed,
    can_reason: Reasons,
}

impl Flags {
    fn new(code: Option<&'static str>, link: Option<Option<&'static str>>) -> Self {
        Self {
            can: Allowed { edit: code.is_none(), delete: code.is_none(), link_evidence: link.map(|c| c.is_none()) },
            can_reason: Reasons { edit: code, delete: code, link_evidence: link.flatten() },
        }
    }
}

/// `caps.plan_row`: who may change the plan, and whether the concept state lets them.
async fn plan_row(ctx: &Ctx, user: &Principal) -> Result<Flags, Stop> {
    let project = ctx.project()?;
    let modelled: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_governance_model WHERE project_id = $1)")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;
    // Without the permission the owner or deputy of the hosting area may still manage.
    let manage = ctx.holds(user, "quality_concept.manage")?;
    if !manage && modelled {
        return Err(Stop::Forward("the areas of the phase model decide who manages"));
    }
    let state: Option<String> = sqlx::query_scalar("SELECT state FROM oe_qconcept_concept WHERE project_id = $1")
        .bind(project)
        .fetch_optional(&ctx.pool)
        .await?;
    let code = match state.as_deref() {
        _ if !manage => Some("manage_required"),
        None => Some("concept_missing"),
        Some("binding") if modelled => return Err(Stop::Forward("the gates of the phase model decide")),
        Some("binding") => Some("binding_requires_reopen"),
        Some("draft" | "revising") => None,
        Some(_) => Some("concept_not_editable"),
    };
    Ok(Flags::new(code, None))
}

/// `references.user_names`: a user without a name is left out.
async fn user_names(pool: &Db, ids: Vec<String>) -> Result<HashMap<String, String>, Stop> {
    let rows: Vec<(String, String)> =
        sqlx::query_as("SELECT id, full_name FROM oe_users_user WHERE id = ANY($1) AND full_name <> ''")
            .bind(ids)
            .fetch_all(pool)
            .await?;
    Ok(rows.into_iter().collect())
}

#[derive(sqlx::FromRow)]
struct StandardRow {
    code: String,
    edition: String,
    title: String,
    family_code: Option<String>,
    discipline: String,
    package_refs: String,
    source_url: Option<String>,
    mandate: String,
    note: String,
    id: String,
    project_id: String,
    created: String,
    updated: String,
}

#[derive(Serialize)]
struct Standard {
    #[serde(flatten)]
    row: StandardOut,
    #[serde(flatten)]
    flags: Flags,
}

#[derive(Serialize)]
struct StandardOut {
    project_id: String,
    code: String,
    edition: String,
    title: String,
    family_code: Option<String>,
    discipline: String,
    package_refs: Vec<Value>,
    source_url: Option<String>,
    mandate: String,
    note: String,
    id: String,
    created_at: String,
    updated_at: String,
}

/// The standards of a project, or the one with this id.
async fn read_standards<'e>(
    db: impl PgExecutor<'e>,
    project: &str,
    id: Option<&str>,
) -> Result<Vec<StandardOut>, Stop> {
    let sql = concat!(
        "SELECT t.code, t.edition, t.title, t.family_code, t.discipline, t.package_refs::text AS package_refs, \
         t.source_url, t.mandate, t.note, t.id, t.project_id, ",
        iso!("t.created_at"),
        " AS created, ",
        iso!("t.updated_at"),
        " AS updated FROM oe_qconcept_standard t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.id = $2) \
         ORDER BY t.created_at"
    );
    let rows: Vec<StandardRow> = sqlx::query_as(sql).bind(project).bind(id).fetch_all(db).await.map_err(failed)?;
    rows.into_iter()
        .map(|row| {
            Ok(StandardOut {
                project_id: row.project_id,
                code: row.code,
                edition: row.edition,
                title: row.title,
                family_code: row.family_code,
                discipline: row.discipline,
                package_refs: json::list(&row.package_refs)?,
                source_url: row.source_url,
                mandate: row.mandate,
                note: row.note,
                id: row.id,
                created_at: row.created,
                updated_at: row.updated,
            })
        })
        .collect()
}

async fn standards(ctx: Ctx, user: Principal) -> Outcome {
    let flags = plan_row(&ctx, &user).await?;
    let rows = read_standards(&ctx.pool, ctx.project()?, None).await?;
    Paged::answer(rows.into_iter().map(|row| Standard { row, flags }).collect())
}

#[derive(sqlx::FromRow)]
struct StageRow {
    code: String,
    sort_order: i32,
    name_override: String,
    owner_user_id: Option<String>,
    release_party_role: String,
    release_user_ids: String,
    preconditions: String,
    evidence_types: String,
    applies_to: String,
    catalogue_code: String,
    id: String,
    project_id: String,
    created: String,
    updated: String,
}

#[derive(Serialize)]
struct Stage {
    #[serde(flatten)]
    row: StageOut,
    #[serde(flatten)]
    flags: Flags,
    owner_user_id_name: Option<String>,
    release_user_names: Vec<Option<String>>,
}

#[derive(Serialize)]
struct StageOut {
    project_id: String,
    code: String,
    order: i32,
    name_override: String,
    owner_user_id: Option<String>,
    release_party_role: String,
    release_user_ids: Vec<String>,
    preconditions: Vec<Value>,
    evidence_types: Vec<Value>,
    applies_to: Map<String, Value>,
    catalogue_code: String,
    id: String,
    created_at: String,
    updated_at: String,
}

async fn read_stages<'e>(db: impl PgExecutor<'e>, project: &str, id: Option<&str>) -> Result<Vec<StageOut>, Stop> {
    let sql = concat!(
        "SELECT t.code, t.sort_order, t.name_override, t.owner_user_id, t.release_party_role, \
         t.release_user_ids::text AS release_user_ids, t.preconditions::text AS preconditions, \
         t.evidence_types::text AS evidence_types, t.applies_to::text AS applies_to, t.catalogue_code, t.id, \
         t.project_id, ",
        iso!("t.created_at"),
        " AS created, ",
        iso!("t.updated_at"),
        " AS updated FROM oe_qconcept_stage_def t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.id = $2) \
         ORDER BY t.sort_order"
    );
    let rows: Vec<StageRow> = sqlx::query_as(sql).bind(project).bind(id).fetch_all(db).await.map_err(failed)?;
    rows.into_iter()
        .map(|row| {
            Ok(StageOut {
                project_id: row.project_id,
                code: row.code,
                order: row.sort_order,
                name_override: row.name_override,
                owner_user_id: row.owner_user_id,
                release_party_role: row.release_party_role,
                release_user_ids: json::texts(&row.release_user_ids)?,
                preconditions: json::list(&row.preconditions)?,
                evidence_types: json::list(&row.evidence_types)?,
                applies_to: record(&row.applies_to)?,
                catalogue_code: row.catalogue_code,
                id: row.id,
                created_at: row.created,
                updated_at: row.updated,
            })
        })
        .collect()
}

async fn stages(ctx: Ctx, user: Principal) -> Outcome {
    let flags = plan_row(&ctx, &user).await?;
    let rows = read_stages(&ctx.pool, ctx.project()?, None).await?;
    let wanted = rows.iter().flat_map(|s| s.owner_user_id.iter().chain(&s.release_user_ids)).cloned().collect();
    let names = user_names(&ctx.pool, wanted).await?;
    let items = rows
        .into_iter()
        .map(|row| Stage {
            owner_user_id_name: row.owner_user_id.as_ref().and_then(|id| names.get(id)).cloned(),
            release_user_names: row.release_user_ids.iter().map(|id| names.get(id).cloned()).collect(),
            row,
            flags,
        })
        .collect();
    Paged::answer(items)
}

#[derive(sqlx::FromRow)]
struct ReportRow {
    subject: String,
    expert_contact_id: Option<String>,
    trigger: String,
    frequency: String,
    due_dates: String,
    commitment_ref: Option<String>,
    state: String,
    id: String,
    project_id: String,
    created: String,
    updated: String,
}

#[derive(Serialize)]
struct Report {
    #[serde(flatten)]
    row: ReportOut,
    #[serde(flatten)]
    flags: Flags,
    expert_contact_label: Option<String>,
}

#[derive(Serialize)]
struct ReportOut {
    project_id: String,
    subject: String,
    expert_contact_id: Option<String>,
    trigger: String,
    frequency: String,
    due_dates: Vec<Value>,
    commitment_ref: Option<String>,
    state: String,
    id: String,
    created_at: String,
    updated_at: String,
}

#[derive(sqlx::FromRow)]
struct Contact {
    id: String,
    first_name: Option<String>,
    last_name: Option<String>,
    company_name: Option<String>,
    primary_email: Option<String>,
}

impl Contact {
    /// `references._contact_name`.
    fn name(self) -> String {
        let filled = |part: &Option<String>| part.clone().filter(|p| !p.is_empty());
        let person: Vec<String> = [&self.first_name, &self.last_name].into_iter().filter_map(filled).collect();
        let parts: Vec<String> = [filled(&self.company_name), Some(person.join(" ")).filter(|p| !p.is_empty())]
            .into_iter()
            .flatten()
            .collect();
        if parts.is_empty() { filled(&self.primary_email).unwrap_or(self.id) } else { parts.join(" / ") }
    }
}

async fn read_reports<'e>(db: impl PgExecutor<'e>, project: &str, id: Option<&str>) -> Result<Vec<ReportOut>, Stop> {
    let sql = concat!(
        "SELECT t.subject, t.expert_contact_id, t.trigger, t.frequency, t.due_dates::text AS due_dates, \
         t.commitment_ref, t.state, t.id, t.project_id, ",
        iso!("t.created_at"),
        " AS created, ",
        iso!("t.updated_at"),
        " AS updated FROM oe_qconcept_expert_report t WHERE t.project_id = $1 AND ($2::text IS NULL OR t.id = $2) \
         ORDER BY t.created_at"
    );
    let rows: Vec<ReportRow> = sqlx::query_as(sql).bind(project).bind(id).fetch_all(db).await.map_err(failed)?;
    rows.into_iter()
        .map(|row| {
            Ok(ReportOut {
                project_id: row.project_id,
                subject: row.subject,
                expert_contact_id: row.expert_contact_id,
                trigger: row.trigger,
                frequency: row.frequency,
                due_dates: json::list(&row.due_dates)?,
                commitment_ref: row.commitment_ref,
                state: row.state,
                id: row.id,
                created_at: row.created,
                updated_at: row.updated,
            })
        })
        .collect()
}

async fn expert_reports(ctx: Ctx, user: Principal) -> Outcome {
    let edit = (!ctx.holds(&user, "quality_concept.edit")?).then_some("edit_required");
    let flags = Flags::new(edit, Some(edit));
    let rows = read_reports(&ctx.pool, ctx.project()?, None).await?;
    let wanted: Vec<String> = rows.iter().filter_map(|row| row.expert_contact_id.clone()).collect();
    let names = contact_names(&ctx.pool, wanted).await?;
    let items = rows
        .into_iter()
        .map(|row| Report {
            expert_contact_label: row.expert_contact_id.as_ref().and_then(|id| names.get(id)).cloned(),
            row,
            flags,
        })
        .collect();
    Paged::answer(items)
}

#[derive(sqlx::FromRow)]
struct RevisionRow {
    concept_id: String,
    revision_no: i32,
    reason: String,
    snapshot: String,
    created_by: Option<String>,
    id: String,
    project_id: String,
    created: String,
    updated: String,
}

#[derive(Serialize)]
struct Revision {
    project_id: String,
    concept_id: String,
    revision_no: i32,
    reason: String,
    snapshot: Map<String, Value>,
    created_by: Option<String>,
    id: String,
    created_at: String,
    updated_at: String,
    created_by_name: Option<String>,
}

async fn revisions(ctx: Ctx, _: Principal) -> Outcome {
    let sql = concat!(
        "SELECT t.concept_id, t.revision_no, t.reason, t.snapshot::text AS snapshot, t.created_by, t.id, \
         t.project_id, ",
        iso!("t.created_at"),
        " AS created, ",
        iso!("t.updated_at"),
        " AS updated FROM oe_qconcept_revision t WHERE t.project_id = $1 ORDER BY t.revision_no"
    );
    let rows: Vec<RevisionRow> = sqlx::query_as(sql).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    let wanted = rows.iter().filter_map(|row| row.created_by.clone()).collect();
    let names = user_names(&ctx.pool, wanted).await?;
    let items = rows
        .into_iter()
        .map(|row| {
            Ok(Revision {
                created_by_name: row.created_by.as_ref().and_then(|id| names.get(id)).cloned(),
                project_id: row.project_id,
                concept_id: row.concept_id,
                revision_no: row.revision_no,
                reason: row.reason,
                snapshot: record(&row.snapshot)?,
                created_by: row.created_by,
                id: row.id,
                created_at: row.created,
                updated_at: row.updated,
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Paged::answer(items)
}

#[derive(Serialize, sqlx::FromRow)]
struct Requirement {
    id: String,
    category: String,
    entity: String,
    attribute: String,
    constraint_value: String,
    unit: String,
    source_ref: String,
    verification_method: String,
    status: String,
    rationale: String,
}

async fn requirements(ctx: Ctx, _: Principal) -> Outcome {
    let concept: Option<Option<String>> =
        sqlx::query_scalar("SELECT requirement_set_id FROM oe_qconcept_concept WHERE project_id = $1")
            .bind(ctx.project()?)
            .fetch_optional(&ctx.pool)
            .await?;
    let set = concept.ok_or(Stop::Forward("Python translates this refusal"))?;
    let items: Vec<Requirement> = sqlx::query_as(
        "SELECT id, category, entity, attribute, constraint_value, unit, source_ref, verification_method, status, \
         rationale FROM oe_requirements_item WHERE requirement_set_id = $1 ORDER BY created_at",
    )
    .bind(set)
    .fetch_all(&ctx.pool)
    .await?;
    Paged::answer(items)
}

// Last, so that the macros above are known in it.
mod permit_conditions;
mod write;
