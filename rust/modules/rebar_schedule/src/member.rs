//! One reinforced member: the page with its bars, cutting list, ties, drawing, inspections and findings,
//! and the writes that answer with that page. Python keeps no history of them and publishes no event.

use std::cmp::Ordering;
use std::collections::{HashMap, HashSet};

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Outcome, Principal, Reply, Rule, Stop, Update, Written, ask,
    body::{amount, id, list, stripped, whole},
    json, new_id,
    num::Num,
    projects,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value, json as value};
use sqlx::PgConnection;

use crate::bar::{number, within};
use crate::bbs::{self, Entry, Total, bars};
use crate::options::Inspection;

const SILENT: (History, Events) =
    (History::Silent("bar schedules have no history"), Events::Silent("and publish no event"));
const GONE: Stop = Stop::Forward("no such member or bar");
const TAKEN: Stop = Stop::Forward("Python words this refusal");
const SHAPE: Stop = Stop::Forward("a stored member value of another shape");

/// A member with its decimals and JSON columns as text.
#[derive(Clone, sqlx::FromRow)]
pub(crate) struct Member {
    id: Id,
    project_id: Id,
    name: String,
    sheet_id: Option<Id>,
    drawing_number: Option<String>,
    drawing_revision: Option<String>,
    width_mm: Option<String>,
    depth_mm: Option<String>,
    length_mm: Option<String>,
    cover_mm: Option<String>,
    tie_zones: String,
    ties: String,
    lap_note: Option<String>,
    inspection_ids: String,
}

macro_rules! members {
    ($tail:literal) => {
        concat!(
            "SELECT id, project_id, name, sheet_id, drawing_number, drawing_revision, width_mm::text AS width_mm, ",
            "depth_mm::text AS depth_mm, length_mm::text AS length_mm, cover_mm::text AS cover_mm, ",
            "tie_zones::text AS tie_zones, ties::text AS ties, lap_note, inspection_ids::text AS inspection_ids ",
            "FROM oe_rebar_member ",
            $tail
        )
    };
}

#[derive(Serialize)]
struct Zone {
    length_mm: String,
    spacing_mm: String,
}

#[derive(Serialize)]
struct Tie {
    bar_mark: String,
    per_set: i64,
}

#[derive(Serialize)]
struct Shown {
    id: Id,
    project_id: Id,
    name: String,
    sheet_id: Option<Id>,
    width_mm: Option<String>,
    depth_mm: Option<String>,
    length_mm: Option<String>,
    cover_mm: Option<String>,
    tie_zones: Vec<Zone>,
    ties: Vec<Tie>,
    lap_note: Option<String>,
    inspection_ids: Vec<String>,
}

#[derive(Serialize)]
struct Cut {
    diameter_mm: String,
    steel_grade: Option<String>,
    cut_length_mm: String,
    bar_marks: Vec<String>,
    pieces: i64,
    total_length_m: Num,
    weight_kg: Num,
}

#[derive(Serialize)]
struct ZoneLayout {
    length_mm: String,
    spacing_mm: String,
    spaces: i64,
    even: bool,
    actual_spacing_mm: String,
}

#[derive(Serialize)]
struct Layout {
    zones: Vec<ZoneLayout>,
    tie_count: i64,
    total_length_mm: Num,
}

#[derive(Serialize, Clone)]
struct Check {
    bar_mark: String,
    per_set: i64,
    expected: i64,
    scheduled: i64,
    difference: i64,
}

#[derive(Serialize)]
struct Drawing {
    state: &'static str,
    number: Option<String>,
    revision: Option<String>,
    title: Option<String>,
    document_id: Option<String>,
    current_revision: Option<String>,
    current_sheet_id: Option<Id>,
}

#[derive(Serialize)]
struct Finding {
    rule_id: &'static str,
    severity: &'static str,
    message: String,
    details: Value,
}

#[derive(Serialize)]
pub(crate) struct Page {
    name: String,
    member: Option<Shown>,
    bars: Vec<Entry>,
    candidates: Vec<Entry>,
    cutting_list: Vec<Cut>,
    totals_by_diameter: Vec<Total>,
    total_weight_kg: Num,
    layout: Option<Layout>,
    tie_checks: Vec<Check>,
    drawing: Option<Drawing>,
    inspections: Vec<Inspection>,
    findings: Vec<Finding>,
}

/// `f"{value.normalize():f}"`
fn plain(number: &str) -> String {
    if number.contains('.') { number.trim_end_matches('0').trim_end_matches('.').to_owned() } else { number.to_owned() }
}

fn parsed(text: &str) -> Result<Value, Stop> {
    serde_json::from_str(text).map_err(|_| SHAPE)
}

fn items(text: &str) -> Result<Vec<Value>, Stop> {
    match parsed(text)? {
        Value::Array(items) => Ok(items),
        _ => Err(SHAPE),
    }
}

/// A `Decimal10_1` of a stored JSON value.
fn size(value: &Value) -> Result<String, Stop> {
    amount(value).filter(|number| number.places() <= 1).map(|number| number.to_string()).ok_or(SHAPE)
}

fn zones(member: &Member) -> Result<Vec<Zone>, Stop> {
    items(&member.tie_zones)?
        .iter()
        .map(|zone| Ok(Zone { length_mm: size(&zone["length_mm"])?, spacing_mm: size(&zone["spacing_mm"])? }))
        .collect()
}

fn layout(zones: &[Zone]) -> Result<Option<Layout>, Stop> {
    if zones.is_empty() {
        return Ok(None);
    }
    let mut rows = Vec::with_capacity(zones.len());
    let (mut spaces_in_all, mut total) = (0, Num::ZERO);
    for zone in zones {
        let (length, spacing) = (bbs::decimal(&zone.length_mm)?, bbs::decimal(&zone.spacing_mm)?);
        if !length.is_positive() || !spacing.is_positive() {
            return Err(SHAPE);
        }
        let exact = length.over(spacing)?;
        let mut whole = exact.round_down(0)?;
        let even = exact.compare(whole)? == Ordering::Equal;
        if !even {
            whole = whole.plus(Num::ONE)?;
        }
        let spaces: i64 = whole.to_string().parse().map_err(|_| SHAPE)?;
        spaces_in_all += spaces;
        total = total.plus(length)?;
        rows.push(ZoneLayout {
            length_mm: zone.length_mm.clone(),
            spacing_mm: zone.spacing_mm.clone(),
            spaces,
            even,
            actual_spacing_mm: length.over(whole)?.round(1)?.to_string(),
        });
    }
    Ok(Some(Layout { zones: rows, tie_count: spaces_in_all + 1, total_length_mm: total }))
}

/// Pieces to cut by diameter, grade and cut length, longest first within a diameter.
fn cutting_list(bars: &[Entry]) -> Result<Vec<Cut>, Stop> {
    let mut found: Vec<(Num, String, Num, Cut)> = Vec::new();
    for bar in bars {
        let diameter = plain(&bar.diameter_mm);
        let (size, length) = (bbs::decimal(&diameter)?, bbs::decimal(&bar.cut_length_mm)?);
        let grade = bar.steel_grade.clone().unwrap_or_default();
        let (mut at, mut known) = (found.len(), false);
        for (index, (other_size, other_grade, other_length, _)) in found.iter().enumerate() {
            let order = size.compare(*other_size)?.then_with(|| grade.cmp(other_grade));
            let order = order.then(other_length.compare(length)?);
            if order != Ordering::Greater {
                (at, known) = (index, order == Ordering::Equal);
                break;
            }
        }
        if !known {
            let cut = Cut {
                diameter_mm: diameter,
                steel_grade: Some(grade.clone()).filter(|grade| !grade.is_empty()),
                cut_length_mm: bar.cut_length_mm.clone(),
                bar_marks: Vec::new(),
                pieces: 0,
                total_length_m: Num::ZERO,
                weight_kg: Num::ZERO,
            };
            found.insert(at, (size, grade, length, cut));
        }
        let cut = &mut found[at].3;
        cut.bar_marks.push(bar.bar_mark.clone());
        cut.pieces += i64::from(bar.members_count) * i64::from(bar.bars_per_member);
        cut.total_length_m = cut.total_length_m.plus(bbs::decimal(&bar.total_length_m)?)?;
        cut.weight_kg = cut.weight_kg.plus(bbs::decimal(&bar.weight_kg)?)?;
    }
    Ok(found.into_iter().map(|row| row.3).collect())
}

#[derive(sqlx::FromRow)]
struct Sheet {
    sheet_number: Option<String>,
    sheet_title: Option<String>,
    revision: Option<String>,
    document_id: Option<String>,
    is_current: bool,
}

async fn drawing(db: &mut PgConnection, row: &Member) -> Result<Drawing, Stop> {
    let mut out = Drawing {
        state: "unlinked",
        number: row.drawing_number.clone(),
        revision: row.drawing_revision.clone(),
        title: None,
        document_id: None,
        current_revision: None,
        current_sheet_id: None,
    };
    let Some(sheet_id) = &row.sheet_id else { return Ok(out) };
    let sheet: Option<Sheet> = sqlx::query_as(
        "SELECT sheet_number, sheet_title, revision, NULLIF(document_id::text, '') AS document_id, is_current \
         FROM oe_documents_sheet WHERE id = $1 AND project_id = $2",
    )
    .bind(&sheet_id.0)
    .bind(&row.project_id.0)
    .fetch_optional(&mut *db)
    .await?;
    let Some(sheet) = sheet else {
        out.state = "missing";
        return Ok(out);
    };
    let current: Option<(String, Option<String>)> = if sheet.is_current {
        Some((sheet_id.0.clone(), sheet.revision.clone()))
    } else {
        sqlx::query_as(
            "SELECT id::text, revision FROM oe_documents_sheet \
             WHERE project_id = $1 AND sheet_number IS NOT DISTINCT FROM $2 AND is_current ORDER BY id LIMIT 1",
        )
        .bind(&row.project_id.0)
        .bind(&sheet.sheet_number)
        .fetch_optional(&mut *db)
        .await?
    };
    let same =
        sheet.is_current && sheet.revision.as_deref().unwrap_or("") == row.drawing_revision.as_deref().unwrap_or("");
    out.state = if same { "current" } else { "changed" };
    out.title = sheet.sheet_title;
    out.document_id = sheet.document_id;
    if let Some((id, revision)) = current {
        out.current_sheet_id = Some(Id(id));
        out.current_revision = revision;
    }
    Ok(out)
}

/// The failed results of the rule set `rebar_member`, in the order of its rules.
fn findings(
    length: Option<&str>,
    layout: Option<&Layout>,
    checks: &[Check],
    drawing: &Drawing,
) -> Result<Vec<Finding>, Stop> {
    let mut found = Vec::new();
    let mut add = |rule_id: &'static str, message: String, details: Value| {
        found.push(Finding { rule_id, severity: "warning", message, details });
    };
    for check in checks.iter().filter(|check| check.difference != 0) {
        let word = if check.difference < 0 { "missing" } else { "too many" };
        let message = format!(
            "Tie {}: the zones need {} per member, the schedule has {}, {} {word}",
            check.bar_mark,
            check.expected,
            check.scheduled,
            check.difference.abs()
        );
        add("rebar_member.tie_count_matches_zones", message, serde_json::to_value(check).map_err(|_| SHAPE)?);
    }
    for (index, zone) in layout.into_iter().flat_map(|layout| &layout.zones).enumerate() {
        if zone.even {
            continue;
        }
        let number = index + 1;
        let (length, spacing) = (plain(&zone.length_mm), plain(&zone.spacing_mm));
        let actual = plain(&zone.actual_spacing_mm);
        let message = format!(
            "Zone {number}: {length} mm is not a multiple of {spacing} mm; counted as {} spaces of {actual} mm",
            zone.spaces
        );
        let details = value!({"zone": number, "length_mm": length, "spacing_mm": spacing, "spaces": zone.spaces,
            "even": false, "actual_spacing_mm": actual});
        add("rebar_member.zones_divide_evenly", message, details);
    }
    if let (Some(layout), Some(length)) = (layout, length) {
        let length = bbs::decimal(length)?;
        if layout.total_length_mm.compare(length)? != Ordering::Equal {
            let (zones, length) = (plain(&layout.total_length_mm.to_string()), plain(&length.to_string()));
            add(
                "rebar_member.zones_cover_height",
                format!("The tie zones add up to {zones} mm, the member is {length} mm long"),
                value!({"zones_mm": zones, "length_mm": length}),
            );
        }
    }
    if drawing.state == "changed" {
        let or_dash = |text: &Option<String>| text.clone().filter(|text| !text.is_empty()).unwrap_or("-".into());
        let message = format!(
            "Drawing {} has changed: the member uses revision {}, current is {}",
            or_dash(&drawing.number),
            or_dash(&drawing.revision),
            or_dash(&drawing.current_revision)
        );
        let details = value!({"number": drawing.number, "revision": drawing.revision,
            "current_revision": drawing.current_revision});
        add("rebar_member.drawing_current", message, details);
    }
    Ok(found)
}

/// `RebarMemberService.page`.
async fn page(ctx: &Ctx, db: &mut PgConnection, project: &str, row: Option<&Member>, name: &str) -> Result<Page, Stop> {
    let candidates: Vec<Entry> = sqlx::query_as(bars!(
        "WHERE project_id = $1 AND member_id IS NULL AND lower(trim(member)) = $2 ORDER BY bar_mark, id"
    ))
    .bind(project)
    .bind(py_strip(name).to_lowercase())
    .fetch_all(&mut *db)
    .await?;
    let linked: Vec<Entry> = match row {
        Some(row) => {
            sqlx::query_as(bars!("WHERE member_id = $1 ORDER BY bar_mark, id"))
                .bind(&row.id.0)
                .fetch_all(&mut *db)
                .await?
        }
        None => Vec::new(),
    };
    let (totals_by_diameter, total_weight_kg) = bbs::totals(&linked)?;
    let mut out = Page {
        name: name.to_owned(),
        member: None,
        cutting_list: cutting_list(&linked)?,
        bars: linked,
        candidates,
        totals_by_diameter,
        total_weight_kg,
        layout: None,
        tie_checks: Vec::new(),
        drawing: None,
        inspections: Vec::new(),
        findings: Vec::new(),
    };
    let Some(row) = row else { return Ok(out) };
    // A pack that adds, replaces or switches off a rule of the set leaves it to Python.
    ctx.state.runs_as_shipped("rebar_member")?;

    let zones = zones(row)?;
    let layout = layout(&zones)?;
    let stored = items(&row.ties)?;
    let mut ties = Vec::with_capacity(stored.len());
    for tie in &stored {
        let mark = tie["bar_mark"].as_str().ok_or(SHAPE)?.to_owned();
        let per_set = tie.get("per_set").map(|per_set| per_set.as_i64().ok_or(SHAPE)).transpose()?;
        // Python reads the key of the stored value, and fails without it once there are zones.
        if per_set.is_none() && layout.is_some() {
            return Err(SHAPE);
        }
        ties.push(Tie { bar_mark: mark, per_set: per_set.unwrap_or(1) });
    }
    if let Some(layout) = &layout {
        let scheduled: HashMap<&str, i64> =
            out.bars.iter().map(|bar| (bar.bar_mark.as_str(), i64::from(bar.bars_per_member))).collect();
        for tie in &ties {
            let expected = layout.tie_count * tie.per_set;
            let held = scheduled.get(tie.bar_mark.as_str()).copied().unwrap_or(0);
            out.tie_checks.push(Check {
                bar_mark: tie.bar_mark.clone(),
                per_set: tie.per_set,
                expected,
                scheduled: held,
                difference: held - expected,
            });
        }
    }
    let inspection_ids: Vec<String> = items(&row.inspection_ids)?
        .iter()
        .map(|id| id.as_str().map(str::to_owned).ok_or(SHAPE))
        .collect::<Result<_, _>>()?;
    let drawing = drawing(db, row).await?;
    if !inspection_ids.is_empty() {
        out.inspections = sqlx::query_as(
            "SELECT id, inspection_number, title, status, result, performed_at FROM oe_cc_inspection \
             WHERE project_id = $1 AND id = ANY($2) ORDER BY inspection_number DESC, id LIMIT 1000",
        )
        .bind(project)
        .bind(&inspection_ids)
        .fetch_all(&mut *db)
        .await?;
    }
    out.findings = findings(row.length_mm.as_deref(), layout.as_ref(), &out.tie_checks, &drawing)?;
    out.layout = layout;
    out.drawing = Some(drawing);
    out.member = Some(Shown {
        id: Id(row.id.0.clone()),
        project_id: Id(row.project_id.0.clone()),
        name: row.name.clone(),
        sheet_id: row.sheet_id.as_ref().map(|id| Id(id.0.clone())),
        width_mm: row.width_mm.clone(),
        depth_mm: row.depth_mm.clone(),
        length_mm: row.length_mm.clone(),
        cover_mm: row.cover_mm.clone(),
        tie_zones: zones,
        ties,
        lap_note: row.lap_note.clone(),
        inspection_ids,
    });
    Ok(out)
}

struct Asked<'a> {
    member: Option<&'a str>,
    name: Option<&'a str>,
}

fn asked(ctx: &Ctx) -> Result<Asked<'_>, Stop> {
    let name = ctx.query("name");
    if name.is_some_and(|name| !(1..=120).contains(&name.chars().count())) {
        return Err(Stop::Forward("a name Python refuses"));
    }
    Ok(Asked { member: ask::id(ctx, "member_id")?, name })
}

pub(crate) fn query(ctx: &Ctx) -> Result<(), Stop> {
    asked(ctx).map(drop)
}

pub(crate) async fn read(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let asked = asked(&ctx)?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    if let Some(member) = asked.member {
        let row: Option<Member> =
            sqlx::query_as(members!("WHERE id = $1")).bind(member).fetch_optional(&mut *db).await.map_err(failed)?;
        let row = row.filter(|row| row.project_id.0 == project).ok_or(GONE)?;
        return Reply::json(&page(&ctx, &mut db, project, Some(&row), &row.name).await?);
    }
    let name = py_strip(asked.name.unwrap_or_default());
    if name.is_empty() {
        return Err(Stop::Forward("neither a member nor a name"));
    }
    let row: Option<Member> = sqlx::query_as(members!(
        "WHERE project_id = $1 AND lower(name) = $2 ORDER BY CASE WHEN name = $3 THEN 0 ELSE 1 END, name, id LIMIT 1"
    ))
    .bind(project)
    .bind(name.to_lowercase())
    .bind(name)
    .fetch_optional(&mut *db)
    .await
    .map_err(failed)?;
    Reply::json(&page(&ctx, &mut db, project, row.as_ref(), name).await?)
}

type Sent<T> = Option<Option<T>>;

fn positive(number: Num) -> bool {
    number.is_positive()
}

fn not_negative(number: Num) -> bool {
    !number.is_negative()
}

fn zone(value: &Value) -> Option<Zone> {
    let fields = Fields::of(value)?;
    let size = |name: &str, ok: fn(Num) -> bool| {
        let held = fields.get(name, within(10, 1, ok)).ok()?.required().ok()?;
        Some(held)
    };
    let length = size("length_mm", positive)?;
    let spacing = size("spacing_mm", positive)?;
    let in_range = |number: Num, least: u128, most: u128| {
        number.compare(Num::new(least, 0)).is_ok_and(Ordering::is_ge)
            && number.compare(Num::new(most, 0)).is_ok_and(Ordering::is_le)
    };
    (in_range(length, 0, 1_000_000) && in_range(spacing, 10, 100_000))
        .then(|| Zone { length_mm: length.to_string(), spacing_mm: spacing.to_string() })
}

/// A tie as sent, with `per_set` left out when it was.
fn tie(value: &Value) -> Option<(String, Option<i64>)> {
    let fields = Fields::of(value)?;
    let mark = fields.get("bar_mark", stripped(1, 32)).ok()?.required().ok()?;
    let per_set = match fields.get("per_set", whole(1, 100)).ok()?.sent() {
        Some(None) => return None,
        sent => sent.flatten(),
    };
    Some((mark, per_set))
}

pub struct Given {
    name: Sent<String>,
    sheet_id: Sent<String>,
    sizes: [Sent<Num>; 4],
    lap_note: Sent<String>,
    tie_zones: Sent<Vec<Zone>>,
    ties: Sent<Vec<(String, Option<i64>)>>,
    inspection_ids: Sent<Vec<String>>,
}

const SIZES: [&str; 4] = ["width_mm", "depth_mm", "length_mm", "cover_mm"];

impl Input for Given {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let size = |name: &str, ok: fn(Num) -> bool| Ok::<_, Stop>(fields.get(name, within(10, 1, ok))?.sent());
        Ok(Self {
            name: fields.get("name", stripped(1, 120))?.sent(),
            sheet_id: fields.get("sheet_id", id)?.sent(),
            sizes: [
                size(SIZES[0], positive)?,
                size(SIZES[1], positive)?,
                size(SIZES[2], positive)?,
                size(SIZES[3], not_negative)?,
            ],
            lap_note: fields.get("lap_note", stripped(0, 2000))?.sent(),
            tie_zones: fields.get("tie_zones", list(0, 50, zone))?.sent(),
            ties: fields.get("ties", list(0, 50, tie))?.sent(),
            inspection_ids: fields.get("inspection_ids", list(0, 200, id))?.sent(),
        })
    }
}

pub struct New {
    project: String,
    entries: Vec<String>,
    given: Given,
}

impl Input for New {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.get("name", stripped(1, 120))?.required()?;
        // Lists with a default refuse a `null`.
        fields.get("tie_zones", list(0, 50, zone))?.or(Vec::new())?;
        fields.get("ties", list(0, 50, tie))?.or(Vec::new())?;
        fields.get("inspection_ids", list(0, 200, id))?.or(Vec::new())?;
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            entries: fields.get("entry_ids", list(0, 1000, id))?.or(Vec::new())?,
            given: Given::read(ctx, fields)?,
        })
    }
}

pub struct Bars(Vec<String>);

impl Input for Bars {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("entry_ids", list(1, 1000, id))?.required()?))
    }
}

fn stored<T: Serialize>(items: &[T]) -> Result<Value, Stop> {
    serde_json::to_value(items).map_err(|_| SHAPE)
}

fn ties_of(sent: Vec<(String, Option<i64>)>, default: Option<i64>) -> Value {
    let tie = |(mark, per_set): (String, Option<i64>)| {
        let mut held = Map::new();
        held.insert("bar_mark".into(), mark.into());
        if let Some(per_set) = per_set.or(default) {
            held.insert("per_set".into(), per_set.into());
        }
        Value::Object(held)
    };
    Value::Array(sent.into_iter().map(tie).collect())
}

/// `_apply`: the sent fields onto the row, with the sheet and the inspections of its project.
async fn apply(
    db: &mut PgConnection,
    row: &mut Member,
    given: Given,
    default_per_set: Option<i64>,
) -> Result<(), Stop> {
    if let Some(sheet_id) = given.sheet_id {
        let sheet: Option<(Option<String>, Option<String>)> = match &sheet_id {
            Some(sheet_id) => Some(
                sqlx::query_as(
                    "SELECT sheet_number, revision FROM oe_documents_sheet WHERE id = $1 AND project_id = $2",
                )
                .bind(sheet_id)
                .bind(&row.project_id.0)
                .fetch_optional(&mut *db)
                .await?
                .ok_or(TAKEN)?,
            ),
            None => None,
        };
        row.sheet_id = sheet_id.map(Id);
        (row.drawing_number, row.drawing_revision) = sheet.unwrap_or_default();
    }
    if let Some(ids) = given.inspection_ids {
        let mut seen = HashSet::new();
        let ids: Vec<String> = ids.unwrap_or_default().into_iter().filter(|id| seen.insert(id.clone())).collect();
        if !ids.is_empty() {
            let known: i64 =
                sqlx::query_scalar("SELECT count(*) FROM oe_cc_inspection WHERE project_id = $1 AND id = ANY($2)")
                    .bind(&row.project_id.0)
                    .bind(&ids)
                    .fetch_one(&mut *db)
                    .await?;
            if usize::try_from(known).ok() != Some(ids.len()) {
                return Err(TAKEN);
            }
        }
        row.inspection_ids = json::dumps(&stored(&ids)?);
    }
    let [width, depth, length, cover] = given.sizes;
    for (held, sent) in [
        (&mut row.width_mm, width),
        (&mut row.depth_mm, depth),
        (&mut row.length_mm, length),
        (&mut row.cover_mm, cover),
    ] {
        if let Some(sent) = sent {
            *held = sent.map(|number| number.to_string());
        }
    }
    if let Some(note) = given.lap_note {
        row.lap_note = note;
    }
    if let Some(Some(name)) = given.name {
        row.name = name;
    }
    if let Some(Some(zones)) = given.tie_zones {
        row.tie_zones = json::dumps(&stored(&zones)?);
    }
    if let Some(Some(ties)) = given.ties {
        row.ties = json::dumps(&ties_of(ties, default_per_set));
    }
    Ok(())
}

/// Attach schedule bars of the project to the member; a bar of another member refuses the request.
async fn link(db: &mut PgConnection, row: &Member, entries: &[String]) -> Result<(), Stop> {
    if entries.is_empty() {
        return Ok(());
    }
    let found: Vec<Option<String>> = sqlx::query_scalar(
        "SELECT member_id::text FROM oe_rebar_bbs_entry WHERE id = ANY($1) AND project_id = $2 ORDER BY id FOR UPDATE",
    )
    .bind(entries)
    .bind(&row.project_id.0)
    .fetch_all(&mut *db)
    .await?;
    if found.len() != entries.iter().collect::<HashSet<_>>().len() {
        return Err(GONE);
    }
    if found.iter().flatten().any(|member| *member != row.id.0) {
        return Err(TAKEN);
    }
    sqlx::query(
        "UPDATE oe_rebar_bbs_entry SET member_id = $3, updated_at = clock_timestamp() \
         WHERE id = ANY($1) AND project_id = $2 AND member_id IS NULL",
    )
    .bind(entries)
    .bind(&row.project_id.0)
    .bind(&row.id.0)
    .execute(&mut *db)
    .await?;
    Ok(())
}

/// The row of the path, locked, after the check of its project.
async fn own(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Member, Stop> {
    let row: Option<Member> = sqlx::query_as(members!("WHERE id = $1 FOR UPDATE"))
        .bind(ctx.id("member_id")?)
        .fetch_optional(change.db())
        .await?;
    // Python words the refusal in the language of the reader.
    let row = row.ok_or(GONE)?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    Ok(row)
}

pub async fn create(ctx: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let mut row = Member {
        id: Id(new_id()),
        project_id: Id(new.project),
        name: String::new(),
        sheet_id: None,
        drawing_number: None,
        drawing_revision: None,
        width_mm: None,
        depth_mm: None,
        length_mm: None,
        cover_mm: None,
        tie_zones: "[]".into(),
        ties: "[]".into(),
        lap_note: None,
        inspection_ids: "[]".into(),
    };
    apply(change.db(), &mut row, new.given, Some(1)).await?;
    let added = sqlx::query(
        "INSERT INTO oe_rebar_member (id, created_at, updated_at, project_id, name, sheet_id, drawing_number, \
         drawing_revision, width_mm, depth_mm, length_mm, cover_mm, tie_zones, ties, lap_note, inspection_ids, \
         created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::numeric, $8::text::numeric, $9::text::numeric, \
         $10::text::numeric, $11::text::json, $12::text::json, $13, $14::text::json, $15 \
         FROM clock_timestamp() t ON CONFLICT (project_id, name) DO NOTHING",
    )
    .bind(&row.id.0)
    .bind(&row.project_id.0)
    .bind(&row.name)
    .bind(row.sheet_id.as_ref().map(|id| id.0.as_str()))
    .bind(&row.drawing_number)
    .bind(&row.drawing_revision)
    .bind(&row.width_mm)
    .bind(&row.depth_mm)
    .bind(&row.length_mm)
    .bind(&row.cover_mm)
    .bind(&row.tie_zones)
    .bind(&row.ties)
    .bind(&row.lap_note)
    .bind(&row.inspection_ids)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    if added.rows_affected() == 0 {
        return Err(TAKEN);
    }
    link(change.db(), &row, &new.entries).await?;
    let made = page(&ctx, change.db(), &row.project_id.0, Some(&row), &row.name).await?;
    let reply = Reply::json(&made)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn update(ctx: Ctx, user: Principal, given: Given, mut change: Change) -> Result<Written, Stop> {
    let old = own(&ctx, &user, &mut change).await?;
    let mut row = old.clone();
    apply(change.db(), &mut row, given, None).await?;
    let mut update = Update::new("oe_rebar_member");
    update.set("name", &old.name, row.name.clone());
    let sheet = |row: &Member| row.sheet_id.as_ref().map(|id| id.0.clone());
    update.set("sheet_id", &sheet(&old), sheet(&row));
    update.set("drawing_number", &old.drawing_number, row.drawing_number.clone());
    update.set("drawing_revision", &old.drawing_revision, row.drawing_revision.clone());
    update.set("lap_note", &old.lap_note, row.lap_note.clone());
    for (column, old, new) in [
        ("width_mm", &old.width_mm, &row.width_mm),
        ("depth_mm", &old.depth_mm, &row.depth_mm),
        ("length_mm", &old.length_mm, &row.length_mm),
        ("cover_mm", &old.cover_mm, &row.cover_mm),
    ] {
        number(&mut update, column, old.as_ref(), new.as_ref())?;
    }
    for (column, old, new) in [
        ("tie_zones", &old.tie_zones, &row.tie_zones),
        ("ties", &old.ties, &row.ties),
        ("inspection_ids", &old.inspection_ids, &row.inspection_ids),
    ] {
        if parsed(old)? != parsed(new)? {
            update.put(column, new.clone(), "::text::json");
        }
    }
    update.run(&old.id.0, change.db()).await?;
    let made = page(&ctx, change.db(), &row.project_id.0, Some(&row), &row.name).await?;
    let reply = Reply::json(&made)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn link_bars(ctx: Ctx, user: Principal, bars: Bars, mut change: Change) -> Result<Written, Stop> {
    let row = own(&ctx, &user, &mut change).await?;
    link(change.db(), &row, &bars.0).await?;
    let made = page(&ctx, change.db(), &row.project_id.0, Some(&row), &row.name).await?;
    let reply = Reply::json(&made)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn unlink_bar(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = own(&ctx, &user, &mut change).await?;
    let entry = ctx.id("entry_id")?;
    let freed = sqlx::query(
        "UPDATE oe_rebar_bbs_entry SET member_id = NULL, updated_at = clock_timestamp() \
         WHERE id = $1 AND member_id = $2",
    )
    .bind(entry)
    .bind(&row.id.0)
    .execute(change.db())
    .await?;
    if freed.rows_affected() == 0 {
        return Err(GONE);
    }
    let made = page(&ctx, change.db(), &row.project_id.0, Some(&row), &row.name).await?;
    let reply = Reply::json(&made)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}
