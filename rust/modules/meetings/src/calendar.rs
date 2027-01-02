//! One meeting as an iCalendar file, as `ics.py` writes it.

use http::{StatusCode, header};
use oe_core::{
    Ctx, Download, Principal, Refusal, Rule, Stop, files, projects,
    stored::{Record, read},
};
use serde_json::Value;

const ODD: Stop = Stop::Forward("a meeting whose calendar entry Python reads its own way");
const ONE: &str = "\
    SELECT project_id, meeting_number, title, meeting_date, location, chairperson_id, status, \
           COALESCE(attendees::text, 'null') AS attendees, COALESCE(agenda_items::text, 'null') AS agenda_items, \
           minutes, recurrence_rule, COALESCE(metadata::text, 'null') AS metadata, \
           to_char(now() AT TIME ZONE 'utc', 'YYYYMMDD\"T\"HH24MISS\"Z\"') AS stamp \
      FROM oe_meetings_meeting WHERE id = $1";

#[derive(sqlx::FromRow)]
struct Row {
    project_id: String,
    meeting_number: String,
    title: String,
    meeting_date: String,
    location: Option<String>,
    chairperson_id: Option<String>,
    status: String,
    attendees: String,
    agenda_items: String,
    minutes: Option<String>,
    recurrence_rule: Option<String>,
    metadata: String,
    stamp: String,
}

/// `str(value or "")` of a value of a stored document.
fn said(value: Option<&Value>) -> Result<String, Stop> {
    match value {
        None | Some(Value::Null | Value::Bool(false)) => Ok(String::new()),
        Some(Value::String(text)) => Ok(text.clone()),
        Some(Value::Number(number)) => match number.as_i64() {
            Some(0) => Ok(String::new()),
            Some(whole) => Ok(whole.to_string()),
            None => Err(ODD),
        },
        Some(_) => Err(ODD),
    }
}

fn trimmed(entry: &Record, keys: &[&str]) -> Result<String, Stop> {
    for key in keys {
        let text = said(entry.get(*key))?;
        if !text.is_empty() {
            return Ok(text.trim().to_owned());
        }
    }
    Ok(String::new())
}

fn escape(text: &str) -> String {
    let text = text.replace('\\', "\\\\").replace(';', "\\;").replace(',', "\\,");
    text.replace("\r\n", "\\n").replace(['\r', '\n'], "\\n")
}

fn parameter(text: &str) -> String {
    let text = text.replace(['\r', '\n'], " ");
    if text.contains([':', ';', ',', '"']) { format!("\"{}\"", text.replace('"', "'")) } else { text }
}

/// At most 75 octets a line; what follows starts with a space.
fn fold(line: &str, out: &mut String) {
    let (mut used, mut most) = (0, 75);
    for letter in line.chars() {
        if used + letter.len_utf8() > most {
            out.push_str("\r\n ");
            (used, most) = (0, 74);
        }
        used += letter.len_utf8();
        out.push(letter);
    }
    out.push_str("\r\n");
}

fn number(text: &str) -> Option<u32> {
    if text.is_empty() || !text.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    text.parse().ok()
}

/// Seconds of the day of `H:MM` or `HH:MM:SS`.
fn clock(text: &str) -> Option<u32> {
    let parts: Vec<&str> = text.trim().split(':').collect();
    if !(2..=3).contains(&parts.len()) || !(1..=2).contains(&parts[0].len()) {
        return None;
    }
    if parts[1..].iter().any(|part| part.len() != 2) {
        return None;
    }
    let hour = number(parts[0])?;
    let minute = number(parts[1])?;
    let second = match parts.get(2) {
        Some(part) => number(part)?,
        None => 0,
    };
    (hour <= 23 && minute <= 59 && second <= 59).then_some(hour * 3600 + minute * 60 + second)
}

fn days_in(year: u32, month: u32) -> u32 {
    match month {
        2 if year.is_multiple_of(4) && (!year.is_multiple_of(100) || year.is_multiple_of(400)) => 29,
        2 => 28,
        4 | 6 | 9 | 11 => 30,
        _ => 31,
    }
}

/// A plain `YYYY-MM-DD` that exists.
pub(crate) fn day(text: &str) -> Option<(u32, u32, u32)> {
    let b = text.as_bytes();
    if b.len() != 10 || b[4] != b'-' || b[7] != b'-' {
        return None;
    }
    let (year, month, day) = (number(&text[..4])?, number(&text[5..7])?, number(&text[8..])?);
    (year > 0 && (1..=12).contains(&month) && (1..=days_in(year, month)).contains(&day)).then_some((year, month, day))
}

/// `YYYYMMDDTHHMMSSZ` so many seconds after the start of the day.
fn moment_after((mut year, mut month, mut day): (u32, u32, u32), seconds: u64) -> Result<String, Stop> {
    let days = seconds / 86_400;
    if days > 3660 {
        return Err(ODD);
    }
    for _ in 0..days {
        day += 1;
        if day > days_in(year, month) {
            (day, month) = (1, month + 1);
        }
        if month > 12 {
            (month, year) = (1, year + 1);
        }
    }
    if year > 9999 {
        return Err(ODD);
    }
    let rest = seconds % 86_400;
    let (hour, minute, second) = (rest / 3600, rest / 60 % 60, rest % 60);
    Ok(format!("{year:04}{month:02}{day:02}T{hour:02}{minute:02}{second:02}Z"))
}

fn until(value: &str) -> String {
    let compact = value.trim().replace(['-', ':'], "").to_uppercase();
    if compact.contains('T') {
        return if compact.ends_with('Z') { compact } else { compact + "Z" };
    }
    let digits: String = compact.chars().filter(char::is_ascii_digit).collect();
    if digits.len() >= 8 { format!("{}T235959Z", &digits[..8]) } else { value.trim().to_owned() }
}

fn rule(stored: &str) -> Option<String> {
    let mut text = stored.trim();
    if text.get(..6).is_some_and(|head| head.eq_ignore_ascii_case("RRULE:")) {
        text = text[6..].trim();
    }
    let parts: Vec<(String, &str)> = text
        .split(';')
        .filter_map(|chunk| chunk.trim().split_once('='))
        .map(|(name, raw)| (name.trim().to_uppercase(), raw.trim()))
        .collect();
    let frequency = parts.iter().find(|(name, _)| name == "FREQ")?.1.to_uppercase();
    let known = ["SECONDLY", "MINUTELY", "HOURLY", "DAILY", "WEEKLY", "MONTHLY", "YEARLY"];
    if !known.contains(&frequency.as_str()) {
        return None;
    }
    let written = parts.iter().map(|(name, raw)| {
        let raw = match name.as_str() {
            "FREQ" | "BYDAY" | "WKST" => raw.to_uppercase(),
            "UNTIL" => until(raw),
            _ => (*raw).to_owned(),
        };
        format!("{name}={raw}")
    });
    Some(written.collect::<Vec<_>>().join(";"))
}

fn mail(name: &str, address: &str) -> String {
    let mut address = address.trim();
    if address.get(..7).is_some_and(|head| head.eq_ignore_ascii_case("mailto:")) {
        address = address[7..].trim();
    }
    if !address.is_empty() {
        return format!("mailto:{address}");
    }
    let lower = name.trim().to_lowercase();
    let words: Vec<&str> =
        lower.split(|c: char| !(c.is_ascii_lowercase() || c.is_ascii_digit())).filter(|w| !w.is_empty()).collect();
    let slug = if words.is_empty() { "attendee".to_owned() } else { words.join(".") };
    format!("mailto:{slug}@openconstructionerp.invalid")
}

/// `uuid.UUID` takes the text.
fn is_uuid(text: &str) -> bool {
    let hex = text.replace("urn:", "").replace("uuid:", "");
    let hex = hex.trim_matches(['{', '}']).replace('-', "");
    hex.len() == 32 && hex.bytes().all(|b| b.is_ascii_hexdigit())
}

fn list_of(text: &str) -> Result<Vec<Value>, Stop> {
    match read::<Value>(text).ok_or(ODD)? {
        Value::Null => Ok(Vec::new()),
        Value::Array(items) => Ok(items),
        _ => Err(ODD),
    }
}

fn written(id: &str, row: &Row) -> Result<String, Stop> {
    let meta = match read::<Value>(&row.metadata).ok_or(ODD)? {
        Value::Object(meta) => meta,
        _ => Record::new(),
    };
    let date = day(&row.meeting_date).ok_or(ODD)?;
    let time = |key: &str| Ok::<_, Stop>(clock(&said(meta.get(key))?));
    let start = u64::from(time("start_time")?.unwrap_or(9 * 3600));
    let minutes = meta.get("duration_minutes").and_then(Value::as_f64).filter(|value| *value > 0.0);
    let end = match (time("end_time")?.map(u64::from), minutes) {
        (Some(end), _) if end > start => end,
        (Some(_), _) => start + 3600,
        (None, Some(minutes)) if minutes < 5_000_000.0 => {
            #[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss, reason = "positive and small")]
            let whole = minutes.trunc() as u64;
            start + whole * 60
        }
        (None, Some(_)) => return Err(ODD),
        (None, None) => start + 3600,
    };

    let mut lines: Vec<String> = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//DataDrivenConstruction//OpenConstructionERP Meetings//EN",
        "CALSCALE:GREGORIAN",
        "BEGIN:VEVENT",
    ]
    .map(str::to_owned)
    .to_vec();
    lines.push(format!("UID:{}", escape(&format!("meeting-{id}@openconstructionerp"))));
    lines.push(format!("DTSTAMP:{}", row.stamp));
    lines.push(format!("DTSTART:{}", moment_after(date, start)?));
    lines.push(format!("DTEND:{}", moment_after(date, end)?));

    let summary = row.title.trim();
    if !summary.is_empty() {
        lines.push(format!("SUMMARY:{}", escape(summary)));
    }
    let mut topics = Vec::new();
    for (at, item) in list_of(&row.agenda_items)?.iter().enumerate() {
        let Value::Object(item) = item else { continue };
        let topic = trimmed(item, &["topic", "title"])?;
        if topic.is_empty() {
            continue;
        }
        let mut number = trimmed(item, &["number"])?;
        if said(item.get("number"))?.is_empty() {
            number = (at + 1).to_string();
        }
        topics.push(format!("{number}. {topic}"));
    }
    let mut description = Vec::new();
    if !topics.is_empty() {
        description.push("Agenda:".to_owned());
        description.append(&mut topics);
    }
    let noted = row.minutes.as_deref().unwrap_or_default().trim();
    if !noted.is_empty() {
        if !description.is_empty() {
            description.push(String::new());
        }
        description.push(noted.to_owned());
    }
    if !description.is_empty() {
        lines.push(format!("DESCRIPTION:{}", escape(&description.join("\n"))));
    }
    let location = row.location.as_deref().unwrap_or_default().trim();
    if !location.is_empty() {
        lines.push(format!("LOCATION:{}", escape(location)));
    }

    let mut chair = trimmed(&meta, &["chairperson_name", "organizer_name"])?;
    let address = trimmed(&meta, &["organizer_email", "chairperson_email"])?;
    if chair.is_empty() {
        let raw = row.chairperson_id.as_deref().unwrap_or_default().trim();
        if !raw.is_empty() && !is_uuid(raw) {
            raw.clone_into(&mut chair);
        }
    }
    if !chair.is_empty() || !address.is_empty() {
        let named = if chair.is_empty() { String::new() } else { format!(";CN={}", parameter(&chair)) };
        lines.push(format!("ORGANIZER{named}:{}", mail(&chair, &address)));
    }
    for entry in list_of(&row.attendees)? {
        let Value::Object(entry) = entry else { continue };
        let mut name = trimmed(&entry, &["name"])?;
        if name.is_empty() {
            "Attendee".clone_into(&mut name);
        }
        let address = trimmed(&entry, &["email", "mail", "mailto"])?;
        lines.push(format!(
            "ATTENDEE;CN={};ROLE=REQ-PARTICIPANT;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:{}",
            parameter(&name),
            mail(&name, &address)
        ));
    }
    if let Some(rule) = row.recurrence_rule.as_deref().and_then(rule) {
        lines.push(format!("RRULE:{rule}"));
    }
    let status = match row.status.trim().to_lowercase().as_str() {
        "draft" => Some("TENTATIVE"),
        "scheduled" | "in_progress" | "completed" => Some("CONFIRMED"),
        "cancelled" => Some("CANCELLED"),
        _ => None,
    };
    if let Some(status) = status {
        lines.push(format!("STATUS:{status}"));
    }
    let sequence = match meta.get("ics_sequence") {
        Some(Value::Number(number)) => number.as_u64().unwrap_or_default(),
        _ => 0,
    };
    lines.push(format!("SEQUENCE:{sequence}"));
    lines.push("END:VEVENT".to_owned());
    lines.push("END:VCALENDAR".to_owned());
    let mut out = String::new();
    for line in &lines {
        fold(line, &mut out);
    }
    Ok(out)
}

pub async fn calendar(ctx: Ctx, user: Principal) -> Result<Download, Stop> {
    let id = ctx.id("meeting_id")?;
    let row: Option<Row> = sqlx::query_as(ONE).bind(id).fetch_optional(&ctx.pool).await?;
    let row = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Meeting not found"))?;
    projects::check(&ctx.pool, &row.project_id, &user, Rule::Shared).await?;
    let name = files::disposition(&format!("meeting_{}.ics", row.meeting_number), false);
    Download::whole(written(id, &row)?.into_bytes(), "text/calendar; charset=utf-8")
        .header(header::CONTENT_DISPOSITION, &name)
}
