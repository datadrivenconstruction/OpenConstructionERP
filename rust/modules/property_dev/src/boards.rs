//! The boards of a sales director: how long reservations last, how long a sale takes, where the
//! buyers came from and what the brokers sold.
//!
//! These answers carry a tag of their content, and Python writes them another way than the rest:
//! with sorted keys, spaces and nothing beyond ASCII.

use std::{
    collections::{BTreeMap, HashMap},
    io,
};

use http::{HeaderValue, StatusCode, header};
use oe_core::{Access, Ctx, Module, Money, Outcome, Principal, Reply, State, Stop, ask, stored::failed, text};
use rust_decimal::Decimal;
use serde::Serialize;
use serde_json::ser::{Formatter, Serializer};
use sha2::{Digest, Sha256};
use sqlx::FromRow;
use time::OffsetDateTime;

use crate::READ;

const OWN: &str = concat!(
    "SELECT t.id FROM oe_property_dev_development t JOIN oe_projects_project p ON p.id = t.project_id \
     WHERE p.status <> 'archived' AND ",
    mine!("$1")
);

/// The day of a column, counted from 1970, in UTC as Python reads it.
macro_rules! day {
    ($column:literal) => {
        concat!("((", $column, " AT TIME ZONE 'UTC')::date - DATE '1970-01-01')")
    };
}

/// Whether a column lies from the day `$1` to the day `$2`, either of which may be open.
macro_rules! within {
    ($column:literal) => {
        concat!(
            "($1::text IS NULL OR ",
            $column,
            " >= $1::date::timestamp AT TIME ZONE 'UTC') AND ($2::text IS NULL OR ",
            $column,
            " < ($2::date + 1)::timestamp AT TIME ZONE 'UTC')"
        )
    };
}

/// The same for the day a contract was signed, which is a text.
macro_rules! signed_within {
    () => {
        "($1::text IS NULL OR s.signing_date >= $1) AND ($2::text IS NULL OR s.signing_date <= $2)"
    };
}

const RESERVED: &str = concat!(
    "SELECT ",
    day!("r.created_at"),
    " AS born, to_char(r.created_at AT TIME ZONE 'UTC', 'YYYY-MM') AS month, \
     r.status NOT IN ('cancelled', 'refunded', 'expired') AS live, \
     CASE WHEN jsonb_typeof(r.metadata::jsonb -> 'cancelled_at') = 'string' \
          THEN r.metadata::jsonb ->> 'cancelled_at' END AS cancelled_at, \
     CASE WHEN jsonb_typeof(r.metadata::jsonb -> 'refunded_at') = 'string' \
          THEN r.metadata::jsonb ->> 'refunded_at' END AS refunded_at, \
     CASE WHEN jsonb_typeof(r.metadata::jsonb -> 'expired_at') = 'string' \
          THEN r.metadata::jsonb ->> 'expired_at' END AS expired_at, count(*) AS number \
     FROM oe_property_dev_reservation r WHERE ",
    within!("r.created_at"),
    " AND ($3::text[] IS NULL OR r.plot_id IN \
       (SELECT l.id FROM oe_property_dev_plot l WHERE l.development_id = ANY($3))) \
     GROUP BY 1, 2, 3, 4, 5, 6"
);
const CLOSED: &str = concat!(
    "SELECT s.signing_date, h.completed_at, ",
    day!("r.created_at"),
    " AS reserved, ",
    day!("l.created_at"),
    " AS met FROM oe_property_dev_sales_contract s \
     LEFT JOIN oe_property_dev_reservation r ON r.id = s.reservation_id \
     LEFT JOIN oe_property_dev_handover h ON h.plot_id = s.plot_id \
     LEFT JOIN oe_property_dev_lead l ON l.id = r.lead_id \
     WHERE s.status IN ('signed', 'countersigned', 'registered') AND ",
    signed_within!(),
    " AND ($3::text[] IS NULL OR s.plot_id IN \
       (SELECT p.id FROM oe_property_dev_plot p WHERE p.development_id = ANY($3)))"
);

/// What is counted for the leads of a time, of the developments `$3` or of all.
macro_rules! of_leads {
    ($what:literal, $joins:literal, $by:literal) => {
        concat!(
            "SELECT ",
            $what,
            " FROM oe_property_dev_lead l ",
            $joins,
            " WHERE ",
            within!("l.created_at"),
            " AND ($3::text[] IS NULL OR l.development_id = ANY($3)) GROUP BY ",
            $by
        )
    };
}
const LEADS: &str = of_leads!("l.source, count(l.id), COALESCE(sum(l.source_cost), 0)", "", "l.source");
const LEADS_RESERVED: &str =
    of_leads!("l.source, count(DISTINCT r.id)", "JOIN oe_property_dev_reservation r ON r.lead_id = l.id", "l.source");
const LEADS_SOLD: &str = of_leads!(
    "l.source, s.currency, count(DISTINCT s.id), COALESCE(sum(s.total_value), 0)",
    "JOIN oe_property_dev_reservation r ON r.lead_id = l.id \
     JOIN oe_property_dev_sales_contract s ON s.reservation_id = r.id \
     AND s.status IN ('signed', 'countersigned', 'registered')",
    "l.source, s.currency"
);

const BROKERS: &str = "SELECT id, name FROM oe_property_dev_broker WHERE active";
const BROKER_LEADS: &str = concat!(
    "SELECT l.broker_id, count(l.id) FROM oe_property_dev_lead l WHERE l.broker_id IS NOT NULL AND ",
    within!("l.created_at"),
    " GROUP BY l.broker_id"
);
const BROKER_RESERVED: &str = concat!(
    "SELECT l.broker_id, count(DISTINCT r.id) FROM oe_property_dev_lead l \
     JOIN oe_property_dev_reservation r ON r.lead_id = l.id \
     WHERE l.broker_id IS NOT NULL AND r.status IN ('active', 'converted') AND ",
    within!("r.created_at"),
    " GROUP BY l.broker_id"
);
const BROKER_SOLD: &str = concat!(
    "SELECT l.broker_id, s.currency, count(DISTINCT s.id), COALESCE(sum(s.total_value), 0) \
     FROM oe_property_dev_lead l JOIN oe_property_dev_reservation r ON r.lead_id = l.id \
     JOIN oe_property_dev_sales_contract s ON s.reservation_id = r.id \
     WHERE l.broker_id IS NOT NULL AND s.status IN ('signed', 'countersigned', 'registered') AND ",
    signed_within!(),
    " GROUP BY l.broker_id, s.currency"
);
const BROKER_EARNED: &str = concat!(
    "SELECT c.broker_id, c.currency, COALESCE(sum(c.commission_amount), 0) \
     FROM oe_property_dev_commission_accrual c WHERE c.state <> 'cancelled' AND ",
    within!("c.created_at"),
    " GROUP BY c.broker_id, c.currency"
);

pub fn declare(module: Module) -> Module {
    let read = Access::Permission(READ);
    module
        .get(
            "dashboard_cohort_retention",
            "/api/v1/property-dev/dashboards/cohort-retention/",
            read,
            State::On,
            cohort_retention,
        )
        .get(
            "dashboard_time_to_close",
            "/api/v1/property-dev/dashboards/time-to-close/",
            read,
            State::On,
            time_to_close,
        )
        .get(
            "dashboard_lead_source_attribution",
            "/api/v1/property-dev/dashboards/lead-source-attribution/",
            read,
            State::On,
            lead_sources,
        )
        .get(
            "dashboard_broker_performance",
            "/api/v1/property-dev/dashboards/broker-performance/",
            read,
            State::On,
            brokers,
        )
        .get(
            "dashboard_conversion_funnel",
            "/api/v1/property-dev/dashboards/conversion-funnel/",
            read,
            State::On,
            conversion_funnel,
        )
}

/// `json.dumps(value, sort_keys=True)`, of a value whose keys are sorted already.
struct Spaced;

impl Formatter for Spaced {
    fn begin_array_value<W: ?Sized + io::Write>(&mut self, writer: &mut W, first: bool) -> io::Result<()> {
        if first { Ok(()) } else { writer.write_all(b", ") }
    }

    fn begin_object_key<W: ?Sized + io::Write>(&mut self, writer: &mut W, first: bool) -> io::Result<()> {
        if first { Ok(()) } else { writer.write_all(b", ") }
    }

    fn begin_object_value<W: ?Sized + io::Write>(&mut self, writer: &mut W) -> io::Result<()> {
        writer.write_all(b": ")
    }

    fn write_string_fragment<W: ?Sized + io::Write>(&mut self, writer: &mut W, fragment: &str) -> io::Result<()> {
        for char in fragment.chars() {
            if char.is_ascii() && char != '\u{7f}' {
                write!(writer, "{char}")?;
                continue;
            }
            for unit in char.encode_utf16(&mut [0; 2]) {
                write!(writer, "\\u{unit:04x}")?;
            }
        }
        Ok(())
    }
}

fn dumps<T: Serialize>(value: &T) -> Result<String, Stop> {
    let mut body = Vec::new();
    let written = value.serialize(&mut Serializer::with_formatter(&mut body, Spaced));
    written.ok().and_then(|()| String::from_utf8(body).ok()).ok_or(Stop::Forward("a board that is no JSON"))
}

/// The tag of a board, which differs from person to person.
fn tag(body: &str, user: &str) -> String {
    let digest = Sha256::digest(format!(r#"{{"p": {body}, "u": "{user}"}}"#));
    let hex: String = digest.iter().take(8).map(|byte| format!("{byte:02x}")).collect();
    format!("\"{hex}\"")
}

fn board<T: Serialize>(ctx: &Ctx, user: &Principal, value: &T) -> Outcome {
    let body = dumps(value)?;
    let tag = tag(&body, &user.id);
    let known = ctx.if_none_match.as_deref().is_some_and(|sent| text::py_strip(sent) == tag);
    let tag = HeaderValue::from_str(&tag).map_err(|_| Stop::Forward("a tag that is no header"))?;
    let headers = vec![(header::ETAG, tag), (header::CACHE_CONTROL, HeaderValue::from_static("private, max-age=120"))];
    Ok(if known {
        Reply { status: StatusCode::NOT_MODIFIED, body: Vec::new(), typed: false, headers }
    } else {
        Reply { status: StatusCode::OK, body: body.into_bytes(), typed: true, headers }
    })
}

/// The time asked for, each end as it was written.
struct Span<'a> {
    since: Option<&'a str>,
    until: Option<&'a str>,
}

impl<'a> Span<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        ask::day(ctx, "since")?;
        ask::day(ctx, "until")?;
        let until = ctx.query("until");
        if until == Some("9999-12-31") {
            return Err(Stop::Forward("the last day Python knows, which has no next one"));
        }
        Ok(Self { since: ctx.query("since"), until })
    }
}

/// The developments the user reaches, or `None` for an administrator, who sees all.
async fn reach(ctx: &Ctx, user: &Principal) -> Result<Option<Vec<String>>, Stop> {
    if user.is_admin() {
        return Ok(None);
    }
    Ok(Some(sqlx::query_scalar(OWN).bind(&user.id).fetch_all(&ctx.pool).await?))
}

fn nothing(reach: Option<&Vec<String>>) -> bool {
    reach.is_some_and(Vec::is_empty)
}

/// `date.fromisoformat(value[:10])` in days from 1970, or `None` for what is no day.
fn day_of(value: Option<&str>) -> Result<Option<i32>, Stop> {
    let Some(value) = value.filter(|value| !value.is_empty()) else { return Ok(None) };
    let end = value.char_indices().nth(10).map_or(value.len(), |(at, _)| at);
    let value = &value[..end];
    match text::day(value) {
        Some(day) => Ok(Some(day.to_julian_day() - EPOCH)),
        // Python also reads 20260131, 2026W05 and 2026-W05-6.
        None if matches!(value.len(), 7 | 8 | 10) => Err(Stop::Forward("a day written another way")),
        None => Ok(None),
    }
}

/// 1970-01-01 as a Julian day.
const EPOCH: i32 = 2_440_588;

/// `top / bottom` in tenths, rounded half to even.
fn tenths(top: i64, bottom: i64) -> Money {
    if bottom == 0 {
        return Money(Decimal::ZERO);
    }
    let (whole, rest) = (top.abs() / bottom, top.abs() % bottom);
    let whole = whole + i64::from(rest * 2 > bottom || (rest * 2 == bottom && whole % 2 == 1));
    let mut value = Decimal::new(whole, 1);
    // A share below zero that rounds to zero keeps its sign.
    value.set_sign_negative(top < 0);
    Money(value)
}

pub(crate) fn percent(part: i64, whole: i64) -> Money {
    tenths(part * 1000, whole)
}

pub(crate) fn cents(value: Decimal) -> Decimal {
    let mut value = value.round_dp(2);
    value.rescale(2);
    value
}

#[derive(Serialize)]
struct Amount {
    amount: Money,
    currency: String,
}

/// The sums by currency. Python refuses one of more than fifteen digits.
fn amounts(sums: &BTreeMap<String, Decimal>) -> Result<Vec<Amount>, Stop> {
    sums.iter()
        .map(|(currency, sum)| {
            if sum.abs() >= Decimal::new(10_000_000_000_000, 0) {
                return Err(Stop::Forward("a sum with too many digits"));
            }
            Ok(Amount { amount: Money(cents(*sum)), currency: currency.clone() })
        })
        .collect()
}

#[derive(FromRow)]
struct Reserved {
    born: i32,
    month: String,
    live: bool,
    cancelled_at: Option<String>,
    refunded_at: Option<String>,
    expired_at: Option<String>,
    number: i64,
}

impl Reserved {
    /// After how many days it ended, when that is known.
    fn lasted(&self) -> Result<Option<i32>, Stop> {
        if self.live {
            return Ok(None);
        }
        for ended in [&self.cancelled_at, &self.refunded_at, &self.expired_at] {
            if let Some(day) = day_of(ended.as_deref())? {
                return Ok(Some(day - self.born));
            }
        }
        Ok(None)
    }
}

#[derive(Default)]
struct Cohort {
    total: i64,
    still_active: i64,
    kept: [i64; 4],
}

#[derive(Serialize)]
struct CohortRow {
    cohort_month: String,
    retention_pct_d180: Money,
    retention_pct_d30: Money,
    retention_pct_d60: Money,
    retention_pct_d90: Money,
    still_active: i64,
    total: i64,
}

#[derive(Serialize)]
struct Cohorts<'a> {
    cohort_period: &'static str,
    cohorts: Vec<CohortRow>,
    since: Option<&'a str>,
    total_cohorts: usize,
    until: Option<&'a str>,
}

fn cohorts(rows: &[Reserved], today: i32) -> Result<Vec<CohortRow>, Stop> {
    let mut months: BTreeMap<&str, Cohort> = BTreeMap::new();
    for row in rows {
        let cohort = months.entry(&row.month).or_default();
        cohort.total += row.number;
        cohort.still_active += if row.live { row.number } else { 0 };
        let lasted = row.lasted()?;
        for (kept, days) in cohort.kept.iter_mut().zip([30, 60, 90, 180]) {
            if today - row.born >= days && lasted.is_none_or(|lasted| lasted > days) {
                *kept += row.number;
            }
        }
    }
    let row = |(month, cohort): (&str, Cohort)| {
        let [d30, d60, d90, d180] = cohort.kept.map(|kept| percent(kept, cohort.total));
        CohortRow {
            cohort_month: month.to_owned(),
            retention_pct_d180: d180,
            retention_pct_d30: d30,
            retention_pct_d60: d60,
            retention_pct_d90: d90,
            still_active: cohort.still_active,
            total: cohort.total,
        }
    };
    Ok(months.into_iter().map(row).collect())
}

async fn cohort_retention(ctx: Ctx, user: Principal) -> Outcome {
    if ctx.query("cohort_period").is_some_and(|period| period != "month") {
        return Err(Stop::Forward("a period Python refuses"));
    }
    let span = Span::read(&ctx)?;
    let reach = reach(&ctx, &user).await?;
    let rows: Vec<Reserved> = if nothing(reach.as_ref()) {
        Vec::new()
    } else {
        sqlx::query_as(RESERVED)
            .bind(span.since)
            .bind(span.until)
            .bind(&reach)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?
    };
    let today = OffsetDateTime::now_utc().date().to_julian_day() - EPOCH;
    let cohorts = cohorts(&rows, today)?;
    let total_cohorts = cohorts.len();
    board(
        &ctx,
        &user,
        &Cohorts { cohort_period: "month", cohorts, since: span.since, total_cohorts, until: span.until },
    )
}

/// The first and the last day of each bar, the last one open.
const BARS: [(&str, i32, i32); 7] = [
    ("0\u{2013}7d", 0, 7),
    ("8\u{2013}14d", 8, 14),
    ("15\u{2013}30d", 15, 30),
    ("31\u{2013}60d", 31, 60),
    ("61\u{2013}90d", 61, 90),
    ("91\u{2013}180d", 91, 180),
    (">180d", 181, -1),
];

#[derive(Serialize)]
struct Bar {
    count: usize,
    hi_days: i32,
    label: &'static str,
    lo_days: i32,
}

#[derive(Serialize)]
struct Stage {
    buckets: Vec<Bar>,
    mean_days: Money,
    p50_days: Money,
    p90_days: Money,
    sample_size: usize,
    stage: &'static str,
}

impl Stage {
    fn new(stage: &'static str, mut days: Vec<i32>) -> Self {
        days.sort_unstable();
        let at = |percent: usize| {
            let rank = (percent * days.len() / 100).min(days.len().saturating_sub(1));
            Money(Decimal::new(days.get(rank).map_or(0, |days| i64::from(*days) * 10), 1))
        };
        let bar = |(label, lo_days, hi_days): (&'static str, i32, i32)| Bar {
            count: days.iter().filter(|days| **days >= lo_days && (hi_days == -1 || **days <= hi_days)).count(),
            hi_days,
            label,
            lo_days,
        };
        let sum: i64 = days.iter().map(|days| i64::from(*days)).sum();
        Self {
            buckets: BARS.into_iter().map(bar).collect(),
            mean_days: tenths(sum * 10, i64::try_from(days.len()).unwrap_or(i64::MAX)),
            p50_days: at(50),
            p90_days: at(90),
            sample_size: days.len(),
            stage,
        }
    }
}

#[derive(FromRow)]
struct Closed {
    signing_date: Option<String>,
    completed_at: Option<String>,
    reserved: Option<i32>,
    met: Option<i32>,
}

#[derive(Serialize)]
struct TimeToClose<'a> {
    closed_sales: usize,
    since: Option<&'a str>,
    stages: Vec<Stage>,
    until: Option<&'a str>,
}

fn stages(rows: &[Closed]) -> Result<Vec<Stage>, Stop> {
    let mut steps: [Vec<i32>; 4] = Default::default();
    for row in rows {
        let (sold, handed) = (day_of(row.signing_date.as_deref())?, day_of(row.completed_at.as_deref())?);
        let pairs = [(row.met, row.reserved), (row.reserved, sold), (sold, handed), (row.met, handed)];
        for (step, pair) in steps.iter_mut().zip(pairs) {
            if let (Some(from), Some(to)) = pair
                && to >= from
            {
                step.push(to - from);
            }
        }
    }
    let names = ["lead_to_reservation", "reservation_to_sale", "sale_to_handover", "lead_to_handover"];
    Ok(names.into_iter().zip(steps).map(|(name, days)| Stage::new(name, days)).collect())
}

async fn time_to_close(ctx: Ctx, user: Principal) -> Outcome {
    let span = Span::read(&ctx)?;
    let reach = reach(&ctx, &user).await?;
    let (closed_sales, stages) = if nothing(reach.as_ref()) {
        (0, Vec::new())
    } else {
        let rows: Vec<Closed> = sqlx::query_as(CLOSED)
            .bind(span.since)
            .bind(span.until)
            .bind(&reach)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
        (rows.len(), stages(&rows)?)
    };
    board(&ctx, &user, &TimeToClose { closed_sales, since: span.since, stages, until: span.until })
}

#[derive(Default)]
struct Source {
    leads: i64,
    cost: Decimal,
    reservations: i64,
    sales: i64,
    revenue: BTreeMap<String, Decimal>,
}

#[derive(Serialize)]
struct SourceRow {
    conversion_to_reservation_pct: Money,
    conversion_to_sale_pct: Money,
    cpa: Option<Money>,
    cpa_currency: String,
    leads: i64,
    reservations: i64,
    revenue: Vec<Amount>,
    sales: i64,
    source: String,
    total_source_cost: Money,
}

impl SourceRow {
    fn new(source: String, sums: Source) -> Result<Self, Stop> {
        let revenue = amounts(&sums.revenue)?;
        let bought = sums.sales > 0 && sums.cost > Decimal::ZERO;
        // The first currency with the largest sum, however little sums of two currencies compare.
        let largest = revenue.iter().rev().max_by_key(|sum| sum.amount.0);
        Ok(Self {
            conversion_to_reservation_pct: percent(sums.reservations, sums.leads),
            conversion_to_sale_pct: percent(sums.sales, sums.leads),
            cpa: bought.then(|| Money(cents(sums.cost / Decimal::from(sums.sales)))),
            cpa_currency: largest.filter(|_| bought).map(|sum| sum.currency.clone()).unwrap_or_default(),
            leads: sums.leads,
            reservations: sums.reservations,
            revenue,
            sales: sums.sales,
            source,
            total_source_cost: Money(cents(sums.cost)),
        })
    }
}

#[derive(Serialize)]
struct Sources<'a> {
    rows: Vec<SourceRow>,
    since: Option<&'a str>,
    total_leads: i64,
    until: Option<&'a str>,
}

async fn lead_sources(ctx: Ctx, user: Principal) -> Outcome {
    let span = Span::read(&ctx)?;
    let reach = reach(&ctx, &user).await?;
    let mut sources: BTreeMap<String, Source> = BTreeMap::new();
    if !nothing(reach.as_ref()) {
        let leads: Vec<(String, i64, Decimal)> =
            sqlx::query_as(LEADS).bind(span.since).bind(span.until).bind(&reach).fetch_all(&ctx.pool).await?;
        let reserved: Vec<(String, i64)> =
            sqlx::query_as(LEADS_RESERVED).bind(span.since).bind(span.until).bind(&reach).fetch_all(&ctx.pool).await?;
        let sold: Vec<(String, String, i64, Decimal)> =
            sqlx::query_as(LEADS_SOLD).bind(span.since).bind(span.until).bind(&reach).fetch_all(&ctx.pool).await?;
        for (source, leads, cost) in leads {
            if source.is_empty() {
                return Err(Stop::Forward("leads without a source, which Python files under another one"));
            }
            sources.insert(source, Source { leads, cost, ..Source::default() });
        }
        for (source, reservations) in reserved {
            sources.entry(source).or_default().reservations = reservations;
        }
        for (source, currency, sales, revenue) in sold {
            let sums = sources.entry(source).or_default();
            sums.sales += sales;
            *sums.revenue.entry(currency).or_default() += revenue;
        }
    }
    let total_leads = sources.values().map(|sums| sums.leads).sum();
    let rows = sources.into_iter().map(|(source, sums)| SourceRow::new(source, sums)).collect::<Result<_, _>>()?;
    board(&ctx, &user, &Sources { rows, since: span.since, total_leads, until: span.until })
}

#[derive(Default)]
struct Sold {
    id: String,
    name: String,
    leads: i64,
    reservations: i64,
    sales: i64,
    value: BTreeMap<String, Decimal>,
    earned: BTreeMap<String, Decimal>,
}

/// The brokers in the order they were first met, which decides between equals.
#[derive(Default)]
struct Roster {
    brokers: Vec<Sold>,
    places: HashMap<String, usize>,
}

impl Roster {
    fn of(&mut self, id: String) -> &mut Sold {
        let next = self.brokers.len();
        let place = *self.places.entry(id.clone()).or_insert(next);
        if place == next {
            self.brokers.push(Sold { id, ..Sold::default() });
        }
        &mut self.brokers[place]
    }
}

#[derive(Serialize)]
struct BrokerRow {
    broker_id: String,
    broker_name: String,
    commission_earned: Vec<Amount>,
    conversion_rate_pct: Money,
    gmv: Vec<Amount>,
    leads_assigned: i64,
    reservations_closed: i64,
    sales_closed: i64,
}

#[derive(Serialize)]
struct Leaders<'a> {
    rows: Vec<BrokerRow>,
    since: Option<&'a str>,
    total_brokers: usize,
    until: Option<&'a str>,
}

async fn brokers(ctx: Ctx, user: Principal) -> Outcome {
    let span = Span::read(&ctx)?;
    if !user.is_admin() {
        return Err(Stop::Forward("Python reads the tenant from the token"));
    }
    let mut roster = Roster::default();
    let named: Vec<(String, String)> = sqlx::query_as(BROKERS).fetch_all(&ctx.pool).await?;
    for (id, name) in named {
        roster.of(id).name = name;
    }
    let leads: Vec<(String, i64)> =
        sqlx::query_as(BROKER_LEADS).bind(span.since).bind(span.until).fetch_all(&ctx.pool).await?;
    for (id, number) in leads {
        roster.of(id).leads = number;
    }
    let reserved: Vec<(String, i64)> =
        sqlx::query_as(BROKER_RESERVED).bind(span.since).bind(span.until).fetch_all(&ctx.pool).await?;
    for (id, number) in reserved {
        roster.of(id).reservations = number;
    }
    let sold: Vec<(String, String, i64, Decimal)> =
        sqlx::query_as(BROKER_SOLD).bind(span.since).bind(span.until).fetch_all(&ctx.pool).await?;
    for (id, currency, number, value) in sold {
        let broker = roster.of(id);
        broker.sales += number;
        *broker.value.entry(currency).or_default() += value;
    }
    let earned: Vec<(String, String, Decimal)> =
        sqlx::query_as(BROKER_EARNED).bind(span.since).bind(span.until).fetch_all(&ctx.pool).await?;
    for (id, currency, value) in earned {
        *roster.of(id).earned.entry(currency).or_default() += value;
    }
    let unnamed: Vec<&str> =
        roster.brokers.iter().filter(|broker| broker.name.is_empty()).map(|broker| broker.id.as_str()).collect();
    if !unnamed.is_empty() {
        let names: Vec<(String, String)> =
            sqlx::query_as("SELECT id, name FROM oe_property_dev_broker WHERE id = ANY($1)")
                .bind(&unnamed)
                .fetch_all(&ctx.pool)
                .await?;
        for (id, name) in names {
            roster.of(id).name = name;
        }
    }
    let mut brokers = roster.brokers;
    let largest = |broker: &Sold| broker.value.values().copied().max().unwrap_or_default();
    brokers.sort_by_key(|broker| std::cmp::Reverse(largest(broker)));
    let row = |broker: Sold| {
        Ok::<_, Stop>(BrokerRow {
            commission_earned: amounts(&broker.earned)?,
            conversion_rate_pct: percent(broker.sales, broker.leads),
            gmv: amounts(&broker.value)?,
            leads_assigned: broker.leads,
            reservations_closed: broker.reservations,
            sales_closed: broker.sales,
            broker_id: broker.id,
            broker_name: broker.name,
        })
    };
    let rows = brokers.into_iter().map(row).collect::<Result<Vec<_>, _>>()?;
    let total_brokers = rows.len();
    board(&ctx, &user, &Leaders { rows, since: span.since, total_brokers, until: span.until })
}

/// The leads of a time, `$3` the developments or all, `$4` the kind of plot they want or any, and
/// how many of them came how far.
const STEPS: &str = concat!(
    "WITH leads AS (SELECT l.id, l.status FROM oe_property_dev_lead l WHERE ",
    within!("l.created_at"),
    " AND ($3::text[] IS NULL OR l.development_id = ANY($3)) AND ($4::text IS NULL OR l.preferred_house_type_id IN \
        (SELECT house_type_id FROM oe_property_dev_plot WHERE house_type_label = $4))), \
     kept AS (SELECT r.id FROM oe_property_dev_reservation r WHERE r.lead_id IN (SELECT id FROM leads)), \
     sold AS (SELECT s.id, s.plot_id FROM oe_property_dev_sales_contract s \
        WHERE s.reservation_id IN (SELECT id FROM kept) AND s.status IN ('signed', 'countersigned', 'registered')) \
     SELECT ARRAY[(SELECT count(*) FROM leads), \
     (SELECT count(*) FROM leads WHERE status IN \
        ('qualified', 'viewing_scheduled', 'visited', 'quotation_sent', 'negotiating', 'converted')), \
     (SELECT count(*) FROM kept), (SELECT count(*) FROM sold), \
     (SELECT count(*) FROM oe_property_dev_handover h \
        WHERE h.completed_at IS NOT NULL AND h.plot_id IN (SELECT plot_id FROM sold))]"
);

#[derive(Serialize)]
struct Step {
    code: &'static str,
    conversion_from_top_pct: Money,
    count: i64,
    drop_pct: Money,
    label: &'static str,
}

#[derive(Serialize)]
struct Steps<'a> {
    dev_id: Option<&'a str>,
    overall_conversion_pct: Money,
    plot_type: Option<&'a str>,
    since: Option<&'a str>,
    steps: Vec<Step>,
    until: Option<&'a str>,
}

/// How far the leads came. Python takes a share of the step before, and none of the first.
fn steps(counts: &[i64]) -> Vec<Step> {
    let names = [
        ("leads", "Leads"),
        ("qualified", "Qualified"),
        ("reservation", "Reservation"),
        ("sale", "Sale"),
        ("handover", "Handover"),
    ];
    let top = counts.first().copied().unwrap_or_default();
    let mut before = 0;
    let step = |((code, label), count): ((&'static str, &'static str), &i64)| {
        let drop_pct = percent(before - count, before);
        before = *count;
        Step { code, conversion_from_top_pct: percent(*count, top), count: *count, drop_pct, label }
    };
    names.into_iter().zip(counts).map(step).collect()
}

async fn conversion_funnel(ctx: Ctx, user: Principal) -> Outcome {
    let span = Span::read(&ctx)?;
    let dev_id = ask::id(&ctx, "dev_id")?;
    let plot_type = crate::text(&ctx, "plot_type")?;
    if plot_type.is_some_and(|kind| kind.chars().count() > 120) {
        return Err(Stop::Forward("a kind of plot that is too long"));
    }
    let reach = match dev_id {
        Some(id) => {
            crate::allowed(&ctx, &user, crate::of::DEVELOPMENT, id).await?;
            Some(vec![id.to_owned()])
        }
        None => reach(&ctx, &user).await?,
    };
    let counts: Vec<i64> = if nothing(reach.as_ref()) {
        Vec::new()
    } else {
        sqlx::query_scalar(STEPS)
            .bind(span.since)
            .bind(span.until)
            .bind(&reach)
            .bind(plot_type.filter(|kind| !kind.is_empty()))
            .fetch_one(&ctx.pool)
            .await
            .map_err(failed)?
    };
    let overall = match counts[..] {
        [top, .., last] => percent(last, top),
        _ => Money(Decimal::ZERO),
    };
    board(
        &ctx,
        &user,
        &Steps {
            dev_id,
            overall_conversion_pct: overall,
            plot_type,
            since: span.since,
            steps: steps(&counts),
            until: span.until,
        },
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn writes_as_python_does() {
        let bar = Bar { count: 1, hi_days: 7, label: "0\u{2013}7d \u{7f}\u{1f600}\"\n", lo_days: 0 };
        let one = r#"{"count": 1, "hi_days": 7, "label": "0\u20137d \u007f\ud83d\ude00\"\n", "lo_days": 0}"#;
        assert_eq!(dumps(&[&bar, &bar]).ok(), Some(format!("[{one}, {one}]")));
    }

    #[test]
    fn tags_a_board_for_one_person() {
        // hashlib.sha256(json.dumps({"u": "me", "p": {}}, sort_keys=True).encode()).hexdigest()[:16]
        assert_eq!(tag("{}", "me"), "\"758b036f19fd4bae\"");
    }

    #[test]
    fn rounds_half_to_even() {
        let text = |money: Money| money.0.to_string();
        assert_eq!(text(percent(1, 16)), "6.2");
        assert_eq!(text(percent(3, 16)), "18.8");
        assert_eq!(text(percent(2, 2)), "100.0");
        assert_eq!(text(percent(1, 0)), "0");
        assert_eq!((text(percent(-1, 16)), text(percent(0, 5))), ("-6.2".into(), "0.0".into()));
        assert_eq!(percent(-1, 9_999).to_string(), "-0.0");
    }

    #[test]
    fn ranks_the_days() {
        let stage = Stage::new("s", vec![200, 0, 8, 7]);
        let text = |money: Money| money.0.to_string();
        assert_eq!(stage.buckets.iter().map(|bar| bar.count).collect::<Vec<_>>(), [2, 1, 0, 0, 0, 0, 1]);
        assert_eq!(
            (text(stage.mean_days), text(stage.p50_days), text(stage.p90_days)),
            ("53.8".into(), "8.0".into(), "200.0".into())
        );
        let none = Stage::new("s", Vec::new());
        assert_eq!((text(none.mean_days), text(none.p50_days)), ("0".into(), "0.0".into()));
    }

    #[test]
    fn keeps_a_reservation_until_it_ends() {
        let row = |live, ended: Option<&str>| Reserved {
            born: 0,
            month: "1970-01".into(),
            live,
            cancelled_at: ended.map(str::to_owned),
            refunded_at: None,
            expired_at: None,
            number: 1,
        };
        let rows = [row(true, None), row(false, Some("1970-03-12T10:00:00")), row(false, Some("never"))];
        let [cohort] = &cohorts(&rows, 100).ok().unwrap()[..] else { panic!() };
        assert_eq!((cohort.total, cohort.still_active), (3, 1));
        let kept = [cohort.retention_pct_d60, cohort.retention_pct_d90, cohort.retention_pct_d180];
        assert_eq!(kept.map(|kept| kept.0.to_string()), ["100.0", "66.7", "0.0"]);
    }
}
