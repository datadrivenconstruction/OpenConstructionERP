//! What a surveyor removes, notes and sets, and two calculations that keep nothing.
//!
//! Every refusal but that of an unknown record is left to Python, which words it.

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{flag, id, list, text, whole},
    json, moment, new_id,
    num::Num,
    projects,
    stored::{Fraction, Id, failed, plain},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{Postgres, QueryBuilder};

use crate::{
    POINT, Point, Profile,
    control::{self, Shot},
    profile,
};

mod entries;

pub(crate) use entries::*;

const MISSING: Stop = Stop::Forward("Python translates this refusal");
const NO_EVENT: Events = Events::Silent("Python publishes no event for the survey register");
const NO_HISTORY: History = History::Silent("Python logs no activity for this");
const PROFILES: &str = "oe_survey_profile";

/// A number of a `float` field that both sides write alike.
fn number(from: f64, to: f64) -> impl Fn(&Value) -> Option<f64> {
    move |value| value.as_f64().filter(|number| plain(*number) && (from..=to).contains(number))
}

/// `audit_log`: a row of the audit log, and its twin in the activity log.
async fn audited(
    change: &mut Change,
    user: &Principal,
    action: &'static str,
    (entity_type, entity_id): (&'static str, &str),
    details: Map<String, Value>,
) -> Result<History, Stop> {
    let details = Value::Object(details);
    sqlx::query(
        "INSERT INTO oe_core_audit_log (id, created_at, updated_at, action, entity_type, entity_id, user_id, details) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::json FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(action)
    .bind(entity_type)
    .bind(entity_id)
    .bind(&user.id)
    .bind(json::dumps(&details))
    .execute(change.db())
    .await?;
    let Value::Object(metadata) = details else { return Err(Stop::Forward("details that are no record")) };
    let entity_id = entity_id.to_owned();
    Ok(History::Rows(vec![Activity { entity_type, entity_id, action, module: Some("audit_legacy_shim"), metadata }]))
}

// Removing.

/// The record in the path, locked until the change is done, if the user may open its project.
async fn locked(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    table: &'static str,
    param: &'static str,
) -> Result<String, Stop> {
    let id = ctx.id(param)?.to_owned();
    let mut query = QueryBuilder::<Postgres>::new("SELECT project_id FROM ");
    query.push(table).push(" WHERE id = ").push_bind(&id).push(" FOR UPDATE");
    let project: Option<Id> = query.build_query_scalar().fetch_optional(change.db()).await.map_err(failed)?;
    let project = project.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Not found"))?;
    projects::check(&ctx.pool, &project.0, user, Rule::Shared).await?;
    Ok(id)
}

pub(crate) async fn delete_control_check(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let gone = sqlx::query("DELETE FROM oe_survey_control_check WHERE id = $1 AND project_id = $2")
        .bind(ctx.id("check_id")?)
        .bind(ctx.project()?)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(MISSING);
    }
    Ok(change.done(Reply::empty(), NO_HISTORY, NO_EVENT))
}

pub(crate) async fn delete_traverse(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, "oe_survey_traverse", "traverse_id").await?;
    sqlx::query("DELETE FROM oe_survey_traverse WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::empty(), NO_HISTORY, NO_EVENT))
}

/// The points go first, as in Python. The database takes their check shots along.
pub(crate) async fn delete_set(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, "oe_survey_point_set", "set_id").await?;
    sqlx::query("DELETE FROM oe_survey_point WHERE point_set_id = $1").bind(&id).execute(change.db()).await?;
    sqlx::query("DELETE FROM oe_survey_point_set WHERE id = $1").bind(&id).execute(change.db()).await?;
    Ok(change.done(Reply::empty(), NO_HISTORY, NO_EVENT))
}

// Check shots.

pub(crate) struct NewCheck {
    control: String,
    measured: Option<String>,
    typed: [Option<f64>; 3],
    note: String,
}

impl Input for NewCheck {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The limits of the columns, which are a little tighter than those of the schema.
        let (plane, height) = (9_999_999_999.0, 999_999.0);
        Ok(Self {
            control: fields.get("control_point_id", id)?.required()?,
            measured: fields.get("measured_point_id", id)?.optional(),
            typed: [
                fields.get("e", number(-plane, plane))?.optional(),
                fields.get("n", number(-plane, plane))?.optional(),
                fields.get("z", number(-height, height))?.optional(),
            ],
            note: fields.get("note", text(0, 255))?.or(String::new())?,
        })
    }
}

/// A point of the project.
async fn point_of(change: &mut Change, project: &str, id: &str) -> Result<Point, Stop> {
    let sql = format!("{POINT} WHERE id = $1 AND project_id = $2");
    let found: Option<Point> = sqlx::query_as(sqlx::AssertSqlSafe(sql))
        .bind(id)
        .bind(project)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    found.ok_or(MISSING)
}

const NEW_CHECK: &str = concat!(
    "INSERT INTO oe_survey_control_check AS t (id, created_at, updated_at, project_id, control_point_id, \
     measured_point_id, e, n, z, note, created_by) \
     SELECT $1, now, now, $2, $3, $4, $5::text::numeric, $6::text::numeric, $7::text::numeric, $8, $9 \
     FROM clock_timestamp() now \
     RETURNING t.id, t.control_point_id, t.measured_point_id, t.e::float8 AS e, t.n::float8 AS n, \
     t.z::float8 AS z, t.note, ",
    moment!("t.created_at"),
    " AS created"
);

pub(crate) async fn add_control_check(
    ctx: Ctx,
    user: Principal,
    new: NewCheck,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let known = point_of(&mut change, project, &new.control).await?;
    if !matches!(known.kind.as_str(), "control" | "benchmark") {
        return Err(MISSING);
    }
    let shot = match (&new.measured, new.typed) {
        (Some(measured), _) => {
            let measured = point_of(&mut change, project, measured).await?;
            if measured.id.0 == known.id.0 {
                return Err(MISSING);
            }
            [Some(measured.e.0), Some(measured.n.0), measured.z.map(|z| z.0)]
        }
        (None, [Some(_), Some(_), _]) => new.typed,
        _ => return Err(MISSING),
    };
    let stored = |value: Option<f64>| -> Result<Option<String>, Stop> {
        value.map(|value| Ok::<_, Stop>(Num::of_float(value)?.round_even(4)?.to_string())).transpose()
    };
    let shot: Shot = sqlx::query_as(NEW_CHECK)
        .bind(new_id())
        .bind(project)
        .bind(&new.control)
        .bind(&new.measured)
        .bind(stored(shot[0])?)
        .bind(stored(shot[1])?)
        .bind(stored(shot[2])?)
        .bind(py_strip(&new.note))
        .bind(&user.id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let tolerance = profile(&ctx.pool, Some(project)).await?.control_tol_mm;
    let answer = control::check(shot, &known, tolerance)?;
    let mut details = Map::new();
    details.insert("project_id".into(), json!(project));
    details.insert("control".into(), json!(known.point_id));
    details.insert("check".into(), json!(answer.id));
    let history = audited(&mut change, &user, "control_check", ("survey_point", project), details).await?;
    Ok(change.done(Reply::json(&answer)?.created(), history, NO_EVENT))
}

// The thresholds of the workspace.

pub(crate) struct Thresholds {
    label: String,
    ratio: Option<i32>,
    /// In the order of [`COLUMNS`].
    sent: [Option<f64>; 4],
}

const COLUMNS: [&str; 4] = ["level_k_mm", "control_tol_mm", "coverage_min_pct", "angular_k_sec"];

impl Input for Thresholds {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Less than half a hundredth is stored as a zero, which Python then fails on.
        let above = |name, most| fields.get(name, number(0.01, most));
        let ratio = fields.get("traverse_min_ratio", whole(100, 10_000_000))?.optional();
        Ok(Self {
            label: fields.get("label", text(0, 255))?.or(String::new())?,
            ratio: ratio.and_then(|ratio| i32::try_from(ratio).ok()),
            sent: [
                above(COLUMNS[0], 1000.0)?.optional(),
                above(COLUMNS[1], 10_000.0)?.optional(),
                fields.get(COLUMNS[2], number(0.0, 100.0))?.optional(),
                above(COLUMNS[3], 3600.0)?.optional(),
            ],
        })
    }
}

#[derive(sqlx::FromRow)]
struct Kept {
    id: Id,
    label: String,
    source: String,
    traverse_min_ratio: Option<i32>,
    level_k_mm: Option<String>,
    control_tol_mm: Option<String>,
    coverage_min_pct: Option<String>,
    angular_k_sec: Option<String>,
}

const KEPT: &str = "SELECT id, label, source, traverse_min_ratio, level_k_mm::text AS level_k_mm, \
                    control_tol_mm::text AS control_tol_mm, coverage_min_pct::text AS coverage_min_pct, \
                    angular_k_sec::text AS angular_k_sec \
                    FROM oe_survey_profile WHERE project_id IS NOT DISTINCT FROM $1 ORDER BY created_at, id LIMIT 1 FOR UPDATE";

const NEW_PROFILE: &str = "INSERT INTO oe_survey_profile (id, created_at, updated_at, project_id, label, source, \
     traverse_min_ratio, level_k_mm, control_tol_mm, coverage_min_pct, angular_k_sec) \
     SELECT $1, t, t, $8, $2, 'user', $3, $4::text::numeric, $5::text::numeric, $6::text::numeric, \
     $7::text::numeric FROM clock_timestamp() t";

/// The thresholds as the audit log keeps them.
fn noted(label: &str, ratio: Option<i32>, values: [Option<f64>; 4]) -> Value {
    let mut fields = Map::new();
    fields.insert("label".into(), json!(label));
    fields.insert("traverse_min_ratio".into(), json!(ratio));
    for (name, value) in COLUMNS.into_iter().zip(values) {
        fields.insert(name.into(), json!(value));
    }
    Value::Object(fields)
}

/// The values of four numeric columns as `float`.
fn floats(values: &[Option<String>; 4]) -> Result<[Option<f64>; 4], Stop> {
    let mut read = [None; 4];
    for (read, value) in read.iter_mut().zip(values) {
        let Some(value) = value else { continue };
        let value = Num::read(value)?.ok_or(Stop::Forward("a stored number of another shape"))?.float()?;
        *read = Some(value);
    }
    Ok(read)
}

pub(crate) async fn put_default_profile(
    ctx: Ctx,
    user: Principal,
    new: Thresholds,
    change: Change,
) -> Result<Written, Stop> {
    put(ctx, user, new, change, None).await
}

pub(crate) async fn put_project_profile(
    ctx: Ctx,
    user: Principal,
    new: Thresholds,
    change: Change,
) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    put(ctx, user, new, change, Some(project)).await
}

/// The thresholds of a project, or of the workspace without one.
async fn put(
    ctx: Ctx,
    user: Principal,
    new: Thresholds,
    mut change: Change,
    project: Option<String>,
) -> Result<Written, Stop> {
    // The surveyor title may as well. Python knows it and words the refusal.
    if !ctx.holds(&user, "survey.confirm")? {
        return Err(MISSING);
    }
    let mut values: [Option<String>; 4] = Default::default();
    for (value, sent) in values.iter_mut().zip(new.sent) {
        *value = sent.map(|sent| Ok::<_, Stop>(Num::of_float(sent)?.round_even(2)?.to_string())).transpose()?;
    }
    let kept: Option<Kept> = sqlx::query_as(KEPT).bind(&project).fetch_optional(change.db()).await.map_err(failed)?;
    let (action, old) = if let Some(kept) = kept {
        let before = [kept.level_k_mm, kept.control_tol_mm, kept.coverage_min_pct, kept.angular_k_sec];
        let old = noted(&kept.label, kept.traverse_min_ratio, floats(&before)?);
        let mut update = Update::new(PROFILES);
        update.set("label", &kept.label, new.label.clone());
        update.set("source", &kept.source, "user".to_owned());
        update.set("traverse_min_ratio", &kept.traverse_min_ratio, new.ratio);
        for ((column, before), value) in COLUMNS.into_iter().zip(&before).zip(&values) {
            if before != value {
                update.put(column, value.clone(), "::text::numeric");
            }
        }
        update.run(&kept.id.0, change.db()).await?;
        ("update", old)
    } else {
        let mut query = sqlx::query(NEW_PROFILE).bind(new_id()).bind(&new.label).bind(new.ratio);
        for value in &values {
            query = query.bind(value);
        }
        query = query.bind(&project);
        query.execute(change.db()).await?;
        ("create", Value::Null)
    };
    let mut details = Map::new();
    details.insert("old".into(), old);
    details.insert("new".into(), noted(&new.label, new.ratio, new.sent));
    let nobody = "00000000-0000-0000-0000-000000000000";
    let history =
        audited(&mut change, &user, action, ("survey_profile", project.as_deref().unwrap_or(nobody)), details).await?;
    let [level_k_mm, control_tol_mm, coverage_min_pct, angular_k_sec] =
        floats(&values)?.map(|value| value.map(Fraction));
    let reply = Reply::json(&Profile {
        label: new.label,
        traverse_min_ratio: new.ratio,
        level_k_mm,
        control_tol_mm,
        coverage_min_pct,
        angular_k_sec,
        scope: if project.is_some() { "project" } else { "workspace" },
        source: "user".to_owned(),
    })?;
    Ok(change.done(reply, history, NO_EVENT))
}

// A field book as text.

pub(crate) struct BookText(String);

impl Input for BookText {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // A book has at most 500 rows. Whoever sends more than this is served by Python.
        Ok(Self(fields.get("text", text(1, 200_000))?.required()?))
    }
}

const BOOK_COLUMNS: [&str; 11] =
    ["station", "bs", "fs", "face_l", "face_r", "dist_mode", "distance", "zenith", "hi", "ht", "note"];

/// What `str.splitlines` splits at and a line feed is not.
const OTHER_BREAKS: [char; 9] =
    ['\r', '\u{b}', '\u{c}', '\u{1c}', '\u{1d}', '\u{1e}', '\u{85}', '\u{2028}', '\u{2029}'];

/// `float(text)` of a plain number.
fn coordinate(text: &str) -> Option<Value> {
    let digits = text.strip_prefix('-').unwrap_or(text);
    let simple = digits.starts_with(|c: char| c.is_ascii_digit())
        && digits.ends_with(|c: char| c.is_ascii_digit())
        && digits.bytes().all(|b| b.is_ascii_digit() || b == b'.');
    if !simple {
        return None;
    }
    text.parse::<f64>().ok().filter(|number| plain(*number)).map(Value::from)
}

/// `parse_book_csv`, or nothing where the text needs a closer look.
fn parse_book(text: &str) -> Option<Map<String, Value>> {
    let text = text.replace("\r\n", "\n");
    if text.contains(OTHER_BREAKS) || text.contains('"') {
        return None;
    }
    let mut book = Map::new();
    for (name, value) in [("name", ""), ("shape", "loop"), ("angle_unit", "dms"), ("angle_mode", "right")] {
        book.insert(name.into(), json!(value));
    }
    let mut columns: Option<Vec<&str>> = None;
    let mut rows = Vec::new();
    for line in text.split('\n') {
        let Some(header) = line.strip_prefix('#') else {
            if py_strip(line).is_empty() {
                continue;
            }
            let Some(columns) = &columns else {
                let names: Vec<&str> = line.split(',').collect();
                // Python lets the last of two columns with one name count, also where a row ends before it.
                if names.iter().enumerate().any(|(at, name)| names[..at].contains(name)) {
                    return None;
                }
                columns = Some(names);
                continue;
            };
            let cells: Vec<&str> = line.split(',').collect();
            let cell = |name: &str| columns.iter().zip(&cells).find(|(column, _)| **column == name);
            let row = BOOK_COLUMNS.map(|name| {
                let text = cell(name).map_or("", |(_, cell)| py_strip(cell));
                (name.to_owned(), json!(text))
            });
            rows.push(Value::Object(row.into_iter().collect()));
            continue;
        };
        let parts: Vec<&str> = header.split(',').map(py_strip).collect();
        let (key, rest) = parts.split_first()?;
        if !key.is_ascii() {
            return None;
        }
        let name = key.to_ascii_lowercase();
        match (name.as_str(), rest) {
            ("start" | "end", [station, e, n, ..]) => {
                let point = json!({"station_id": station, "e": coordinate(e)?, "n": coordinate(n)?});
                book.insert(name.clone(), point);
            }
            ("backsight", [station, azimuth, ..]) => {
                book.insert("backsight_id".into(), json!(station));
                book.insert("backsight_azimuth".into(), json!(azimuth));
            }
            (_, [first, ..]) => {
                book.insert(name.clone(), json!(first));
            }
            (_, []) => {}
        }
    }
    book.insert("rows".into(), Value::Array(rows));
    Some(book)
}

pub(crate) async fn parse_field_book(_: Ctx, _: Principal, book: BookText, change: Change) -> Result<Written, Stop> {
    let book = parse_book(&book.0).ok_or(Stop::Forward("a field book in another spelling"))?;
    Ok(change.done(Reply::json(&book)?, NO_HISTORY, NO_EVENT))
}

// A site grid fitted to its common points.

pub(crate) struct Common {
    point_id: String,
    site: (f64, f64),
    grid: (f64, f64),
    used: bool,
}

pub(crate) struct CommonPoints(Vec<Common>);

fn common(value: &Value) -> Option<Common> {
    let fields = Fields::of(value)?;
    let place = |name| fields.get(name, number(-1e9, 1e9)).ok()?.required().ok();
    Some(Common {
        point_id: fields.get("point_id", text(1, 64)).ok()?.required().ok()?,
        site: (place("x")?, place("y")?),
        grid: (place("e")?, place("n")?),
        used: fields.get("use", flag).ok()?.or(true).ok()?,
    })
}

impl Input for CommonPoints {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("points", list(0, 200, common))?.required()?))
    }
}

/// `sum(values)` of Python 3.12, which carries the error of each step along.
fn sum(values: impl Iterator<Item = f64>) -> f64 {
    let (mut total, mut lost) = (0.0_f64, 0.0_f64);
    for value in values {
        let next = total + value;
        lost += if total.abs() >= value.abs() { (total - next) + value } else { (value - next) + total };
        total = next;
    }
    if lost != 0.0 && lost.is_finite() { total + lost } else { total }
}

/// `round(value, places)`. Python measures lengths with another `hypot`, so an edge is left to it.
fn rounded(value: f64, places: i32) -> Result<f64, Stop> {
    let steps = (value * 10_f64.powi(places)).abs();
    let near_edge = (steps.fract() - 0.5).abs() < 1e-3;
    let text = format!("{value:.*}", usize::try_from(places).unwrap_or_default());
    let rounded: f64 = text.parse().unwrap_or(f64::NAN);
    if steps < 1e12 && !near_edge && (rounded == 0.0 || plain(rounded)) {
        Ok(rounded)
    } else {
        Err(Stop::Forward("a number on the edge of its rounding"))
    }
}

#[derive(Serialize)]
struct Residual {
    point_id: String,
    de_mm: f64,
    dn_mm: f64,
    r_mm: f64,
    used: bool,
}

#[derive(Serialize)]
struct Solution {
    scale: f64,
    scale_ppm: f64,
    rotation_deg: f64,
    te: f64,
    tn: f64,
    rms_mm: f64,
    fitted: usize,
    residuals: Vec<Residual>,
}

/// `solve_helmert`, a similarity transform by least squares.
fn solve(points: Vec<Common>) -> Result<Solution, Stop> {
    let fit: Vec<&Common> = points.iter().filter(|point| point.used).collect();
    let fitted = fit.len();
    if fitted < 2 {
        return Err(MISSING);
    }
    let count = fitted as f64;
    let mean = |of: fn(&Common) -> f64| sum(fit.iter().map(|point| of(point))) / count;
    let site = (mean(|point| point.site.0), mean(|point| point.site.1));
    let grid = (mean(|point| point.grid.0), mean(|point| point.grid.1));
    let (mut spread, mut along, mut across) = (0.0, 0.0, 0.0);
    for point in &fit {
        let (x, y) = (point.site.0 - site.0, point.site.1 - site.1);
        let (e, n) = (point.grid.0 - grid.0, point.grid.1 - grid.1);
        spread += x * x + y * y;
        along += x * e + y * n;
        across += x * n - y * e;
    }
    if spread < 1e-12 {
        return Err(MISSING);
    }
    let (a, b) = (along / spread, across / spread);
    let te = grid.0 - (a * site.0 - b * site.1);
    let tn = grid.1 - (b * site.0 + a * site.1);
    let scale = a.hypot(b);
    let mut residuals = Vec::with_capacity(points.len());
    let mut squares = 0.0;
    for Common { point_id, site: (x, y), grid: (e, n), used } in points {
        let de = (e - (a * x - b * y + te)) * 1000.0;
        let dn = (n - (b * x + a * y + tn)) * 1000.0;
        if used {
            squares += de * de + dn * dn;
        }
        let r_mm = rounded(de.hypot(dn), 2)?;
        residuals.push(Residual { point_id, de_mm: rounded(de, 2)?, dn_mm: rounded(dn, 2)?, r_mm, used });
    }
    Ok(Solution {
        scale: rounded(scale, 10)?,
        scale_ppm: rounded((scale - 1.0) * 1e6, 2)?,
        rotation_deg: rounded(b.atan2(a).to_degrees(), 6)?,
        te: rounded(te, 4)?,
        tn: rounded(tn, 4)?,
        rms_mm: if fitted > 2 { rounded((squares / count).sqrt(), 2)? } else { 0.0 },
        fitted,
        residuals,
    })
}

pub(crate) async fn solve_local_grid(
    _: Ctx,
    _: Principal,
    points: CommonPoints,
    change: Change,
) -> Result<Written, Stop> {
    let reply = Reply::json(&solve(points.0)?)?;
    Ok(change.done(reply, NO_HISTORY, NO_EVENT))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sums_like_python() {
        assert_eq!(sum([0.1; 10].into_iter()), 1.0);
        assert_eq!(sum([1e16, 1.0, -1e16].into_iter()), 1.0);
        assert_eq!(sum(std::iter::empty()), 0.0);
    }

    #[test]
    fn a_field_book() {
        let book =
            parse_book("#Name, Loop 1\r\n#start,A,1,-2.50\n#backsight,B,10.3000\nstation,fs,note\n\nA, B\nB,C, x,y")
                .unwrap();
        assert_eq!(book["name"], "Loop 1");
        assert_eq!(book["start"], json!({"station_id": "A", "e": 1.0, "n": -2.5}));
        assert_eq!(book["backsight_azimuth"], "10.3000");
        let shown = |at: usize, name: &str| book["rows"][at][name].clone();
        assert_eq!([shown(0, "fs"), shown(0, "note"), shown(0, "bs"), shown(1, "note")], ["B", "", "", "x"]);
        for other in ["#start,A,x,1", "station\n\"A\"", "a\rb", "#Ü,1"] {
            assert!(parse_book(other).is_none(), "{other}");
        }
    }

    #[test]
    fn a_shifted_grid() {
        let point = |name: &str, x: f64, y: f64| Common {
            point_id: name.to_owned(),
            site: (x, y),
            grid: (x + 1000.0, y + 2000.0),
            used: true,
        };
        let solved = solve(vec![point("a", 0.0, 0.0), point("b", 100.0, 0.0), point("c", 0.0, 50.0)]).unwrap();
        assert_eq!((solved.scale, solved.rotation_deg, solved.te, solved.tn), (1.0, 0.0, 1000.0, 2000.0));
        assert!(solve(vec![point("a", 0.0, 0.0)]).is_err());
        assert!(rounded(0.125, 2).is_err() && rounded(0.12, 2).unwrap() == 0.12);
    }
}

const CONFIRM: &str = concat!(
    "UPDATE oe_survey_project_crs SET confirmed_by = $2, confirmed_at = clock_timestamp(), \
     updated_at = clock_timestamp() WHERE project_id = $1 RETURNING project_id, horizontal_epsg, horizontal_name, \
     vertical_mode, vertical_epsg, is_local_grid, local_origin_e::float8 AS local_origin_e, \
     local_origin_n::float8 AS local_origin_n, local_rotation_deg::float8 AS local_rotation_deg, \
     local_scale_factor::float8 AS local_scale_factor, source, detected_confidence::float8 AS detected_confidence, \
     confirmed_by, ",
    moment!("confirmed_at"),
    " AS confirmed_at"
);

#[derive(Serialize, sqlx::FromRow)]
struct System {
    project_id: String,
    horizontal_epsg: Option<i32>,
    horizontal_name: String,
    vertical_mode: String,
    vertical_epsg: Option<i32>,
    is_local_grid: bool,
    local_origin_e: Option<f64>,
    local_origin_n: Option<f64>,
    local_rotation_deg: Option<f64>,
    local_scale_factor: Option<f64>,
    source: String,
    detected_confidence: Option<f64>,
    confirmed_by: Option<String>,
    confirmed_at: Option<String>,
}

/// Says that the caller has checked the coordinate system of the project. Nothing of it is changed.
pub(crate) async fn confirm_crs(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    // The surveyor title may as well. Python knows it and words the refusal.
    if !ctx.holds(&user, "survey.confirm")? {
        return Err(MISSING);
    }
    let row: Option<System> =
        sqlx::query_as(CONFIRM).bind(&project).bind(&user.id).fetch_optional(change.db()).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python words the refusal of a project with no system"))?;
    let mut details = Map::new();
    let new = serde_json::to_value(&row).map_err(|_| Stop::Forward("a figure that JSON cannot hold"))?;
    details.insert("new".into(), new);
    let history = audited(&mut change, &user, "approve", ("survey_project_crs", &project), details).await?;
    Ok(change.done(Reply::json(&row)?, history, NO_EVENT))
}
