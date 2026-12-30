//! The audit log, which only an administrator reads. The timeline stays in Python, scoped there by
//! the tenant of the token, and so does the trail of one record, whose path carries no id.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask,
    stored::{Id, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use time::{Date, Month, Time};

/// The columns of an entry, its moment as `datetime.isoformat()` writes it.
macro_rules! entry {
    () => {
        "SELECT t.id, t.action, t.entity_type, t.entity_id, t.user_id, t.ip_address, t.details::text AS details, \
         replace(to_char(t.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
         '.000000+', '+') AS created_at FROM oe_core_audit_log t "
    };
}

macro_rules! narrowed {
    () => {
        "WHERE ($1::text IS NULL OR t.entity_type = $1) AND ($2::text IS NULL OR t.entity_id = $2) \
         AND ($3::text IS NULL OR t.user_id = $3) AND ($4::text IS NULL OR t.action = $4) \
         AND ($5::text IS NULL OR t.created_at >= $5::timestamptz) \
         AND ($6::text IS NULL OR t.created_at <= $6::timestamptz) "
    };
}

const NEWEST: &str = concat!(entry!(), narrowed!(), "ORDER BY t.created_at DESC OFFSET $7 LIMIT $8");
const OLDEST: &str = concat!(entry!(), narrowed!(), "ORDER BY t.created_at ASC OFFSET $7 LIMIT $8");
const COUNT: &str = concat!("SELECT count(t.id) FROM oe_core_audit_log t ", narrowed!());

#[derive(Serialize, sqlx::FromRow)]
struct Entry {
    id: Id,
    action: String,
    entity_type: String,
    entity_id: Option<String>,
    user_id: Option<String>,
    ip_address: Option<String>,
    details: Stored<Value>,
    created_at: Option<String>,
}

#[derive(Serialize)]
struct Count {
    total: i64,
}

#[must_use]
pub fn module() -> Module {
    // Not Access::Permission: the role is asked for as well, so no permission alone opens these.
    let read = Access::SignedIn;
    Module::new("audit")
        .get("list", "/api/v1/audit", read, State::On, list)
        .reading(|ctx| {
            Filter::read(ctx)?;
            page(ctx).map(drop)
        })
        .get("count", "/api/v1/audit/count", read, State::On, count)
        .reading(|ctx| Filter::read(ctx).map(drop))
}

/// The routes ask for the permission and for the role. The refusal of the second is worded by Python.
fn administrator(ctx: &Ctx, user: &Principal) -> Result<(), Stop> {
    if user.is_admin() && ctx.holds(user, "audit.view")? {
        Ok(())
    } else {
        Err(Stop::Forward("not an administrator, which Python says"))
    }
}

struct Filter<'a> {
    entity_type: Option<&'a str>,
    entity_id: Option<&'a str>,
    user: Option<&'a str>,
    action: Option<&'a str>,
    from: Option<String>,
    to: Option<String>,
}

impl<'a> Filter<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            entity_type: ctx.query("entity_type"),
            entity_id: ctx.query("entity_id"),
            user: ask::id(ctx, "user_id_filter")?,
            action: ctx.query("action"),
            from: moment_asked(ctx, "date_from")?,
            to: moment_asked(ctx, "date_to")?,
        })
    }
}

/// A moment in the spellings the screen sends: a day, or a day with its time in UTC. A day alone
/// means its first moment. Every other spelling is Python's to read.
fn moment_asked(ctx: &Ctx, name: &str) -> Result<Option<String>, Stop> {
    let Some(text) = ctx.query(name) else { return Ok(None) };
    utc(text).map(Some).ok_or(Stop::Forward("a moment written in another way"))
}

fn utc(text: &str) -> Option<String> {
    let (day, rest) = text.split_at_checked(10)?;
    let part = |text: &str, at: std::ops::Range<usize>| {
        text.get(at).filter(|digits| digits.bytes().all(|b| b.is_ascii_digit()))?.parse::<u16>().ok()
    };
    let dashes = day.get(4..5) == Some("-") && day.get(7..8) == Some("-");
    let year = i32::from(part(day, 0..4).filter(|year| *year > 0)?);
    let month = Month::try_from(u8::try_from(part(day, 5..7)?).ok()?).ok()?;
    Date::from_calendar_date(year, month, u8::try_from(part(day, 8..10)?).ok()?).ok()?;
    if !dashes {
        return None;
    }
    if rest.is_empty() {
        return Some(format!("{day}T00:00:00Z"));
    }
    let clock = rest.strip_prefix('T')?;
    let clock = clock.strip_suffix('Z').or_else(|| clock.strip_suffix("+00:00"))?;
    let (clock, fraction) = clock.split_once('.').unwrap_or((clock, "0"));
    let colons = clock.len() == 8 && clock.get(2..3) == Some(":") && clock.get(5..6) == Some(":");
    let field = |at| u8::try_from(part(clock, at)?).ok();
    Time::from_hms(field(0..2)?, field(3..5)?, field(6..8)?).ok()?;
    let digits = (1..=6).contains(&fraction.len()) && fraction.bytes().all(|b| b.is_ascii_digit());
    (colons && digits).then(|| text.to_owned())
}

fn page(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    Ok((ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50), ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0)))
}

async fn list(ctx: Ctx, user: Principal) -> Outcome {
    administrator(&ctx, &user)?;
    let ascending = ask::one_of(&ctx, "sort", &["asc", "desc"])? == Some("asc");
    let filter = Filter::read(&ctx)?;
    let (limit, offset) = page(&ctx)?;
    let rows: Vec<Entry> = sqlx::query_as(if ascending { OLDEST } else { NEWEST })
        .bind(filter.entity_type)
        .bind(filter.entity_id)
        .bind(filter.user)
        .bind(filter.action)
        .bind(filter.from.as_deref())
        .bind(filter.to.as_deref())
        .bind(offset)
        .bind(limit)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn count(ctx: Ctx, user: Principal) -> Outcome {
    administrator(&ctx, &user)?;
    let filter = Filter::read(&ctx)?;
    let total: i64 = sqlx::query_scalar(COUNT)
        .bind(filter.entity_type)
        .bind(filter.entity_id)
        .bind(filter.user)
        .bind(filter.action)
        .bind(filter.from.as_deref())
        .bind(filter.to.as_deref())
        .fetch_one(&ctx.pool)
        .await?;
    Reply::json(&Count { total })
}
