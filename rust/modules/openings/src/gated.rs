//! An opening that is not under review is edited. Each edit is a revision in its history.

use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Reply, Rule, Stop, Update, Written,
    body::{amount, day, flag, id, one_of, record, text, whole},
    json, moment, new_id,
    num::{Num, Plain},
    projects,
    stored::{alike, failed, plain},
    text,
};
use serde_json::{Map, Value, json};
use sqlx::{Postgres, QueryBuilder};
use time::OffsetDateTime;

use crate::{
    Opening,
    rules::{RULES, Subject},
};

const SYSTEMS: &[&str] = &["duct", "pipe", "cable_tray", "conduit", "busbar", "sprinkler", "drainage", "gas", "other"];
const NONE_TAKEN: Stop = Stop::Forward("a null for a column that takes none");

#[derive(Clone, Copy)]
pub(crate) enum Kind {
    /// A text of this length at most, in a column that takes a null.
    Text(usize),
    /// The same in a column that takes none.
    Words(usize),
    OneOf(&'static [&'static str]),
    Millimetres,
    Metres,
    Flag,
    Page,
    Place,
    /// A place on a sheet, from 0 to 1.
    Share,
    Day,
}

/// `_EDIT_FIELDS`, in the order the history lists them.
const FIELDS: [(&str, Kind); 35] = [
    ("title", Kind::Words(500)),
    ("description", Kind::Words(20000)),
    ("requesting_discipline", Kind::Words(64)),
    ("host_discipline", Kind::Words(64)),
    ("host_model_id", Kind::Text(36)),
    ("host_element_id", Kind::Text(36)),
    ("host_stable_id", Kind::Text(255)),
    ("host_element_name", Kind::Text(500)),
    ("host_element_type", Kind::Text(100)),
    ("host_thickness_mm", Kind::Millimetres),
    ("host_fire_rating", Kind::Text(60)),
    ("penetrating_model_id", Kind::Text(36)),
    ("penetrating_stable_id", Kind::Text(255)),
    ("penetrating_element_name", Kind::Text(500)),
    ("penetrating_system", Kind::OneOf(SYSTEMS)),
    ("shape", Kind::OneOf(&["rect", "round"])),
    ("width_mm", Kind::Millimetres),
    ("height_mm", Kind::Millimetres),
    ("diameter_mm", Kind::Millimetres),
    ("clearance_mm", Kind::Millimetres),
    ("fire_rating_required", Kind::Text(60)),
    ("seal_system", Kind::Text(200)),
    ("sleeve_required", Kind::Flag),
    ("firestop_required", Kind::Flag),
    ("level", Kind::Text(255)),
    ("elevation_m", Kind::Metres),
    ("x", Kind::Place),
    ("y", Kind::Place),
    ("z", Kind::Place),
    ("document_id", Kind::Text(36)),
    ("page", Kind::Page),
    ("sheet_x", Kind::Share),
    ("sheet_y", Kind::Share),
    ("reviewer_id", Kind::Text(36)),
    ("due_date", Kind::Day),
];

/// A value as the history and the answer write it, and a number also as it was sent, for the rules.
pub(crate) struct Sent {
    json: Value,
    number: Option<Num>,
}

/// `format(value.normalize(), "f")`
fn bare(number: Num) -> String {
    let text = Plain(number).to_string();
    if text.contains('.') { text.trim_end_matches('0').trim_end_matches('.').to_owned() } else { text }
}

/// `finite_decimal` between two whole numbers. What lies outside, before or after it is rounded, is Python's.
fn between(value: &Value, least: i64, most: i64, places: u32) -> Option<Num> {
    let limit = |number: i64| Num::read(&number.to_string()).ok().flatten();
    let (least, most) = (limit(least)?, limit(most)?);
    let inside = |number: Num| {
        number.compare(least).is_ok_and(std::cmp::Ordering::is_ge)
            && number.compare(most).is_ok_and(std::cmp::Ordering::is_le)
    };
    let number = amount(value).filter(|number| inside(*number))?;
    let number = if number.places() > places { number.round(places).ok()? } else { number };
    // The sign of a zero gets lost in the column.
    (!number.is_zero() || !number.to_string().starts_with('-')).then_some(number).filter(|number| inside(*number))
}

impl Kind {
    fn read(self, value: &Value) -> Option<Sent> {
        let place = |value: &Value| value.as_f64().filter(|number| plain(*number));
        let number = |number: Num| Sent { json: json!(bare(number)), number: Some(number) };
        let json = match self {
            Self::Text(most) | Self::Words(most) => json!(text(0, most)(value)?),
            Self::OneOf(names) => json!(one_of(names)(value)?),
            Self::Millimetres => return between(value, 0, 100_000, 1).map(number),
            Self::Metres => return between(value, -10_000, 10_000, 3).map(number),
            Self::Flag => json!(flag(value)?),
            Self::Page => json!(whole(1, 100_000)(value)?),
            Self::Place => json!(place(value)?),
            Self::Share => json!(place(value).filter(|share| (0.0..=1.0).contains(share))?),
            Self::Day => json!(day(value)?.to_string()),
        };
        Some(Sent { json, number: None })
    }

    const fn takes_null(self) -> bool {
        !matches!(self, Self::Words(_) | Self::OneOf(_) | Self::Flag)
    }

    const fn cast(self) -> &'static str {
        match self {
            Self::Text(_) | Self::Words(_) | Self::OneOf(_) => "",
            Self::Millimetres | Self::Metres => "::text::numeric",
            Self::Flag => "::text::boolean",
            Self::Page => "::text::integer",
            Self::Place | Self::Share => "::text::double precision",
            Self::Day => "::text::date",
        }
    }
}

pub(crate) struct Edit {
    name: &'static str,
    kind: Kind,
    new: Sent,
}

pub struct Edits {
    fields: Vec<Edit>,
    note: Option<String>,
}

impl Input for Edits {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut edits = Vec::new();
        for (name, kind) in FIELDS {
            let new = match fields.get(name, |value| kind.read(value))?.sent() {
                None => continue,
                Some(Some(new)) => new,
                Some(None) if kind.takes_null() || name == "title" => Sent { json: Value::Null, number: None },
                Some(None) => return Err(NONE_TAKEN),
            };
            // A request keeps its title rather than losing it.
            if name != "title" || json::truthy(&new.json) {
                edits.push(Edit { name, kind, new });
            }
        }
        Ok(Self { fields: edits, note: fields.get("note", text(0, 2000))?.optional() })
    }
}

/// The opening with some fields edited, as the rules see it.
pub(crate) fn state(old: &Map<String, Value>, edits: &[Edit], today: time::Date) -> Result<Subject, Stop> {
    let edited = |name: &str| edits.iter().find(|edit| edit.name == name);
    let value = |name: &str| edited(name).map(|edit| &edit.new.json).or_else(|| old.get(name));
    let text = |name: &str| value(name).and_then(Value::as_str).map(str::to_owned);
    let number = |name: &str| match edited(name) {
        Some(edit) => Ok(edit.new.number),
        // The column keeps one decimal, and the rules show it.
        None => match old.get(name).and_then(Value::as_str) {
            Some(text) => Num::read(text)?.map(|number| number.round(1)).transpose(),
            None => Ok(None),
        },
    };
    Ok(Subject {
        id: text("id").unwrap_or_default(),
        status: text("status").unwrap_or_default(),
        round: text("shape").as_deref() == Some("round"),
        width: number("width_mm")?,
        height: number("height_mm")?,
        diameter: number("diameter_mm")?,
        clearance: number("clearance_mm")?,
        thickness: number("host_thickness_mm")?,
        host_type: text("host_element_type"),
        host_rating: text("host_fire_rating"),
        rating: text("fire_rating_required"),
        firestop: value("firestop_required").and_then(Value::as_bool).unwrap_or(false),
        decision_note: text("decision_note"),
        due: text("due_date").as_deref().and_then(text::day),
        today,
    })
}

/// The value as a text for its column.
fn stored(value: Value) -> Option<String> {
    match value {
        Value::Null => None,
        Value::String(text) => Some(text),
        other => Some(other.to_string()),
    }
}

pub(crate) async fn found(id: &str, change: &mut Change) -> Result<Opening, Stop> {
    let row: Opening =
        sqlx::query_as(openings!("WHERE t.id = $1")).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    Ok(row.ready())
}

pub(crate) fn unreadable(_: serde_json::Error) -> Stop {
    Stop::Forward("an opening that is no record")
}

pub async fn update_opening(ctx: Ctx, user: Principal, new: Edits, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("opening_id")?;
    let row: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_openings_request WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, status) = row.ok_or(Stop::Forward("no such opening"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if !matches!(status.as_str(), "draft" | "submitted" | "rejected") {
        return Err(Stop::Forward("an opening that can no longer be edited"));
    }
    let mut opening = found(id, &mut change).await?;
    let mut written = Value::Null;
    let Value::Object(old) = serde_json::to_value(&opening).map_err(unreadable)? else {
        return Err(Stop::Forward("an opening that is no record"));
    };
    let mut edits = new.fields;
    edits.retain(|edit| !json::equal(&old[edit.name], &edit.new.json));
    if !edits.is_empty() {
        let today = OffsetDateTime::now_utc().date();
        let (before, after) = (state(&old, &[], today)?, state(&old, &edits, today)?);
        let warnings = RULES.gate_quality(&ctx, ("update", "opening request"), &after, Some(&before))?;

        let changes: Map<String, Value> =
            edits.iter().map(|edit| (edit.name.to_owned(), json!([old[edit.name], edit.new.json]))).collect();
        let revision = opening.revision.checked_add(1).ok_or(Stop::Forward("too many revisions"))?;
        let mut history = old["history"].as_array().cloned().unwrap_or_default();
        history.push(json!({
            "rev": revision,
            "ts": change.now().await?.replace('Z', "+00:00"),
            "actor": user.id,
            "action": "edited",
            "from_status": null,
            "to_status": null,
            "changes": changes,
            "note": new.note,
        }));
        let history = Value::Array(history);
        if !alike(&history) {
            return Err(Stop::Forward("a history Python writes in another form"));
        }
        let mut update = Update::new("oe_openings_request");
        for edit in edits {
            update.put(edit.name, stored(edit.new.json), edit.kind.cast());
        }
        update.put("revision", revision, "");
        update.put("history", json::dumps(&history), "::text::json");
        update.run(id, change.db()).await?;
        opening = found(id, &mut change).await?;
        opening.validation_warnings =
            warnings.iter().map(serde_json::to_value).collect::<Result<_, _>>().map_err(unreadable)?;
        written = history;
    }
    let reply = Reply::json(&opening)?.ordered_as(&written)?;
    Ok(change.done(reply, History::Silent("the request keeps its own"), Events::Silent("Python publishes none")))
}

pub struct NewOpening {
    project: String,
    title: String,
    metadata: Map<String, Value>,
    fields: Vec<Edit>,
}

impl Input for NewOpening {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Vec::new();
        for (name, kind) in FIELDS {
            if name == "title" {
                continue;
            }
            // A null counts as not sent when a request is made.
            if let Some(Some(new)) = fields.get(name, |value| kind.read(value))?.sent() {
                sent.push(Edit { name, kind, new });
            }
        }
        // A request pinned on a sheet is also linked from that document, which Python does.
        if sent.iter().any(|edit| edit.name == "document_id" && json::truthy(&edit.new.json)) {
            return Err(Stop::Forward("the link from a document is Python's"));
        }
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            title: fields.get("title", text(1, 500))?.required()?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
            fields: sent,
        })
    }
}

pub async fn create_opening(ctx: Ctx, user: Principal, new: NewOpening, mut change: Change) -> Result<Written, Stop> {
    projects::check(&ctx.pool, &new.project, &user, Rule::Shared).await?;
    let drafted = Map::from_iter([("status".to_owned(), json!("draft"))]);
    let subject = state(&drafted, &new.fields, OffsetDateTime::now_utc().date())?;
    let warnings = RULES.gate_quality(&ctx, ("create", "opening request"), &subject, None)?;

    // The history is written before the row, when it has no revision yet.
    let history = json!([{
        "rev": null,
        "ts": change.now().await?.replace('Z', "+00:00"),
        "actor": user.id,
        "action": "created",
        "from_status": null,
        "to_status": "draft",
        "changes": {},
        "note": null,
    }]);
    let prefix: Option<String> =
        sqlx::query_scalar("SELECT number_prefix FROM oe_openings_settings WHERE project_id = $1")
            .bind(&new.project)
            .fetch_optional(change.db())
            .await?;
    let seq: i32 =
        sqlx::query_scalar("SELECT (coalesce(max(seq), 0) + 1)::int4 FROM oe_openings_request WHERE project_id = $1")
            .bind(&new.project)
            .fetch_one(change.db())
            .await?;
    let number = format!("{}-{seq:04}", prefix.unwrap_or_else(|| "OPN".to_owned()));
    let opening_id = new_id();
    // The columns left out keep the defaults of the table. A number taken meanwhile goes to Python.
    let mut insert = QueryBuilder::<Postgres>::new(
        "INSERT INTO oe_openings_request (created_at, updated_at, status, id, project_id, seq, number, title, \
         created_by, history, metadata",
    );
    for edit in &new.fields {
        insert.push(", ").push(edit.name);
    }
    insert.push(") SELECT t, t, 'draft', ").push_bind(opening_id.clone());
    insert.push(", ").push_bind(new.project.clone()).push(", ").push_bind(seq);
    insert.push(", ").push_bind(number.clone()).push(", ").push_bind(new.title.clone());
    insert.push(", ").push_bind(user.id.clone());
    insert.push(", ").push_bind(json::dumps(&history)).push("::text::json");
    insert.push(", ").push_bind(json::dumps(&Value::Object(new.metadata))).push("::text::json");
    for edit in new.fields {
        insert.push(", ").push_bind(stored(edit.new.json)).push(edit.kind.cast());
    }
    insert.push(" FROM clock_timestamp() t");
    insert.build().execute(change.db()).await?;
    let mut opening = found(&opening_id, &mut change).await?;
    opening.validation_warnings =
        warnings.iter().map(serde_json::to_value).collect::<Result<_, _>>().map_err(unreadable)?;
    let text = |name: &str| serde_json::to_value(&opening).map(|row| row[name].clone()).map_err(unreadable);
    let data = json!({
        "project_id": new.project,
        "opening_id": opening_id,
        "number": number,
        "title": new.title,
        "status": "draft",
        "source_kind": text("source_kind")?,
        "source_id": null,
        "host_stable_id": text("host_stable_id")?,
        "level": text("level")?,
        "created_by": user.id,
    });
    let reply = Reply::json(&opening)?.ordered_as(&history)?.created();
    let event = Event {
        name: "openings.request.created",
        source_module: "openings",
        object: format!("opening:{opening_id}"),
        data,
    };
    Ok(change.done(reply, History::Silent("the request keeps its own"), Events::Send(vec![event])))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn read(kind: Kind, value: Value) -> Option<Value> {
        kind.read(&value).map(|sent| sent.json)
    }

    #[test]
    fn numbers_are_kept_as_the_history_writes_them() {
        assert_eq!(read(Kind::Millimetres, json!(300)), Some(json!("300")));
        assert_eq!(read(Kind::Millimetres, json!("300.50")), Some(json!("300.5")));
        assert_eq!(read(Kind::Millimetres, json!(12.25)), Some(json!("12.3")));
        assert_eq!(read(Kind::Millimetres, json!(0)), Some(json!("0")));
        assert_eq!(read(Kind::Metres, json!(-3.25)), Some(json!("-3.25")));
        assert_eq!(read(Kind::Place, json!(2)), Some(json!(2.0)));
        for wrong in [json!(-1), json!(100_001), json!("1e3"), json!(true)] {
            assert_eq!(read(Kind::Millimetres, wrong), None);
        }
        assert_eq!(read(Kind::Share, json!(1.5)), None);
    }

    #[test]
    fn an_edit_counts_over_what_is_stored() {
        let old = json!({"id": "o", "status": "draft", "shape": "rect", "width_mm": "300", "firestop_required": true});
        let edit = |name, kind: Kind, value| Edit { name, kind, new: kind.read(&value).unwrap() };
        let edits =
            [edit("height_mm", Kind::Millimetres, json!("20")), edit("firestop_required", Kind::Flag, json!(false))];
        let state = state(old.as_object().unwrap(), &edits, time::Date::MIN).unwrap();
        assert_eq!(state.width.unwrap().to_string(), "300.0");
        assert_eq!(state.height.unwrap().to_string(), "20");
        assert!(!state.firestop && !state.round);
    }
}
