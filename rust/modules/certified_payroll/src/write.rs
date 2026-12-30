//! Writing the wage determinations, their craft lines and who works under which. None of these
//! changes keeps history or publishes.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{Field, id, list, one_of, stripped, whole},
    moment, new_id, projects,
    stored::failed,
};
use serde_json::Value;
use sqlx::PgConnection;

use crate::{Assignment, Classification, Determination, classify};

const AUTHORITIES: [&str; 3] = ["federal", "state", "awarding_body"];
const METHODS: [&str; 3] = ["published_schedule", "local_wage_survey", "federal_locality_determination"];
const ELECTIONS: [&str; 3] = ["plan", "cash", "mixed"];

fn done(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("certified payroll keeps no history of this"),
        Events::Silent("and this change publishes no event"),
    )
}

fn missing(detail: &'static str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, detail).into()
}

// ── What may be sent ─────────────────────────────────────────────────

/// A rate as `str(Decimal(text))` writes it again, or blank. Any other spelling is left to Python.
fn money(value: &Value) -> Option<String> {
    let text = stripped(0, 50)(value)?;
    if text.is_empty() {
        return Some(text);
    }
    let digits = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
    let (number, part) = text.split_once('.').map_or((text.as_str(), None), |(a, b)| (a, Some(b)));
    let plain = digits(number)
        && (number == "0" || !number.starts_with('0'))
        && part.is_none_or(|part| digits(part) && part.len() <= 6);
    plain.then_some(text)
}

fn ordinal(value: &Value) -> Option<i64> {
    whole(i32::MIN.into(), i32::MAX.into())(value)
}

pub struct CraftLine {
    code: String,
    title: String,
    basic_hourly_rate: String,
    fringe_rate: String,
    note: String,
    ordinal: i64,
}

fn craft(fields: &Fields) -> Result<CraftLine, Stop> {
    let rate = |name| {
        let rate: String = fields.get(name, money)?.or("0".into())?;
        Ok::<_, Stop>(if rate.is_empty() { "0".to_owned() } else { rate })
    };
    Ok(CraftLine {
        code: fields.get("code", stripped(1, 120))?.required()?,
        title: fields.get("title", stripped(1, 255))?.required()?,
        basic_hourly_rate: rate("basic_hourly_rate")?,
        fringe_rate: rate("fringe_rate")?,
        note: fields.get("note", stripped(0, 2000))?.or(String::new())?,
        ordinal: fields.get("ordinal", ordinal)?.or(0)?,
    })
}

impl Input for CraftLine {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        craft(fields)
    }
}

pub struct NewDetermination {
    authority: String,
    identifier: String,
    /// `authority_name`, `jurisdiction`, `locality`, `title`, `statute_reference`, `source_note`.
    texts: [String; 6],
    determination_method: Option<String>,
    /// `decision_date`, `effective_date`, `expires_on`.
    dates: [Option<String>; 3],
    currency: String,
    lines: Vec<CraftLine>,
}

impl Input for NewDetermination {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let blank = |name, most| fields.get(name, stripped(0, most))?.or(String::new());
        let date = |name| Ok::<_, Stop>(fields.get(name, stripped(0, 20))?.optional());
        let line = |value: &Value| craft(&Fields::of(value)?).ok();
        Ok(Self {
            authority: fields.get("authority", one_of(&AUTHORITIES))?.or("federal".into())?,
            identifier: fields.get("identifier", stripped(1, 120))?.required()?,
            texts: [
                blank("authority_name", 255)?,
                blank("jurisdiction", 20)?,
                blank("locality", 160)?,
                blank("title", 255)?,
                blank("statute_reference", 255)?,
                blank("source_note", 4000)?,
            ],
            determination_method: fields.get("determination_method", one_of(&METHODS))?.optional(),
            dates: [date("decision_date")?, date("effective_date")?, date("expires_on")?],
            currency: fields.get("currency", stripped(0, 10))?.or("USD".into())?,
            lines: match fields.get("classifications", Some)? {
                Field::Absent => Vec::new(),
                Field::Null => return Err(Stop::Forward("a null list, which Python refuses")),
                Field::Is(value) => {
                    list(0, 1000, line)(value).ok_or(Stop::Forward("a craft line that Python refuses"))?
                }
            },
        })
    }
}

/// The columns a change may set, with the most characters each takes. A `null` changes nothing.
const EDITABLE: [(&str, usize); 11] = [
    ("authority_name", 255),
    ("jurisdiction", 20),
    ("locality", 160),
    ("identifier", 120),
    ("title", 255),
    ("decision_date", 20),
    ("effective_date", 20),
    ("expires_on", 20),
    ("statute_reference", 255),
    ("source_note", 4000),
    ("currency", 10),
];

pub struct DeterminationChange {
    authority: Option<String>,
    determination_method: Option<String>,
    texts: [Option<String>; 11],
}

impl Input for DeterminationChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut texts: [Option<String>; 11] = Default::default();
        for (slot, (name, most)) in texts.iter_mut().zip(EDITABLE) {
            *slot = fields.get(name, stripped(0, most))?.optional();
        }
        Ok(Self {
            authority: fields.get("authority", one_of(&AUTHORITIES))?.optional(),
            determination_method: fields.get("determination_method", one_of(&METHODS))?.optional(),
            texts,
        })
    }
}

pub struct NewAssignment {
    resource_id: Option<String>,
    worker_name: String,
    worker_identifier: String,
    classification_id: String,
    valid_from: Option<String>,
    valid_to: Option<String>,
    paid_basic_rate: Option<String>,
    paid_fringe_rate: Option<String>,
    fringe_election: Option<String>,
    note: String,
}

impl Input for NewAssignment {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            resource_id: fields.get("resource_id", id)?.optional(),
            worker_name: fields.get("worker_name", stripped(1, 255))?.required()?,
            worker_identifier: fields.get("worker_identifier", stripped(0, 60))?.or(String::new())?,
            classification_id: fields.get("classification_id", id)?.required()?,
            valid_from: fields.get("valid_from", stripped(0, 20))?.optional(),
            valid_to: fields.get("valid_to", stripped(0, 20))?.optional(),
            paid_basic_rate: fields.get("paid_basic_rate", money)?.optional(),
            paid_fringe_rate: fields.get("paid_fringe_rate", money)?.optional(),
            fringe_election: fields.get("fringe_election", one_of(&ELECTIONS))?.optional(),
            note: fields.get("note", stripped(0, 2000))?.or(String::new())?,
        })
    }
}

/// What was sent: the outer `None` is a field that was not.
pub struct AssignmentChange {
    resource_id: Option<Option<String>>,
    worker_name: Option<String>,
    worker_identifier: Option<String>,
    classification_id: Option<String>,
    valid_from: Option<Option<String>>,
    valid_to: Option<Option<String>>,
    paid_basic_rate: Option<Option<String>>,
    paid_fringe_rate: Option<Option<String>>,
    fringe_election: Option<Option<String>>,
    note: Option<String>,
}

/// A column that holds no `null`. Python fails on one.
fn kept<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Absent => Ok(None),
        Field::Is(value) => Ok(Some(value)),
        Field::Null => Err(Stop::Forward("a null for a column that holds none")),
    }
}

impl Input for AssignmentChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            resource_id: fields.get("resource_id", id)?.sent(),
            worker_name: kept(fields.get("worker_name", stripped(0, 255))?)?,
            worker_identifier: kept(fields.get("worker_identifier", stripped(0, 60))?)?,
            classification_id: kept(fields.get("classification_id", id)?)?,
            valid_from: fields.get("valid_from", stripped(0, 20))?.sent(),
            valid_to: fields.get("valid_to", stripped(0, 20))?.sent(),
            paid_basic_rate: fields.get("paid_basic_rate", money)?.sent(),
            paid_fringe_rate: fields.get("paid_fringe_rate", money)?.sent(),
            fringe_election: fields.get("fringe_election", one_of(&ELECTIONS))?.sent(),
            note: kept(fields.get("note", stripped(0, 2000))?)?,
        })
    }
}

// ── Determinations ───────────────────────────────────────────────────

async fn determination(db: &mut PgConnection, id: &str) -> Result<Determination, Stop> {
    let mut row: Determination = sqlx::query_as(concat!(
        "SELECT t.id, t.project_id, t.authority, t.authority_name, t.jurisdiction, t.locality, t.identifier, \
         t.title, t.determination_method, t.decision_date, t.effective_date, t.expires_on, t.statute_reference, \
         t.source_note, t.currency, t.locked, t.metadata::text AS metadata_, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_certpay_determination t WHERE t.id = $1"
    ))
    .bind(id)
    .fetch_one(&mut *db)
    .await
    .map_err(failed)?;
    classify(db, std::slice::from_mut(&mut row)).await?;
    Ok(row)
}

/// The determination of the address, locked, once the caller may see its project.
async fn owned(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, String, bool), Stop> {
    let id = ctx.id("determination_id")?;
    let row: Option<(String, String, bool)> =
        sqlx::query_as("SELECT project_id, identifier, locked FROM oe_certpay_determination WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let (project, identifier, locked) = row.ok_or_else(|| missing("Wage determination not found"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok((id.to_owned(), identifier, locked))
}

/// The same, refused when a certified week rests on it.
async fn unlocked(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<String, Stop> {
    let (id, identifier, locked) = owned(ctx, user, change).await?;
    if locked {
        let detail = format!(
            "Wage determination {identifier} is cited by a certified payroll and can no longer be changed. \
             Record the superseding determination as a new one instead."
        );
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    Ok(id)
}

async fn insert_line(
    db: &mut PgConnection,
    determination: &str,
    line: &CraftLine,
    ordinal: i64,
) -> Result<String, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_certpay_classification (id, created_at, updated_at, determination_id, code, title, \
         basic_hourly_rate, fringe_rate, note, ordinal) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7, $8 FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(determination)
    .bind(&line.code)
    .bind(&line.title)
    .bind(&line.basic_hourly_rate)
    .bind(&line.fringe_rate)
    .bind(&line.note)
    .bind(i32::try_from(ordinal).map_err(|_| Stop::Forward("a position past the column"))?)
    .execute(db)
    .await?;
    Ok(id)
}

pub async fn create_determination(
    ctx: Ctx,
    _: Principal,
    input: NewDetermination,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = new_id();
    let [authority_name, jurisdiction, locality, title, statute_reference, source_note] = &input.texts;
    let [decision_date, effective_date, expires_on] = &input.dates;
    // A second determination of one identifier breaks a key, and Python answers that.
    sqlx::query(
        "INSERT INTO oe_certpay_determination (id, created_at, updated_at, project_id, authority, authority_name, \
         jurisdiction, locality, identifier, title, determination_method, decision_date, effective_date, \
         expires_on, statute_reference, source_note, currency, locked, metadata) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, false, '{}' \
         FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(ctx.project()?)
    .bind(&input.authority)
    .bind(authority_name)
    .bind(jurisdiction)
    .bind(locality)
    .bind(&input.identifier)
    .bind(title)
    .bind(&input.determination_method)
    .bind(decision_date)
    .bind(effective_date)
    .bind(expires_on)
    .bind(statute_reference)
    .bind(source_note)
    .bind(&input.currency)
    .execute(change.db())
    .await?;
    let mut row = determination(change.db(), &id).await?;
    for (position, line) in (0i64..).zip(&input.lines) {
        let ordinal = if line.ordinal == 0 { position } else { line.ordinal };
        insert_line(change.db(), &id, line, ordinal).await?;
    }
    // Python has the collection loaded before the lines are added, so it answers without them.
    row.classifications.clear();
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

pub async fn update_determination(
    ctx: Ctx,
    user: Principal,
    input: DeterminationChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = unlocked(&ctx, &user, &mut change).await?;
    let old = determination(change.db(), &id).await?;
    let mut update = Update::new("oe_certpay_determination");
    let [name, jurisdiction, locality, identifier, title, decided, effective, expires, statute, source, currency] =
        input.texts;
    for (column, held, sent) in [
        ("authority", &old.authority, input.authority),
        ("authority_name", &old.authority_name, name),
        ("jurisdiction", &old.jurisdiction, jurisdiction),
        ("locality", &old.locality, locality),
        ("identifier", &old.identifier, identifier),
        ("title", &old.title, title),
        ("statute_reference", &old.statute_reference, statute),
        ("source_note", &old.source_note, source),
        ("currency", &old.currency, currency),
    ] {
        if let Some(sent) = sent {
            update.set(column, held, sent);
        }
    }
    for (column, held, sent) in [
        ("determination_method", &old.determination_method, input.determination_method),
        ("decision_date", &old.decision_date, decided),
        ("effective_date", &old.effective_date, effective),
        ("expires_on", &old.expires_on, expires),
    ] {
        if sent.is_some() {
            update.set(column, held, sent);
        }
    }
    update.run(&id, change.db()).await?;
    let row = determination(change.db(), &id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

pub async fn delete_determination(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = unlocked(&ctx, &user, &mut change).await?;
    // Its lines and their assignments go with it by the keys of the database.
    sqlx::query("DELETE FROM oe_certpay_determination WHERE id = $1").bind(&id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

pub async fn add_classification(
    ctx: Ctx,
    user: Principal,
    input: CraftLine,
    mut change: Change,
) -> Result<Written, Stop> {
    let determination = unlocked(&ctx, &user, &mut change).await?;
    // A code the determination has already breaks a key, and Python answers that.
    let id = insert_line(change.db(), &determination, &input, input.ordinal).await?;
    let row: Classification = sqlx::query_as(concat!(
        "SELECT t.id, t.determination_id, t.code, t.title, t.basic_hourly_rate, t.fringe_rate, t.note, \
         t.ordinal, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_certpay_classification t WHERE t.id = $1"
    ))
    .bind(&id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

// ── Assignments ──────────────────────────────────────────────────────

async fn assignment(db: &mut PgConnection, id: &str) -> Result<Assignment, Stop> {
    sqlx::query_as(concat!(
        "SELECT t.id, t.project_id, t.resource_id, t.worker_name, t.worker_identifier, t.classification_id, \
         t.valid_from, t.valid_to, t.paid_basic_rate, t.paid_fringe_rate, t.fringe_election, t.note, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_certpay_assignment t WHERE t.id = $1"
    ))
    .bind(id)
    .fetch_one(db)
    .await
    .map_err(failed)
}

/// Whether a craft line of that id exists, whichever determination it is of.
async fn a_line(db: &mut PgConnection, id: &str) -> Result<bool, Stop> {
    sqlx::query_scalar("SELECT EXISTS(SELECT 1 FROM oe_certpay_classification WHERE id = $1)")
        .bind(id)
        .fetch_one(db)
        .await
        .map_err(failed)
}

pub async fn create_assignment(
    ctx: Ctx,
    _: Principal,
    input: NewAssignment,
    mut change: Change,
) -> Result<Written, Stop> {
    if !a_line(change.db(), &input.classification_id).await? {
        return Err(missing("Wage classification not found"));
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_certpay_assignment (id, created_at, updated_at, project_id, resource_id, worker_name, \
         worker_identifier, classification_id, valid_from, valid_to, paid_basic_rate, paid_fringe_rate, \
         fringe_election, note) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12 FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(ctx.project()?)
    .bind(&input.resource_id)
    .bind(&input.worker_name)
    .bind(&input.worker_identifier)
    .bind(&input.classification_id)
    .bind(&input.valid_from)
    .bind(&input.valid_to)
    .bind(&input.paid_basic_rate)
    .bind(&input.paid_fringe_rate)
    .bind(&input.fringe_election)
    .bind(&input.note)
    .execute(change.db())
    .await?;
    let row = assignment(change.db(), &id).await?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

/// The assignment of the address, locked, once the caller may see its project.
async fn placed<'a>(ctx: &'a Ctx, user: &Principal, change: &mut Change) -> Result<&'a str, Stop> {
    let id = ctx.id("assignment_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_certpay_assignment WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let project = project.ok_or_else(|| missing("Classification assignment not found"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(id)
}

pub async fn update_assignment(
    ctx: Ctx,
    user: Principal,
    input: AssignmentChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = placed(&ctx, &user, &mut change).await?;
    let old = assignment(change.db(), id).await?;
    let mut update = Update::new("oe_certpay_assignment");
    let held = old.classification_id.0;
    if let Some(line) = input.classification_id {
        if line != held && !a_line(change.db(), &line).await? {
            return Err(Stop::Forward("no such craft line, which breaks a key in Python"));
        }
        update.set("classification_id", &held, line);
    }
    for (column, held, sent) in [
        ("worker_name", &old.worker_name, input.worker_name),
        ("worker_identifier", &old.worker_identifier, input.worker_identifier),
        ("note", &old.note, input.note),
    ] {
        if let Some(sent) = sent {
            update.set(column, held, sent);
        }
    }
    let resource = old.resource_id.map(|resource| resource.0);
    for (column, held, sent) in [
        ("resource_id", &resource, input.resource_id),
        ("valid_from", &old.valid_from, input.valid_from),
        ("valid_to", &old.valid_to, input.valid_to),
        ("paid_basic_rate", &old.paid_basic_rate, input.paid_basic_rate),
        ("paid_fringe_rate", &old.paid_fringe_rate, input.paid_fringe_rate),
        ("fringe_election", &old.fringe_election, input.fringe_election),
    ] {
        if let Some(sent) = sent {
            update.set(column, held, sent);
        }
    }
    update.run(id, change.db()).await?;
    let row = assignment(change.db(), id).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

pub async fn delete_assignment(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = placed(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_certpay_assignment WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}
