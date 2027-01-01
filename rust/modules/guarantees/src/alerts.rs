//! The daily job, run by hand: bonds near their end are told of, those past it are extended or expire.

use oe_core::{
    Change, Ctx, Event, Events, Principal, Reply, Stop, Written, ask,
    notice::{Notice, tell_with},
    text::is_id,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::edit::{Entry, audit, history, project_to_contract, published, read, store, text_of, today};

#[derive(Serialize, Default)]
struct Counts {
    alerts: usize,
    extended: usize,
    expired: usize,
}

#[derive(FromRow)]
struct Due {
    id: String,
    /// Days to the end, below zero once it has passed.
    days: i32,
    band: Option<i32>,
    extend: bool,
    months: Option<i32>,
    owner: Option<String>,
    maker: Option<String>,
}

/// The ones in force that have an end, held until the change is done.
const DUE: &str = "SELECT g.id, g.expiry_date - $1::text::date AS days, g.last_alert_band AS band, \
     g.auto_extend AS extend, g.extension_months AS months, p.owner_id AS owner, g.created_by AS maker \
     FROM oe_guarantees_guarantee g LEFT JOIN oe_projects_project p ON p.id = g.project_id \
     WHERE g.status IN ('issued', 'extended', 'reduced') AND g.expiry_date IS NOT NULL \
     ORDER BY g.created_at, g.id FOR UPDATE OF g";

/// One term after the other, each from the day the last one ended on, as `add_months` does.
const EXTENDED: &str = "WITH RECURSIVE term(ends) AS (SELECT $1::text::date UNION ALL \
     SELECT (ends + make_interval(months => $2))::date FROM term WHERE ends < $3::text::date) \
     SELECT max(ends)::text FROM term";

fn events_of(events: Events) -> Vec<Event> {
    match events {
        Events::Send(events) => events,
        Events::Silent(_) => Vec::new(),
    }
}

/// The tightest of 60, 30 and 14 days that is reached.
fn band_of(days: i32) -> Option<i32> {
    [14, 30, 60].into_iter().find(|band| days <= *band)
}

pub(crate) async fn run(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let as_of = match ask::day(&ctx, "as_of")? {
        Some(day) => day.to_string(),
        None => today(change.db()).await?,
    };
    let due: Vec<Due> = sqlx::query_as(DUE).bind(&as_of).fetch_all(change.db()).await?;
    let mut counts = Counts::default();
    // Python tells of a message at once and of a guarantee after the commit.
    let (mut told, mut moved) = (Vec::new(), Vec::new());
    for one in due {
        if one.days >= 0 {
            let Some(band) = band_of(one.days).filter(|band| one.band != Some(*band)) else { continue };
            let mut row = read(change.db(), &one.id).await?;
            row.insert("last_alert_band".to_owned(), band.into());
            store(change.db(), &one.id, &row, &["last_alert_band"]).await?;
            let mut people: Vec<&str> = [&one.owner, &one.maker].into_iter().flatten().map(String::as_str).collect();
            people.retain(|person| !person.is_empty());
            people.dedup();
            if !people.iter().all(|person| is_id(person)) {
                return Err(Stop::Forward("a guarantee made by nobody Python can write to"));
            }
            let expiry = text_of(&row, "expiry_date");
            let words = json!({
                "reference": row.get("reference"),
                "days": one.days,
                "expiry_date": expiry,
                "bank": row.get("issuer_bank"),
            });
            let Value::Object(words) = words else { continue };
            for person in people {
                let notice = Notice {
                    kind: "warning",
                    about: ("guarantee", one.id.as_str()),
                    title: "notification.guarantee_expiry_title",
                    body: "notification.guarantee_expiry_body",
                    words: words.clone(),
                    link: Some(format!("/projects/{}/guarantees/{}", text_of(&row, "project_id"), one.id)),
                };
                told.push(
                    tell_with(change.db(), person, notice, Map::from_iter([("band".to_owned(), band.into())])).await?,
                );
            }
            let mut events =
                events_of(published("guarantees.guarantee.expiring", &one.id, &row, ("days_band", band.into())));
            if let Some(Value::Object(data)) = events.first_mut().map(|event| &mut event.data) {
                data.insert("expiry_date".to_owned(), expiry.into());
            }
            moved.append(&mut events);
            counts.alerts += 1;
            continue;
        }
        let mut row = read(change.db(), &one.id).await?;
        let from = text_of(&row, "status").to_owned();
        let entry = match one.months.filter(|months| one.extend && *months != 0) {
            Some(months) => {
                if months < 0 {
                    return Err(Stop::Forward("an extension backwards"));
                }
                let old = text_of(&row, "expiry_date").to_owned();
                let new: String =
                    sqlx::query_scalar(EXTENDED).bind(&old).bind(months).bind(&as_of).fetch_one(change.db()).await?;
                row.insert("expiry_date".to_owned(), new.clone().into());
                row.insert("status".to_owned(), "extended".into());
                row.insert("last_alert_band".to_owned(), Value::Null);
                store(change.db(), &one.id, &row, &["expiry_date", "status", "last_alert_band"]).await?;
                counts.extended += 1;
                let mut changes = Map::new();
                changes.insert("expiry_date".to_owned(), json!({"from": old, "to": new}));
                Entry {
                    action: "extended",
                    to: Some("extended"),
                    changes,
                    source: Some("auto_extension"),
                    ..Entry::default()
                }
            }
            None => {
                row.insert("status".to_owned(), "expired".into());
                store(change.db(), &one.id, &row, &["status"]).await?;
                counts.expired += 1;
                Entry { action: "status_changed", to: Some("expired"), source: Some("expiry"), ..Entry::default() }
            }
        };
        audit(change.db(), &one.id, None, Entry { from: Some(&from), ..entry }).await?;
        project_to_contract(change.db(), &one.id, &mut row).await?;
        let extra = ("from_status", from.as_str().into());
        moved.extend(events_of(published("guarantees.guarantee.status_changed", &one.id, &row, extra)));
    }
    told.append(&mut moved);
    let events = if told.is_empty() { Events::Silent("nothing is due") } else { Events::Send(told) };
    Ok(change.done(Reply::json(&counts)?, history(), events))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_tightest_band_counts() {
        for (days, band) in [(0, Some(14)), (14, Some(14)), (15, Some(30)), (31, Some(60)), (60, Some(60)), (61, None)]
        {
            assert_eq!(band_of(days), band, "{days}");
        }
    }
}
