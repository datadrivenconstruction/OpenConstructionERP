use oe_core::{
    Ctx, Outcome, PageQuery, Principal, Reply, Rule, Stop, ask,
    json::truthy,
    moment, projects, stored,
    text::{day, id, py_strip},
};
use serde::Serialize;
use serde_json::{Map, Value};
use time::{Date, OffsetDateTime, Time, UtcOffset};

/// A stored JSON object that both sides write alike.
pub(crate) fn object(text: &str) -> Result<Map<String, Value>, Stop> {
    match serde_json::from_str::<Value>(text) {
        Ok(Value::Object(fields)) if fields.values().all(stored::alike) => Ok(fields),
        _ => Err(Stop::Forward("a stored value of another shape")),
    }
}

/// A sealed deadline as a UTC instant. It needs a clock time and an offset; a text that has
/// both in another spelling is left to Python.
pub(crate) fn sealed_deadline(text: Option<&str>) -> Result<Option<String>, Stop> {
    let raw = text.unwrap_or_default().trim().to_uppercase();
    let zoned = raw.split_once('T').is_some_and(|(_, clock)| clock.ends_with('Z') || clock.contains(['+', '-']));
    if !zoned || !raw.contains(':') {
        return Ok(None);
    }
    instant(&raw).map(Some).ok_or(Stop::Forward("a deadline written in another way"))
}

/// `YYYY-MM-DDTHH:MM[:SS[.ffffff]]` with `Z` or `+HH:MM`, written as pydantic writes it in UTC.
fn instant(text: &str) -> Option<String> {
    if !text.is_ascii() {
        return None;
    }
    let date = day(text.get(..10)?)?;
    let rest = text.get(10..)?.strip_prefix('T')?;
    let (clock, offset) = if let Some(clock) = rest.strip_suffix('Z') {
        (clock, UtcOffset::UTC)
    } else {
        let at = rest.len().checked_sub(6)?;
        let (clock, offset) = (rest.get(..at)?, rest.get(at..)?);
        let sign: i8 = match offset.get(..1)? {
            "+" => 1,
            "-" => -1,
            _ => return None,
        };
        let hours = two(offset.get(1..3)?, 14)?;
        let minutes = two(offset.get(4..)?, 59)?;
        if offset.get(3..4)? != ":" {
            return None;
        }
        (clock, UtcOffset::from_hms(sign * hours.cast_signed(), sign * minutes.cast_signed(), 0).ok()?)
    };
    let (clock, fraction) = clock.split_once('.').map_or((clock, None), |(clock, part)| (clock, Some(part)));
    let mut parts = clock.split(':');
    let hour = two(parts.next()?, 23)?;
    let minute = two(parts.next()?, 59)?;
    let second = parts.next().map(|part| two(part, 59));
    if parts.next().is_some() || second.is_none() && fraction.is_some() {
        return None;
    }
    let micro = match fraction {
        None => 0,
        Some(part) if (1..=6).contains(&part.len()) && part.bytes().all(|b| b.is_ascii_digit()) => {
            format!("{part:0<6}").parse().ok()?
        }
        Some(_) => return None,
    };
    let clock = Time::from_hms_micro(hour, minute, second.unwrap_or(Some(0))?, micro).ok()?;
    if !(1..=9998).contains(&date.year()) {
        return None;
    }
    let utc = date.with_time(clock).assume_offset(offset).to_offset(UtcOffset::UTC);
    let fraction = if utc.microsecond() == 0 { String::new() } else { format!(".{:06}", utc.microsecond()) };
    Some(format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}{fraction}Z",
        utc.year(),
        u8::from(utc.month()),
        utc.day(),
        utc.hour(),
        utc.minute(),
        utc.second()
    ))
}

fn two(text: &str, most: u8) -> Option<u8> {
    if text.len() != 2 || !text.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    text.parse().ok().filter(|number| *number <= most)
}

#[derive(sqlx::FromRow)]
pub(crate) struct Row {
    id: String,
    project_id: String,
    boq_id: Option<String>,
    name: String,
    description: String,
    status: String,
    deadline: Option<String>,
    metadata: String,
    created_at: String,
    updated_at: String,
    bid_count: i64,
    sealed: bool,
    dual_opening: Option<bool>,
    first_approver_id: Option<String>,
    first_approved_at: Option<String>,
    opened_at: Option<String>,
    opened_by: Option<String>,
    legal_entity_id: Option<String>,
    trade: Option<String>,
}

#[derive(Serialize)]
struct Sealing {
    state: &'static str,
    dual_opening: bool,
    deadline_utc: Option<String>,
    first_approver_id: Option<String>,
    first_approved_at: Option<String>,
    opened_at: Option<String>,
    opened_by: Option<String>,
}

#[derive(Serialize)]
pub(crate) struct Package {
    id: String,
    project_id: String,
    boq_id: Option<String>,
    name: String,
    description: String,
    status: String,
    deadline: Option<String>,
    pub(crate) metadata: Map<String, Value>,
    created_at: String,
    updated_at: String,
    bid_count: i64,
    submission_mode: &'static str,
    sealed: Option<Sealing>,
    legal_entity_id: Option<String>,
    trade: Option<String>,
}

fn state(opened: bool, first_approver: Option<&str>) -> &'static str {
    if opened {
        "opened"
    } else if first_approver.is_some_and(|who| !who.is_empty()) {
        "awaiting_second"
    } else {
        "sealed"
    }
}

impl Package {
    pub(crate) fn new(row: Row) -> Result<Self, Stop> {
        let sealed = if row.sealed {
            Some(Sealing {
                state: state(row.opened_at.is_some(), row.first_approver_id.as_deref()),
                dual_opening: row.dual_opening.unwrap_or_default(),
                deadline_utc: sealed_deadline(row.deadline.as_deref())?,
                first_approver_id: row.first_approver_id,
                first_approved_at: row.first_approved_at,
                opened_at: row.opened_at,
                opened_by: row.opened_by,
            })
        } else {
            None
        };
        Ok(Self {
            id: id(row.id)?,
            project_id: id(row.project_id)?,
            boq_id: row.boq_id.map(id).transpose()?,
            name: row.name,
            description: row.description,
            status: row.status,
            deadline: row.deadline,
            metadata: object(&row.metadata)?,
            created_at: row.created_at,
            updated_at: row.updated_at,
            bid_count: row.bid_count,
            submission_mode: if sealed.is_some() { "sealed" } else { "informal" },
            sealed,
            legal_entity_id: row.legal_entity_id.map(id).transpose()?,
            trade: row.trade,
        })
    }
}

/// A package with its count of bids and its seal; the caller adds the `WHERE`.
macro_rules! select_packages {
    () => {
        concat!(
            "SELECT p.id, p.project_id, p.boq_id, p.name, p.description, p.status, p.deadline, ",
            "p.metadata::text AS metadata, ",
            moment!("p.created_at"),
            " AS created_at, ",
            moment!("p.updated_at"),
            " AS updated_at, (SELECT count(*) FROM oe_tendering_bid b WHERE b.package_id = p.id) AS bid_count, ",
            "s.package_id IS NOT NULL AS sealed, s.dual_opening, s.first_approver_id, ",
            moment!("s.first_approved_at"),
            " AS first_approved_at, ",
            moment!("s.opened_at"),
            " AS opened_at, s.opened_by, p.legal_entity_id, p.trade FROM oe_tendering_package p ",
            "LEFT JOIN oe_tendering_sealing s ON s.package_id = p.id ",
        )
    };
}
pub(crate) use select_packages;

const PACKAGES: &str =
    concat!(select_packages!(), "WHERE p.project_id = $1 ORDER BY p.created_at DESC LIMIT $2 OFFSET $3");

pub(crate) fn page(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)
}

async fn of_project(ctx: &Ctx, project: &str) -> Outcome {
    let page = page(ctx)?;
    let rows: Vec<Row> =
        sqlx::query_as(PACKAGES).bind(project).bind(page.limit).bind(page.offset).fetch_all(&ctx.pool).await?;
    Reply::json(&rows.into_iter().map(Package::new).collect::<Result<Vec<_>, _>>()?)
}

pub(crate) async fn list(ctx: Ctx, _: Principal) -> Outcome {
    of_project(&ctx, ctx.project()?).await
}

/// Without a project there is nothing to list.
pub(crate) async fn root(ctx: Ctx, user: Principal) -> Outcome {
    page(&ctx)?;
    let Some(project) = ask::id(&ctx, "project_id")? else { return Reply::json(&Vec::<Value>::new()) };
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    of_project(&ctx, project).await
}

#[derive(sqlx::FromRow)]
pub(crate) struct Opened {
    pub(crate) project_id: String,
    pub(crate) deadline: Option<String>,
    pub(crate) metadata: String,
}

/// The package, if the caller may open its project.
pub(crate) async fn opened(ctx: &Ctx, user: &Principal) -> Result<Opened, Stop> {
    let package: Option<Opened> = sqlx::query_as(
        "SELECT project_id, deadline, metadata::text AS metadata FROM oe_tendering_package WHERE id = $1",
    )
    .bind(ctx.id("package_id")?)
    .fetch_optional(&ctx.pool)
    .await?;
    let package = package.ok_or(Stop::Forward("an id Python may know under another name"))?;
    projects::check(&ctx.pool, &package.project_id, user, Rule::Shared).await?;
    Ok(package)
}

#[derive(Serialize)]
pub(crate) struct Recipient {
    id: String,
    company_name: String,
    pub(crate) email: String,
    subcontractor_id: Option<String>,
    contact_id: Option<String>,
    status: String,
    sent_at: Option<String>,
    last_error: Option<String>,
    created_at: String,
}

/// A text field of a stored recipient. Python would turn any other value into text its own way.
fn text(entry: &Map<String, Value>, name: &str, missing: &str) -> Result<String, Stop> {
    match entry.get(name) {
        None => Ok(missing.to_owned()),
        Some(Value::String(text)) => Ok(text.clone()),
        Some(_) => Err(Stop::Forward("a recipient of another shape")),
    }
}

fn optional(entry: &Map<String, Value>, name: &str) -> Result<Option<String>, Stop> {
    match entry.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(Stop::Forward("a recipient of another shape")),
    }
}

fn entries<'a>(fields: &'a Map<String, Value>, name: &str) -> impl Iterator<Item = &'a Map<String, Value>> {
    fields.get(name).and_then(Value::as_array).into_iter().flatten().filter_map(Value::as_object)
}

/// `_recipient_to_response`
pub(crate) fn recipient(entry: &Map<String, Value>) -> Result<Recipient, Stop> {
    Ok(Recipient {
        id: text(entry, "id", "")?,
        company_name: text(entry, "company_name", "")?,
        email: text(entry, "email", "")?,
        subcontractor_id: optional(entry, "subcontractor_id")?,
        contact_id: optional(entry, "contact_id")?,
        status: text(entry, "status", "pending")?,
        sent_at: optional(entry, "sent_at")?,
        last_error: optional(entry, "last_error")?,
        created_at: text(entry, "created_at", "")?,
    })
}

pub(crate) async fn recipients(ctx: Ctx, user: Principal) -> Outcome {
    let metadata = object(&opened(&ctx, &user).await?.metadata)?;
    let listed = entries(&metadata, "recipients").map(recipient);
    Reply::json(&listed.collect::<Result<Vec<_>, Stop>>()?)
}

#[derive(Serialize)]
struct Excerpts<'a> {
    items: Vec<&'a Map<String, Value>>,
    total: usize,
}

pub(crate) async fn excerpts(ctx: Ctx, user: Principal) -> Outcome {
    let metadata = object(&opened(&ctx, &user).await?.metadata)?;
    let items: Vec<_> =
        entries(&metadata, "drawing_excerpts").filter(|entry| entry.get("document_id").is_some_and(truthy)).collect();
    Reply::json(&Excerpts { total: items.len(), items })
}

#[derive(sqlx::FromRow)]
pub(crate) struct Asked {
    pub(crate) id: String,
    package_id: String,
    number: i32,
    question: String,
    answer: String,
    status: String,
    recipient_id: Option<String>,
    asked_by_email: String,
    asked_at: String,
    answered_at: Option<String>,
    published_at: Option<String>,
    addendum_id: Option<String>,
}

#[derive(Serialize)]
pub(crate) struct Clarification {
    id: String,
    package_id: String,
    number: i32,
    question: String,
    answer: String,
    status: String,
    recipient_id: Option<String>,
    asked_by_email: String,
    asked_at: String,
    answered_at: Option<String>,
    published_at: Option<String>,
    addendum_id: Option<String>,
    days_before_closing: Option<i64>,
}

pub(crate) const QUESTIONS: &str = concat!(
    "SELECT c.id, c.package_id, c.number, c.question, c.answer, c.status, c.recipient_id, c.asked_by_email, ",
    moment!("c.asked_at"),
    " AS asked_at, ",
    moment!("c.answered_at"),
    " AS answered_at, ",
    moment!("c.published_at"),
    " AS published_at, c.addendum_id FROM oe_tendering_clarification c WHERE c.package_id = $1 ORDER BY c.number"
);

pub(crate) fn questions_page(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)
}

/// The day a package closes, from the first ten characters of its deadline.
pub(crate) fn closing_day(deadline: Option<&str>) -> Result<Option<Date>, Stop> {
    let head: String = py_strip(deadline.unwrap_or_default()).chars().take(10).collect();
    if !head.bytes().any(|b| b.is_ascii_digit()) {
        return Ok(None);
    }
    day(&head).map(Some).ok_or(Stop::Forward("a deadline written in another way"))
}

#[derive(Serialize)]
struct Questions {
    items: Vec<Clarification>,
    total: usize,
    offset: i64,
    limit: i64,
}

/// A question as the buyer sees it, with the days it left the bidders before closing.
pub(crate) fn shown(row: Asked, close: Option<Date>, today: Date) -> Result<Clarification, Stop> {
    // The instant is written in UTC, so it starts with the day Python counts from.
    let answered = row.answered_at.as_deref().map(|at| at.get(..10).and_then(day));
    let reference = match answered {
        None => today,
        Some(day) => day.ok_or(Stop::Forward("an answer date out of range"))?,
    };
    Ok(Clarification {
        id: id(row.id)?,
        package_id: id(row.package_id)?,
        number: row.number,
        question: row.question,
        answer: row.answer,
        status: row.status,
        recipient_id: row.recipient_id,
        asked_by_email: row.asked_by_email,
        asked_at: row.asked_at,
        answered_at: row.answered_at,
        published_at: row.published_at,
        addendum_id: row.addendum_id,
        days_before_closing: close.map(|close| (close - reference).whole_days()),
    })
}

pub(crate) async fn clarifications(ctx: Ctx, user: Principal) -> Outcome {
    let page = questions_page(&ctx)?;
    let package = opened(&ctx, &user).await?;
    let close = closing_day(package.deadline.as_deref())?;
    let rows: Vec<Asked> = sqlx::query_as(QUESTIONS).bind(ctx.id("package_id")?).fetch_all(&ctx.pool).await?;
    let total = rows.len();
    let today = OffsetDateTime::now_utc().date();
    let shown = rows.into_iter().skip(usize::try_from(page.offset).unwrap_or(usize::MAX));
    let items = shown.take(usize::try_from(page.limit).unwrap_or_default()).map(|row| self::shown(row, close, today));
    let items = items.collect::<Result<_, Stop>>()?;
    Reply::json(&Questions { items, total, offset: page.offset, limit: page.limit })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sealed_deadlines() {
        for (text, utc) in [
            ("2026-05-01T12:00:00+02:00", "2026-05-01T10:00:00Z"),
            ("2026-05-01t00:30+01:00", "2026-04-30T23:30:00Z"),
            (" 2026-05-01T12:00:00.000Z", "2026-05-01T12:00:00Z"),
            ("2026-05-01T12:00:00.5-05:30", "2026-05-01T17:30:00.500000Z"),
        ] {
            assert_eq!(sealed_deadline(Some(text)).unwrap().as_deref(), Some(utc), "{text}");
        }
        for text in ["", "2026-05-01", "2026-05-01T12:00:00", "soon"] {
            assert_eq!(sealed_deadline(Some(text)).unwrap(), None, "{text}");
        }
        for other in ["2026-02-30T12:00:00Z", "2026-05-01T25:00Z", "2026-05-01T12:00+0200", "2026-05-01T12:00:00:00Z"] {
            assert!(sealed_deadline(Some(other)).is_err(), "{other}");
        }
    }

    #[test]
    fn states() {
        assert_eq!(state(true, Some("a")), "opened");
        assert_eq!(state(false, Some("a")), "awaiting_second");
        assert_eq!(state(false, Some("")), "sealed");
    }
}
