//! The company's offer defaults. The payment schedules themselves are changed through Python.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{text, whole},
    stored::failed,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;
use time::{Duration, OffsetDateTime};

const PRESENTATIONS: [&str; 3] = ["spread", "lines", "section"];

pub fn declare(module: Module) -> Module {
    module.write_body(
        "update_settings",
        Method::PATCH,
        "/api/v1/offers/settings",
        Access::Permission("boq.update"),
        State::On,
        update_settings,
    )
}

struct Sent {
    pattern: Option<String>,
    validity: Option<Option<i64>>,
    payment: Option<Option<i64>>,
    presentation: Option<String>,
    schedule: Option<String>,
}

/// A column that takes no null. Python answers a null there in its own way.
fn filled(fields: &Fields, name: &'static str, least: usize, most: usize) -> Result<Option<String>, Stop> {
    match fields.get(name, text(least, most))?.sent() {
        Some(None) => Err(Stop::Forward("a null for a setting that takes none")),
        sent => Ok(sent.flatten()),
    }
}

impl Input for Sent {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("schedule_templates", |_: &Value| Some(()))?.sent().flatten().is_some() {
            return Err(Stop::Forward("payment schedules are read and written out by Python"));
        }
        let pattern = filled(fields, "number_pattern", 3, 60)?;
        if pattern.as_ref().is_some_and(|pattern| !pattern.contains("{seq")) {
            return Err(Stop::Forward("Python words the refusal of a pattern without a sequence"));
        }
        let presentation = filled(fields, "markup_presentation", 0, usize::MAX)?;
        if presentation.as_ref().is_some_and(|chosen| !PRESENTATIONS.contains(&chosen.as_str())) {
            return Err(Stop::Forward("Python words the refusal of an unknown presentation"));
        }
        Ok(Self {
            pattern,
            validity: fields.get("validity_days", whole(1, 3650))?.sent(),
            payment: fields.get("payment_days", whole(0, 365))?.sent(),
            presentation,
            schedule: filled(fields, "default_schedule", 0, 40)?,
        })
    }
}

#[derive(FromRow)]
struct Stored {
    id: String,
    number_pattern: String,
    validity_days: Option<i64>,
    payment_days: Option<i64>,
    markup_presentation: String,
    schedule_templates: Option<String>,
    default_schedule: String,
}

#[derive(Serialize)]
struct Answer {
    number_pattern: String,
    validity_days: Option<i64>,
    payment_days: Option<i64>,
    markup_presentation: String,
    schedule_templates: Value,
    default_schedule: String,
    next_number: String,
}

const SETTINGS: &str = "SELECT id::text AS id, number_pattern, validity_days::bigint AS validity_days, \
                        payment_days::bigint AS payment_days, markup_presentation, \
                        schedule_templates::text AS schedule_templates, default_schedule \
                        FROM oe_offers_settings WHERE key = 'default' FOR UPDATE";

/// Where `{seq}` or `{seq:3}` stands in a pattern, with its width.
fn sequence(text: &str) -> Option<(usize, usize, usize)> {
    let mut from = 0;
    while let Some(at) = text[from..].find("{seq") {
        let start = from + at;
        let rest = &text[start + 4..];
        if rest.starts_with('}') {
            return Some((start, start + 5, 1));
        }
        if let Some((width, _)) = rest.strip_prefix(':').and_then(|rest| rest.split_once('}'))
            && !width.is_empty()
            && width.bytes().all(|b| b.is_ascii_digit())
        {
            // A width nobody means is left at a size the caller refuses.
            return Some((start, start + 6 + width.len(), width.parse().unwrap_or(usize::MAX)));
        }
        from = start + 4;
    }
    None
}

/// The literal pieces around the sequences of a pattern, and the width of the first sequence.
fn pieces(text: &str) -> (Vec<&str>, Vec<usize>) {
    let (mut literals, mut widths, mut rest) = (Vec::new(), Vec::new(), text);
    while let Some((start, end, width)) = sequence(rest) {
        literals.push(&rest[..start]);
        widths.push(width);
        rest = &rest[end..];
    }
    literals.push(rest);
    (literals, widths)
}

/// `render_number(pattern, year, next_sequence(pattern, year, numbers))`
fn next_number(pattern: &str, year: i32, numbers: &[String]) -> Result<String, Stop> {
    const ODD: Stop = Stop::Forward("a number Python reads in its own way");
    let dated = pattern.replace("{YYYY}", &format!("{year:04}")).replace("{YY}", &format!("{:02}", year % 100));
    let (literals, widths) = pieces(&dated);
    if widths.len() > 1 || widths.iter().any(|width| *width > 60) {
        return Err(Stop::Forward("a pattern with several or very wide sequences"));
    }
    let mut best: u64 = 0;
    if let [head, tail] = literals[..] {
        for number in numbers {
            if !number.is_ascii() && number.chars().any(|c| !c.is_ascii() && c.is_numeric()) {
                return Err(ODD);
            }
            // Python's `$` also matches before a last line break.
            let number = number.strip_suffix('\n').unwrap_or(number);
            let Some(digits) = number.strip_prefix(head).and_then(|rest| rest.strip_suffix(tail)) else { continue };
            if !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit()) {
                best = best.max(digits.parse().map_err(|_| ODD)?);
            }
        }
    }
    let next = best.checked_add(1).ok_or(ODD)?;
    Ok(match widths.first() {
        Some(width) => format!("{}{next:0width$}{}", literals[0], literals[1], width = *width),
        None => dated,
    })
}

/// The year a pattern is filled with, by the server's own date. A pattern without one takes any; while the
/// year is not the same in every time zone, Python's clock decides.
fn year(pattern: &str, now: OffsetDateTime) -> Result<i32, Stop> {
    let (first, last) = ((now - Duration::hours(12)).year(), (now + Duration::hours(14)).year());
    if first != last && (pattern.contains("{YYYY}") || pattern.contains("{YY}")) {
        return Err(Stop::Forward("the year turns by the server's clock"));
    }
    Ok(first)
}

async fn update_settings(_: Ctx, _: Principal, sent: Sent, mut change: Change) -> Result<Written, Stop> {
    let row: Option<Stored> = sqlx::query_as(SETTINGS).fetch_optional(change.db()).await.map_err(failed)?;
    let old = row.ok_or(Stop::Forward("Python creates the company settings on first use"))?;
    let templates: Value = match old.schedule_templates.as_deref() {
        Some(stored) => serde_json::from_str(stored).map_err(|_| Stop::Forward("unreadable payment schedules"))?,
        None => return Err(Stop::Forward("no payment schedules stored")),
    };
    let named =
        |name: &str| templates.as_array().is_some_and(|list| list.iter().any(|t| t.get("name") == Some(&json!(name))));
    let schedule = match sent.schedule {
        Some(name) if !name.is_empty() && !named(&name) => {
            return Err(Stop::Forward("Python words the refusal of a schedule in the caller's language"));
        }
        Some(name) => name,
        // A default that names no schedule any more is cleared.
        None if !named(&old.default_schedule) => String::new(),
        None => old.default_schedule.clone(),
    };

    let answer = Answer {
        number_pattern: sent.pattern.unwrap_or_else(|| old.number_pattern.clone()),
        validity_days: sent.validity.unwrap_or(old.validity_days),
        payment_days: sent.payment.unwrap_or(old.payment_days),
        markup_presentation: sent.presentation.unwrap_or_else(|| old.markup_presentation.clone()),
        schedule_templates: templates,
        default_schedule: schedule,
        next_number: String::new(),
    };
    let mut update = Update::new("oe_offers_settings");
    update.set("number_pattern", &old.number_pattern, answer.number_pattern.clone());
    update.set("validity_days", &old.validity_days, answer.validity_days);
    update.set("payment_days", &old.payment_days, answer.payment_days);
    update.set("markup_presentation", &old.markup_presentation, answer.markup_presentation.clone());
    update.set("default_schedule", &old.default_schedule, answer.default_schedule.clone());
    update.run(&old.id, change.db()).await?;

    let numbers: Vec<String> = sqlx::query_scalar("SELECT DISTINCT number FROM oe_offers_offer")
        .fetch_all(change.db())
        .await
        .map_err(failed)?;
    let year = year(&answer.number_pattern, OffsetDateTime::now_utc())?;
    let next_number = next_number(&answer.number_pattern, year, &numbers)?;
    let reply = Reply::json(&Answer { next_number, ..answer })?;
    let history = History::Silent("Python writes no history for this change");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_next_number_follows_the_highest_of_the_year() {
        let taken: Vec<String> = ["OF-2026-007", "OF-2025-040", "X-9"].map(str::to_owned).to_vec();
        let next = |pattern| next_number(pattern, 2026, &taken).unwrap();
        assert_eq!(next("OF-{YYYY}-{seq:3}"), "OF-2026-008");
        assert_eq!(next("A{YY}/{seq}"), "A26/1");
        assert_eq!(next("{seqx}"), "{seqx}");
    }

    #[test]
    fn only_a_pattern_with_a_year_waits_for_the_new_one() {
        // 31.12.2026 16:00 and 30.12.2026 16:00 in UTC.
        let eve = OffsetDateTime::from_unix_timestamp(1_798_732_800).unwrap();
        assert!(year("OF-{YYYY}-{seq}", eve).is_err() && year("A{YY}/{seq}", eve).is_err());
        assert!(year("A-{seq:3}", eve).is_ok());
        assert!(year("OF-{YYYY}-{seq}", eve - Duration::days(1)).is_ok_and(|year| year == 2026));
    }
}
