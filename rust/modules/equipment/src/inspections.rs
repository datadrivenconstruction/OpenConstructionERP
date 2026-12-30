//! Inspections of machines and the ones that run out soon.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    stored::{Id, failed},
};
use serde::Serialize;
use time::{Date, Duration, OffsetDateTime};

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Inspection {
    id: Id,
    equipment_id: Id,
    inspection_type: String,
    inspected_at: String,
    valid_until: String,
    inspector_name: Option<String>,
    result: String,
    notes: Option<String>,
    certificate_url: Option<String>,
    approved_by: Option<String>,
}

macro_rules! rows {
    ($rest:literal) => {
        concat!(
            "SELECT id, equipment_id, inspection_type, inspected_at, valid_until, inspector_name, result, notes, ",
            "certificate_url, approved_by FROM oe_equipment_inspection WHERE ",
            $rest
        )
    };
}

/// The day of the Python server depends on its time zone, so rows on the edge of any day it could
/// be make the answer unsure.
const EDGES: &str = "\
    SELECT EXISTS (SELECT 1 FROM oe_equipment_inspection \
                    WHERE valid_until >= $1 AND valid_until < $2 OR valid_until > $3 AND valid_until <= $4)";
pub(crate) const ONE: &str = rows!("id = $1");
const SOON: &str = rows!("valid_until >= $1 AND valid_until <= $2 ORDER BY valid_until");

/// The earliest and the latest day it can be anywhere at this moment.
fn days(now: OffsetDateTime) -> (Date, Date) {
    ((now - Duration::hours(12)).date(), (now + Duration::hours(14)).date())
}

/// All inspections of one machine, or those of the fleet that run out within a year.
pub async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let Some(id) = ask::id(&ctx, "equipment_id")? else { return within(&ctx, 365).await };
    let rows: Vec<Inspection> =
        sqlx::query_as(rows!("equipment_id = $1")).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

pub async fn expiring(ctx: Ctx, _: Principal) -> Outcome {
    let days = ask::whole(&ctx, "days", 1, 365)?.unwrap_or(30);
    within(&ctx, days).await
}

async fn within(ctx: &Ctx, ahead: i64) -> Outcome {
    let (first, last) = days(OffsetDateTime::now_utc());
    let ahead = Duration::days(ahead);
    let [from, to, first_end, last_end] = [first, last, first + ahead, last + ahead].map(|day| day.to_string());
    let edges = sqlx::query_scalar(EDGES).bind(&from).bind(&to).bind(&first_end).bind(&last_end);
    if edges.fetch_one(&ctx.pool).await? {
        return Err(Stop::Forward("an inspection that runs out on a day that depends on the time zone"));
    }
    let rows: Vec<Inspection> =
        sqlx::query_as(SOON).bind(&to).bind(&first_end).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

#[cfg(test)]
mod tests {
    use time::Month;

    use super::*;

    #[test]
    fn days_on_earth() {
        let texts = |day, hour, minute| {
            let day = Date::from_calendar_date(2026, Month::December, day).unwrap();
            let (first, last) = days(day.with_hms(hour, minute, 0).unwrap().assume_utc());
            [first.to_string(), last.to_string()]
        };
        assert_eq!(texts(31, 11, 0), ["2026-12-30", "2027-01-01"]);
        assert_eq!(texts(31, 9, 59), ["2026-12-30", "2026-12-31"]);
        assert_eq!(texts(31, 12, 0), ["2026-12-31", "2027-01-01"]);
    }
}
