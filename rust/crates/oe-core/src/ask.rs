//! Query values as FastAPI reads them. What it would refuse, and any spelling that is not certain
//! to be read alike, is Python's to answer.

use sqlx::{Postgres, QueryBuilder};
use time::{Date, Month};

use crate::{Ctx, Stop, text};

const UNSURE: Stop = Stop::Forward("a query value that Python may refuse");

fn sure<T>(value: Option<T>) -> Result<Option<T>, Stop> {
    value.map(Some).ok_or(UNSURE)
}

/// The value of a parameter that has to be there.
pub fn required<T>(value: Option<T>) -> Result<T, Stop> {
    value.ok_or(Stop::Forward("a query value is missing"))
}

/// A text of `shortest` to `longest` characters.
pub fn text<'a>(ctx: &'a Ctx, name: &str, shortest: usize, longest: usize) -> Result<Option<&'a str>, Stop> {
    let Some(value) = ctx.query(name) else { return Ok(None) };
    sure(Some(value).filter(|text| (shortest..=longest).contains(&text.chars().count()) && !text.contains('\0')))
}

/// One of a few texts.
pub fn one_of<'a>(ctx: &'a Ctx, name: &str, allowed: &[&str]) -> Result<Option<&'a str>, Stop> {
    let Some(value) = ctx.query(name) else { return Ok(None) };
    sure(Some(value).filter(|text| allowed.contains(text)))
}

/// A whole number written with digits only, `least` to `most`.
pub fn whole(ctx: &Ctx, name: &str, least: i64, most: i64) -> Result<Option<i64>, Stop> {
    let Some(value) = ctx.query(name) else { return Ok(None) };
    let digits = !value.is_empty() && value.len() < 18 && value.bytes().all(|b| b.is_ascii_digit());
    sure(value.parse().ok().filter(|number| digits && (least..=most).contains(number)))
}

pub fn flag(ctx: &Ctx, name: &str) -> Result<Option<bool>, Stop> {
    match ctx.query(name) {
        None => Ok(None),
        Some("true" | "1") => Ok(Some(true)),
        Some("false" | "0") => Ok(Some(false)),
        Some(_) => Err(UNSURE),
    }
}

pub fn id<'a>(ctx: &'a Ctx, name: &str) -> Result<Option<&'a str>, Stop> {
    let Some(value) = ctx.query(name) else { return Ok(None) };
    sure(Some(value).filter(|text| text::is_id(text)))
}

/// A day written `YYYY-MM-DD`.
pub fn day(ctx: &Ctx, name: &str) -> Result<Option<Date>, Stop> {
    let Some(value) = ctx.query(name) else { return Ok(None) };
    sure(read_day(value))
}

/// A query that takes its conditions as the parameters ask for them.
pub struct Select<'a> {
    sql: QueryBuilder<'a, Postgres>,
    narrowed: bool,
}

impl<'a> Select<'a> {
    /// Starts with `SELECT .. FROM ..`, without a condition.
    #[must_use]
    pub fn new(sql: &'a str) -> Self {
        Self { sql: QueryBuilder::new(sql), narrowed: false }
    }

    /// `test` is a column with its operator, such as `t.status =`. Without a value nothing changes.
    #[must_use]
    pub fn only(mut self, test: &str, value: Option<&'a str>) -> Self {
        if let Some(value) = value {
            self.sql.push(if self.narrowed { " AND " } else { " WHERE " }).push(test).push(" ").push_bind(value);
            self.narrowed = true;
        }
        self
    }

    /// The order has to end in a unique column, so that no row changes its page.
    #[must_use]
    pub fn page(mut self, order: &str, limit: i64, offset: i64) -> QueryBuilder<'a, Postgres> {
        self.sql.push(" ORDER BY ").push(order).push(" LIMIT ").push_bind(limit).push(" OFFSET ").push_bind(offset);
        self.sql
    }
}

fn read_day(text: &str) -> Option<Date> {
    let shape = text.bytes().enumerate().all(|(at, b)| if at == 4 || at == 7 { b == b'-' } else { b.is_ascii_digit() });
    if text.len() != 10 || !shape || text.starts_with("0000") {
        return None;
    }
    let month = Month::try_from(text[5..7].parse::<u8>().ok()?).ok()?;
    Date::from_calendar_date(text[..4].parse().ok()?, month, text[8..].parse().ok()?).ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn conditions() {
        let asked =
            Select::new("SELECT 1 FROM x t").only("t.a =", None).only("t.b =", Some("b")).only("t.c <=", Some("c"));
        assert_eq!(
            asked.page("t.d, t.id", 5, 0).sql(),
            "SELECT 1 FROM x t WHERE t.b = $1 AND t.c <= $2 ORDER BY t.d, t.id LIMIT $3 OFFSET $4"
        );
    }

    #[test]
    fn days() {
        assert_eq!(read_day("2028-02-29").unwrap().ordinal(), 60);
        for other in
            ["2026-02-29", "2026-2-1", "20260201", "2026-13-01", "0000-01-01", "2026-01-01T00", "２026-01-0", ""]
        {
            assert!(read_day(other).is_none(), "{other}");
        }
    }
}
