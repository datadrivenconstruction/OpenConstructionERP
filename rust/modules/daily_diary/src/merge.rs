//! What a device has made of a day or an entry that somebody else changed while it was offline:
//! `app/core/offline_merge.py`. Python refuses what it refuses there, with the exception of an old version.

use std::collections::BTreeSet;

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Entry as HistoryEntry, Event, Events, Fields, History, Input, Module, Principal,
    Reply, State, Stop, Update, Written,
    body::{id, record, text, whole},
    json,
    stored::Record,
    version,
};
use serde::Serialize;
use serde_json::{Value, json};

use crate::{NAME, days, entries, parts::unsealed};

const MOST_LETTERS: usize = 20_000;

pub fn add(module: Module) -> Module {
    let of_record = Access::NoProject {
        permission: Some("daily_diary.update"),
        reason: "the handler checks the project of the diary",
    };
    module
        .write_body(
            "merge_diary",
            Method::POST,
            "/api/v1/daily-diary/diaries/{diary_id}/merge/",
            of_record,
            State::On,
            merge_diary,
        )
        .write_body(
            "merge_entry",
            Method::POST,
            "/api/v1/daily-diary/diary-entries/{entry_id}/merge/",
            of_record,
            State::On,
            merge_entry,
        )
}

/// `OfflineMergeRequest`
struct Asked {
    base_version: i64,
    against_version: i64,
    fields: Record,
    resolutions: Record,
    base: Option<Record>,
    device: Option<String>,
}

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let sent = fields.get("fields", record)?.or(Record::new())?;
        let resolutions = fields.get("resolutions", record)?.or(Record::new())?;
        for (field, side) in &resolutions {
            let known = match side.as_str() {
                Some("mine" | "manual") => sent.contains_key(field),
                Some("theirs") => true,
                _ => false,
            };
            if !known {
                return Err(Stop::Forward("a resolution Python refuses"));
            }
        }
        Ok(Self {
            base_version: fields.get("base_version", whole(1, i64::MAX))?.required()?,
            against_version: fields.get("against_version", whole(1, i64::MAX))?.required()?,
            fields: sent,
            resolutions,
            base: fields.get("base", record)?.optional(),
            device: fields.get("device_id", text(0, 64))?.optional(),
        })
    }
}

/// One field of the answer.
#[derive(Debug, Serialize)]
struct Merged {
    field: &'static str,
    side: String,
    old_value: Value,
    new_value: Value,
}

/// A field that may be merged: its name, whether both sides need a person to choose, and what is stored.
struct Known {
    name: &'static str,
    guarded: bool,
    value: Value,
}

impl Asked {
    /// Whether both sides changed a field that nobody but a person may put together.
    fn in_conflict(&self, known: &Known) -> bool {
        let Some(mine) = self.fields.get(known.name).filter(|_| known.guarded) else { return false };
        let theirs = &known.value;
        match &self.base {
            Some(base) => {
                let base = base.get(known.name).unwrap_or(&Value::Null);
                !json::equal(mine, base) && !json::equal(theirs, base) && !json::equal(mine, theirs)
            }
            None => self.base_version != self.against_version && !json::equal(mine, theirs),
        }
    }

    /// What becomes of every field that was named, sorted by its name.
    fn settle(&self, known: &[Known]) -> Result<Vec<Merged>, Stop> {
        let named: BTreeSet<&str> = self.fields.keys().chain(self.resolutions.keys()).map(String::as_str).collect();
        let mut merged = Vec::with_capacity(named.len());
        for name in named {
            let known =
                known.iter().find(|known| known.name == name).ok_or(Stop::Forward("a field Python does not merge"))?;
            let resolved = self.resolutions.get(name).and_then(Value::as_str);
            if resolved.is_none() && self.in_conflict(known) {
                return Err(Stop::Forward("a conflict without a resolution"));
            }
            let side = resolved.unwrap_or("mine");
            let new = if side == "theirs" { Some(&known.value) } else { self.fields.get(name) };
            merged.push(Merged {
                field: known.name,
                side: side.to_owned(),
                old_value: known.value.clone(),
                new_value: new.cloned().unwrap_or_default(),
            });
        }
        Ok(merged)
    }

    /// Python looks at every value that was sent, also at one that loses.
    fn fits(&self, allowed: impl Fn(&str, &Value) -> bool) -> Result<(), Stop> {
        if self.fields.iter().all(|(name, value)| allowed(name, value)) {
            Ok(())
        } else {
            Err(Stop::Forward("a value Python refuses or cannot store"))
        }
    }
}

fn long_text(value: &Value) -> bool {
    value.is_null() || text(0, MOST_LETTERS)(value).is_some()
}

fn small(value: &Value) -> Option<i32> {
    value.as_i64().filter(|count| *count >= 0).and_then(|count| i32::try_from(count).ok())
}

/// `Offline merge of {field} ({side})`
fn reason(merged: &Merged) -> Result<&'static str, Stop> {
    macro_rules! reasons {
        ($($name:literal),*) => {
            match (merged.field, merged.side.as_str()) {
                $(
                    ($name, "mine") => concat!("Offline merge of ", $name, " (mine)"),
                    ($name, "theirs") => concat!("Offline merge of ", $name, " (theirs)"),
                    ($name, "manual") => concat!("Offline merge of ", $name, " (manual)"),
                )*
                _ => return Err(Stop::Forward("a field without a reason")),
            }
        };
    }
    Ok(reasons!("notes", "labour_count", "equipment_count", "weather_summary", "title", "description", "photo_ids"))
}

/// What was merged, and the version it has now.
struct Outcome<'a> {
    kind: &'static str,
    id: &'a str,
    project: &'a str,
    version: i32,
    merged: Vec<Merged>,
}

impl Outcome<'_> {
    fn history(&self, asked: &Asked) -> Result<History, Stop> {
        let row = |merged: &Merged| {
            let Value::Object(metadata) = json!({
                "field": merged.field,
                "side": merged.side,
                "device_id": asked.device,
                "base_version": asked.base_version,
                "version": self.version,
            }) else {
                return Err(Stop::Forward("notes that are no record"));
            };
            let row = Activity {
                entity_type: self.kind,
                entity_id: self.id.to_owned(),
                action: "offline_merge",
                module: Some(NAME),
                metadata,
            };
            Ok(HistoryEntry {
                reason: Some(reason(merged)?.to_owned()),
                parent: Some(("project", self.project.to_owned())),
                before: Some(json!({merged.field: merged.old_value})),
                after: Some(json!({merged.field: merged.new_value})),
                ..HistoryEntry::of(row)
            })
        };
        Ok(History::Each(self.merged.iter().map(row).collect::<Result<_, _>>()?))
    }

    fn events(&self, asked: &Asked, actor: &str) -> Events {
        let sides: Record =
            self.merged.iter().map(|merged| (merged.field.to_owned(), Value::from(merged.side.as_str()))).collect();
        Events::Send(vec![Event {
            name: "daily_diary.offline_merge_resolved",
            source_module: NAME,
            object: format!("{}:{}", self.kind, self.id),
            data: json!({
                "entity_type": self.kind,
                "entity_id": self.id,
                "project_id": self.project,
                "version": self.version,
                "fields": self.merged.iter().map(|merged| merged.field).collect::<Vec<_>>(),
                "sides": sides,
                "device_id": asked.device,
                "actor_id": actor,
            }),
        }])
    }

    fn done<T: Serialize>(&self, change: Change, asked: &Asked, actor: &str, item: &T) -> Result<Written, Stop> {
        #[derive(Serialize)]
        struct Answer<'a, T> {
            version: i32,
            merged: &'a [Merged],
            item: &'a T,
        }
        let reply = Reply::json(&Answer { version: self.version, merged: &self.merged, item })?;
        Ok(change.done(reply, self.history(asked)?, self.events(asked, actor)))
    }
}

/// The new values of the fields that do not stay as they are.
fn taken(merged: &[Merged]) -> impl Iterator<Item = (&'static str, &Value, &Value)> {
    merged.iter().filter(|one| one.side != "theirs").map(|one| (one.field, &one.old_value, &one.new_value))
}

const LOST: Stop = Stop::Forward("a value in another form than checked");

async fn merge_diary(ctx: Ctx, user: Principal, asked: Asked, mut change: Change) -> Result<Written, Stop> {
    let mut diary = days::diary(&ctx, &user, &mut change).await?;
    days::unsealed(&diary)?;
    version::check(diary.version.max(1), Some(asked.against_version), &diary)?;
    asked.fits(|name, value| match name {
        "notes" => long_text(value),
        "labour_count" | "equipment_count" => small(value).is_some(),
        "weather_summary" => value.is_object(),
        _ => false,
    })?;
    let known = |name, guarded, value| Known { name, guarded, value };
    let merged = asked.settle(&[
        known("notes", true, json!(diary.notes)),
        known("labour_count", false, json!(diary.labour_count)),
        known("equipment_count", false, json!(diary.equipment_count)),
        known("weather_summary", false, Value::Object(diary.weather_summary.0.clone())),
    ])?;
    let mut update = Update::new(days::TABLE);
    for (field, old, new) in taken(&merged) {
        match field {
            "notes" => {
                diary.notes = new.as_str().map(str::to_owned);
                update.put("notes", diary.notes.clone(), "");
            }
            "labour_count" => {
                diary.labour_count = small(new).ok_or(LOST)?;
                update.put("labour_count", diary.labour_count, "");
            }
            "equipment_count" => {
                diary.equipment_count = small(new).ok_or(LOST)?;
                update.put("equipment_count", diary.equipment_count, "");
            }
            _ => {
                diary.weather_summary.0 = new.as_object().cloned().ok_or(LOST)?;
                if !json::equal(old, new) {
                    update.put("weather_summary", json::dumps(new), "::text::json");
                }
            }
        }
    }
    diary.version = version::next(diary.version);
    update.put("version", diary.version, "");
    if let Some(at) = update.run(&diary.id.0, change.db()).await? {
        diary.updated_at = at;
    }
    let outcome =
        Outcome { kind: "daily_diary", id: &diary.id.0, project: &diary.project_id.0, version: diary.version, merged };
    outcome.done(change, &asked, &user.id, &diary)
}

async fn merge_entry(ctx: Ctx, user: Principal, asked: Asked, mut change: Change) -> Result<Written, Stop> {
    // Python looks at the state of the diary before the project here.
    let found = entries::stored(&ctx, &user, &mut change, unsealed).await?;
    let (mut entry, project) = (found.entry, found.project);
    version::check(entry.version.max(1), Some(asked.against_version), &entry)?;
    asked.fits(|name, value| match name {
        // The column takes no null.
        "title" => text(0, 500)(value).is_some(),
        "description" => long_text(value),
        // Python answers with these as ids.
        "photo_ids" => value.as_array().is_some_and(|photos| photos.iter().all(|photo| id(photo).is_some())),
        _ => false,
    })?;
    let known = |name, guarded, value| Known { name, guarded, value };
    let merged = asked.settle(&[
        known("title", false, json!(entry.title)),
        known("description", true, json!(entry.description)),
        known("photo_ids", true, json!(entry.photo_ids)),
    ])?;
    let mut update = Update::new(entries::TABLE);
    for (field, old, new) in taken(&merged) {
        match field {
            "title" => {
                entry.title = new.as_str().ok_or(LOST)?.to_owned();
                update.put("title", entry.title.clone(), "");
            }
            "description" => {
                entry.description = new.as_str().map(str::to_owned);
                update.put("description", entry.description.clone(), "");
            }
            _ => {
                let photos = new.as_array().ok_or(LOST)?;
                entry.photo_ids.0 = photos.iter().map(id).collect::<Option<_>>().ok_or(LOST)?;
                if !json::equal(old, new) {
                    update.put("photo_ids", json::dumps(new), "::text::json");
                }
            }
        }
    }
    entry.version = version::next(entry.version);
    update.put("version", entry.version, "");
    if let Some(at) = update.run(&entry.id.0, change.db()).await? {
        entry.updated_at = at;
    }
    let outcome =
        Outcome { kind: "daily_diary_entry", id: &entry.id.0, project: &project, version: entry.version, merged };
    outcome.done(change, &asked, &user.id, &entry)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn asked(fields: Value, resolutions: Value, base: Value, versions: (i64, i64)) -> Asked {
        let map = |value: Value| value.as_object().cloned();
        Asked {
            base_version: versions.0,
            against_version: versions.1,
            fields: map(fields).unwrap(),
            resolutions: map(resolutions).unwrap(),
            base: map(base),
            device: None,
        }
    }

    fn known() -> Vec<Known> {
        vec![
            Known { name: "notes", guarded: true, value: json!("theirs") },
            Known { name: "labour_count", guarded: false, value: json!(4) },
        ]
    }

    #[test]
    fn a_text_both_have_changed_needs_a_person() {
        let mine = || json!({"notes": "mine", "labour_count": 5});
        assert!(asked(mine(), json!({}), Value::Null, (1, 2)).settle(&known()).is_err());
        assert!(asked(mine(), json!({}), json!({"notes": "old"}), (1, 2)).settle(&known()).is_err());
        assert!(asked(mine(), json!({}), json!({}), (2, 2)).settle(&known()).is_err());
        assert!(asked(mine(), json!({}), json!({"notes": "theirs"}), (1, 2)).settle(&known()).is_ok());
        assert!(asked(mine(), json!({}), Value::Null, (2, 2)).settle(&known()).is_ok());
        assert!(asked(json!({"notes": "theirs"}), json!({}), Value::Null, (1, 2)).settle(&known()).is_ok());
        assert!(asked(json!({"other": 1}), json!({}), Value::Null, (2, 2)).settle(&known()).is_err());
    }

    #[test]
    fn what_a_person_chose() {
        let merged =
            asked(json!({"notes": "both"}), json!({"notes": "manual", "labour_count": "theirs"}), Value::Null, (1, 2))
                .settle(&known())
                .unwrap();
        let shown: Vec<_> = merged.iter().map(|one| (one.field, one.side.as_str(), one.new_value.clone())).collect();
        assert_eq!(shown, [("labour_count", "theirs", json!(4)), ("notes", "manual", json!("both"))]);
        assert_eq!(taken(&merged).count(), 1);
        assert_eq!(reason(&merged[1]).unwrap(), "Offline merge of notes (manual)");
    }
}
