//! Exchange rates and work calendars: written, changed and removed by an administrator. Python keeps
//! no history of these changes and publishes no event.
//!
//! Every refusal is left to Python, which words it in the user's language.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Update, Written,
    body::{Field, flag, list, record, text, whole},
    json, new_id,
    stored::{Record, failed},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::{FromRow, Postgres, QueryBuilder, postgres::PgRow};

use crate::{CALENDAR, Calendar, RATE, Rate};

const RATES: &str = "oe_i18n_exchange_rate";
const CALENDARS: &str = "oe_i18n_work_calendar";
const MISSING: Stop = Stop::Forward("Python translates this refusal");
/// More entries than a calendar has, and few enough to be read at once.
const MANY: usize = 10_000;

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python logs no activity for reference data");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

/// A code that Python writes in capitals. Beyond ASCII these may take more room.
fn capitals(length: usize) -> impl Fn(&Value) -> Option<String> {
    move |value| text(length, length)(value).filter(|text| text.is_ascii()).map(|text| text.to_ascii_uppercase())
}

/// `dict[str, str]`
fn translations(value: &Value) -> Option<Record> {
    record(value).filter(|texts| texts.values().all(Value::is_string))
}

/// `list[IsoWeekday]`
fn weekdays(least: usize) -> impl Fn(&Value) -> Option<Vec<i64>> {
    move |value| list(least, MANY, whole(1, 7))(value)
}

/// A field of a column that takes no `null`, which Python then fails on in its own way.
fn filled<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Null => Err(Stop::Forward("a null for a column without one")),
        field => Ok(field.optional()),
    }
}

fn dumped(fields: Record) -> String {
    json::dumps(&Value::Object(fields))
}

/// Python stores a missing record as the JSON value null.
fn dumped_or_null(fields: Option<Record>) -> String {
    json::dumps(&fields.map_or(Value::Null, Value::Object))
}

fn dumped_days(days: Vec<i64>) -> String {
    json::dumps(&days.into_iter().map(Value::from).collect())
}

fn dumped_list(entries: Vec<Record>) -> String {
    json::dumps(&entries.into_iter().map(Value::Object).collect())
}

/// The record in the path, locked until the change is done.
async fn locked(ctx: &Ctx, change: &mut Change, table: &'static str, param: &'static str) -> Result<String, Stop> {
    let id = ctx.id(param)?.to_owned();
    let mut query = QueryBuilder::<Postgres>::new("SELECT 1 FROM ");
    query.push(table).push(" WHERE id = ").push_bind(&id).push(" FOR UPDATE");
    let found: Option<i32> = query.build_query_scalar().fetch_optional(change.db()).await?;
    found.map(|_| id).ok_or(MISSING)
}

/// One record by the query its read route uses.
async fn stored<T>(change: &mut Change, sql: &'static str, id: &str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    sqlx::query_as(sql).bind(id).fetch_one(change.db()).await.map_err(failed)
}

/// Run the update and answer with the row as it is stored now, `written` in the sent order.
async fn changed<T>(
    mut change: Change,
    update: Update,
    sql: &'static str,
    id: &str,
    written: &[Value],
) -> Result<Written, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Serialize + Send + Unpin,
{
    update.run(id, change.db()).await?;
    let row: T = stored(&mut change, sql, id).await?;
    let mut reply = Reply::json(&row)?;
    for part in written {
        reply = reply.ordered_as(part)?;
    }
    Ok(done(change, reply))
}

/// Set a column when a value was sent. Python's bulk update writes it even when it is the same.
fn put<'t, T>(update: &mut Update, column: &'static str, value: Option<T>, cast: &'static str)
where
    T: sqlx::Encode<'t, Postgres> + sqlx::Type<Postgres>,
{
    if let Some(value) = value {
        update.put(column, value, cast);
    }
}

// Exchange rates.

pub(crate) struct NewRate {
    from: String,
    to: String,
    rate: String,
    day: String,
    source: String,
    manual: bool,
    metadata: Record,
}

impl Input for NewRate {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            from: fields.get("from_currency", capitals(3))?.required()?,
            to: fields.get("to_currency", capitals(3))?.required()?,
            rate: fields.get("rate", text(1, 50))?.required()?,
            day: fields.get("rate_date", text(1, 20))?.required()?,
            source: fields.get("source", text(0, 50))?.or("manual".into())?,
            manual: fields.get("is_manual", flag)?.or(true)?,
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        })
    }
}

/// A second rate of the same pair and day stops at the unique key, and Python refuses it.
pub(crate) async fn create_exchange_rate(
    _: Ctx,
    _: Principal,
    new: NewRate,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_i18n_exchange_rate (id, created_at, updated_at, from_currency, to_currency, rate, rate_date, \
         source, is_manual, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.from)
    .bind(&new.to)
    .bind(&new.rate)
    .bind(&new.day)
    .bind(&new.source)
    .bind(new.manual)
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let row: Rate = stored(&mut change, RATE, &id).await?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

pub(crate) struct RateChange {
    from: Option<String>,
    to: Option<String>,
    rate: Option<String>,
    day: Option<String>,
    source: Option<String>,
    manual: Option<bool>,
    metadata: Option<Record>,
}

impl Input for RateChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            from: filled(fields.get("from_currency", capitals(3))?)?,
            to: filled(fields.get("to_currency", capitals(3))?)?,
            rate: filled(fields.get("rate", text(1, 50))?)?,
            day: filled(fields.get("rate_date", text(1, 20))?)?,
            source: filled(fields.get("source", text(0, 50))?)?,
            manual: filled(fields.get("is_manual", flag)?)?,
            metadata: filled(fields.get("metadata", record)?)?,
        })
    }
}

/// The metadata that was sent replaces what is stored.
pub(crate) async fn update_exchange_rate(
    ctx: Ctx,
    _: Principal,
    sent: RateChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = locked(&ctx, &mut change, RATES, "rate_id").await?;
    let written = [json!(sent.metadata)];
    let mut update = Update::new(RATES);
    put(&mut update, "from_currency", sent.from, "");
    put(&mut update, "to_currency", sent.to, "");
    put(&mut update, "rate", sent.rate, "");
    put(&mut update, "rate_date", sent.day, "");
    put(&mut update, "source", sent.source, "");
    put(&mut update, "is_manual", sent.manual, "");
    put(&mut update, "metadata", sent.metadata.map(dumped), "::text::json");
    changed::<Rate>(change, update, RATE, &id, &written).await
}

pub(crate) async fn delete_exchange_rate(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &mut change, RATES, "rate_id").await?;
    sqlx::query("DELETE FROM oe_i18n_exchange_rate WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

// Work calendars.

pub(crate) struct NewCalendar {
    country: String,
    name: String,
    translations: Option<Record>,
    year: String,
    hours: String,
    days: Vec<i64>,
    exceptions: Vec<Record>,
    metadata: Record,
}

impl Input for NewCalendar {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            country: fields.get("country_code", capitals(2))?.required()?,
            name: fields.get("name", text(1, 255))?.required()?,
            translations: fields.get("name_translations", translations)?.optional(),
            year: fields.get("year", text(4, 4))?.required()?,
            hours: fields.get("work_hours_per_day", text(0, 10))?.or("8".into())?,
            days: fields.get("work_days", weekdays(1))?.required()?,
            exceptions: fields.get("exceptions", list(0, MANY, record))?.or(Vec::new())?,
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        })
    }
}

/// A second calendar of the same country and year stops at the unique key, and Python refuses it.
pub(crate) async fn create_work_calendar(
    _: Ctx,
    _: Principal,
    new: NewCalendar,
    mut change: Change,
) -> Result<Written, Stop> {
    let translations = new.translations.clone();
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_i18n_work_calendar (id, created_at, updated_at, country_code, name, name_translations, year, \
         work_hours_per_day, work_days, exceptions, metadata) \
         SELECT $1, t, t, $2, $3, $4::text::json, $5, $6, $7::text::json, $8::text::json, $9::text::json \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.country)
    .bind(&new.name)
    .bind(dumped_or_null(new.translations))
    .bind(&new.year)
    .bind(&new.hours)
    .bind(dumped_days(new.days))
    .bind(dumped_list(new.exceptions.clone()))
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let row: Calendar = stored(&mut change, CALENDAR, &id).await?;
    let reply =
        Reply::json(&row)?.ordered_as(&translations)?.ordered_as(&new.exceptions)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

pub(crate) struct CalendarChange {
    country: Option<String>,
    name: Option<String>,
    translations: Option<Option<Record>>,
    year: Option<String>,
    hours: Option<String>,
    days: Option<Vec<i64>>,
    exceptions: Option<Vec<Record>>,
    metadata: Option<Record>,
}

impl Input for CalendarChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            country: filled(fields.get("country_code", capitals(2))?)?,
            name: filled(fields.get("name", text(1, 255))?)?,
            translations: fields.get("name_translations", translations)?.sent(),
            year: filled(fields.get("year", text(4, 4))?)?,
            hours: filled(fields.get("work_hours_per_day", text(0, 10))?)?,
            days: filled(fields.get("work_days", weekdays(0))?)?,
            exceptions: filled(fields.get("exceptions", list(0, MANY, record))?)?,
            metadata: filled(fields.get("metadata", record)?)?,
        })
    }
}

pub(crate) async fn update_work_calendar(
    ctx: Ctx,
    _: Principal,
    sent: CalendarChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = locked(&ctx, &mut change, CALENDARS, "calendar_id").await?;
    let written = [json!(sent.translations), json!(sent.exceptions), json!(sent.metadata)];
    let mut update = Update::new(CALENDARS);
    put(&mut update, "country_code", sent.country, "");
    put(&mut update, "name", sent.name, "");
    put(&mut update, "name_translations", sent.translations.map(dumped_or_null), "::text::json");
    put(&mut update, "year", sent.year, "");
    put(&mut update, "work_hours_per_day", sent.hours, "");
    put(&mut update, "work_days", sent.days.map(dumped_days), "::text::json");
    put(&mut update, "exceptions", sent.exceptions.map(dumped_list), "::text::json");
    put(&mut update, "metadata", sent.metadata.map(dumped), "::text::json");
    changed::<Calendar>(change, update, CALENDAR, &id, &written).await
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn a_code_is_written_in_capitals() {
        assert_eq!(capitals(3)(&json!("eur")).as_deref(), Some("EUR"));
        assert!(capitals(3)(&json!("euro")).is_none() && capitals(2)(&json!("ßa")).is_none());
    }

    #[test]
    fn lists_and_records_as_python_stores_them() {
        assert_eq!(dumped_days(vec![1, 7]), "[1, 7]");
        assert_eq!(dumped_or_null(None), "null");
        assert!(translations(&json!({"de": "Süd"})).is_some() && translations(&json!({"de": 1})).is_none());
        assert!(weekdays(1)(&json!([])).is_none() && weekdays(0)(&json!([0])).is_none());
    }
}
