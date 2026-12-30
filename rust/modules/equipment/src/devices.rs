//! The telematics devices of the fleet, and for a machine out on hire how long it has been silent.

use oe_core::{
    Ctx, Outcome, PageQuery, Principal, Reply, Rule, Stop, ask, moment, projects,
    stored::{Id, failed},
    text::day,
};
use serde::Serialize;
use sqlx::FromRow;
use time::{Date, Duration, OffsetDateTime};

#[derive(FromRow)]
struct Row {
    id: Id,
    equipment_id: Id,
    label: String,
    token_prefix: String,
    active: bool,
    last_seen: Option<String>,
    last_seen_at: Option<OffsetDateTime>,
    created_at: OffsetDateTime,
    latest: Option<OffsetDateTime>,
}

const DEVICES: &str = concat!(
    "SELECT d.id, d.equipment_id, d.label, d.token_prefix, d.active, ",
    moment!("d.last_seen_at"),
    " AS last_seen, d.last_seen_at, d.created_at, ",
    "(SELECT max(t.recorded_at) FROM oe_equipment_telemetry t WHERE t.equipment_id = d.equipment_id) AS latest ",
    "FROM oe_equipment_telematics_device d ",
    "WHERE ($1::text IS NULL OR d.equipment_id = $1) AND ($2::text IS NULL OR d.equipment_id IN ",
    "(SELECT r.equipment_id FROM oe_equipment_rental r WHERE r.project_id = $2)) ORDER BY d.created_at"
);

#[derive(FromRow)]
struct Rental {
    equipment_id: String,
    project_id: Option<String>,
    start_date: Option<String>,
    end_date: Option<String>,
}

#[derive(Serialize)]
struct Device {
    id: Id,
    equipment_id: Id,
    label: String,
    token_prefix: String,
    active: bool,
    last_seen_at: Option<String>,
    /// Shown once, when the device is made.
    token: Option<String>,
    silent_hours: Option<i64>,
}

#[derive(Serialize)]
struct Devices {
    items: Vec<Device>,
    total: usize,
    offset: i64,
    limit: i64,
}

pub(crate) struct Asked<'a> {
    equipment: Option<&'a str>,
    project: Option<&'a str>,
    page: PageQuery,
}

impl<'a> Asked<'a> {
    pub(crate) fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            equipment: ask::id(ctx, "equipment_id")?,
            project: ask::id(ctx, "project_id")?,
            page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?,
        })
    }
}

/// The day a stored date text starts with; Python reads more spellings than this.
fn stored_day(text: Option<&str>) -> Result<Option<Date>, Stop> {
    let Some(text) = text.filter(|text| !text.is_empty()) else { return Ok(None) };
    let start: String = text.chars().take(10).collect();
    day(&start).map(Some).ok_or(Stop::Forward("a stored day in another spelling"))
}

/// The project a machine is hired to today, if it is.
fn hired(rentals: &[Rental], equipment: &str, today: Date) -> Result<Option<Option<String>>, Stop> {
    let mut found: Option<Option<String>> = None;
    for rental in rentals.iter().filter(|rental| rental.equipment_id == equipment) {
        let (start, end) = (stored_day(rental.start_date.as_deref())?, stored_day(rental.end_date.as_deref())?);
        if start.is_none_or(|start| today < start) || end.is_some_and(|end| today > end) {
            continue;
        }
        if found.as_ref().is_some_and(|project| *project != rental.project_id) {
            return Err(Stop::Forward("two rentals at once, where the order of the database decides"));
        }
        found = Some(rental.project_id.clone());
    }
    Ok(found)
}

pub(crate) async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let asked = Asked::read(&ctx)?;
    if let Some(project) = asked.project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let rows: Vec<Row> =
        sqlx::query_as(DEVICES).bind(asked.equipment).bind(asked.project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let rentals: Vec<Rental> = sqlx::query_as(
        "SELECT equipment_id, project_id, start_date, end_date FROM oe_equipment_rental WHERE status = 'active'",
    )
    .fetch_all(&ctx.pool)
    .await?;
    let now = OffsetDateTime::now_utc();
    let total = rows.len();
    let skip = usize::try_from(asked.page.offset).unwrap_or(usize::MAX);
    let take = usize::try_from(asked.page.limit).unwrap_or(0);
    let mut items = Vec::new();
    for row in rows.into_iter().skip(skip).take(take) {
        let mut silent_hours = None;
        if row.active
            && let Some(project) = hired(&rentals, &row.equipment_id.0, now.date())?
            && asked.project.is_none_or(|wanted| project.as_deref() == Some(wanted))
        {
            let last = row.latest.max(row.last_seen_at).unwrap_or(row.created_at);
            let quiet = now - last;
            if quiet > Duration::hours(24) {
                silent_hours = Some(quiet.whole_hours());
            }
        }
        items.push(Device {
            id: row.id,
            equipment_id: row.equipment_id,
            label: row.label,
            token_prefix: row.token_prefix,
            active: row.active,
            last_seen_at: row.last_seen,
            token: None,
            silent_hours,
        });
    }
    Reply::json(&Devices { items, total, offset: asked.page.offset, limit: asked.page.limit })
}
