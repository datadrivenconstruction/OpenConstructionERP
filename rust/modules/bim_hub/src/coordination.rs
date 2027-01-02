//! What a federation says about its members: their state, their fit and what is new.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask, moment,
    stored::{Id, Record, Stored, failed, plain},
    text::is_id,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::{Version, may_open};

const REFUSED: Stop = Stop::Forward("a refusal that Python words");
const ODD: Stop = Stop::Forward("a stored value of another shape");
const READY: [&str; 4] = ["ready", "complete", "completed", "done"];
const FAILED: [&str; 3] = ["failed", "error", "errored"];
const STALE_AFTER_DAYS: i64 = 14;
const FAR_M: f64 = 5_000.0;
const OUTLIER: f64 = 200.0;

#[derive(FromRow)]
struct Federation {
    project_id: String,
    name: String,
    origin_offset: Option<Stored<Option<Record>>>,
    version_number: Option<i32>,
    captured_at: String,
}

/// The federation of the path, once its project is open to the caller.
async fn federation<'a>(ctx: &'a Ctx, user: &Principal) -> Result<(&'a str, Federation), Stop> {
    let id = ctx.id("federation_id")?;
    let found: Option<Federation> = sqlx::query_as(concat!(
        "SELECT t.project_id::text AS project_id, t.name, t.origin_offset::text AS origin_offset, ",
        "t.version_number, ",
        moment!("now()"),
        " AS captured_at FROM oe_bim_federation t WHERE t.id = $1"
    ))
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let found = found.ok_or(REFUSED)?;
    may_open(ctx, user, &found.project_id).await?;
    Ok((id, found))
}

#[derive(FromRow)]
struct Member {
    id: Id,
    bim_model_id: Id,
    discipline: Option<String>,
    visible: bool,
    z_order: i32,
    pin_mode: Option<String>,
    cde_container_id: Option<Id>,
    cde_revision_id: Option<Id>,
    cde_revision_code: Option<String>,
    update_notice: Option<Stored<Value>>,
    created_us: i64,
}

macro_rules! members {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, t.bim_model_id, t.discipline, t.visible, t.z_order, t.pin_mode, t.cde_container_id, ",
            "t.cde_revision_id, t.cde_revision_code, t.update_notice::text AS update_notice, ",
            "(extract(epoch FROM t.created_at) * 1000000)::bigint AS created_us ",
            "FROM oe_bim_federation_model t WHERE t.federation_id = $1",
            $tail
        )
    };
}

/// The members as the relationship of the federation loads them.
const IN_Z_ORDER: &str = members!(" ORDER BY t.z_order");
/// The members as a plain query reads them.
const AS_STORED: &str = members!("");

async fn members(ctx: &Ctx, query: &'static str, federation: &str) -> Result<Vec<Member>, Stop> {
    sqlx::query_as(query).bind(federation).fetch_all(&ctx.pool).await.map_err(failed)
}

#[derive(FromRow)]
struct Model {
    id: Id,
    parent_model_id: Option<Id>,
    status: Option<String>,
    name: String,
    version: Option<String>,
    discipline: Option<String>,
    element_count: i32,
    bounding_box: Option<String>,
    created_us: i64,
    updated_us: i64,
    updated_at: String,
}

impl Model {
    fn status(&self) -> String {
        self.status.as_deref().unwrap_or("").trim().to_lowercase()
    }

    fn is_ready(&self) -> bool {
        READY.contains(&self.status().as_str())
    }
}

macro_rules! models {
    ($tail:literal) => {
        concat!(
            "SELECT t.id, t.parent_model_id, t.status, t.name, t.version, t.discipline, t.element_count, ",
            "t.bounding_box::text AS bounding_box, ",
            "(extract(epoch FROM t.created_at) * 1000000)::bigint AS created_us, ",
            "(extract(epoch FROM t.updated_at) * 1000000)::bigint AS updated_us, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_bim_model t ",
            $tail
        )
    };
}

async fn models_of(ctx: &Ctx, members: &[Member]) -> Result<HashMap<String, Model>, Stop> {
    let ids: Vec<&str> = members.iter().map(|member| member.bim_model_id.0.as_str()).collect();
    let rows: Vec<Model> =
        sqlx::query_as(models!("WHERE t.id = ANY($1)")).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    Ok(rows.into_iter().map(|model| (model.id.0.clone(), model)).collect())
}

fn placeholder(model: &str) -> String {
    format!("model-{}", model.chars().take(8).collect::<String>())
}

fn given(text: Option<&str>) -> Option<&str> {
    text.filter(|text| !text.is_empty())
}

/// The discipline of a member: its own, else the one of its model.
fn discipline_of(member: &Member, model: Option<&Model>) -> String {
    given(member.discipline.as_deref())
        .or_else(|| model.and_then(|model| given(model.discipline.as_deref())))
        .unwrap_or("other")
        .to_owned()
}

// ── type tree ───────────────────────────────────────────────────────────────

#[derive(Serialize)]
struct Share {
    model_id: Id,
    model_name: String,
    discipline: String,
    element_count: i64,
}

#[derive(Serialize)]
struct Class {
    ifc_class: String,
    display_name: String,
    element_count: i64,
    member_breakdown: Vec<Share>,
    sample_properties: Vec<String>,
}

/// A class, how many elements it has and how many of them each model holds.
type Counted = (String, i64, Vec<(String, i64)>);

#[derive(Serialize)]
struct Tree<'a> {
    federation_id: &'a str,
    total_elements: i64,
    classes: Vec<Class>,
}

fn humanise(class: &str) -> String {
    let raw = class.strip_prefix("Ifc").unwrap_or(class);
    if raw.is_empty() {
        return class.to_owned();
    }
    let mut out = String::new();
    let mut before: Option<char> = None;
    for letter in raw.chars() {
        if letter.is_uppercase() && before.is_some_and(|before| !before.is_uppercase()) {
            out.push(' ');
        }
        out.push(letter);
        before = Some(letter);
    }
    out
}

pub(crate) async fn type_tree(ctx: Ctx, user: Principal) -> Outcome {
    let (id, _) = federation(&ctx, &user).await?;
    let members = members(&ctx, IN_Z_ORDER, id).await?;
    let models = models_of(&ctx, &members).await?;
    let ids: Vec<&str> = members.iter().map(|member| member.bim_model_id.0.as_str()).collect();
    let mut known: HashMap<&str, (String, String)> = HashMap::new();
    for member in &members {
        let key = member.bim_model_id.0.as_str();
        let model = models.get(key);
        let name = model.map_or_else(|| placeholder(key), |model| model.name.clone());
        known.insert(key, (name, discipline_of(member, model)));
    }
    let counted: Vec<(String, Option<String>, i64)> = sqlx::query_as(
        "SELECT model_id::text, element_type, count(id) FROM oe_bim_element WHERE model_id = ANY($1) \
         GROUP BY model_id, element_type",
    )
    .bind(&ids)
    .fetch_all(&ctx.pool)
    .await?;
    let mut classes: Vec<Counted> = Vec::new();
    for (model, element_type, count) in counted {
        let class = element_type.filter(|kind| !kind.is_empty()).unwrap_or_else(|| "Unclassified".to_owned());
        let at = match classes.iter().position(|(name, ..)| *name == class) {
            Some(at) => at,
            None => {
                classes.push((class, 0, Vec::new()));
                classes.len() - 1
            }
        };
        classes[at].1 += count;
        match classes[at].2.iter_mut().find(|(held, _)| *held == model) {
            Some((_, held)) => *held += count,
            None => classes[at].2.push((model, count)),
        }
    }
    if classes.len() > 500 {
        return Err(Stop::Forward("too many classes for one answer"));
    }
    let mut samples = Vec::with_capacity(classes.len());
    for (class, ..) in &classes {
        let row: Option<Option<String>> = sqlx::query_scalar(
            "SELECT properties::text FROM oe_bim_element WHERE model_id = ANY($1) AND \
             CASE WHEN $2::text IS NULL THEN element_type IS NULL ELSE element_type = $2 END LIMIT 1",
        )
        .bind(&ids)
        .bind(Some(class.as_str()).filter(|class| *class != "Unclassified"))
        .fetch_optional(&ctx.pool)
        .await?;
        let stored: Value = serde_json::from_str(row.flatten().as_deref().unwrap_or("null")).map_err(|_| ODD)?;
        samples.push(stored.as_object().map_or_else(Vec::new, |keys| keys.keys().take(6).cloned().collect()));
    }
    let total = classes.iter().map(|(_, count, _)| count).sum();
    let mut out: Vec<Class> = classes
        .into_iter()
        .zip(samples)
        .map(|((class, count, mut shares), sample_properties)| {
            let named = |model: &str| known.get(model).map_or("", |(name, _)| name.as_str());
            shares.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| named(&a.0).cmp(named(&b.0))));
            let member_breakdown = shares
                .into_iter()
                .map(|(model, element_count)| {
                    let (model_name, discipline) =
                        known.get(model.as_str()).cloned().unwrap_or_else(|| (placeholder(&model), "other".to_owned()));
                    Share { model_id: Id(model), model_name, discipline, element_count }
                })
                .collect();
            Class {
                display_name: humanise(&class),
                ifc_class: class,
                element_count: count,
                member_breakdown,
                sample_properties,
            }
        })
        .collect();
    out.sort_by(|a, b| b.element_count.cmp(&a.element_count).then_with(|| a.ifc_class.cmp(&b.ifc_class)));
    Reply::json(&Tree { federation_id: id, total_elements: total, classes: out })
}

// ── health ──────────────────────────────────────────────────────────────────

#[derive(Serialize)]
struct MemberHealth {
    member_id: Id,
    bim_model_id: Id,
    model_name: String,
    discipline: String,
    state: &'static str,
    model_status: Option<String>,
    element_count: i32,
    last_updated: Option<String>,
    staleness_days: Option<i64>,
    warnings: Vec<&'static str>,
}

#[derive(Serialize)]
struct Health<'a> {
    federation_id: &'a str,
    member_count: usize,
    ready_count: usize,
    processing_count: usize,
    failed_count: usize,
    stale_count: usize,
    missing_count: usize,
    empty_count: usize,
    total_elements: i64,
    overall_state: &'static str,
    score: f64,
    spread_days: Option<i64>,
    members: Vec<MemberHealth>,
}

const DAY_US: i64 = 86_400_000_000;

fn classify(member: Member, model: Option<&Model>, newest: Option<i64>) -> MemberHealth {
    let discipline = discipline_of(&member, model);
    let Some(model) = model else {
        return MemberHealth {
            model_name: placeholder(&member.bim_model_id.0),
            member_id: member.id,
            bim_model_id: member.bim_model_id,
            discipline,
            state: "missing",
            model_status: None,
            element_count: 0,
            last_updated: None,
            staleness_days: None,
            warnings: vec!["model_deleted"],
        };
    };
    let days = newest.map(|newest| (newest - model.updated_us).div_euclid(DAY_US).max(0));
    let status = model.status();
    let (state, warning, element_count) = if FAILED.contains(&status.as_str()) {
        ("failed", Some("conversion_failed"), model.element_count)
    } else if !READY.contains(&status.as_str()) {
        ("processing", Some("still_processing"), model.element_count)
    } else if model.element_count <= 0 {
        ("empty", Some("no_elements"), 0)
    } else if days.is_some_and(|days| days > STALE_AFTER_DAYS) {
        ("stale", Some("stale_relative_to_set"), model.element_count)
    } else {
        ("ready", None, model.element_count)
    };
    MemberHealth {
        member_id: member.id,
        bim_model_id: member.bim_model_id,
        model_name: model.name.clone(),
        discipline,
        state,
        model_status: model.status.clone(),
        element_count,
        last_updated: Some(model.updated_at.clone()),
        staleness_days: days,
        warnings: warning.into_iter().collect(),
    }
}

pub(crate) async fn health(ctx: Ctx, user: Principal) -> Outcome {
    let (id, _) = federation(&ctx, &user).await?;
    let members = members(&ctx, IN_Z_ORDER, id).await?;
    let models = models_of(&ctx, &members).await?;
    let times: Vec<i64> =
        members.iter().filter_map(|member| models.get(&member.bim_model_id.0).map(|model| model.updated_us)).collect();
    let newest = times.iter().max().copied();
    let spread_days = newest.zip(times.iter().min()).map(|(newest, oldest)| (newest - oldest).div_euclid(DAY_US));
    let reports: Vec<MemberHealth> = members
        .into_iter()
        .map(|member| {
            let model = models.get(&member.bim_model_id.0);
            classify(member, model, newest)
        })
        .collect();
    let count = |state: &str| reports.iter().filter(|report| report.state == state).count();
    let total = reports.len();
    let ready = count("ready");
    let score = if total == 0 {
        0.0
    } else {
        let whole = u32::try_from(total).map_err(|_| ODD)?;
        let part = u32::try_from(ready).map_err(|_| ODD)?;
        format!("{:.2}", f64::from(part) / f64::from(whole)).parse().map_err(|_| ODD)?
    };
    let worst = ["missing", "failed", "processing", "empty", "stale"].into_iter().find(|state| count(state) > 0);
    let overall_state = if total == 0 { "no_members" } else { worst.unwrap_or("ready") };
    Reply::json(&Health {
        federation_id: id,
        member_count: total,
        ready_count: ready,
        processing_count: count("processing"),
        failed_count: count("failed"),
        stale_count: count("stale"),
        missing_count: count("missing"),
        empty_count: count("empty"),
        total_elements: reports.iter().map(|report| i64::from(report.element_count)).sum(),
        overall_state,
        score,
        spread_days,
        members: reports,
    })
}

// ── clash runs ──────────────────────────────────────────────────────────────

#[derive(Serialize, FromRow)]
struct ClashRun {
    id: Id,
    name: String,
    description: Option<String>,
    clash_type: String,
    status: String,
    model_ids: Stored<Vec<String>>,
    element_count: i32,
    total_clashes: i32,
    federation_id: Option<Id>,
    created_at: String,
    completed_at: Option<String>,
}

#[derive(Serialize)]
struct ClashRuns {
    items: Vec<ClashRun>,
    total: usize,
    offset: i64,
    limit: i64,
}

pub(crate) async fn clash_runs(ctx: Ctx, user: Principal) -> Outcome {
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(500);
    let (id, _) = federation(&ctx, &user).await?;
    let rows: Vec<ClashRun> = sqlx::query_as(concat!(
        "SELECT s.id, s.name, s.description, s.clash_type, s.status, s.model_ids::text AS model_ids, ",
        "s.element_count, s.total_clashes, s.federation_id, ",
        moment!("s.created_at"),
        " AS created_at, ",
        moment!("s.completed_at"),
        " AS completed_at FROM oe_clash_run s WHERE s.federation_id = $1 ORDER BY s.created_at DESC"
    ))
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total = rows.len();
    let skip = usize::try_from(offset).unwrap_or(usize::MAX);
    let items: Vec<ClashRun> = rows.into_iter().skip(skip).take(usize::try_from(limit).unwrap_or(0)).collect();
    if items.iter().any(|run| !run.model_ids.0.iter().all(|model| is_id(model))) {
        return Err(Stop::Forward("an id in another form"));
    }
    Reply::json(&ClashRuns { items, total, offset, limit })
}

// ── snapshot ────────────────────────────────────────────────────────────────

#[derive(Serialize)]
struct Pictured {
    bim_model_id: Id,
    model_name: String,
    discipline: String,
    element_count: i32,
    version: Option<String>,
}

#[derive(Serialize)]
struct Snapshot<'a> {
    schema_version: &'static str,
    federation_id: &'a str,
    name: &'a str,
    captured_at: &'a str,
    member_count: usize,
    total_elements: i64,
    members: Vec<Pictured>,
}

pub(crate) async fn snapshot(ctx: Ctx, user: Principal) -> Outcome {
    let (id, found) = federation(&ctx, &user).await?;
    let mut members = members(&ctx, IN_Z_ORDER, id).await?;
    let models = models_of(&ctx, &members).await?;
    members.sort_by_key(|member| (member.z_order, member.created_us));
    let pictured: Vec<Pictured> = members
        .into_iter()
        .map(|member| {
            let model = models.get(&member.bim_model_id.0);
            Pictured {
                model_name: model.map_or_else(|| placeholder(&member.bim_model_id.0), |model| model.name.clone()),
                discipline: discipline_of(&member, model),
                element_count: model.map_or(0, |model| model.element_count),
                version: model.and_then(|model| model.version.clone()),
                bim_model_id: member.bim_model_id,
            }
        })
        .collect();
    Reply::json(&Snapshot {
        schema_version: "1",
        federation_id: id,
        name: oe_core::text::py_strip(&found.name),
        captured_at: &found.captured_at,
        member_count: pictured.len(),
        total_elements: pictured.iter().map(|member| i64::from(member.element_count)).sum(),
        members: pictured,
    })
}

// ── context ─────────────────────────────────────────────────────────────────

#[derive(Serialize)]
struct Seen {
    model_id: Id,
    model_name: String,
    model_version: Option<String>,
    discipline: Option<String>,
    cde_revision_id: Option<Id>,
    cde_revision_code: Option<String>,
}

#[derive(Serialize)]
struct Context<'a> {
    federation_id: &'a str,
    federation_name: &'a str,
    federation_version: i32,
    captured_at: &'a str,
    models: Vec<Seen>,
}

pub(crate) async fn context(ctx: Ctx, user: Principal) -> Outcome {
    let (id, found) = federation(&ctx, &user).await?;
    let mut members = members(&ctx, AS_STORED, id).await?;
    let models = models_of(&ctx, &members).await?;
    members.retain(|member| member.visible);
    members.sort_by(|a, b| (a.z_order, &a.id.0).cmp(&(b.z_order, &b.id.0)));
    let seen = members
        .into_iter()
        .map(|member| {
            let model = models.get(&member.bim_model_id.0);
            Seen {
                model_name: model.map_or_else(String::new, |model| model.name.clone()),
                model_version: model.and_then(|model| model.version.clone()),
                model_id: member.bim_model_id,
                discipline: member.discipline,
                cde_revision_id: member.cde_revision_id,
                cde_revision_code: member.cde_revision_code,
            }
        })
        .collect();
    Reply::json(&Context {
        federation_id: id,
        federation_name: &found.name,
        federation_version: found.version_number.unwrap_or(0),
        captured_at: &found.captured_at,
        models: seen,
    })
}

// ── alignment and validation ────────────────────────────────────────────────

#[derive(Serialize, Clone, Copy)]
struct Axes {
    x: f64,
    y: f64,
    z: f64,
}

impl Axes {
    fn of(values: [f64; 3]) -> Result<Self, Stop> {
        if !values.iter().all(|value| plain(*value)) {
            return Err(Stop::Forward("a fraction Python writes with an exponent"));
        }
        Ok(Self { x: values[0], y: values[1], z: values[2] })
    }
}

#[derive(Serialize)]
struct Placed {
    bim_model_id: Id,
    model_name: String,
    discipline: Option<String>,
    centre: Option<Axes>,
    size: Option<Axes>,
    offset_from_set_m: Option<f64>,
    flags: Vec<&'static str>,
}

type Bounds = ([f64; 3], [f64; 3]);

/// A stored coordinate. `None` where `float()` would refuse the value.
fn coordinate(value: Option<&Value>) -> Result<Option<f64>, Stop> {
    match value {
        Some(Value::Number(number)) => number.as_f64().map(Some).ok_or(ODD),
        None | Some(Value::Null | Value::Array(_) | Value::Object(_)) => Ok(None),
        Some(_) => Err(ODD),
    }
}

fn bounds(raw: &Value) -> Result<Option<Bounds>, Stop> {
    let Some(raw) = raw.as_object() else { return Ok(None) };
    let corner = |key: &str| raw.get(key).and_then(Value::as_object);
    let six = match (corner("min"), corner("max")) {
        (Some(low), Some(high)) => {
            [low.get("x"), low.get("y"), low.get("z"), high.get("x"), high.get("y"), high.get("z")]
        }
        _ => ["min_x", "min_y", "min_z", "max_x", "max_y", "max_z"].map(|key| raw.get(key)),
    };
    let mut values = [0.0; 6];
    for (at, value) in six.into_iter().enumerate() {
        match coordinate(value)? {
            Some(number) => values[at] = number,
            None => return Ok(None),
        }
    }
    let (low, high) = ([values[0], values[1], values[2]], [values[3], values[4], values[5]]);
    Ok((0..3).all(|axis| high[axis] >= low[axis]).then_some((low, high)))
}

/// `sum()` of Python 3.12 over floats, which carries the error of each addition along.
fn total(values: [f64; 3]) -> f64 {
    let (mut sum, mut lost) = (0.0_f64, 0.0_f64);
    for value in values {
        let next = sum + value;
        lost += if sum.abs() >= value.abs() { (sum - next) + value } else { (value - next) + sum };
        sum = next;
    }
    sum + lost
}

fn extent((low, high): &Bounds) -> f64 {
    total([0, 1, 2].map(|axis| (high[axis] - low[axis]) * (high[axis] - low[axis]))).sqrt()
}

fn overlap(a: &Bounds, b: &Bounds) -> bool {
    (0..3).all(|axis| a.0[axis] <= b.1[axis] && b.0[axis] <= a.1[axis])
}

struct Alignment {
    state: &'static str,
    origin_offset: Record,
    members: Vec<Placed>,
}

fn align(found: &Federation, members: &[Member], models: &HashMap<String, Model>) -> Result<Alignment, Stop> {
    let origin = found.origin_offset.as_ref().and_then(|stored| stored.0.clone()).unwrap_or_default();
    let shift = |key: &str| match origin.get(key) {
        None | Some(Value::Null) => Ok(0.0),
        Some(Value::Number(number)) => number.as_f64().ok_or(ODD),
        Some(_) => Err(ODD),
    };
    let shift = [shift("x")?, shift("y")?, shift("z")?];
    let mut ordered: Vec<&Member> = members.iter().collect();
    ordered.sort_by(|a, b| (a.z_order, &a.id.0).cmp(&(b.z_order, &b.id.0)));
    let mut boxes: HashMap<&str, Bounds> = HashMap::new();
    for member in &ordered {
        let key = member.bim_model_id.0.as_str();
        let Some(text) = models.get(key).and_then(|model| model.bounding_box.as_deref()) else { continue };
        let raw: Value = serde_json::from_str(text).map_err(|_| ODD)?;
        if let Some((low, high)) = bounds(&raw)? {
            boxes.insert(key, ([0, 1, 2].map(|i| low[i] + shift[i]), [0, 1, 2].map(|i| high[i] + shift[i])));
        }
    }
    let mut sizes: Vec<f64> = boxes.values().map(extent).collect();
    sizes.sort_by(f64::total_cmp);
    let median = sizes.get(sizes.len() / 2).copied().unwrap_or(0.0);
    let mut out = Vec::new();
    for member in ordered {
        let key = member.bim_model_id.0.as_str();
        let model_name = models.get(key).map_or_else(String::new, |model| model.name.clone());
        let mut placed = Placed {
            bim_model_id: member.bim_model_id.clone(),
            model_name,
            discipline: member.discipline.clone(),
            centre: None,
            size: None,
            offset_from_set_m: None,
            flags: vec!["no_bbox"],
        };
        if let Some(held) = boxes.get(key) {
            let centre = [0, 1, 2].map(|i| f64::midpoint(held.0[i], held.1[i]));
            let distance = total(centre.map(|c| c * c)).sqrt();
            let size = extent(held);
            placed.flags.clear();
            if distance > FAR_M {
                placed.flags.push("far_from_origin");
            }
            if boxes.len() > 1 && median > 0.0 && (size <= 0.0 || (size / median).max(median / size) > OUTLIER) {
                placed.flags.push("size_outlier");
            }
            if boxes.len() > 1 && !boxes.iter().any(|(other, there)| *other != key && overlap(held, there)) {
                placed.flags.push("detached");
            }
            let rounded: f64 = format!("{distance:.3}").parse().map_err(|_| ODD)?;
            if !plain(rounded) {
                return Err(ODD);
            }
            placed.centre = Some(Axes::of(centre)?);
            placed.size = Some(Axes::of([0, 1, 2].map(|i| held.1[i] - held.0[i]))?);
            placed.offset_from_set_m = Some(rounded);
        }
        out.push(placed);
    }
    let state = if boxes.is_empty() {
        "unknown"
    } else if out.iter().any(|placed| !placed.flags.is_empty()) {
        "warning"
    } else {
        "aligned"
    };
    Ok(Alignment { state, origin_offset: origin, members: out })
}

#[derive(Serialize)]
struct Aligned<'a> {
    federation_id: &'a str,
    state: &'static str,
    origin_offset: Record,
    members: Vec<Placed>,
}

pub(crate) async fn alignment(ctx: Ctx, user: Principal) -> Outcome {
    let (id, found) = federation(&ctx, &user).await?;
    let members = members(&ctx, AS_STORED, id).await?;
    let models = models_of(&ctx, &members).await?;
    let Alignment { state, origin_offset, members } = align(&found, &members, &models)?;
    Reply::json(&Aligned { federation_id: id, state, origin_offset, members })
}

#[derive(Serialize)]
struct Problem {
    rule_id: &'static str,
    severity: &'static str,
    message: String,
    element_ref: Option<String>,
    details: Value,
}

fn problem(rule_id: &'static str, message: String, element_ref: Option<String>, details: Value) -> Problem {
    Problem { rule_id, severity: "warning", message, element_ref, details }
}

#[derive(Serialize)]
struct Checked<'a> {
    federation_id: &'a str,
    passed: bool,
    findings: Vec<Problem>,
}

/// The notice a member carries about a newer revision, if any.
fn notice(member: &Member) -> Result<Option<&Record>, Stop> {
    match member.update_notice.as_ref().map(|stored| &stored.0) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Object(fields)) => Ok((!fields.is_empty()).then_some(fields)),
        Some(_) => Err(ODD),
    }
}

/// Whether a text is a moment in the one form the platform writes.
fn is_moment(text: &str) -> bool {
    let Some(rest) = text.strip_suffix("+00:00").or_else(|| text.strip_suffix('Z')) else { return false };
    let shape = |part: &str, pattern: &str| {
        part.len() == pattern.len()
            && part.bytes().zip(pattern.bytes()).all(|(b, p)| if p == b'0' { b.is_ascii_digit() } else { b == p })
    };
    let (whole, fraction) = rest.split_once('.').map_or((rest, None), |(a, b)| (a, Some(b)));
    shape(whole, "0000-00-00T00:00:00")
        && fraction.is_none_or(|f| (f.len() == 3 || f.len() == 6) && f.bytes().all(|b| b.is_ascii_digit()))
}

pub(crate) async fn validation(ctx: Ctx, user: Principal) -> Outcome {
    let limit = ask::whole(&ctx, "stale_pin_days", i64::MIN, i64::MAX)?.unwrap_or(14).max(0);
    let limit = if limit == 0 { 14 } else { limit };
    let (id, found) = federation(&ctx, &user).await?;
    let members = members(&ctx, AS_STORED, id).await?;
    let models = models_of(&ctx, &members).await?;
    let placed = align(&found, &members, &models)?.members;
    let placed: HashMap<&str, &Placed> = placed.iter().map(|p| (p.bim_model_id.0.as_str(), p)).collect();
    let name = |member: &Member| {
        let key = member.bim_model_id.0.as_str();
        let model = models.get(key).map(|model| model.name.as_str()).filter(|name| !name.is_empty());
        model.unwrap_or(key).to_owned()
    };
    let mut findings = Vec::new();
    if members.is_empty() {
        let message = "The federation has no models".to_owned();
        findings.push(problem("federation.has_models", message, None, json!({"member_count": 0})));
    }
    for member in &members {
        let Some(held) = placed.get(member.bim_model_id.0.as_str()).filter(|held| !held.flags.is_empty()) else {
            continue;
        };
        let words: Vec<String> = held.flags.iter().map(|flag| flag.replace('_', " ")).collect();
        findings.push(problem(
            "federation.members_aligned",
            format!("{} may be misaligned ({})", name(member), words.join(", ")),
            Some(member.bim_model_id.0.clone()),
            json!({"flags": held.flags, "offset_from_set_m": held.offset_from_set_m}),
        ));
    }
    for member in &members {
        let Some(notice) = notice(member)? else { continue };
        let since = match notice.get("detected_at") {
            None | Some(Value::Null) => continue,
            Some(Value::String(text)) if text.is_empty() => continue,
            Some(Value::String(text)) if is_moment(text) => text,
            Some(_) => return Err(ODD),
        };
        let days: i64 =
            sqlx::query_scalar("SELECT floor(extract(epoch FROM now() - $1::text::timestamptz) / 86400)::bigint")
                .bind(since)
                .fetch_one(&ctx.pool)
                .await
                .map_err(failed)?;
        if days > limit {
            findings.push(problem(
                "federation.no_stale_pin",
                format!("{} has been on a superseded revision for {days} days", name(member)),
                Some(member.bim_model_id.0.clone()),
                json!({"days": days, "limit_days": limit, "revision_code": notice.get("revision_code")}),
            ));
        }
    }
    Reply::json(&Checked { federation_id: id, passed: findings.is_empty(), findings })
}

// ── updates ─────────────────────────────────────────────────────────────────

#[derive(Serialize)]
struct Newer {
    member_id: Id,
    current_model_id: Id,
    current_model_name: String,
    current_version: Option<String>,
    target_model_id: Option<Id>,
    target_version: Option<String>,
    cde_container_id: Option<Id>,
    cde_revision_id: Option<String>,
    cde_revision_code: Option<String>,
    source: &'static str,
    pin_mode: String,
    auto: bool,
}

#[derive(Serialize)]
struct Updates<'a> {
    federation_id: &'a str,
    updates: Vec<Newer>,
}

/// The newest ready descendant of a model in its chain of versions.
fn chain_tip<'a>(start: &'a str, children: &HashMap<&'a str, Vec<&'a Model>>) -> Option<&'a Model> {
    let mut seen: HashSet<&str> = HashSet::from([start]);
    let mut stack: Vec<&Model> = children.get(start).cloned().unwrap_or_default();
    let mut best: Option<&Model> = None;
    while let Some(at) = stack.pop() {
        if !seen.insert(at.id.0.as_str()) {
            continue;
        }
        stack.extend(children.get(at.id.0.as_str()).into_iter().flatten().copied());
        if at.is_ready() && best.is_none_or(|best| (at.created_us, &at.id.0) > (best.created_us, &best.id.0)) {
            best = Some(at);
        }
    }
    best
}

/// A stored id in the usual spelling; `None` for what is no id at all.
fn stored_id(value: Option<&Value>) -> Result<Option<String>, Stop> {
    let Some(text) = value.and_then(Value::as_str) else {
        return match value {
            None | Some(Value::Null) => Ok(None),
            Some(_) => Err(ODD),
        };
    };
    if is_id(text) {
        Ok(Some(text.to_owned()))
    } else if text.chars().filter(char::is_ascii_hexdigit).count() == 32 {
        Err(Stop::Forward("an id in another spelling"))
    } else {
        Ok(None)
    }
}

/// The model converted from the file a CDE revision carries.
async fn model_of_revision(ctx: &Ctx, revision: &str) -> Result<Option<Model>, Stop> {
    let document: Option<Option<String>> =
        sqlx::query_scalar("SELECT document_id::text FROM oe_cde_revision WHERE id = $1")
            .bind(revision)
            .fetch_optional(&ctx.pool)
            .await?;
    let document = match document.flatten() {
        Some(text) => stored_id(Some(&Value::String(text)))?,
        None => None,
    };
    let Some(document) = document else { return Ok(None) };
    let meta: Option<Option<String>> =
        sqlx::query_scalar("SELECT metadata::text FROM oe_documents_document WHERE id = $1")
            .bind(&document)
            .fetch_optional(&ctx.pool)
            .await?;
    let meta: Value = serde_json::from_str(meta.flatten().as_deref().unwrap_or("null")).map_err(|_| ODD)?;
    if meta.get("source_module").and_then(Value::as_str) != Some("bim_hub") {
        return Ok(None);
    }
    let Some(source) = stored_id(meta.get("source_id"))? else { return Ok(None) };
    sqlx::query_as(models!("WHERE t.id = $1")).bind(&source).fetch_optional(&ctx.pool).await.map_err(failed)
}

pub(crate) async fn updates(ctx: Ctx, user: Principal) -> Outcome {
    let (id, found) = federation(&ctx, &user).await?;
    let members = members(&ctx, AS_STORED, id).await?;
    let project: Vec<Model> = sqlx::query_as(models!("WHERE t.project_id = $1"))
        .bind(&found.project_id)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    if project.len() > 2000 {
        return Err(Stop::Forward("too many models for one answer"));
    }
    let by_id: HashMap<&str, &Model> = project.iter().map(|model| (model.id.0.as_str(), model)).collect();
    let mut children: HashMap<&str, Vec<&Model>> = HashMap::new();
    for model in &project {
        if let Some(parent) = &model.parent_model_id {
            children.entry(parent.0.as_str()).or_default().push(model);
        }
    }
    let mut out = Vec::new();
    for member in &members {
        let key = member.bim_model_id.0.as_str();
        let current = by_id.get(key);
        let tip = chain_tip(key, &children);
        let held = notice(member)?;
        let mut target = tip.map(|model| (model.id.clone(), model.version.clone()));
        let mut revision = None;
        let mut code = None;
        if let Some(held) = held {
            revision = stored_id(held.get("revision_id"))?;
            code = match held.get("revision_code") {
                None | Some(Value::Null) => None,
                Some(Value::String(text)) => Some(text.clone()),
                Some(_) => return Err(ODD),
            };
            if let Some(revision) = &revision {
                let converted = model_of_revision(&ctx, revision).await?;
                if let Some(model) = converted.filter(|model| model.is_ready() && model.id.0 != key) {
                    target = Some((model.id, model.version));
                }
            }
        }
        if target.is_none() && held.is_none() {
            continue;
        }
        let pin_mode = given(member.pin_mode.as_deref()).unwrap_or("pinned").to_owned();
        let (target_model_id, target_version) = target.map_or((None, None), |(id, version)| (Some(id), version));
        out.push(Newer {
            member_id: member.id.clone(),
            current_model_id: member.bim_model_id.clone(),
            current_model_name: current.map_or_else(String::new, |model| model.name.clone()),
            current_version: current.and_then(|model| model.version.clone()),
            auto: pin_mode == "latest" && target_model_id.is_some(),
            target_model_id,
            target_version,
            cde_container_id: member.cde_container_id.clone(),
            cde_revision_id: revision,
            cde_revision_code: code,
            source: if held.is_some() { "cde_revision" } else { "model_chain" },
            pin_mode,
        });
    }
    Reply::json(&Updates { federation_id: id, updates: out })
}

// ── a saved version ─────────────────────────────────────────────────────────

#[derive(FromRow, Serialize)]
struct Composed {
    #[sqlx(flatten)]
    #[serde(flatten)]
    version: Version,
    composition: Stored<Record>,
}

pub(crate) async fn version(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("federation_id")?;
    let number: i32 = ctx.word("version_number")?.parse().map_err(|_| REFUSED)?;
    federation(&ctx, &user).await?;
    let found: Option<Composed> = sqlx::query_as(concat!(
        "SELECT t.id, t.federation_id, t.version_number, t.label, t.note, t.created_by, ",
        moment!("t.created_at"),
        " AS created_at, CASE WHEN t.composition::jsonb -> 'members' IS NULL THEN 0 ",
        "WHEN jsonb_typeof(t.composition::jsonb -> 'members') = 'array' ",
        "THEN jsonb_array_length(t.composition::jsonb -> 'members') END AS member_count, ",
        "COALESCE(NULLIF(t.composition::text, 'null'), '{}') AS composition ",
        "FROM oe_bim_federation_version t WHERE t.federation_id = $1 AND t.version_number = $2"
    ))
    .bind(id)
    .bind(number)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&found.ok_or(REFUSED)?)
}
