//! Figures from the reference data: an amount in another currency, working days, the tax payable.

use std::collections::{BTreeMap, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask, moment,
    num::Num,
    stored::{Stored, failed},
    text::{day, py_strip},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, PgConnection};
use time::{Date, OffsetDateTime};

use crate::{Tax, awaiting_confirmation, resolve};

fn today() -> String {
    OffsetDateTime::now_utc().date().to_string()
}

#[derive(Serialize)]
struct Converted {
    original_amount: String,
    converted_amount: String,
    from_currency: String,
    to_currency: String,
    rate: String,
    rate_date: String,
}

/// The latest rate of a pair, or the one of the day asked for, with its day.
async fn stored_rate(ctx: &Ctx, from: &str, to: &str, on: Option<&str>) -> Result<Option<(String, String)>, Stop> {
    sqlx::query_as(
        "SELECT rate, rate_date FROM oe_i18n_exchange_rate WHERE from_currency = $1 AND to_currency = $2 \
         AND ($3::text IS NULL OR rate_date = $3) ORDER BY rate_date DESC LIMIT 1",
    )
    .bind(from)
    .bind(to)
    .bind(on)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)
}

fn usable(rate: &str) -> Result<Num, Stop> {
    Num::read(rate)?.filter(|rate| rate.is_positive()).ok_or(Stop::Forward("a stored rate that is no positive number"))
}

pub async fn convert(ctx: Ctx, _: Principal) -> Outcome {
    let from = ask::required(ask::text(&ctx, "from_currency", 3, 3)?)?.to_uppercase();
    let to = ask::required(ask::text(&ctx, "to_currency", 3, 3)?)?.to_uppercase();
    let asked = ask::required(ask::text(&ctx, "amount", 1, 100)?)?;
    let on = ask::text(&ctx, "date", 0, 100)?;
    let amount = Num::read(asked)?.ok_or(Stop::Forward("an amount that is no number"))?;

    let (converted, rate, day) = if from == to {
        let day = on.filter(|day| !day.is_empty()).map_or_else(today, str::to_owned);
        (asked.to_owned(), "1".to_owned(), day)
    } else if let Some((rate, day)) = stored_rate(&ctx, &from, &to, on).await? {
        (amount.times(usable(&rate)?)?.round_even(4)?.to_string(), rate, day)
    } else {
        let (rate, day) = if let Some((back, day)) = stored_rate(&ctx, &to, &from, on).await? {
            (Num::ONE.over(usable(&back)?)?, day)
        } else {
            let none = Stop::Forward("no exchange rate for the pair");
            if from == "EUR" || to == "EUR" {
                return Err(none);
            }
            let legs = (stored_rate(&ctx, "EUR", &from, on).await?, stored_rate(&ctx, "EUR", &to, on).await?);
            let (Some((first, one)), Some((second, other))) = legs else { return Err(none) };
            let first = usable(&first)?;
            // Only as fresh as the older of the two.
            (usable(&second)?.over(first)?, one.min(other))
        };
        (amount.times(rate)?.round_even(4)?.to_string(), rate.round_even(6)?.to_string(), day)
    };
    Reply::json(&Converted {
        original_amount: asked.to_owned(),
        converted_amount: converted,
        from_currency: from,
        to_currency: to,
        rate,
        rate_date: day,
    })
}

#[derive(FromRow)]
struct Declared {
    year: String,
    work_days: Stored<Value>,
    exceptions: Stored<Value>,
}

/// Where the working week of a country comes from: its own calendars or nobody's.
#[derive(Serialize)]
struct Provenance {
    axis: &'static str,
    source: &'static str,
    requested: String,
    used: String,
    detail: &'static str,
}

#[derive(Debug, PartialEq, Serialize)]
struct Year {
    year: i32,
    work_week_source: &'static str,
    work_week_from_year: Option<i32>,
    holidays_applied: bool,
}

#[derive(Serialize)]
struct WorkingDays {
    country_code: String,
    jurisdiction: Provenance,
    from_date: String,
    to_date: String,
    working_days: i64,
    calendar_days: i64,
    years: Vec<Year>,
}

/// The working weeks of a country by year, and the holidays of the years asked for.
#[derive(Default)]
struct Calendars {
    weeks: BTreeMap<i32, Vec<i64>>,
    holidays: HashSet<Date>,
}

const UNSURE: Stop = Stop::Forward("a work calendar in a form Python may read otherwise");

fn items(value: Value) -> Result<Vec<Value>, Stop> {
    match value {
        Value::Null => Ok(Vec::new()),
        Value::Array(items) => Ok(items),
        _ => Err(UNSURE),
    }
}

impl Calendars {
    fn read(rows: Vec<Declared>, first: i32, last: i32) -> Result<Self, Stop> {
        let mut found = Self::default();
        for row in rows {
            let year = row.year.parse::<i32>().ok().filter(|year| (1000..=9999).contains(year)).ok_or(UNSURE)?;
            let week = items(row.work_days.0)?;
            // A calendar without a working day counts as none, its holidays included.
            if week.is_empty() {
                continue;
            }
            let week = week.iter().map(Value::as_i64).collect::<Option<Vec<_>>>().ok_or(UNSURE)?;
            found.weeks.insert(year, week);
            if !(first..=last).contains(&year) {
                continue;
            }
            for exception in items(row.exceptions.0)? {
                match exception.as_object().ok_or(UNSURE)?.get("date") {
                    None | Some(Value::Null) => {}
                    Some(Value::String(date)) if date.is_empty() => {}
                    Some(date) => {
                        found.holidays.insert(date.as_str().and_then(day).ok_or(UNSURE)?);
                    }
                }
            }
        }
        Ok(found)
    }

    /// The week of a year: its own, else that of the nearest year, the earlier of two, else none.
    fn week(&self, year: i32) -> (Year, Option<&Vec<i64>>) {
        let told = |source, from, holidays| Year {
            year,
            work_week_source: source,
            work_week_from_year: from,
            holidays_applied: holidays,
        };
        if let Some(week) = self.weeks.get(&year) {
            return (told("declared", None, true), Some(week));
        }
        match self.weeks.iter().min_by_key(|(other, _)| ((**other - year).abs(), **other)) {
            Some((other, week)) => (told("carried", Some(*other), false), Some(week)),
            None => (told("default", None, false), None),
        }
    }

    /// The years, the working days and all days of a range, both ends included.
    fn count(&mut self, start: Date, end: Date) -> Result<(Vec<Year>, i64, i64), Stop> {
        // The weeks of other years count only when no year of the range has one.
        let span = start.year()..=end.year();
        if self.weeks.keys().any(|year| span.contains(year)) {
            self.weeks.retain(|year, _| span.contains(year));
        }
        let (mut years, mut working, mut all) = (Vec::new(), 0, 0);
        let mut current = start;
        for year in span {
            let (told, week) = self.week(year);
            while current.year() == year && current <= end {
                all += 1;
                let weekday = i64::from(current.weekday().number_from_monday());
                let works = week.map_or(weekday <= 5, |week| week.contains(&weekday));
                working += i64::from(works && !self.holidays.contains(&current));
                current = current.next_day().ok_or(Stop::Forward("the last day there is"))?;
            }
            years.push(told);
        }
        Ok((years, working, all))
    }
}

pub async fn working_days(ctx: Ctx, _: Principal) -> Outcome {
    let code = ask::required(ask::text(&ctx, "country_code", 2, 2)?)?.to_uppercase();
    let start = ask::required(ask::day(&ctx, "from_date")?)?;
    let end = ask::required(ask::day(&ctx, "to_date")?)?;
    if start > end || end.year() - start.year() > 200 {
        return Err(Stop::Forward("a range that is refused or very long"));
    }
    let rows: Vec<Declared> = sqlx::query_as(
        "SELECT year, work_days::text AS work_days, exceptions::text AS exceptions FROM oe_i18n_work_calendar \
         WHERE country_code = $1 ORDER BY year",
    )
    .bind(&code)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut calendars = Calendars::read(rows, start.year(), end.year())?;
    let (source, used) = if calendars.weeks.is_empty() {
        ("fallback", "MONDAY_TO_FRIDAY".to_owned())
    } else {
        ("declared", code.clone())
    };
    let (years, working_days, calendar_days) = calendars.count(start, end)?;
    Reply::json(&WorkingDays {
        jurisdiction: Provenance { axis: "jurisdiction", source, requested: code.clone(), used, detail: "" },
        country_code: code,
        from_date: start.to_string(),
        to_date: end.to_string(),
        working_days,
        calendar_days,
        years,
    })
}

/// Every rate on file for a country.
async fn rates(db: &mut PgConnection, country: &str) -> Result<Vec<resolve::Row>, Stop> {
    let rows: Vec<Tax> = sqlx::query_as(taxes!("WHERE t.country_code = $1 ORDER BY t.country_code, t.tax_name"))
        .bind(country)
        .fetch_all(db)
        .await
        .map_err(failed)?;
    Ok(rows
        .into_iter()
        .map(|tax| resolve::Row {
            unconfirmed: awaiting_confirmation(&tax.metadata.0),
            country: tax.country_code,
            code: tax.tax_code,
            name: tax.tax_name,
            rate: tax.rate_pct,
            combination: tax.combination,
            subdivision: tax.subdivision_code,
            from: tax.effective_from,
            to: tax.effective_to,
            standard: tax.is_default,
        })
        .collect())
}

/// The total rate in percent for a place on a day, as other modules ask for it. None where the rates
/// on file do not say it.
pub async fn combined_rate(
    db: &mut PgConnection,
    country: &str,
    subdivision: Option<&str>,
    on: &str,
) -> Result<Option<String>, Stop> {
    let rows = rates(db, country).await?;
    Ok(resolve::resolve(&rows, country, subdivision, on)?.combined_rate_pct)
}

pub async fn tax_rate(ctx: Ctx, _: Principal) -> Outcome {
    let country = ctx.word("country_code")?;
    let on = ctx.query("on_date").filter(|day| !day.is_empty()).map_or_else(today, str::to_owned);
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    let rows = rates(&mut db, &country.to_uppercase()).await?;
    Reply::json(&resolve::resolve(&rows, country, ctx.query("subdivision_code"), &on)?)
}

#[derive(Serialize)]
struct Place {
    code: &'static str,
    name: &'static str,
}

#[derive(Serialize)]
struct Places {
    country_code: String,
    items: Vec<Place>,
    total: usize,
}

pub async fn places(ctx: Ctx, _: Principal) -> Outcome {
    let country_code = py_strip(ctx.word("country_code")?).to_uppercase();
    let items: Vec<Place> =
        resolve::subdivisions(&country_code).iter().map(|&(code, name)| Place { code, name }).collect();
    Reply::json(&Places { total: items.len(), country_code, items })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn row(year: &str, week: Value, holiday: &str) -> Declared {
        let exceptions = json!([{"date": holiday, "name": "x"}, {"name": "without a day"}]);
        Declared { year: year.to_owned(), work_days: Stored(week), exceptions: Stored(exceptions) }
    }

    fn count(rows: Vec<Declared>, from: &str, to: &str) -> (Vec<Year>, i64, i64) {
        let (from, to) = (day(from).unwrap(), day(to).unwrap());
        Calendars::read(rows, from.year(), to.year()).unwrap().count(from, to).unwrap()
    }

    #[test]
    fn each_day_is_judged_by_its_own_year() {
        // 2026-12-27 is a Sunday; 2027-01-01 a Friday.
        let rows = vec![row("2026", json!([7, 1, 2, 3, 4]), "2026-12-28"), row("2028", json!([6]), "2028-01-01")];
        let (years, working, all) = count(rows, "2026-12-27", "2027-01-02");
        assert_eq!((working, all), (4, 7));
        assert_eq!((years[0].work_week_source, years[0].holidays_applied), ("declared", true));
        assert_eq!((years[1].work_week_source, years[1].work_week_from_year), ("carried", Some(2026)));
    }

    #[test]
    fn a_week_is_carried_from_outside_the_range_but_no_holiday() {
        let rows = vec![row("2025", json!([]), "2025-01-01"), row("2024", json!([7]), "2026-01-04")];
        let (years, working, all) = count(rows, "2026-01-04", "2026-01-11");
        assert_eq!((working, all), (2, 8));
        assert_eq!((years[0].work_week_from_year, years[0].holidays_applied), (Some(2024), false));
        let (years, working, _) = count(Vec::new(), "2026-01-04", "2026-01-11");
        assert_eq!((years[0].work_week_source, working), ("default", 5));
    }
}
