//! Boundary ring geometry, `geometry.py` of the module: the same order of operations on doubles.

use oe_core::{Stop, num::Num};

pub type Pt = (f64, f64);
const EPS: f64 = 1e-6;

fn same(a: Pt, b: Pt) -> bool {
    (a.0 - b.0).abs() <= 1e-4 && (a.1 - b.1).abs() <= 1e-4
}

/// The ring without its closing vertex, when it repeats the first.
pub fn open_ring(ring: &[Pt]) -> &[Pt] {
    match ring {
        [first, .., last] if same(*first, *last) => &ring[..ring.len() - 1],
        _ => ring,
    }
}

/// The exact plane area of a ring of stored coordinates, closing vertex optional.
pub fn shoelace_area(ring: &[(Num, Num)]) -> Result<Num, Stop> {
    let mut points = ring;
    if let [first, .., last] = ring
        && same((first.0.float()?, first.1.float()?), (last.0.float()?, last.1.float()?))
    {
        points = &ring[..ring.len() - 1];
    }
    if points.len() < 3 {
        return Ok(Num::ZERO);
    }
    let mut total = Num::ZERO;
    for (i, (x1, y1)) in points.iter().enumerate() {
        let (x2, y2) = points[(i + 1) % points.len()];
        total = total.plus(x1.times(y2)?.minus(x2.times(*y1)?)?)?;
    }
    total.abs().over(Num::new(2, 0))
}

fn shifted(ring: &[Pt], origin: Pt) -> Vec<Pt> {
    open_ring(ring).iter().map(|p| (p.0 - origin.0, p.1 - origin.1)).collect()
}

/// The vertices in turn, each with the one that follows.
fn edges(ring: &[Pt]) -> impl Iterator<Item = (Pt, Pt)> + '_ {
    (0..ring.len()).map(|i| (ring[i], ring[(i + 1) % ring.len()]))
}

fn counter_clockwise(mut ring: Vec<Pt>) -> Vec<Pt> {
    let signed: f64 = edges(&ring).map(|(a, b)| a.0 * b.1 - b.0 * a.1).sum::<f64>() / 2.0;
    if signed < 0.0 {
        ring.reverse();
    }
    ring
}

fn cross(o: Pt, a: Pt, b: Pt) -> f64 {
    (a.0 - o.0) * (b.1 - o.1) - (a.1 - o.1) * (b.0 - o.0)
}

fn distance(a: Pt, b: Pt) -> f64 {
    (a.0 - b.0).hypot(a.1 - b.1)
}

fn on_segment(a: Pt, b: Pt, p: Pt) -> bool {
    a.0.min(b.0) - EPS <= p.0 && p.0 <= a.0.max(b.0) + EPS && a.1.min(b.1) - EPS <= p.1 && p.1 <= a.1.max(b.1) + EPS
}

fn segments_intersect(p: Pt, q: Pt, r: Pt, s: Pt) -> bool {
    let (d1, d2) = (cross(r, s, p), cross(r, s, q));
    let (d3, d4) = (cross(p, q, r), cross(p, q, s));
    let apart = |a: f64, b: f64| (a > EPS && b < -EPS) || (a < -EPS && b > EPS);
    if apart(d1, d2) && apart(d3, d4) {
        return true;
    }
    [(d1, r, s, p), (d2, r, s, q), (d3, p, q, r), (d4, p, q, s)]
        .into_iter()
        .any(|(d, a, b, c)| d.abs() <= EPS && on_segment(a, b, c))
}

/// Whether two edges that do not follow each other touch or cross, or an edge has no length.
pub fn self_intersects(ring: &[Pt]) -> bool {
    let pts = shifted(ring, ring.first().copied().unwrap_or_default());
    let n = pts.len();
    if edges(&pts).any(|(a, b)| distance(a, b) <= EPS) {
        return true;
    }
    (0..n).any(|i| {
        (i + 2..n).any(|j| !(i == 0 && j == n - 1) && segments_intersect(pts[i], pts[i + 1], pts[j], pts[(j + 1) % n]))
    })
}

/// Positions along `pq` (0..1) where the segment `rs` meets it.
fn params(p: Pt, q: Pt, r: Pt, s: Pt, out: &mut Vec<f64>) {
    let (dx, dy) = (q.0 - p.0, q.1 - p.1);
    let (ex, ey) = (s.0 - r.0, s.1 - r.1);
    let den = dx * ey - dy * ex;
    let length2 = dx * dx + dy * dy;
    if length2 <= 0.0 {
        return;
    }
    let scale = length2 * (ex * ex + ey * ey);
    if den.abs() <= EPS * (if scale == 0.0 { 1.0 } else { scale }).sqrt() {
        if cross(p, q, r).abs() > EPS * length2.sqrt() {
            return;
        }
        for pt in [r, s] {
            let t = ((pt.0 - p.0) * dx + (pt.1 - p.1) * dy) / length2;
            if (-EPS..=1.0 + EPS).contains(&t) {
                out.push(t.clamp(0.0, 1.0));
            }
        }
        return;
    }
    let t = ((r.0 - p.0) * ey - (r.1 - p.1) * ex) / den;
    let u = ((r.0 - p.0) * dy - (r.1 - p.1) * dx) / den;
    if (-EPS..=1.0 + EPS).contains(&t) && (-EPS..=1.0 + EPS).contains(&u) {
        out.push(t.clamp(0.0, 1.0));
    }
}

fn point_segment(p: Pt, a: Pt, b: Pt) -> f64 {
    let (dx, dy) = (b.0 - a.0, b.1 - a.1);
    let length2 = dx * dx + dy * dy;
    let t = if length2 == 0.0 { 0.0 } else { (((p.0 - a.0) * dx + (p.1 - a.1) * dy) / length2).clamp(0.0, 1.0) };
    distance(p, (a.0 + t * dx, a.1 + t * dy))
}

fn inside(p: Pt, ring: &[Pt]) -> bool {
    edges(ring)
        .filter(|(a, b)| (a.1 > p.1) != (b.1 > p.1) && p.0 < a.0 + (p.1 - a.1) * (b.0 - a.0) / (b.1 - a.1))
        .count()
        % 2
        == 1
}

#[derive(PartialEq)]
enum Place {
    Inside,
    Outside,
    /// On an edge that runs the same way.
    Same,
    Opposite,
}

fn place(p: Pt, direction: Pt, ring: &[Pt]) -> Place {
    for (a, b) in edges(ring) {
        if point_segment(p, a, b) <= EPS * 10.0 {
            let dot = direction.0 * (b.0 - a.0) + direction.1 * (b.1 - a.1);
            return if dot > 0.0 { Place::Same } else { Place::Opposite };
        }
    }
    if inside(p, ring) { Place::Inside } else { Place::Outside }
}

/// The signed area under the parts of `a`'s boundary that lie in `b`.
fn boundary_inside(a: &[Pt], b: &[Pt], keep_same: bool) -> f64 {
    let mut total = 0.0;
    for (p, q) in edges(a) {
        let mut cuts = vec![0.0, 1.0];
        for (r, s) in edges(b) {
            params(p, q, r, s, &mut cuts);
        }
        cuts.sort_by(f64::total_cmp);
        cuts.dedup_by(|x, y| x == y);
        for pair in cuts.windows(2) {
            let (t0, t1) = (pair[0], pair[1]);
            if t1 - t0 <= 1e-12 {
                continue;
            }
            let s = (p.0 + (q.0 - p.0) * t0, p.1 + (q.1 - p.1) * t0);
            let e = (p.0 + (q.0 - p.0) * t1, p.1 + (q.1 - p.1) * t1);
            let found = place(((s.0 + e.0) / 2.0, (s.1 + e.1) / 2.0), (q.0 - p.0, q.1 - p.1), b);
            if found == Place::Inside || (keep_same && found == Place::Same) {
                total += (s.0 * e.1 - e.0 * s.1) / 2.0;
            }
        }
    }
    total
}

/// The lowest and the highest corner of the box around a ring.
fn bounds(ring: &[Pt]) -> (Pt, Pt) {
    let start = ((f64::INFINITY, f64::INFINITY), (f64::NEG_INFINITY, f64::NEG_INFINITY));
    ring.iter().fold(start, |(low, high), p| ((low.0.min(p.0), low.1.min(p.1)), (high.0.max(p.0), high.1.max(p.1))))
}

/// Whether the boxes of two rings are further apart than `margin`.
pub fn boxes_apart(a: &[Pt], b: &[Pt], margin: f64) -> bool {
    let ((a_low, a_high), (b_low, b_high)) = (bounds(a), bounds(b));
    a_high.0 + margin < b_low.0
        || b_high.0 + margin < a_low.0
        || a_high.1 + margin < b_low.1
        || b_high.1 + margin < a_low.1
}

/// The area two simple polygons share, nothing for neighbours that only touch.
pub fn intersection_area(a: &[Pt], b: &[Pt]) -> f64 {
    if open_ring(a).len() < 3 || open_ring(b).len() < 3 || boxes_apart(a, b, 0.0) {
        return 0.0;
    }
    let origin = a[0];
    let (ra, rb) = (counter_clockwise(shifted(a, origin)), counter_clockwise(shifted(b, origin)));
    let area = boundary_inside(&ra, &rb, true) + boundary_inside(&rb, &ra, false);
    if area > 1e-9 { area } else { 0.0 }
}

/// The shortest distance between two boundaries; nothing when they touch or cross.
pub fn boundary_gap(a: &[Pt], b: &[Pt]) -> f64 {
    let origin = a.first().copied().unwrap_or_default();
    let (ra, rb) = (shifted(a, origin), shifted(b, origin));
    let mut best = f64::INFINITY;
    for (p, q) in edges(&ra) {
        for (r, s) in edges(&rb) {
            if segments_intersect(p, q, r, s) {
                return 0.0;
            }
            for found in
                [point_segment(p, r, s), point_segment(q, r, s), point_segment(r, p, q), point_segment(s, p, q)]
            {
                best = best.min(found);
            }
        }
    }
    if best <= EPS { 0.0 } else { best }
}

/// The reference values are those `geometry.py` gives for the same rings.
#[cfg(test)]
mod tests {
    use super::*;

    const SQUARE: [Pt; 4] = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)];

    fn near(a: f64, b: f64) -> bool {
        (a - b).abs() < 1e-9
    }

    #[test]
    fn shared_area_and_gap_are_those_of_python() {
        let half = [(5.0, 5.0), (15.0, 5.0), (15.0, 15.0), (5.0, 15.0)];
        assert!(near(intersection_area(&SQUARE, &half), 25.0));
        let touching = [(10.0, 0.0), (20.0, 0.0), (20.0, 10.0), (10.0, 10.0)];
        assert!(near(intersection_area(&SQUARE, &touching), 0.0));
        assert!(near(boundary_gap(&SQUARE, &touching), 0.0));
        let apart = [(10.03, 0.0), (20.0, 0.0), (20.0, 10.0), (10.02, 10.0)];
        assert!(near(boundary_gap(&SQUARE, &apart), 0.019_999_999_999_999_574));
        assert!(boxes_apart(&SQUARE, &apart, 0.0));
        let within = [(2.0, 2.0), (4.0, 2.0), (4.0, 4.0), (2.0, 4.0), (2.0, 2.0)];
        assert!(near(intersection_area(&SQUARE, &within), 4.0));
        assert!(near(boundary_gap(&SQUARE, &within), 2.0));
        assert!(near(intersection_area(&SQUARE, &SQUARE), 100.0));
        let clockwise =
            [(500_000.1, 5_000_000.1), (500_000.1, 5_000_030.4), (500_040.7, 5_000_030.4), (500_040.7, 5_000_000.1)];
        let triangle = [(500_020.2, 5_000_010.3), (500_060.5, 5_000_010.3), (500_040.25, 5_000_050.9)];
        assert!(near(intersection_area(&clockwise, &triangle), 312.291_373_160_048_8));
    }

    #[test]
    fn a_ring_that_crosses_itself_or_repeats_a_point_is_found() {
        assert!(self_intersects(&[(0.0, 0.0), (10.0, 10.0), (10.0, 0.0), (0.0, 10.0)]));
        assert!(self_intersects(&[(0.0, 0.0), (0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]));
        let closed: Vec<Pt> = SQUARE.iter().copied().chain([SQUARE[0]]).collect();
        assert!(!self_intersects(&closed));
        assert_eq!(open_ring(&closed).len(), 4);
    }

    #[test]
    fn the_stored_area_is_exact() {
        let n = |text: &str| Num::read(text).unwrap().unwrap();
        let ring = [
            (n("500000.1234"), n("5000000.5678")),
            (n("500013.0001"), n("5000000.9000")),
            (n("500007.7777"), n("5000011.1111")),
        ];
        assert_eq!(shoelace_area(&ring).unwrap().round_even(4).unwrap().to_string(), "66.6101");
    }
}
