//! Subcontractors: the register of firms and what hangs on their subcontracts.
//!
//! Every order ends in a unique column. A route that Python narrows to the projects of the caller
//! does it in the query, with the same rule: owner, team of the project or company that owns it.

use std::{collections::HashMap, sync::Arc};

use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop, ask,
    json::truthy,
    projects,
    stored::{Id, Record, Stored, failed},
    text::py_strip,
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sqlx::{FromRow, postgres::PgRow};
use time::{Date, Duration, OffsetDateTime};

mod bidders;
mod chain;
mod changes;
mod checks;
mod claims;
mod deductions;
mod eligibility;
mod events;
mod generated;
mod grid;
mod hakedis;
mod insurance;
mod judge;
mod office;
mod owner_chain;
mod paid;
mod papers;
mod payables;
mod ratings;
mod records;
mod signing;
mod statement;
mod suggested;
mod terms;
mod valuation;
mod write;

use generated::{
    ListPrequalifications, ListSubcontractors, PrequalificationResponse, SubcontractorContactResponse,
    SubcontractorListResponse, SubcontractorResponse, prequalification_response, subcontractor_contact_response,
    subcontractor_response,
};
use records::{
    Agreement, Certificate, Change, Document, LienWaiver, Line, Page, PaymentApplication, Rating, Retention,
    WorkPackage, certificate, change, document, lien_waiver, line, payment_application, rating, retention,
    work_package,
};

#[must_use]
pub fn module() -> Module {
    let permission = Some("subcontractors.read");
    let listed = Access::Permission("subcontractors.read");
    let by_id = Access::NoProject { permission, reason: "the handler checks the project of the subcontract" };
    let of_firm = Access::NoProject { permission, reason: "a firm belongs to no project" };
    let read = generated::declare(Module::new("subcontractors"))
        .get("list_certificates", "/api/v1/subcontractors/certificates/", listed, State::On, list_certificates)
        .get(
            "list_expiring_certificates",
            "/api/v1/subcontractors/certificates/expiring",
            listed,
            State::On,
            list_expiring_certificates,
        )
        .get(
            "get_firm_location",
            "/api/v1/subcontractors/subcontractors/{sub_id}/location",
            of_firm,
            State::On,
            terms::firm_location,
        )
        .get(
            "get_document_policy",
            "/api/v1/subcontractors/document-policy",
            Access::NoProject { permission, reason: "the handler checks the project named in the query" },
            State::On,
            document_policy,
        )
        .get("list_ratings", "/api/v1/subcontractors/ratings/", listed, State::On, list_ratings)
        .get(
            "list_agreements",
            "/api/v1/subcontractors/agreements/",
            Access::NoProject { permission, reason: "the handler checks the project named in the query" },
            State::On,
            list_agreements,
        )
        .get("list_work_packages", "/api/v1/subcontractors/work-packages/", listed, State::On, list_work_packages)
        .get(
            "list_payment_applications",
            "/api/v1/subcontractors/payment-applications/",
            listed,
            State::On,
            list_payment_applications,
        )
        .get(
            "list_payment_application_lines",
            "/api/v1/subcontractors/payment-applications/{payment_id}/lines",
            by_id,
            State::On,
            list_payment_application_lines,
        )
        .get(
            "payment_release_check",
            "/api/v1/subcontractors/payment-applications/{payment_id}/release-check",
            by_id,
            State::On,
            payment_release_check,
        )
        .get(
            "list_payment_application_lien_waivers",
            "/api/v1/subcontractors/payment-applications/{payment_id}/lien-waivers",
            by_id,
            State::On,
            list_payment_application_lien_waivers,
        )
        .get(
            "list_invoice_lien_waivers",
            "/api/v1/subcontractors/invoices/{invoice_id}/lien-waivers",
            Access::NoProject { permission, reason: "the handler checks the project of the invoice" },
            State::On,
            list_invoice_lien_waivers,
        )
        .get(
            "list_lien_waivers",
            "/api/v1/subcontractors/subcontractors/{sub_id}/lien-waivers",
            of_firm,
            State::On,
            list_lien_waivers,
        )
        .get("retention_ledger", "/api/v1/subcontractors/retention/ledger", listed, State::On, retention_ledger)
        .get(
            "list_agreement_changes",
            "/api/v1/subcontractors/agreements/{agreement_id}/changes/",
            by_id,
            State::On,
            list_agreement_changes,
        )
        .get(
            "owner_change_chain",
            "/api/v1/subcontractors/changes/by-owner-change/{owner_change_type}/{owner_change_id}",
            by_id,
            State::On,
            owner_chain::owner_change_chain,
        )
        .get(
            "get_payment_application_valuation_grid",
            "/api/v1/subcontractors/payment-applications/{payment_id}/valuation-grid",
            by_id,
            State::On,
            grid::valuation_grid,
        )
        .get(
            "agreement_change_sov_lines",
            "/api/v1/subcontractors/agreements/{agreement_id}/changes/sov-lines",
            by_id,
            State::On,
            agreement_change_sov_lines,
        )
        .get(
            "list_agreement_documents",
            "/api/v1/subcontractors/agreements/{agreement_id}/documents",
            by_id,
            State::On,
            list_agreement_documents,
        )
        .get(
            "get_agreement_terms",
            "/api/v1/subcontractors/agreements/{agreement_id}/terms",
            by_id,
            State::On,
            terms::get_agreement_terms,
        )
        .get(
            "award_eligibility",
            "/api/v1/subcontractors/subcontractors/{sub_id}/award-eligibility",
            of_firm,
            State::On,
            eligibility::award_eligibility,
        )
        .get(
            "vendor_eligibility",
            "/api/v1/subcontractors/vendors/by-contact/{contact_id}/eligibility",
            of_firm,
            State::On,
            eligibility::vendor_eligibility,
        )
        .get(
            "subcontractor_dashboard",
            "/api/v1/subcontractors/subcontractors/{sub_id}/dashboard",
            of_firm,
            State::On,
            eligibility::dashboard,
        )
        .get(
            "get_subcontractor_prequal",
            "/api/v1/subcontractors/subcontractors/{sub_id}/prequal",
            of_firm,
            State::On,
            eligibility::prequal,
        )
        .get(
            "list_unlinked_twins",
            "/api/v1/subcontractors/unlinked-twins/",
            Access::NoProject { permission, reason: "the handler checks the project named in the query" },
            State::On,
            eligibility::unlinked_twins,
        )
        .get("list_favourites", "/api/v1/subcontractors/favourites", listed, State::On, terms::list_favourites)
        .get(
            "get_sov_summary",
            "/api/v1/subcontractors/agreements/{agreement_id}/sov",
            by_id,
            State::On,
            terms::get_sov_summary,
        );
    let read = signing::routes(statement::routes(suggested::routes(checks::routes(read))));
    let read = hakedis::routes(deductions::routes(bidders::routes(insurance::routes(read))));
    paid::routes(ratings::routes(payables::routes(claims::routes(chain::routes(write::routes(read))))))
}

async fn list_subcontractors(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListSubcontractors::read(&ctx)?;
    // Python narrows by trade after it has cut the page.
    let rows: Vec<SubcontractorResponse> = sqlx::query_as(concat!(
        "SELECT ",
        subcontractor_response!(),
        "FROM oe_subcontractors_subcontractor t WHERE (NOT $1 OR t.is_active) \
         AND ($2::text IS NULL OR t.prequalification_status = $2) ORDER BY t.legal_name, t.id LIMIT $3 OFFSET $4"
    ))
    .bind(asked.active_only)
    .bind(asked.prequalification_status)
    .bind(asked.limit)
    .bind(asked.offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_subcontractors_subcontractor t WHERE (NOT $1 OR t.is_active) \
         AND ($2::text IS NULL OR t.prequalification_status = $2)",
    )
    .bind(asked.active_only)
    .bind(asked.prequalification_status)
    .fetch_one(&ctx.pool)
    .await?;
    let items = match asked.trade_category {
        Some(trade) => rows.into_iter().filter(|row| row.trade_categories.0.iter().any(|one| one == trade)).collect(),
        None => rows,
    };
    Reply::json(&SubcontractorListResponse { items, total, offset: asked.offset, limit: asked.limit })
}

async fn get_subcontractor(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<SubcontractorResponse> = sqlx::query_as(concat!(
        "SELECT ",
        subcontractor_response!(),
        "FROM oe_subcontractors_subcontractor t WHERE t.id = $1"
    ))
    .bind(ctx.id("sub_id")?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such firm"))?)
}

async fn list_prequalifications(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListPrequalifications::read(&ctx)?;
    macro_rules! rows {
        ($rest:literal) => {
            concat!("SELECT ", prequalification_response!(), "FROM oe_subcontractors_prequalification t ", $rest)
        };
    }
    // One filter at a time, the firm first. Without one Python lists what is submitted.
    let (sql, value) = match asked.subcontractor_id {
        Some(firm) => (rows!("WHERE t.subcontractor_id = $1 ORDER BY t.created_at DESC, t.id"), firm),
        None => (
            rows!("WHERE t.status = $1 ORDER BY t.created_at DESC, t.id LIMIT 50"),
            asked.status.unwrap_or("submitted"),
        ),
    };
    let rows: Vec<PrequalificationResponse> =
        sqlx::query_as(sql).bind(value).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

async fn list_subcontractor_contacts(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<SubcontractorContactResponse> = sqlx::query_as(concat!(
        "SELECT ",
        subcontractor_contact_response!(),
        "FROM oe_subcontractors_subcontractor_contact t WHERE t.subcontractor_id = $1 \
         ORDER BY t.\"primary\" DESC, t.name, t.id"
    ))
    .bind(ctx.id("sub_id")?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

/// The review of a certificate is kept in its metadata.
fn reviewed(mut row: Certificate) -> Result<Certificate, Stop> {
    let review = match row.metadata.0.get("review") {
        Some(Value::Object(review)) => Some(review),
        Some(other) if truthy(other) => return Err(Stop::Forward("a review of another shape")),
        _ => None,
    };
    let field = |name: &str| match review.and_then(|review| review.get(name)) {
        None => Ok(Value::Null),
        Some(value @ (Value::Null | Value::String(_))) => Ok(value.clone()),
        Some(_) => Err(Stop::Forward("a review of another shape")),
    };
    let (at, by) = (field("verified_at")?, field("verified_by")?);
    row.review_status = if matches!(row.status.as_str(), "revoked" | "expired") {
        row.status.clone()
    } else if truthy(&at) {
        "verified".into()
    } else {
        "awaiting_review".into()
    };
    row.verified_at = at;
    row.verified_by = by;
    Ok(row)
}

async fn list_certificates(ctx: Ctx, _: Principal) -> Outcome {
    let firm = ask::required(ask::id(&ctx, "subcontractor_id")?)?;
    let rows: Vec<Certificate> = sqlx::query_as(concat!(
        "SELECT ",
        certificate!(),
        "FROM oe_subcontractors_certificate t WHERE t.subcontractor_id = $1 ORDER BY t.valid_until, t.id"
    ))
    .bind(firm)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows.into_iter().map(reviewed).collect::<Result<Vec<_>, _>>()?)
}

#[derive(Serialize, FromRow)]
struct Expiry {
    certificate_id: Id,
    subcontractor_id: Id,
    cert_type: String,
    valid_until: String,
    days_until_expiry: i32,
    window: i32,
}

fn written(day: Date) -> String {
    format!("{:04}-{:02}-{:02}", day.year(), u8::from(day.month()), day.day())
}

/// Nothing further out than the widest of the three alert windows is listed, whatever is asked.
async fn list_expiring_certificates(ctx: Ctx, _: Principal) -> Outcome {
    let days = ask::whole(&ctx, "days", 1, 365)?.unwrap_or(60);
    let today: Date = OffsetDateTime::now_utc().date();
    let rows: Vec<Expiry> = sqlx::query_as(
        "SELECT t.id AS certificate_id, t.subcontractor_id, t.cert_type, \
                to_char(t.valid_until, 'YYYY-MM-DD') AS valid_until, t.valid_until - $1::text::date AS days_until_expiry, \
                CASE WHEN t.valid_until - $1::text::date <= 7 THEN 7 WHEN t.valid_until - $1::text::date <= 30 THEN 30 ELSE 60 END AS window \
           FROM oe_subcontractors_certificate t \
          WHERE t.valid_until BETWEEN $1::text::date AND $2::text::date AND NOT t.revoked ORDER BY t.valid_until, t.id",
    )
    .bind(written(today))
    .bind(written(today + Duration::days(days.min(60))))
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

async fn list_ratings(ctx: Ctx, _: Principal) -> Outcome {
    let firm = ask::required(ask::id(&ctx, "subcontractor_id")?)?;
    let mut rows: Vec<Rating> = sqlx::query_as(concat!(
        "SELECT ",
        rating!(),
        "FROM oe_subcontractors_rating t WHERE t.subcontractor_id = $1 ORDER BY t.period DESC, t.id"
    ))
    .bind(firm)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    for row in &mut rows {
        // Where a number came from stays inside.
        row.basis.0.retain(|key, _| key != "sources");
    }
    Reply::json(&rows)
}

async fn of_project(ctx: &Ctx, user: &Principal, project: &str) -> Result<(), Stop> {
    projects::check(&ctx.pool, project, user, Rule::Shared).await
}

/// Python checks the project of an agreement that is on file, and answers for one that is not.
async fn of_agreement(ctx: &Ctx, user: &Principal, agreement: &str) -> Result<(), Stop> {
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_subcontractors_agreement WHERE id = $1")
            .bind(agreement)
            .fetch_optional(&ctx.pool)
            .await?;
    match project {
        Some(project) => of_project(ctx, user, &project).await,
        None => Ok(()),
    }
}

/// The agreement a pay application belongs to, after the check of its project. None for one not on file.
async fn of_payment(ctx: &Ctx, user: &Principal, payment: &str) -> Result<Option<String>, Stop> {
    let agreement: Option<String> =
        sqlx::query_scalar("SELECT agreement_id FROM oe_subcontractors_payment_application WHERE id = $1")
            .bind(payment)
            .fetch_optional(&ctx.pool)
            .await?;
    if let Some(agreement) = &agreement {
        of_agreement(ctx, user, agreement).await?;
    }
    Ok(agreement)
}

/// The projects a user who is no administrator may open, with `$2` as their id.
macro_rules! visible {
    ($column:literal) => {
        concat!(
            $column,
            " IN (SELECT j.id FROM oe_projects_project j WHERE j.owner_id = $2 \
                 OR j.id IN (SELECT m.project_id FROM oe_teams_team m JOIN oe_teams_membership s ON s.team_id = m.id \
                              WHERE s.user_id = $2) \
                 OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
                    IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $2))"
        )
    };
}
pub(crate) use visible;

/// Whether pay applications under the agreement have a payment certificate: the standard of the
/// project's country, or lines the agreement or its contract bring themselves.
fn certified(row: &Agreement) -> Result<bool, Stop> {
    if row.country.as_deref().is_some_and(|country| py_strip(country).eq_ignore_ascii_case("TR")) {
        return Ok(true);
    }
    let configured = |settings: &Value| {
        settings
            .as_object()
            .is_some_and(|fields| ["preset", "lines"].iter().any(|name| fields.get(*name).is_some_and(truthy)))
    };
    if let Some(own @ Value::Object(_)) = row.metadata.0.get("hakedis") {
        return Ok(configured(own));
    }
    match &row.contract_hakedis {
        Some(text) => Ok(configured(&serde_json::from_str(text).map_err(|_| Stop::Forward("unread contract terms"))?)),
        None => Ok(false),
    }
}

macro_rules! agreements {
    ($rest:expr) => {
        concat!(
            "SELECT a.id, a.subcontractor_id, a.project_id, a.title, a.total_value, a.currency, ",
            "to_char(a.start_date, 'YYYY-MM-DD') AS start_date, to_char(a.end_date, 'YYYY-MM-DD') AS end_date, ",
            "a.retention_percent, a.retention_release_event, a.requires_lien_waiver, a.prime_contract_id, ",
            "a.contract_id, a.budget_line_id, a.status, a.notes, a.created_by, ",
            "COALESCE(NULLIF(a.metadata::text, 'null'), '{}') AS metadata, ",
            oe_core::moment!("a.created_at"),
            " AS created_at, ",
            oe_core::moment!("a.updated_at"),
            " AS updated_at, p.country_code AS country, (c.terms::jsonb -> 'hakedis')::text AS contract_hakedis ",
            "FROM oe_subcontractors_agreement a LEFT JOIN oe_projects_project p ON p.id = a.project_id ",
            "LEFT JOIN oe_contracts_contract c ON c.id = a.contract_id ",
            $rest,
            " AND ($3::text IS NULL OR a.status = $3) ORDER BY a.created_at DESC, a.id"
        )
    };
}
pub(crate) use agreements;

#[derive(Clone, Serialize, Deserialize)]
struct RequiredDocument {
    role: String,
    signed: bool,
}

/// `None` for what Python would change or refuse.
fn required_document(stored: &Record) -> Option<RequiredDocument> {
    let role = stored.get("role")?.as_str()?;
    let letter = |b: u8| b.is_ascii_lowercase() || b.is_ascii_digit();
    let plain = role.len() <= 40 && role.bytes().next().is_some_and(letter);
    let signed = stored.get("signed").map_or(Some(false), Value::as_bool)?;
    (plain && role.bytes().all(|b| letter(b) || b == b'_')).then(|| RequiredDocument { role: role.to_owned(), signed })
}

/// What `registry_export.py` writes: the documents asked for until the company names its own, and
/// what the packs propose, by country and for a project without one by region.
#[derive(Deserialize)]
struct Documents {
    required: Vec<RequiredDocument>,
    roles: Vec<String>,
    by_country: HashMap<String, Vec<Record>>,
    by_region: HashMap<String, Vec<Record>>,
}

const NOT_ACCEPTED: Stop = Stop::Forward("a policy Python does not accept as it is");

const DOCUMENTS: &str = "tables/subcontract_documents.json";

/// What the company asks for itself, if it has said so.
async fn own_policy(ctx: &Ctx) -> Result<Option<judge::Asked>, Stop> {
    let own: Option<(Stored<Option<Vec<Record>>>, String)> = sqlx::query_as(
        "SELECT required::text, enforcement FROM oe_subcontractors_document_policy WHERE scope = 'installation'",
    )
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let Some((required, enforcement)) = own else { return Ok(None) };
    let required = required.0.iter().flatten().map(required_document).collect::<Option<_>>().ok_or(NOT_ACCEPTED)?;
    match enforcement.as_str() {
        "" | "warn" => Ok(Some(judge::Asked { required, blocks: false })),
        "block" => Ok(Some(judge::Asked { required, blocks: true })),
        _ => Err(NOT_ACCEPTED),
    }
}

/// The documents a subcontract needs on file: what the company asks for, else what is asked for until it does.
async fn asked(ctx: &Ctx) -> Result<judge::Asked, Stop> {
    if let Some(own) = own_policy(ctx).await? {
        return Ok(own);
    }
    let known: Arc<Documents> = ctx.registry(DOCUMENTS)?;
    Ok(judge::Asked { required: known.required.clone(), blocks: false })
}

/// Which documents every subcontract needs on file, and what the pack of the project proposes.
async fn document_policy(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?;
    if let Some(project) = project {
        of_project(&ctx, &user, project).await?;
    }
    let known: Arc<Documents> = ctx.registry(DOCUMENTS)?;
    let own = own_policy(&ctx).await?;
    let is_default = own.is_none();
    let asked = own.unwrap_or_else(|| judge::Asked { required: known.required.clone(), blocks: false });
    let place: Option<(Option<String>, Option<String>)> = match project {
        Some(project) => {
            sqlx::query_as("SELECT country_code, region FROM oe_projects_project WHERE id = $1")
                .bind(project)
                .fetch_optional(&ctx.pool)
                .await?
        }
        None => None,
    };
    let (country, region) = place.unwrap_or_default();
    let code = |text: Option<String>| text.map(|text| py_strip(&text).to_uppercase()).unwrap_or_default();
    let (country, region) = (code(country), code(region));
    let presets = if country.is_empty() { known.by_region.get(&region) } else { known.by_country.get(&country) };
    Reply::json(&json!({
        "required": asked.required,
        "enforcement": if asked.blocks { "block" } else { "warn" },
        "is_default": is_default,
        "roles": known.roles,
        "presets": presets.map(Vec::as_slice).unwrap_or_default(),
    }))
}

async fn list_agreements(ctx: Ctx, user: Principal) -> Outcome {
    let firm = ask::id(&ctx, "subcontractor_id")?;
    let project = ask::id(&ctx, "project_id")?;
    let status = ctx.query("status");
    if let Some(project) = project {
        of_project(&ctx, &user, project).await?;
    }
    // A firm works on many projects: its agreements are those on projects the caller may open.
    let (sql, first) = match (firm, project) {
        (Some(firm), _) => {
            (agreements!(concat!("WHERE a.subcontractor_id = $1 AND ($4 OR ", visible!("a.project_id"), ")")), firm)
        }
        (None, Some(project)) => (agreements!("WHERE a.project_id = $1 AND ($4 OR $2::text IS NOT NULL)"), project),
        (None, None) => return Reply::json(&Vec::<Agreement>::new()),
    };
    let mut rows: Vec<Agreement> = sqlx::query_as(sql)
        .bind(first)
        .bind(&user.id)
        .bind(status)
        .bind(user.is_admin())
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    for row in &mut rows {
        row.hakedis_available = certified(row)?;
    }
    Reply::json(&rows)
}

/// The rows of one agreement, after the check of its project.
async fn of_one<R>(ctx: &Ctx, user: &Principal, sql: &'static str, agreement: &str) -> Result<Vec<R>, Stop>
where
    R: Send + Unpin + for<'r> FromRow<'r, PgRow>,
{
    of_agreement(ctx, user, agreement).await?;
    sqlx::query_as(sql).bind(agreement).fetch_all(&ctx.pool).await.map_err(failed)
}

async fn list_work_packages(ctx: Ctx, user: Principal) -> Outcome {
    let agreement = ask::required(ask::id(&ctx, "agreement_id")?)?;
    let sql = concat!(
        "SELECT ",
        work_package!(),
        "FROM oe_subcontractors_work_package t WHERE t.agreement_id = $1 ORDER BY t.created_at, t.id"
    );
    Reply::json(&of_one::<WorkPackage>(&ctx, &user, sql, agreement).await?)
}

async fn list_payment_applications(ctx: Ctx, user: Principal) -> Outcome {
    let agreement = ask::required(ask::id(&ctx, "agreement_id")?)?;
    of_agreement(&ctx, &user, agreement).await?;
    let rows: Vec<PaymentApplication> = sqlx::query_as(concat!(
        "SELECT ",
        payment_application!(),
        "FROM oe_subcontractors_payment_application t WHERE t.agreement_id = $1 \
         AND ($2::text IS NULL OR t.status = $2) ORDER BY t.submitted_at DESC NULLS LAST, t.id"
    ))
    .bind(agreement)
    .bind(ctx.query("status"))
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

fn page(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    Ok((ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0), ask::whole(ctx, "limit", 1, 500)?.unwrap_or(200)))
}

async fn list_payment_application_lines(ctx: Ctx, user: Principal) -> Outcome {
    let payment = ctx.id("payment_id")?;
    let (offset, limit) = page(&ctx)?;
    of_payment(&ctx, &user, payment).await?.ok_or(Stop::Forward("no such pay application"))?;
    let items: Vec<Line> = sqlx::query_as(concat!(
        "SELECT ",
        line!(),
        "FROM oe_subcontractors_payment_application_line t WHERE t.payment_application_id = $1 \
         ORDER BY t.id LIMIT $2 OFFSET $3"
    ))
    .bind(payment)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_subcontractors_payment_application_line WHERE payment_application_id = $1",
    )
    .bind(payment)
    .fetch_one(&ctx.pool)
    .await?;
    Reply::json(&Page { items, total, offset, limit })
}

#[derive(FromRow)]
struct Release {
    firm: Id,
    required: bool,
    waivers: i64,
    covers: Option<bool>,
}

/// A waiver releases a payment when one that is no tax form covers its net amount.
async fn payment_release_check(ctx: Ctx, user: Principal) -> Outcome {
    let payment = ctx.id("payment_id")?;
    of_payment(&ctx, &user, payment).await?.ok_or(Stop::Forward("no such pay application"))?;
    let row: Release = sqlx::query_as(
        "SELECT a.subcontractor_id AS firm, a.requires_lien_waiver AS required, count(w.id) AS waivers, \
                max(w.amount) >= p.net_amount AS covers \
           FROM oe_subcontractors_payment_application p \
           JOIN oe_subcontractors_agreement a ON a.id = p.agreement_id \
           LEFT JOIN oe_subcontractors_lien_waiver w ON w.payment_application_id = p.id \
                AND (w.waiver_type LIKE 'conditional%' OR w.waiver_type LIKE 'unconditional%') \
          WHERE p.id = $1 GROUP BY a.subcontractor_id, a.requires_lien_waiver, p.net_amount",
    )
    .bind(payment)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?
    .ok_or(Stop::Forward("a pay application without its agreement"))?;
    let reasons: &[&str] = match (row.required, row.waivers, row.covers) {
        (false, ..) => &[],
        (true, 0, _) => &["missing_waiver"],
        (true, _, Some(true)) => &[],
        (true, ..) => &["waiver_amount_mismatch"],
    };
    Reply::json(&json!({
        "payment_application_id": payment,
        "subcontractor_id": row.firm.0,
        "waiver_required": row.required,
        "blocked": !reasons.is_empty(),
        "reasons": reasons,
    }))
}

/// The list of waivers, which counts what it holds and names no page.
fn waivers(items: Vec<LienWaiver>) -> Outcome {
    let total = i64::try_from(items.len()).unwrap_or(i64::MAX);
    Reply::json(&Page { items, total, offset: 0, limit: 0 })
}

async fn list_payment_application_lien_waivers(ctx: Ctx, user: Principal) -> Outcome {
    let payment = ctx.id("payment_id")?;
    of_payment(&ctx, &user, payment).await?;
    let rows: Vec<LienWaiver> = sqlx::query_as(concat!(
        "SELECT ",
        lien_waiver!(),
        "FROM oe_subcontractors_lien_waiver t WHERE t.payment_application_id = $1 ORDER BY t.created_at DESC, t.id"
    ))
    .bind(payment)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    waivers(rows)
}

async fn list_invoice_lien_waivers(ctx: Ctx, user: Principal) -> Outcome {
    let invoice = ctx.id("invoice_id")?;
    let seen: Option<bool> = sqlx::query_scalar(concat!(
        "SELECT $3 OR COALESCE(",
        visible!("i.project_id"),
        ", false) FROM oe_finance_invoice i WHERE i.id = $1"
    ))
    .bind(invoice)
    .bind(&user.id)
    .bind(user.is_admin())
    .fetch_optional(&ctx.pool)
    .await?;
    if seen != Some(true) {
        return Err(Stop::Forward("an invoice Python refuses"));
    }
    let rows: Vec<LienWaiver> = sqlx::query_as(concat!(
        "SELECT ",
        lien_waiver!(),
        "FROM oe_subcontractors_lien_waiver t WHERE t.invoice_id = $1 ORDER BY t.created_at DESC, t.id"
    ))
    .bind(invoice)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    waivers(rows)
}

/// A waiver filed against a pay application shows only to who may open that project.
async fn list_lien_waivers(ctx: Ctx, user: Principal) -> Outcome {
    let rows: Vec<LienWaiver> = sqlx::query_as(concat!(
        "SELECT ",
        lien_waiver!(),
        "FROM oe_subcontractors_lien_waiver t \
         LEFT JOIN oe_subcontractors_payment_application p ON p.id = t.payment_application_id \
         LEFT JOIN oe_subcontractors_agreement a ON a.id = p.agreement_id \
         WHERE t.subcontractor_id = $1 AND ($3 OR t.payment_application_id IS NULL OR ",
        visible!("a.project_id"),
        ") ORDER BY t.created_at DESC, t.id"
    ))
    .bind(ctx.id("sub_id")?)
    .bind(&user.id)
    .bind(user.is_admin())
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

async fn retention_ledger(ctx: Ctx, user: Principal) -> Outcome {
    let agreement = ask::required(ask::id(&ctx, "agreement_id")?)?;
    let sql = concat!(
        "SELECT ",
        retention!(),
        "FROM oe_subcontractors_retention_ledger t WHERE t.agreement_id = $1 ORDER BY t.created_at, t.id"
    );
    Reply::json(&of_one::<Retention>(&ctx, &user, sql, agreement).await?)
}

async fn list_agreement_changes(ctx: Ctx, user: Principal) -> Outcome {
    let agreement = ctx.id("agreement_id")?;
    let (offset, limit) = page(&ctx)?;
    of_agreement(&ctx, &user, agreement).await?;
    let items: Vec<Change> = sqlx::query_as(concat!(
        "SELECT ",
        change!(),
        "FROM oe_subcontractors_change t WHERE t.agreement_id = $1 ORDER BY t.created_at, t.id LIMIT $2 OFFSET $3"
    ))
    .bind(agreement)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_subcontractors_change WHERE agreement_id = $1")
        .bind(agreement)
        .fetch_one(&ctx.pool)
        .await?;
    Reply::json(&Page { items, total, offset, limit })
}

#[derive(Serialize, FromRow)]
struct SovLine {
    change_id: Id,
    code: String,
    title: String,
    amount: Money,
    currency: String,
    markup_pct: Money,
    time_impact_days: i32,
    /// Set once a pay application has billed the change.
    #[serde(skip)]
    billed_in: Option<Stored<Value>>,
}

async fn agreement_change_sov_lines(ctx: Ctx, user: Principal) -> Outcome {
    let agreement = ctx.id("agreement_id")?;
    let (offset, limit) = page(&ctx)?;
    let sql = "SELECT t.id AS change_id, t.code, t.title, t.applied_amount AS amount, t.currency, t.markup_pct, \
                      t.time_impact_days, (t.metadata::jsonb -> 'billed_in')::text AS billed_in \
                 FROM oe_subcontractors_change t \
                WHERE t.agreement_id = $1 AND t.status = 'approved' AND t.applied_amount IS NOT NULL \
                ORDER BY t.created_at, t.id";
    let rows: Vec<SovLine> = of_one(&ctx, &user, sql, agreement).await?;
    let open: Vec<SovLine> =
        rows.into_iter().filter(|row| !row.billed_in.as_ref().is_some_and(|billed| truthy(&billed.0))).collect();
    let total = i64::try_from(open.len()).unwrap_or(i64::MAX);
    let skip = usize::try_from(offset).unwrap_or(usize::MAX);
    let items: Vec<SovLine> = open.into_iter().skip(skip).take(usize::try_from(limit).unwrap_or(0)).collect();
    Reply::json(&Page { items, total, offset, limit })
}

async fn list_agreement_documents(ctx: Ctx, user: Principal) -> Outcome {
    let agreement = ctx.id("agreement_id")?;
    let (offset, limit) = page(&ctx)?;
    of_agreement(&ctx, &user, agreement).await?;
    let items: Vec<Document> = sqlx::query_as(concat!(
        "SELECT ",
        document!(),
        "FROM oe_subcontractors_agreement_document t WHERE t.agreement_id = $1 \
         ORDER BY t.created_at DESC, t.id LIMIT $2 OFFSET $3"
    ))
    .bind(agreement)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_subcontractors_agreement_document WHERE agreement_id = $1")
            .bind(agreement)
            .fetch_one(&ctx.pool)
            .await?;
    Reply::json(&Page { items, total, offset, limit })
}
