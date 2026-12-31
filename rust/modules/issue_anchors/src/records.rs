//! The place of one record: read, set and taken away. BCF topics keep theirs among other data and in
//! viewpoints, and stay with Python.

use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Outcome, Principal, Reply, Rule, Stop, Update, Written, json,
    projects,
    records::{Kind, exists},
    stored::{Fraction, Id, Record, alike, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::PgConnection;

use crate::{
    anchor::Anchor,
    resolve::{Resolution, resolve},
    rules::{RULES, Subject},
};

/// Where a kind of record keeps its place, `sources.py`.
struct Source {
    kind: &'static str,
    table: &'static str,
    /// The statuses in small letters that mean the record is done.
    done: &'static [&'static str],
    link: &'static str,
    find: &'static str,
    lock: &'static str,
}

macro_rules! row {
    ($table:literal, $number:literal, $title:literal, $pin:literal, $rest:literal) => {
        concat!(
            "SELECT t.id, t.project_id, ",
            $number,
            " AS number, t.",
            $title,
            " AS title, t.status, ",
            "t.location_anchor::text AS anchor, ",
            $pin,
            " FROM ",
            $table,
            " t WHERE t.id = $1",
            $rest
        )
    };
}

macro_rules! source {
    ($kind:literal, $table:literal, $number:literal, $title:literal, $done:expr, $link:literal) => {
        source!(
            $kind,
            $table,
            $number,
            $title,
            $done,
            $link,
            "t.anchor_document_id AS document, NULL::int AS page, NULL::float8 AS x, NULL::float8 AS y"
        )
    };
    ($kind:literal, $table:literal, $number:literal, $title:literal, $done:expr, $link:literal, $pin:literal) => {
        Source {
            kind: $kind,
            table: $table,
            done: $done,
            link: $link,
            find: row!($table, $number, $title, $pin, ""),
            lock: row!($table, $number, $title, $pin, " FOR UPDATE"),
        }
    };
}

const PUNCH: &str = "punch";

static SOURCES: [Source; 6] = [
    source!("rfi", "oe_rfi_rfi", "t.rfi_number", "subject", &["closed", "void", "cancelled"], "/rfi/"),
    source!("ncr", "oe_ncr_ncr", "t.ncr_number", "title", &["closed", "void"], "/ncr?highlight="),
    source!(
        "interface",
        "oe_interface_mgmt_interface",
        "t.reference",
        "title",
        &["closed"],
        "/interface-management?highlight="
    ),
    source!(
        "punch",
        "oe_punchlist_item",
        "NULL::text",
        "title",
        &["verified", "closed"],
        "/punchlist?highlight=",
        "t.document_id AS document, t.page, t.location_x AS x, t.location_y AS y"
    ),
    source!(
        "inspection",
        "oe_inspections_inspection",
        "t.inspection_number",
        "title",
        &["completed", "cancelled", "closed"],
        "/inspections?highlight="
    ),
    source!("task", "oe_tasks_task", "NULL::text", "title", &["completed", "cancelled", "closed"], "/tasks?id="),
];

fn source(ctx: &Ctx) -> Result<&'static Source, Stop> {
    let kind = ctx.word("kind")?;
    SOURCES.iter().find(|source| source.kind == kind).ok_or(Stop::Forward("a kind of record Python knows better"))
}

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    project_id: Id,
    number: Option<String>,
    title: String,
    status: String,
    anchor: Option<String>,
    document: Option<String>,
    page: Option<i32>,
    x: Option<Fraction>,
    y: Option<Fraction>,
}

impl Row {
    /// What the column holds, for a comparison with what goes into it.
    fn raw(&self) -> Result<Value, Stop> {
        let text = self.anchor.as_deref().unwrap_or("null");
        let value: Value = serde_json::from_str(text).map_err(|_| Stop::Forward("an anchor that is no JSON"))?;
        if alike(&value) { Ok(value) } else { Err(Stop::Forward("an anchor Python writes in another form")) }
    }

    /// `read_anchor`: the stored place. A punch item keeps its pin in columns of its own.
    fn place(&self, source: &Source) -> Result<Option<Record>, Stop> {
        let stored = match self.raw()? {
            Value::Object(fields) => Some(fields),
            _ => None,
        };
        if source.kind != PUNCH {
            return Ok(stored);
        }
        let has = |fields: &Record, part: &str| fields.get(part).is_some_and(json::truthy);
        let mut place = stored;
        if let (Some(document), Some(x), Some(y)) = (self.document.as_ref().filter(|id| !id.is_empty()), self.x, self.y)
        {
            let fields = place.get_or_insert_default();
            let mut sheet = match fields.remove("sheet") {
                Some(Value::Object(sheet)) => sheet,
                Some(other) if json::truthy(&other) => return Err(Stop::Forward("a sheet that is no record")),
                _ => Record::new(),
            };
            let page = self.page.filter(|page| *page != 0).unwrap_or(1);
            sheet.insert("document_id".into(), document.as_str().into());
            sheet.insert("page".into(), page.into());
            sheet.insert("x".into(), x.0.into());
            sheet.insert("y".into(), y.0.into());
            fields.insert("sheet".into(), Value::Object(sheet));
            fields.entry("origin").or_insert_with(|| "manual".into());
        } else if let Some(fields) = place.as_mut().filter(|fields| has(fields, "sheet")) {
            // The punch list itself has taken the pin away.
            fields.shift_remove("sheet");
        }
        Ok(place.filter(|fields| has(fields, "sheet") || has(fields, "model")))
    }
}

#[derive(Serialize)]
struct Anchored {
    kind: &'static str,
    id: String,
    project_id: String,
    number: Option<String>,
    title: String,
    status: String,
    status_bucket: &'static str,
    anchor: Option<Anchor>,
    resolution: Option<Resolution>,
    record_link: String,
    sheet_link: Option<String>,
    model_link: Option<String>,
}

fn described(source: &Source, row: Row, anchor: Option<Anchor>, resolution: Option<Resolution>) -> Anchored {
    let (kind, id) = (source.kind, row.id.0);
    let sheet = anchor.as_ref().and_then(|anchor| anchor.sheet.as_ref());
    let model = anchor.as_ref().and_then(|anchor| anchor.model.as_ref());
    let status = oe_core::text::py_strip(&row.status).to_lowercase();
    Anchored {
        kind,
        project_id: row.project_id.0,
        number: row.number,
        title: row.title,
        status_bucket: if source.done.contains(&status.as_str()) { "closed" } else { "open" },
        status: row.status,
        record_link: format!("{}{id}", source.link),
        sheet_link: sheet.map(|at| format!("/plan-room?doc={}&page={}&pin={kind}:{id}", at.document_id, at.page)),
        model_link: model.map(|model| format!("/bim/{}?issue={kind}:{id}", model.bim_model_id)),
        id,
        anchor,
        resolution,
    }
}

const NO_RECORD: Stop = Stop::Forward("no such record");

pub async fn get(ctx: Ctx, user: Principal) -> Outcome {
    let source = source(&ctx)?;
    let id = ctx.id("record_id")?;
    let row: Option<Row> = sqlx::query_as(source.find).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(NO_RECORD)?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    let (mut anchor, mut resolution) = (None, None);
    if let Some(place) = row.place(source)?.filter(|place| !place.is_empty()) {
        let place = Anchor::of(&Value::Object(place)).ok_or(Stop::Forward("an anchor of another shape"))?;
        let mut db = ctx.pool.acquire().await?;
        resolution = Some(resolve(&mut db, &row.project_id.0, &place).await?);
        anchor = Some(place);
    }
    Reply::json(&described(source, row, anchor, resolution))
}

/// The record in the path, locked, once the user may open its project.
async fn locked(ctx: &Ctx, user: &Principal, change: &mut Change, source: &Source) -> Result<Row, Stop> {
    let id = ctx.id("record_id")?;
    let row: Option<Row> = sqlx::query_as(source.lock).bind(id).fetch_optional(change.db()).await.map_err(failed)?;
    let row = row.ok_or(NO_RECORD)?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    Ok(row)
}

/// The body of a write is the anchor itself.
pub struct Placed(Anchor);

impl Input for Placed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Anchor::read(fields).map(Self)
    }
}

/// `_prepare`: the revision the sheet has now, its file version unless one was named, and no element twice.
async fn prepare(db: &mut PgConnection, project: &str, anchor: &mut Anchor) -> Result<(), Stop> {
    if let Some(model) = &mut anchor.model {
        let mut seen = std::collections::HashSet::new();
        model.element_stable_ids.retain(|id| seen.insert(id.clone()));
    }
    let Some(sheet) = &mut anchor.sheet else { return Ok(()) };
    // One of another project is refused by the rules, whatever is filled in here.
    if !exists(&mut *db, project, Kind::Document, &sheet.document_id).await? {
        return Ok(());
    }
    sheet.revision_code = sqlx::query_scalar("SELECT revision_code FROM oe_documents_document WHERE id = $1")
        .bind(&sheet.document_id)
        .fetch_one(&mut *db)
        .await?;
    if sheet.file_version_id.is_none() {
        let version: Option<Id> = sqlx::query_scalar(
            "SELECT v.id FROM (SELECT project_id, canonical_name FROM oe_file_version \
              WHERE file_id = $1 AND file_kind = 'document' ORDER BY version_number DESC LIMIT 1) s \
             JOIN oe_file_version v ON v.project_id = s.project_id AND v.canonical_name = s.canonical_name \
              AND v.file_kind = 'document' \
             WHERE v.is_current ORDER BY v.version_number DESC LIMIT 1",
        )
        .bind(&sheet.document_id)
        .fetch_optional(db)
        .await
        .map_err(failed)?;
        sheet.file_version_id = version.map(|id| id.0);
    }
    Ok(())
}

/// `write_anchor`. SQLAlchemy writes a column only when its value is another one.
async fn store(source: &Source, row: &Row, new: Option<&Record>, db: &mut PgConnection) -> Result<(), Stop> {
    let value = new.map_or(Value::Null, |fields| Value::Object(fields.clone()));
    let sheet = |name: &str| new.and_then(|fields| fields.get("sheet")).and_then(|sheet| sheet.get(name));
    let mut update = Update::new(source.table);
    if !json::equal(&row.raw()?, &value) {
        update.put("location_anchor", json::dumps(&value), "::text::json");
    }
    let document = sheet("document_id").and_then(Value::as_str).map(str::to_owned);
    if source.kind == PUNCH {
        let page = sheet("page").and_then(Value::as_i64).and_then(|page| i32::try_from(page).ok());
        update.set("document_id", &row.document, document);
        update.set("page", &row.page, page);
        update.set("location_x", &row.x.map(|x| x.0), sheet("x").and_then(Value::as_f64));
        update.set("location_y", &row.y.map(|y| y.0), sheet("y").and_then(Value::as_f64));
    } else {
        update.set("anchor_document_id", &row.document, document);
    }
    update.run(&row.id.0, db).await?;
    Ok(())
}

/// `_announce`
fn told(name: &'static str, source: &Source, row: &Row, anchor: &Record, user: &Principal) -> Events {
    let part = |part: &str, name: &str| anchor.get(part).and_then(|part| part.get(name)).cloned().unwrap_or_default();
    let elements = part("model", "element_stable_ids").as_array().map_or(0, Vec::len);
    let of = |name: &str| anchor.get(name).cloned().unwrap_or_default();
    let data = serde_json::json!({
        "kind": source.kind,
        "record_id": row.id.0,
        "project_id": row.project_id.0,
        "document_id": part("sheet", "document_id"),
        "page": part("sheet", "page"),
        "file_version_id": part("sheet", "file_version_id"),
        "bim_model_id": part("model", "bim_model_id"),
        "element_count": elements,
        "markup_id": of("markup_id"),
        "origin": of("origin"),
        "user_id": user.id,
    });
    let object = format!("{}:{}", source.kind, row.id.0);
    Events::Send(vec![Event { name, source_module: "oe_issue_anchors", object, data }])
}

const NO_HISTORY: History = History::Silent("Python keeps none for a place");

pub async fn set(ctx: Ctx, user: Principal, Placed(mut anchor): Placed, mut change: Change) -> Result<Written, Stop> {
    let source = source(&ctx)?;
    let row = locked(&ctx, &user, &mut change, source).await?;
    let project = &row.project_id.0;
    prepare(change.db(), project, &mut anchor).await?;
    let found = resolve(change.db(), project, &anchor).await?;
    let subject = Subject { anchor, found };
    RULES.gate_quality(&ctx, ("anchor", "issue location"), &subject, None)?;
    let Subject { anchor, found } = subject;
    let name = if row.place(source)?.is_some() { "issues.anchor.updated" } else { "issues.anchor.created" };
    let stored = anchor.stored()?;
    store(source, &row, Some(&stored), change.db()).await?;
    let events = told(name, source, &row, &stored, &user);
    let reply = Reply::json(&described(source, row, Some(anchor), Some(found)))?;
    Ok(change.done(reply, NO_HISTORY, events))
}

pub async fn clear(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let source = source(&ctx)?;
    let row = locked(&ctx, &user, &mut change, source).await?;
    let before = row.place(source)?.filter(|place| !place.is_empty());
    store(source, &row, None, change.db()).await?;
    let events = match before {
        Some(before) => told("issues.anchor.removed", source, &row, &before, &user),
        None => Events::Silent("there was no place to take away"),
    };
    Ok(change.done(Reply::nothing(), NO_HISTORY, events))
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn of(kind: &str) -> &'static Source {
        SOURCES.iter().find(|source| source.kind == kind).unwrap()
    }

    fn row(anchor: Option<Value>, pin: Option<(&str, i32, f64, f64)>) -> Row {
        Row {
            id: Id("r".into()),
            project_id: Id("p".into()),
            number: None,
            title: "T".into(),
            status: " Closed ".into(),
            anchor: anchor.map(|anchor| anchor.to_string()),
            document: pin.map(|(document, ..)| document.to_owned()),
            page: pin.map(|(_, page, ..)| page),
            x: pin.map(|(_, _, x, _)| Fraction(x)),
            y: pin.map(|(_, _, _, y)| Fraction(y)),
        }
    }

    fn place(kind: &str, row: &Row) -> Option<Value> {
        row.place(of(kind)).unwrap().map(Value::Object)
    }

    #[test]
    fn a_punch_item_keeps_its_pin_in_columns() {
        let pinned = json!({"sheet": {"document_id": "d", "page": 1, "x": 0.5, "y": 0.25}, "origin": "manual"});
        assert_eq!(place(PUNCH, &row(None, Some(("d", 0, 0.5, 0.25)))), Some(pinned));
        let old = json!({"sheet": {"document_id": "a", "x": 1.0, "revision_code": "B"}, "origin": "markup"});
        let moved = place(PUNCH, &row(Some(old.clone()), Some(("d", 2, 0.5, 0.25)))).unwrap();
        assert_eq!(moved["sheet"]["document_id"], "d");
        assert_eq!((&moved["sheet"]["revision_code"], &moved["origin"]), (&json!("B"), &json!("markup")));
        // Without the columns the sheet is gone, and with it the place.
        assert_eq!(place(PUNCH, &row(Some(old.clone()), None)), None);
        assert_eq!(place("rfi", &row(Some(old.clone()), None)), Some(old));
        assert_eq!(place("rfi", &row(None, None)), None);
        assert_eq!(place("rfi", &row(Some(json!(null)), None)), None);
    }

    #[test]
    fn a_record_says_where_it_opens() {
        let anchor = Anchor::of(&json!({
            "sheet": {"document_id": "d", "page": 3, "x": 0.5, "y": 0.5}, "model": {"bim_model_id": "m"},
        }));
        let shown = described(of("ncr"), row(None, None), anchor, None);
        assert_eq!(shown.record_link, "/ncr?highlight=r");
        assert_eq!(shown.sheet_link.unwrap(), "/plan-room?doc=d&page=3&pin=ncr:r");
        assert_eq!(shown.model_link.unwrap(), "/bim/m?issue=ncr:r");
        assert_eq!((shown.status.as_str(), shown.status_bucket), (" Closed ", "closed"));
    }
}
