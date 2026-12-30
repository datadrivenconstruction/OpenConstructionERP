//! Photos of the same place on two days. A `POST` that changes nothing.

use std::collections::HashSet;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Module, Principal, Reply, Rule, State, Stop, Written, ask, body, moment,
    stored::{Fraction, Id, failed, plain},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::parts::NO_HISTORY;

pub fn add(module: Module) -> Module {
    module
        .write(
            "photos_before_after",
            Method::POST,
            "/api/v1/daily-diary/photos/before-after",
            Access::Project { permission: Some("daily_diary.read"), rule: Rule::Shared },
            State::On,
            before_after,
        )
        .reading(|ctx| Asked::read(ctx).map(drop))
}

struct Asked {
    first: String,
    second: String,
    radius: f64,
}

/// The day of a `datetime`, which may be sent as a day.
fn day(ctx: &Ctx, name: &str) -> Result<String, Stop> {
    let sent = ask::required(ctx.query(name))?;
    let value = Value::from(sent);
    let known = body::day(&value).is_some() || body::moment(&value).is_some();
    if known { Ok(sent[..10].to_owned()) } else { Err(Stop::Forward("a moment that Python may refuse")) }
}

fn metres(text: &str) -> Option<f64> {
    let digits = |part: &str| (1..10).contains(&part.len()) && part.bytes().all(|b| b.is_ascii_digit());
    let (whole, part) = text.split_once('.').unwrap_or((text, "0"));
    let number: f64 = (digits(whole) && digits(part)).then(|| text.parse().ok())??;
    (number <= 10_000.0).then_some(number)
}

impl Asked {
    fn read(ctx: &Ctx) -> Result<Self, Stop> {
        let radius = ctx.query("location_radius_m").map_or(Some(15.0), metres);
        Ok(Self {
            first: day(ctx, "date_a")?,
            second: day(ctx, "date_b")?,
            radius: radius.ok_or(Stop::Forward("a radius that Python may refuse"))?,
        })
    }
}

#[derive(FromRow)]
struct Place {
    id: Id,
    day: String,
    taken_at: String,
    lat: f64,
    lng: f64,
}

/// Python looks at the last 10,000 photos of a project.
const PLACES: &str = concat!(
    "SELECT p.id, to_char(p.taken_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS day, ",
    moment!("p.taken_at"),
    " AS taken_at, p.lat, p.lng FROM (SELECT id, taken_at, lat, lng FROM oe_daily_diary_photo WHERE project_id = $1 ",
    "ORDER BY taken_at DESC LIMIT 10000) p WHERE p.lat IS NOT NULL AND p.lng IS NOT NULL ",
    "AND to_char(p.taken_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') IN ($2, $3) ORDER BY p.taken_at DESC"
);

/// The distance on a sphere, step by step as in Python.
fn distance(a: &Place, b: &Place) -> f64 {
    let (from, to) = (a.lat.to_radians(), b.lat.to_radians());
    let (up, along) = ((b.lat - a.lat).to_radians(), (b.lng - a.lng).to_radians());
    let half = (up / 2.0).sin().powi(2) + from.cos() * to.cos() * (along / 2.0).sin().powi(2);
    2.0 * 6_371_000.0 * half.sqrt().asin()
}

/// `round(value, 4)`
fn four_places(value: f64) -> Result<Fraction, Stop> {
    let rounded = format!("{value:.4}").parse().ok().filter(|rounded| plain(*rounded));
    rounded.map(Fraction).ok_or(Stop::Forward("a distance that is no number"))
}

#[derive(Serialize)]
struct Pair {
    photo_a_id: Id,
    photo_b_id: Id,
    distance_m: Fraction,
    date_a: String,
    date_b: String,
}

#[derive(Serialize)]
struct Pairs<'a> {
    project_id: &'a str,
    pairs: Vec<Pair>,
}

/// Each photo of the first day with the nearest one of the second that is still free.
fn matched(places: &[Place], asked: &Asked) -> Result<Vec<Pair>, Stop> {
    let mut used = HashSet::new();
    let mut pairs = Vec::new();
    for a in places.iter().filter(|place| place.day == asked.first) {
        let mut best: Option<(f64, &Place)> = None;
        for b in places.iter().filter(|place| place.day == asked.second) {
            let far = distance(a, b);
            if !used.contains(b.id.0.as_str()) && far <= asked.radius && best.is_none_or(|(least, _)| far < least) {
                best = Some((far, b));
            }
        }
        if let Some((far, b)) = best {
            used.insert(b.id.0.as_str());
            pairs.push(Pair {
                photo_a_id: Id(a.id.0.clone()),
                photo_b_id: Id(b.id.0.clone()),
                distance_m: four_places(far)?,
                date_a: a.taken_at.clone(),
                date_b: b.taken_at.clone(),
            });
        }
    }
    Ok(pairs)
}

async fn before_after(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let (project, asked) = (ctx.project()?, Asked::read(&ctx)?);
    let places: Vec<Place> = sqlx::query_as(PLACES)
        .bind(project)
        .bind(&asked.first)
        .bind(&asked.second)
        .fetch_all(change.db())
        .await
        .map_err(failed)?;
    let reply = Reply::json(&Pairs { project_id: project, pairs: matched(&places, &asked)? })?;
    Ok(change.done(reply, NO_HISTORY, Events::Silent("nothing is changed")))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn place(id: &str, day: &str, lat: f64, lng: f64) -> Place {
        Place { id: Id(id.into()), day: day.into(), taken_at: format!("{day}T08:00:00Z"), lat, lng }
    }

    #[test]
    fn a_photo_is_used_once() {
        let places = [
            place("a", "2026-05-01", 52.5, 13.4),
            place("b", "2026-05-01", 52.5, 13.4),
            place("c", "2026-05-02", 52.50001, 13.4),
            place("d", "2026-05-02", 52.5, 13.4),
        ];
        let asked = Asked { first: "2026-05-01".into(), second: "2026-05-02".into(), radius: 15.0 };
        let pairs = matched(&places, &asked).unwrap();
        let found: Vec<_> = pairs.iter().map(|p| (p.photo_a_id.0.as_str(), p.photo_b_id.0.as_str())).collect();
        assert_eq!(found, [("a", "d"), ("b", "c")]);
        assert_eq!(pairs[0].distance_m, Fraction(0.0));
        assert_eq!(pairs[1].distance_m, Fraction(1.1119));
    }

    #[test]
    fn radii() {
        assert_eq!([metres("15"), metres("0.5"), metres("10000")], [Some(15.0), Some(0.5), Some(10_000.0)]);
        for other in ["", "-1", "1e3", "10000.1", "nan", ".5", "5."] {
            assert!(metres(other).is_none(), "{other}");
        }
    }
}
