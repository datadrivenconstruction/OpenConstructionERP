//! The checks of the rule set `price_index`, `validators.py` of the module.

use std::collections::{BTreeMap, BTreeSet};

use oe_core::{
    Fail, Found, RuleSet, Stop,
    num::{Num, Plain},
};

/// A series as it is about to be, with its points by period and a new one at the end.
pub struct Subject {
    pub series: String,
    pub points: Vec<Point>,
}

#[derive(Debug, Clone)]
pub struct Point {
    /// Empty before the point is stored.
    pub id: String,
    pub period: String,
    pub factor: Num,
}

pub static RULES: RuleSet<Subject> = RuleSet {
    name: "price_index",
    checks: &[
        ("price_index.period_unique", period_unique),
        ("price_index.values_in_range", values_in_range),
        ("price_index.no_gaps", no_gaps),
        ("price_index.monthly_jump", monthly_jump),
    ],
};

const LEAST: Num = Num::new(1, 6);
const MOST: Num = Num::new(1_000_000_000_000, 0);
/// A fifth more or less within a month is not plausible.
const JUMP: Num = Num::new(20, 2);
/// So many missing months are named.
const NAMED: usize = 6;

/// `YYYY-MM` as a running number.
fn month(period: &str) -> Option<u32> {
    let (year, month) = period.split_once('-')?;
    let digits = |text: &str, length| text.len() == length && text.bytes().all(|b| b.is_ascii_digit());
    if !digits(year, 4) || !digits(month, 2) {
        return None;
    }
    let (year, month): (u32, u32) = (year.parse().ok()?, month.parse().ok()?);
    (1..=12).contains(&month).then(|| year * 12 + month - 1)
}

fn named(month: u32) -> String {
    format!("{:04}-{:02}", month / 12, month % 12 + 1)
}

/// `format(value.normalize(), "f")`
fn bare(value: Num) -> String {
    let text = Plain(value).to_string();
    if text.contains('.') { text.trim_end_matches('0').trim_end_matches('.').to_owned() } else { text }
}

fn period_unique(subject: &Subject) -> Found {
    let mut seen = BTreeSet::new();
    let twice = subject.points.iter().filter(|point| !seen.insert(point.period.as_str()));
    Ok(twice.map(|point| Fail::new("duplicate_period", &point.id).with("period", &point.period)).collect())
}

fn values_in_range(subject: &Subject) -> Found {
    let mut found = Vec::new();
    for point in &subject.points {
        if point.factor.compare(LEAST)?.is_lt() || point.factor.compare(MOST)?.is_gt() {
            let fail = Fail::new("value_in_range", &point.id).with("field", "factor").with("value", point.factor);
            found.push(fail.with("low", LEAST).with("high", "1E+12"));
        }
    }
    Ok(found)
}

fn no_gaps(subject: &Subject) -> Found {
    let months: BTreeSet<u32> = subject.points.iter().filter_map(|point| month(&point.period)).collect();
    let (Some(first), Some(last)) = (months.first(), months.last()) else { return Ok(Vec::new()) };
    let missing: Vec<String> = (*first..=*last).filter(|month| !months.contains(month)).map(named).collect();
    if missing.is_empty() {
        return Ok(Vec::new());
    }
    let mut shown = missing[..missing.len().min(NAMED)].join(", ");
    if missing.len() > NAMED {
        shown = format!("{shown} (+{})", missing.len() - NAMED);
    }
    Ok(vec![Fail::new("period_gap", &subject.series).with("periods", shown)])
}

fn monthly_jump(subject: &Subject) -> Found {
    let by_month: BTreeMap<u32, &Point> = subject
        .points
        .iter()
        .filter(|point| point.factor.is_positive())
        .filter_map(|point| Some((month(&point.period)?, point)))
        .collect();
    let mut found = Vec::new();
    for (month, point) in &by_month {
        let Some(before) = month.checked_sub(1).and_then(|month| by_month.get(&month)) else { continue };
        let change = change(before.factor, point.factor)?;
        if change.abs().compare(JUMP)?.is_gt() {
            found.push(
                Fail::new("factor_jump", &point.id)
                    .with("previous", bare(before.factor))
                    .with("previous_period", named(month - 1))
                    .with("factor", bare(point.factor))
                    .with("period", named(*month))
                    .with("change", change.times(Num::HUNDRED)?.round_even(1)?),
            );
        }
    }
    Ok(found)
}

fn change(before: Num, after: Num) -> Result<Num, Stop> {
    after.over(before)?.minus(Num::ONE)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn series(points: &[(&str, &str)]) -> Subject {
        let point = |(at, (period, factor)): (usize, &(&str, &str))| Point {
            id: format!("p{}", at + 1),
            period: (*period).into(),
            factor: Num::read(factor).unwrap().unwrap(),
        };
        Subject { series: "s1".into(), points: points.iter().enumerate().map(point).collect() }
    }

    #[test]
    fn a_month_has_one_value() {
        let twice = series(&[("2026-01", "100"), ("2026-02", "101"), ("2026-01", "102")]);
        assert_eq!(period_unique(&twice).unwrap(), [Fail::new("duplicate_period", "p3").with("period", "2026-01")]);
        assert_eq!(period_unique(&series(&[("2026-01", "100"), ("2026-02", "100")])).unwrap(), []);
    }

    #[test]
    fn a_value_is_positive() {
        let range = |value: &str| {
            let fail = Fail::new("value_in_range", "p1").with("field", "factor").with("value", value);
            fail.with("low", "0.000001").with("high", "1E+12")
        };
        for value in ["0.000000", "-2.500000", "1000000000001"] {
            assert_eq!(values_in_range(&series(&[("2026-01", value)])).unwrap(), [range(value)]);
        }
        assert_eq!(values_in_range(&series(&[("2026-01", "0.000001"), ("2026-02", "1000000000000")])).unwrap(), []);
    }

    #[test]
    fn missing_months_are_named() {
        let gap = |periods: &str| [Fail::new("period_gap", "s1").with("periods", periods)];
        assert_eq!(
            no_gaps(&series(&[("2026-10", "118.2"), ("2027-02", "119")])).unwrap(),
            gap("2026-11, 2026-12, 2027-01")
        );
        assert_eq!(
            no_gaps(&series(&[("2026-01", "1"), ("2026-09", "1")])).unwrap(),
            gap("2026-02, 2026-03, 2026-04, 2026-05, 2026-06, 2026-07 (+1)")
        );
        assert_eq!(no_gaps(&series(&[("2026-12", "1"), ("2027-01", "1")])).unwrap(), []);
        assert_eq!(no_gaps(&series(&[("2026-Q1", "1"), ("2026-09", "1")])).unwrap(), []);
        assert_eq!(no_gaps(&series(&[])).unwrap(), []);
    }

    #[test]
    fn a_slipped_point_is_a_jump() {
        let jump = Fail::new("factor_jump", "p2")
            .with("previous", "118.2")
            .with("previous_period", "2026-10")
            .with("factor", "1190")
            .with("period", "2026-11")
            .with("change", "906.8");
        assert_eq!(monthly_jump(&series(&[("2026-10", "118.200000"), ("2026-11", "1190")])).unwrap(), [jump]);
        for calm in [
            [("2026-10", "100"), ("2026-11", "120")],
            [("2026-10", "100"), ("2026-12", "900")],
            [("2026-10", "0"), ("2026-11", "900")],
        ] {
            assert_eq!(monthly_jump(&series(&calm)).unwrap(), []);
        }
        assert_eq!(monthly_jump(&series(&[("2026-10", "100"), ("2026-11", "79.9")])).unwrap().len(), 1);
    }
}
