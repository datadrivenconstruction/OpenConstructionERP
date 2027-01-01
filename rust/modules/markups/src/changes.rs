//! Entering and changing markups, and the CSV list of them. A markup that a rule of `validators.py`
//! finds something in, or that is bound to a bill position, is Python's.

use http::{HeaderValue, Method, StatusCode, header};
use oe_core::{
    Access, Activity, Change, Ctx, Entry, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule,
    State, Stop, Update, Written, ask,
    body::{self, Field},
    json::dumps,
    new_id, projects,
    stored::{self, failed},
};
use serde_json::{Map, Value, json};

use crate::reads::{Markup, attributed, markups};

const REFUSED: Stop = Stop::Forward("Python words or reads this");
const RULES: Stop = Stop::Forward("a rule of the markups finds something in this");
const BOUND: Stop = Stop::Forward("a markup bound to a bill position");
const KINDS: [&str; 10] =
    ["cloud", "arrow", "text", "rectangle", "highlight", "distance", "area", "count", "stamp", "polygon"];
const STATUSES: [&str; 3] = ["active", "resolved", "archived"];

pub(crate) fn routes(module: Module) -> Module {
    let create = "markups.create";
    let into = Access::ProjectInBody { permission: Some(create), rule: Rule::Shared };
    let change = Access::NoProject {
        permission: Some("markups.update"),
        reason: "the project is that of the markup, checked once it is read",
    };
    let listed = Access::NoProject { permission: None, reason: "the handler checks the project asked for" };
    module
        .write_body("create_markup", Method::POST, "/api/v1/markups/", into, State::On, create_one)
        .write_body(
            "bulk_create_markups",
            Method::POST,
            "/api/v1/markups/bulk/",
            Access::Permission(create),
            State::On,
            create_many,
        )
        .write_body("update_markup", Method::PATCH, "/api/v1/markups/{markup_id}", change, State::On, update)
        .get("export_markups", "/api/v1/markups/export/", listed, State::On, export)
}

fn within(least: f64, most: f64) -> impl Fn(&Value) -> Option<f64> {
    move |value| value.as_f64().filter(|number| (least..=most).contains(number) && stored::plain(*number))
}

struct New {
    project_id: String,
    document_id: Option<String>,
    file_version_id: Option<String>,
    page: i64,
    kind: String,
    geometry: Map<String, Value>,
    text: Option<String>,
    color: String,
    line_width: i64,
    opacity: f64,
    author_id: Option<String>,
    assignee_id: Option<String>,
    status: String,
    label: Option<String>,
    measurement_value: Option<f64>,
    measurement_unit: Option<String>,
    stamp_template_id: Option<String>,
    linked_boq_position_id: Option<String>,
    layer: String,
    metadata: Map<String, Value>,
}

impl New {
    fn of(fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project_id: fields.get("project_id", body::id)?.required()?,
            document_id: fields.get("document_id", body::stripped(0, 255))?.optional(),
            file_version_id: fields.get("file_version_id", body::id)?.optional(),
            page: fields.get("page", body::whole(1, 100_000))?.or(1)?,
            kind: fields.get("type", body::one_of(&KINDS))?.required()?,
            geometry: fields.get("geometry", body::record)?.or(Map::new())?,
            text: fields.get("text", body::stripped(0, 10_000))?.optional(),
            color: fields.get("color", body::stripped(0, 20))?.or("#3b82f6".to_owned())?,
            line_width: fields.get("line_width", body::whole(1, 50))?.or(2)?,
            opacity: fields.get("opacity", within(0.0, 1.0))?.or(1.0)?,
            author_id: fields.get("author_id", body::stripped(0, 255))?.optional(),
            assignee_id: fields.get("assignee_id", body::id)?.optional(),
            status: fields.get("status", body::one_of(&STATUSES))?.or("active".to_owned())?,
            label: fields.get("label", body::stripped(0, 255))?.optional(),
            measurement_value: fields.get("measurement_value", within(-1e12, 1e12))?.optional(),
            measurement_unit: fields.get("measurement_unit", body::stripped(0, 20))?.optional(),
            stamp_template_id: fields.get("stamp_template_id", body::id)?.optional(),
            linked_boq_position_id: fields.get("linked_boq_position_id", body::stripped(0, 255))?.optional(),
            layer: fields.get("layer", body::stripped(0, 100))?.or("default".to_owned())?,
            metadata: fields.get("metadata", body::record)?.or(Map::new())?,
        })
    }
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Self::of(fields)
    }
}

struct Many(Vec<New>);

impl Input for Many {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let rows = |value: &Value| value.as_array().filter(|rows| (1..=500).contains(&rows.len())).cloned();
        let rows = fields.get("markups", rows)?.required()?;
        rows.iter().map(|row| New::of(&Fields::of(row).ok_or(REFUSED)?)).collect::<Result<_, _>>().map(Self)
    }
}

/// `_validate_geometry`: no number beyond a billion, at the top or in a point of a list.
fn in_range(geometry: &Map<String, Value>) -> bool {
    let near = |value: &Value| value.as_f64().is_none_or(|number| -1e9 < number && number < 1e9);
    geometry.values().all(|value| match value {
        Value::Array(points) => points.iter().filter_map(Value::as_object).all(|point| point.values().all(near)),
        other => near(other),
    })
}

/// `unit_class` of `validators.py`. A unit it does not know is not judged.
fn class(unit: &str) -> Option<&'static str> {
    let text: String = unit.to_lowercase().split_whitespace().collect::<String>().replace('²', "2");
    let among = |units: &[&str]| units.contains(&text.as_str());
    if among(&["m", "mm", "cm", "km", "lm", "rm", "ft", "in", "yd", "mi", "lf"]) {
        Some("length")
    } else if among(&[
        "m2", "sqm", "sq.m", "sqm.", "cm2", "mm2", "km2", "ha", "ft2", "sqft", "sq.ft", "sf", "yd2", "ac",
    ]) {
        Some("area")
    } else if among(&["pcs", "pc", "ea", "nr", "no", "each", "stk", "st", "item", "items", "unit", "units", "шт"]) {
        Some("count")
    } else {
        None
    }
}

/// Whether the rules of a measured markup say nothing at all, neither error nor warning.
/// `scaled` is whether the page has a scale, unknown for a markup of no document.
fn sound(kind: &str, value: Option<f64>, unit: Option<&str>, scaled: Option<bool>) -> bool {
    let expected = match kind {
        "distance" => "length",
        "area" => "area",
        "count" => "count",
        _ => return true,
    };
    let in_range = value.is_none_or(|number| (0.0..=1e9).contains(&number));
    let fits = unit.and_then(class).is_none_or(|found| found == expected);
    let unverified = kind != "count" && scaled == Some(false) && value.is_some_and(|number| number != 0.0);
    in_range && fits && !unverified
}

async fn scaled(change: &mut Change, document: Option<&str>, page: i64) -> Result<Option<bool>, Stop> {
    let Some(document) = document.filter(|document| !document.is_empty()) else { return Ok(None) };
    let found: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_markups_scale_config WHERE document_id = $1 AND page = $2::bigint)",
    )
    .bind(document)
    .bind(page)
    .fetch_one(change.db())
    .await?;
    Ok(Some(found))
}

async fn there(change: &mut Change, sql: &'static str, id: Option<&str>) -> Result<(), Stop> {
    let Some(id) = id else { return Ok(()) };
    let found: bool = sqlx::query_scalar(sql).bind(id).fetch_one(change.db()).await?;
    if found { Ok(()) } else { Err(REFUSED) }
}

/// What has to hold before a new row: a version of the file Python would look up, and rows the
/// columns point at.
async fn check(change: &mut Change, new: &New, scale: Option<bool>) -> Result<(), Stop> {
    if new.linked_boq_position_id.as_deref().is_some_and(|position| !position.is_empty()) {
        return Err(BOUND);
    }
    if !in_range(&new.geometry) || !sound(&new.kind, new.measurement_value, new.measurement_unit.as_deref(), scale) {
        return Err(RULES);
    }
    if new.file_version_id.is_none() && new.document_id.as_deref().is_some_and(|document| !document.is_empty()) {
        let versioned: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_file_version WHERE file_id = $1 AND file_kind = 'document')",
        )
        .bind(new.document_id.as_deref())
        .fetch_one(change.db())
        .await?;
        if versioned {
            return Err(Stop::Forward("the current version of the file is Python's to find"));
        }
    }
    let version = "SELECT EXISTS (SELECT 1 FROM oe_file_version WHERE id = $1)";
    there(change, version, new.file_version_id.as_deref()).await?;
    there(change, "SELECT EXISTS (SELECT 1 FROM oe_users_user WHERE id = $1)", new.assignee_id.as_deref()).await?;
    let stamp = "SELECT EXISTS (SELECT 1 FROM oe_markups_stamp_template WHERE id = $1)";
    there(change, stamp, new.stamp_template_id.as_deref()).await
}

/// `Decimal(str(float))`, the form the answer of a new row keeps the value in.
fn written(number: f64) -> String {
    format!("{number:?}")
}

async fn read_back(change: &mut Change, id: &str) -> Result<Markup, Stop> {
    sqlx::query_as(markups!("m.id = $1")).bind(id).fetch_one(change.db()).await.map_err(failed)
}

async fn insert(change: &mut Change, user: &Principal, new: &New) -> Result<Markup, Stop> {
    let id = new_id();
    let author = new.author_id.as_deref().filter(|author| !author.is_empty()).unwrap_or(&user.id);
    sqlx::query(
        "INSERT INTO oe_markups_markup (id, created_at, updated_at, project_id, document_id, file_version_id, page, \
         type, geometry, text, color, line_width, opacity, author_id, assignee_id, status, label, \
         measurement_value, measurement_unit, stamp_template_id, linked_boq_position_id, layer, metadata, \
         created_by) SELECT $1, t, t, $2, $3, $4, $5::bigint, $6, $7::text::json, $8, $9, $10::bigint, $11, $12, \
         $13, $14, $15, $16::text::numeric, $17, $18, $19, $20, $21::text::json, $22 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.project_id)
    .bind(&new.document_id)
    .bind(&new.file_version_id)
    .bind(new.page)
    .bind(&new.kind)
    .bind(dumps(&Value::Object(new.geometry.clone())))
    .bind(&new.text)
    .bind(&new.color)
    .bind(new.line_width)
    .bind(new.opacity)
    .bind(author)
    .bind(&new.assignee_id)
    .bind(&new.status)
    .bind(&new.label)
    .bind(new.measurement_value.map(written))
    .bind(&new.measurement_unit)
    .bind(&new.stamp_template_id)
    .bind(&new.linked_boq_position_id)
    .bind(&new.layer)
    .bind(dumps(&Value::Object(new.metadata.clone())))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let mut row = read_back(change, &id).await?;
    row.measurement_value = new.measurement_value.map(written);
    Ok(row)
}

fn entered(change: Change, reply: Reply) -> Written {
    let history = History::Silent("a new markup leaves no history row");
    change.done(reply.created(), history, Events::Silent("and publishes no event"))
}

async fn create_one(ctx: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let scale = scaled(&mut change, new.document_id.as_deref(), new.page).await?;
    check(&mut change, &new, scale).await?;
    let mut rows = [insert(&mut change, &user, &new).await?];
    attributed(&ctx, &mut rows).await?;
    let reply = Reply::json(&rows[0])?;
    Ok(entered(change, reply))
}

async fn create_many(ctx: Ctx, user: Principal, new: Many, mut change: Change) -> Result<Written, Stop> {
    let mut checked: Vec<&str> = Vec::new();
    for one in &new.0 {
        if !checked.contains(&one.project_id.as_str()) {
            projects::check(&ctx.pool, &one.project_id, &user, Rule::Shared).await?;
            checked.push(&one.project_id);
        }
    }
    // The bulk route asks no page for its scale.
    for one in &new.0 {
        check(&mut change, one, None).await?;
    }
    let mut rows = Vec::with_capacity(new.0.len());
    for one in &new.0 {
        rows.push(insert(&mut change, &user, one).await?);
    }
    attributed(&ctx, &mut rows).await?;
    let reply = Reply::json(&rows)?;
    Ok(entered(change, reply))
}

const COLUMNS: [&str; 16] = [
    "document_id",
    "page",
    "type",
    "geometry",
    "text",
    "color",
    "line_width",
    "opacity",
    "status",
    "label",
    "measurement_value",
    "measurement_unit",
    "stamp_template_id",
    "linked_boq_position_id",
    "layer",
    "assignee_id",
];

/// The columns of `MarkupUpdate` in the order of the schema, which the history row lists them in.
struct Patch {
    columns: Map<String, Value>,
    geometry: Option<Map<String, Value>>,
    metadata: Option<Map<String, Value>>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut columns = Map::new();
        // A `null` clears a column that may be empty; for the others it is a fault in Python.
        macro_rules! take {
            ($name:literal, $read:expr, clears) => {
                if let Some(sent) = fields.get($name, $read)?.sent() {
                    columns.insert($name.to_owned(), json!(sent));
                }
            };
            ($name:literal, $read:expr) => {
                match fields.get($name, $read)? {
                    Field::Is(value) => {
                        columns.insert($name.to_owned(), json!(value));
                    }
                    Field::Null => return Err(REFUSED),
                    Field::Absent => {}
                }
            };
        }
        take!("document_id", body::stripped(0, 255), clears);
        take!("page", body::whole(1, 100_000));
        take!("type", body::one_of(&KINDS));
        let geometry = match fields.get("geometry", body::record)? {
            Field::Is(geometry) => {
                columns.insert("geometry".to_owned(), Value::Object(geometry.clone()));
                Some(geometry)
            }
            Field::Null => return Err(REFUSED),
            Field::Absent => None,
        };
        take!("text", body::stripped(0, 10_000), clears);
        take!("color", body::stripped(0, 20));
        take!("line_width", body::whole(1, 50));
        take!("opacity", within(0.0, 1.0));
        take!("status", body::one_of(&STATUSES));
        take!("label", body::stripped(0, 255), clears);
        take!("measurement_value", within(-1e12, 1e12), clears);
        take!("measurement_unit", body::stripped(0, 20), clears);
        take!("stamp_template_id", body::id, clears);
        take!("linked_boq_position_id", body::stripped(0, 255), clears);
        take!("layer", body::stripped(0, 100));
        take!("assignee_id", body::id, clears);
        let metadata = match fields.get("metadata", body::record)? {
            Field::Is(metadata) => Some(metadata),
            Field::Null => return Err(REFUSED),
            Field::Absent => None,
        };
        Ok(Self { columns, geometry, metadata })
    }
}

#[derive(sqlx::FromRow)]
struct Before {
    project_id: String,
    kind: String,
    value: Option<f64>,
    unit: Option<String>,
    document_id: Option<String>,
    page: i64,
    status: String,
    position: Option<String>,
    metadata: Option<String>,
}

async fn update(ctx: Ctx, user: Principal, new: Patch, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("markup_id")?;
    let before: Option<Before> = sqlx::query_as(
        "SELECT project_id, type AS kind, measurement_value::float8 AS value, measurement_unit AS unit, \
         document_id, page::bigint AS page, status, linked_boq_position_id AS position, metadata::text AS metadata \
         FROM oe_markups_markup WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let before = before.ok_or(REFUSED)?;
    projects::check(&ctx.pool, &before.project_id, &user, Rule::Shared).await?;
    if new.geometry.as_ref().is_some_and(|geometry| !in_range(geometry)) {
        return Err(RULES);
    }
    let columns = &new.columns;
    let text = |name: &str, held: Option<&str>| {
        columns.get(name).map_or_else(|| held.map(str::to_owned), |sent| sent.as_str().map(str::to_owned))
    };
    if ["type", "measurement_value", "measurement_unit"].iter().any(|name| columns.contains_key(*name)) {
        let kind = text("type", Some(&before.kind)).unwrap_or_default();
        let value = columns.get("measurement_value").map_or(before.value, Value::as_f64);
        let unit = text("measurement_unit", before.unit.as_deref());
        let scale = scaled(&mut change, before.document_id.as_deref(), before.page).await?;
        if !sound(&kind, value, unit.as_deref(), scale) {
            return Err(RULES);
        }
    }
    if columns.is_empty() && new.metadata.is_none() {
        let mut rows = [read_back(&mut change, id).await?];
        attributed(&ctx, &mut rows).await?;
        let reply = Reply::json(&rows[0])?;
        let history = History::Silent("nothing was sent");
        return Ok(change.done(reply, history, Events::Silent("and nothing happens")));
    }
    let position = columns.get("linked_boq_position_id").and_then(Value::as_str);
    if position.is_some_and(|position| !position.is_empty() && Some(position) != before.position.as_deref()) {
        return Err(BOUND);
    }
    let held: Map<String, Value> = match before.metadata.as_deref() {
        None => Map::new(),
        Some(text) => match serde_json::from_str(text) {
            Ok(Value::Object(held)) => held,
            _ => return Err(REFUSED),
        },
    };
    let merged = new.metadata.as_ref().map(|sent| {
        let mut merged = held.clone();
        merged.extend(sent.clone());
        merged
    });
    let moved = columns.contains_key("geometry") || columns.contains_key("page");
    if moved && merged.as_ref().unwrap_or(&held).get("linked_issues").is_some() {
        return Err(Stop::Forward("the pins of linked issues move with the markup"));
    }
    let assignee = columns.get("assignee_id").and_then(Value::as_str);
    there(&mut change, "SELECT EXISTS (SELECT 1 FROM oe_users_user WHERE id = $1)", assignee).await?;
    let stamp = columns.get("stamp_template_id").and_then(Value::as_str);
    there(&mut change, "SELECT EXISTS (SELECT 1 FROM oe_markups_stamp_template WHERE id = $1)", stamp).await?;

    let mut fields: Vec<&str> = columns.keys().map(String::as_str).collect();
    let mut update = Update::new("oe_markups_markup");
    for (name, value) in columns {
        let column = COLUMNS.iter().find(|column| **column == name.as_str()).copied().ok_or(REFUSED)?;
        match column {
            "page" | "line_width" => update.put(column, value.as_i64(), "::bigint"),
            "opacity" => update.put(column, value.as_f64(), ""),
            "geometry" => update.put(column, dumps(value), "::text::json"),
            "measurement_value" => update.put(column, value.as_f64().map(written), "::text::numeric"),
            _ => update.put(column, value.as_str().map(str::to_owned), ""),
        }
    }
    if let Some(merged) = &merged {
        update.put("metadata", dumps(&Value::Object(merged.clone())), "::text::json");
        fields.push("metadata_");
    }
    update.run(id, change.db()).await?;

    let status = columns.get("status").and_then(Value::as_str).filter(|status| *status != before.status);
    let row = Activity {
        entity_type: "markup",
        entity_id: id.to_owned(),
        action: if status.is_some() { "status_changed" } else { "updated" },
        module: Some("markups"),
        metadata: Map::from_iter([("fields".to_owned(), json!(fields))]),
    };
    // Python names nobody as the one who did it.
    let history = History::Full(Box::new(Entry {
        from: status.map(|_| before.status.clone()),
        to: status.map(str::to_owned),
        parent: Some(("project", before.project_id.clone())),
        actor: Some(String::new()),
        ..Entry::of(row)
    }));
    let mut rows = [read_back(&mut change, id).await?];
    attributed(&ctx, &mut rows).await?;
    let reply = Reply::json(&rows[0])?;
    Ok(change.done(reply, history, Events::Silent("markups publish no event")))
}

/// One cell of the `excel` dialect of Python's `csv`.
fn cell(value: &str) -> String {
    if value.contains([',', '"', '\r', '\n']) {
        format!("\"{}\"", value.replace('"', "\"\""))
    } else {
        value.to_owned()
    }
}

const HEADINGS: &str = "id,document_id,page,type,text,label,color,status,measurement_value,measurement_unit,\
                        author_id,linked_boq_position_id,created_at\r\n";

async fn export(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::required(ask::id(&ctx, "project_id")?)?;
    if ctx.query("format").is_some_and(|format| format != "csv") {
        return Err(REFUSED);
    }
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    let rows: Vec<Vec<String>> = sqlx::query_scalar(
        "SELECT ARRAY[id::text, COALESCE(document_id, ''), page::text, type, COALESCE(text, ''), \
         COALESCE(label, ''), color, status, COALESCE(measurement_value::text, ''), COALESCE(measurement_unit, ''), \
         author_id, COALESCE(linked_boq_position_id, ''), \
         replace(to_char(created_at AT TIME ZONE 'utc', 'YYYY-MM-DD\"T\"HH24:MI:SS.US'), '.000000', '') || '+00:00'] \
         FROM oe_markups_markup WHERE project_id = $1 AND ($2::text IS NULL OR type = $2) \
         AND ($3::text IS NULL OR status = $3) ORDER BY created_at DESC LIMIT 10000",
    )
    .bind(project)
    .bind(ctx.query("type"))
    .bind(ctx.query("status"))
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut text = HEADINGS.to_owned();
    for row in rows {
        text.push_str(&row.iter().map(|value| cell(value)).collect::<Vec<_>>().join(","));
        text.push_str("\r\n");
    }
    Ok(Reply {
        status: StatusCode::OK,
        body: text.into_bytes(),
        typed: false,
        headers: vec![
            (header::CONTENT_TYPE, HeaderValue::from_static("text/csv; charset=utf-8")),
            (header::CONTENT_DISPOSITION, HeaderValue::from_static("attachment; filename=\"markups.csv\"")),
        ],
    })
}
