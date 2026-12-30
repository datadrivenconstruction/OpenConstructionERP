//! The rules of a jurisdiction on a day, and which of them the company has confirmed.

use std::collections::{BTreeMap, HashMap};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    stored::{Id, Record, failed},
    text::day,
};
use serde::Deserialize;
use serde_json::{Value, json};
use sqlx::FromRow;
use time::{Date, OffsetDateTime};

use crate::NAMED;

#[derive(Deserialize)]
struct Item {
    path: String,
    attrs: Record,
    value_hash: String,
    value: Record,
}

#[derive(Deserialize)]
struct Profile {
    parent: Option<String>,
    legacy_codes: Vec<String>,
    values: Vec<Item>,
}

/// `profile_service.exported_profiles`.
type Profiles = BTreeMap<String, Profile>;

/// The code itself, or the profile that took over a code of the first catalogues.
fn current<'a>(profiles: &'a Profiles, code: &str) -> Option<&'a str> {
    let itself = profiles.get_key_value(code).map(|(code, _)| code);
    let took_over = || profiles.iter().find(|(_, profile)| profile.legacy_codes.iter().any(|old| old == code));
    itself.or_else(|| took_over().map(|(code, _)| code)).map(String::as_str)
}

const ODD: Stop = Stop::Forward("profiles that do not lead to a root");

/// From the root down to `code`.
fn chain<'a>(profiles: &'a Profiles, code: &'a str) -> Result<Vec<&'a str>, Stop> {
    let mut out = vec![code];
    let mut at = profiles.get(code).ok_or(ODD)?;
    while let Some(parent) = &at.parent {
        if out.contains(&parent.as_str()) {
            return Err(ODD);
        }
        out.push(parent);
        at = profiles.get(parent).ok_or(ODD)?;
    }
    out.reverse();
    Ok(out)
}

impl Item {
    fn limit(&self, name: &str) -> Result<Option<Date>, Stop> {
        match self.value.get(name) {
            None | Some(Value::Null) => Ok(None),
            Some(limit) => limit.as_str().and_then(day).map(Some).ok_or(Stop::Forward("a limit that is no day")),
        }
    }
}

/// `_pick`: the entry in force that began last, or else the one that ended last, which is stale.
fn pick<'a>(items: &[&'a Item], on: Date) -> Result<Option<(&'a Item, bool)>, Stop> {
    let mut found: Option<(&Item, bool, Option<Date>)> = None;
    for item in items {
        let (from, to) = (item.limit("effective_from")?, item.limit("effective_to")?);
        let in_force = from.is_none_or(|from| from <= on) && to.is_none_or(|to| on <= to);
        if !in_force && to.is_none_or(|to| to >= on) {
            continue;
        }
        let (stale, rank) = if in_force { (false, from) } else { (true, to) };
        let better = found.is_none_or(|(_, was_stale, best)| (!stale, rank) > (!was_stale, best));
        if better {
            found = Some((item, stale, rank));
        }
    }
    Ok(found.map(|(item, stale, _)| (item, stale)))
}

#[derive(FromRow)]
struct Confirmation {
    path: String,
    value_hash: String,
    id: Id,
    confirmed_by: Option<Id>,
    confirmed_at: String,
    source_checked: String,
    note: String,
}

const CONFIRMED: &str = "\
    SELECT path, value_hash, id, confirmed_by, source_checked, note, \
           replace(to_char(confirmed_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
                   '.000000+', '+') AS confirmed_at \
      FROM oe_procurement_concept_profile_confirmation WHERE tenant_id = $1 AND jurisdiction = ANY($2)";

pub(crate) async fn values(ctx: Ctx, user: Principal) -> Outcome {
    let asked = ctx.word("code")?;
    let on = ask::day(&ctx, "day")?.unwrap_or_else(|| OffsetDateTime::now_utc().date());
    let profiles = ctx.registry::<Profiles>("tables/procurement_profiles.json")?;
    let code = current(&profiles, asked).ok_or_else(|| NAMED.not_found(&ctx, "profile_not_found"))?;
    let chain = chain(&profiles, code)?;

    let rows: Vec<Confirmation> =
        sqlx::query_as(CONFIRMED).bind(&user.id).bind(&chain).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut confirmed: HashMap<(&str, &str), &Confirmation> = HashMap::new();
    for row in &rows {
        if confirmed.insert((&row.path, &row.value_hash), row).is_some() {
            return Err(Stop::Forward("one value confirmed for two jurisdictions"));
        }
    }

    let mut resolved: BTreeMap<&str, (&str, &Item, bool)> = BTreeMap::new();
    for level in &chain {
        let mut by_path: BTreeMap<&str, Vec<&Item>> = BTreeMap::new();
        for item in &profiles[*level].values {
            by_path.entry(&item.path).or_default().push(item);
        }
        for (path, items) in by_path {
            if let Some((item, stale)) = pick(&items, on)? {
                resolved.insert(path, (*level, item, stale));
            }
        }
    }
    let line = |(path, (origin, item, stale)): (&str, (&str, &Item, bool))| {
        let row = confirmed.get(&(path, item.value_hash.as_str()));
        let status = match row {
            _ if stale => "stale",
            Some(_) => "confirmed",
            None => "unconfirmed",
        };
        let mut out = Record::new();
        for (name, value) in [
            ("path", json!(path)),
            ("origin", json!(origin)),
            ("status", json!(status)),
            ("value_hash", json!(item.value_hash)),
            ("attrs", json!(item.attrs)),
        ] {
            out.insert(name.to_owned(), value);
        }
        out.extend(item.value.clone());
        let confirmation = row.map(|row| {
            json!({
                "id": row.id,
                "confirmed_by": row.confirmed_by,
                "confirmed_at": row.confirmed_at,
                "source_checked": row.source_checked,
                "note": row.note,
            })
        });
        out.insert("confirmation".to_owned(), json!(confirmation));
        out
    };
    let allowed = ctx.holds(&user, "procurement_concept.profiles.confirm")?;
    let reason = (!allowed).then_some("permission_denied");
    Reply::json(&json!({
        "jurisdiction": code,
        "chain": chain,
        "day": on.to_string(),
        "profiles": profiles.keys().collect::<Vec<_>>(),
        "values": resolved.into_iter().map(line).collect::<Vec<_>>(),
        "can": {"confirm": {"allowed": allowed, "reason": reason}},
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn item(hash: &str, from: Value, to: Value) -> Item {
        let value = json!({"effective_from": from, "effective_to": to});
        serde_json::from_value(json!({"path": "p", "attrs": {}, "value_hash": hash, "value": value})).unwrap()
    }

    fn picked(items: &[Item], on: &str) -> Option<(String, bool)> {
        let items: Vec<&Item> = items.iter().collect();
        let found = pick(&items, day(on).unwrap()).ok().unwrap();
        found.map(|(item, stale)| (item.value_hash.clone(), stale))
    }

    #[test]
    fn the_entry_of_a_day() {
        let items = [
            item("old", json!("2022-01-01"), json!("2023-12-31")),
            item("now", json!("2024-01-01"), json!("2025-12-31")),
            item("same", json!("2024-01-01"), json!("2025-12-31")),
        ];
        assert_eq!(picked(&items, "2024-06-01"), Some(("now".to_owned(), false)));
        assert_eq!(picked(&items, "2025-12-31"), Some(("now".to_owned(), false)));
        assert_eq!(picked(&items, "2026-01-01"), Some(("now".to_owned(), true)));
        assert_eq!(picked(&items, "2021-01-01"), None);
        let open = [item("open", Value::Null, Value::Null), item("later", json!("2024-01-01"), Value::Null)];
        assert_eq!(picked(&open, "2023-01-01"), Some(("open".to_owned(), false)));
        assert_eq!(picked(&open, "2024-01-01"), Some(("later".to_owned(), false)));
    }

    #[test]
    fn from_the_root_down() {
        let one = |parent: Value, old: Value| json!({"parent": parent, "legacy_codes": old, "values": []});
        let profiles: Profiles = serde_json::from_value(json!({
            "EU": one(Value::Null, json!(["eu"])),
            "DE": one(json!("EU"), json!([])),
            "DE-BY": one(json!("DE"), json!([])),
            "XX": one(json!("YY"), json!([])),
        }))
        .unwrap();
        assert_eq!(chain(&profiles, "DE-BY").ok().unwrap(), ["EU", "DE", "DE-BY"]);
        assert!(chain(&profiles, "XX").is_err());
        assert_eq!(current(&profiles, "eu"), Some("EU"));
        assert_eq!(current(&profiles, "de"), None);
    }
}
