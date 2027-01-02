//! The writes to surety programmes, bid bond releases, documents, checklist items and estimates.
//! Every refusal is worded by Python. A list of estimate lines is a body this server does not read.

use std::cmp::Ordering;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    bill::minor_units,
    body::{amount, day, decimal, flag, id, list, one_of, text},
    json::{self, exact},
    new_id,
    num::{Num, Plain},
    projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;

use crate::write_more::{Event, locked, log};
use crate::{BOND, BY_BOND, BY_SOLICITATION, Bond, Document, Program};

const BY_REQUIREMENT: &str = concat!(
    project_of!("oe_solicitation_requirement r JOIN oe_solicitation s ON s.id = r.solicitation_id"),
    "r.id = $1"
);
pub(crate) const BY_ESTIMATE: &str =
    concat!(project_of!("oe_solicitation_estimate e JOIN oe_solicitation s ON s.id = e.solicitation_id"), "e.id = $1");
const BY_LINE: &str = concat!(
    project_of!(
        "oe_solicitation_estimate_line l JOIN oe_solicitation_estimate e ON e.id = l.estimate_id \
         JOIN oe_solicitation s ON s.id = e.solicitation_id"
    ),
    "l.id = $1"
);

const METHODS: &[&str] = &["top_down", "bottom_up", "hybrid"];
const LINE_KINDS: &[&str] =
    &["allowance", "assembly", "labor", "equipment", "material", "subcontractor", "markup", "contingency", "other"];
const DOCUMENT_KINDS: &[&str] = &[
    "opening_minutes",
    "bid_tab",
    "evaluation_report",
    "award_notice",
    "offer",
    "itemized_schedule",
    "cost_form",
    "other",
];
const LONG: usize = usize::MAX;

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission, param, project| Access::Filed { permission, param, project };
    let bond = |permission| of(permission, "bond_id", BY_BOND);
    let estimate = of("solicitations.update", "estimate_id", BY_ESTIMATE);
    let pursuit = of("solicitations.create", "solicitation_id", BY_SOLICITATION);
    let any = Access::NoProject {
        permission: Some("solicitations.create"),
        reason: "a surety programme belongs to no project",
    };
    let new_bond = Access::NoProject {
        permission: Some("solicitations.create"),
        reason: "the handler checks the project of the pursuit named",
    };
    module
        .write_body("create_bond", Method::POST, "/api/v1/solicitations/bonds/", new_bond, State::On, create_bond)
        .write_body(
            "create_program",
            Method::POST,
            "/api/v1/solicitations/surety-programs/",
            any,
            State::On,
            create_program,
        )
        .write(
            "request_release",
            Method::POST,
            "/api/v1/solicitations/bonds/{bond_id}/request-release/",
            bond("solicitations.update"),
            State::On,
            request_release,
        )
        .write_body(
            "confirm_release",
            Method::POST,
            "/api/v1/solicitations/bonds/{bond_id}/confirm-release/",
            bond("solicitations.bond.release"),
            State::On,
            confirm_release,
        )
        .write_body(
            "add_document",
            Method::POST,
            "/api/v1/solicitations/{solicitation_id}/documents/",
            pursuit,
            State::On,
            add_document,
        )
        .write(
            "approve_estimate",
            Method::POST,
            "/api/v1/solicitations/estimates/{estimate_id}/approve/",
            of("solicitations.estimate.approve", "estimate_id", BY_ESTIMATE),
            State::On,
            approve_estimate,
        )
        .write_rows(
            "add_estimate_lines",
            Method::POST,
            "/api/v1/solicitations/estimates/{estimate_id}/lines/",
            of("solicitations.create", "estimate_id", BY_ESTIMATE),
            State::On,
            add_estimate_lines,
        )
        .write_body(
            "update_program",
            Method::PATCH,
            "/api/v1/solicitations/surety-programs/{program_id}/",
            Access::NoProject {
                permission: Some("solicitations.update"),
                reason: "a surety programme is the company's and is filed under no project",
            },
            State::On,
            update_program,
        )
        .write_body(
            "create_estimate",
            Method::POST,
            "/api/v1/solicitations/{solicitation_id}/estimates/",
            pursuit,
            State::On,
            create_estimate,
        )
        .write_body(
            "update_estimate",
            Method::PATCH,
            "/api/v1/solicitations/estimates/{estimate_id}/",
            estimate,
            State::On,
            update_estimate,
        )
        .write_body(
            "update_estimate_line",
            Method::PATCH,
            "/api/v1/solicitations/estimate-lines/{line_id}/",
            of("solicitations.update", "line_id", BY_LINE),
            State::On,
            update_estimate_line,
        )
        .write(
            "delete_estimate_line",
            Method::DELETE,
            "/api/v1/solicitations/estimate-lines/{line_id}/",
            of("solicitations.delete", "line_id", BY_LINE),
            State::On,
            delete_estimate_line,
        )
        .write(
            "delete_requirement",
            Method::DELETE,
            "/api/v1/solicitations/requirements/{requirement_id}/",
            of("solicitations.delete", "requirement_id", BY_REQUIREMENT),
            State::On,
            delete_requirement,
        )
}

fn answer(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("Python writes no activity log for these"),
        Events::Silent("and publishes no event"),
    )
}

const REFUSED: Stop = Stop::Forward("Python words this refusal");

fn date(value: &Value) -> Option<String> {
    day(value)?;
    value.as_str().map(str::to_owned)
}

/// Three letters in capitals.
fn currency(value: &Value) -> Option<String> {
    let code = value.as_str()?;
    (code.len() == 3 && code.bytes().all(|byte| byte.is_ascii_alphabetic())).then(|| code.to_ascii_uppercase())
}

/// Money of a `NUMERIC(18, 4)` column: not negative and never rounded.
pub(crate) fn money(value: &Value) -> Option<Num> {
    let number = amount(value).filter(|number| !number.is_negative())?;
    // Zeros after the fourth place are no digits too many.
    (decimal(18, 4)(value)?.compare(number).ok()? == Ordering::Equal).then_some(number)
}

/// `date.today()` in UTC and whether `on` lies after the day it is in the furthest time zone.
async fn in_future(on: &str, change: &mut Change) -> Result<bool, Stop> {
    Ok(sqlx::query_scalar("SELECT $1::text::date > ((now() AT TIME ZONE 'UTC') + interval '14 hours')::date")
        .bind(on)
        .fetch_one(change.db())
        .await?)
}

// ── Surety programmes ──────────────────────────────────────────────────────

pub struct NewProgram {
    surety: String,
    program: String,
    currency: String,
    aggregate: Option<Num>,
    single: Option<Num>,
    confirmed: Option<String>,
    facility: Option<String>,
    notes: String,
}

impl Input for NewProgram {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            surety: fields.get("surety_name", text(1, 255))?.required()?,
            program: fields.get("program_name", text(0, 120))?.or(String::new())?,
            currency: fields.get("currency", currency)?.required()?,
            aggregate: fields.get("aggregate_limit", money)?.optional(),
            single: fields.get("single_job_limit", money)?.optional(),
            confirmed: fields.get("capacity_confirmed_on", date)?.optional(),
            facility: fields.get("facility_id", id)?.optional(),
            notes: fields.get("notes", text(0, LONG))?.or(String::new())?,
        })
    }
}

pub async fn create_program(_: Ctx, _: Principal, new: NewProgram, mut change: Change) -> Result<Written, Stop> {
    if let Some(on) = &new.confirmed
        && in_future(on, &mut change).await?
    {
        return Err(REFUSED);
    }
    if let Some(facility) = &new.facility {
        let held: Option<String> = sqlx::query_scalar("SELECT currency FROM oe_guarantees_facility WHERE id = $1")
            .bind(facility)
            .fetch_optional(change.db())
            .await?;
        if held.as_deref() != Some(new.currency.as_str()) {
            return Err(REFUSED);
        }
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_surety_program (id, created_at, updated_at, surety_name, program_name, currency, \
         aggregate_limit, single_job_limit, capacity_confirmed_on, facility_id, notes) SELECT $1, now, now, $2, $3, \
         $4, $5::text::numeric, $6::text::numeric, $7::text::date, $8, $9 FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&new.surety)
    .bind(&new.program)
    .bind(&new.currency)
    .bind(new.aggregate.map(|number| Plain(number).to_string()))
    .bind(new.single.map(|number| Plain(number).to_string()))
    .bind(new.confirmed.as_deref())
    .bind(new.facility.as_deref())
    .bind(&new.notes)
    .execute(change.db())
    .await?;
    let row = Program {
        surety_name: new.surety,
        program_name: new.program,
        currency: new.currency,
        aggregate_limit: new.aggregate.map(|number| number.to_string()),
        single_job_limit: new.single.map(|number| number.to_string()),
        capacity_confirmed_on: new.confirmed,
        facility_id: new.facility.map(Id),
        notes: new.notes,
        id: Id(id),
        limit_warnings: [],
    };
    let reply = Reply::json(&row)?.created();
    Ok(answer(change, reply))
}

// ── A new bid bond ─────────────────────────────────────────────────────────

/// `BondCreate`. A bond under a surety programme is judged against its limits, which Python does.
pub struct NewBond {
    solicitation: String,
    reference: String,
    issuer: String,
    obligee: String,
    currency: String,
    bid: Option<Num>,
    face: Option<Num>,
    premium: Option<Num>,
    covers: bool,
    reserved: Option<Num>,
    validity: Option<String>,
    expiry: Option<String>,
    notes: String,
}

impl Input for NewBond {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("program_id", id)?.optional().is_some() {
            return Err(Stop::Forward("the limits of a surety programme are Python's to check"));
        }
        fields.get("confirm_over_limit", flag)?.or(false)?;
        Ok(Self {
            solicitation: fields.get("solicitation_id", id)?.required()?,
            reference: fields.get("reference", text(1, 60))?.required()?,
            issuer: fields.get("issuer", text(0, 255))?.or(String::new())?,
            obligee: fields.get("obligee", text(0, 255))?.or(String::new())?,
            currency: fields.get("currency", currency)?.required()?,
            bid: fields.get("bid_amount", money)?.optional(),
            face: fields.get("face_amount", money)?.optional(),
            premium: fields.get("premium", money)?.optional(),
            covers: fields.get("premium_covers_payment_performance", flag)?.or(false)?,
            reserved: fields.get("reserved_amount", money)?.optional(),
            validity: fields.get("bid_validity_until", date)?.optional(),
            expiry: fields.get("expiry_date", date)?.optional(),
            notes: fields.get("notes", text(0, LONG))?.or(String::new())?,
        })
    }
}

/// The face a solicitation requires, only when it states a share of a known bid.
const FACE: &str = "SELECT round($1::text::numeric * s.bond_required_pct * 0.01, $2)::text \
    FROM oe_solicitation s WHERE s.id = $3";

pub async fn create_bond(ctx: Ctx, user: Principal, new: NewBond, mut change: Change) -> Result<Written, Stop> {
    let pursuit: Option<(Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT p.id, s.bid_validity_until::text FROM oe_solicitation s \
         LEFT JOIN oe_projects_project p ON p.id = s.project_id WHERE s.id = $1",
    )
    .bind(&new.solicitation)
    .fetch_optional(change.db())
    .await?;
    let (project, usual_validity) = pursuit.ok_or(REFUSED)?;
    if let Some(project) = &project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let bid = new.bid.map(|number| Plain(number).to_string());
    let face: Option<String> = match new.face {
        Some(number) => Some(number.to_string()),
        None => {
            sqlx::query_scalar(FACE)
                .bind(bid.as_deref())
                .bind(places(&new.currency)?)
                .bind(&new.solicitation)
                .fetch_one(change.db())
                .await?
        }
    };
    let validity = new.validity.or(usual_validity);
    let premium = new.premium.map(|number| Plain(number).to_string());
    let reserved = new.reserved.map(|number| Plain(number).to_string());
    let bond = new_id();
    sqlx::query(
        "INSERT INTO oe_pursuit_bond (id, created_at, updated_at, solicitation_id, reference, issuer, obligee, \
         currency, bid_amount, face_amount, premium, premium_covers_payment_performance, reserved_amount, \
         bid_validity_until, expiry_date, extensions, outcome, release_status, awarded_guarantee_ids, notes, \
         created_by) SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::numeric, $8::text::numeric, \
         $9::text::numeric, $10, $11::text::numeric, $12::text::date, $13::text::date, '[]'::json, 'pending', \
         'held', '[]'::json, $14, $15 FROM clock_timestamp() t",
    )
    .bind(&bond)
    .bind(&new.solicitation)
    .bind(&new.reference)
    .bind(&new.issuer)
    .bind(&new.obligee)
    .bind(&new.currency)
    .bind(bid.as_deref())
    .bind(face.as_deref())
    .bind(premium.as_deref())
    .bind(new.covers)
    .bind(reserved.as_deref())
    .bind(validity.as_deref())
    .bind(new.expiry.as_deref())
    .bind(&new.notes)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    // The flags come from the row; the amounts are answered as they were sent, as Python does.
    let mut row: Bond = sqlx::query_as(BOND).bind(&bond).fetch_one(change.db()).await.map_err(failed)?;
    row.bid_amount = new.bid.map(|number| number.to_string());
    row.face_amount = face;
    row.premium = new.premium.map(|number| number.to_string());
    row.reserved_amount = new.reserved.map(|number| number.to_string());
    let reply = Reply::json(&row)?.created();
    Ok(answer(change, reply))
}

// ── Bid bonds ──────────────────────────────────────────────────────────────

/// The release status of the bond of the path, locked.
async fn release_status(bond: &str, change: &mut Change) -> Result<String, Stop> {
    let status: Option<String> =
        sqlx::query_scalar("SELECT release_status FROM oe_pursuit_bond WHERE id = $1 FOR UPDATE")
            .bind(bond)
            .fetch_optional(change.db())
            .await?;
    status.ok_or(REFUSED)
}

async fn bond_answer(bond: &str, change: &mut Change) -> Result<Reply, Stop> {
    let row: Bond = sqlx::query_as(BOND).bind(bond).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&row)
}

pub async fn request_release(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let bond = ctx.id("bond_id")?;
    if release_status(bond, &mut change).await? == "held" {
        sqlx::query(
            "UPDATE oe_pursuit_bond SET release_status = 'release_requested', updated_at = clock_timestamp() \
             WHERE id = $1",
        )
        .bind(bond)
        .execute(change.db())
        .await?;
    }
    let reply = bond_answer(bond, &mut change).await?;
    Ok(answer(change, reply))
}

pub struct ReleasedOn(Option<String>);

impl Input for ReleasedOn {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("on", date)?.optional()))
    }
}

pub async fn confirm_release(ctx: Ctx, _: Principal, sent: ReleasedOn, mut change: Change) -> Result<Written, Stop> {
    let bond = ctx.id("bond_id")?;
    if release_status(bond, &mut change).await? != "released_confirmed" {
        if let Some(on) = &sent.0
            && in_future(on, &mut change).await?
        {
            return Err(REFUSED);
        }
        sqlx::query(
            "UPDATE oe_pursuit_bond SET release_status = 'released_confirmed', release_confirmed_on = \
             coalesce($1::text::date, (now() AT TIME ZONE 'UTC')::date), updated_at = clock_timestamp() WHERE id = $2",
        )
        .bind(sent.0.as_deref())
        .bind(bond)
        .execute(change.db())
        .await?;
    }
    let reply = bond_answer(bond, &mut change).await?;
    Ok(answer(change, reply))
}

// ── Documents and checklist ────────────────────────────────────────────────

pub struct NewDocument {
    offer: Option<String>,
    kind: String,
    title: String,
    file: String,
    published: Option<String>,
    notes: String,
}

impl Input for NewDocument {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            offer: fields.get("offer_id", id)?.optional(),
            kind: fields.get("kind", one_of(DOCUMENT_KINDS))?.required()?,
            title: fields.get("title", text(0, 255))?.or(String::new())?,
            file: fields.get("file_ref", text(0, 500))?.or(String::new())?,
            published: fields.get("published_on", date)?.optional(),
            notes: fields.get("notes", text(0, LONG))?.or(String::new())?,
        })
    }
}

pub async fn add_document(ctx: Ctx, _: Principal, new: NewDocument, mut change: Change) -> Result<Written, Stop> {
    let pursuit = ctx.id("solicitation_id")?;
    let found: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_solicitation WHERE id = $1")
        .bind(pursuit)
        .fetch_optional(change.db())
        .await?;
    found.ok_or(REFUSED)?;
    if let Some(offer) = &new.offer {
        let found: Option<i32> =
            sqlx::query_scalar("SELECT 1 FROM oe_solicitation_offer WHERE id = $1 AND solicitation_id = $2")
                .bind(offer)
                .bind(pursuit)
                .fetch_optional(change.db())
                .await?;
        found.ok_or(REFUSED)?;
    }
    let row = Document {
        offer_id: new.offer.map(Id),
        kind: new.kind,
        title: new.title,
        file_ref: new.file,
        published_on: new.published,
        notes: new.notes,
        id: Id(new_id()),
        solicitation_id: Id(pursuit.to_owned()),
    };
    sqlx::query(
        "INSERT INTO oe_solicitation_document (id, created_at, updated_at, solicitation_id, offer_id, kind, title, \
         file_ref, published_on, notes) SELECT $1, now, now, $2, $3, $4, $5, $6, $7::text::date, $8 \
         FROM clock_timestamp() now",
    )
    .bind(&row.id.0)
    .bind(pursuit)
    .bind(row.offer_id.as_ref().map(|offer| offer.0.as_str()))
    .bind(&row.kind)
    .bind(&row.title)
    .bind(&row.file_ref)
    .bind(row.published_on.as_deref())
    .bind(&row.notes)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&row)?.created();
    Ok(answer(change, reply))
}

pub async fn delete_requirement(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let requirement = ctx.id("requirement_id")?;
    let found: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_solicitation_requirement WHERE id = $1 FOR UPDATE")
        .bind(requirement)
        .fetch_optional(change.db())
        .await?;
    found.ok_or(REFUSED)?;
    sqlx::query(
        "INSERT INTO oe_solicitation_event (id, created_at, updated_at, solicitation_id, kind, subject, from_value, \
         user_id, user_name) SELECT $1, now, now, r.solicitation_id, 'requirement_removed', r.title, r.status, $2, \
         coalesce((SELECT coalesce(nullif(u.full_name, ''), u.email) FROM oe_users_user u WHERE u.id = $2), '') \
         FROM oe_solicitation_requirement r, clock_timestamp() now WHERE r.id = $3",
    )
    .bind(new_id())
    .bind(&user.id)
    .bind(requirement)
    .execute(change.db())
    .await?;
    sqlx::query("DELETE FROM oe_solicitation_requirement WHERE id = $1").bind(requirement).execute(change.db()).await?;
    Ok(answer(change, Reply::nothing()))
}

// ── Estimates ──────────────────────────────────────────────────────────────

#[derive(Serialize)]
pub(crate) struct Totals {
    currency: String,
    total: String,
    by_kind: Map<String, Value>,
    unpriced_lines: i64,
}

#[derive(Serialize, FromRow)]
pub(crate) struct Estimate {
    pub(crate) id: Id,
    solicitation_id: Id,
    revision_no: i32,
    method: String,
    status: String,
    pub(crate) currency: String,
    assumptions: String,
    notes: String,
    approved_at: Option<String>,
    promoted_boq_id: Option<Id>,
    #[sqlx(skip)]
    #[serde(serialize_with = "or_empty")]
    pub(crate) totals: Option<Totals>,
}

/// `EstimateOut.totals` is an empty object where it was not worked out.
fn or_empty<S: serde::Serializer>(totals: &Option<Totals>, serializer: S) -> Result<S::Ok, S::Error> {
    match totals {
        Some(totals) => totals.serialize(serializer),
        None => Map::<String, Value>::new().serialize(serializer),
    }
}

const ESTIMATE: &str = "SELECT id, solicitation_id, revision_no, method, status, currency, assumptions, notes, \
     approved_at::text AS approved_at, promoted_boq_id FROM oe_solicitation_estimate WHERE id = $1 FOR UPDATE";

/// The priced lines: a stated amount as it is, else quantity times unit cost in the currency's own units.
macro_rules! priced {
    () => {
        "(SELECT kind, line_no, coalesce(amount, round(quantity * unit_cost, $2)) AS value \
         FROM oe_solicitation_estimate_line WHERE estimate_id = $1) p"
    };
}

/// The minor units `logic.quantize` rounds to.
pub(crate) fn places(currency: &str) -> Result<i32, Stop> {
    i32::try_from(minor_units(currency)).map_err(|_| Stop::Forward("an odd currency"))
}

/// `logic.estimate_totals`.
pub(crate) async fn totals(estimate: &str, currency: &str, db: &mut sqlx::PgConnection) -> Result<Totals, Stop> {
    let places = places(currency)?;
    let (total, unpriced_lines): (String, i64) = sqlx::query_as(concat!(
        "SELECT coalesce(sum(value), 0)::text, count(*) FILTER (WHERE value IS NULL) FROM ",
        priced!()
    ))
    .bind(estimate)
    .bind(places)
    .fetch_one(&mut *db)
    .await?;
    let kinds: Vec<(String, String)> = sqlx::query_as(concat!(
        "SELECT kind, sum(value)::text FROM ",
        priced!(),
        " WHERE value IS NOT NULL GROUP BY kind ORDER BY min(line_no)"
    ))
    .bind(estimate)
    .bind(places)
    .fetch_all(&mut *db)
    .await?;
    let by_kind = kinds.into_iter().map(|(kind, sum)| (kind, Value::String(sum))).collect();
    Ok(Totals { currency: currency.to_owned(), total, by_kind, unpriced_lines })
}

/// The estimate, locked, while Python still lets it change.
async fn editable(estimate: &str, change: &mut Change) -> Result<Estimate, Stop> {
    let row: Option<Estimate> =
        sqlx::query_as(ESTIMATE).bind(estimate).fetch_optional(change.db()).await.map_err(failed)?;
    let row = row.ok_or(REFUSED)?;
    if matches!(row.status.as_str(), "approved" | "superseded") || row.promoted_boq_id.is_some() {
        return Err(REFUSED);
    }
    Ok(row)
}

async fn estimate_answer(mut row: Estimate, change: &mut Change) -> Result<Reply, Stop> {
    row.totals = Some(totals(&row.id.0, &row.currency, change.db()).await?);
    Reply::json(&row)
}

pub struct NewEstimate {
    method: String,
    currency: Option<String>,
    assumptions: String,
    notes: String,
    copy: bool,
}

impl Input for NewEstimate {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            method: fields.get("method", one_of(METHODS))?.or("hybrid".to_owned())?,
            currency: fields.get("currency", currency)?.optional(),
            assumptions: fields.get("assumptions", text(0, LONG))?.or(String::new())?,
            notes: fields.get("notes", text(0, LONG))?.or(String::new())?,
            copy: fields.get("copy_previous", flag)?.or(true)?,
        })
    }
}

pub async fn create_estimate(ctx: Ctx, user: Principal, new: NewEstimate, mut change: Change) -> Result<Written, Stop> {
    let pursuit = ctx.id("solicitation_id")?;
    let found: Option<(bool, Option<String>)> = sqlx::query_as(
        "SELECT estimating_approved_at IS NOT NULL, currency FROM oe_solicitation WHERE id = $1 FOR UPDATE",
    )
    .bind(pursuit)
    .fetch_optional(change.db())
    .await?;
    let Some((true, usual)) = found else {
        return Err(REFUSED);
    };
    let last: Option<(String, i32)> = sqlx::query_as(
        "SELECT id, revision_no FROM oe_solicitation_estimate WHERE solicitation_id = $1 \
         ORDER BY revision_no DESC LIMIT 1",
    )
    .bind(pursuit)
    .fetch_optional(change.db())
    .await?;
    let row = Estimate {
        id: Id(new_id()),
        solicitation_id: Id(pursuit.to_owned()),
        revision_no: last.as_ref().map_or(1, |(_, number)| number + 1),
        method: new.method,
        status: "draft".to_owned(),
        currency: new.currency.or(usual).unwrap_or_default().to_uppercase(),
        assumptions: new.assumptions,
        notes: new.notes,
        approved_at: None,
        promoted_boq_id: None,
        totals: None,
    };
    sqlx::query(
        "INSERT INTO oe_solicitation_estimate (id, created_at, updated_at, solicitation_id, revision_no, method, \
         status, currency, assumptions, notes, created_by) SELECT $1, now, now, $2, $3, $4, 'draft', $5, $6, $7, $8 \
         FROM clock_timestamp() now",
    )
    .bind(&row.id.0)
    .bind(pursuit)
    .bind(row.revision_no)
    .bind(&row.method)
    .bind(&row.currency)
    .bind(&row.assumptions)
    .bind(&row.notes)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    if let Some((previous, _)) = &last {
        if new.copy {
            sqlx::query(
                "INSERT INTO oe_solicitation_estimate_line (id, created_at, updated_at, estimate_id, line_no, kind, \
                 description, unit, quantity, unit_cost, amount, assumptions, attachments, wbs_code, schedule_ref, \
                 baseline_ref) SELECT gen_random_uuid()::text, now, now, $1, line_no, kind, description, unit, \
                 quantity, unit_cost, amount, assumptions, attachments, wbs_code, schedule_ref, baseline_ref \
                 FROM oe_solicitation_estimate_line, clock_timestamp() now WHERE estimate_id = $2",
            )
            .bind(&row.id.0)
            .bind(previous)
            .execute(change.db())
            .await?;
        }
        sqlx::query(
            "UPDATE oe_solicitation_estimate SET status = 'superseded', updated_at = clock_timestamp() \
             WHERE solicitation_id = $1 AND id <> $2 AND status IN ('draft', 'submitted')",
        )
        .bind(pursuit)
        .bind(&row.id.0)
        .execute(change.db())
        .await?;
    }
    let reply = estimate_answer(row, &mut change).await?.created();
    Ok(answer(change, reply))
}

/// A `null` for one of these counts as not sent.
pub struct EstimateChange {
    method: Option<String>,
    assumptions: Option<String>,
    notes: Option<String>,
}

impl Input for EstimateChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            method: fields.get("method", one_of(METHODS))?.optional(),
            assumptions: fields.get("assumptions", text(0, LONG))?.optional(),
            notes: fields.get("notes", text(0, LONG))?.optional(),
        })
    }
}

pub async fn update_estimate(
    ctx: Ctx,
    _: Principal,
    sent: EstimateChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let mut row = editable(ctx.id("estimate_id")?, &mut change).await?;
    let mut update = Update::new("oe_solicitation_estimate");
    for (column, held, new) in [
        ("method", &mut row.method, sent.method),
        ("assumptions", &mut row.assumptions, sent.assumptions),
        ("notes", &mut row.notes, sent.notes),
    ] {
        if let Some(new) = new {
            update.set(column, held, new.clone());
            *held = new;
        }
    }
    update.run(&row.id.0, change.db()).await?;
    let reply = estimate_answer(row, &mut change).await?;
    Ok(answer(change, reply))
}

#[derive(Serialize, FromRow)]
pub(crate) struct LineOut {
    kind: String,
    description: String,
    unit: String,
    quantity: Option<String>,
    unit_cost: Option<String>,
    amount: Option<String>,
    assumptions: String,
    attachments: Stored<Vec<Record>>,
    wbs_code: String,
    schedule_ref: String,
    baseline_ref: String,
    id: Id,
    estimate_id: Id,
    line_no: i32,
    #[sqlx(default)]
    computed_amount: Option<String>,
}

fn attachments(value: &Value) -> Option<Vec<Record>> {
    list(0, LONG, |item: &Value| item.as_object().filter(|fields| fields.values().all(exact)).cloned())(value)
}

/// A `null` empties a number and counts as not sent for every other column.
pub struct LineChange {
    texts: Vec<(&'static str, String)>,
    quantity: Option<Option<Num>>,
    unit_cost: Option<Option<Num>>,
    amount: Option<Option<Num>>,
    attachments: Option<Vec<Record>>,
}

impl Input for LineChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut texts = Vec::new();
        if let Some(kind) = fields.get("kind", one_of(LINE_KINDS))?.optional() {
            texts.push(("kind", kind));
        }
        for (column, most) in [
            ("description", 2000),
            ("unit", 20),
            ("assumptions", LONG),
            ("wbs_code", 60),
            ("schedule_ref", 120),
            ("baseline_ref", 120),
        ] {
            if let Some(value) = fields.get(column, text(0, most))?.optional() {
                texts.push((column, value));
            }
        }
        Ok(Self {
            texts,
            quantity: fields.get("quantity", money)?.sent(),
            unit_cost: fields.get("unit_cost", money)?.sent(),
            amount: fields.get("amount", money)?.sent(),
            attachments: fields.get("attachments", attachments)?.optional(),
        })
    }
}

/// The estimate of the line of the path, locked and open, and the line.
async fn line_row(line: &str, change: &mut Change) -> Result<LineOut, Stop> {
    let row: Option<LineOut> = sqlx::query_as(
        "SELECT kind, description, unit, quantity::text AS quantity, unit_cost::text AS unit_cost, \
         amount::text AS amount, assumptions, attachments::text AS attachments, wbs_code, schedule_ref, \
         baseline_ref, id, estimate_id, line_no FROM oe_solicitation_estimate_line WHERE id = $1 FOR UPDATE",
    )
    .bind(line)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let row = row.ok_or(REFUSED)?;
    editable(&row.estimate_id.0, change).await?;
    Ok(row)
}

pub async fn update_estimate_line(
    ctx: Ctx,
    _: Principal,
    sent: LineChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let mut row = line_row(ctx.id("line_id")?, &mut change).await?;
    let mut update = Update::new("oe_solicitation_estimate_line");
    for (column, new) in sent.texts {
        let held = match column {
            "kind" => &mut row.kind,
            "description" => &mut row.description,
            "unit" => &mut row.unit,
            "assumptions" => &mut row.assumptions,
            "wbs_code" => &mut row.wbs_code,
            "schedule_ref" => &mut row.schedule_ref,
            _ => &mut row.baseline_ref,
        };
        update.set(column, held, new.clone());
        *held = new;
    }
    for (column, held, new) in [
        ("quantity", &mut row.quantity, sent.quantity),
        ("unit_cost", &mut row.unit_cost, sent.unit_cost),
        ("amount", &mut row.amount, sent.amount),
    ] {
        let Some(new) = new else { continue };
        let same = match (held.as_deref(), new) {
            (None, None) => true,
            (Some(old), Some(new)) => {
                Num::read(old)?.ok_or(Stop::Forward("a stored number of another shape"))?.compare(new)?
                    == Ordering::Equal
            }
            _ => false,
        };
        if !same {
            update.put(column, new.map(|number| Plain(number).to_string()), "::text::numeric");
        }
        *held = new.map(|number| number.to_string());
    }
    if let Some(attachments) = sent.attachments {
        if row.attachments.0 != attachments {
            let values = attachments.iter().cloned().map(Value::Object).collect();
            update.put("attachments", json::dumps(&Value::Array(values)), "::text::json");
        }
        row.attachments = Stored(attachments);
    }
    update.run(&row.id.0, change.db()).await?;
    let reply = Reply::json(&row)?;
    Ok(answer(change, reply))
}

pub async fn delete_estimate_line(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = line_row(ctx.id("line_id")?, &mut change).await?;
    sqlx::query("DELETE FROM oe_solicitation_estimate_line WHERE id = $1").bind(&row.id.0).execute(change.db()).await?;
    Ok(answer(change, Reply::nothing()))
}

// ── Approving an estimate and adding its lines ─────────────────────────────

pub(crate) async fn approve_estimate(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let estimate = ctx.id("estimate_id")?.to_owned();
    let pursuit: Option<String> =
        sqlx::query_scalar("SELECT solicitation_id FROM oe_solicitation_estimate WHERE id = $1")
            .bind(&estimate)
            .fetch_optional(change.db())
            .await?;
    let pursuit = pursuit.ok_or(REFUSED)?;
    locked(&mut change, &pursuit).await?;
    let row: Option<Estimate> =
        sqlx::query_as(ESTIMATE).bind(&estimate).fetch_optional(change.db()).await.map_err(failed)?;
    let mut row = row.ok_or(REFUSED)?;
    if row.status == "superseded" {
        return Err(REFUSED);
    }
    if row.status != "approved" {
        sqlx::query(
            "UPDATE oe_solicitation_estimate SET status = 'superseded', updated_at = clock_timestamp() \
             WHERE solicitation_id = $1 AND id <> $2 AND status = 'approved' AND promoted_boq_id IS NULL",
        )
        .bind(&pursuit)
        .bind(&estimate)
        .execute(change.db())
        .await?;
        sqlx::query(
            "UPDATE oe_solicitation_estimate SET status = 'approved', approved_at = (now() AT TIME ZONE 'UTC')::date, \
             approved_by = $2, updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(&estimate)
        .bind(&user.id)
        .execute(change.db())
        .await?;
        let revision = row.revision_no.to_string();
        let event = Event { kind: "estimate_approved", subject: &revision, ..Event::default() };
        log(&mut change, &pursuit, &user.id, event).await?;
        let read: Option<Estimate> =
            sqlx::query_as(ESTIMATE).bind(&estimate).fetch_optional(change.db()).await.map_err(failed)?;
        row = read.ok_or(REFUSED)?;
    }
    let reply = estimate_answer(row, &mut change).await?;
    Ok(answer(change, reply))
}

pub(crate) struct NewEstimateLine {
    kind: String,
    description: String,
    unit: String,
    quantity: Option<Num>,
    unit_cost: Option<Num>,
    amount: Option<Num>,
    assumptions: String,
    attachments: Vec<Record>,
    wbs_code: String,
    schedule_ref: String,
    baseline_ref: String,
}

impl Input for NewEstimateLine {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            kind: fields.get("kind", one_of(LINE_KINDS))?.or("other".to_owned())?,
            description: fields.get("description", text(0, 2000))?.or(String::new())?,
            unit: fields.get("unit", text(0, 20))?.or(String::new())?,
            quantity: fields.get("quantity", money)?.optional(),
            unit_cost: fields.get("unit_cost", money)?.optional(),
            amount: fields.get("amount", money)?.optional(),
            assumptions: fields.get("assumptions", text(0, LONG))?.or(String::new())?,
            attachments: fields.get("attachments", attachments)?.or(Vec::new())?,
            wbs_code: fields.get("wbs_code", text(0, 60))?.or(String::new())?,
            schedule_ref: fields.get("schedule_ref", text(0, 120))?.or(String::new())?,
            baseline_ref: fields.get("baseline_ref", text(0, 120))?.or(String::new())?,
        })
    }
}

pub(crate) async fn add_estimate_lines(
    ctx: Ctx,
    _: Principal,
    sent: Vec<NewEstimateLine>,
    mut change: Change,
) -> Result<Written, Stop> {
    let estimate = ctx.id("estimate_id")?.to_owned();
    editable(&estimate, &mut change).await?;
    if sent.len() > 500 {
        return Err(Stop::Forward("a long list of lines is Python's to take"));
    }
    let top: i32 = sqlx::query_scalar(
        "SELECT coalesce(max(line_no), 0) FROM oe_solicitation_estimate_line WHERE estimate_id = $1",
    )
    .bind(&estimate)
    .fetch_one(change.db())
    .await?;
    let mut rows = Vec::with_capacity(sent.len());
    for (line_no, line) in (top + 1..).zip(sent) {
        let id = new_id();
        let plain = |number: Option<Num>| number.map(|number| Plain(number).to_string());
        let attached = Value::Array(line.attachments.iter().cloned().map(Value::Object).collect());
        sqlx::query(
            "INSERT INTO oe_solicitation_estimate_line (id, created_at, updated_at, estimate_id, line_no, kind, \
             description, unit, quantity, unit_cost, amount, assumptions, attachments, wbs_code, schedule_ref, \
             baseline_ref) SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::numeric, $8::text::numeric, \
             $9::text::numeric, $10, $11::text::json, $12, $13, $14 FROM clock_timestamp() t",
        )
        .bind(&id)
        .bind(&estimate)
        .bind(line_no)
        .bind(&line.kind)
        .bind(&line.description)
        .bind(&line.unit)
        .bind(plain(line.quantity))
        .bind(plain(line.unit_cost))
        .bind(plain(line.amount))
        .bind(&line.assumptions)
        .bind(json::dumps(&attached))
        .bind(&line.wbs_code)
        .bind(&line.schedule_ref)
        .bind(&line.baseline_ref)
        .execute(change.db())
        .await?;
        rows.push(LineOut {
            kind: line.kind,
            description: line.description,
            unit: line.unit,
            quantity: line.quantity.map(|number| number.to_string()),
            unit_cost: line.unit_cost.map(|number| number.to_string()),
            amount: line.amount.map(|number| number.to_string()),
            assumptions: line.assumptions,
            attachments: Stored(line.attachments),
            wbs_code: line.wbs_code,
            schedule_ref: line.schedule_ref,
            baseline_ref: line.baseline_ref,
            id: Id(id),
            estimate_id: Id(estimate.clone()),
            line_no,
            computed_amount: None,
        });
    }
    let reply = Reply::json(&rows)?.created();
    Ok(answer(change, reply))
}

// ── A surety programme changed ─────────────────────────────────────────────

pub(crate) struct ProgramChange {
    surety: Option<String>,
    program: Option<String>,
    notes: Option<String>,
    aggregate: Option<Option<Num>>,
    single: Option<Option<Num>>,
    confirmed: Option<Option<String>>,
    facility: Option<Option<String>>,
}

impl Input for ProgramChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.get("confirm_over_limit", flag)?.or(false)?;
        Ok(Self {
            surety: fields.get("surety_name", text(1, 255))?.optional(),
            program: fields.get("program_name", text(0, 120))?.optional(),
            notes: fields.get("notes", text(0, LONG))?.optional(),
            aggregate: fields.get("aggregate_limit", money)?.sent(),
            single: fields.get("single_job_limit", money)?.sent(),
            confirmed: fields.get("capacity_confirmed_on", date)?.sent(),
            facility: fields.get("facility_id", id)?.sent(),
        })
    }
}

const PROGRAM: &str = "SELECT surety_name, program_name, currency, aggregate_limit::text AS aggregate_limit, \
     single_job_limit::text AS single_job_limit, capacity_confirmed_on::text AS capacity_confirmed_on, \
     facility_id, notes, id FROM oe_surety_program WHERE id = $1 FOR UPDATE";

pub(crate) async fn update_program(
    ctx: Ctx,
    _: Principal,
    sent: ProgramChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let program = ctx.id("program_id")?.to_owned();
    let row: Option<Program> =
        sqlx::query_as(PROGRAM).bind(&program).fetch_optional(change.db()).await.map_err(failed)?;
    let row = row.ok_or(REFUSED)?;
    if let Some(Some(on)) = &sent.confirmed
        && in_future(on, &mut change).await?
    {
        return Err(REFUSED);
    }
    if let Some(Some(facility)) = &sent.facility {
        let held: Option<String> = sqlx::query_scalar("SELECT currency FROM oe_guarantees_facility WHERE id = $1")
            .bind(facility)
            .fetch_optional(change.db())
            .await?;
        if held.as_deref() != Some(row.currency.as_str()) {
            return Err(REFUSED);
        }
    }
    let mut update = Update::new("oe_surety_program");
    let mut lowered = false;
    for (column, held, new) in [
        ("aggregate_limit", &row.aggregate_limit, sent.aggregate),
        ("single_job_limit", &row.single_job_limit, sent.single),
    ] {
        let Some(new) = new else { continue };
        let order = match (held.as_deref(), new) {
            (Some(held), Some(new)) => {
                Some(new.compare(Num::read(held)?.ok_or(Stop::Forward("a stored number of another shape"))?)?)
            }
            _ => None,
        };
        let same = held.is_none() && new.is_none() || order == Some(Ordering::Equal);
        lowered |= new.is_some() && (held.is_none() || order == Some(Ordering::Less));
        if !same {
            update.put(column, new.map(|number| Plain(number).to_string()), "::text::numeric");
        }
    }
    if lowered {
        let carries: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_pursuit_bond WHERE program_id = $1)")
            .bind(&program)
            .fetch_one(change.db())
            .await?;
        if carries {
            return Err(Stop::Forward("a limit below what the programme carries is Python's to judge"));
        }
    }
    for (column, held, new) in [
        ("surety_name", &row.surety_name, &sent.surety),
        ("program_name", &row.program_name, &sent.program),
        ("notes", &row.notes, &sent.notes),
    ] {
        if let Some(new) = new
            && held != new
        {
            update.put(column, new.clone(), "");
        }
    }
    if let Some(new) = &sent.confirmed
        && row.capacity_confirmed_on != *new
    {
        update.put("capacity_confirmed_on", new.clone(), "::text::date");
    }
    if let Some(new) = &sent.facility
        && row.facility_id.as_ref().map(|id| id.0.as_str()) != new.as_deref()
    {
        update.put("facility_id", new.clone(), "");
    }
    update.run(&program, change.db()).await?;
    let read: Option<Program> =
        sqlx::query_as(PROGRAM).bind(&program).fetch_optional(change.db()).await.map_err(failed)?;
    let mut row = read.ok_or(REFUSED)?;
    // Python answers with the number as sent, not as the column holds it.
    for (held, new) in [(&mut row.aggregate_limit, sent.aggregate), (&mut row.single_job_limit, sent.single)] {
        if let Some(new) = new {
            *held = new.map(|number| number.to_string());
        }
    }
    let reply = Reply::json(&row)?;
    Ok(answer(change, reply))
}
