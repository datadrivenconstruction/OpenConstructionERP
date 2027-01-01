//! Pay rules: approved hours split into pay types by a profile of a country or an agreement, `pay_rules.py`.

use std::{
    cmp::Ordering,
    collections::{BTreeMap, HashMap},
};

use oe_core::{Ctx, Stop, num::Num, stored::Record, text::py_strip};
use serde::Deserialize;
use serde_json::{Map, Value, json};

const NEUTRAL: &str = "neutral";
const PAY_TYPES: [&str; 8] =
    ["regular", "overtime", "overtime_weekly", "night_premium", "saturday", "sunday", "holiday", "per_diem"];
const HOUR: i64 = 3_600_000_000;
const DAY: i64 = 24 * HOUR;
const ODD: Stop = Stop::Forward("a pay profile of another form");

#[derive(Clone, Deserialize)]
struct Tier {
    after: String,
    multiplier: String,
}

/// The hours that earn a premium, as clock times.
#[derive(Clone, Deserialize)]
struct Night {
    start: String,
    end: String,
    premium_pct: String,
}

#[derive(Clone, Deserialize)]
struct PerDiem {
    amount: String,
    min_hours: String,
}

#[derive(Clone, Deserialize)]
pub struct Profile {
    profile: String,
    country: String,
    daily_overtime: Vec<Tier>,
    weekly_overtime_after: Option<String>,
    weekly_overtime_multiplier: String,
    night: Option<Night>,
    /// By the name of the day.
    weekend: HashMap<String, String>,
    holiday_multiplier: Option<String>,
    per_diem: Option<PerDiem>,
    max_hours_per_day: Option<String>,
    max_hours_per_week: Option<String>,
    burden_pct: String,
    pub flags: Record,
}

/// The named profile, else the first one of the country, else the neutral one.
pub fn profile_for(ctx: &Ctx, name: &str, country: &str) -> Result<Profile, Stop> {
    let profiles = ctx.registry::<Vec<Profile>>("core/country_data/payroll_rules.json")?;
    let country = py_strip(country).to_uppercase();
    let named = |name: &str| profiles.iter().find(|profile| profile.profile == name);
    let of_country = || profiles.iter().find(|p| !country.is_empty() && p.country.to_uppercase() == country);
    named(name).or_else(of_country).or_else(|| named(NEUTRAL)).cloned().ok_or(ODD)
}

/// One approved line of a timesheet.
#[derive(Clone)]
pub struct Work {
    pub employee: String,
    pub name: String,
    pub date: String,
    /// The ISO week, `2026-W09`.
    pub week: String,
    /// 1 is Monday.
    pub weekday: i32,
    pub hours: Num,
    pub rate: Num,
    pub cost_code: String,
    /// Microseconds of the clock.
    pub started: Option<i64>,
    pub ended: Option<i64>,
    pub approved: bool,
    pub source: String,
}

/// One line of the payroll: an employee, a day, a cost code and a pay type.
pub struct Pay {
    pub employee: String,
    pub name: String,
    pub date: String,
    pub cost_code: String,
    pub kind: &'static str,
    pub hours: Num,
    pub rate: Num,
    pub multiplier: Num,
    pub amount: Num,
    pub approved: bool,
    pub sources: Vec<String>,
}

impl Pay {
    fn of(work: &Work, kind: &'static str, hours: Num, multiplier: Num) -> Result<Self, Stop> {
        Ok(Self {
            employee: work.employee.clone(),
            name: work.name.clone(),
            date: work.date.clone(),
            cost_code: work.cost_code.clone(),
            kind,
            hours,
            rate: work.rate,
            multiplier,
            amount: money(hours, work.rate, multiplier)?,
            approved: work.approved,
            sources: vec![work.source.clone()],
        })
    }
}

fn money(hours: Num, rate: Num, multiplier: Num) -> Result<Num, Stop> {
    hours.times(rate)?.times(multiplier)?.round(2)
}

fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(ODD)
}

fn optional(text: Option<&String>) -> Result<Option<Num>, Stop> {
    text.map(|text| number(text)).transpose()
}

/// The smaller one, and the first of two that are equal.
fn least(a: Num, b: Num) -> Result<Num, Stop> {
    Ok(if b.compare(a)?.is_lt() { b } else { a })
}

fn clock(text: &str) -> Result<i64, Stop> {
    let (hours, minutes) = text.split_once(':').ok_or(ODD)?;
    let read = |part: &str| part.parse::<i64>().map_err(|_| ODD);
    Ok(read(hours)? * HOUR + read(minutes)? * (HOUR / 60))
}

/// The hours of a line inside the night window, which may run over midnight.
fn night_hours(work: &Work, night: &Night) -> Result<Num, Stop> {
    let (Some(start), Some(end)) = (work.started, work.ended) else { return Ok(Num::ZERO) };
    if end <= start {
        return Ok(Num::ZERO);
    }
    let (opens, closes) = (clock(&night.start)?, clock(&night.end)?);
    let closes = if closes > opens { closes } else { closes + DAY };
    let inside: i64 = (start.div_euclid(DAY) - 1..=end.div_euclid(DAY))
        .map(|day| (end.min(day * DAY + closes) - start.max(day * DAY + opens)).max(0))
        .sum();
    let seconds = u128::try_from(inside / 1_000_000).map_err(|_| ODD)?;
    Num::new(seconds, 0).over(Num::new(3600, 0))?.round(2)
}

impl Profile {
    /// Whether a public holiday is paid in another way than the day it falls on.
    pub const fn pays_holidays(&self) -> bool {
        self.holiday_multiplier.is_some()
    }

    fn tiers(&self) -> Result<Vec<(Num, Num)>, Stop> {
        let read = |tier: &Tier| Ok((number(&tier.after)?, number(&tier.multiplier)?));
        let mut tiers = self.daily_overtime.iter().map(read).collect::<Result<Vec<_>, Stop>>()?;
        tiers.sort_by(|a, b| a.0.compare(b.0).unwrap_or(Ordering::Equal));
        Ok(tiers)
    }

    fn weekend(&self, weekday: i32) -> Result<Option<(&'static str, Num)>, Stop> {
        let day = match weekday {
            6 => "saturday",
            7 => "sunday",
            _ => return Ok(None),
        };
        Ok(optional(self.weekend.get(day))?.map(|multiplier| (day, multiplier)))
    }

    /// The employer's social charges on a gross amount.
    pub fn burden(&self, gross: Num) -> Result<Num, Stop> {
        gross.times(number(&self.burden_pct)?)?.over(Num::HUNDRED)?.round(2)
    }

    /// Split work into pay. Public holidays are not known here.
    pub fn classify(&self, work: &[Work]) -> Result<Vec<Pay>, Stop> {
        let tiers = self.tiers()?;
        let mut days: BTreeMap<(&str, &str), Vec<&Work>> = BTreeMap::new();
        for line in work.iter().filter(|line| line.hours.is_positive()) {
            days.entry((line.employee.as_str(), line.date.as_str())).or_default().push(line);
        }
        let mut pay = Vec::new();
        let mut regular: BTreeMap<(&str, &str), Vec<usize>> = BTreeMap::new();
        for lines in days.values_mut() {
            lines.sort_by_key(|line| line.started.unwrap_or(i64::MIN));
            let mut worked = Num::ZERO;
            for line in lines.iter() {
                if let Some((kind, multiplier)) = self.weekend(line.weekday)? {
                    pay.push(Pay::of(line, kind, line.hours, multiplier)?);
                } else {
                    for (kind, hours, multiplier) in split(worked, line.hours, &tiers)? {
                        if kind == "regular" {
                            regular.entry((line.employee.as_str(), line.week.as_str())).or_default().push(pay.len());
                        }
                        pay.push(Pay::of(line, kind, hours, multiplier)?);
                    }
                }
                worked = worked.plus(line.hours)?;
                if let Some(night) = &self.night {
                    let hours = least(night_hours(line, night)?, line.hours)?;
                    if hours.is_positive() {
                        let premium = number(&night.premium_pct)?.over(Num::HUNDRED)?;
                        pay.push(Pay::of(line, "night_premium", hours, premium)?);
                    }
                }
            }
            if let Some(per_diem) = &self.per_diem
                && let Some(first) = lines.first()
                && worked.compare(number(&per_diem.min_hours)?)?.is_ge()
            {
                let amount = number(&per_diem.amount)?;
                let kept = Pay::of(first, "per_diem", Num::ZERO, Num::ONE)?;
                pay.push(Pay { rate: amount, amount: amount.round(2)?, approved: false, sources: Vec::new(), ..kept });
            }
        }
        if let Some(after) = optional(self.weekly_overtime_after.as_ref())? {
            let multiplier = number(&self.weekly_overtime_multiplier)?;
            for rows in regular.into_values() {
                weekly(&mut pay, rows, after, multiplier)?;
            }
        }
        pay.retain(|line| line.hours.is_positive() || line.kind == "per_diem");
        let rank = |line: &Pay| PAY_TYPES.iter().position(|kind| *kind == line.kind);
        pay.sort_by(|a, b| (&a.name, &a.date, rank(a), &a.cost_code).cmp(&(&b.name, &b.date, rank(b), &b.cost_code)));
        Ok(pay)
    }

    /// The days and the ISO weeks above the legal maximum, `max_hours_breaches`.
    pub fn breaches(&self, work: &[Work]) -> Result<Vec<Value>, Stop> {
        let mut found = Vec::new();
        let day = |line: &Work| line.date.clone();
        let week = |line: &Work| line.week.clone();
        over(&mut found, work, "day", optional(self.max_hours_per_day.as_ref())?, day)?;
        over(&mut found, work, "week", optional(self.max_hours_per_week.as_ref())?, week)?;
        Ok(found)
    }
}

/// The hours of a line in the tiers of a day on which `worked` hours are paid already.
fn split(worked: Num, hours: Num, tiers: &[(Num, Num)]) -> Result<Vec<(&'static str, Num, Num)>, Stop> {
    let mut parts = Vec::new();
    let (mut cursor, mut left) = (worked, hours);
    for at in 0..=tiers.len() {
        if !left.is_positive() {
            break;
        }
        let (kind, multiplier) =
            at.checked_sub(1).and_then(|at| tiers.get(at)).map_or(("regular", Num::ONE), |tier| ("overtime", tier.1));
        let room = match tiers.get(at) {
            Some((stop, _)) => least(left, stop.minus(cursor)?)?,
            None => left,
        };
        if room.is_positive() {
            parts.push((kind, room, multiplier));
            cursor = cursor.plus(room)?;
            left = left.minus(room)?;
        }
    }
    Ok(parts)
}

/// Turn the regular hours of a week above the threshold into overtime, from the latest day back.
fn weekly(pay: &mut Vec<Pay>, mut rows: Vec<usize>, after: Num, multiplier: Num) -> Result<(), Stop> {
    let all = rows.iter().try_fold(Num::ZERO, |sum, row| sum.plus(pay[*row].hours))?;
    let mut excess = all.minus(after)?;
    rows.sort_by(|a, b| pay[*b].date.cmp(&pay[*a].date));
    for row in rows {
        if !excess.is_positive() {
            break;
        }
        let line = &mut pay[row];
        let taken = least(excess, line.hours)?;
        line.hours = line.hours.minus(taken)?;
        line.amount = money(line.hours, line.rate, line.multiplier)?;
        let more = Pay {
            employee: line.employee.clone(),
            name: line.name.clone(),
            date: line.date.clone(),
            cost_code: line.cost_code.clone(),
            kind: "overtime_weekly",
            hours: taken,
            rate: line.rate,
            multiplier,
            amount: money(taken, line.rate, multiplier)?,
            approved: line.approved,
            sources: line.sources.clone(),
        };
        pay.push(more);
        excess = excess.minus(taken)?;
    }
    Ok(())
}

fn over(
    found: &mut Vec<Value>,
    work: &[Work],
    scope: &str,
    limit: Option<Num>,
    span: impl Fn(&Work) -> String,
) -> Result<(), Stop> {
    let Some(limit) = limit else { return Ok(()) };
    let mut at: HashMap<(&str, &str, String), usize> = HashMap::new();
    let mut sums: Vec<(&str, &str, String, Num)> = Vec::new();
    for line in work {
        let span = span(line);
        let next = sums.len();
        let row = *at.entry((line.employee.as_str(), line.name.as_str(), span.clone())).or_insert(next);
        if row == next {
            sums.push((&line.employee, &line.name, span, Num::ZERO));
        }
        sums[row].3 = sums[row].3.plus(line.hours)?;
    }
    sums.sort_by(|a, b| (a.1, &a.2).cmp(&(b.1, &b.2)));
    for (employee, name, span, hours) in sums {
        if hours.compare(limit)?.is_gt() {
            found.push(json!({
                "employee_id": employee,
                "employee": name,
                "scope": scope,
                "period": span,
                "hours": hours.to_string(),
                "limit": limit.to_string(),
            }));
        }
    }
    Ok(())
}

/// The hours and the amount of each pay type.
pub fn totals_by_type(pay: &[Pay]) -> Result<Map<String, Value>, Stop> {
    let mut sums: Vec<(&str, Num, Num)> = Vec::new();
    for line in pay {
        let at = sums.iter().position(|sum| sum.0 == line.kind).unwrap_or_else(|| {
            sums.push((line.kind, Num::ZERO, Num::ZERO));
            sums.len() - 1
        });
        sums[at] = (line.kind, sums[at].1.plus(line.hours)?, sums[at].2.plus(line.amount)?);
    }
    let shown = |(kind, hours, amount): (&str, Num, Num)| {
        (kind.to_owned(), json!({"hours": hours.to_string(), "amount": amount.to_string()}))
    };
    Ok(sums.into_iter().map(shown).collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn profile(name: &str) -> Profile {
        let file = include_str!("../../../../backend/app/core/country_data/payroll_rules.json");
        let profiles: Vec<Profile> = serde_json::from_str(file).unwrap();
        profiles.into_iter().find(|profile| profile.profile == name).unwrap()
    }

    fn work(date: &str, weekday: i32, hours: &str) -> Work {
        Work {
            employee: "e1".into(),
            name: "Ada".into(),
            date: date.into(),
            week: "2026-W10".into(),
            weekday,
            hours: number(hours).unwrap(),
            rate: number("20.0000").unwrap(),
            cost_code: "A1".into(),
            started: None,
            ended: None,
            approved: true,
            source: date.into(),
        }
    }

    fn told(pay: &[Pay]) -> Vec<String> {
        pay.iter().map(|p| format!("{} {} {} {}", p.date, p.kind, p.hours, p.amount)).collect()
    }

    #[test]
    fn a_long_day_reaches_every_tier() {
        let lines = [work("2026-03-02", 1, "11.0000")];
        let pay = profile("au_bcgoa").classify(&lines).unwrap();
        assert_eq!(
            told(&pay),
            [
                "2026-03-02 regular 8.0000 160.00",
                "2026-03-02 overtime 2.0000 60.00",
                "2026-03-02 overtime 1.0000 40.00",
                "2026-03-02 per_diem 0 54.00",
            ]
        );
    }

    #[test]
    fn a_long_week_ends_in_overtime() {
        let days = ["2026-03-02", "2026-03-03", "2026-03-04", "2026-03-05", "2026-03-06"];
        let lines: Vec<Work> = (1..).zip(days).map(|(weekday, date)| work(date, weekday, "9.0000")).collect();
        let profile = profile("us_flsa_prevailing");
        let pay = profile.classify(&lines).unwrap();
        let told = told(&pay);
        assert_eq!(told[4..], ["2026-03-06 regular 4.0000 80.00", "2026-03-06 overtime_weekly 5.0000 150.00"]);
        assert!(profile.breaches(&lines).unwrap().is_empty());
        assert_eq!(
            Value::Object(totals_by_type(&pay).unwrap()),
            json!({
                "regular": {"hours": "40.0000", "amount": "800.00"},
                "overtime_weekly": {"hours": "5.0000", "amount": "150.00"},
            })
        );
    }

    #[test]
    fn a_night_runs_over_midnight() {
        let mut line = work("2026-03-02", 1, "8.0000");
        line.started = Some(18 * HOUR);
        line.ended = Some(DAY + 2 * HOUR);
        let night = profile("de_brtv_bau").night.unwrap();
        assert_eq!(night_hours(&line, &night).unwrap().to_string(), "6.00");
        line.ended = Some(6 * HOUR);
        assert_eq!(night_hours(&line, &night).unwrap().to_string(), "0");
    }

    #[test]
    fn a_day_above_the_maximum() {
        let lines = [work("2026-03-02", 1, "6.0000"), work("2026-03-02", 1, "5.5000")];
        let found = profile("de_brtv_bau").breaches(&lines).unwrap();
        assert_eq!(found.len(), 1);
        assert_eq!((&found[0]["hours"], &found[0]["limit"]), (&json!("11.5000"), &json!("10")));
    }
}
