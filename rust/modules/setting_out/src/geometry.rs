//! Lines, arcs and spirals of an alignment, `stakeout_math.py`, and the arithmetic of Python beneath them.
//!
//! Coordinates are answered and stored with every digit, so each step is the one CPython takes.

use std::f64::consts::PI;

use oe_core::{Stop, num::sure};
use serde_json::{Value, json};

pub type Point = (f64, f64);

/// A tolerance in metres along an element.
const TOL: f64 = 1e-6;

/// `a * b` and what the rounding of it has lost.
fn product(a: f64, b: f64) -> (f64, f64) {
    let whole = a * b;
    (whole, a.mul_add(b, -whole))
}

/// `a + b` for `|a| >= |b|`, and what the rounding of it has lost.
fn fast_sum(a: f64, b: f64) -> (f64, f64) {
    let whole = a + b;
    (whole, (a - whole) + b)
}

/// `math.hypot(x, y)`. CPython measures with its own steps, not with those of the C library.
#[must_use]
pub fn hypot(x: f64, y: f64) -> f64 {
    let most = x.abs().max(y.abs());
    let exponent = i32::try_from((most.to_bits() >> 52) & 0x7ff).unwrap_or(0);
    if most == 0.0 || exponent == 0 || !most.is_finite() {
        return most;
    }
    let scale = 2.0_f64.powi(1022 - exponent);
    let (mut sum, mut low, mut lost) = (1.0_f64, 0.0_f64, 0.0_f64);
    for side in [x.abs(), y.abs()] {
        let side = side * scale;
        let (square, rest) = product(side, side);
        let (next, gone) = fast_sum(sum, square);
        sum = next;
        low += rest;
        lost += gone;
    }
    let length = (sum - 1.0 + (low + lost)).sqrt();
    let (square, rest) = product(-length, length);
    let (next, gone) = fast_sum(sum, square);
    let left = next - 1.0 + ((low + rest) + (lost + gone));
    (length + left / (2.0 * length)) / scale
}

/// `sum(values)`, which Python 3.12 adds with Neumaier's compensation.
pub fn total(values: impl Iterator<Item = f64>) -> f64 {
    let (mut sum, mut lost) = (0.0_f64, 0.0_f64);
    for value in values {
        let next = sum + value;
        lost += if sum.abs() >= value.abs() { (sum - next) + value } else { (value - next) + sum };
        sum = next;
    }
    if lost.is_finite() { sum + lost } else { sum }
}

/// `value % turn` for a positive `turn`.
fn modulo(value: f64, turn: f64) -> f64 {
    let rest = value % turn;
    if rest == 0.0 {
        0.0
    } else if rest < 0.0 {
        rest + turn
    } else {
        rest
    }
}

/// `f"{value:.{places}f}"`, for one place or more. A value exactly between two goes to the even one.
#[must_use]
pub fn fixed(value: f64, places: usize) -> String {
    let steps = value.abs() * 2.0_f64.powi(i32::try_from(places + 1).unwrap_or(1));
    if steps >= 1e15 || steps.fract() != 0.0 || steps % 2.0 != 1.0 {
        return format!("{value:.places$}");
    }
    let text = format!("{value:.0$}", places + 1);
    let even = text.as_bytes().iter().rev().nth(1).is_some_and(|digit| (digit - b'0').is_multiple_of(2));
    // The next number towards zero or away from it lies on the right side of the middle.
    let bits = if even { value.to_bits() - 1 } else { value.to_bits() + 1 };
    format!("{:.places$}", f64::from_bits(bits))
}

/// `round(value, places)`, for one place or more.
#[must_use]
pub fn round(value: f64, places: usize) -> f64 {
    fixed(value, places).parse().unwrap_or(f64::NAN)
}

/// `f"{value:g}"`.
pub fn general(value: f64) -> Result<String, Stop> {
    const LARGE: Stop = Stop::Forward("a number Python may write with an exponent");
    if value == 0.0 {
        return Ok("0".to_owned());
    }
    sure(value)?;
    let text = format!("{value:e}");
    let exponent: i32 = text.split_once('e').and_then(|(_, power)| power.parse().ok()).ok_or(LARGE)?;
    if exponent >= 5 {
        return if exponent == 5 && value.fract() == 0.0 { Ok(format!("{value}")) } else { Err(LARGE) };
    }
    let text = fixed(value, usize::try_from(5 - exponent).map_err(|_| LARGE)?);
    Ok(text.trim_end_matches('0').trim_end_matches('.').to_owned())
}

/// A clothoid: the curvature changes evenly from one end to the other. No radius is a straight.
#[derive(Debug, Clone, Copy)]
pub struct Spiral {
    pub start: Point,
    pub azimuth_deg: f64,
    pub length: f64,
    pub radius_start: Option<f64>,
    pub radius_end: Option<f64>,
    pub ccw: bool,
}

impl Spiral {
    fn curvature(&self, radius: Option<f64>) -> f64 {
        match radius {
            Some(radius) if radius != 0.0 => (if self.ccw { -1.0 } else { 1.0 }) / radius,
            _ => 0.0,
        }
    }

    /// The direction of the tangent in radians, clockwise from north.
    #[must_use]
    pub fn azimuth_at(&self, s: f64) -> f64 {
        let (from, to) = (self.curvature(self.radius_start), self.curvature(self.radius_end));
        self.azimuth_deg.to_radians() + from * s + (to - from) * s * s / (2.0 * self.length)
    }

    fn centre_at(&self, s: f64) -> Point {
        #[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)]
        let steps = (2 * (s / 2.0).ceil().max(0.0) as u32).max(16);
        let width = s / f64::from(steps);
        let (mut east, mut north) = (0.0_f64, 0.0_f64);
        for at in 0..=steps {
            let weight = if at == 0 || at == steps {
                1.0
            } else if at % 2 == 1 {
                4.0
            } else {
                2.0
            };
            let azimuth = self.azimuth_at(f64::from(at) * width);
            east += weight * azimuth.sin();
            north += weight * azimuth.cos();
        }
        (self.start.0 + east * width / 3.0, self.start.1 + north * width / 3.0)
    }

    fn point(&self, s: f64, offset: f64) -> Point {
        let (e, n) = self.centre_at(s);
        let azimuth = self.azimuth_at(s);
        (e + offset * azimuth.cos(), n - offset * azimuth.sin())
    }
}

#[derive(Debug, Clone, Copy)]
pub enum Element {
    Line { start: Point, end: Point },
    Arc { start: Point, center: Point, end: Point, ccw: bool },
    Spiral(Spiral),
}

impl Element {
    #[must_use]
    pub fn length(&self) -> f64 {
        match self {
            Self::Line { start, end } => hypot(end.0 - start.0, end.1 - start.1),
            Self::Arc { start, center, end, ccw } => {
                let from = (start.1 - center.1).atan2(start.0 - center.0);
                let to = (end.1 - center.1).atan2(end.0 - center.0);
                let swept = modulo(if *ccw { to - from } else { from - to }, 2.0 * PI);
                hypot(start.0 - center.0, start.1 - center.1) * if swept == 0.0 { 2.0 * PI } else { swept }
            }
            Self::Spiral(spiral) => spiral.length,
        }
    }

    fn point_on(&self, s: f64, offset: f64) -> Point {
        match self {
            Self::Line { start, end } => {
                let length = self.length();
                let length = if length == 0.0 { 1.0 } else { length };
                let (ux, uy) = ((end.0 - start.0) / length, (end.1 - start.1) / length);
                (start.0 + ux * s + uy * offset, start.1 + uy * s - ux * offset)
            }
            Self::Arc { start, center, ccw, .. } => {
                let radius = hypot(start.0 - center.0, start.1 - center.1);
                let from = (start.1 - center.1).atan2(start.0 - center.0);
                let angle = from + if *ccw { s / radius } else { -s / radius };
                let radius = if *ccw { radius + offset } else { radius - offset };
                (center.0 + radius * angle.cos(), center.1 + radius * angle.sin())
            }
            Self::Spiral(spiral) => spiral.point(s, offset),
        }
    }

    /// The direction in degrees in which the element ends.
    #[must_use]
    pub fn tangent_out(&self) -> f64 {
        match self {
            Self::Line { start, end } => (end.0 - start.0).atan2(end.1 - start.1).to_degrees(),
            Self::Arc { center, end, ccw, .. } => {
                let radial = (end.0 - center.0).atan2(end.1 - center.1);
                (radial + if *ccw { -PI / 2.0 } else { PI / 2.0 }).to_degrees()
            }
            Self::Spiral(spiral) => spiral.azimuth_at(spiral.length).to_degrees(),
        }
    }

    fn told(&self) -> Result<Value, Stop> {
        let point = |(e, n): Point| Ok::<_, Stop>(json!([sure(e)?, sure(n)?]));
        Ok(match self {
            Self::Line { start, end } => json!({"type": "line", "start": point(*start)?, "end": point(*end)?}),
            Self::Arc { start, center, end, ccw } => json!({
                "type": "arc", "start": point(*start)?, "center": point(*center)?, "end": point(*end)?, "ccw": ccw,
            }),
            Self::Spiral(_) => return Err(Stop::Forward("a spiral to be stored")),
        })
    }
}

#[derive(Debug, Clone)]
pub struct Alignment {
    pub elements: Vec<Element>,
    pub start_chainage: f64,
}

impl Alignment {
    #[must_use]
    pub fn length(&self) -> f64 {
        total(self.elements.iter().map(Element::length))
    }

    /// The point at a chainage, `offset` to the right of it. None beyond the ends.
    #[must_use]
    pub fn point_at(&self, chainage: f64, offset: f64) -> Option<Point> {
        let mut s = chainage - self.start_chainage;
        if s < -TOL || s > self.length() + TOL {
            return None;
        }
        let (last, before) = self.elements.split_last()?;
        for element in before {
            let length = element.length();
            if s <= length + TOL {
                return Some(element.point_on(s.max(0.0).min(length), offset));
            }
            s -= length;
        }
        Some(last.point_on(s.max(0.0).min(last.length()), offset))
    }

    /// Chainage and offset of a point beside a single straight, which is all the demo has.
    pub fn station_offset(&self, (e, n): Point) -> Result<(f64, f64), Stop> {
        const OTHER: Stop = Stop::Forward("a point to be placed on a longer alignment");
        let [line @ Element::Line { start, end }] = self.elements.as_slice() else { return Err(OTHER) };
        let length = line.length();
        let (ux, uy) = ((end.0 - start.0) / length, (end.1 - start.1) / length);
        let (px, py) = (e - start.0, n - start.1);
        let s = px * ux + py * uy;
        if !(-TOL..=length + TOL).contains(&s) {
            return Err(OTHER);
        }
        Ok((self.start_chainage + s, px * uy - py * ux))
    }

    /// `alignment_to_json`.
    pub fn told(&self, name: &str) -> Result<Value, Stop> {
        let elements = self.elements.iter().map(Element::told).collect::<Result<Vec<_>, _>>()?;
        Ok(json!({
            "name": name,
            "start_chainage": sure(self.start_chainage)?,
            "length": sure(round(self.length(), 4))?,
            "elements": elements,
        }))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn measures_as_python_does() {
        assert_eq!(hypot(3.0, -4.0), 5.0);
        assert_eq!(hypot(0.0, 0.0), 0.0);
        assert_eq!(hypot(3.729, -314931.629), 314931.62902207696);
        assert_eq!(hypot(-940.974, -818539.705), 818540.2458606147);
        assert_eq!(hypot(-630.173, 24689.136), 24697.17705399597);
    }

    #[test]
    fn rounds_as_python_does() {
        for (value, places, text) in
            [(0.125, 2, "0.12"), (0.375, 2, "0.38"), (-2.5, 1, "-2.5"), (2.675, 2, "2.67"), (0.0625, 3, "0.062")]
        {
            assert_eq!(fixed(value, places), text, "{value}");
        }
        for (value, text) in [(45.0, "45"), (12.345_678, "12.3457"), (100_000.0, "100000"), (0.5, "0.5")] {
            assert_eq!(general(value).ok().as_deref(), Some(text), "{value}");
        }
    }

    #[test]
    fn walks_a_line_and_an_arc() {
        let start = (0.0, 0.0);
        let arc = Element::Arc { start: (10.0, 0.0), center: (10.0, 10.0), end: (20.0, 10.0), ccw: true };
        let road = Alignment { elements: vec![Element::Line { start, end: (10.0, 0.0) }, arc], start_chainage: 5.0 };
        assert_eq!(round(road.length(), 4), 25.708);
        assert_eq!(road.point_at(10.0, 1.0), Some((5.0, -1.0)));
        assert!(road.point_at(4.0, 0.0).is_none() && road.point_at(31.0, 0.0).is_none());
        let (e, n) = road.point_at(5.0 + road.length(), 0.0).unwrap();
        assert!((e - 20.0).abs() < 1e-9 && (n - 10.0).abs() < 1e-9);
    }
}
