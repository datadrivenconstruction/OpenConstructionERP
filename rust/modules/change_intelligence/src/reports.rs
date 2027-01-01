//! The committed impact of the agreed changes, the correspondence threads that wait for a reply and
//! the intake profiles.

use std::collections::{BTreeMap, BTreeSet, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    json::truthy,
    num::Num,
    stored::{Stored, failed},
    text::{day, py_strip},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

#[derive(FromRow)]
struct Agreed {
    id: String,
    status: String,
    cost: Option<String>,
    days: Option<i32>,
    currency: String,
    metadata: Option<Stored<Value>>,
}

#[derive(Serialize)]
struct KindImpact {
    kind: &'static str,
    count: usize,
    total_cost: Num,
    total_days: i64,
}

#[derive(Serialize)]
struct CurrencyImpact {
    currency: String,
    total_cost: Num,
    count: usize,
}

#[derive(Serialize)]
struct Impact<'a> {
    project_id: &'a str,
    approved_count: usize,
    total_schedule_delta_days: i64,
    primary_currency: &'a str,
    primary_currency_cost: Num,
    by_kind: Vec<KindImpact>,
    by_currency: &'a [CurrencyImpact],
}

fn among(row: &Agreed, statuses: &[&str]) -> bool {
    statuses.contains(&py_strip(&row.status).to_lowercase().as_str())
}

pub(crate) async fn impact(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let orders: Vec<Agreed> = sqlx::query_as(
        "SELECT id::text AS id, COALESCE(status, '') AS status, final_cost_impact::text AS cost, \
                final_schedule_days AS days, COALESCE(currency, '') AS currency, NULL::text AS metadata \
           FROM oe_variations_order WHERE project_id = $1",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let changes: Vec<Agreed> = sqlx::query_as(
        "SELECT id::text AS id, COALESCE(status, '') AS status, cost_impact::text AS cost, \
                schedule_impact_days AS days, COALESCE(currency, '') AS currency, metadata::text AS metadata \
           FROM oe_changeorders_order WHERE project_id = $1",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let orders: Vec<Agreed> =
        orders.into_iter().filter(|row| among(row, &["issued", "in_progress", "completed"])).collect();
    let counted: HashSet<&str> = orders.iter().map(|row| row.id.as_str()).collect();
    let mirrors = |row: &Agreed| {
        let held = row.metadata.as_ref().and_then(|m| m.0.get("variation_order_id"));
        held.and_then(Value::as_str).is_some_and(|order| counted.contains(order))
    };
    let changes = changes.iter().filter(|row| among(row, &["approved", "executed"]) && !mirrors(row));
    let both = changes.map(|row| ("change_order", row)).chain(orders.iter().map(|row| ("variation_order", row)));

    let mut kinds: BTreeMap<&'static str, (usize, Num, i64)> = BTreeMap::new();
    let mut currencies: BTreeMap<&str, (Num, usize)> = BTreeMap::new();
    for (kind, row) in both {
        let cost = match row.cost.as_deref() {
            Some(written) => Num::read(written)?.ok_or(Stop::Forward("a cost that is no number"))?,
            None => Num::ZERO,
        };
        let days = i64::from(row.days.unwrap_or(0));
        let held = kinds.entry(kind).or_insert((0, Num::ZERO, 0));
        *held = (held.0 + 1, held.1.plus(cost)?, held.2 + days);
        let held = currencies.entry(&row.currency).or_insert((Num::ZERO, 0));
        *held = (held.0.plus(cost)?, held.1 + 1);
    }
    let by_currency: Vec<CurrencyImpact> = currencies
        .into_iter()
        .map(|(currency, (total_cost, count))| CurrencyImpact { currency: currency.to_owned(), total_cost, count })
        .collect();
    // The largest amount either way; the first code wins a tie.
    let mut primary: Option<&CurrencyImpact> = None;
    for held in &by_currency {
        let larger = match primary {
            Some(best) => held.total_cost.abs().compare(best.total_cost.abs())?.is_gt(),
            None => true,
        };
        if larger {
            primary = Some(held);
        }
    }
    let by_kind: Vec<KindImpact> = kinds
        .into_iter()
        .map(|(kind, (count, total_cost, total_days))| KindImpact { kind, count, total_cost, total_days })
        .collect();
    Reply::json(&Impact {
        project_id: project,
        approved_count: by_kind.iter().map(|k| k.count).sum(),
        total_schedule_delta_days: by_kind.iter().map(|k| k.total_days).sum(),
        primary_currency: primary.map_or("", |held| held.currency.as_str()),
        primary_currency_cost: primary.map_or(Num::ZERO, |held| held.total_cost),
        by_kind,
        by_currency: &by_currency,
    })
}

#[derive(FromRow)]
struct Letter {
    subject: String,
    direction: String,
    sender: String,
    sent_at: Option<String>,
    rfi: String,
    metadata: Option<Stored<Value>>,
}

/// The instant `parse_dt` reads, in microseconds. A text in another of the forms `fromisoformat`
/// takes, or one it may refuse, is Python's.
pub(crate) fn instant(written: &str) -> Result<i128, Stop> {
    const ODD: Stop = Stop::Forward("a date of a letter in another form");
    let text = py_strip(written);
    if !text.is_ascii() || text.len() < 10 {
        return Err(ODD);
    }
    let (date, rest) = text.split_at(10);
    let date = day(date).ok_or(ODD)?;
    let midnight = i128::from(date.to_julian_day()) * 86_400_000_000;
    if rest.is_empty() {
        return Ok(midnight);
    }
    let two = |at: &str, below: i128| {
        let digits = at.len() == 2 && at.bytes().all(|b| b.is_ascii_digit());
        at.parse::<i128>().ok().filter(|n| digits && *n < below).ok_or(ODD)
    };
    let rest = rest.strip_prefix(['T', ' ']).ok_or(ODD)?;
    let (rest, offset) = match rest.strip_suffix('Z') {
        Some(rest) => (rest, 0),
        None => match rest.find(['+', '-']) {
            Some(at) => {
                let (clock, zone) = rest.split_at(at);
                let (hours, minutes) = zone[1..].split_once(':').ok_or(ODD)?;
                let away = two(hours, 24)? * 60 + two(minutes, 60)?;
                (clock, if zone.starts_with('-') { -away } else { away })
            }
            None => (rest, 0),
        },
    };
    let (clock, fraction) = rest.split_once('.').unwrap_or((rest, ""));
    let parts: Vec<&str> = clock.split(':').collect();
    let seconds = match parts.as_slice() {
        [hour, minute] if fraction.is_empty() => two(hour, 24)? * 3600 + two(minute, 60)? * 60,
        [hour, minute, second] => two(hour, 24)? * 3600 + two(minute, 60)? * 60 + two(second, 60)?,
        _ => return Err(ODD),
    };
    let micros = match fraction.len() {
        0 => 0,
        3 | 6 if fraction.bytes().all(|b| b.is_ascii_digit()) => {
            format!("{fraction:0<6}").parse::<i128>().map_err(|_| ODD)?
        }
        _ => return Err(ODD),
    };
    Ok(midnight + (seconds - offset * 60) * 1_000_000 + micros)
}

/// `normalize_subject`: without the reply and forward marks, one blank between words, small letters.
fn subject(written: &str) -> String {
    let mut text = written;
    'marks: loop {
        let start = text.trim_start();
        for mark in ["re", "fw", "fwd"] {
            let named = start.get(..mark.len()).is_some_and(|head| head.eq_ignore_ascii_case(mark));
            if let Some(rest) = start.get(mark.len()..).filter(|_| named)
                && let Some(rest) = rest.trim_start().strip_prefix(':')
            {
                text = rest.trim_start();
                continue 'marks;
            }
        }
        break;
    }
    text.split_whitespace().collect::<Vec<_>>().join(" ").to_lowercase()
}

#[derive(Serialize)]
struct Thread {
    thread_key: String,
    subject: String,
    message_count: usize,
    participants: BTreeSet<String>,
    first_at: Option<String>,
    last_at: Option<String>,
    last_direction: &'static str,
    last_sender: String,
    awaiting: &'static str,
    is_open: bool,
    #[serde(skip)]
    last: Option<i128>,
}

#[derive(Serialize)]
struct Digest<'a> {
    project_id: &'a str,
    generated_at: String,
    thread_count: usize,
    open_count: usize,
    awaiting_us_count: usize,
    threads: Vec<Thread>,
}

fn thread(key: String, letters: Vec<(Letter, Option<i128>)>) -> Result<Thread, Stop> {
    let count = letters.len();
    let participants = letters.iter().map(|(letter, _)| letter.sender.clone()).collect();
    let mut ordered = letters;
    // Undated letters last; equals keep the order they came in.
    ordered.sort_by_key(|(_, at)| (at.is_none(), *at));
    let dated: Vec<&(Letter, Option<i128>)> = ordered.iter().filter(|(_, at)| at.is_some()).collect();
    let headline = dated.first().copied().or_else(|| ordered.first()).map(|(letter, _)| letter.subject.clone());
    let first_at = dated.first().and_then(|(letter, _)| letter.sent_at.clone());
    let last_at = dated.last().and_then(|(letter, _)| letter.sent_at.clone());
    let last = dated.last().and_then(|(_, at)| *at);
    let Some((latest, _)) = ordered.last() else { return Err(Stop::Forward("a thread without letters")) };
    let replies = match latest.metadata.as_ref().map(|m| &m.0) {
        None | Some(Value::Null) => true,
        Some(Value::Object(held)) => held.get("requires_reply").is_none_or(truthy),
        Some(_) => return Err(Stop::Forward("metadata that is no object")),
    };
    let inbound = py_strip(&latest.direction).to_lowercase().starts_with("in");
    let awaiting = match (replies, inbound) {
        (false, _) => "none",
        (true, true) => "us",
        (true, false) => "them",
    };
    Ok(Thread {
        thread_key: key,
        subject: headline.unwrap_or_default(),
        message_count: count,
        participants,
        first_at,
        last_at,
        last_direction: if inbound { "inbound" } else { "outbound" },
        last_sender: latest.sender.clone(),
        awaiting,
        is_open: replies,
        last,
    })
}

pub(crate) async fn digest(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let letters: Vec<Letter> = sqlx::query_as(
        "SELECT COALESCE(subject, '') AS subject, COALESCE(direction, '') AS direction, \
                COALESCE(from_contact_id::text, '') AS sender, \
                COALESCE(NULLIF(date_sent::text, ''), date_received::text) AS sent_at, \
                COALESCE(linked_rfi_id::text, '') AS rfi, metadata::text AS metadata \
           FROM oe_correspondence_correspondence WHERE project_id = $1",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    // Threads in the order their first letter came in.
    type Sent = (Letter, Option<i128>);
    let mut grouped: Vec<(String, Vec<Sent>)> = Vec::new();
    for letter in letters {
        let at = match letter.sent_at.as_deref() {
            Some(written) if !py_strip(written).is_empty() => Some(instant(written)?),
            _ => None,
        };
        let key = if letter.rfi.is_empty() { subject(&letter.subject) } else { letter.rfi.clone() };
        match grouped.iter_mut().find(|(held, _)| *held == key) {
            Some((_, group)) => group.push((letter, at)),
            None => grouped.push((key, vec![(letter, at)])),
        }
    }
    let mut threads = grouped.into_iter().map(|(key, group)| thread(key, group)).collect::<Result<Vec<_>, Stop>>()?;
    // Open ones first, then the latest first with the undated last, then by key.
    threads.sort_by(|a, b| {
        (!a.is_open, a.last.is_none(), b.last, &a.thread_key).cmp(&(
            !b.is_open,
            b.last.is_none(),
            a.last,
            &b.thread_key,
        ))
    });
    let generated_at: String = sqlx::query_scalar(
        "SELECT replace(to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD\"T\"HH24:MI:SS.US'), '.000000', '') || '+00:00'",
    )
    .fetch_one(&ctx.pool)
    .await?;
    Reply::json(&Digest {
        project_id: project,
        generated_at,
        thread_count: threads.len(),
        open_count: threads.iter().filter(|t| t.is_open).count(),
        awaiting_us_count: threads.iter().filter(|t| t.awaiting == "us").count(),
        threads,
    })
}

/// The built-in presets of `intake_normalizer.py`: name, required fields and the sizes of the maps.
const PROFILES: [(&str, &[&str], usize, usize, usize); 2] = [
    ("generic_spreadsheet", &["title", "cost_impact"], 28, 3, 0),
    ("generic_email_form", &["title", "description", "cost_impact"], 22, 4, 0),
];
const CANONICAL: [&str; 7] =
    ["title", "description", "cost_impact", "currency", "schedule_impact_days", "requested_by", "source_ref"];

pub(crate) async fn profiles(ctx: Ctx, _: Principal) -> Outcome {
    let profiles: Vec<Value> = PROFILES
        .iter()
        .map(|(name, required, aliases, units, values)| {
            json!({
                "profile_name": name,
                "required_fields": required,
                "canonical_fields": CANONICAL,
                "field_alias_count": aliases,
                "unit_synonym_count": units,
                "value_synonym_count": values,
            })
        })
        .collect();
    Reply::json(&json!({"project_id": ctx.project()?, "profiles": profiles}))
}
