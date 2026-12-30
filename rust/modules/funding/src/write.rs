//! The writes of the funding records. Python keeps no history of them and publishes no event.
//!
//! An answer is the record Python holds in memory: the stored row with the sent values over it, so an
//! amount reads as it was sent and not as the column rounds it.

use std::cmp::Ordering;

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written, ask,
    body::{amount as sent_amount, decimal, flag, id, list, one_of, stripped, whole},
    json::{self, record},
    moment, new_id,
    num::{Num, Plain},
    projects,
    stored::failed,
    text::py_strip,
};
use serde_json::{Value, json};
use sqlx::{Postgres, QueryBuilder};

use crate::{Record, amount, iso_day, obligation, shaped, text, today};

const LONG: usize = usize::MAX;
const INSTRUMENTS: &[&str] = &["grant", "loan", "repayment_grant", "guarantee", "tax_relief", "equity"];
const LEVELS: &[&str] = &["supranational", "national", "regional", "municipal"];
const PROGRAMME_STATES: &[&str] = &["draft", "open", "closed", "suspended"];
const APPLICATION_STATES: &[&str] = &["draft", "submitted", "in_review", "approved", "rejected", "withdrawn", "closed"];
const DISBURSEMENT_STATES: &[&str] = &["draft", "submitted", "approved", "paid", "rejected"];
const PROOF_KINDS: &[&str] = &["interim", "final"];
const PROOF_STATES: &[&str] = &["pending", "drafting", "submitted", "accepted", "rejected"];
const OBLIGATION_KINDS: &[&str] = &[
    "application_deadline",
    "measure_start",
    "disbursement",
    "spend_window",
    "interim_report",
    "final_report",
    "retention_end",
    "condition",
];
const OBLIGATION_SOURCES: &[&str] = &["programme_rule", "award_notice", "manual"];
const OBLIGATION_STATES: &[&str] = &["open", "done", "waived"];
const ELIGIBILITY: &[&str] = &["eligible", "partially_eligible", "not_eligible", "undecided"];
const ALLOCATION_SOURCES: &[&str] = &["estimate", "boq", "invoice", "manual"];

pub(crate) fn routes(module: Module) -> Module {
    let catalogue = Access::NoProject {
        permission: Some("funding.manage_programmes"),
        reason: "the catalogue of programmes belongs to no project",
    };
    let by = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    let in_body = Access::ProjectInBody { permission: Some("funding.create"), rule: Rule::Shared };
    let (post, patch, delete) = (Method::POST, Method::PATCH, Method::DELETE);
    module
        .write_body(
            "create_programme",
            post.clone(),
            "/api/v1/funding/programmes/",
            catalogue,
            State::On,
            create_programme,
        )
        .write_body(
            "update_programme",
            patch.clone(),
            "/api/v1/funding/programmes/{programme_id}",
            catalogue,
            State::On,
            update_programme,
        )
        .write(
            "delete_programme",
            delete.clone(),
            "/api/v1/funding/programmes/{programme_id}",
            catalogue,
            State::On,
            delete_programme,
        )
        .write_body(
            "create_application",
            post.clone(),
            "/api/v1/funding/applications/",
            in_body,
            State::On,
            create_application,
        )
        .write_body(
            "update_application",
            patch.clone(),
            "/api/v1/funding/applications/{application_id}",
            by("funding.update"),
            State::On,
            update_application,
        )
        .write(
            "delete_application",
            delete.clone(),
            "/api/v1/funding/applications/{application_id}",
            by("funding.delete"),
            State::On,
            delete_application,
        )
        .write_body(
            "record_award",
            post.clone(),
            "/api/v1/funding/applications/{application_id}/award",
            by("funding.record_award"),
            State::On,
            record_award,
        )
        .write_body(
            "create_disbursement",
            post.clone(),
            "/api/v1/funding/applications/{application_id}/disbursements/",
            by("funding.request_disbursement"),
            State::On,
            create_disbursement,
        )
        .write_body(
            "update_disbursement",
            patch.clone(),
            "/api/v1/funding/disbursements/{disbursement_id}",
            by("funding.update"),
            State::On,
            update_disbursement,
        )
        .write_body(
            "confirm_disbursement_receipt",
            post.clone(),
            "/api/v1/funding/disbursements/{disbursement_id}/receipt",
            by("funding.confirm_receipt"),
            State::On,
            confirm_disbursement_receipt,
        )
        .write(
            "delete_disbursement",
            delete.clone(),
            "/api/v1/funding/disbursements/{disbursement_id}",
            by("funding.delete"),
            State::On,
            delete_disbursement,
        )
        .write_body(
            "create_proof",
            post.clone(),
            "/api/v1/funding/applications/{application_id}/proofs/",
            by("funding.submit_proof_of_use"),
            State::On,
            create_proof,
        )
        .write_body(
            "update_proof",
            patch.clone(),
            "/api/v1/funding/proofs/{proof_id}",
            by("funding.update"),
            State::On,
            update_proof,
        )
        .write(
            "accept_proof",
            post.clone(),
            "/api/v1/funding/proofs/{proof_id}/accept",
            by("funding.close_application"),
            State::On,
            accept_proof,
        )
        .write_body(
            "create_obligation",
            post.clone(),
            "/api/v1/funding/applications/{application_id}/obligations/",
            by("funding.create"),
            State::On,
            create_obligation,
        )
        .write_body(
            "update_obligation",
            patch.clone(),
            "/api/v1/funding/obligations/{obligation_id}",
            by("funding.update"),
            State::On,
            update_obligation,
        )
        .write_body(
            "create_allocation",
            post,
            "/api/v1/funding/applications/{application_id}/allocations/",
            by("funding.create"),
            State::On,
            create_allocation,
        )
        .write_body(
            "update_allocation",
            patch,
            "/api/v1/funding/allocations/{allocation_id}",
            by("funding.update"),
            State::On,
            update_allocation,
        )
        .write(
            "delete_allocation",
            delete,
            "/api/v1/funding/allocations/{allocation_id}",
            by("funding.delete"),
            State::On,
            delete_allocation,
        )
}

// ── Refusals ───────────────────────────────────────────────────────────────

/// A refusal Python words in the reader's language: it gives the whole answer.
const fn refused(reason: &'static str) -> Stop {
    Stop::Forward(reason)
}

/// A refusal Python writes in English only.
fn plain_refusal(detail: &str) -> Stop {
    Refusal::new(StatusCode::BAD_REQUEST, detail).into()
}

// ── Values ─────────────────────────────────────────────────────────────────

/// A value as Python holds it.
enum New {
    Text(String),
    Null,
    Flag(bool),
    Whole(i32),
    /// Written out with `format(value, "f")`.
    Money(Num),
    /// Written out with `str(value)`.
    Rate(Num),
    List(Vec<String>),
    /// A record already written out as JSON.
    Json(String),
}

type Values = Vec<(&'static str, New)>;

impl New {
    fn shown(&self) -> Value {
        match self {
            Self::Text(text) | Self::Json(text) => text.clone().into(),
            Self::Null => Value::Null,
            Self::Flag(flag) => (*flag).into(),
            Self::Whole(number) => (*number).into(),
            Self::Money(number) => Plain(*number).to_string().into(),
            Self::Rate(number) => number.to_string().into(),
            Self::List(items) => items.clone().into(),
        }
    }

    /// Whether the unit of work of Python writes it: amounts are compared by value.
    fn differs(&self, old: &Value) -> Result<bool, Stop> {
        Ok(match self {
            Self::Money(number) | Self::Rate(number) => {
                let old = old.as_str().ok_or(Stop::Forward("a stored amount that is missing"))?;
                amount(old)?.compare(*number)? != Ordering::Equal
            }
            other => other.shown() != *old,
        })
    }

    fn bind(&self, sql: &mut QueryBuilder<Postgres>) {
        match self {
            Self::Text(text) => sql.push_bind(text.clone()),
            Self::Null => sql.push_bind(None::<String>),
            Self::Flag(flag) => sql.push_bind(*flag),
            Self::Whole(number) => sql.push_bind(*number),
            Self::Money(number) | Self::Rate(number) => {
                sql.push_bind(Plain(*number).to_string()).push("::text::numeric")
            }
            Self::List(items) => sql.push_bind(json::dumps(&items.clone().into())).push("::text::json"),
            Self::Json(record) => sql.push_bind(record.clone()).push("::text::json"),
        };
    }

    fn put(&self, column: &'static str, update: &mut Update) {
        match self {
            Self::Text(text) => update.put(column, text.clone(), ""),
            Self::Null => update.put(column, None::<String>, ""),
            Self::Flag(flag) => update.put(column, *flag, ""),
            Self::Whole(number) => update.put(column, *number, ""),
            Self::Money(number) | Self::Rate(number) => {
                update.put(column, Plain(*number).to_string(), "::text::numeric");
            }
            Self::List(items) => update.put(column, json::dumps(&items.clone().into()), "::text::json"),
            Self::Json(record) => update.put(column, record.clone(), "::text::json"),
        }
    }
}

/// `FiniteDecimal` with `ge=0`.
fn money(value: &Value) -> Option<Num> {
    let limit = Num::new(10u128.pow(22), 0);
    sent_amount(value).filter(|number| !number.is_negative() && number.compare(limit).is_ok_and(Ordering::is_lt))
}

/// `Decimal6_3` from 0 to 100.
fn percent(value: &Value) -> Option<Num> {
    sent_amount(value)
        .filter(|number| !number.is_negative() && number.compare(Num::HUNDRED).is_ok_and(Ordering::is_le))?;
    decimal(6, 3)(value)
}

fn count(least: i32, most: i32) -> impl Fn(&Value) -> Option<i32> {
    move |value| whole(least.into(), most.into())(value).and_then(|number| i32::try_from(number).ok())
}

/// The fields of a body, collected in the order of the columns.
struct Sent<'a> {
    fields: Fields<'a>,
    values: Values,
}

impl<'a> Sent<'a> {
    fn new(fields: &Fields<'a>) -> Self {
        Self { fields: *fields, values: Vec::new() }
    }

    /// `field: T = default`
    fn or<T>(
        &mut self,
        name: &'static str,
        read: impl FnOnce(&'a Value) -> Option<T>,
        default: T,
        wrap: fn(T) -> New,
    ) -> Result<(), Stop> {
        let value = self.fields.get(name, read)?.or(default)?;
        self.values.push((name, wrap(value)));
        Ok(())
    }

    /// `field: str = ""`, each with its `max_length`.
    fn texts(&mut self, names: &[(&'static str, usize)]) -> Result<(), Stop> {
        names.iter().try_for_each(|&(name, most)| self.or(name, stripped(0, most), String::new(), New::Text))
    }

    /// `field: T | None = None` of a new record.
    fn maybe<T>(
        &mut self,
        name: &'static str,
        read: impl FnOnce(&'a Value) -> Option<T>,
        wrap: fn(T) -> New,
    ) -> Result<(), Stop> {
        let value = self.fields.get(name, read)?.optional();
        self.values.push((name, value.map_or(New::Null, wrap)));
        Ok(())
    }

    /// A field of a change whose column takes no `null`: Python fails on one in its own way.
    fn change<T>(
        &mut self,
        name: &'static str,
        read: impl FnOnce(&'a Value) -> Option<T>,
        wrap: fn(T) -> New,
    ) -> Result<(), Stop> {
        match self.fields.get(name, read)?.sent() {
            None => {}
            Some(Some(value)) => self.values.push((name, wrap(value))),
            Some(None) => return Err(Stop::Forward("a null for a column that takes none")),
        }
        Ok(())
    }

    /// A field of a change that may be emptied.
    fn clear<T>(
        &mut self,
        name: &'static str,
        read: impl FnOnce(&'a Value) -> Option<T>,
        wrap: fn(T) -> New,
    ) -> Result<(), Stop> {
        if let Some(value) = self.fields.get(name, read)?.sent() {
            self.values.push((name, value.map_or(New::Null, wrap)));
        }
        Ok(())
    }

    fn changed_texts(&mut self, names: &[(&'static str, usize)]) -> Result<(), Stop> {
        names.iter().try_for_each(|&(name, most)| self.change(name, stripped(0, most), New::Text))
    }
}

fn sent_text<'a>(values: &'a Values, name: &str) -> &'a str {
    let found = values.iter().find(|(column, _)| *column == name);
    match found {
        Some((_, New::Text(text))) => text,
        _ => "",
    }
}

// ── Rows ───────────────────────────────────────────────────────────────────

/// Insert one record. `None` when the unique key named in `taken` has it already. `empty` are
/// columns that get a fixed literal.
async fn insert_row(
    change: &mut Change,
    table: &str,
    values: &Values,
    empty: (&str, &str),
    taken: &str,
) -> Result<Option<String>, Stop> {
    let mut sql = QueryBuilder::new("INSERT INTO ");
    sql.push(table).push(" (id, created_at, updated_at").push(empty.0);
    for (column, _) in values {
        sql.push(", ").push(column);
    }
    sql.push(") SELECT ").push_bind(new_id()).push(", now, now").push(empty.1);
    for (_, value) in values {
        sql.push(", ");
        value.bind(&mut sql);
    }
    sql.push(" FROM clock_timestamp() now").push(taken).push(" RETURNING id");
    Ok(sql.build_query_scalar().fetch_optional(change.db()).await?)
}

/// A record of a table that has no unique key to meet.
async fn insert(change: &mut Change, table: &str, values: &Values) -> Result<String, Stop> {
    let id = insert_row(change, table, values, ("", ""), "").await?;
    id.ok_or(Stop::Forward("a record that was not stored"))
}

/// A record with an empty `metadata`.
async fn insert_with_metadata(
    change: &mut Change,
    table: &str,
    values: &Values,
    taken: &str,
) -> Result<Option<String>, Stop> {
    insert_row(change, table, values, (", metadata", ", '{}'::json"), taken).await
}

async fn stored_row(change: &mut Change, query: &'static str, id: &str) -> Result<Option<String>, Stop> {
    sqlx::query_scalar(query).bind(id).fetch_optional(change.db()).await.map_err(failed)
}

/// The record just inserted, with the values as Python holds them.
async fn inserted(change: &mut Change, query: &'static str, id: &str, values: &Values) -> Result<Record, Stop> {
    let stored = stored_row(change, query, id).await?.ok_or(Stop::Forward("a record that has just gone"))?;
    let mut row = record(&stored)?;
    for (column, value) in values {
        if let Some(held) = row.get_mut(*column) {
            *held = value.shown();
        }
    }
    Ok(row)
}

/// Put the sent values over a locked record and collect the columns that change.
fn apply(update: &mut Update, row: &mut Record, values: &Values) -> Result<(), Stop> {
    for (column, value) in values {
        let held = row.get_mut(*column).ok_or(Stop::Forward("a column that is not answered"))?;
        if value.differs(held)? {
            value.put(*column, update);
        }
        *held = value.shown();
    }
    Ok(())
}

async fn save(update: Update, row: &mut Record, change: &mut Change) -> Result<(), Stop> {
    let id = text(row, "id").to_owned();
    if let Some(at) = update.run(&id, change.db()).await? {
        row.insert("updated_at".to_owned(), at.into());
    }
    Ok(())
}

/// The record as the answer models of Python read it.
fn read_as_python(row: Record) -> Result<Record, Stop> {
    shaped(&Value::Object(row).to_string())
}

fn answer(change: Change, reply: Reply) -> Written {
    let history = History::Silent("funding keeps no history");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

const PROGRAMME: &str = programmes_of!("WHERE t.id = $1 FOR UPDATE");
const APPLICATION: &str = applications_of!("WHERE t.id = $1 FOR UPDATE");
const DISBURSEMENT: &str = disbursements_of!("WHERE t.id = $1 FOR UPDATE");
const PROOF: &str = proofs_of!("WHERE t.id = $1 FOR UPDATE");
const OBLIGATION: &str = obligations_of!("WHERE t.id = $1 FOR UPDATE");
const ALLOCATION: &str = allocations_of!("WHERE t.id = $1 FOR UPDATE");

/// The programme of the path, locked.
async fn programme_row(ctx: &Ctx, change: &mut Change) -> Result<Record, Stop> {
    let stored = stored_row(change, PROGRAMME, ctx.id("programme_id")?).await?;
    record(&stored.ok_or_else(|| refused("programme_not_found"))?)
}

/// The application of the path, locked, once the caller may see its project.
async fn application_row(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Record, Stop> {
    let stored = stored_row(change, APPLICATION, ctx.id("application_id")?).await?;
    let row = record(&stored.ok_or_else(|| refused("application_not_found"))?)?;
    projects::check(&ctx.pool, text(&row, "project_id"), user, Rule::Shared).await?;
    Ok(row)
}

/// A record that hangs on an application, locked, once the caller may see the project.
async fn child_row(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    query: &'static str,
    param: &str,
    missing: &'static str,
) -> Result<Record, Stop> {
    let stored = stored_row(change, query, ctx.id(param)?).await?;
    let row = record(&stored.ok_or_else(|| refused(missing))?)?;
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_funding_application WHERE id = $1")
        .bind(text(&row, "application_id"))
        .fetch_optional(change.db())
        .await?;
    let project = project.ok_or_else(|| refused("application_not_found"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(row)
}

async fn remove(change: &mut Change, sql: &'static str, id: &str) -> Result<(), Stop> {
    sqlx::query(sql).bind(id).execute(change.db()).await?;
    Ok(())
}

// ── Programmes ─────────────────────────────────────────────────────────────

const AMOUNTS_OF_PROGRAMME: [&str; 2] = ["min_amount", "max_amount"];
const RATES: [&str; 3] = ["funding_rate_percent", "own_share_percent", "aid_intensity_cap_percent"];
const LISTS: [&str; 3] = ["eligible_applicant_types", "eligible_cost_categories", "excluded_cost_categories"];

pub struct NewProgramme(Values);

impl Input for NewProgramme {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Sent::new(fields);
        let code = fields.get("code", stripped(1, 80))?.required()?;
        sent.values.push(("code", New::Text(code)));
        sent.texts(&[("name", 500), ("summary", LONG), ("authority_name", 255)])?;
        sent.or("authority_level", one_of(LEVELS), "national".to_owned(), New::Text)?;
        let country = fields.get("country", stripped(0, 2))?.or(String::new())?;
        if !country.is_ascii() {
            return Err(Stop::Forward("a country Python may capitalise differently"));
        }
        sent.values.push(("country", New::Text(country.to_ascii_uppercase())));
        sent.texts(&[("region_code", 20)])?;
        sent.or("instrument", one_of(INSTRUMENTS), "grant".to_owned(), New::Text)?;
        for name in RATES {
            sent.or(name, percent, Num::ZERO, New::Rate)?;
        }
        for name in AMOUNTS_OF_PROGRAMME {
            sent.or(name, money, Num::ZERO, New::Money)?;
        }
        sent.or("currency", stripped(0, 3), "EUR".to_owned(), New::Text)?;
        sent.or("de_minimis", flag, false, New::Flag)?;
        sent.or("cumulative", flag, true, New::Flag)?;
        sent.or("requires_application_before_start", flag, true, New::Flag)?;
        sent.texts(&[("application_window_start", 40), ("application_window_end", 40)])?;
        sent.or("rolling", flag, true, New::Flag)?;
        sent.or("proof_of_use_due_days", count(0, 3650), 0, New::Whole)?;
        sent.or("disbursement_spend_days", count(0, 3650), 0, New::Whole)?;
        sent.or("retention_years", count(0, 50), 0, New::Whole)?;
        for name in LISTS {
            sent.or(name, list(0, LONG, stripped(0, LONG)), Vec::new(), New::List)?;
        }
        sent.or("status", one_of(PROGRAMME_STATES), "open".to_owned(), New::Text)?;
        sent.texts(&[("source_url", 1000), ("last_verified_on", 40), ("notes", LONG)])?;
        sent.values.push(("pack_id", New::Text(String::new())));
        Ok(Self(sent.values))
    }
}

pub async fn create_programme(ctx: Ctx, _: Principal, new: NewProgramme, mut change: Change) -> Result<Written, Stop> {
    let taken = " ON CONFLICT (code, country) DO NOTHING";
    let id = insert_with_metadata(&mut change, "oe_funding_programme", &new.0, taken)
        .await?
        .ok_or_else(|| refused("programme_code_taken"))?;
    let row = inserted(&mut change, PROGRAMME, &id, &new.0).await?;
    let reply = Reply::json(&read_as_python(row)?)?.created();
    Ok(answer(change, reply))
}

pub struct ProgrammeChange(Values);

impl Input for ProgrammeChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Sent::new(fields);
        sent.changed_texts(&[("name", 500), ("summary", LONG), ("authority_name", 255), ("region_code", 20)])?;
        sent.change("authority_level", one_of(LEVELS), New::Text)?;
        sent.change("instrument", one_of(INSTRUMENTS), New::Text)?;
        for name in RATES {
            sent.change(name, percent, New::Rate)?;
        }
        for name in AMOUNTS_OF_PROGRAMME {
            sent.change(name, money, New::Money)?;
        }
        sent.changed_texts(&[("currency", 3)])?;
        for name in ["de_minimis", "cumulative", "requires_application_before_start", "rolling"] {
            sent.change(name, flag, New::Flag)?;
        }
        sent.changed_texts(&[("application_window_start", 40), ("application_window_end", 40)])?;
        sent.change("proof_of_use_due_days", count(0, 3650), New::Whole)?;
        sent.change("disbursement_spend_days", count(0, 3650), New::Whole)?;
        sent.change("retention_years", count(0, 50), New::Whole)?;
        for name in LISTS {
            sent.change(name, list(0, LONG, stripped(0, LONG)), New::List)?;
        }
        sent.change("status", one_of(PROGRAMME_STATES), New::Text)?;
        sent.changed_texts(&[("source_url", 1000), ("last_verified_on", 40), ("notes", LONG)])?;
        Ok(Self(sent.values))
    }
}

pub async fn update_programme(
    ctx: Ctx,
    _: Principal,
    sent: ProgrammeChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let mut row = programme_row(&ctx, &mut change).await?;
    let mut update = Update::new("oe_funding_programme");
    apply(&mut update, &mut row, &sent.0)?;
    save(update, &mut row, &mut change).await?;
    let reply = Reply::json(&read_as_python(row)?)?;
    Ok(answer(change, reply))
}

pub async fn delete_programme(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = programme_row(&ctx, &mut change).await?;
    let applied: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_funding_application WHERE programme_id = $1)")
            .bind(text(&row, "id"))
            .fetch_one(change.db())
            .await?;
    if applied {
        return Err(refused("programme_has_applications"));
    }
    remove(&mut change, "DELETE FROM oe_funding_programme WHERE id = $1", text(&row, "id")).await?;
    Ok(answer(change, Reply::nothing()))
}

// ── Applications ───────────────────────────────────────────────────────────

const AMOUNTS_OF_APPLICATION: [&str; 3] = ["eligible_cost_base", "requested_amount", "own_share_amount"];

pub struct NewApplication {
    project: String,
    programme: String,
    currency: String,
    values: Values,
}

impl Input for NewApplication {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let project = fields.get("project_id", id)?.required()?;
        let programme = fields.get("programme_id", id)?.required()?;
        let mut sent = Sent::new(fields);
        let code = fields.get("code", stripped(1, 50))?.required()?;
        sent.values.push(("code", New::Text(code)));
        sent.texts(&[("title", 500), ("applicant_name", 255), ("applicant_type", 60)])?;
        for name in AMOUNTS_OF_APPLICATION {
            sent.or(name, money, Num::ZERO, New::Money)?;
        }
        sent.texts(&[("submitted_on", 40), ("decision_expected_on", 40), ("measure_start_on", 40)])?;
        sent.or("early_start_approved", flag, false, New::Flag)?;
        sent.texts(&[("early_start_reference", 120)])?;
        sent.maybe("responsible_user_id", stripped(0, 36), New::Text)?;
        sent.maybe("linked_estimate_id", id, New::Text)?;
        sent.maybe("linked_schedule_id", id, New::Text)?;
        let currency = fields.get("currency", stripped(0, 3))?.or("EUR".to_owned())?;
        Ok(Self { project, programme, currency, values: sent.values })
    }
}

pub async fn create_application(
    ctx: Ctx,
    _: Principal,
    new: NewApplication,
    mut change: Change,
) -> Result<Written, Stop> {
    let granted: Option<String> = sqlx::query_scalar("SELECT currency FROM oe_funding_programme WHERE id = $1")
        .bind(&new.programme)
        .fetch_optional(change.db())
        .await?;
    let granted = granted.ok_or_else(|| refused("programme_not_found"))?;
    // The currency follows the programme unless the caller said otherwise.
    let currency = if new.currency.is_empty() || new.currency == "EUR" { granted } else { new.currency };
    let mut values = new.values;
    values.push(("currency", New::Text(currency)));
    values.push(("project_id", New::Text(new.project)));
    values.push(("programme_id", New::Text(new.programme)));
    values.push(("status", New::Text("draft".to_owned())));
    values.push(("approved_amount", New::Money(Num::ZERO)));
    for name in ["decided_on", "award_reference", "award_period_start", "award_period_end", "conditions"] {
        values.push((name, New::Text(String::new())));
    }
    values.push(("rejection_reason", New::Text(String::new())));
    let taken = " ON CONFLICT (project_id, code) DO NOTHING";
    let id = insert_with_metadata(&mut change, "oe_funding_application", &values, taken)
        .await?
        .ok_or_else(|| refused("application_code_taken"))?;
    let row = inserted(&mut change, APPLICATION, &id, &values).await?;
    let reply = Reply::json(&read_as_python(row)?)?.created();
    Ok(answer(change, reply))
}

pub struct ApplicationChange(Values);

impl Input for ApplicationChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Sent::new(fields);
        sent.changed_texts(&[("title", 500), ("applicant_name", 255), ("applicant_type", 60)])?;
        sent.change("status", one_of(APPLICATION_STATES), New::Text)?;
        for name in AMOUNTS_OF_APPLICATION {
            sent.change(name, money, New::Money)?;
        }
        sent.changed_texts(&[
            ("currency", 3),
            ("submitted_on", 40),
            ("decision_expected_on", 40),
            ("measure_start_on", 40),
        ])?;
        sent.change("early_start_approved", flag, New::Flag)?;
        sent.changed_texts(&[("early_start_reference", 120)])?;
        sent.clear("responsible_user_id", stripped(0, 36), New::Text)?;
        sent.clear("linked_estimate_id", id, New::Text)?;
        sent.clear("linked_schedule_id", id, New::Text)?;
        Ok(Self(sent.values))
    }
}

pub async fn update_application(
    ctx: Ctx,
    user: Principal,
    sent: ApplicationChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let mut row = application_row(&ctx, &user, &mut change).await?;
    if matches!(sent_text(&sent.0, "status"), "approved" | "rejected") {
        return Err(plain_refusal(
            "Record a decision through /applications/{id}/award, which also sets the award period",
        ));
    }
    let mut update = Update::new("oe_funding_application");
    apply(&mut update, &mut row, &sent.0)?;
    save(update, &mut row, &mut change).await?;
    let reply = Reply::json(&read_as_python(row)?)?;
    Ok(answer(change, reply))
}

pub async fn delete_application(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = application_row(&ctx, &user, &mut change).await?;
    if text(&row, "status") == "approved" {
        return Err(refused("approved_application_not_deletable"));
    }
    for sql in [
        "DELETE FROM oe_funding_disbursement WHERE application_id = $1",
        "DELETE FROM oe_funding_proof_of_use WHERE application_id = $1",
        "DELETE FROM oe_funding_obligation WHERE application_id = $1",
        "DELETE FROM oe_funding_cost_allocation WHERE application_id = $1",
        "DELETE FROM oe_funding_application WHERE id = $1",
    ] {
        remove(&mut change, sql, text(&row, "id")).await?;
    }
    Ok(answer(change, Reply::nothing()))
}

// ── Awards and the deadlines that follow ───────────────────────────────────

/// The terms of a programme that date the obligations.
#[derive(Default, sqlx::FromRow)]
struct Terms {
    code: String,
    proof_of_use_due_days: i32,
    disbursement_spend_days: i32,
    retention_years: i32,
}

/// The terms of the programme of an application.
async fn terms(change: &mut Change, application: &str) -> Result<Option<Terms>, Stop> {
    Ok(sqlx::query_as(
        "SELECT p.code, p.proof_of_use_due_days, p.disbursement_spend_days, p.retention_years \
         FROM oe_funding_programme p JOIN oe_funding_application a ON a.programme_id = p.id WHERE a.id = $1",
    )
    .bind(application)
    .fetch_optional(change.db())
    .await?)
}

const DAYS_LATER: &str = "SELECT to_char($1::text::date + $2::int, 'YYYY-MM-DD')";
/// PostgreSQL keeps 29 February at 28, as Python does.
const YEARS_LATER: &str = "SELECT to_char(($1::text::date + make_interval(years => $2::int))::date, 'YYYY-MM-DD')";

/// The day moved forward, or empty when the day or the number is missing.
async fn later(change: &mut Change, query: &'static str, day: &str, number: i32) -> Result<String, Stop> {
    let base = iso_day(day)?;
    if base.is_empty() || number <= 0 {
        return Ok(String::new());
    }
    let moved: String = sqlx::query_scalar(query).bind(base).bind(number).fetch_one(change.db()).await?;
    if moved.len() == 10 { Ok(moved) } else { Err(Stop::Forward("a day beyond what Python keeps")) }
}

fn fixed(value: &str) -> New {
    New::Text(value.to_owned())
}

/// A deadline the module derives from the terms of a programme.
async fn derived(
    change: &mut Change,
    application: &str,
    kind: &str,
    title: &str,
    detail: (&str, String, Value),
    due: &str,
    programme: &str,
) -> Result<(), Stop> {
    let (key, prose, params) = detail;
    let values = vec![
        ("detail_params", New::Json(json::dumps(&params))),
        ("application_id", fixed(application)),
        ("kind", fixed(kind)),
        ("title", fixed(title)),
        ("detail", New::Text(prose)),
        ("detail_key", fixed(key)),
        ("due_on", fixed(due)),
        ("source", fixed("programme_rule")),
        ("source_reference", fixed(programme)),
        ("status", fixed("open")),
        ("completed_on", fixed("")),
    ];
    insert(change, "oe_funding_obligation", &values).await.map(drop)
}

const DELETE_DERIVED: &str = "DELETE FROM oe_funding_obligation WHERE application_id = $1 \
     AND source = 'programme_rule' AND kind IN ('final_report', 'retention_end', 'spend_window')";
const DELETE_RETENTION: &str = "DELETE FROM oe_funding_obligation WHERE application_id = $1 \
     AND source = 'programme_rule' AND kind = 'retention_end'";

pub struct Award {
    approved: bool,
    decided_on: String,
    reference: String,
    amount: Num,
    start: String,
    end: String,
    conditions: String,
    reason: String,
}

impl Input for Award {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            approved: fields.get("approved", flag)?.required()?,
            decided_on: optional_text(fields, "decided_on", 40)?,
            reference: optional_text(fields, "award_reference", 120)?,
            amount: fields.get("approved_amount", money)?.or(Num::ZERO)?,
            start: optional_text(fields, "award_period_start", 40)?,
            end: optional_text(fields, "award_period_end", 40)?,
            conditions: optional_text(fields, "conditions", LONG)?,
            reason: optional_text(fields, "rejection_reason", LONG)?,
        })
    }
}

/// `field: str = ""`
fn optional_text(fields: &Fields, name: &str, most: usize) -> Result<String, Stop> {
    fields.get(name, stripped(0, most))?.or(String::new())
}

/// The calendar day of a sent value, or the value itself.
fn day_or(value: String) -> Result<String, Stop> {
    let day = iso_day(&value)?;
    Ok(if day.is_empty() { value } else { day })
}

pub async fn record_award(ctx: Ctx, user: Principal, award: Award, mut change: Change) -> Result<Written, Stop> {
    let mut row = application_row(&ctx, &user, &mut change).await?;
    if award.approved && award.end.is_empty() {
        return Err(refused("approval_needs_period_end"));
    }
    let application = text(&row, "id").to_owned();
    let end = day_or(award.end)?;
    let mut values: Values = vec![("decided_on", New::Text(day_or(award.decided_on)?))];
    if award.approved {
        values.extend([
            ("status", fixed("approved")),
            ("award_reference", New::Text(award.reference)),
            ("approved_amount", New::Money(award.amount)),
            ("award_period_start", New::Text(day_or(award.start)?)),
            ("award_period_end", New::Text(end.clone())),
            ("conditions", New::Text(award.conditions)),
            ("rejection_reason", fixed("")),
        ]);
    } else {
        values.extend([
            ("status", fixed("rejected")),
            ("rejection_reason", New::Text(award.reason)),
            ("approved_amount", New::Money(Num::ZERO)),
        ]);
    }
    let mut update = Update::new("oe_funding_application");
    apply(&mut update, &mut row, &values)?;
    save(update, &mut row, &mut change).await?;
    remove(&mut change, DELETE_DERIVED, &application).await?;
    let programme = if award.approved { terms(&mut change, &application).await? } else { None };
    if let Some(programme) = programme {
        let code = programme.code.as_str();
        let days = programme.proof_of_use_due_days;
        let due = later(&mut change, DAYS_LATER, &end, days).await?;
        if !due.is_empty() {
            let detail = (
                "funding.obligation_detail.final_report",
                format!("Due {days} days after the award period ends, under the terms of {code}"),
                json!({"days": days, "programme": code}),
            );
            derived(&mut change, &application, "final_report", "Final proof of use", detail, &due, code).await?;
        }
        let years = programme.retention_years;
        let kept = later(&mut change, YEARS_LATER, &end, years).await?;
        if !kept.is_empty() {
            let detail = (
                "funding.obligation_detail.retention_end",
                format!(
                    "{years} years of record keeping required by {code}. \
                     Recomputed from the acceptance date once the proof of use is accepted."
                ),
                json!({"years": years, "programme": code}),
            );
            derived(&mut change, &application, "retention_end", "Records may be destroyed", detail, &kept, code)
                .await?;
        }
    }
    let reply = Reply::json(&read_as_python(row)?)?;
    Ok(answer(change, reply))
}

// ── Disbursements ──────────────────────────────────────────────────────────

pub struct NewDisbursement(Values);

impl Input for NewDisbursement {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Sent::new(fields);
        sent.texts(&[("code", 50), ("period_from", 40), ("period_to", 40), ("requested_on", 40)])?;
        sent.or("amount_requested", money, Num::ZERO, New::Money)?;
        sent.or("invoice_ids", list(0, LONG, id), Vec::new(), New::List)?;
        sent.texts(&[("notes", LONG)])?;
        Ok(Self(sent.values))
    }
}

pub async fn create_disbursement(
    ctx: Ctx,
    user: Principal,
    new: NewDisbursement,
    mut change: Change,
) -> Result<Written, Stop> {
    // The lock on the application gives two draws at once two numbers.
    let application = application_row(&ctx, &user, &mut change).await?;
    if text(&application, "status") != "approved" {
        return Err(refused("draw_needs_approval"));
    }
    let owner = text(&application, "id");
    let sequence: i32 = sqlx::query_scalar(
        "SELECT coalesce(max(sequence), 0) + 1 FROM oe_funding_disbursement WHERE application_id = $1",
    )
    .bind(owner)
    .fetch_one(change.db())
    .await?;
    let mut values = new.0;
    values.push(("application_id", fixed(owner)));
    values.push(("sequence", New::Whole(sequence)));
    for name in ["approved_on", "received_on", "spend_deadline_on"] {
        values.push((name, fixed("")));
    }
    values.push(("amount_approved", New::Money(Num::ZERO)));
    values.push(("amount_received", New::Money(Num::ZERO)));
    values.push(("status", fixed("draft")));
    let id = insert(&mut change, "oe_funding_disbursement", &values).await?;
    let row = inserted(&mut change, DISBURSEMENT, &id, &values).await?;
    let reply = Reply::json(&read_as_python(row)?)?.created();
    Ok(answer(change, reply))
}

pub struct DisbursementChange(Values);

impl Input for DisbursementChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Sent::new(fields);
        sent.changed_texts(&[
            ("code", 50),
            ("period_from", 40),
            ("period_to", 40),
            ("requested_on", 40),
            ("approved_on", 40),
            ("received_on", 40),
        ])?;
        for name in ["amount_requested", "amount_approved", "amount_received"] {
            sent.change(name, money, New::Money)?;
        }
        sent.change("status", one_of(DISBURSEMENT_STATES), New::Text)?;
        sent.change("invoice_ids", list(0, LONG, id), New::List)?;
        sent.changed_texts(&[("notes", LONG)])?;
        Ok(Self(sent.values))
    }
}

async fn draw_row(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Record, Stop> {
    child_row(ctx, user, change, DISBURSEMENT, "disbursement_id", "draw_not_found").await
}

pub async fn update_disbursement(
    ctx: Ctx,
    user: Principal,
    sent: DisbursementChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let mut row = draw_row(&ctx, &user, &mut change).await?;
    if sent_text(&sent.0, "status") == "paid" {
        return Err(plain_refusal(
            "Record receipt through /disbursements/{id}/receipt, which also sets the spending deadline",
        ));
    }
    let mut update = Update::new("oe_funding_disbursement");
    apply(&mut update, &mut row, &sent.0)?;
    save(update, &mut row, &mut change).await?;
    let reply = Reply::json(&read_as_python(row)?)?;
    Ok(answer(change, reply))
}

pub struct Receipt {
    received_on: String,
    amount: Option<Num>,
}

impl Input for Receipt {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            received_on: fields.get("received_on", stripped(10, 40))?.required()?,
            amount: fields.get("amount_received", money)?.optional(),
        })
    }
}

pub async fn confirm_disbursement_receipt(
    ctx: Ctx,
    user: Principal,
    receipt: Receipt,
    mut change: Change,
) -> Result<Written, Stop> {
    let mut row = draw_row(&ctx, &user, &mut change).await?;
    let received = iso_day(&receipt.received_on)?;
    if received.is_empty() {
        return Err(plain_refusal("received_on must be a calendar date, as YYYY-MM-DD"));
    }
    let application = text(&row, "application_id").to_owned();
    let programme = terms(&mut change, &application).await?.unwrap_or_default();
    let window = programme.disbursement_spend_days;
    let deadline = later(&mut change, DAYS_LATER, &received, window).await?;
    let mut values: Values =
        vec![("received_on", fixed(&received)), ("status", fixed("paid")), ("spend_deadline_on", fixed(&deadline))];
    if let Some(amount) = receipt.amount {
        values.push(("amount_received", New::Money(amount)));
    }
    let mut update = Update::new("oe_funding_disbursement");
    apply(&mut update, &mut row, &values)?;
    save(update, &mut row, &mut change).await?;
    if !deadline.is_empty() {
        let sequence = row.get("sequence").and_then(Value::as_i64).ok_or(Stop::Forward("a draw without a number"))?;
        let code = programme.code.as_str();
        let detail = (
            "funding.obligation_detail.spend_window",
            format!("{window} days from receipt, under the terms of {code}"),
            json!({"days": window, "programme": code, "sequence": sequence}),
        );
        let title = format!("Spend the funds drawn in request {sequence}");
        derived(&mut change, &application, "spend_window", &title, detail, &deadline, code).await?;
    }
    let reply = Reply::json(&read_as_python(row)?)?;
    Ok(answer(change, reply))
}

pub async fn delete_disbursement(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = draw_row(&ctx, &user, &mut change).await?;
    if text(&row, "status") == "paid" {
        return Err(refused("paid_draw_not_deletable"));
    }
    remove(&mut change, "DELETE FROM oe_funding_disbursement WHERE id = $1", text(&row, "id")).await?;
    Ok(answer(change, Reply::nothing()))
}

// ── Proof of use ───────────────────────────────────────────────────────────

const TOTALS: [&str; 3] = ["total_eligible_spent", "total_funding_used", "total_own_share"];

pub struct NewProof {
    kind: String,
    due_on: String,
    values: Values,
}

impl Input for NewProof {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Sent::new(fields);
        sent.texts(&[("narrative_report", LONG)])?;
        for name in TOTALS {
            sent.or(name, money, Num::ZERO, New::Money)?;
        }
        sent.or("voucher_count", count(0, i32::MAX), 0, New::Whole)?;
        Ok(Self {
            kind: fields.get("kind", one_of(PROOF_KINDS))?.or("final".to_owned())?,
            due_on: fields.get("due_on", stripped(0, 40))?.or(String::new())?,
            values: sent.values,
        })
    }
}

pub async fn create_proof(ctx: Ctx, user: Principal, new: NewProof, mut change: Change) -> Result<Written, Stop> {
    let application = application_row(&ctx, &user, &mut change).await?;
    let owner = text(&application, "id");
    let mut due_on = new.due_on;
    if due_on.is_empty() && new.kind == "final" {
        // The deadline the award has already implied.
        let implied: Vec<String> = sqlx::query_scalar(
            "SELECT due_on FROM oe_funding_obligation WHERE application_id = $1 AND kind = 'final_report' \
             ORDER BY due_on",
        )
        .bind(owner)
        .fetch_all(change.db())
        .await?;
        for day in implied {
            if !iso_day(&day)?.is_empty() {
                due_on = day;
                break;
            }
        }
    }
    let mut values = new.values;
    values.push(("kind", New::Text(new.kind)));
    values.push(("due_on", New::Text(due_on)));
    values.push(("application_id", fixed(owner)));
    values.push(("status", fixed("pending")));
    for name in ["submitted_on", "accepted_on", "findings", "retention_until"] {
        values.push((name, fixed("")));
    }
    let id = insert(&mut change, "oe_funding_proof_of_use", &values).await?;
    let row = inserted(&mut change, PROOF, &id, &values).await?;
    let reply = Reply::json(&read_as_python(row)?)?.created();
    Ok(answer(change, reply))
}

pub struct ProofChange(Values);

impl Input for ProofChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Sent::new(fields);
        sent.change("kind", one_of(PROOF_KINDS), New::Text)?;
        sent.changed_texts(&[("due_on", 40), ("submitted_on", 40), ("accepted_on", 40)])?;
        sent.change("status", one_of(PROOF_STATES), New::Text)?;
        sent.changed_texts(&[("narrative_report", LONG)])?;
        for name in TOTALS {
            sent.change(name, money, New::Money)?;
        }
        sent.change("voucher_count", count(0, i32::MAX), New::Whole)?;
        sent.changed_texts(&[("findings", LONG)])?;
        Ok(Self(sent.values))
    }
}

async fn proof_row(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Record, Stop> {
    child_row(ctx, user, change, PROOF, "proof_id", "proof_not_found").await
}

pub async fn update_proof(ctx: Ctx, user: Principal, sent: ProofChange, mut change: Change) -> Result<Written, Stop> {
    let mut row = proof_row(&ctx, &user, &mut change).await?;
    if sent_text(&sent.0, "status") == "accepted" {
        return Err(plain_refusal(
            "Record acceptance through /proofs/{id}/accept, which also sets the retention deadline",
        ));
    }
    let mut update = Update::new("oe_funding_proof_of_use");
    apply(&mut update, &mut row, &sent.0)?;
    save(update, &mut row, &mut change).await?;
    let reply = Reply::json(&read_as_python(row)?)?;
    Ok(answer(change, reply))
}

pub async fn accept_proof(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let sent = ask::required(ask::text(&ctx, "accepted_on", 0, 40)?)?.to_owned();
    let mut row = proof_row(&ctx, &user, &mut change).await?;
    let accepted = iso_day(&sent)?;
    if accepted.is_empty() {
        return Err(plain_refusal("accepted_on must be a calendar date, as YYYY-MM-DD"));
    }
    let application = text(&row, "application_id").to_owned();
    let programme = terms(&mut change, &application).await?.unwrap_or_default();
    let years = programme.retention_years;
    let kept = later(&mut change, YEARS_LATER, &accepted, years).await?;
    let values: Values =
        vec![("accepted_on", fixed(&accepted)), ("status", fixed("accepted")), ("retention_until", fixed(&kept))];
    let mut update = Update::new("oe_funding_proof_of_use");
    apply(&mut update, &mut row, &values)?;
    save(update, &mut row, &mut change).await?;
    if !kept.is_empty() {
        remove(&mut change, DELETE_RETENTION, &application).await?;
        let code = programme.code.as_str();
        let detail = (
            "funding.obligation_detail.retention_end_accepted",
            format!("{years} years from acceptance of the proof of use on {accepted}"),
            json!({"years": years, "accepted_on": accepted}),
        );
        derived(&mut change, &application, "retention_end", "Records may be destroyed", detail, &kept, code).await?;
    }
    let reply = Reply::json(&read_as_python(row)?)?;
    Ok(answer(change, reply))
}

// ── Obligations ────────────────────────────────────────────────────────────

pub struct NewObligation(Values);

impl Input for NewObligation {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Sent::new(fields);
        sent.or("kind", one_of(OBLIGATION_KINDS), "condition".to_owned(), New::Text)?;
        sent.texts(&[("title", 500), ("detail", LONG), ("due_on", 40)])?;
        let source = fields.get("source", one_of(OBLIGATION_SOURCES))?.or("manual".to_owned())?;
        // `programme_rule` marks the rows the module regenerates.
        let source = if source == "programme_rule" { "award_notice".to_owned() } else { source };
        sent.values.push(("source", New::Text(source)));
        sent.texts(&[("source_reference", 255)])?;
        sent.maybe("responsible_user_id", stripped(0, 36), New::Text)?;
        Ok(Self(sent.values))
    }
}

pub async fn create_obligation(
    ctx: Ctx,
    user: Principal,
    new: NewObligation,
    mut change: Change,
) -> Result<Written, Stop> {
    let application = application_row(&ctx, &user, &mut change).await?;
    let mut values = new.0;
    values.push(("application_id", fixed(text(&application, "id"))));
    values.push(("status", fixed("open")));
    values.push(("completed_on", fixed("")));
    values.push(("detail_key", fixed("")));
    values.push(("detail_params", New::Json("{}".to_owned())));
    let id = insert(&mut change, "oe_funding_obligation", &values).await?;
    let stored = stored_row(&mut change, OBLIGATION, &id).await?;
    let stored = stored.ok_or(Stop::Forward("an obligation that has just gone"))?;
    let reply = Reply::json(&obligation(&stored, "")?)?.created();
    Ok(answer(change, reply))
}

pub struct ObligationChange(Values);

impl Input for ObligationChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Sent::new(fields);
        sent.changed_texts(&[("title", 500), ("detail", LONG), ("due_on", 40)])?;
        sent.clear("responsible_user_id", stripped(0, 36), New::Text)?;
        sent.change("status", one_of(OBLIGATION_STATES), New::Text)?;
        sent.changed_texts(&[("completed_on", 40)])?;
        Ok(Self(sent.values))
    }
}

pub async fn update_obligation(
    ctx: Ctx,
    user: Principal,
    sent: ObligationChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let day = today(&ctx)?;
    let mut row = child_row(&ctx, &user, &mut change, OBLIGATION, "obligation_id", "obligation_not_found").await?;
    // The wording of a derived deadline belongs to the server.
    let replaced: Vec<&str> = sent
        .0
        .iter()
        .filter(|(column, value)| {
            matches!(*column, "title" | "detail")
                && text(&row, "source") == "programme_rule"
                && matches!(value, New::Text(new) if py_strip(new) != py_strip(text(&row, column)))
        })
        .map(|(column, _)| *column)
        .collect();
    if !replaced.is_empty() {
        let detail = json!({
            "message": "This deadline is derived from the programme's terms and its wording is written from them, \
                        so it cannot be replaced here. Add an obligation of your own to track it in your own words.",
            "message_key": "funding.obligation.derived_wording_is_not_editable",
            "fields": replaced,
        });
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let mut update = Update::new("oe_funding_obligation");
    apply(&mut update, &mut row, &sent.0)?;
    save(update, &mut row, &mut change).await?;
    let reply = Reply::json(&obligation(&Value::Object(row).to_string(), &day)?)?;
    Ok(answer(change, reply))
}

// ── Cost allocations ───────────────────────────────────────────────────────

/// Whether more is eligible than was allocated.
fn exceeds(row: &Record) -> Result<bool, Stop> {
    Ok(amount(text(row, "eligible_amount"))?.compare(amount(text(row, "amount"))?)? == Ordering::Greater)
}

pub struct NewAllocation {
    values: Values,
    too_much: bool,
}

impl Input for NewAllocation {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Sent::new(fields);
        sent.texts(&[("cost_group", 40), ("description", 500)])?;
        let total = fields.get("amount", money)?.or(Num::ZERO)?;
        let eligible = fields.get("eligible_amount", money)?.or(Num::ZERO)?;
        sent.values.push(("amount", New::Money(total)));
        sent.values.push(("eligible_amount", New::Money(eligible)));
        sent.or("eligibility", one_of(ELIGIBILITY), "undecided".to_owned(), New::Text)?;
        sent.texts(&[("reason", LONG)])?;
        sent.or("source_kind", one_of(ALLOCATION_SOURCES), "manual".to_owned(), New::Text)?;
        sent.maybe("source_ref_id", id, New::Text)?;
        Ok(Self { values: sent.values, too_much: eligible.compare(total)? == Ordering::Greater })
    }
}

pub async fn create_allocation(
    ctx: Ctx,
    user: Principal,
    new: NewAllocation,
    mut change: Change,
) -> Result<Written, Stop> {
    let application = application_row(&ctx, &user, &mut change).await?;
    if new.too_much {
        return Err(refused("eligible_exceeds_amount"));
    }
    let mut values = new.values;
    values.push(("application_id", fixed(text(&application, "id"))));
    let id = insert(&mut change, "oe_funding_cost_allocation", &values).await?;
    let row = inserted(&mut change, ALLOCATION, &id, &values).await?;
    let reply = Reply::json(&read_as_python(row)?)?.created();
    Ok(answer(change, reply))
}

pub struct AllocationChange(Values);

impl Input for AllocationChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Sent::new(fields);
        sent.changed_texts(&[("cost_group", 40), ("description", 500)])?;
        sent.change("amount", money, New::Money)?;
        sent.change("eligible_amount", money, New::Money)?;
        sent.change("eligibility", one_of(ELIGIBILITY), New::Text)?;
        sent.changed_texts(&[("reason", LONG)])?;
        sent.change("source_kind", one_of(ALLOCATION_SOURCES), New::Text)?;
        sent.clear("source_ref_id", id, New::Text)?;
        Ok(Self(sent.values))
    }
}

async fn allocation_row(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Record, Stop> {
    child_row(ctx, user, change, ALLOCATION, "allocation_id", "allocation_not_found").await
}

pub async fn update_allocation(
    ctx: Ctx,
    user: Principal,
    sent: AllocationChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let mut row = allocation_row(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_funding_cost_allocation");
    apply(&mut update, &mut row, &sent.0)?;
    if exceeds(&row)? {
        return Err(refused("eligible_exceeds_amount"));
    }
    save(update, &mut row, &mut change).await?;
    let reply = Reply::json(&read_as_python(row)?)?;
    Ok(answer(change, reply))
}

pub async fn delete_allocation(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = allocation_row(&ctx, &user, &mut change).await?;
    remove(&mut change, "DELETE FROM oe_funding_cost_allocation WHERE id = $1", text(&row, "id")).await?;
    Ok(answer(change, Reply::nothing()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn amounts_are_compared_by_value() {
        let two = New::Money(Num::new(200, 2));
        assert!(!two.differs(&"2.0000".into()).unwrap() && two.differs(&"2.01".into()).unwrap());
        assert_eq!(two.shown(), Value::from("2.00"));
    }
}
