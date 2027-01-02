//! The statutory clock of an application, as in `clock.py`: when a decision is due, and what the
//! silence of the authority may mean.

use oe_core::{Stop, stored::failed, workdays::Workdays};
use serde::{Serialize, Serializer};
use sqlx::{FromRow, PgConnection};
use time::{Date, Duration};

use crate::{
    applications::DISCHARGE,
    types::{Clock, Period, Type},
};

#[derive(Clone, Copy)]
pub(crate) struct Spec<'a> {
    period: Option<&'a Period>,
    clock: Option<&'a Clock>,
}

pub(crate) const NO_CLOCK: Spec<'static> = Spec { period: None, clock: None };

#[derive(FromRow)]
pub(crate) struct Tick {
    pub kind: String,
    pub event_date: Date,
    pub period: Option<i32>,
    pub unit: Option<String>,
}

pub(crate) fn day_or_null<S: Serializer>(day: &Option<Date>, to: S) -> Result<S::Ok, S::Error> {
    day.map(|day| day.to_string()).serialize(to)
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
struct Extended {
    period: i32,
    unit: String,
    kind: String,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
pub(crate) struct Reading {
    #[serde(serialize_with = "day_or_null")]
    start: Option<Date>,
    #[serde(serialize_with = "day_or_null")]
    base_due: Option<Date>,
    #[serde(serialize_with = "day_or_null")]
    pub forecast: Option<Date>,
    pub reason: Option<&'static str>,
    stopped_days: i64,
    stopped_now: bool,
    extensions: Vec<Extended>,
    pub estimate: bool,
    pub deemed_proposal: Option<&'static str>,
    pub deemed_requires_notice: bool,
    period: Option<u16>,
    unit: Option<String>,
    start_event: String,
}

/// What a clock reads of an application.
#[derive(Clone, Copy)]
pub(crate) struct Filed<'a> {
    pub kind: &'a str,
    pub state: &'a str,
    pub received: Option<Date>,
    pub validated: Option<Date>,
}

impl<'a> Spec<'a> {
    /// `_spec`. Python refuses a variant that the type does not have.
    pub(crate) fn of(kind: &'a Type, variant: &str) -> Result<Self, Stop> {
        let period = kind.clock.period(variant).ok_or(Stop::Forward("a clock variant the type does not have"))?;
        Ok(Self { period, clock: Some(&kind.clock) })
    }

    /// `_app_spec`: the period of a permit type is not the period of a discharge filed under it.
    pub(crate) fn for_filing(kind: &'a Type, variant: &str, filing: &str) -> Result<Self, Stop> {
        if filing == DISCHARGE && kind.category != "discharge" { Ok(NO_CLOCK) } else { Self::of(kind, variant) }
    }

    pub(crate) fn runs(&self) -> bool {
        self.period.is_some()
    }

    fn start_event(&self) -> &'a str {
        self.clock.map_or("receipt", |clock| clock.start_event.as_str())
    }

    /// The last day of the period that starts with the event.
    fn base(&self, period: &Period, start: Date, days: &Workdays) -> Result<Date, Stop> {
        if self.start_event() == "day_after_receipt" {
            Ok(period.after_in(start + Duration::days(1), days)? - Duration::days(1))
        } else {
            period.after_in(start, days)
        }
    }

    /// `duration_days`: from a filing on that day to the decision.
    pub(crate) fn lasts(&self, filed: Date, days: &Workdays) -> Result<Option<Duration>, Stop> {
        self.period.map(|period| Ok(self.base(period, filed, days)? - filed)).transpose()
    }

    /// `clock_of`
    pub(crate) fn read(
        &self,
        filed: Filed<'_>,
        ticks: &[Tick],
        today: Date,
        days: &Workdays,
        expected: Option<Date>,
    ) -> Result<Reading, Stop> {
        let mut out = Reading {
            deemed_requires_notice: self.clock.is_some_and(|clock| clock.deemed_requires_notice),
            period: self.period.map(|period| period.period),
            unit: self.period.map(|period| period.unit.clone()),
            start_event: self.start_event().to_owned(),
            ..Reading::default()
        };
        let Some(period) = self.period else {
            out.forecast = expected;
            out.estimate = expected.is_some();
            out.reason = Some("no_statutory_period");
            return Ok(out);
        };
        let start = if self.start_event() == "complete" { filed.validated } else { filed.received };
        let Some(start) = start else {
            out.reason = Some("clock_not_started");
            return Ok(out);
        };
        let base = self.base(period, start, days)?;
        let mut due = base;
        if self.clock.is_some_and(|clock| clock.stop_on_rfi) {
            let mut open: Option<Date> = None;
            for tick in ticks {
                match (tick.kind.as_str(), open) {
                    ("stop", None) => open = Some(tick.event_date),
                    ("resume", Some(since)) => {
                        out.stopped_days += (tick.event_date - since).whole_days().max(0);
                        open = None;
                    }
                    _ => {}
                }
            }
            if let Some(since) = open {
                out.stopped_now = true;
                out.stopped_days += (today - since).whole_days().max(0);
            }
            due += Duration::days(out.stopped_days);
        }
        for tick in ticks.iter().filter(|tick| tick.kind.starts_with("extension_")) {
            let (Some(count), Some(unit)) = (tick.period.filter(|count| *count != 0), &tick.unit) else { continue };
            let count_of = u16::try_from(count).map_err(|_| Stop::Forward("an extension Python counts"))?;
            due = Period { period: count_of, unit: unit.clone() }.after_in(due, days)?;
            out.extensions.push(Extended { period: count, unit: unit.clone(), kind: tick.kind.clone() });
        }
        (out.start, out.base_due, out.forecast) = (Some(start), Some(base), Some(due));
        // Rule 7: only proposed, a recorded decision makes it so.
        let outcome = self.clock.map_or("none", |clock| clock.deemed_outcome.as_str());
        if filed.state != "decided" && outcome != "none" && !out.stopped_now && today > due {
            out.deemed_proposal = Some(if outcome == "granted" { "deemed_granted" } else { "deemed_discharged" });
        }
        Ok(out)
    }
}

/// The events of an application in the order they count.
pub(crate) async fn ticks(db: &mut PgConnection, project: &str, application: &str) -> Result<Vec<Tick>, Stop> {
    sqlx::query_as(
        "SELECT kind, event_date, period, nullif(unit, '') AS unit FROM oe_permits_clock_event \
          WHERE project_id = $1 AND application_id = $2 ORDER BY event_date, created_at",
    )
    .bind(project)
    .bind(application)
    .fetch_all(db)
    .await
    .map_err(failed)
}

#[cfg(test)]
mod tests {
    use oe_core::text::day;
    use serde_json::{Value, json};

    use super::*;

    fn on(text: &str) -> Date {
        day(text).expect("a day")
    }

    fn kind(clock: Value) -> Type {
        let kind = json!({
            "code": "building", "category": "building", "default_applicant_role": "owner",
            "requires": [], "triggered_by_route": [], "clock": clock,
        });
        serde_json::from_value(kind).expect("a type")
    }

    fn tick(kind: &str, at: &str, period: Option<i32>) -> Tick {
        Tick { kind: kind.to_owned(), event_date: on(at), period, unit: period.map(|_| "weeks".to_owned()) }
    }

    const FILED: &str = "2026-03-02";

    fn read(kind: &Type, variant: &str, ticks: &[Tick], today: &str) -> Reading {
        let filed = Filed { kind: "new", state: "submitted", received: Some(on(FILED)), validated: None };
        let week = Workdays::week(&[0, 1, 2, 3, 4]);
        let spec = Spec::of(kind, variant).expect("a variant");
        spec.read(filed, ticks, on(today), &week, None).expect("a reading")
    }

    #[test]
    fn a_clock_stops_and_is_extended() {
        let kind = kind(json!({"period": 8, "unit": "weeks", "stop_on_rfi": true, "deemed_outcome": "granted"}));
        let plain = read(&kind, "", &[], "2026-04-01");
        assert_eq!((plain.base_due, plain.forecast), (Some(on("2026-04-27")), Some(on("2026-04-27"))));
        assert_eq!(plain.deemed_proposal, None);
        assert_eq!(read(&kind, "", &[], "2026-04-28").deemed_proposal, Some("deemed_granted"));
        let ticks = [tick("stop", "2026-03-10", None), tick("resume", "2026-03-20", None)];
        let stopped = read(&kind, "", &ticks, "2026-04-01");
        assert_eq!((stopped.stopped_days, stopped.forecast), (10, Some(on("2026-05-07"))));
        let waiting = read(&kind, "", &ticks[..1], "2026-06-01");
        assert!(waiting.stopped_now && waiting.deemed_proposal.is_none());
        let longer = read(&kind, "", &[tick("extension_agreed", "2026-04-01", Some(2))], "2026-04-01");
        assert_eq!((longer.forecast, longer.extensions.len()), (Some(on("2026-05-11")), 1));
    }

    #[test]
    fn a_variant_counts_in_working_days_and_from_its_event() {
        let clock = json!({
            "period": 8, "unit": "weeks", "start_event": "day_after_receipt",
            "variants": [{"code": "short", "period": 5, "unit": "working_days"}],
        });
        let kind = kind(clock);
        // Tuesday and five working days, less the day it started later.
        assert_eq!(read(&kind, "short", &[], FILED).forecast, Some(on("2026-03-09")));
        assert!(Spec::of(&kind, "other").is_err());
        let complete = self::kind(json!({"period": 1, "unit": "months", "start_event": "complete"}));
        let idle = read(&complete, "", &[], FILED);
        assert_eq!((idle.reason, idle.forecast), (Some("clock_not_started"), None));
    }

    #[test]
    fn without_a_period_the_expected_day_is_an_estimate() {
        let filed = Filed { kind: "new", state: "submitted", received: Some(on(FILED)), validated: None };
        let week = Workdays::week(&[0]);
        let read = NO_CLOCK.read(filed, &[], on(FILED), &week, Some(on("2026-05-01"))).expect("a reading");
        assert!(read.estimate && read.forecast == Some(on("2026-05-01")));
        assert_eq!(read.reason, Some("no_statutory_period"));
    }
}
