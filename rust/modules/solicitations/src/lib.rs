//! Solicitations: the pursuits, their proponents, documents and priced lines, the bid bonds and
//! the surety programmes. A record filed under a project is for those who may open the project.

use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, State, Stop, moment,
    stored::{Id, Record, Stored, failed},
    text::is_id,
};
use serde::Serialize;
use sqlx::{FromRow, postgres::PgRow};

const READ: &str = "solicitations.read";

macro_rules! project_of {
    ($from:literal) => {
        concat!("SELECT p.id FROM ", $from, " JOIN oe_projects_project p ON p.id = s.project_id WHERE ")
    };
}
const BY_SOLICITATION: &str = concat!(project_of!("oe_solicitation s"), "s.id = $1");
const BY_OFFER: &str =
    concat!(project_of!("oe_solicitation_offer o JOIN oe_solicitation s ON s.id = o.solicitation_id"), "o.id = $1");
const BY_BOND: &str =
    concat!(project_of!("oe_pursuit_bond b JOIN oe_solicitation s ON s.id = b.solicitation_id"), "b.id = $1");

mod reads;
mod write;
mod write_bids;
mod write_more;

#[must_use]
pub fn module() -> Module {
    let of = |param, project| Access::Filed { permission: READ, param, project };
    let listed = Access::NoProject {
        permission: Some(READ),
        reason: "the list leaves out what is filed under a project the user may not open",
    };
    let pursuit = of("solicitation_id", BY_SOLICITATION);
    let module = Module::new("solicitations")
        .get("list_solicitations", "/api/v1/solicitations/", listed, State::On, solicitations)
        .get("get_solicitation", "/api/v1/solicitations/{solicitation_id}/", pursuit, State::On, solicitation)
        .get("list_offers", "/api/v1/solicitations/{solicitation_id}/offers/", pursuit, State::On, offers)
        .get("list_documents", "/api/v1/solicitations/{solicitation_id}/documents/", pursuit, State::On, documents)
        .get("list_awards", "/api/v1/solicitations/{solicitation_id}/awards/", pursuit, State::On, awards)
        .get("list_lines", "/api/v1/solicitations/offers/{offer_id}/lines/", of("offer_id", BY_OFFER), State::On, lines)
        .get("list_bonds", "/api/v1/solicitations/bonds/", listed, State::On, bonds)
        .get("get_bond", "/api/v1/solicitations/bonds/{bond_id}/", of("bond_id", BY_BOND), State::On, bond)
        .get(
            "estimating_cost",
            "/api/v1/solicitations/bonds/{bond_id}/estimating-cost/",
            of("bond_id", BY_BOND),
            State::On,
            estimating_cost,
        )
        .get("list_programs", "/api/v1/solicitations/surety-programs/", Access::Permission(READ), State::On, programs);
    reads::routes(write_bids::routes(write_more::routes(write::routes(module))))
}

#[derive(Serialize)]
struct Listed<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

fn paging(ctx: &Ctx, default: i64, max: i64) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), default, max)
}

/// An id that narrows a list. Any other text is Python's to refuse.
fn narrowed<'q>(ctx: &'q Ctx, name: &str) -> Result<Option<&'q str>, Stop> {
    match ctx.query(name) {
        Some(value) if !is_id(value) => Err(Stop::Forward("an id in another form")),
        value => Ok(value),
    }
}

/// A list of one record. `$2` narrows it where the SQL knows a second value.
async fn under<T>(
    ctx: &Ctx,
    parent: &str,
    narrow: Option<&str>,
    default: i64,
    count: &'static str,
    rows: &'static str,
) -> Result<Listed<T>, Stop>
where
    T: for<'row> FromRow<'row, PgRow> + Send + Unpin,
{
    let PageQuery { limit, offset } = paging(ctx, default, if default == 1000 { 5000 } else { 2000 })?;
    let parent = ctx.id(parent)?;
    let total = sqlx::query_scalar(count).bind(parent).bind(narrow).fetch_one(&ctx.pool).await?;
    let items = sqlx::query_as(rows)
        .bind(parent)
        .bind(narrow)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Ok(Listed { items, total, offset, limit })
}

macro_rules! list {
    ($columns:expr, $table:literal, $filter:literal, $order:literal) => {
        (
            concat!("SELECT count(*) FROM ", $table, " s WHERE ", $filter),
            concat!(
                "SELECT ",
                $columns,
                " FROM ",
                $table,
                " s WHERE ",
                $filter,
                " ORDER BY ",
                $order,
                " LIMIT $3 OFFSET $4"
            ),
        )
    };
}

// ── Solicitations ────────────────────────────────────────────────────────────

#[derive(Serialize, FromRow)]
struct Solicitation {
    title: String,
    reference: String,
    owner_name: String,
    country: String,
    currency: String,
    status: String,
    bid_due_date: Option<String>,
    bid_validity_until: Option<String>,
    bond_required_pct: Option<String>,
    bond_notice_days: Option<i32>,
    opportunity_id: Option<Id>,
    tender_id: Option<Id>,
    sources: Stored<Vec<Record>>,
    notes: String,
    id: Id,
    project_id: Option<Id>,
    assigned_to: Option<String>,
    estimating_approved_at: Option<String>,
    estimating_approved_by: Option<String>,
    bid_decision: String,
    bid_decision_reason: String,
    bid_decided_at: Option<String>,
    our_result: String,
    our_result_reason: String,
    created_at: String,
}

macro_rules! solicitation_columns {
    () => {
        concat!(
            "s.title, s.reference, s.owner_name, s.country, s.currency, s.status, ",
            "s.bid_due_date::text AS bid_due_date, s.bid_validity_until::text AS bid_validity_until, ",
            "s.bond_required_pct::text AS bond_required_pct, s.bond_notice_days, s.opportunity_id, s.tender_id, ",
            "s.sources::text AS sources, s.notes, s.id, s.project_id, s.assigned_to, ",
            "s.estimating_approved_at::text AS estimating_approved_at, s.estimating_approved_by, s.bid_decision, ",
            "s.bid_decision_reason, s.bid_decided_at::text AS bid_decided_at, s.our_result, s.our_result_reason, ",
            moment!("s.created_at"),
            " AS created_at"
        )
    };
}

/// `$1` is whether the user is an administrator, `$2` the user. It holds for the solicitation
/// whose project id is `$project`, unless that project exists and is closed to the user.
macro_rules! visible {
    ($project:literal) => {
        concat!(
            "($1::bool OR NOT EXISTS (SELECT 1 FROM oe_projects_project p WHERE p.id = ",
            $project,
            " AND p.owner_id IS DISTINCT FROM $2 ",
            "AND p.id NOT IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ",
            "ON t.id = m.team_id WHERE m.user_id = $2) ",
            "AND NOT EXISTS (SELECT 1 FROM oe_legal_entities_member c WHERE c.user_id = $2 ",
            "AND c.legal_entity_id = COALESCE(p.legal_entity_id, ",
            "(SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)))))"
        )
    };
}
pub(crate) use visible;

const PURSUIT_COUNT: &str = concat!(
    "SELECT count(*) FROM oe_solicitation s WHERE ($3::text IS NULL OR s.status = $3) AND ",
    visible!("s.project_id")
);
const PURSUITS: &str = concat!(
    "SELECT ",
    solicitation_columns!(),
    " FROM oe_solicitation s WHERE ($3::text IS NULL OR s.status = $3) AND ",
    visible!("s.project_id"),
    " ORDER BY s.created_at DESC LIMIT $4 OFFSET $5"
);
const PURSUIT: &str = concat!("SELECT ", solicitation_columns!(), " FROM oe_solicitation s WHERE s.id = $1");

async fn solicitations(ctx: Ctx, user: Principal) -> Outcome {
    let PageQuery { limit, offset } = paging(&ctx, 200, 1000)?;
    let status = ctx.query("status").filter(|status| !status.is_empty());
    if status.is_some_and(|status| status.chars().count() > 20) {
        return Err(Stop::Forward("a status Python refuses"));
    }
    let admin = user.is_admin();
    let total = sqlx::query_scalar(PURSUIT_COUNT).bind(admin).bind(&user.id).bind(status).fetch_one(&ctx.pool).await?;
    let items: Vec<Solicitation> = sqlx::query_as(PURSUITS)
        .bind(admin)
        .bind(&user.id)
        .bind(status)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Listed { items, total, offset, limit })
}

async fn solicitation(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<Solicitation> =
        sqlx::query_as(PURSUIT).bind(ctx.id("solicitation_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("Python words this refusal"))?)
}

// ── Proponents, documents, awards and lines ──────────────────────────────────

#[derive(Serialize, FromRow)]
struct Offer {
    id: Id,
    solicitation_id: Id,
    parent_offer_id: Option<Id>,
    proponent_name: String,
    is_ours: bool,
    revision_label: String,
    currency: String,
    amount: Option<String>,
    amount_status: String,
    published_rank: Option<i32>,
    status: String,
    responsiveness: String,
    status_reason: String,
    source_record_id: Option<Id>,
    source_page: Option<i32>,
    verification: String,
    notes: String,
}

const OFFERS: (&str, &str) = list!(
    "s.id, s.solicitation_id, s.parent_offer_id, s.proponent_name, s.is_ours, s.revision_label, s.currency, \
     s.amount::text AS amount, s.amount_status, s.published_rank, s.status, s.responsiveness, s.status_reason, \
     s.source_record_id, s.source_page, s.verification, s.notes",
    "oe_solicitation_offer",
    "s.solicitation_id = $1 AND $2::text IS NULL",
    "s.created_at"
);

async fn offers(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&under::<Offer>(&ctx, "solicitation_id", None, 500, OFFERS.0, OFFERS.1).await?)
}

#[derive(Serialize, FromRow)]
struct Document {
    offer_id: Option<Id>,
    kind: String,
    title: String,
    file_ref: String,
    published_on: Option<String>,
    notes: String,
    id: Id,
    solicitation_id: Id,
}

const DOCUMENTS: (&str, &str) = list!(
    "s.offer_id, s.kind, s.title, s.file_ref, s.published_on::text AS published_on, s.notes, s.id, s.solicitation_id",
    "oe_solicitation_document",
    "s.solicitation_id = $1 AND ($2::text IS NULL OR s.offer_id = $2)",
    "s.created_at"
);

async fn documents(ctx: Ctx, _: Principal) -> Outcome {
    let offer = narrowed(&ctx, "offer_id")?;
    Reply::json(&under::<Document>(&ctx, "solicitation_id", offer, 500, DOCUMENTS.0, DOCUMENTS.1).await?)
}

#[derive(Serialize, FromRow)]
struct Award {
    lot_code: String,
    offer_id: Option<Id>,
    awardee_name: String,
    amount: Option<String>,
    currency: String,
    awarded_on: Option<String>,
    notes: String,
    id: Id,
    solicitation_id: Id,
}

const AWARDS: (&str, &str) = list!(
    "s.lot_code, s.offer_id, s.awardee_name, s.amount::text AS amount, s.currency, \
     s.awarded_on::text AS awarded_on, s.notes, s.id, s.solicitation_id",
    "oe_solicitation_award",
    "s.solicitation_id = $1 AND $2::text IS NULL",
    "s.lot_code"
);

async fn awards(ctx: Ctx, _: Principal) -> Outcome {
    let list = under::<Award>(&ctx, "solicitation_id", None, 500, AWARDS.0, AWARDS.1).await?;
    // Python rewrites a lot code to one spelling while it answers.
    let spelled = |code: &str| code.split_whitespace().collect::<Vec<_>>().join(" ").to_uppercase();
    if list.items.iter().any(|award| spelled(&award.lot_code) != award.lot_code) {
        return Err(Stop::Forward("a lot code Python would respell"));
    }
    Reply::json(&list)
}

#[derive(Serialize, FromRow)]
struct Line {
    lot_code: String,
    item_code: String,
    description: String,
    unit: String,
    quantity: Option<String>,
    unit_price: Option<String>,
    amount: Option<String>,
    currency: String,
    price_kind: String,
    source_record_id: Option<Id>,
    source_page: Option<i32>,
    verification: String,
    id: Id,
    offer_id: Id,
}

const LINES: (&str, &str) = list!(
    "s.lot_code, s.item_code, s.description, s.unit, s.quantity::text AS quantity, \
     s.unit_price::text AS unit_price, s.amount::text AS amount, s.currency, s.price_kind, s.source_record_id, \
     s.source_page, s.verification, s.id, s.offer_id",
    "oe_solicitation_offer_line",
    "s.offer_id = $1 AND $2::text IS NULL",
    "s.created_at"
);

async fn lines(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&under::<Line>(&ctx, "offer_id", None, 1000, LINES.0, LINES.1).await?)
}

// ── Bid bonds and surety programmes ──────────────────────────────────────────

#[derive(Serialize, FromRow)]
struct Bond {
    id: Id,
    solicitation_id: Id,
    program_id: Option<Id>,
    reference: String,
    issuer: String,
    obligee: String,
    currency: String,
    bid_amount: Option<String>,
    face_amount: Option<String>,
    premium: Option<String>,
    premium_covers_payment_performance: bool,
    reserved_amount: Option<String>,
    bid_validity_until: Option<String>,
    expiry_date: Option<String>,
    extensions: Stored<Vec<Record>>,
    outcome: String,
    release_status: String,
    release_confirmed_on: Option<String>,
    last_owner_followup: Option<String>,
    next_followup_date: Option<String>,
    awarded_guarantee_ids: Stored<Vec<String>>,
    notes: String,
    review_flags: Stored<Vec<String>>,
    #[sqlx(skip)]
    limit_warnings: [(); 0],
}

/// The flags of `logic.review_flags`, in its order, as of today in UTC.
macro_rules! bond_rows {
    ($rest:expr) => {
        concat!(
            "SELECT b.id, b.solicitation_id, b.program_id, b.reference, b.issuer, b.obligee, b.currency, ",
            "b.bid_amount::text AS bid_amount, b.face_amount::text AS face_amount, b.premium::text AS premium, ",
            "b.premium_covers_payment_performance, b.reserved_amount::text AS reserved_amount, ",
            "b.bid_validity_until::text AS bid_validity_until, b.expiry_date::text AS expiry_date, ",
            "b.extensions::text AS extensions, b.outcome, b.release_status, ",
            "b.release_confirmed_on::text AS release_confirmed_on, ",
            "b.last_owner_followup::text AS last_owner_followup, ",
            "b.next_followup_date::text AS next_followup_date, ",
            "b.awarded_guarantee_ids::text AS awarded_guarantee_ids, b.notes, ",
            "to_json(array_remove(ARRAY[",
            "CASE WHEN b.release_status <> 'released_confirmed' AND (b.outcome IN ('lost', 'no_award', 'cancelled') ",
            "OR s.status IN ('lost', 'no_bid', 'cancelled') OR s.our_result IN ('lost', 'not_submitted')) ",
            "THEN 'release_review' END, ",
            "CASE WHEN b.outcome = 'pending' AND b.bid_validity_until < t.today THEN 'decision_overdue' END, ",
            "CASE WHEN b.outcome = 'pending' AND b.next_followup_date < t.today THEN 'followup_overdue' END, ",
            "CASE WHEN b.release_status <> 'released_confirmed' AND b.expiry_date < t.today ",
            "THEN 'expired_not_released' END, ",
            "CASE WHEN b.expiry_date < b.bid_validity_until THEN 'expiry_before_validity' END",
            "], NULL))::text AS review_flags ",
            "FROM oe_pursuit_bond b JOIN oe_solicitation s ON s.id = b.solicitation_id ",
            "CROSS JOIN (SELECT (now() AT TIME ZONE 'UTC')::date AS today) t WHERE ",
            $rest
        )
    };
}

const BOND_COUNT: &str = concat!(
    "SELECT count(*) FROM oe_pursuit_bond b JOIN oe_solicitation s ON s.id = b.solicitation_id ",
    "WHERE ($3::text IS NULL OR b.solicitation_id = $3) AND ",
    visible!("s.project_id")
);
const BONDS: &str = bond_rows!(concat!(
    "($3::text IS NULL OR b.solicitation_id = $3) AND ",
    visible!("s.project_id"),
    " ORDER BY b.created_at DESC LIMIT $4 OFFSET $5"
));
const BOND: &str = bond_rows!("b.id = $1");

async fn bonds(ctx: Ctx, user: Principal) -> Outcome {
    let PageQuery { limit, offset } = paging(&ctx, 200, 1000)?;
    let pursuit = narrowed(&ctx, "solicitation_id")?;
    let admin = user.is_admin();
    let total = sqlx::query_scalar(BOND_COUNT).bind(admin).bind(&user.id).bind(pursuit).fetch_one(&ctx.pool).await?;
    let items: Vec<Bond> = sqlx::query_as(BONDS)
        .bind(admin)
        .bind(&user.id)
        .bind(pursuit)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Listed { items, total, offset, limit })
}

async fn bond(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<Bond> =
        sqlx::query_as(BOND).bind(ctx.id("bond_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("Python words this refusal"))?)
}

#[derive(Serialize, FromRow)]
struct Program {
    surety_name: String,
    program_name: String,
    currency: String,
    aggregate_limit: Option<String>,
    single_job_limit: Option<String>,
    capacity_confirmed_on: Option<String>,
    facility_id: Option<Id>,
    notes: String,
    id: Id,
    #[sqlx(skip)]
    limit_warnings: [(); 0],
}

const PROGRAMS: &str = "SELECT s.surety_name, s.program_name, s.currency, s.aggregate_limit::text AS aggregate_limit, \
     s.single_job_limit::text AS single_job_limit, s.capacity_confirmed_on::text AS capacity_confirmed_on, \
     s.facility_id, s.notes, s.id FROM oe_surety_program s ORDER BY s.surety_name LIMIT $1 OFFSET $2";

async fn programs(ctx: Ctx, _: Principal) -> Outcome {
    let PageQuery { limit, offset } = paging(&ctx, 200, 1000)?;
    let total = sqlx::query_scalar("SELECT count(*) FROM oe_surety_program").fetch_one(&ctx.pool).await?;
    let items: Vec<Program> =
        sqlx::query_as(PROGRAMS).bind(limit).bind(offset).fetch_all(&ctx.pool).await.map_err(failed)?;
    if items.iter().any(|row| row.currency.len() != 3 || !row.currency.bytes().all(|b| b.is_ascii_uppercase())) {
        return Err(Stop::Forward("a currency Python would respell"));
    }
    Reply::json(&Listed { items, total, offset, limit })
}

/// The bond premium as a cost of estimating, as `logic.estimating_cost` states it.
#[derive(Serialize)]
struct EstimatingCost {
    kind: &'static str,
    amount: Option<String>,
    currency: String,
    covers: &'static [&'static str],
    separate_payment_performance_premium_expected: bool,
}

async fn estimating_cost(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<(Option<String>, String, bool)> = sqlx::query_as(
        "SELECT premium::text, currency, premium_covers_payment_performance FROM oe_pursuit_bond WHERE id = $1",
    )
    .bind(ctx.id("bond_id")?)
    .fetch_optional(&ctx.pool)
    .await?;
    let (amount, currency, both) = row.ok_or(Stop::Forward("Python words this refusal"))?;
    Reply::json(&EstimatingCost {
        kind: "bond_premium",
        separate_payment_performance_premium_expected: !both && amount.is_some(),
        covers: if both { &["bid", "payment", "performance"] } else { &["bid"] },
        amount,
        currency,
    })
}
