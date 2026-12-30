//! Notices to a contractor with their remarks, their figures and what they can be drafted from.
//!
//! The files of a notice and the search in the register of norms stay with Python.

use std::collections::HashMap;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask,
    json::one_decimal,
    moment, projects,
    stored::{Id, Record, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

mod presets;
mod sources;

const READ: &str = "site_notices.read";

#[must_use]
pub fn module() -> Module {
    let project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let forms = Access::NoProject { permission: Some(READ), reason: "forms that are the same for everybody" };
    let visible = Access::NoProject { permission: Some(READ), reason: "the query keeps to the projects of the user" };
    let record = Access::NoProject { permission: Some(READ), reason: "the handler checks the project of the notice" };
    let module = Module::new("site_notices")
        .get("list_presets", "/api/v1/site-notices/presets", Access::Permission(READ), State::On, list_presets)
        .get("get_one_preset", "/api/v1/site-notices/presets/{code}", forms, State::On, one_preset)
        .get("list_notices", "/api/v1/site-notices/", visible, State::On, list)
        .get("notice_stats", "/api/v1/site-notices/stats", visible, State::On, stats)
        .get("list_candidates", "/api/v1/site-notices/candidates", project, State::On, sources::candidates)
        .reading(sources::query)
        .get("get_notice", "/api/v1/site-notices/{notice_id}", record, State::On, one)
        .get("issue_problems", "/api/v1/site-notices/{notice_id}/problems", record, State::On, problems);
    write::declare(module)
}

#[derive(Serialize)]
struct Presets {
    kinds: [&'static str; 4],
    sources: [&'static str; 5],
    presets: Vec<Map<String, Value>>,
}

async fn list_presets(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&Presets {
        kinds: ["site_instruction", "nonconformance_notice", "stop_work_order", "defect_notice"],
        sources: ["ncr", "inspection", "punch_item", "supervision_entry", "manual"],
        presets: presets::all(),
    })
}

async fn one_preset(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&presets::one(ctx.word("code")?))
}

#[derive(Serialize, FromRow)]
struct Notice {
    id: Id,
    project_id: Id,
    notice_number: Option<String>,
    kind: String,
    preset: String,
    language: String,
    status: String,
    subject: String,
    recipient_name: String,
    recipient_email: Option<String>,
    recipient_contact_id: Option<Id>,
    recipient_user_ids: Stored<Vec<String>>,
    sender_name: String,
    require_photo_evidence: bool,
    response_due_date: Option<String>,
    issued_at: Option<String>,
    issued_by: Option<String>,
    document_id: Option<Id>,
    docx_document_id: Option<Id>,
    cde_container_id: Option<Id>,
    cde_revision_id: Option<Id>,
    transmittal_id: Option<Id>,
    file_sha256: Option<String>,
    response_text: Option<String>,
    responded_at: Option<String>,
    escalated_at: Option<String>,
    escalation_level: i32,
    closed_at: Option<String>,
    verified_by: Option<String>,
    created_by: Option<String>,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    is_overdue: bool,
    #[sqlx(skip)]
    open_remarks: usize,
    /// Filled after a write only.
    #[sqlx(skip)]
    validation_warnings: [(); 0],
    #[sqlx(skip)]
    remarks: Vec<Remark>,
}

#[derive(Serialize, FromRow)]
struct Remark {
    id: Id,
    notice_id: Id,
    ordinal: i32,
    source_type: String,
    source_id: Option<String>,
    source_label: String,
    description: String,
    location: String,
    norm_ref: String,
    norm_clause_id: Option<String>,
    norm_source: String,
    required_action: String,
    due_date: Option<String>,
    status: String,
    response_text: Option<String>,
    responded_at: Option<String>,
    responded_by: Option<String>,
    evidence: Stored<Vec<Record>>,
    verified_at: Option<String>,
    verified_by: Option<String>,
    verifier_comment: Option<String>,
    rejection_count: i32,
    is_overdue: bool,
}

/// A remark nobody has answered by its day, on a notice that has been sent and not closed.
macro_rules! late {
    () => {
        "(n.status IN ('issued', 'responded', 'escalated') AND r.status = 'open' \
          AND coalesce(r.due_date < (now() AT TIME ZONE 'UTC')::date, false))"
    };
}

const REMARKS: &str = concat!(
    "SELECT r.id, r.notice_id, r.ordinal, r.source_type, r.source_id, r.source_label, r.description, r.location, \
     r.norm_ref, r.norm_clause_id, r.norm_source, r.required_action, r.due_date::text AS due_date, r.status, \
     r.response_text, ",
    moment!("r.responded_at"),
    " AS responded_at, r.responded_by, r.evidence::text AS evidence, ",
    moment!("r.verified_at"),
    " AS verified_at, r.verified_by, r.verifier_comment, r.rejection_count, ",
    late!(),
    " AS is_overdue FROM oe_site_notices_remark r JOIN oe_site_notices_notice n ON n.id = r.notice_id \
     WHERE r.notice_id = ANY($1) ORDER BY r.ordinal"
);

macro_rules! notices {
    ($($rest:tt)*) => {
        concat!(
            "SELECT t.id, t.project_id, t.notice_number, t.kind, t.preset, t.language, t.status, t.subject, \
             t.recipient_name, t.recipient_email, t.recipient_contact_id, \
             t.recipient_user_ids::text AS recipient_user_ids, t.sender_name, t.require_photo_evidence, \
             t.response_due_date::text AS response_due_date, ",
            moment!("t.issued_at"),
            " AS issued_at, t.issued_by, t.document_id, t.docx_document_id, t.cde_container_id, t.cde_revision_id, \
             t.transmittal_id, t.file_sha256, t.response_text, ",
            moment!("t.responded_at"),
            " AS responded_at, ",
            moment!("t.escalated_at"),
            " AS escalated_at, t.escalation_level, ",
            moment!("t.closed_at"),
            " AS closed_at, t.verified_by, t.created_by, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_site_notices_notice t ",
            $($rest)*
        )
    };
}

/// `$1` one project, `$2` whether the user sees every project, `$3` the user.
macro_rules! visible {
    () => {
        "WHERE ($1::text IS NULL OR t.project_id = $1) AND ($2 OR t.project_id IN (\
           SELECT p.id FROM oe_projects_project p WHERE p.owner_id = $3 \
              OR p.id IN (SELECT g.project_id FROM oe_teams_team g \
                            JOIN oe_teams_membership m ON m.team_id = g.id WHERE m.user_id = $3) \
              OR COALESCE(p.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
                 IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $3))) "
    };
}

mod write;

const LIST: &str = notices!(
    visible!(),
    "AND ($4::text IS NULL OR t.status = $4) AND ($5::text IS NULL OR t.kind = $5) \
     AND ($6::text IS NULL OR t.id IN (SELECT r.notice_id FROM oe_site_notices_remark r \
           WHERE r.source_type = $6 AND (r.source_id = $7 OR r.source_id LIKE $7 || ':%'))) \
     ORDER BY t.created_at DESC LIMIT 500"
);

async fn with_remarks(ctx: &Ctx, notices: Vec<Notice>) -> Result<Vec<Notice>, Stop> {
    let ids: Vec<&str> = notices.iter().map(|notice| notice.id.0.as_str()).collect();
    let rows: Vec<Remark> = sqlx::query_as(REMARKS).bind(ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    Ok(attach(notices, rows))
}

/// Give each notice its remarks and what is counted from them.
fn attach(mut notices: Vec<Notice>, rows: Vec<Remark>) -> Vec<Notice> {
    let mut by: HashMap<String, Vec<Remark>> = HashMap::new();
    for row in rows {
        by.entry(row.notice_id.0.clone()).or_default().push(row);
    }
    for notice in &mut notices {
        notice.remarks = by.remove(&notice.id.0).unwrap_or_default();
        notice.is_overdue = notice.remarks.iter().any(|remark| remark.is_overdue);
        notice.open_remarks = notice.remarks.iter().filter(|remark| remark.status != "verified").count();
    }
    notices
}

/// The project named in the query, once the user may open it.
async fn asked_project<'a>(ctx: &'a Ctx, user: &Principal) -> Result<Option<&'a str>, Stop> {
    let project = ask::id(ctx, "project_id")?;
    if let Some(project) = project {
        projects::check(&ctx.pool, project, user, Rule::Shared).await?;
    }
    Ok(project)
}

#[derive(Serialize)]
struct List {
    items: Vec<Notice>,
    total: usize,
}

async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let given = |name, longest| ask::text(&ctx, name, 0, longest).map(|text| text.filter(|text| !text.is_empty()));
    let status = given("status", 20)?;
    let kind = given("kind", 40)?;
    let source = given("source_type", 40)?.zip(given("source_id", 64)?);
    if source.is_some_and(|(_, id)| id.contains('\\')) {
        return Err(Stop::Forward("a pattern the database may refuse"));
    }
    let project = asked_project(&ctx, &user).await?;
    let late = status == Some("overdue");
    let rows: Vec<Notice> = sqlx::query_as(LIST)
        .bind(project)
        .bind(user.is_admin())
        .bind(&user.id)
        .bind(status.filter(|_| !late))
        .bind(kind)
        .bind(source.map(|(kind, _)| kind))
        .bind(source.map(|(_, id)| id))
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut items = with_remarks(&ctx, rows).await?;
    items.retain(|notice| !late || notice.is_overdue);
    let total = items.len();
    Reply::json(&List { items, total })
}

async fn load(ctx: &Ctx, user: &Principal) -> Result<Notice, Stop> {
    let row: Option<Notice> = sqlx::query_as(notices!("WHERE t.id = $1"))
        .bind(ctx.id("notice_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such notice"))?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    with_remarks(ctx, vec![row]).await?.pop().ok_or(Stop::Forward("no such notice"))
}

async fn one(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&load(&ctx, &user).await?)
}

async fn problems(ctx: Ctx, user: Principal) -> Outcome {
    let notice = load(&ctx, &user).await?;
    let mut found = Vec::new();
    if notice.status == "draft" {
        if notice.remarks.is_empty() {
            found.push(json!({"code": "no_remarks"}));
        }
        if py_strip(&notice.recipient_name).is_empty() {
            found.push(json!({"code": "no_recipient"}));
        }
        let needed = presets::required(&notice.preset, &notice.kind);
        for remark in &notice.remarks {
            if remark.due_date.is_none() {
                found.push(json!({"code": "no_due_date", "remark": remark.ordinal}));
            }
            for field in &needed {
                let value = match field.as_str() {
                    "norm_ref" => &remark.norm_ref,
                    "required_action" => &remark.required_action,
                    "location" => &remark.location,
                    "description" => &remark.description,
                    _ => return Err(Stop::Forward("a field this server does not know")),
                };
                if py_strip(value).is_empty() {
                    found.push(json!({"code": "missing_field", "field": field, "remark": remark.ordinal}));
                }
            }
        }
    }
    Reply::json(&json!({ "problems": found }))
}

const FIGURES: &str = concat!(
    "SELECT t.recipient_name, t.status, \
     (extract(epoch FROM t.closed_at - t.issued_at) * 1000000)::bigint AS took, \
     EXISTS (SELECT 1 FROM oe_site_notices_remark r JOIN oe_site_notices_notice n ON n.id = r.notice_id \
              WHERE r.notice_id = t.id AND ",
    late!(),
    ") AS late FROM oe_site_notices_notice t ",
    visible!(),
    "ORDER BY t.created_at DESC LIMIT 5000"
);

#[derive(FromRow)]
struct Figure {
    recipient_name: String,
    status: String,
    /// Microseconds from the notice being sent to it being closed.
    took: Option<i64>,
    late: bool,
}

#[derive(Default)]
struct Count {
    open: usize,
    overdue: usize,
    closed: usize,
    days: Vec<f64>,
}

impl Count {
    fn add(&mut self, row: &Figure) {
        if matches!(row.status.as_str(), "issued" | "responded" | "escalated") {
            self.open += 1;
            self.overdue += usize::from(row.late);
        } else if row.status == "closed" {
            self.closed += 1;
            self.days.extend(row.took.map(|took| took as f64 / 1e6 / 86400.0));
        }
    }

    fn average(&self) -> Option<f64> {
        (!self.days.is_empty()).then(|| one_decimal(self.days.iter().sum::<f64>() / self.days.len() as f64))
    }
}

#[derive(Serialize)]
struct Contractor<'a> {
    contractor: &'a str,
    open: usize,
    overdue: usize,
    closed: usize,
    avg_days_to_close: Option<f64>,
}

#[derive(Serialize)]
struct Stats<'a> {
    open: usize,
    overdue: usize,
    closed: usize,
    avg_days_to_close: Option<f64>,
    by_contractor: Vec<Contractor<'a>>,
}

async fn stats(ctx: Ctx, user: Principal) -> Outcome {
    let project = asked_project(&ctx, &user).await?;
    let rows: Vec<Figure> = sqlx::query_as(FIGURES)
        .bind(project)
        .bind(user.is_admin())
        .bind(&user.id)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut all = Count::default();
    let mut by: HashMap<&str, Count> = HashMap::new();
    for row in &rows {
        all.add(row);
        let name = Some(py_strip(&row.recipient_name)).filter(|name| !name.is_empty()).unwrap_or("-");
        by.entry(name).or_default().add(row);
    }
    let mut by_contractor: Vec<Contractor> = by
        .into_iter()
        .map(|(contractor, count)| Contractor {
            contractor,
            open: count.open,
            overdue: count.overdue,
            closed: count.closed,
            avg_days_to_close: count.average(),
        })
        .collect();
    by_contractor.sort_by(|a, b| (b.overdue, b.open, a.contractor).cmp(&(a.overdue, a.open, b.contractor)));
    Reply::json(&Stats {
        open: all.open,
        overdue: all.overdue,
        closed: all.closed,
        avg_days_to_close: all.average(),
        by_contractor,
    })
}
