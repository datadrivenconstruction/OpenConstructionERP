//! The checks of the rule set `accommodation`, `validators.py` of the module.

use oe_core::{Fail, Found, RuleSet, Stop, num::Num, text::py_strip};
use time::Date;

/// What a write shows its rules. A rule looks only at the part it is about.
#[derive(Default)]
pub struct Subject {
    pub house: Option<House>,
    pub rooms: Vec<Room>,
    pub stay: Option<Stay>,
    pub charge: Option<Charge>,
}

pub struct House {
    /// Empty before the house is stored, as in the other records.
    pub id: String,
    pub kind: String,
    pub capacity: i64,
    /// The beds of all its rooms.
    pub beds: i64,
}

pub struct Room {
    pub id: String,
    pub label: String,
    pub rate: Num,
    pub currency: String,
}

pub struct Stay {
    pub id: String,
    pub check_in: Date,
    pub check_out: Option<Date>,
}

pub struct Charge {
    pub id: String,
    pub amount: Num,
    pub currency: String,
    pub start: Option<Date>,
    pub end: Option<Date>,
    pub stay_start: Date,
    pub stay_end: Option<Date>,
}

pub static RULES: RuleSet<Subject> = RuleSet {
    name: "accommodation",
    checks: &[
        ("accommodation.booking_dates_ordered", booking_dates_ordered),
        ("accommodation.charge_period", charge_period),
        ("accommodation.charge_currency", charge_currency),
        ("accommodation.capacity_covers_rooms", capacity_covers_rooms),
        ("accommodation.room_rate", room_rate),
    ],
};

fn booking_dates_ordered(subject: &Subject) -> Found {
    let wrong = subject.stay.iter().filter_map(|stay| {
        let end = stay.check_out.filter(|end| *end <= stay.check_in)?;
        Some(Fail::new("dates_not_ordered", &stay.id).with("start", stay.check_in).with("end", end))
    });
    Ok(wrong.collect())
}

fn charge_period(subject: &Subject) -> Found {
    let Some(charge) = &subject.charge else { return Ok(Vec::new()) };
    if let (Some(start), Some(end)) = (charge.start, charge.end)
        && end < start
    {
        return Ok(vec![Fail::new("dates_not_ordered", &charge.id).with("start", start).with("end", end)]);
    }
    let early = charge.start.is_some_and(|start| start < charge.stay_start);
    let late = charge.end.zip(charge.stay_end).is_some_and(|(end, last)| end > last);
    let Some(shown) = charge.start.or(charge.end).filter(|_| early || late) else { return Ok(Vec::new()) };
    let outside = Fail::new("period_outside_stay", &charge.id)
        .warning()
        .with("start", shown)
        .with("end", charge.end.unwrap_or(shown))
        .with("stay_start", charge.stay_start)
        .with("stay_end", charge.stay_end.map_or_else(|| "-".to_owned(), |day| day.to_string()));
    Ok(vec![outside])
}

fn charge_currency(subject: &Subject) -> Found {
    let lacks = |charge: &&Charge| charge.amount.is_positive() && py_strip(&charge.currency).is_empty();
    let wrong = subject.charge.iter().filter(lacks);
    Ok(wrong.map(|charge| Fail::new("currency_missing", &charge.id).with("amount", charge.amount)).collect())
}

fn capacity_covers_rooms(subject: &Subject) -> Found {
    let full = subject.house.iter().filter(|house| house.capacity > 0 && house.beds > house.capacity);
    let told = |house: &House| {
        Fail::new("capacity_exceeded", &house.id).with("total", house.beds).with("capacity", house.capacity)
    };
    Ok(full.map(told).collect())
}

fn room_rate(subject: &Subject) -> Found {
    let camp = subject.house.as_ref().is_some_and(|house| house.kind == "worker_camp");
    let mut found = Vec::new();
    for room in subject.rooms.iter().filter(|room| room.rate.is_positive()) {
        if py_strip(&room.currency).is_empty() {
            found.push(Fail::new("currency_missing", &room.id).with("amount", room.rate));
        }
        if camp {
            found.push(Fail::new("camp_room_charged", &room.id).with("label", &room.label).with("rate", room.rate));
        }
    }
    Ok(found)
}

/// A number the way the database wrote it.
pub fn exact(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored number of another form"))
}

/// The examples of `test_accommodation_rules.py`.
#[cfg(test)]
mod tests {
    use time::Month;

    use super::*;

    fn day(day: u8) -> Date {
        Date::from_calendar_date(2026, Month::November, day).unwrap()
    }

    fn stay(check_in: u8, check_out: Option<u8>) -> Subject {
        let stay = Stay { id: "b1".into(), check_in: day(check_in), check_out: check_out.map(day) };
        Subject { stay: Some(stay), ..Subject::default() }
    }

    #[test]
    fn a_stay_ends_after_it_starts() {
        assert_eq!(booking_dates_ordered(&stay(1, Some(3))).unwrap(), []);
        assert_eq!(booking_dates_ordered(&stay(1, None)).unwrap(), []);
        let wrong = Fail::new("dates_not_ordered", "b1").with("start", "2026-11-05").with("end", "2026-11-03");
        assert_eq!(booking_dates_ordered(&stay(5, Some(3))).unwrap(), [wrong]);
        assert_eq!(booking_dates_ordered(&stay(5, Some(5))).unwrap().len(), 1);
    }

    fn charge(amount: &str, currency: &str, period: (Option<u8>, Option<u8>)) -> Subject {
        let charge = Charge {
            id: "c1".into(),
            amount: exact(amount).unwrap(),
            currency: currency.into(),
            start: period.0.map(day),
            end: period.1.map(day),
            stay_start: day(1),
            stay_end: Some(day(10)),
        };
        Subject { charge: Some(charge), ..Subject::default() }
    }

    #[test]
    fn a_charge_lies_inside_the_stay() {
        let judge = |start, end| charge_period(&charge("10", "EUR", (start, end))).unwrap();
        assert_eq!(judge(Some(2), Some(9)), []);
        assert_eq!(judge(None, None), []);
        let wrong = Fail::new("dates_not_ordered", "c1").with("start", "2026-11-09").with("end", "2026-11-02");
        assert_eq!(judge(Some(9), Some(2)), [wrong]);
        let outside = |start: &str, end: &str| {
            let told = Fail::new("period_outside_stay", "c1").warning().with("start", start).with("end", end);
            told.with("stay_start", "2026-11-01").with("stay_end", "2026-11-10")
        };
        assert_eq!(judge(Some(2), Some(20)), [outside("2026-11-02", "2026-11-20")]);
        assert_eq!(judge(None, Some(20)), [outside("2026-11-20", "2026-11-20")]);
        let mut open = charge("10", "EUR", (Some(2), Some(20)));
        open.charge.as_mut().unwrap().stay_end = None;
        assert_eq!(charge_period(&open).unwrap(), []);
    }

    #[test]
    fn an_amount_has_a_currency() {
        let judge = |amount, currency| charge_currency(&charge(amount, currency, (None, None))).unwrap();
        assert_eq!(judge("10", "EUR"), []);
        assert_eq!(judge("0", ""), []);
        assert_eq!(judge("10", " "), [Fail::new("currency_missing", "c1").with("amount", "10")]);
    }

    fn house(kind: &str, capacity: i64, beds: i64, rooms: Vec<Room>) -> Subject {
        let house = House { id: "a1".into(), kind: kind.into(), capacity, beds };
        Subject { house: Some(house), rooms, ..Subject::default() }
    }

    #[test]
    fn the_rooms_fit_the_house() {
        let judge = |capacity, beds| capacity_covers_rooms(&house("hotel", capacity, beds, Vec::new())).unwrap();
        assert_eq!(judge(10, 10), []);
        assert_eq!(judge(0, 40), []);
        assert_eq!(judge(10, 14), [Fail::new("capacity_exceeded", "a1").with("total", 14).with("capacity", 10)]);
    }

    #[test]
    fn a_rate_suits_the_house() {
        let judge = |kind, rate, currency: &str| {
            let room =
                Room { id: "r1".into(), label: "101".into(), rate: exact(rate).unwrap(), currency: currency.into() };
            room_rate(&house(kind, 0, 0, vec![room])).unwrap()
        };
        assert_eq!(judge("hotel", "80", "EUR"), []);
        assert_eq!(judge("worker_camp", "0", ""), []);
        let charged = || Fail::new("camp_room_charged", "r1").with("label", "101").with("rate", "80");
        assert_eq!(judge("worker_camp", "80", "EUR"), [charged()]);
        let missing = || Fail::new("currency_missing", "r1").with("amount", "80");
        assert_eq!(judge("hotel", "80", ""), [missing()]);
        assert_eq!(judge("worker_camp", "80", ""), [missing(), charged()]);
    }
}
