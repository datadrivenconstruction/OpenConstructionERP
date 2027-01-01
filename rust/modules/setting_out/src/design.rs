//! An alignment designed by its intersection points, `alignment_design.py` and `alignment_router.py`.

use std::f64::consts::PI;

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Update, Written,
    body::{list, stripped, text},
    json::{dumps, equal, truthy},
    num::sure,
};
use serde::Serialize;
use serde_json::{Value, json};

use crate::{
    geometry::{Alignment, Element, Point, hypot, round},
    owned,
    road::{Checked, MANY, Overlap, Told, findings, multiples, number},
    write_more::{NewRequest, OF_REQUEST, Tolerance, audited, done, insert_request},
};

const ROAD: &str = "Access road A";
const ROAD_FILE: &str = include_str!("../../../../backend/app/modules/setting_out/demo/riverside/access_road.json");
const DEMO_REFERENCE: &str = "Demo values, not a standard";
/// The least radius in metres for a design speed in km/h. A country pack may bring a table of its
/// own; none does.
const LEAST_RADIUS: [(f64, f64); 9] = [
    (30.0, 25.0),
    (40.0, 40.0),
    (50.0, 60.0),
    (60.0, 100.0),
    (70.0, 150.0),
    (80.0, 220.0),
    (90.0, 300.0),
    (100.0, 400.0),
    (120.0, 650.0),
];

struct Ip {
    at: Point,
    radius: f64,
    name: String,
}

impl Ip {
    fn read(value: &Value) -> Option<Self> {
        let fields = Fields::of(value)?;
        let place =
            |name: &str| fields.get(name, number).ok()?.required().ok().filter(|value: &f64| value.abs() <= 1e8);
        let radius = fields.get("radius", number).ok()?.or(0.0).ok()?;
        let name = fields.get("name", text(0, 32)).ok()?.or(String::new()).ok()?;
        (0.0..=100_000.0).contains(&radius).then_some(Self { at: (place("e")?, place("n")?), radius, name })
    }
}

pub struct Design {
    name: String,
    ips: Vec<Ip>,
    start: f64,
    speed: Option<f64>,
    tick: f64,
    label: f64,
}

impl Input for Design {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let most = |most: f64| move |value: &Value| number(value).filter(|number| *number > 0.0 && *number <= most);
        Ok(Self {
            name: fields.get("name", stripped(0, 255))?.or(String::new())?,
            ips: fields.get("ips", list(2, 500, Ip::read))?.required()?,
            start: fields
                .get("start_chainage", |value: &Value| number(value).filter(|number| number.abs() <= 1e7))?
                .or(0.0)?,
            speed: fields.get("design_speed_kmh", most(400.0))?.optional(),
            tick: fields.get("tick_interval", most(10_000.0))?.or(20.0)?,
            label: fields.get("label_interval", most(100_000.0))?.or(100.0)?,
        })
    }
}

#[derive(Serialize)]
struct Curve {
    #[serde(rename = "ref")]
    name: String,
    ip_index: usize,
    radius: f64,
    deflection_deg: f64,
    left: bool,
    tangent: f64,
    arc_length: f64,
    external: f64,
    tc: [f64; 2],
    ct: [f64; 2],
    centre: [f64; 2],
    tc_chainage: f64,
    ct_chainage: f64,
    below_min: bool,
}

#[derive(Serialize)]
struct LeastRadius {
    radius_m: f64,
    speed_kmh: f64,
    source: &'static str,
    reference: &'static str,
    country: &'static str,
}

#[derive(Serialize)]
struct Tick {
    chainage: f64,
    e: f64,
    n: f64,
    labelled: bool,
}

#[derive(Serialize)]
pub struct Designed {
    length: f64,
    start_chainage: f64,
    fits: bool,
    curves: Vec<Curve>,
    overlaps: Vec<Overlap>,
    min_radius: Option<LeastRadius>,
    ticks: Vec<Tick>,
    alignment: Option<Value>,
    findings: Vec<Told>,
    saved: bool,
}

fn rounded(value: f64, places: usize) -> Result<f64, Stop> {
    sure(round(value, places))
}

fn shown((e, n): Point) -> Result<[f64; 2], Stop> {
    Ok([rounded(e, 4)?, rounded(n, 4)?])
}

fn least_radius(speed: Option<f64>) -> Option<LeastRadius> {
    let speed = speed?;
    let row = LEAST_RADIUS.iter().find(|(known, _)| *known >= speed - 1e-9).or(LEAST_RADIUS.last());
    row.map(|(speed_kmh, radius_m)| LeastRadius {
        radius_m: *radius_m,
        speed_kmh: *speed_kmh,
        source: "demo",
        reference: DEMO_REFERENCE,
        country: "",
    })
}

/// The directions and the lengths of the legs.
fn legs(ips: &[Ip]) -> Result<Vec<(Point, f64)>, Stop> {
    ips.windows(2)
        .map(|pair| {
            let (dx, dy) = (pair[1].at.0 - pair[0].at.0, pair[1].at.1 - pair[0].at.1);
            let length = hypot(dx, dy);
            if length < 1e-9 {
                return Err(Stop::Forward("two intersection points in one place"));
            }
            Ok(((dx / length, dy / length), length))
        })
        .collect()
}

/// Curves, overlaps, ticks and findings. Nothing is saved.
fn compute(ctx: &Ctx, design: &Design) -> Result<Designed, Stop> {
    let ips = &design.ips;
    let legs = legs(ips)?;
    let name = |at: usize| if ips[at].name.is_empty() { format!("IP{at}") } else { ips[at].name.clone() };
    let least = least_radius(design.speed);
    // At every inner point: the length of the tangent and how far the road turns, None without a curve.
    let mut tangents = vec![0.0_f64; ips.len()];
    let mut corners: Vec<(usize, Option<f64>)> = Vec::new();
    for at in 1..ips.len() - 1 {
        let ((u1, _), (u2, _)) = (legs[at - 1], legs[at]);
        let cross = u1.0 * u2.1 - u1.1 * u2.0;
        let dot = (u1.0 * u2.0 + u1.1 * u2.1).clamp(-1.0, 1.0);
        let turn = cross.atan2(dot);
        if ips[at].radius <= 0.0 || turn.abs() < 1e-9 {
            if turn.abs() >= 1e-9 {
                corners.push((at, None));
            }
            continue;
        }
        if (turn.abs() - PI).abs() < 1e-6 {
            return Err(Stop::Forward("an alignment that doubles back"));
        }
        tangents[at] = ips[at].radius * (turn.abs() / 2.0).tan();
        corners.push((at, Some(turn)));
    }
    let mut overlaps = Vec::new();
    for (at, (_, length)) in legs.iter().enumerate() {
        let need = tangents[at] + tangents[at + 1];
        if need > length + 1e-6 {
            let a = if tangents[at] == 0.0 { name(at + 1) } else { name(at) };
            let b = if tangents[at] == 0.0 { a.clone() } else { name(at + 1) };
            overlaps.push(Overlap { a, b, need: rounded(need, 4)?, have: rounded(*length, 4)? });
        }
    }
    let (mut elements, mut curves): (Vec<Element>, Vec<Curve>) = (Vec::new(), Vec::new());
    let (mut cursor, mut run) = (ips[0].at, design.start);
    for (at, turn) in corners {
        let corner = ips[at].at;
        let Some(turn) = turn else {
            run += hypot(corner.0 - cursor.0, corner.1 - cursor.1);
            elements.push(Element::Line { start: cursor, end: corner });
            cursor = corner;
            continue;
        };
        let ((u1, _), (u2, _)) = (legs[at - 1], legs[at]);
        let (left, radius, tangent) = (turn > 0.0, ips[at].radius, tangents[at]);
        let tc = (corner.0 - u1.0 * tangent, corner.1 - u1.1 * tangent);
        let ct = (corner.0 + u2.0 * tangent, corner.1 + u2.1 * tangent);
        let normal = if left { (-u1.1, u1.0) } else { (u1.1, -u1.0) };
        let centre = (tc.0 + normal.0 * radius, tc.1 + normal.1 * radius);
        let straight = hypot(tc.0 - cursor.0, tc.1 - cursor.1);
        if straight > 1e-9 {
            elements.push(Element::Line { start: cursor, end: tc });
        }
        run += straight;
        let arc = radius * turn.abs();
        curves.push(Curve {
            name: name(at),
            ip_index: at,
            radius,
            deflection_deg: rounded(turn.abs().to_degrees(), 6)?,
            left,
            tangent: rounded(tangent, 4)?,
            arc_length: rounded(arc, 4)?,
            external: rounded(radius * (1.0 / (turn.abs() / 2.0).cos() - 1.0), 4)?,
            tc: shown(tc)?,
            ct: shown(ct)?,
            centre: shown(centre)?,
            tc_chainage: rounded(run, 4)?,
            ct_chainage: rounded(run + arc, 4)?,
            below_min: least.as_ref().is_some_and(|least| radius < least.radius_m - 1e-9),
        });
        elements.push(Element::Arc { start: tc, center: centre, end: ct, ccw: left });
        run += arc;
        cursor = ct;
    }
    let last = ips[ips.len() - 1].at;
    if hypot(last.0 - cursor.0, last.1 - cursor.1) > 1e-9 {
        elements.push(Element::Line { start: cursor, end: last });
    }
    let fits = overlaps.is_empty();
    let alignment = Alignment { elements, start_chainage: design.start };
    let limits = least.as_ref().map(|least| (least.radius_m, least.speed_kmh));
    let checked = Checked {
        curves: curves.iter().map(|curve| (curve.name.clone(), curve.radius, limits)).collect(),
        overlaps: overlaps.clone(),
        ..Checked::default()
    };
    Ok(Designed {
        length: if fits { rounded(alignment.length(), 4)? } else { 0.0 },
        start_chainage: design.start,
        fits,
        curves,
        overlaps,
        min_radius: least,
        ticks: if fits { ticks(&alignment, design)? } else { Vec::new() },
        alignment: if fits { Some(told(&alignment, design)?) } else { None },
        findings: findings(ctx, &checked)?,
        saved: false,
    })
}

fn ticks(alignment: &Alignment, design: &Design) -> Result<Vec<Tick>, Stop> {
    let length = alignment.length();
    let end = design.start + length;
    #[allow(clippy::cast_precision_loss)]
    let work = length / design.tick * alignment.elements.len() as f64;
    if work > 20.0 * MANY {
        return Err(Stop::Forward("very many ticks"));
    }
    let mut found = Vec::new();
    for chainage in multiples(design.start, end, design.tick)?.take_while(|chainage| *chainage <= end + 1e-9) {
        let labels = chainage / design.label;
        let at = rounded(chainage, 6)?;
        let (e, n) = alignment.point_at(at.min(end), 0.0).ok_or(Stop::Forward("a tick beyond the alignment"))?;
        found.push(Tick {
            chainage: at,
            e: rounded(e, 4)?,
            n: rounded(n, 4)?,
            labelled: (labels - labels.round_ties_even()).abs() < 1e-9,
        });
    }
    Ok(found)
}

/// The alignment as it is stored: what can be staked, and the points it was designed from.
fn told(alignment: &Alignment, design: &Design) -> Result<Value, Stop> {
    let mut told = alignment.told(&design.name)?;
    let ips: Vec<Value> =
        design.ips.iter().map(|ip| json!({"e": ip.at.0, "n": ip.at.1, "radius": ip.radius, "name": ip.name})).collect();
    told["ips"] = Value::Array(ips);
    told["design_speed_kmh"] = json!(design.speed);
    Ok(told)
}

fn nothing_saved(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("nothing is saved"), Events::Silent("nothing is saved"))
}

pub async fn preview(ctx: Ctx, _: Principal, design: Design, change: Change) -> Result<Written, Stop> {
    let reply = Reply::json(&compute(&ctx, &design)?)?;
    Ok(nothing_saved(change, reply))
}

/// Put the design on a request that is locked.
async fn save(
    user: &Principal,
    id: &str,
    design: &Design,
    mut designed: Designed,
    mut change: Change,
) -> Result<Written, Stop> {
    let alignment = designed.alignment.as_ref().ok_or(Stop::Forward("curves that overlap"))?;
    let stored: Option<Option<String>> =
        sqlx::query_scalar("SELECT alignment::text FROM oe_setting_out_request WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let stored = stored.ok_or(Stop::Forward("no such request"))?;
    let stored: Option<Value> =
        stored.and_then(|text| serde_json::from_str(&text).ok()).filter(|old: &Value| !old.is_null());
    if stored.as_ref().is_none_or(|old| !equal(old, alignment)) {
        let mut update = Update::new("oe_setting_out_request");
        update.put("alignment", dumps(alignment), "::text::json");
        update.run(id, change.db()).await?;
    }
    let details = json!({
        "alignment": {"ips": design.ips.len(), "length": designed.length, "name": design.name},
        "had_alignment": stored.is_some(),
    });
    audited(&mut change, user, "update", id, details).await?;
    designed.saved = true;
    let reply = Reply::json(&designed)?;
    Ok(done(change, reply))
}

pub async fn put_alignment(ctx: Ctx, user: Principal, design: Design, change: Change) -> Result<Written, Stop> {
    let id = ctx.id("request_id")?;
    owned(&ctx, &user, OF_REQUEST, id).await?;
    let designed = compute(&ctx, &design)?;
    save(&user, id, &design, designed, change).await
}

/// The access road of the demo on a request of its own, which a second call shows as it is.
pub async fn load_demo_road(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    const ODD: Stop = Stop::Forward("a demo road of another shape");
    let project = ctx.project()?;
    let file: Value = serde_json::from_str(ROAD_FILE).map_err(|_| ODD)?;
    let points = |value: &Value| value.as_array()?.iter().map(Ip::read).collect::<Option<Vec<_>>>();
    let mut design = Design {
        name: file["name"].as_str().ok_or(ODD)?.to_owned(),
        ips: points(&file["ips"]).ok_or(ODD)?,
        start: number(&file["start_chainage"]).ok_or(ODD)?,
        speed: number(&file["design_speed_kmh"]),
        tick: 20.0,
        label: 100.0,
    };
    let held: Option<(String, Option<String>)> = sqlx::query_as(
        "SELECT id, alignment::text FROM oe_setting_out_request WHERE project_id = $1 AND name = $2 \
         ORDER BY code, id LIMIT 1",
    )
    .bind(project)
    .bind(ROAD)
    .fetch_optional(change.db())
    .await?;
    let id = match held {
        Some((id, stored)) => {
            let stored: Value = stored.map_or(Ok(Value::Null), |text| serde_json::from_str(&text)).map_err(|_| ODD)?;
            if let Some(ips) = stored.get("ips").filter(|ips| truthy(ips)) {
                // Python takes the points as they are stored, however many.
                design.ips = points(ips).filter(|ips| ips.len() >= 2).ok_or(ODD)?;
                let reply = Reply::json(&compute(&ctx, &design)?)?;
                return Ok(nothing_saved(change, reply));
            }
            id
        }
        None => {
            let new = NewRequest {
                name: ROAD.to_owned(),
                item_type: "centreline".to_owned(),
                control_ref: "CP1, CP2".to_owned(),
                ..NewRequest::default()
            };
            insert_request(&mut change, &user, project, &new, &Tolerance::DEMO).await?
        }
    };
    let designed = compute(&ctx, &design)?;
    save(&user, &id, &design, designed, change).await
}
