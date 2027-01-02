//! Boundary corners with their precision classes, and the setback of a footprint: the reads and the
//! corner edit of `calc_service.py`, with the rule set `land_parcels_calc`.

use oe_core::{
    Change, Ctx, Fail, Fields, Found, Input, Principal, Reply, RuleSet, Stop, Update, Written,
    body::{flag, list, one_of, text},
    markets,
    num::{Num, Plain},
    stored::failed,
    write::{Events, History},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::{geometry::Pt, profiles, read, rules, write};

const MISSING: Stop = Stop::Forward("Python words this refusal");
/// `subdivision._EPS` and the closing distance of `_open`.
const SLACK: f64 = 1e-9;
const CLOSED_M: f64 = 1e-6;

struct Subject {
    /// Reference, the areas of the two parts and of the parent.
    subdivisions: Vec<(String, f64, f64, f64)>,
    /// Parcel, footprint, edge, distance and the distance asked for.
    setbacks: Vec<(String, String, String, f64, f64)>,
    corners: Vec<rules::Corner>,
}

static RULES: RuleSet<Subject> = RuleSet {
    name: "land_parcels_calc",
    checks: &[("SRV-100", areas_add_up), ("SRV-102", setback_kept), ("SRV-101", corner_precision)],
};

fn areas_add_up(subject: &Subject) -> Found {
    let wrong = subject.subdivisions.iter().filter(|(_, a, b, parent)| (a + b - parent).abs() > 0.01);
    Ok(wrong
        .map(|(reference, a, b, parent)| {
            let fail = Fail::new("subdivision_area", reference)
                .with("a", rules::square_metres(*a))
                .with("b", rules::square_metres(*b));
            fail.with("p", rules::square_metres(*parent)).with("d", rules::square_metres(a + b - parent))
        })
        .collect())
}

fn setback_kept(subject: &Subject) -> Found {
    let short = subject.setbacks.iter().filter(|(.., distance, need)| *distance < need - SLACK);
    Ok(short
        .map(|(parcel, footprint, edge, distance, need)| {
            let fail = Fail::new("setback", parcel).with("f", footprint).with("d", format!("{distance:.2}"));
            fail.with("b", edge).with("s", format!("{need:.2}"))
        })
        .collect())
}

fn corner_precision(subject: &Subject) -> Found {
    rules::corners_over(&subject.corners)
}

fn told(ctx: &Ctx, language: &str, subject: &Subject) -> Result<Vec<read::Told>, Stop> {
    RULES.report(ctx, language, subject)?.into_iter().map(read::Told::of).collect()
}

#[derive(sqlx::FromRow)]
struct Row {
    id: String,
    seq: i32,
    label: String,
    e: Num,
    n: Num,
    mark: String,
    accuracy_m: Option<Num>,
    corner_status: String,
    accuracy_class: String,
}

async fn points(db: &mut PgConnection, parcel: &str) -> Result<Vec<Row>, Stop> {
    sqlx::query_as(
        "SELECT id, seq, label, e::text AS e, n::text AS n, mark, accuracy_m::text AS accuracy_m, corner_status, \
         accuracy_class FROM oe_land_parcel_point WHERE parcel_id = $1 ORDER BY seq",
    )
    .bind(parcel)
    .fetch_all(db)
    .await
    .map_err(failed)
}

#[derive(Serialize)]
struct Corner {
    seq: i32,
    label: String,
    e: f64,
    n: f64,
    mark: String,
    corner_status: String,
    accuracy_class: String,
    accuracy_m: Option<f64>,
    limit_m: Option<f64>,
    class_label: String,
    findings: Vec<read::Told>,
}

#[derive(Serialize)]
struct Class {
    key: String,
    label: String,
    source: String,
    status: String,
    base_m: f64,
    ppm: f64,
}

#[derive(Serialize)]
struct Register {
    parcel_id: String,
    parcel_ref: String,
    corners: Vec<Corner>,
    classes: Vec<Class>,
}

fn word(entry: &Value, key: &str) -> String {
    entry[key].as_str().unwrap_or_default().to_owned()
}

fn four(value: f64) -> Result<f64, Stop> {
    format!("{value:.4}").parse().map_err(|_| Stop::Forward("a number that cannot be rounded"))
}

/// `ParcelCalcService.corners`.
async fn register(
    ctx: &Ctx,
    db: &mut PgConnection,
    markets: &[String],
    parcel: &read::Parcel,
    language: &str,
) -> Result<Register, Stop> {
    let stored = points(db, &parcel.id.0).await?;
    let mut classes = Vec::new();
    for row in profiles::corner_classes(markets) {
        classes.push(Class {
            key: word(row, "key"),
            label: word(row, "label"),
            source: word(row, "source"),
            status: word(row, "status"),
            base_m: row["base_m"].as_f64().ok_or(MISSING)?,
            ppm: row["ppm"].as_f64().unwrap_or(0.0),
        });
    }
    let at: Vec<Pt> = stored.iter().map(|p| Ok((p.e.float()?, p.n.float()?))).collect::<Result<_, Stop>>()?;
    let mut corners = Vec::new();
    let mut checked = Vec::new();
    for (i, point) in stored.iter().enumerate() {
        let n = at.len();
        let shorter = [(i + n - 1) % n, (i + 1) % n]
            .into_iter()
            .filter(|j| n > 1 && *j != i)
            .map(|j| (at[j].0 - at[i].0).hypot(at[j].1 - at[i].1))
            .reduce(f64::min)
            .unwrap_or(0.0);
        let limit = profiles::corner_limit(&point.accuracy_class, markets, shorter);
        let accuracy = point.accuracy_m.map(Num::float).transpose()?;
        if let (Some(limit_m), Some(accuracy_m)) = (limit, accuracy) {
            let label = point.label.clone();
            checked.push(rules::Corner { parcel: parcel.id.0.clone(), label, accuracy_m, limit_m });
        }
        let class = classes.iter().find(|class| limit.is_some() && class.key == point.accuracy_class);
        corners.push(Corner {
            seq: point.seq,
            label: point.label.clone(),
            e: at[i].0,
            n: at[i].1,
            mark: point.mark.clone(),
            corner_status: point.corner_status.clone(),
            accuracy_class: point.accuracy_class.clone(),
            accuracy_m: accuracy,
            limit_m: limit.map(four).transpose()?,
            class_label: class.map(|class| class.label.clone()).unwrap_or_default(),
            findings: Vec::new(),
        });
    }
    for corner in &mut corners {
        // Corners that share a number are told together.
        let same: Vec<rules::Corner> = checked.iter().filter(|c| c.label == corner.label).cloned().collect();
        if !same.is_empty() {
            let subject = Subject { subdivisions: Vec::new(), setbacks: Vec::new(), corners: same };
            corner.findings = told(ctx, language, &subject)?;
        }
    }
    Ok(Register { parcel_id: parcel.id.0.clone(), parcel_ref: parcel.parcel_ref.clone(), corners, classes })
}

pub(crate) async fn corners(ctx: Ctx, user: Principal) -> oe_core::Outcome {
    let language = read::locale(&ctx)?;
    let parcel = read::reachable(&ctx, &ctx.pool, &user, ctx.id("parcel_id")?).await?;
    let markets = markets::active(&ctx, &user).await?;
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&register(&ctx, &mut db, &markets, &parcel, language).await?)
}

/// `CornerPatch`.
pub(crate) struct Patch {
    status: Option<String>,
    class: Option<String>,
    accuracy: Option<f64>,
    mark: Option<String>,
    clear: bool,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let accuracy = |value: &Value| value.as_f64().filter(|number| (0.0..=100.0).contains(number));
        Ok(Self {
            status: fields.get("corner_status", one_of(&["", "found", "set", "calculated"]))?.optional(),
            class: fields.get("accuracy_class", text(0, 60))?.optional(),
            accuracy: fields.get("accuracy_m", accuracy)?.optional(),
            mark: fields.get("mark", text(0, 30))?.optional(),
            clear: fields.get("clear_accuracy", flag)?.or(false)?,
        })
    }
}

pub(crate) async fn patch(ctx: Ctx, user: Principal, new: Patch, mut change: Change) -> Result<Written, Stop> {
    let language = read::locale(&ctx)?.to_owned();
    let seq: i32 = ctx.word("seq")?.parse().map_err(|_| MISSING)?;
    let id = ctx.id("parcel_id")?.to_owned();
    sqlx::query("SELECT id FROM oe_land_parcel WHERE id = $1 FOR UPDATE").bind(&id).execute(change.db()).await?;
    let parcel = read::reachable(&ctx, change.db(), &user, &id).await?;
    let stored = points(change.db(), &id).await?;
    let point = stored.into_iter().find(|p| p.seq == seq).ok_or(MISSING)?;
    if let Some(key) = new.class.as_deref().filter(|key| !key.is_empty()) {
        let markets = markets::active(&ctx, &user).await?;
        if !profiles::corner_classes(&markets).iter().any(|row| row["key"] == key) {
            return Err(MISSING);
        }
    }
    let old = json!({
        "corner_status": point.corner_status,
        "accuracy_class": point.accuracy_class,
        "mark": point.mark,
        "accuracy_m": point.accuracy_m.map(|value| Plain(value).to_string()),
    });
    let mut update = Update::new("oe_land_parcel_point");
    if let Some(value) = &new.status {
        update.set("corner_status", &point.corner_status, value.clone());
    }
    if let Some(value) = &new.class {
        update.set("accuracy_class", &point.accuracy_class, value.clone());
    }
    if let Some(value) = &new.mark {
        update.set("mark", &point.mark, value.clone());
    }
    if new.clear {
        if point.accuracy_m.is_some() {
            update.put("accuracy_m", None::<String>, "::text::numeric");
        }
    } else if let Some(value) = new.accuracy {
        // `round(x, 4)` of Python rounds the binary value, as the formatting here does.
        let value = Num::read(&format!("{value:.4}"))?.ok_or(Stop::Forward("a number of another form"))?;
        let same = match point.accuracy_m {
            Some(before) => before.compare(value)?.is_eq(),
            None => false,
        };
        if !same {
            update.put("accuracy_m", Some(Plain(value).to_string()), "::text::numeric");
        }
    }
    update.run(&point.id, change.db()).await?;
    let mut sent = Map::new();
    let texts = [("corner_status", &new.status), ("accuracy_class", &new.class)];
    for (name, value) in texts {
        if let Some(value) = value {
            sent.insert(name.to_owned(), json!(value));
        }
    }
    if let Some(value) = new.accuracy {
        sent.insert("accuracy_m".to_owned(), json!(value));
    }
    if let Some(value) = &new.mark {
        sent.insert("mark".to_owned(), json!(value));
    }
    sent.insert("clear_accuracy".to_owned(), json!(new.clear));
    let details = json!({ "seq": seq, "old": old, "new": sent });
    let row = write::audited(&mut change, &user, "update", "land_parcel_corner", &id, details).await?;
    let reply =
        Reply::json(&register(&ctx, change.db(), &markets::active(&ctx, &user).await?, &parcel, &language).await?)?;
    Ok(write::done(change, reply, row))
}

/// `SetbackIn`.
pub(crate) struct Setback {
    footprint: Vec<Pt>,
    name: String,
    setback_m: f64,
}

fn coordinate(value: &Value) -> Option<Pt> {
    let pair = value.as_array().filter(|pair| pair.len() == 2)?;
    let grid = |v: &Value| v.as_f64().filter(|number| number.abs() < 1e12);
    Some((grid(&pair[0])?, grid(&pair[1])?))
}

impl Input for Setback {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let distance = |value: &Value| value.as_f64().filter(|number| *number > 0.0 && *number <= 1000.0);
        Ok(Self {
            footprint: fields.get("footprint", list(3, 5000, coordinate))?.required()?,
            name: fields.get("name", text(0, 255))?.or("Footprint".to_owned())?,
            setback_m: fields.get("setback_m", distance)?.required()?,
        })
    }
}

/// `subdivision._open`, which refuses a ring of less than three corners.
fn opened(ring: &[Pt]) -> Result<&[Pt], Stop> {
    let ring = match ring {
        [first, .., last] if (first.0 - last.0).hypot(first.1 - last.1) < CLOSED_M => &ring[..ring.len() - 1],
        _ => ring,
    };
    if ring.len() < 3 { Err(MISSING) } else { Ok(ring) }
}

fn to_segment(p: Pt, a: Pt, b: Pt) -> f64 {
    let (dx, dy) = (b.0 - a.0, b.1 - a.1);
    let length2 = dx * dx + dy * dy;
    let t = if length2 == 0.0 { 0.0 } else { (((p.0 - a.0) * dx + (p.1 - a.1) * dy) / length2).clamp(0.0, 1.0) };
    (p.0 - (a.0 + t * dx)).hypot(p.1 - (a.1 + t * dy))
}

fn inside(p: Pt, ring: &[Pt]) -> bool {
    let mut inside = false;
    for (i, &(x1, y1)) in ring.iter().enumerate() {
        let (x2, y2) = ring[(i + 1) % ring.len()];
        if (y1 > p.1) != (y2 > p.1) && p.0 < (x2 - x1) * (p.1 - y1) / (y2 - y1) + x1 {
            inside = !inside;
        }
    }
    inside
}

fn cross(p: Pt, q: Pt, r: Pt, s: Pt) -> bool {
    let turn = |o: Pt, a: Pt, b: Pt| (a.0 - o.0) * (b.1 - o.1) - (a.1 - o.1) * (b.0 - o.0);
    turn(r, s, p) * turn(r, s, q) < 0.0 && turn(p, q, r) * turn(p, q, s) < 0.0
}

/// `subdivision.setback_distances`: for each edge the distance, negative when the footprint is over
/// it, and whether it is.
fn distances(footprint: &[Pt], boundary: &[Pt]) -> Result<Vec<(f64, bool)>, Stop> {
    let (fp, bd) = (opened(footprint)?, opened(boundary)?);
    let mut out = Vec::new();
    for (j, &a) in bd.iter().enumerate() {
        let b = bd[(j + 1) % bd.len()];
        let mut best = f64::INFINITY;
        let mut which = None;
        for (i, &p) in fp.iter().enumerate() {
            let found = to_segment(p, a, b);
            if found < best {
                (best, which) = (found, Some(i));
            }
        }
        let mut crossing = false;
        for (i, &p) in fp.iter().enumerate() {
            let q = fp[(i + 1) % fp.len()];
            for corner in [a, b] {
                let found = to_segment(corner, p, q);
                if found < best - 1e-12 {
                    (best, which) = (found, None);
                }
            }
            if cross(p, q, a, b) {
                (best, which) = (0.0, Some(i));
                crossing = true;
            }
        }
        let encroaches = crossing || which.is_some_and(|i| !inside(fp[i], bd));
        out.push((if encroaches && best > 0.0 { -best } else { best }, encroaches));
    }
    Ok(out)
}

#[derive(Serialize)]
struct Edge {
    edge: usize,
    label: String,
    distance: f64,
    encroaches: bool,
    ok: bool,
}

#[derive(Serialize)]
struct Clearance {
    min_distance: f64,
    setback_m: f64,
    edges: Vec<Edge>,
    findings: Vec<read::Told>,
}

pub(crate) async fn setback(ctx: Ctx, user: Principal, new: Setback, mut change: Change) -> Result<Written, Stop> {
    let language = read::locale(&ctx)?.to_owned();
    let parcel = read::reachable(&ctx, change.db(), &user, ctx.id("parcel_id")?).await?;
    let stored = points(change.db(), &parcel.id.0).await?;
    let ring: Vec<Pt> = stored.iter().map(|p| Ok((p.e.float()?, p.n.float()?))).collect::<Result<_, Stop>>()?;
    if ring.len() < 3 {
        return Err(MISSING);
    }
    let mut edges = Vec::new();
    for (j, (distance, encroaches)) in distances(&new.footprint, &ring)?.into_iter().enumerate() {
        let label = format!("{}-{}", stored[j].label, stored[(j + 1) % stored.len()].label);
        let ok = distance >= new.setback_m - SLACK;
        let distance = format!("{distance:.3}").parse().map_err(|_| MISSING)?;
        edges.push(Edge { edge: j, label, distance, encroaches, ok });
    }
    let rows = edges
        .iter()
        .map(|e| (parcel.id.0.clone(), new.name.clone(), e.label.clone(), e.distance, new.setback_m))
        .collect();
    let subject = Subject { subdivisions: Vec::new(), setbacks: rows, corners: Vec::new() };
    let findings = told(&ctx, &language, &subject)?;
    let min_distance = edges.iter().map(|e| e.distance).reduce(f64::min).unwrap_or(0.0);
    let reply = Reply::json(&Clearance { min_distance, setback_m: new.setback_m, edges, findings })?;
    Ok(change.done(reply, History::Silent("nothing changes"), Events::Silent("nothing changes")))
}

#[cfg(test)]
mod tests {
    use super::*;

    const LOT: [Pt; 4] = [(0.0, 0.0), (20.0, 0.0), (20.0, 20.0), (0.0, 20.0)];

    #[test]
    fn a_footprint_inside_keeps_its_distance_and_one_over_an_edge_is_negative() {
        let house = [(5.0, 5.0), (10.0, 5.0), (10.0, 10.0), (5.0, 10.0)];
        let found = distances(&house, &LOT).unwrap();
        assert_eq!(found, [(5.0, false), (10.0, false), (10.0, false), (5.0, false)]);
        let over = [(-1.0, 5.0), (10.0, 5.0), (10.0, 10.0), (-1.0, 10.0)];
        assert_eq!(distances(&over, &LOT).unwrap()[3], (0.0, true));
    }

    #[test]
    fn the_parts_of_a_split_add_up() {
        let part = ("p".to_owned(), 60.0, 40.5, 100.0);
        let subject = Subject { subdivisions: vec![part], setbacks: Vec::new(), corners: Vec::new() };
        assert_eq!(areas_add_up(&subject).unwrap().len(), 1);
    }
}
