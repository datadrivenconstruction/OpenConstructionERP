//! How the sale of one development goes: its units by building, what was sold when, the money due
//! and received each month, how long units stay on offer and how many leads end in a handover.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, State, Stop, ask,
    stored::{Record, Stored, failed},
    text,
};
use rust_decimal::Decimal;
use serde::Serialize;
use sqlx::FromRow;
use time::OffsetDateTime;

use crate::{
    READ, allowed,
    boards::{cents, percent},
    of,
    screens::InOrder,
    wanted,
};

const CURRENCY: &str = "SELECT metadata::text FROM oe_property_dev_development WHERE id = $1";
const PHASES: &str = "SELECT id, code, name, sequence, status FROM oe_property_dev_phase \
     WHERE development_id = $1 ORDER BY sequence, code";
const BLOCKS: &str = "SELECT b.id, b.phase_id, b.code, b.name, b.levels_count, b.units_per_level, b.orientation \
     FROM oe_property_dev_block b JOIN oe_property_dev_phase p ON p.id = b.phase_id \
     WHERE p.development_id = $1 ORDER BY p.sequence, b.code";
const PLOTS: &str = "SELECT id, plot_number, status, area_m2, price_base, currency, level_in_block, \
     position_on_floor, house_type_id, block_id, \
     ((now() AT TIME ZONE 'UTC')::date - (created_at AT TIME ZONE 'UTC')::date) AS days \
     FROM oe_property_dev_plot WHERE development_id = $1 ORDER BY plot_number LIMIT 10000";
const HOUSE_TYPES: &str = "SELECT id, code, name FROM oe_property_dev_house_type WHERE development_id = $1";
const SIGNED: &str = "SELECT l.id AS plot_id, s.signing_date AS day, s.currency, s.total_value AS value, \
     l.area_m2 AS area FROM oe_property_dev_sales_contract s JOIN oe_property_dev_plot l ON l.id = s.plot_id \
     WHERE l.development_id = $1 AND s.status IN ('signed', 'countersigned') AND s.signing_date <> ''";
const BOUGHT: &str = "SELECT l.id AS plot_id, b.contract_signed_at AS day, b.currency, b.contract_value AS value, \
     COALESCE(l.area_m2, 0) AS area FROM oe_property_dev_buyer b \
     LEFT JOIN oe_property_dev_plot l ON l.id = b.plot_id \
     WHERE b.development_id = $1 AND b.contract_signed_at <> ''";
// Months are compared character by character, whatever the collation of the database.
const DUE: &str = "SELECT left(i.due_date, 7) AS month, 'due' AS kind, s.currency, sum(i.amount) AS amount \
     FROM oe_property_dev_instalment i JOIN oe_property_dev_payment_schedule c ON c.id = i.schedule_id \
     JOIN oe_property_dev_sales_contract s ON s.id = c.sales_contract_id \
     JOIN oe_property_dev_plot l ON l.id = s.plot_id \
     WHERE l.development_id = $1 AND s.status <> 'cancelled' AND c.status <> 'cancelled' \
     AND i.status NOT IN ('cancelled', 'waived') AND length(i.due_date) >= 7 \
     AND left(i.due_date, 7) COLLATE \"C\" BETWEEN $2 AND $3 GROUP BY 1, 3";
const MOVED: &str = "SELECT left(t.transaction_date, 7) AS month, \
     CASE WHEN t.direction = 'credit' THEN 'in' ELSE 'out' END AS kind, \
     COALESCE(NULLIF(t.currency, ''), a.currency, '') AS currency, sum(t.amount) AS amount \
     FROM oe_property_dev_escrow_transaction t JOIN oe_property_dev_escrow_account a ON a.id = t.escrow_account_id \
     WHERE a.development_id = $1 AND length(t.transaction_date) >= 7 \
     AND left(t.transaction_date, 7) COLLATE \"C\" BETWEEN $2 AND $3 GROUP BY 1, 2, 3";
const WAITING: &str = "SELECT DISTINCT r.plot_id FROM oe_property_dev_reservation r \
     JOIN oe_property_dev_plot l ON l.id = r.plot_id WHERE l.development_id = $1 AND r.status = 'active' \
     AND (r.expires_at IS NULL OR r.expires_at >= to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD')) \
     AND NOT EXISTS (SELECT 1 FROM oe_property_dev_sales_contract s WHERE s.plot_id = r.plot_id AND s.status IN \
       ('signed', 'countersigned', 'draft', 'sent_for_signature', 'partially_signed'))";
const STAGES: &str = "WITH plots AS (SELECT id FROM oe_property_dev_plot WHERE development_id = $1), \
     cut AS (SELECT now() - make_interval(days => $2) AS at, \
             to_char((now() - make_interval(days => $2)) AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS day) \
     SELECT ARRAY[\
     (SELECT count(*) FROM oe_property_dev_lead x, cut WHERE x.development_id = $1 AND x.created_at >= cut.at), \
     (SELECT count(*) FROM oe_property_dev_reservation x, cut \
      WHERE x.plot_id IN (SELECT id FROM plots) AND x.created_at >= cut.at), \
     (SELECT count(*) FROM oe_property_dev_sales_contract x, cut \
      WHERE x.plot_id IN (SELECT id FROM plots) AND x.created_at >= cut.at), \
     (SELECT count(*) FROM oe_property_dev_sales_contract x, cut WHERE x.plot_id IN (SELECT id FROM plots) \
      AND x.status IN ('signed', 'countersigned') AND x.signing_date >= cut.day), \
     (SELECT count(*) FROM oe_property_dev_handover x, cut \
      WHERE x.plot_id IN (SELECT id FROM plots) AND x.completed_at >= cut.day)]";

pub fn declare(module: Module) -> Module {
    let read = Access::Permission(READ);
    module
        .get(
            "dashboard_inventory_heatmap",
            "/api/v1/property-dev/dashboards/inventory-heatmap",
            read,
            State::On,
            heatmap,
        )
        .get("dashboard_sales_velocity", "/api/v1/property-dev/dashboards/sales-velocity", read, State::On, velocity)
        .get(
            "dashboard_cashflow_waterfall",
            "/api/v1/property-dev/dashboards/cashflow-waterfall",
            read,
            State::On,
            waterfall,
        )
        .get("dashboard_inventory_ageing", "/api/v1/property-dev/dashboards/inventory-ageing", read, State::On, ageing)
        .get(
            "dashboard_funnel_conversion",
            "/api/v1/property-dev/dashboards/funnel-conversion",
            read,
            State::On,
            funnel,
        )
}

/// The rows of the development `$1`.
async fn rows<T>(ctx: &Ctx, sql: &'static str, development: &str) -> Result<Vec<T>, Stop>
where
    T: for<'r> FromRow<'r, sqlx::postgres::PgRow> + Send + Unpin,
{
    sqlx::query_as(sql).bind(development).fetch_all(&ctx.pool).await.map_err(failed)
}

#[derive(FromRow)]
struct Phase {
    id: String,
    code: String,
    name: String,
    sequence: i32,
    status: String,
}

#[derive(FromRow)]
struct Block {
    id: String,
    phase_id: String,
    code: String,
    name: String,
    levels_count: i32,
    units_per_level: i32,
    orientation: Option<String>,
}

#[derive(FromRow)]
struct Plot {
    id: String,
    plot_number: String,
    status: String,
    area_m2: Money,
    price_base: Money,
    currency: String,
    level_in_block: Option<i32>,
    position_on_floor: Option<String>,
    house_type_id: Option<String>,
    block_id: Option<String>,
    days: i32,
}

#[derive(Serialize)]
struct Cell<'a> {
    plot_id: &'a str,
    plot_number: &'a str,
    status: &'a str,
    area_m2: Money,
    price_base: Money,
    currency: &'a str,
    level_in_block: Option<i32>,
    position_on_floor: Option<&'a str>,
    house_type_id: Option<&'a str>,
}

#[derive(Serialize)]
struct Building<'a> {
    block_id: Option<&'a str>,
    code: &'a str,
    name: &'a str,
    levels_count: i32,
    units_per_level: i32,
    orientation: Option<&'a str>,
    units: Vec<Cell<'a>>,
}

#[derive(Serialize)]
struct Stretch<'a> {
    phase_id: Option<&'a str>,
    code: &'a str,
    name: &'a str,
    sequence: i32,
    status: &'a str,
    blocks: Vec<Building<'a>>,
}

#[derive(Serialize)]
struct Heatmap<'a> {
    development_id: &'a str,
    currency: &'a str,
    phases: Vec<Stretch<'a>>,
    total_units: usize,
    status_counts: InOrder<i64>,
}

/// Python's `value or 0` of an amount.
fn or_zero(amount: Money) -> Money {
    if amount.0.is_zero() { Money(Decimal::ZERO) } else { amount }
}

fn some(text: Option<&str>) -> Option<&str> {
    text.filter(|text| !text.is_empty())
}

fn cell(plot: &Plot) -> Cell<'_> {
    Cell {
        plot_id: &plot.id,
        plot_number: &plot.plot_number,
        status: &plot.status,
        area_m2: or_zero(plot.area_m2),
        price_base: or_zero(plot.price_base),
        currency: &plot.currency,
        level_in_block: plot.level_in_block,
        position_on_floor: plot.position_on_floor.as_deref(),
        house_type_id: plot.house_type_id.as_deref(),
    }
}

/// How many plots there are of each status, in the order the statuses are met.
fn counted(plots: &[Plot]) -> InOrder<i64> {
    let mut counts: Vec<(String, i64)> = Vec::new();
    for plot in plots {
        match counts.iter_mut().find(|(status, _)| *status == plot.status) {
            Some((_, count)) => *count += 1,
            None => counts.push((plot.status.clone(), 1)),
        }
    }
    InOrder(counts)
}

async fn heatmap(ctx: Ctx, user: Principal) -> Outcome {
    let development = wanted(&ctx, "dev_id")?;
    allowed(&ctx, &user, of::DEVELOPMENT, development).await?;
    let metadata: Stored<Option<Record>> =
        sqlx::query_scalar(CURRENCY).bind(development).fetch_one(&ctx.pool).await.map_err(failed)?;
    let currency = match metadata.0.as_ref().and_then(|metadata| metadata.get("currency")) {
        None => "",
        Some(serde_json::Value::String(currency)) => currency.as_str(),
        Some(_) => return Err(Stop::Forward("a currency that is no text")),
    };
    let phases: Vec<Phase> = rows(&ctx, PHASES, development).await?;
    let mut blocks: Vec<Block> = rows(&ctx, BLOCKS, development).await?;
    let plots: Vec<Plot> = rows(&ctx, PLOTS, development).await?;
    let types: Vec<(String, String, String)> = rows(&ctx, HOUSE_TYPES, development).await?;
    blocks.sort_by(|a, b| a.code.cmp(&b.code));

    let known: HashSet<&str> = blocks.iter().map(|block| block.id.as_str()).collect();
    let mut inside: HashMap<&str, Vec<&Plot>> = HashMap::new();
    let mut loose: Vec<(Option<&str>, Vec<&Plot>)> = Vec::new();
    for plot in &plots {
        if let Some(block) = plot.block_id.as_deref().filter(|id| known.contains(id)) {
            inside.entry(block).or_default().push(plot);
            continue;
        }
        let kind = plot.house_type_id.as_deref();
        match loose.iter_mut().find(|(other, _)| *other == kind) {
            Some((_, plots)) => plots.push(plot),
            None => loose.push((kind, vec![plot])),
        }
    }
    for plots in inside.values_mut() {
        let at = |plot: &Plot| (plot.level_in_block.unwrap_or(0), plot.position_on_floor.clone().unwrap_or_default());
        plots.sort_by(|a, b| at(a).cmp(&at(b)).then_with(|| a.plot_number.cmp(&b.plot_number)));
    }
    for (_, plots) in &mut loose {
        plots.sort_by(|a, b| a.plot_number.cmp(&b.plot_number));
    }

    let or_one = |number: i32| if number == 0 { 1 } else { number };
    let mut shown: Vec<Stretch<'_>> = phases
        .iter()
        .map(|phase| Stretch {
            phase_id: Some(&phase.id),
            code: &phase.code,
            name: &phase.name,
            sequence: phase.sequence,
            status: &phase.status,
            blocks: blocks
                .iter()
                .filter(|block| block.phase_id == phase.id)
                .map(|block| Building {
                    block_id: Some(&block.id),
                    code: &block.code,
                    name: &block.name,
                    levels_count: or_one(block.levels_count),
                    units_per_level: or_one(block.units_per_level),
                    orientation: block.orientation.as_deref(),
                    units: inside.get(block.id.as_str()).into_iter().flatten().map(|plot| cell(plot)).collect(),
                })
                .collect(),
        })
        .collect();
    if !loose.is_empty() {
        let blocks = loose
            .iter()
            .map(|(kind, plots)| {
                let of = kind.and_then(|kind| types.iter().find(|(id, _, _)| id == kind));
                Building {
                    block_id: None,
                    code: of.map_or("-", |of| &of.1),
                    name: of.map_or("Unassigned", |of| &of.2),
                    levels_count: 1,
                    units_per_level: i32::try_from(plots.len()).unwrap_or(i32::MAX),
                    orientation: None,
                    units: plots.iter().map(|plot| cell(plot)).collect(),
                }
            })
            .collect();
        shown.push(Stretch {
            phase_id: None,
            code: "-",
            name: "Legacy (no phase)",
            sequence: 9999,
            status: "planned",
            blocks,
        });
    }
    Reply::json(&Heatmap {
        development_id: development,
        currency,
        phases: shown,
        total_units: plots.len(),
        status_counts: counted(&plots),
    })
}

#[derive(Debug, PartialEq, Serialize)]
struct Amount {
    currency: String,
    amount: Money,
}

type Sums = BTreeMap<String, Decimal>;

fn add(sums: &mut Sums, currency: &str, amount: Decimal) {
    *sums.entry(currency.to_owned()).or_default() += amount;
}

/// An amount to the cent. Python refuses one of more digits than its field holds.
fn cent(amount: Decimal, digits: u32) -> Result<Money, Stop> {
    let amount = cents(amount);
    if amount.abs() >= Decimal::from(10_i64.pow(digits - 2)) {
        return Err(Stop::Forward("a sum with too many digits"));
    }
    Ok(Money(amount))
}

fn flat(sums: &Sums) -> Result<Vec<Amount>, Stop> {
    sums.iter().map(|(currency, sum)| Ok(Amount { currency: currency.clone(), amount: cent(*sum, 15)? })).collect()
}

#[derive(FromRow)]
struct Sale {
    plot_id: Option<String>,
    day: String,
    currency: String,
    value: Decimal,
    area: Decimal,
}

/// The week, month or quarter of a day.
fn period(day: &str, by: &str) -> Result<String, Stop> {
    let end = day.char_indices().nth(10).map_or(day.len(), |(at, _)| at);
    let day = text::day(&day[..end]).ok_or(Stop::Forward("a day Python reads its own way"))?;
    let (year, month) = (day.year(), u8::from(day.month()));
    Ok(match by {
        "week" => {
            let (year, week, _) = day.to_iso_week_date();
            format!("{year:04}-W{week:02}")
        }
        "quarter" => format!("{year:04}-Q{}", (month - 1) / 3 + 1),
        _ => format!("{year:04}-{month:02}"),
    })
}

#[derive(Serialize)]
struct Bucket {
    period: String,
    units: i64,
    area_m2: Money,
    revenue: Vec<Amount>,
}

#[derive(Serialize)]
struct Sold {
    units: i64,
    area_m2: Money,
    revenue: Vec<Amount>,
}

#[derive(Serialize)]
struct Velocity<'a> {
    development_id: &'a str,
    granularity: &'a str,
    series: Vec<Bucket>,
    currencies: BTreeSet<String>,
    totals: Sold,
}

async fn velocity(ctx: Ctx, user: Principal) -> Outcome {
    let development = wanted(&ctx, "dev_id")?;
    let granularity = ask::one_of(&ctx, "granularity", &["week", "month", "quarter"])?.unwrap_or("month");
    allowed(&ctx, &user, of::DEVELOPMENT, development).await?;
    let mut sales: Vec<Sale> = rows(&ctx, SIGNED, development).await?;
    let signed: HashSet<String> = sales.iter().filter_map(|sale| sale.plot_id.clone()).collect();
    let bought: Vec<Sale> = rows(&ctx, BOUGHT, development).await?;
    sales.extend(bought.into_iter().filter(|sale| sale.plot_id.as_ref().is_none_or(|id| !signed.contains(id))));

    let mut periods: BTreeMap<String, (i64, Decimal, Sums)> = BTreeMap::new();
    let mut currencies = BTreeSet::new();
    for sale in sales {
        let (units, area, revenue) = periods.entry(period(&sale.day, granularity)?).or_default();
        *units += 1;
        *area += sale.area;
        add(revenue, &sale.currency, sale.value);
        currencies.insert(sale.currency);
    }
    let (mut units, mut area, mut revenue) = (0, Decimal::ZERO, Sums::new());
    let mut series = Vec::new();
    for (period, (sold, size, sums)) in periods {
        units += sold;
        area += size;
        for (currency, sum) in &sums {
            add(&mut revenue, currency, *sum);
        }
        series.push(Bucket { period, units: sold, area_m2: cent(size, 18)?, revenue: flat(&sums)? });
    }
    let totals = Sold { units, area_m2: cent(area, 18)?, revenue: flat(&revenue)? };
    Reply::json(&Velocity { development_id: development, granularity, series, currencies, totals })
}

/// The months from the first one on, which may be written as a thirteenth month too.
fn window(first: &str, months: i64) -> Result<Vec<String>, Stop> {
    let digits = first.len() == 7
        && first.bytes().enumerate().all(|(at, byte)| if at == 4 { byte == b'-' } else { byte.is_ascii_digit() });
    let odd = Stop::Forward("a month Python refuses");
    if !digits {
        return Err(odd);
    }
    let (Ok(year), Ok(month)) = (first[..4].parse::<i64>(), first[5..].parse::<i64>()) else { return Err(odd) };
    let start = year * 12 + month - 1;
    if start < 0 || start + months > 10_000 * 12 {
        return Err(Stop::Forward("a year of more or less than four digits"));
    }
    Ok((start..start + months).map(|month| format!("{:04}-{:02}", month / 12, month % 12 + 1)).collect())
}

#[derive(FromRow)]
struct Flow {
    month: String,
    kind: String,
    currency: String,
    amount: Decimal,
}

/// What was due, came in and went out.
#[derive(Clone, Default)]
struct Flows([Sums; 3]);

#[derive(Serialize)]
struct Month<'a> {
    month: &'a str,
    #[serde(flatten)]
    flows: Shown,
}

#[derive(Serialize)]
struct Shown {
    scheduled: Vec<Amount>,
    actual_collected: Vec<Amount>,
    actual_disbursed: Vec<Amount>,
}

impl Flows {
    fn shown(&self) -> Result<Shown, Stop> {
        let [due, received, spent] = &self.0;
        Ok(Shown { scheduled: flat(due)?, actual_collected: flat(received)?, actual_disbursed: flat(spent)? })
    }
}

#[derive(Serialize)]
struct Waterfall<'a> {
    development_id: &'a str,
    start_month: &'a str,
    months: i64,
    currencies: BTreeSet<String>,
    series: Vec<Month<'a>>,
    totals: Shown,
}

async fn waterfall(ctx: Ctx, user: Principal) -> Outcome {
    let development = wanted(&ctx, "dev_id")?;
    let months = ask::whole(&ctx, "months", 1, 60)?.unwrap_or(12);
    let today = OffsetDateTime::now_utc();
    let current = format!("{:04}-{:02}", today.year(), u8::from(today.month()));
    let keys = window(ctx.query("start_month").unwrap_or(&current), months)?;
    allowed(&ctx, &user, of::DEVELOPMENT, development).await?;
    let (Some(first), Some(last)) = (keys.first(), keys.last()) else {
        return Err(Stop::Forward("a window without a month"));
    };
    let mut found: Vec<Flow> = Vec::new();
    for sql in [DUE, MOVED] {
        let flows: Vec<Flow> =
            sqlx::query_as(sql).bind(development).bind(first).bind(last).fetch_all(&ctx.pool).await.map_err(failed)?;
        found.extend(flows);
    }
    let mut series = vec![Flows::default(); keys.len()];
    let mut totals = Flows::default();
    let mut currencies = BTreeSet::new();
    for flow in found {
        let at = keys.binary_search(&flow.month).map_err(|_| Stop::Forward("a month Python trips over"))?;
        let kind = match flow.kind.as_str() {
            "due" => 0,
            "in" => 1,
            _ => 2,
        };
        add(&mut series[at].0[kind], &flow.currency, flow.amount);
        add(&mut totals.0[kind], &flow.currency, flow.amount);
        currencies.insert(flow.currency);
    }
    let series = keys
        .iter()
        .zip(&series)
        .map(|(month, flows)| Ok(Month { month, flows: flows.shown()? }))
        .collect::<Result<_, Stop>>()?;
    Reply::json(&Waterfall {
        development_id: development,
        start_month: first,
        months,
        currencies,
        series,
        totals: totals.shown()?,
    })
}

#[derive(Serialize)]
struct Unsold<'a> {
    plot_id: &'a str,
    plot_number: &'a str,
    status: &'a str,
    days_on_market: i32,
    block_id: Option<&'a str>,
    house_type_id: Option<&'a str>,
    price_base: Money,
    currency: &'a str,
}

#[derive(Serialize)]
struct Shelf<'a> {
    label: &'static str,
    count: usize,
    plots: Vec<Unsold<'a>>,
}

#[derive(Serialize)]
struct Ageing<'a> {
    development_id: &'a str,
    as_of: String,
    buckets: Vec<Shelf<'a>>,
    total_unsold: usize,
}

/// The shelf of a plot that was put on offer so many days ago.
fn shelf(days: i32) -> usize {
    match days {
        ..30 => 0,
        30..60 => 1,
        60..90 => 2,
        _ => 3,
    }
}

async fn ageing(ctx: Ctx, user: Principal) -> Outcome {
    let development = wanted(&ctx, "dev_id")?;
    allowed(&ctx, &user, of::DEVELOPMENT, development).await?;
    let plots: Vec<Plot> = rows(&ctx, PLOTS, development).await?;
    let waiting: Vec<String> =
        sqlx::query_scalar(WAITING).bind(development).fetch_all(&ctx.pool).await.map_err(failed)?;
    let as_of: String =
        sqlx::query_scalar("SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD')").fetch_one(&ctx.pool).await?;
    let labels = ["0\u{2013}30", "30\u{2013}60", "60\u{2013}90", "90+", "Reserved, no contract"];
    let mut buckets = labels.map(|label| Shelf { label, count: 0, plots: Vec::new() });
    let mut total_unsold = 0;
    for plot in plots.iter().filter(|plot| !matches!(plot.status.as_str(), "sold" | "handed_over")) {
        let bucket = &mut buckets[if waiting.contains(&plot.id) { 4 } else { shelf(plot.days) }];
        bucket.count += 1;
        total_unsold += 1;
        bucket.plots.push(Unsold {
            plot_id: &plot.id,
            plot_number: &plot.plot_number,
            status: &plot.status,
            days_on_market: plot.days,
            block_id: some(plot.block_id.as_deref()),
            house_type_id: some(plot.house_type_id.as_deref()),
            price_base: or_zero(plot.price_base),
            currency: &plot.currency,
        });
    }
    Reply::json(&Ageing { development_id: development, as_of, buckets: buckets.into(), total_unsold })
}

#[derive(Serialize)]
struct Stage {
    code: &'static str,
    label: &'static str,
    count: i64,
    drop_pct: Money,
}

#[derive(Serialize)]
struct Reached {
    leads: i64,
    conversion_pct: Money,
}

#[derive(Serialize)]
struct Funnel<'a> {
    development_id: &'a str,
    period_days: i64,
    stages: Vec<Stage>,
    totals: Reached,
}

async fn funnel(ctx: Ctx, user: Principal) -> Outcome {
    let development = wanted(&ctx, "dev_id")?;
    let period_days = ask::whole(&ctx, "period_days", 1, 365)?.unwrap_or(90);
    allowed(&ctx, &user, of::DEVELOPMENT, development).await?;
    let counts: Vec<i64> = sqlx::query_scalar(STAGES)
        .bind(development)
        .bind(i32::try_from(period_days).unwrap_or(i32::MAX))
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let names = [
        ("lead", "Lead"),
        ("reservation", "Reservation"),
        ("spa_draft", "SPA draft"),
        ("spa_signed", "SPA signed"),
        ("handover", "Handover"),
    ];
    let mut before = 0;
    let stages = names
        .into_iter()
        .zip(&counts)
        .map(|((code, label), count)| {
            let drop_pct = percent(before - count, before);
            before = *count;
            Stage { code, label, count: *count, drop_pct }
        })
        .collect();
    let (leads, handed) = (counts[0], counts[4]);
    let totals = Reached { leads, conversion_pct: percent(handed, leads) };
    Reply::json(&Funnel { development_id: development, period_days, stages, totals })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn periods() {
        let of = |day, by| period(day, by).ok();
        assert_eq!(of("2024-12-30T10:00", "week").as_deref(), Some("2025-W01"));
        assert_eq!(of("2025-08-01", "quarter").as_deref(), Some("2025-Q3"));
        assert_eq!(of("2025-08-01", "month").as_deref(), Some("2025-08"));
        assert_eq!(of("August", "month"), None);
    }

    #[test]
    fn months() {
        let of = |first, months| window(first, months).ok();
        assert_eq!(of("2026-11", 3), Some(vec!["2026-11".into(), "2026-12".into(), "2027-01".into()]));
        assert_eq!(of("2026-13", 1), Some(vec!["2027-01".into()]));
        assert_eq!(of("2026-00", 1), Some(vec!["2025-12".into()]));
        assert!(of("9999-12", 1).is_some());
        for (first, months) in [("9999-12", 2), ("0000-00", 1), ("2026-1", 1)] {
            assert_eq!(of(first, months), None);
        }
    }

    #[test]
    fn shelves() {
        assert_eq!([-1, 29, 30, 60, 89, 90].map(shelf), [0, 0, 1, 2, 2, 3]);
        assert!(cent(Decimal::from(10_i64.pow(13)), 15).is_err());
    }
}
