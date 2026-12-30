//! What is overdue or due soon in a project, over every register that keeps deadlines.

mod sources;

use std::collections::HashMap;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop,
    ask::{one_of, text, whole},
    party,
    stored::{Id, failed},
    text::{day, guid, is_id, py_strip},
};
use serde::Serialize;
use serde_json::Value;
use time::{Date, Duration, OffsetDateTime};

use crate::sources::{BUILT, CAP, Due, Owner, SOURCES, Source, Title, query};

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("deadlines.read"), rule: Rule::Shared };
    Module::new("deadlines")
        .get("register", "/api/v1/deadlines/", of_project, State::Off, register)
        .reading(|ctx| Asked::read(ctx).map(drop))
}

struct Asked<'a> {
    status: &'a str,
    module: Option<&'a str>,
    approaching_days: i64,
    limit: usize,
}

impl<'a> Asked<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            status: one_of(ctx, "status", &["all", "overdue", "approaching"])?.unwrap_or("all"),
            module: text(ctx, "module", 0, 1000)?,
            approaching_days: whole(ctx, "approaching_days", 0, 30)?.unwrap_or(3),
            limit: whole(ctx, "limit", 1, 500)?.and_then(|limit| usize::try_from(limit).ok()).unwrap_or(200),
        })
    }
}

#[derive(sqlx::FromRow)]
struct Row {
    source: i64,
    id: Id,
    title: String,
    other_title: Option<String>,
    reference: Option<String>,
    owner: Option<String>,
    other_owner: Option<String>,
    status: String,
    due: String,
    sorted: String,
    link: Option<String>,
    lag: Option<i64>,
    claim_window: Option<String>,
}

#[derive(Serialize)]
struct Item<'a> {
    id: String,
    module: &'static str,
    entity_type: &'static str,
    entity_id: Id,
    project_id: &'a str,
    project_name: Option<&'a str>,
    title: String,
    reference: Option<String>,
    due_date: String,
    owner_user_id: Option<String>,
    owner_name: Option<String>,
    status: String,
    classification: &'static str,
    days_overdue: i64,
    severity: &'static str,
    action_url: String,
    /// Only the modules of the builder fill these two, and Python answers for them.
    source_label: (),
    remind_days: (),
}

#[derive(Serialize)]
struct Register<'a> {
    items: Vec<Item<'a>>,
    overdue_count: usize,
    approaching_count: usize,
    generated_at: String,
}

/// The name of the project, and whether a module of the builder keeps deadlines here. Such a
/// module is known by the two indexes the builder gives a table with a project.
const PROJECT: &str = "SELECT p.name, EXISTS (\
    SELECT 1 FROM pg_class made JOIN pg_index x ON x.indexrelid = made.oid JOIN pg_class t ON t.oid = x.indrelid \
    WHERE made.relname LIKE 'ix\\_oe\\_%\\_created' AND made.relname = 'ix_' || t.relname || '_created' \
    AND EXISTS (SELECT 1 FROM pg_index y JOIN pg_class o ON o.oid = y.indexrelid \
    WHERE y.indrelid = t.oid AND o.relname = 'ix_' || t.relname || '_project')) \
    FROM oe_projects_project p WHERE p.id = $1";

/// `parse_due`: the day a stored text names, nothing for one Python certainly cannot read. It
/// reads more spellings than this, so any other is left to it.
fn due_day(text: &str) -> Result<Option<Date>, Stop> {
    let text = py_strip(text);
    if text.is_empty() || text != "?" && (text.len() < 7 || !text.bytes().take(4).all(|b| b.is_ascii_digit())) {
        return Ok(None);
    }
    let digits_and_dashes = |text: &str| {
        text.bytes().enumerate().all(|(at, b)| if at == 4 || at == 7 { b == b'-' } else { b.is_ascii_digit() })
    };
    if text.len() == 10 && digits_and_dashes(text) {
        return Ok(day(text));
    }
    let found = text.split_at_checked(10).filter(|(_, clock)| is_clock(clock)).and_then(|(date, _)| day(date));
    found.map(Some).ok_or(Stop::Forward("a deadline written in another way"))
}

/// `THH:MM`, then maybe `:SS`, three or six decimals, and `Z` or `+HH:MM`.
fn is_clock(text: &str) -> bool {
    let Some(rest) = text.strip_prefix(['T', ' ']) else { return false };
    let (clock, zone) = rest.split_at(rest.find(['Z', '+', '-']).unwrap_or(rest.len()));
    let (clock, decimals) = clock.split_once('.').map_or((clock, None), |(clock, decimals)| (clock, Some(decimals)));
    let numbers = |text: &str, limits: &[u8]| {
        let parts: Vec<&str> = text.split(':').collect();
        let fits = |(part, limit): (&&str, &u8)| {
            part.len() == 2 && part.bytes().all(|b| b.is_ascii_digit()) && part.parse::<u8>().is_ok_and(|n| n < *limit)
        };
        parts.len() == limits.len() && parts.iter().zip(limits).all(fits)
    };
    let has_seconds = numbers(clock, &[24, 60, 60]);
    let decimals_fit = decimals
        .is_none_or(|text| has_seconds && [3, 6].contains(&text.len()) && text.bytes().all(|b| b.is_ascii_digit()));
    let zone_fits =
        zone.is_empty() || zone == "Z" || zone.strip_prefix(['+', '-']).is_some_and(|zone| numbers(zone, &[24, 60]));
    (has_seconds || numbers(clock, &[24, 60])) && decimals_fit && zone_fits
}

/// `claim_within_days`: seven days for anything that is no whole number from zero on.
fn window(stored: &str) -> Result<i64, Stop> {
    const USUAL: i64 = 7;
    let odd = Stop::Forward("a claim window written in another way");
    let days = match serde_json::from_str(stored) {
        Ok(Value::Number(number)) => match (number.as_i64(), number.as_f64()) {
            (Some(days), _) => days,
            // Python cuts the fraction off.
            #[allow(clippy::cast_possible_truncation)]
            (None, Some(days)) if days.abs() < 1e6 => days.trunc() as i64,
            _ => return Err(odd),
        },
        Ok(Value::String(text)) => {
            let text = py_strip(&text);
            let digits = text.strip_prefix(['+', '-']).unwrap_or(text);
            if !digits.is_empty() && digits.len() < 7 && digits.bytes().all(|b| b.is_ascii_digit()) {
                text.parse().map_err(|_| odd)?
            } else if text.chars().any(char::is_numeric) {
                return Err(odd);
            } else {
                USUAL
            }
        }
        Ok(_) => USUAL,
        Err(_) => return Err(odd),
    };
    match days {
        ..0 => Ok(USUAL),
        0..1_000_000 => Ok(days),
        _ => Err(Stop::Forward("a claim window beyond the calendar")),
    }
}

fn deadline(source: &Source, row: &Row) -> Result<Option<Date>, Stop> {
    let stored = due_day(&row.due)?;
    let (Some(stored), Some(terms)) = (stored, &row.claim_window) else { return Ok(stored) };
    debug_assert!(source.due_kind == Due::Text);
    let days = row.lag.unwrap_or_default().max(0) + window(terms)?;
    let due = stored.checked_add(Duration::days(days)).filter(|day| day.year() <= 9999);
    due.map(Some).ok_or(Stop::Forward("a deadline beyond the calendar"))
}

fn first(text: &str, characters: usize) -> &str {
    text.char_indices().nth(characters).map_or(text, |(at, _)| &text[..at])
}

fn title(source: &Source, row: &mut Row) -> String {
    let other = row.other_title.take().unwrap_or_default();
    match source.title_kind {
        Title::AsStored => std::mem::take(&mut row.title),
        Title::Cut => {
            let cut = first(py_strip(&row.title), 200);
            if cut.is_empty() { other } else { cut.to_owned() }
        }
        Title::Joined => {
            let parts: Vec<&str> =
                [&row.title, &other].into_iter().map(|part| py_strip(part)).filter(|part| !part.is_empty()).collect();
            first(&parts.join(" - "), 200).to_owned()
        }
    }
}

/// Python rewrites an id in another spelling, so a row that carries one is left to it.
fn owner(source: &Source, row: &mut Row) -> Result<Option<String>, Stop> {
    for stored in [row.owner.take(), row.other_owner.take()].into_iter().flatten() {
        let stored = guid(stored)?;
        if source.owner_kind == Owner::AsStored || is_id(&stored) {
            return Ok(Some(stored));
        }
    }
    Ok(None)
}

/// Whether the rows after the last one Python reads are certain, and how many it reads.
fn read_by_python(rows: &[Row]) -> Result<Vec<bool>, Stop> {
    let mut read = Vec::with_capacity(rows.len());
    let (mut source, mut place) = (None, 0);
    for (at, row) in rows.iter().enumerate() {
        place = if source == Some(row.source) { place + 1 } else { 1 };
        source = Some(row.source);
        if place > CAP && rows[at - 1].sorted == row.sorted {
            return Err(Stop::Forward("more deadlines of one day than Python reads"));
        }
        read.push(place <= CAP);
    }
    Ok(read)
}

/// A row as an item, unless it is over or due later than asked.
fn item<'a>(asked: &Asked, project: &'a str, today: Date, mut row: Row) -> Result<Option<Item<'a>>, Stop> {
    let source = usize::try_from(row.source).ok().and_then(|number| SOURCES.get(number));
    let source = source.ok_or(Stop::Forward("an unknown register"))?;
    let Some(due) = deadline(source, &row)? else { return Ok(None) };
    let days_overdue = (today - due).whole_days();
    if source.over.contains(&row.status.to_lowercase().as_str()) || -days_overdue > asked.approaching_days {
        return Ok(None);
    }
    let link = match &row.link {
        Some(link) if source.url.ends_with(['=', '/']) => guid(link.clone())?,
        None if source.url.ends_with(['=', '/']) => "None".to_owned(),
        _ => String::new(),
    };
    let is_overdue = days_overdue > 0;
    Ok(Some(Item {
        id: format!("{}:{}", source.module, row.id.0),
        module: source.module,
        entity_type: source.entity,
        project_id: project,
        project_name: None,
        title: title(source, &mut row),
        owner_user_id: owner(source, &mut row)?,
        owner_name: None,
        entity_id: row.id,
        reference: row.reference,
        due_date: due.to_string(),
        status: row.status,
        classification: if is_overdue { "overdue" } else { "approaching" },
        days_overdue,
        severity: if is_overdue { "critical" } else { "warning" },
        action_url: format!("{}{link}{}", source.url, source.url_end),
        source_label: (),
        remind_days: (),
    }))
}

/// `datetime.isoformat()` in UTC.
fn written(now: OffsetDateTime) -> String {
    let (day, clock) = (now.date(), now.time());
    let decimals = if clock.microsecond() == 0 { String::new() } else { format!(".{:06}", clock.microsecond()) };
    format!("{day}T{:02}:{:02}:{:02}{decimals}+00:00", clock.hour(), clock.minute(), clock.second())
}

async fn register(ctx: Ctx, _: Principal) -> Outcome {
    let (project, asked) = (ctx.project()?, Asked::read(&ctx)?);
    let found: Option<(String, bool)> =
        sqlx::query_as(PROJECT).bind(project).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let (name, has_built) = found.ok_or(Stop::Forward("no such project"))?;
    if has_built && asked.module.is_none_or(|module| module == BUILT) {
        return Err(Stop::Forward("deadlines of a module of the builder"));
    }
    let sources: Vec<(usize, &Source)> =
        SOURCES.iter().enumerate().filter(|(_, source)| asked.module.is_none_or(|key| key == source.module)).collect();
    let now = OffsetDateTime::now_utc();
    let rows: Vec<Row> = if sources.is_empty() {
        Vec::new()
    } else {
        sqlx::query_as(sqlx::AssertSqlSafe(query(&sources))).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?
    };
    let read = read_by_python(&rows)?;
    let mut items = Vec::new();
    for (row, _) in rows.into_iter().zip(read).filter(|(_, is_read)| *is_read) {
        items.extend(item(&asked, project, now.date(), row)?);
    }
    let overdue_count = items.iter().filter(|item| item.classification == "overdue").count();
    let approaching_count = items.len() - overdue_count;
    items.retain(|item| asked.status == "all" || asked.status == item.classification);
    items.sort_by(|a, b| b.days_overdue.cmp(&a.days_overdue).then_with(|| a.id.cmp(&b.id)));
    items.truncate(asked.limit);

    let owners = items.iter().filter_map(|item| item.owner_user_id.as_deref()).map(py_strip);
    let owners: Vec<String> = owners.filter(|owner| is_id(owner)).map(str::to_owned).collect();
    let names: HashMap<String, String> = party::names(&ctx.pool, owners.iter().map(String::as_str)).await?;
    for item in &mut items {
        item.project_name = Some(&name);
        let owner = py_strip(item.owner_user_id.as_deref().unwrap_or_default());
        item.owner_name = match owner {
            "" => None,
            _ if is_id(owner) => names.get(owner).cloned(),
            _ => Some(owner.to_owned()),
        };
    }
    Reply::json(&Register { items, overdue_count, approaching_count, generated_at: written(now) })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn days_of_deadlines() {
        let read = |text| due_day(text).unwrap().map(|day| day.to_string());
        for same in
            ["2026-07-10", " 2026-07-10 ", "2026-07-10T23:59", "2026-07-10 23:59:59.123Z", "2026-07-10T00:00:00+14:00"]
        {
            assert_eq!(read(same).as_deref(), Some("2026-07-10"), "{same}");
        }
        for none in ["", " ", "soon", "2026", "10.07.2026", "2026-02-30", "week 28 of the plan"] {
            assert_eq!(read(none), None, "{none}");
        }
        for unsure in ["?", "20260710", "2026-W28-5", "2026-07-10T24:00", "2026-07-10T10", "2026-07-10T10:00:00.5"] {
            assert!(due_day(unsure).is_err(), "{unsure}");
        }
    }

    #[test]
    fn windows_of_claims() {
        for (stored, days) in [
            ("null", 7),
            ("true", 7),
            ("0", 0),
            ("14", 14),
            ("-1", 7),
            ("2.9", 2),
            ("\" 10 \"", 10),
            ("\"ten\"", 7),
            ("[]", 7),
        ] {
            assert_eq!(window(stored).unwrap(), days, "{stored}");
        }
        for unsure in ["\"1_0\"", "1e30", "99999999"] {
            assert!(window(unsure).is_err(), "{unsure}");
        }
    }

    #[test]
    fn every_register_is_named_once() {
        let mut keys: Vec<&str> = SOURCES.iter().map(|source| source.module).collect();
        keys.sort_unstable();
        keys.dedup();
        assert_eq!(keys.len(), SOURCES.len());
        assert_eq!(first("äöü", 2), "äö");
    }
}
