//! Public funding: the programme catalogue, the applications of a project and what hangs on them.
//!
//! Amounts travel as the text the database writes and are added as decimals, never as floats. One
//! application with the findings of the rules is in `detail.rs`, the writes are in `write.rs`.

use std::cmp::Ordering;

use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, ask,
    json::record,
    moment,
    num::Num,
    projects,
    text::{day, is_id, py_strip},
};
use serde::Serialize;
use serde_json::{Map, Value};

type Record = Map<String, Value>;

#[must_use]
pub fn module() -> Module {
    let permission = Some("funding.read");
    let catalogue = Access::Permission("funding.read");
    let one = Access::NoProject { permission, reason: "the catalogue of programmes belongs to no project" };
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project of the application" };
    write::routes(
        Module::new("funding")
            .get("programmes", "/api/v1/funding/programmes/", catalogue, State::On, programmes)
            .reading(|ctx| Catalogue::read(ctx).map(drop))
            .get("programme", "/api/v1/funding/programmes/{programme_id}", one, State::On, programme)
            .get("applications", "/api/v1/funding/applications/", of_project, State::On, applications)
            .get("application", "/api/v1/funding/applications/{application_id}", by_id, State::On, detail::detail)
            .reading(|ctx| today(ctx).and_then(|_| detail::locale(ctx)).map(drop))
            .get("summary", "/api/v1/funding/applications/{application_id}/summary", by_id, State::On, summary)
            .reading(|ctx| today(ctx).map(drop))
            .get(
                "disbursements",
                "/api/v1/funding/applications/{application_id}/disbursements/",
                by_id,
                State::On,
                disbursements,
            )
            .reading(|ctx| paged(ctx).map(drop))
            .get("proofs", "/api/v1/funding/applications/{application_id}/proofs/", by_id, State::On, proofs)
            .reading(|ctx| paged(ctx).map(drop))
            .get(
                "obligations",
                "/api/v1/funding/applications/{application_id}/obligations/",
                by_id,
                State::On,
                obligations,
            )
            .reading(|ctx| today(ctx).and_then(|_| paged(ctx)).map(drop))
            .get("calendar", "/api/v1/funding/obligations/", of_project, State::On, calendar)
            .reading(|ctx| today(ctx).and_then(|_| ask::flag(ctx, "open_only")).map(drop))
            .get(
                "allocations",
                "/api/v1/funding/applications/{application_id}/allocations/",
                by_id,
                State::On,
                allocations,
            )
            .reading(|ctx| paged(ctx).map(drop))
            .get(
                "project_summary",
                "/api/v1/funding/projects/{project_id}/summary",
                of_project,
                State::On,
                project_summary,
            )
            .reading(|ctx| today(ctx).map(drop)),
    )
}

/// One row as a JSON object, ready to be read by [`shaped`].
macro_rules! programmes_of {
    ($rest:literal) => {
        concat!(
            "SELECT json_build_object('code', t.code, 'name', t.name, 'summary', t.summary, 'authority_name', ",
            "t.authority_name, 'authority_level', t.authority_level, 'country', t.country, 'region_code', ",
            "t.region_code, 'instrument', t.instrument, 'funding_rate_percent', t.funding_rate_percent::text, ",
            "'min_amount', t.min_amount::text, 'max_amount', t.max_amount::text, 'currency', t.currency, ",
            "'own_share_percent', t.own_share_percent::text, 'aid_intensity_cap_percent', ",
            "t.aid_intensity_cap_percent::text, 'de_minimis', t.de_minimis, 'cumulative', t.cumulative, ",
            "'requires_application_before_start', t.requires_application_before_start, ",
            "'application_window_start', t.application_window_start, 'application_window_end', ",
            "t.application_window_end, 'rolling', t.rolling, 'proof_of_use_due_days', t.proof_of_use_due_days, ",
            "'disbursement_spend_days', t.disbursement_spend_days, 'retention_years', t.retention_years, ",
            "'eligible_applicant_types', t.eligible_applicant_types, 'eligible_cost_categories', ",
            "t.eligible_cost_categories, 'excluded_cost_categories', t.excluded_cost_categories, 'status', ",
            "t.status, 'source_url', t.source_url, 'last_verified_on', t.last_verified_on, 'notes', t.notes, ",
            "'id', t.id, 'pack_id', t.pack_id, 'created_at', ",
            moment!("t.created_at"),
            ", 'updated_at', ",
            moment!("t.updated_at"),
            ")::text FROM oe_funding_programme t ",
            $rest
        )
    };
}

macro_rules! applications_of {
    ($rest:literal) => {
        concat!(
            "SELECT json_build_object('code', t.code, 'title', t.title, 'applicant_name', t.applicant_name, ",
            "'applicant_type', t.applicant_type, 'eligible_cost_base', t.eligible_cost_base::text, ",
            "'requested_amount', t.requested_amount::text, 'own_share_amount', t.own_share_amount::text, ",
            "'currency', t.currency, 'submitted_on', t.submitted_on, 'decision_expected_on', ",
            "t.decision_expected_on, 'measure_start_on', t.measure_start_on, 'early_start_approved', ",
            "t.early_start_approved, 'early_start_reference', t.early_start_reference, 'responsible_user_id', ",
            "t.responsible_user_id, 'linked_estimate_id', t.linked_estimate_id, 'linked_schedule_id', ",
            "t.linked_schedule_id, 'id', t.id, 'project_id', t.project_id, 'programme_id', t.programme_id, ",
            "'status', t.status, 'decided_on', t.decided_on, 'award_reference', t.award_reference, ",
            "'approved_amount', t.approved_amount::text, 'award_period_start', t.award_period_start, ",
            "'award_period_end', t.award_period_end, 'conditions', t.conditions, 'rejection_reason', ",
            "t.rejection_reason, 'created_at', ",
            moment!("t.created_at"),
            ", 'updated_at', ",
            moment!("t.updated_at"),
            ")::text FROM oe_funding_application t ",
            $rest
        )
    };
}

macro_rules! disbursements_of {
    ($rest:literal) => {
        concat!(
            "SELECT json_build_object('code', t.code, 'period_from', t.period_from, 'period_to', t.period_to, ",
            "'requested_on', t.requested_on, 'amount_requested', t.amount_requested::text, 'invoice_ids', ",
            "t.invoice_ids, 'notes', t.notes, 'id', t.id, 'application_id', t.application_id, 'sequence', ",
            "t.sequence, 'approved_on', t.approved_on, 'received_on', t.received_on, 'spend_deadline_on', ",
            "t.spend_deadline_on, 'amount_approved', t.amount_approved::text, 'amount_received', ",
            "t.amount_received::text, 'status', t.status, 'created_at', ",
            moment!("t.created_at"),
            ", 'updated_at', ",
            moment!("t.updated_at"),
            ")::text FROM oe_funding_disbursement t ",
            $rest
        )
    };
}

macro_rules! proofs_of {
    ($rest:literal) => {
        concat!(
            "SELECT json_build_object('kind', t.kind, 'due_on', t.due_on, 'narrative_report', ",
            "t.narrative_report, 'total_eligible_spent', t.total_eligible_spent::text, 'total_funding_used', ",
            "t.total_funding_used::text, 'total_own_share', t.total_own_share::text, 'voucher_count', ",
            "t.voucher_count, 'id', t.id, 'application_id', t.application_id, 'submitted_on', t.submitted_on, ",
            "'accepted_on', t.accepted_on, 'status', t.status, 'findings', t.findings, 'retention_until', ",
            "t.retention_until, 'created_at', ",
            moment!("t.created_at"),
            ", 'updated_at', ",
            moment!("t.updated_at"),
            ")::text FROM oe_funding_proof_of_use t ",
            $rest
        )
    };
}

macro_rules! obligations_of {
    ($rest:literal) => {
        concat!(
            "SELECT json_build_object('kind', t.kind, 'title', t.title, 'detail', t.detail, 'due_on', t.due_on, ",
            "'source', t.source, 'source_reference', t.source_reference, 'responsible_user_id', ",
            "t.responsible_user_id, 'id', t.id, 'application_id', t.application_id, 'status', t.status, ",
            "'completed_on', t.completed_on, 'overdue', NULL, 'title_key', NULL, 'detail_key', t.detail_key, ",
            "'detail_params', t.detail_params, 'created_at', ",
            moment!("t.created_at"),
            ", 'updated_at', ",
            moment!("t.updated_at"),
            ")::text FROM oe_funding_obligation t ",
            $rest
        )
    };
}

macro_rules! allocations_of {
    ($rest:literal) => {
        concat!(
            "SELECT json_build_object('cost_group', t.cost_group, 'description', t.description, 'amount', ",
            "t.amount::text, 'eligible_amount', t.eligible_amount::text, 'eligibility', t.eligibility, 'reason', ",
            "t.reason, 'source_kind', t.source_kind, 'source_ref_id', t.source_ref_id, 'id', t.id, ",
            "'application_id', t.application_id, 'created_at', ",
            moment!("t.created_at"),
            ", 'updated_at', ",
            moment!("t.updated_at"),
            ")::text FROM oe_funding_cost_allocation t ",
            $rest
        )
    };
}

mod detail;
mod write;

/// The stored row with every text stripped, as the answer models of Python read it.
fn shaped(text: &str) -> Result<Record, Stop> {
    let mut row = record(text)?;
    let strip = |value: &mut Value| {
        if let Value::String(text) = value {
            *text = py_strip(text).to_owned();
        }
    };
    for (name, value) in &mut row {
        match value {
            Value::Array(items) => items.iter_mut().for_each(strip),
            _ if name != "detail_params" => strip(value),
            _ => {}
        }
    }
    if let Some(Value::Array(ids)) = row.get("invoice_ids")
        && !ids.iter().all(|one| one.as_str().is_some_and(is_id))
    {
        return Err(Stop::Forward("an invoice id that Python writes differently"));
    }
    Ok(row)
}

fn text<'a>(row: &'a Record, name: &str) -> &'a str {
    row.get(name).and_then(Value::as_str).unwrap_or_default()
}

fn amount(value: &str) -> Result<Num, Stop> {
    Num::read(value)?.ok_or(Stop::Forward("a stored amount that is no number"))
}

/// A stored amount the way Python's `value or 0` reads it: every zero is a plain one.
fn stored(value: &str) -> Result<Num, Stop> {
    let number = amount(value)?;
    Ok(if number.is_zero() { Num::ZERO } else { number })
}

/// The calendar day of an ISO value, or empty when there is none.
fn iso_day(value: &str) -> Result<String, Stop> {
    let text = py_strip(value);
    let Some(first) = text.get(..10) else {
        // Ten characters that are not ten bytes are no day either.
        return Ok(String::new());
    };
    if first.contains('W') {
        return Err(Stop::Forward("a week date"));
    }
    Ok(day(first).map_or_else(String::new, |_| first.to_owned()))
}

fn today(ctx: &Ctx) -> Result<String, Stop> {
    iso_day(ask::text(ctx, "today", 0, 40)?.unwrap_or_default())
}

fn paged(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 500)
}

fn title_key(source: &str, title: &str, kind: &str) -> String {
    if source != "programme_rule" && !py_strip(title).is_empty() {
        String::new()
    } else {
        format!("funding.obligation_kind.{kind}")
    }
}

/// An obligation with the key of its title and whether it is late on the reader's day.
fn obligation(text_of_row: &str, today: &str) -> Result<Record, Stop> {
    let stored = record(text_of_row)?;
    // The key is worked out from the stored title, before the answer model strips it.
    let key = title_key(text(&stored, "source"), text(&stored, "title"), text(&stored, "kind"));
    let mut row = shaped(text_of_row)?;
    let due = iso_day(text(&row, "due_on"))?;
    let overdue = !today.is_empty() && !due.is_empty() && text(&stored, "status") == "open" && *due < *today;
    if row.get("detail_params").is_none_or(Value::is_null) {
        row.insert("detail_params".to_owned(), Value::Object(Map::new()));
    }
    if row.get("detail_key").is_none_or(Value::is_null) {
        row.insert("detail_key".to_owned(), "".into());
    }
    row.insert("overdue".to_owned(), overdue.into());
    row.insert("title_key".to_owned(), key.into());
    Ok(row)
}

async fn rows(ctx: &Ctx, query: &'static str, bound: &str) -> Result<Vec<String>, Stop> {
    Ok(sqlx::query_scalar(query).bind(bound).fetch_all(&ctx.pool).await?)
}

async fn counted(ctx: &Ctx, query: &'static str, bound: &str) -> Result<i64, Stop> {
    Ok(sqlx::query_scalar(query).bind(bound).fetch_one(&ctx.pool).await?)
}

#[derive(Serialize)]
struct Page {
    items: Vec<Record>,
    total: i64,
    offset: i64,
    limit: i64,
}

#[derive(Serialize)]
struct All {
    items: Vec<Record>,
    total: usize,
}

struct Catalogue<'a> {
    page: PageQuery,
    country: Option<String>,
    status: Option<&'a str>,
    level: Option<&'a str>,
    instrument: Option<&'a str>,
    like: Option<String>,
}

impl<'a> Catalogue<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let filled = |value: Option<&'a str>| value.filter(|value| !value.is_empty());
        let country = filled(ask::text(ctx, "country", 0, 2)?);
        let status = filled(ctx.query("status"));
        let level = filled(ctx.query("authority_level"));
        let instrument = filled(ctx.query("instrument"));
        let search = filled(ask::text(ctx, "search", 0, 200)?);
        let all = [country, status, level, instrument, search];
        if all.iter().flatten().any(|value| value.contains('\0')) {
            return Err(Stop::Forward("a filter that the database refuses"));
        }
        // Lower and upper case of the two languages only agree for certain on ASCII.
        if [country, search].iter().flatten().any(|value| !value.is_ascii()) {
            return Err(Stop::Forward("a filter whose case Python may change differently"));
        }
        Ok(Self {
            page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 500)?,
            country: country.map(str::to_ascii_uppercase),
            status,
            level,
            instrument,
            like: search.map(|word| format!("%{}%", word.to_ascii_lowercase())),
        })
    }
}

macro_rules! matching {
    () => {
        "($1::text IS NULL OR t.country = $1) AND ($2::text IS NULL OR t.status = $2) \
         AND ($3::text IS NULL OR t.authority_level = $3) AND ($4::text IS NULL OR t.instrument = $4) \
         AND ($5::text IS NULL OR lower(t.name) LIKE $5 OR lower(t.code) LIKE $5)"
    };
}

const PROGRAMMES_COUNTED: &str = concat!("SELECT count(*) FROM oe_funding_programme t WHERE ", matching!());
const PROGRAMMES: &str =
    concat!(programmes_of!("WHERE "), matching!(), " ORDER BY t.country, t.code LIMIT $6 OFFSET $7");

async fn programmes(ctx: Ctx, _: Principal) -> Outcome {
    let asked = Catalogue::read(&ctx)?;
    let total: i64 = sqlx::query_scalar(PROGRAMMES_COUNTED)
        .bind(&asked.country)
        .bind(asked.status)
        .bind(asked.level)
        .bind(asked.instrument)
        .bind(&asked.like)
        .fetch_one(&ctx.pool)
        .await?;
    let found: Vec<String> = sqlx::query_scalar(PROGRAMMES)
        .bind(&asked.country)
        .bind(asked.status)
        .bind(asked.level)
        .bind(asked.instrument)
        .bind(&asked.like)
        .bind(asked.page.limit)
        .bind(asked.page.offset)
        .fetch_all(&ctx.pool)
        .await?;
    let items = found.iter().map(|row| shaped(row)).collect::<Result<_, _>>()?;
    Reply::json(&Page { items, total, offset: asked.page.offset, limit: asked.page.limit })
}

async fn programme(ctx: Ctx, _: Principal) -> Outcome {
    let id = ctx.id("programme_id")?;
    let found = rows(&ctx, programmes_of!("WHERE t.id = $1"), id).await?;
    // The refusal is written in the reader's language by Python.
    let row = found.first().ok_or(Stop::Forward("no such programme"))?;
    Reply::json(&shaped(row)?)
}

async fn applications(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let status = ctx.query("status");
    if status.is_some_and(|value| value.contains('\0')) {
        return Err(Stop::Forward("a filter that the database refuses"));
    }
    // An empty filter is no filter.
    let status = status.filter(|value| !value.is_empty());
    let found: Vec<String> = sqlx::query_scalar(applications_of!(
        "WHERE t.project_id = $1 AND ($2::text IS NULL OR t.status = $2) ORDER BY t.code"
    ))
    .bind(project)
    .bind(status)
    .fetch_all(&ctx.pool)
    .await?;
    let items: Vec<Record> = found.iter().map(|row| shaped(row)).collect::<Result<_, _>>()?;
    Reply::json(&All { total: items.len(), items })
}

/// The application of the path, once the caller may see its project.
async fn application<'a>(ctx: &'a Ctx, user: &Principal) -> Result<&'a str, Stop> {
    let id = ctx.id("application_id")?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_funding_application WHERE id = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await?;
    let project = project.ok_or(Stop::Forward("no such application"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(id)
}

/// One page of the rows that hang on an application.
async fn page_of(
    ctx: &Ctx,
    id: &str,
    count: &'static str,
    select: &'static str,
    shape: impl Fn(&str) -> Result<Record, Stop>,
) -> Outcome {
    let page = paged(ctx)?;
    let total = counted(ctx, count, id).await?;
    let found: Vec<String> =
        sqlx::query_scalar(select).bind(id).bind(page.limit).bind(page.offset).fetch_all(&ctx.pool).await?;
    let items = found.iter().map(|row| shape(row)).collect::<Result<_, _>>()?;
    Reply::json(&Page { items, total, offset: page.offset, limit: page.limit })
}

async fn disbursements(ctx: Ctx, user: Principal) -> Outcome {
    let id = application(&ctx, &user).await?;
    page_of(
        &ctx,
        id,
        "SELECT count(*) FROM oe_funding_disbursement WHERE application_id = $1",
        disbursements_of!("WHERE t.application_id = $1 ORDER BY t.sequence, t.id LIMIT $2 OFFSET $3"),
        shaped,
    )
    .await
}

async fn proofs(ctx: Ctx, user: Principal) -> Outcome {
    let id = application(&ctx, &user).await?;
    page_of(
        &ctx,
        id,
        "SELECT count(*) FROM oe_funding_proof_of_use WHERE application_id = $1",
        proofs_of!("WHERE t.application_id = $1 ORDER BY t.due_on, t.id LIMIT $2 OFFSET $3"),
        shaped,
    )
    .await
}

async fn obligations(ctx: Ctx, user: Principal) -> Outcome {
    let id = application(&ctx, &user).await?;
    let today = today(&ctx)?;
    page_of(
        &ctx,
        id,
        "SELECT count(*) FROM oe_funding_obligation WHERE application_id = $1",
        obligations_of!("WHERE t.application_id = $1 ORDER BY t.due_on, t.id LIMIT $2 OFFSET $3"),
        |row| obligation(row, &today),
    )
    .await
}

async fn allocations(ctx: Ctx, user: Principal) -> Outcome {
    let id = application(&ctx, &user).await?;
    page_of(
        &ctx,
        id,
        "SELECT count(*) FROM oe_funding_cost_allocation WHERE application_id = $1",
        allocations_of!("WHERE t.application_id = $1 ORDER BY t.cost_group, t.id LIMIT $2 OFFSET $3"),
        shaped,
    )
    .await
}

#[derive(Serialize)]
struct Calendar {
    items: Vec<Record>,
    total: usize,
    overdue: usize,
}

/// Every obligation of every application of a project, in the order of the stored day.
const OF_PROJECT: &str = obligations_of!(
    "JOIN oe_funding_application a ON a.id = t.application_id WHERE a.project_id = $1 ORDER BY t.due_on"
);

async fn calendar(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let open_only = ask::flag(&ctx, "open_only")?.unwrap_or(true);
    let today = today(&ctx)?;
    let mut items = Vec::new();
    for row in rows(&ctx, OF_PROJECT, project).await? {
        let item = obligation(&row, &today)?;
        if !open_only || record(&row)?.get("status").and_then(Value::as_str) == Some("open") {
            let due = iso_day(text(&item, "due_on"))?;
            items.push(((due.is_empty(), due), item));
        }
    }
    // Undated obligations go last.
    items.sort_by(|a, b| a.0.cmp(&b.0));
    let items: Vec<Record> = items.into_iter().map(|(_, item)| item).collect();
    let overdue = items.iter().filter(|item| item.get("overdue") == Some(&Value::Bool(true))).count();
    Reply::json(&Calendar { total: items.len(), overdue, items })
}

#[derive(sqlx::FromRow)]
struct Head {
    programme_id: String,
    currency: String,
    status: String,
    approved: String,
    requested: String,
    base: String,
    own_recorded: String,
}

macro_rules! heads {
    ($rest:literal) => {
        concat!(
            "SELECT programme_id, currency, status, approved_amount::text AS approved, ",
            "requested_amount::text AS requested, eligible_cost_base::text AS base, ",
            "own_share_amount::text AS own_recorded FROM oe_funding_application WHERE ",
            $rest
        )
    };
}

#[derive(sqlx::FromRow)]
struct Duty {
    kind: String,
    title: String,
    source: String,
    status: String,
    due_on: String,
    detail_params: Option<String>,
}

const DUTIES_OF_APPLICATION: &str = "SELECT kind, title, source, status, due_on, detail_params::text AS detail_params \
     FROM oe_funding_obligation WHERE application_id = $1 ORDER BY due_on";
const DUTIES_OF_PROJECT: &str = "SELECT o.kind, o.title, o.source, o.status, o.due_on, \
     o.detail_params::text AS detail_params FROM oe_funding_obligation o \
     JOIN oe_funding_application a ON a.id = o.application_id WHERE a.project_id = $1 ORDER BY o.due_on";

async fn duties(ctx: &Ctx, query: &'static str, bound: &str) -> Result<Vec<Duty>, Stop> {
    Ok(sqlx::query_as(query).bind(bound).fetch_all(&ctx.pool).await?)
}

/// The open obligation that is due first, with its day.
type Next<'a> = Option<(String, &'a Duty)>;

/// The open and the late ones among the obligations, and the open one that is due first.
fn open_and_late<'a>(duties: &'a [Duty], today: &str) -> Result<(usize, usize, Next<'a>), Stop> {
    let (mut open, mut late, mut next) = (0, 0, None::<(String, &Duty)>);
    for duty in duties.iter().filter(|duty| duty.status == "open") {
        open += 1;
        let due = iso_day(&duty.due_on)?;
        if due.is_empty() {
            continue;
        }
        if !today.is_empty() && *due < *today {
            late += 1;
        }
        if next.as_ref().is_none_or(|(first, _)| due < *first) {
            next = Some((due, duty));
        }
    }
    Ok((open, late, next))
}

/// `part * 100 / base` to the cent, or zero without a base.
fn share(part: Num, rate: Num, base: Num) -> Result<Num, Stop> {
    if base.compare(Num::ZERO)? != Ordering::Greater {
        return Ok(Num::ZERO);
    }
    part.times(rate)?.over(base)?.round_even(2)
}

fn left(approved: Num, received: Num) -> Result<Num, Stop> {
    let rest = approved.minus(received)?;
    Ok(if rest.compare(Num::ZERO)? == Ordering::Less { Num::ZERO } else { rest })
}

#[derive(Serialize)]
struct Summary {
    application_id: String,
    currency: String,
    approved_amount: Num,
    requested_amount: Num,
    drawn_amount: Num,
    received_amount: Num,
    outstanding_amount: Num,
    eligible_cost_base: Num,
    allocated_amount: Num,
    allocated_eligible_amount: Num,
    own_share_required: Num,
    own_share_recorded: Num,
    effective_funding_rate_percent: Num,
    obligations_open: usize,
    obligations_overdue: usize,
    next_due_on: String,
    next_due_title: String,
    next_due_kind: String,
    next_due_title_key: String,
    next_due_title_params: Record,
}

async fn summary(ctx: Ctx, user: Principal) -> Outcome {
    let id = application(&ctx, &user).await?;
    Reply::json(&sums(&ctx, id, &today(&ctx)?).await?)
}

/// Where one application stands, all of it worked out from its rows.
async fn sums(ctx: &Ctx, id: &str, today: &str) -> Result<Summary, Stop> {
    let head: Head = sqlx::query_as(heads!("id = $1")).bind(id).fetch_one(&ctx.pool).await?;
    let draws: (String, String) = sqlx::query_as(
        "SELECT coalesce(sum(amount_requested), 0)::text, coalesce(sum(amount_received), 0)::text \
         FROM oe_funding_disbursement WHERE application_id = $1",
    )
    .bind(id)
    .fetch_one(&ctx.pool)
    .await?;
    let allocated: (String, String) = sqlx::query_as(
        "SELECT coalesce(sum(amount), 0)::text, coalesce(sum(eligible_amount), 0)::text \
         FROM oe_funding_cost_allocation WHERE application_id = $1",
    )
    .bind(id)
    .fetch_one(&ctx.pool)
    .await?;
    let own_rate: Option<String> =
        sqlx::query_scalar("SELECT own_share_percent::text FROM oe_funding_programme WHERE id = $1")
            .bind(&head.programme_id)
            .fetch_optional(&ctx.pool)
            .await?;
    let duties = duties(ctx, DUTIES_OF_APPLICATION, id).await?;
    let (open, late, next) = open_and_late(&duties, today)?;
    let (approved, received, base) = (stored(&head.approved)?, amount(&draws.1)?, stored(&head.base)?);
    let own_rate = stored(own_rate.as_deref().unwrap_or("0"))?;
    let hundred = Num::new(100, 0);
    let key = next.as_ref().map_or_else(String::new, |(_, d)| title_key(&d.source, &d.title, &d.kind));
    let mut params = Map::new();
    if let Some((_, duty)) = &next
        && !key.is_empty()
        && let Some(stored) = duty.detail_params.as_deref().filter(|stored| *stored != "null")
        && let Some(sequence) = record(stored)?.remove("sequence")
    {
        params.insert("sequence".to_owned(), sequence);
    }
    Ok(Summary {
        application_id: id.to_owned(),
        currency: head.currency,
        approved_amount: approved,
        requested_amount: stored(&head.requested)?,
        drawn_amount: amount(&draws.0)?,
        received_amount: received,
        outstanding_amount: left(approved, received)?,
        eligible_cost_base: base,
        allocated_amount: amount(&allocated.0)?,
        allocated_eligible_amount: amount(&allocated.1)?,
        own_share_required: if base.compare(Num::ZERO)? == Ordering::Greater {
            base.times(own_rate)?.over(hundred)?.round_even(2)?
        } else {
            Num::ZERO
        },
        own_share_recorded: stored(&head.own_recorded)?,
        effective_funding_rate_percent: share(approved, hundred, base)?,
        obligations_open: open,
        obligations_overdue: late,
        next_due_on: next.as_ref().map_or_else(String::new, |(due, _)| due.clone()),
        next_due_title: next.as_ref().map_or_else(String::new, |(_, d)| d.title.clone()),
        next_due_kind: next.as_ref().map_or_else(String::new, |(_, d)| d.kind.clone()),
        next_due_title_key: key,
        next_due_title_params: params,
    })
}

#[derive(Serialize)]
struct ProjectSummary<'a> {
    project_id: &'a str,
    currency: &'a str,
    application_count: usize,
    approved_count: usize,
    approved_amount: Num,
    received_amount: Num,
    outstanding_amount: Num,
    eligible_cost_base: Num,
    aid_intensity_percent: Num,
    aid_intensity_cap_percent: Num,
    obligations_open: usize,
    obligations_overdue: usize,
}

async fn project_summary(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let today = today(&ctx)?;
    let heads: Vec<Head> =
        sqlx::query_as(heads!("project_id = $1 ORDER BY code")).bind(project).fetch_all(&ctx.pool).await?;
    let received: Vec<String> = rows(
        &ctx,
        "SELECT d.amount_received::text FROM oe_funding_disbursement d \
         JOIN oe_funding_application a ON a.id = d.application_id WHERE a.project_id = $1",
        project,
    )
    .await?;
    let caps: Vec<(String, String)> = sqlx::query_as(
        "SELECT id, aid_intensity_cap_percent::text FROM oe_funding_programme WHERE id IN \
         (SELECT programme_id FROM oe_funding_application WHERE project_id = $1)",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let mut approved_total = Num::ZERO;
    let mut approved_count = 0;
    let mut base: Option<Num> = None;
    let mut cap: Option<Num> = None;
    for head in &heads {
        if head.status == "approved" {
            approved_count += 1;
            approved_total = approved_total.plus(stored(&head.approved)?)?;
        }
        if head.status == "withdrawn" || head.status == "rejected" {
            continue;
        }
        let own = stored(&head.base)?;
        if base.map(|best| own.compare(best)).transpose()?.is_none_or(|by| by == Ordering::Greater) {
            base = Some(own);
        }
        if let Some((_, text)) = caps.iter().find(|(id, _)| *id == head.programme_id) {
            let value = stored(text)?;
            if value.compare(Num::ZERO)? == Ordering::Greater
                && cap.map(|best| value.compare(best)).transpose()?.is_none_or(|by| by == Ordering::Less)
            {
                cap = Some(value);
            }
        }
    }
    let mut received_total = Num::ZERO;
    for one in &received {
        received_total = received_total.plus(stored(one)?)?;
    }
    let base = base.unwrap_or(Num::ZERO);
    let duties = duties(&ctx, DUTIES_OF_PROJECT, project).await?;
    let (open, late, _) = open_and_late(&duties, &today)?;
    Reply::json(&ProjectSummary {
        project_id: project,
        currency: heads.first().map_or("EUR", |head| head.currency.as_str()),
        application_count: heads.len(),
        approved_count,
        approved_amount: approved_total,
        received_amount: received_total,
        outstanding_amount: left(approved_total, received_total)?,
        eligible_cost_base: base,
        aid_intensity_percent: share(approved_total, Num::new(100, 0), base)?,
        aid_intensity_cap_percent: cap.unwrap_or(Num::ZERO),
        obligations_open: open,
        obligations_overdue: late,
    })
}
