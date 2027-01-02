//! Applications to the authorities and the conditions their permits carry, each with what the caller may do.

use std::collections::HashMap;

use guards::Caller;
use http::Method;
use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop, ask,
    catalogues::{self, Named},
    stored::{Id, Stored, failed},
    text::is_id,
};
use serde::{Serialize, Serializer};
use serde_json::Value;
use sqlx::{FromRow, PgConnection};
use time::{Date, OffsetDateTime};

mod applications;
mod clock;
mod conditions;
mod decide;
mod drawer;
mod filings;
mod findings;
mod gates;
mod guards;
mod limit;
mod milestone;
mod outlook;
mod own;
mod register;
mod requirement;
mod requirements;
mod roadmap;
mod schema;
mod types;
mod write;

const READ: &str = "permits.read";
const VIEWS: [&str; 5] = ["before_start", "before_occupation", "ongoing_hse", "overdue", "mine"];

#[must_use]
pub fn module() -> Module {
    let project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    Module::new("permits")
        .get(
            "list_applications",
            "/api/v1/permits/projects/{project_id}/applications",
            project,
            State::On,
            applications,
        )
        .reading(|ctx| ask::id(ctx, "requirement_id").map(|_| ()))
        .get(
            "list_requirements",
            "/api/v1/permits/projects/{project_id}/requirements",
            project,
            State::On,
            requirement::list,
        )
        .get("timeline", "/api/v1/permits/projects/{project_id}/timeline", project, State::On, outlook::show)
        .reading(|ctx| ask::day(ctx, "today").map(|_| ()))
        .get(
            "get_application",
            "/api/v1/permits/projects/{project_id}/applications/{application_id}",
            project,
            State::On,
            drawer::show,
        )
        .reading(|ctx| ask::day(ctx, "today").map(|_| ()))
        .get(
            "deemed",
            "/api/v1/permits/projects/{project_id}/applications/{application_id}/deemed",
            project,
            State::On,
            drawer::deemed,
        )
        .reading(|ctx| ask::day(ctx, "today").map(|_| ()))
        .get("readiness", "/api/v1/permits/projects/{project_id}/readiness", project, State::On, gates::readiness)
        .reading(gates::asked)
        .get("validation", "/api/v1/permits/projects/{project_id}/validation", project, State::On, findings::validation)
        .reading(|ctx| ask::day(ctx, "today").map(|_| ()))
        .get("list_conditions", "/api/v1/permits/projects/{project_id}/conditions", project, State::On, conditions)
        .reading(|ctx| Asked::read(ctx).map(|_| ()))
        .get(
            "get_condition",
            "/api/v1/permits/projects/{project_id}/conditions/{condition_id}",
            project,
            State::On,
            condition,
        )
        .get("list_catalogues", "/api/v1/permits/catalogues", Access::Permission(READ), State::On, list_catalogues)
        .get(
            "get_shipped_catalogue",
            "/api/v1/permits/catalogues/shipped/{catalogue_id}",
            Access::NoProject { permission: Some(READ), reason: "the shipped catalogues belong to no project" },
            State::On,
            shipped_catalogue,
        )
        .get(
            "diff_catalogue",
            "/api/v1/permits/catalogues/{catalogue_id}/diff",
            Access::NoProject {
                permission: Some(READ),
                reason: "a catalogue belongs to the user who wrote it, and only that user finds it",
            },
            State::On,
            diff_catalogue,
        )
        .get(
            "get_catalogue",
            "/api/v1/permits/catalogues/{catalogue_id}",
            Access::NoProject {
                permission: Some(READ),
                reason: "a catalogue belongs to the user who wrote it, and only that user finds it",
            },
            State::On,
            own::get,
        )
        .write_body(
            "create_catalogue",
            Method::POST,
            "/api/v1/permits/catalogues",
            Access::Permission("permits.catalogue"),
            State::On,
            own::create,
        )
        .write_body(
            "update_catalogue",
            Method::PATCH,
            "/api/v1/permits/catalogues/{catalogue_id}",
            Access::NoProject {
                permission: Some("permits.catalogue"),
                reason: "a catalogue belongs to the user who wrote it, and only that user finds it",
            },
            State::On,
            own::update,
        )
        .get("get_roadmap", "/api/v1/permits/projects/{project_id}/roadmap", project, State::On, register::roadmap)
        .get("list_permits", "/api/v1/permits/projects/{project_id}/permits", project, State::On, register::permits)
        .reading(|ctx| ask::day(ctx, "today").map(|_| ()))
        .write_body(
            "transition_permit",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/permits/{permit_id}/transition",
            Access::Project { permission: Some("permits.manage"), rule: Rule::Shared },
            State::On,
            write::transition,
        )
        .write_body(
            "start_notice",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/permits/{permit_id}/start-notice",
            conditions::PROJECT_EDIT,
            State::On,
            write::start,
        )
        .write_body(
            "resumption_notice",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/permits/{permit_id}/resumption",
            conditions::PROJECT_EDIT,
            State::On,
            write::resume,
        )
        .write(
            "push_milestone",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/requirements/{requirement_id}/push-milestone",
            conditions::PROJECT_EDIT,
            State::On,
            milestone::push,
        )
        .write_body(
            "record_decision",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/applications/{application_id}/decision",
            conditions::PROJECT_MANAGE,
            State::On,
            decide::decide,
        )
        .write_body(
            "put_dependencies",
            Method::PUT,
            "/api/v1/permits/projects/{project_id}/requirements/{requirement_id}/dependencies",
            conditions::PROJECT_MANAGE,
            State::On,
            requirements::depend,
        )
        .write(
            "delete_requirement",
            Method::DELETE,
            "/api/v1/permits/projects/{project_id}/requirements/{requirement_id}",
            conditions::PROJECT_MANAGE,
            State::On,
            requirements::delete,
        )
        .reading(|ctx| ask::id(ctx, "change_request_id").map(|_| ()))
        .write_body(
            "create_condition",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/permits/{permit_id}/conditions",
            conditions::PROJECT_MANAGE,
            State::On,
            conditions::create,
        )
        .write_body(
            "propose_conditions",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/permits/{permit_id}/condition-proposals",
            conditions::PROJECT_EDIT,
            State::On,
            conditions::propose,
        )
        .write_body(
            "assign_owner",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/conditions/assign",
            conditions::PROJECT_MANAGE,
            State::On,
            conditions::assign,
        )
        .write_body(
            "patch_condition",
            Method::PATCH,
            "/api/v1/permits/projects/{project_id}/conditions/{condition_id}",
            conditions::PROJECT_EDIT,
            State::On,
            conditions::update,
        )
        .write_body(
            "add_evidence",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/conditions/{condition_id}/evidence",
            conditions::PROJECT_EDIT,
            State::On,
            conditions::add_evidence,
        )
        .write(
            "remove_evidence",
            Method::DELETE,
            "/api/v1/permits/projects/{project_id}/conditions/{condition_id}/evidence/{evidence_id}",
            conditions::PROJECT_EDIT,
            State::On,
            conditions::remove_evidence,
        )
        .write(
            "submit_evidence",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/conditions/{condition_id}/submit-evidence",
            conditions::PROJECT_EDIT,
            State::On,
            conditions::submit_evidence,
        )
        .write_body(
            "discharge",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/conditions/{condition_id}/discharge",
            conditions::PROJECT_VERIFY,
            State::On,
            conditions::discharge,
        )
        .write_body(
            "breach",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/conditions/{condition_id}/breach",
            conditions::PROJECT_EDIT,
            State::On,
            conditions::breach,
        )
        .write_body(
            "in_compliance",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/conditions/{condition_id}/in-compliance",
            conditions::PROJECT_EDIT,
            State::On,
            conditions::in_compliance,
        )
        .write_body(
            "confirm_proposal",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/conditions/{condition_id}/confirm",
            conditions::PROJECT_EDIT,
            State::On,
            conditions::confirm,
        )
        .write_body(
            "patch_application",
            Method::PATCH,
            "/api/v1/permits/projects/{project_id}/applications/{application_id}",
            conditions::PROJECT_EDIT,
            State::On,
            applications::patch,
        )
        .write_body(
            "transition_application",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/applications/{application_id}/transition",
            conditions::PROJECT_EDIT,
            State::On,
            applications::transition,
        )
        .write(
            "escalate",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/conditions/escalate",
            conditions::PROJECT_MANAGE,
            State::On,
            applications::escalate,
        )
        .write_body(
            "create_application",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/applications",
            conditions::PROJECT_EDIT,
            State::On,
            filings::create,
        )
        .write_body(
            "add_clock_event",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/applications/{application_id}/clock-events",
            conditions::PROJECT_EDIT,
            State::On,
            filings::tick,
        )
        .write_body(
            "correct_decision",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/decisions/{decision_id}/correct",
            conditions::PROJECT_MANAGE,
            State::On,
            filings::correct,
        )
        .write(
            "complete_register",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/decisions/{decision_id}/complete-register",
            conditions::PROJECT_MANAGE,
            State::On,
            filings::complete,
        )
        .write_body(
            "interruption_notice",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/permits/{permit_id}/interruption",
            conditions::PROJECT_EDIT,
            State::On,
            write::interrupt,
        )
        .write_body(
            "patch_requirement",
            Method::PATCH,
            "/api/v1/permits/projects/{project_id}/requirements/{requirement_id}",
            conditions::PROJECT_EDIT,
            State::On,
            requirement::patch,
        )
        .write_body(
            "create_requirement",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/requirements",
            conditions::PROJECT_MANAGE,
            State::On,
            requirement::create,
        )
        .write_body(
            "put_roadmap",
            Method::PUT,
            "/api/v1/permits/projects/{project_id}/roadmap",
            conditions::PROJECT_MANAGE,
            State::On,
            roadmap::set,
        )
        .write_body(
            "propose",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/roadmap/propose",
            project,
            State::On,
            roadmap::propose,
        )
        .write_body(
            "accept",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/roadmap/accept",
            conditions::PROJECT_MANAGE,
            State::On,
            roadmap::accept,
        )
        .write_body(
            "condition_requirement",
            Method::POST,
            "/api/v1/permits/projects/{project_id}/conditions/{condition_id}/requirement",
            conditions::PROJECT_EDIT,
            State::On,
            limit::track,
        )
}

const KIND: &str = "permit_type";

/// The shipped and the own catalogues, the shipped ones with what they speak for.
async fn list_catalogues(ctx: Ctx, user: Principal) -> Outcome {
    let mut items = catalogues::available(&ctx, &user, KIND, None).await?;
    for item in &mut items {
        if item.get("source").and_then(Value::as_str) != Some("shipped") {
            continue;
        }
        let id = item.get("id").and_then(Value::as_str).unwrap_or_default().to_owned();
        if let Some(body) = catalogues::body(&ctx, KIND, &id, None)? {
            for key in ["jurisdiction", "extends"] {
                item.insert(key.to_owned(), body.get(key).cloned().unwrap_or(Value::Null));
            }
        }
    }
    catalogues::page(&items)
}

/// `merged`: the lists of the whole `extends` chain, a catalogue's own entry replacing its parent's
/// of the same code in the parent's place.
async fn shipped_catalogue(ctx: Ctx, _: Principal) -> Outcome {
    const UNSURE: Stop = Stop::Forward("Python words or reads this");
    if ctx.state.active_pack()?.is_some() {
        return Err(Stop::Forward("the active pack may bring catalogues of its own"));
    }
    let first = catalogues::body(&ctx, KIND, ctx.word("catalogue_id")?, None)?.ok_or(UNSURE)?;
    let mut chain = vec![first.clone()];
    while let Some(parent) = chain.last().and_then(|body| body.get("extends")?.as_str()) {
        if chain.iter().any(|body| body.get("id").and_then(Value::as_str) == Some(parent)) {
            return Err(UNSURE);
        }
        let parent = catalogues::body(&ctx, KIND, parent, None)?.ok_or(UNSURE)?;
        chain.push(parent);
    }
    let mut whole = (*first).clone();
    for list in ["permit_types", "condition_kinds"] {
        let mut entries: Vec<&Value> = Vec::new();
        for body in chain.iter().rev() {
            for entry in body.get(list).and_then(Value::as_array).ok_or(UNSURE)? {
                let code = entry.get("code").ok_or(UNSURE)?;
                match entries.iter().position(|held| held.get("code") == Some(code)) {
                    Some(at) => entries[at] = entry,
                    None => entries.push(entry),
                }
            }
        }
        whole.insert(list.to_owned(), Value::Array(entries.into_iter().cloned().collect()));
    }
    catalogues::answer(&whole)
}

async fn diff_catalogue(ctx: Ctx, user: Principal) -> Outcome {
    let named = Named { module: "permits", prefix: "permits.errors" };
    catalogues::changes(&ctx, &user, Some("permit_type"), named).await
}

fn caller(ctx: &Ctx, user: &Principal) -> Result<Caller, Stop> {
    Ok(Caller {
        id: user.id.clone(),
        edit: ctx.holds(user, "permits.edit")?,
        manage: ctx.holds(user, "permits.manage")?,
        verify: ctx.holds(user, "permits.verify")?,
    })
}

#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: usize,
    offset: usize,
    limit: usize,
}

/// An empty list stands for a value that is not there.
fn or_empty<S: Serializer>(value: &Stored<Option<Vec<Value>>>, to: S) -> Result<S::Ok, S::Error> {
    value.0.as_deref().unwrap_or_default().serialize(to)
}

#[derive(Serialize, FromRow)]
struct Application {
    id: Id,
    requirement_id: Id,
    attempt: i32,
    kind: String,
    parent_permit_id: Option<Id>,
    #[serde(serialize_with = "or_empty")]
    discharges_condition_ids: Stored<Option<Vec<Value>>>,
    applicant_role: Option<String>,
    applicant_source: Option<String>,
    authority_name: String,
    authority_reference: String,
    submitted_at: Option<String>,
    received_at: Option<String>,
    validated_at: Option<String>,
    #[serde(serialize_with = "or_empty")]
    review_cycle_ids: Stored<Option<Vec<Value>>>,
    submission_id: Option<Id>,
    cde_container_id: Option<Id>,
    approval_instance_id: Option<Id>,
    state: String,
    appeal_note: String,
    #[serde(skip)]
    internal_review: Option<bool>,
}

#[derive(Serialize)]
struct With<'a, T, C> {
    #[serde(flatten)]
    row: &'a T,
    can: C,
}

async fn applications(ctx: Ctx, user: Principal) -> Outcome {
    let caller = caller(&ctx, &user)?;
    let rows: Vec<Application> = sqlx::query_as(
        "SELECT t.id, t.requirement_id, t.attempt, t.kind, t.parent_permit_id, \
                t.discharges_condition_ids::text AS discharges_condition_ids, \
                nullif(t.applicant_role, '') AS applicant_role, nullif(t.applicant_source, '') AS applicant_source, \
                t.authority_name, t.authority_reference, t.submitted_at::text AS submitted_at, \
                t.received_at::text AS received_at, t.validated_at::text AS validated_at, \
                t.review_cycle_ids::text AS review_cycle_ids, t.submission_id, t.cde_container_id, \
                t.approval_instance_id, t.status AS state, t.appeal_note, r.internal_review \
           FROM oe_permits_application t LEFT JOIN oe_permits_roadmap r ON r.project_id = t.project_id \
          WHERE t.project_id = $1 AND ($2::text IS NULL OR t.requirement_id = $2) \
          ORDER BY t.attempt, t.created_at",
    )
    .bind(ctx.project()?)
    .bind(ask::id(&ctx, "requirement_id")?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut items = Vec::with_capacity(rows.len());
    for row in &rows {
        let review = row.internal_review.ok_or(Stop::Forward("applications without a roadmap"))?;
        items.push(With { can: guards::application(&row.state, review, &caller), row });
    }
    Reply::json(&Page { total: items.len(), offset: 0, limit: items.len(), items })
}

#[derive(Serialize, FromRow)]
struct Condition {
    id: Id,
    permit_id: Id,
    number: String,
    text: String,
    kind: String,
    national_kind: String,
    trigger: String,
    stage_ref: String,
    event_text: String,
    due_date: Option<String>,
    topic: String,
    purpose: String,
    owner_user_id: Option<Id>,
    evidence_submitted_by: Option<Id>,
    responsible_party: String,
    requires_authority_approval: bool,
    evidence_required: String,
    requirement_id: Option<Id>,
    hse_relevant: bool,
    state: String,
    source: String,
    confidence: Option<Money>,
    text_span: String,
    passage: String,
    confirmed: bool,
    gate_condition_id: Option<Id>,
    original_id: Option<Id>,
    breach_ref_kind: String,
    breach_ref_id: Option<Id>,
    breach_note: String,
}

impl Condition {
    fn can(&self, evidence: i64, added: impl Iterator<Item = String>, caller: &Caller) -> guards::ConditionCan {
        let added: Vec<String> = added.collect();
        let submitted = self.evidence_submitted_by.as_ref().map(|id| id.0.as_str());
        let row = guards::Condition {
            status: &self.state,
            trigger: &self.trigger,
            owner: self.owner_user_id.as_ref().map(|id| id.0.as_str()),
            confirmed: self.confirmed,
            by_authority: self.requires_authority_approval,
            linked: self.requirement_id.is_some(),
            evidence,
            involved: added.iter().map(String::as_str).chain(submitted).collect(),
        };
        guards::condition(&row, caller)
    }
}

#[derive(FromRow)]
struct Listed {
    #[sqlx(flatten)]
    condition: Condition,
    permit_reference: String,
    permit_type_code: String,
    overdue: bool,
    evidence_count: i64,
    added_by: Vec<String>,
}

#[derive(Serialize)]
struct Shown<'a> {
    #[serde(flatten)]
    condition: &'a Condition,
    permit_reference: &'a str,
    permit_type_code: &'a str,
    overdue: bool,
    /// An overdue obligation does not suspend the permit, but it is a breach in the making.
    breach_risk: bool,
    evidence_count: i64,
    can: guards::ConditionCan,
}

macro_rules! conditions {
    ($more:literal, $rest:literal) => {
        concat!(
            "SELECT t.id, t.permit_id, t.number, t.text, t.kind, t.national_kind, t.trigger, t.stage_ref, \
                    t.event_text, t.due_date::text AS due_date, t.topic, t.purpose, t.owner_user_id, \
                    t.evidence_submitted_by, t.responsible_party, t.requires_authority_approval, \
                    t.evidence_required, t.requirement_id, coalesce(t.hse_override, t.topic IN \
                    ('hse', 'environment', 'noise', 'traffic', 'ecology', 'fire')) AS hse_relevant, \
                    t.status AS state, t.source, t.confidence, t.text_span, t.source_passage AS passage, \
                    t.confirmed, t.gate_condition_id, t.original_id, t.breach_ref_kind, t.breach_ref_id, \
                    t.breach_note",
            $more,
            " FROM oe_permits_condition t ",
            $rest
        )
    };
}

/// One condition of the project, for the answer of a write.
async fn condition_row(db: &mut PgConnection, project: &str, id: &str) -> Result<Option<Condition>, Stop> {
    let sql = conditions!("", "WHERE t.project_id = $1 AND t.id = $2");
    sqlx::query_as(sql).bind(project).bind(id).fetch_optional(db).await.map_err(failed)
}

/// Every condition that counts.
async fn counted(db: &mut PgConnection, project: &str) -> Result<Vec<Condition>, Stop> {
    let sql = conditions!(
        "",
        "WHERE t.project_id = $1 AND t.confirmed AND t.status <> 'superseded' \
         ORDER BY t.permit_id, t.number, t.created_at"
    );
    sqlx::query_as(sql).bind(project).fetch_all(db).await.map_err(failed)
}

struct Asked<'a> {
    trigger: Option<&'a str>,
    topic: Option<&'a str>,
    owner: Option<&'a str>,
    state: Option<&'a str>,
    overdue: Option<bool>,
    hse: Option<bool>,
    view: Option<&'a str>,
    proposals: bool,
    today: Date,
    offset: i64,
    limit: i64,
}

impl<'a> Asked<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            trigger: ask::text(ctx, "trigger", 0, 10_000)?,
            topic: ask::text(ctx, "topic", 0, 10_000)?,
            owner: ask::id(ctx, "owner_user_id")?,
            state: ask::text(ctx, "state", 0, 10_000)?,
            overdue: ask::flag(ctx, "overdue")?,
            hse: ask::flag(ctx, "hse")?,
            view: ask::one_of(ctx, "view", &VIEWS)?,
            proposals: ask::flag(ctx, "include_proposals")?.unwrap_or(false),
            today: ask::day(ctx, "today")?.unwrap_or_else(|| OffsetDateTime::now_utc().date()),
            offset: ask::whole(ctx, "offset", 0, 1_000_000_000)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 0, 1000)?.unwrap_or(0),
        })
    }

    fn keeps(&self, row: &Listed, user: &str) -> bool {
        let condition = &row.condition;
        let owner = condition.owner_user_id.as_ref().map(|id| id.0.as_str());
        let live = condition.state != "superseded";
        let view = match self.view {
            Some(view @ ("before_start" | "before_occupation")) => condition.trigger == view && live,
            Some("ongoing_hse") => (condition.trigger == "ongoing" || condition.hse_relevant) && live,
            Some("overdue") => row.overdue,
            Some("mine") => owner == Some(user) && live,
            _ => true,
        };
        view && (self.proposals || condition.confirmed)
            && self.trigger.is_none_or(|trigger| condition.trigger == trigger)
            && self.topic.is_none_or(|topic| condition.topic == topic)
            && self.owner.is_none_or(|asked| owner == Some(asked))
            && self.state.is_none_or(|state| condition.state == state)
            && self.overdue.is_none_or(|overdue| row.overdue == overdue)
            && self.hse.is_none_or(|hse| condition.hse_relevant == hse)
    }
}

async fn conditions(ctx: Ctx, user: Principal) -> Outcome {
    let asked = Asked::read(&ctx)?;
    let caller = caller(&ctx, &user)?;
    let mut rows: Vec<Listed> = sqlx::query_as(conditions!(
        ", coalesce(p.reference, '') AS permit_reference, coalesce(p.permit_type_code, '') AS permit_type_code, \
         coalesce(t.confirmed AND t.status IN ('open', 'evidence_submitted', 'discharge_applied', 'breach') \
                  AND t.due_date < $2, false) AS overdue, \
         coalesce(e.pieces, 0) AS evidence_count, coalesce(e.added_by, '{}') AS added_by",
        "LEFT JOIN oe_permits_permit p ON p.id = t.permit_id AND p.project_id = t.project_id \
         LEFT JOIN (SELECT condition_id, count(*) AS pieces, \
                           array_agg(added_by::text) FILTER (WHERE added_by IS NOT NULL) AS added_by \
                      FROM oe_permits_condition_evidence WHERE project_id = $1 GROUP BY condition_id) e \
                ON e.condition_id = t.id \
         WHERE t.project_id = $1 ORDER BY t.permit_id, t.number"
    ))
    .bind(ctx.project()?)
    .bind(asked.today)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    rows.retain(|row| asked.keeps(row, &user.id));
    let wanted = |number: i64| usize::try_from(number).unwrap_or(usize::MAX);
    let most = if asked.limit == 0 { usize::MAX } else { wanted(asked.limit) };
    let items: Vec<Shown<'_>> = rows
        .iter()
        .skip(wanted(asked.offset))
        .take(most)
        .map(|row| Shown {
            condition: &row.condition,
            permit_reference: &row.permit_reference,
            permit_type_code: &row.permit_type_code,
            overdue: row.overdue,
            breach_risk: row.overdue && row.condition.kind == "obligation",
            evidence_count: row.evidence_count,
            can: row.condition.can(row.evidence_count, row.added_by.iter().cloned(), &caller),
        })
        .collect();
    let limit = if asked.limit == 0 { items.len() } else { most };
    Reply::json(&Page { items, total: rows.len(), offset: wanted(asked.offset), limit })
}

#[derive(Serialize, FromRow)]
struct Evidence {
    id: Id,
    condition_id: Id,
    kind: String,
    ref_id: String,
    content_hash: String,
    note: String,
    added_by: Option<Id>,
    added_at: String,
    #[sqlx(skip)]
    ref_title: Option<String>,
    #[sqlx(skip)]
    ref_revision: Option<String>,
}

#[derive(Serialize, FromRow)]
struct Discharge {
    id: Id,
    condition_id: Id,
    mode: String,
    decided_by: Option<Id>,
    discharge_application_id: Option<Id>,
    verifier_user_id: Option<Id>,
    date: String,
    document_revision_id: Option<Id>,
    note: String,
    evidence_snapshot: Stored<Value>,
    carried_from_id: Option<Id>,
}

#[derive(Serialize)]
struct Detail<'a> {
    #[serde(flatten)]
    condition: &'a Condition,
    evidence: &'a [Evidence],
    discharges: Vec<Discharge>,
    can: guards::ConditionCan,
}

/// Python takes a few more spellings of an id than the one the tables hold.
fn spelled_otherwise(reference: &str) -> bool {
    let bare = reference.replace("urn:", "").replace("uuid:", "");
    !is_id(reference) && bare.trim_matches(['{', '}']).replace('-', "").chars().count() == 32
}

/// Name the document and the revision that a piece of evidence points to.
async fn name(ctx: &Ctx, project: &str, evidence: &mut [Evidence]) -> Result<(), Stop> {
    if !evidence.iter().any(|piece| piece.kind == "cde_revision") {
        return Ok(());
    }
    if evidence.iter().any(|piece| spelled_otherwise(&piece.ref_id)) {
        return Err(Stop::Forward("an id in another form"));
    }
    let revisions = evidence.iter().filter(|piece| piece.kind == "cde_revision" && is_id(&piece.ref_id));
    let ids: Vec<String> = revisions.map(|piece| piece.ref_id.clone()).collect();
    let found: Vec<(String, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT r.id::text, nullif(c.title, ''), nullif(r.revision_code, '') \
           FROM oe_cde_revision r JOIN oe_cde_container c ON c.id = r.container_id \
          WHERE r.id = ANY($1::text[]) AND c.project_id = $2",
    )
    .bind(ids)
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let named: HashMap<String, (Option<String>, Option<String>)> =
        found.into_iter().map(|(id, title, code)| (id, (title, code))).collect();
    for piece in evidence {
        if let Some((title, code)) = named.get(&piece.ref_id) {
            piece.ref_title.clone_from(title);
            piece.ref_revision.clone_from(code);
        }
    }
    Ok(())
}

async fn condition(ctx: Ctx, user: Principal) -> Outcome {
    let caller = caller(&ctx, &user)?;
    let (project, id) = (ctx.project()?, ctx.id("condition_id")?);
    let row: Option<Condition> = sqlx::query_as(conditions!("", "WHERE t.project_id = $1 AND t.id = $2"))
        .bind(project)
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such condition"))?;
    let mut evidence: Vec<Evidence> = sqlx::query_as(
        "SELECT id, condition_id, kind, ref_id, content_hash, note, added_by, \
                replace(to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
                        '.000000+', '+') AS added_at \
           FROM oe_permits_condition_evidence e WHERE project_id = $1 AND condition_id = $2 ORDER BY e.created_at",
    )
    .bind(project)
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    name(&ctx, project, &mut evidence).await?;
    let discharges: Vec<Discharge> = sqlx::query_as(
        "SELECT id, condition_id, mode, decided_by, discharge_application_id, verifier_user_id, \
                discharged_on::text AS date, document_revision_id, note, evidence_snapshot::text AS evidence_snapshot, \
                carried_from_id \
           FROM oe_permits_condition_discharge d WHERE project_id = $1 AND condition_id = $2 ORDER BY d.created_at",
    )
    .bind(project)
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let added = evidence.iter().filter_map(|piece| piece.added_by.as_ref().map(|id| id.0.clone()));
    let pieces = i64::try_from(evidence.len()).unwrap_or(i64::MAX);
    let can = row.can(pieces, added, &caller);
    Reply::json(&Detail { condition: &row, evidence: &evidence, discharges, can })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn spellings_of_an_id() {
        let id = "0b8e1d3c-2f4a-4c1e-9d7b-1a2b3c4d5e6f";
        assert!(!spelled_otherwise(id) && !spelled_otherwise("photo-17") && !spelled_otherwise(""));
        for other in [id.to_uppercase(), id.replace('-', ""), format!("{{{id}}}"), format!("urn:uuid:{id}")] {
            assert!(spelled_otherwise(&other), "{other}");
        }
    }
}
