//! The screens that add a development up: its dashboard, its reservation calendar and its map of
//! units.

use std::collections::{BTreeMap, HashMap};

use oe_core::{
    Ctx, Module, Money, Outcome, Principal, Reply, State, ask,
    stored::{Id, failed},
    text,
};
use rust_decimal::Decimal;
use serde::{Serialize, Serializer, ser::SerializeMap};
use sqlx::FromRow;

use crate::{READ, allowed, of, record, records::*, under};

const CURRENCY: &str = "SELECT COALESCE(currency, '') FROM oe_property_dev_development WHERE id = $1";
const PLOTS_BY_STATUS: &str =
    "SELECT status, count(*) FROM oe_property_dev_plot WHERE development_id = $1 GROUP BY status";
const BUYERS_BY_STATUS: &str =
    "SELECT status, count(*) FROM oe_property_dev_buyer WHERE development_id = $1 GROUP BY status";
const CONTRACTED: &str = "SELECT currency, COALESCE(SUM(contract_value), 0) FROM oe_property_dev_buyer \
     WHERE development_id = $1 AND status IN ('contracted', 'completed') GROUP BY currency";
const WORK: &str = "SELECT \
     (SELECT count(*) FROM oe_property_dev_snag s JOIN oe_property_dev_handover h ON h.id = s.handover_id \
      JOIN oe_property_dev_plot l ON l.id = h.plot_id \
      WHERE l.development_id = $1 AND s.status IN ('open', 'in_progress')) AS open_snags, \
     (SELECT count(*) FROM oe_property_dev_warranty_claim w JOIN oe_property_dev_plot l ON l.id = w.plot_id \
      WHERE l.development_id = $1 AND w.status IN ('raised', 'under_review', 'accepted')) AS open_warranty_claims, \
     count(*) FILTER (WHERE h.completed_at IS NOT NULL) AS completed_handovers, \
     count(*) FILTER (WHERE h.scheduled_at IS NOT NULL AND h.completed_at IS NULL) AS scheduled_handovers \
     FROM oe_property_dev_handover h JOIN oe_property_dev_plot l ON l.id = h.plot_id WHERE l.development_id = $1";
// Days are compared character by character, whatever the collation of the database.
const CALENDAR: &str = "SELECT t.id AS plot_id, t.plot_number, b.id AS buyer_id, \
     COALESCE(b.full_name, '') AS buyer_name, t.reservation_deadline, b.freeze_deadline, t.status \
     FROM oe_property_dev_plot t LEFT JOIN oe_property_dev_buyer b ON b.plot_id = t.id \
     WHERE t.development_id = $1 AND (\
       (t.reservation_deadline <> '' AND left(t.reservation_deadline, 10) COLLATE \"C\" BETWEEN $2 AND $3) \
       OR (b.freeze_deadline <> '' AND left(b.freeze_deadline, 10) COLLATE \"C\" BETWEEN $2 AND $3) \
       OR (b.contract_signed_at <> '' AND left(b.contract_signed_at, 10) COLLATE \"C\" BETWEEN $2 AND $3)) \
     ORDER BY t.reservation_deadline NULLS LAST, t.plot_number, t.created_at, b.created_at";
const MAP_PLOTS: &str = concat!(
    "SELECT ",
    plot_response!(),
    "FROM oe_property_dev_plot t WHERE t.development_id = $1 ORDER BY t.plot_number, t.id LIMIT 10000"
);
const MAP_BLOCKS: &str = "SELECT b.id, b.code, b.name FROM oe_property_dev_block b \
     JOIN oe_property_dev_phase p ON p.id = b.phase_id WHERE p.development_id = $1";

pub fn declare(module: Module) -> Module {
    module
        .get(
            "get_dashboard",
            "/api/v1/property-dev/developments/{dev_id}/dashboard",
            record(READ),
            State::On,
            dashboard,
        )
        .get(
            "get_sales_dashboard",
            "/api/v1/property-dev/developments/{dev_id}/sales-dashboard",
            record(READ),
            State::On,
            dashboard,
        )
        .get(
            "reservation_calendar",
            "/api/v1/property-dev/developments/{dev_id}/reservation-calendar",
            record(READ),
            State::On,
            calendar,
        )
        .get(
            "inventory_map",
            "/api/v1/property-dev/developments/{dev_id}/inventory-map/",
            record(READ),
            State::On,
            inventory_map,
        )
}

/// An object whose keys keep the order they were counted in.
pub(crate) struct InOrder<T>(pub(crate) Vec<(String, T)>);

impl<T: Serialize> Serialize for InOrder<T> {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut map = serializer.serialize_map(Some(self.0.len()))?;
        for (key, value) in &self.0 {
            map.serialize_entry(key, value)?;
        }
        map.end()
    }
}

#[derive(Serialize)]
struct Dashboard<'a> {
    development_id: &'a str,
    total_plots: i64,
    plots_by_status: InOrder<i64>,
    buyers_by_status: InOrder<i64>,
    contracted_value: Money,
    contracted_value_by_currency: InOrder<Money>,
    open_snags: i64,
    open_warranty_claims: i64,
    completed_handovers: i64,
    scheduled_handovers: i64,
    sell_through_percent: Money,
}

#[derive(FromRow)]
struct Work {
    open_snags: i64,
    open_warranty_claims: i64,
    completed_handovers: i64,
    scheduled_handovers: i64,
}

/// The sold share in percent with two decimals, rounded half to even.
fn share(sold: i64, total: i64) -> Money {
    let hundredths = if total > 0 {
        let (whole, rest) = (sold * 10_000 / total, sold * 10_000 % total);
        whole + i64::from(rest * 2 > total || (rest * 2 == total && whole % 2 == 1))
    } else {
        0
    };
    Money(Decimal::new(hundredths, 2))
}

/// The amounts of each currency, two spellings of one code added up.
fn by_currency(sums: Vec<(String, Money)>) -> Vec<(String, Money)> {
    let mut codes: BTreeMap<String, Decimal> = BTreeMap::new();
    for (currency, amount) in sums {
        let code = text::py_strip(&currency);
        if code.is_empty() {
            continue;
        }
        codes
            .entry(code.to_owned())
            .and_modify(|total| {
                let scale = total.scale().max(amount.0.scale());
                *total += amount.0;
                total.rescale(scale);
            })
            .or_insert(amount.0);
    }
    codes.into_iter().map(|(code, total)| (code, Money(total))).collect()
}

async fn dashboard(ctx: Ctx, user: Principal) -> Outcome {
    let development = ctx.id("dev_id")?;
    allowed(&ctx, &user, of::DEVELOPMENT, development).await?;
    let plots: Vec<(String, i64)> =
        sqlx::query_as(PLOTS_BY_STATUS).bind(development).fetch_all(&ctx.pool).await.map_err(failed)?;
    let buyers: Vec<(String, i64)> =
        sqlx::query_as(BUYERS_BY_STATUS).bind(development).fetch_all(&ctx.pool).await.map_err(failed)?;
    let sums: Vec<(String, Money)> =
        sqlx::query_as(CONTRACTED).bind(development).fetch_all(&ctx.pool).await.map_err(failed)?;
    let work: Work = sqlx::query_as(WORK).bind(development).fetch_one(&ctx.pool).await.map_err(failed)?;

    let total: i64 = plots.iter().map(|(_, count)| count).sum();
    let sold: i64 = plots
        .iter()
        .filter(|(status, _)| matches!(status.as_str(), "sold" | "handed_over"))
        .map(|(_, count)| count)
        .sum();
    let amounts = by_currency(sums);
    // One currency gives one figure. None, several or nothing at all give Python's plain zero.
    let contracted = match amounts.as_slice() {
        [(_, amount)] if !amount.0.is_zero() => *amount,
        _ => Money(Decimal::ZERO),
    };
    Reply::json(&Dashboard {
        development_id: development,
        total_plots: total,
        plots_by_status: InOrder(plots),
        buyers_by_status: InOrder(buyers),
        contracted_value: contracted,
        contracted_value_by_currency: InOrder(amounts),
        open_snags: work.open_snags,
        open_warranty_claims: work.open_warranty_claims,
        completed_handovers: work.completed_handovers,
        scheduled_handovers: work.scheduled_handovers,
        sell_through_percent: share(sold, total),
    })
}

#[derive(Serialize, FromRow)]
struct Deadline {
    plot_id: Id,
    plot_number: String,
    buyer_id: Option<Id>,
    buyer_name: String,
    reservation_deadline: Option<String>,
    freeze_deadline: Option<String>,
    status: String,
}

#[derive(Serialize)]
struct Calendar<'a> {
    development_id: &'a str,
    period_start: &'a str,
    period_end: &'a str,
    entries: Vec<Deadline>,
}

async fn calendar(ctx: Ctx, user: Principal) -> Outcome {
    let development = ctx.id("dev_id")?;
    ask::required(ask::day(&ctx, "period_start")?)?;
    ask::required(ask::day(&ctx, "period_end")?)?;
    let start = ask::required(ctx.query("period_start"))?;
    let end = ask::required(ctx.query("period_end"))?;
    allowed(&ctx, &user, of::DEVELOPMENT, development).await?;
    let entries: Vec<Deadline> =
        sqlx::query_as(CALENDAR).bind(development).bind(start).bind(end).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Calendar { development_id: development, period_start: start, period_end: end, entries })
}

#[derive(FromRow)]
struct Block {
    id: String,
    code: String,
    name: String,
}

#[derive(Serialize)]
struct Unit<'a> {
    id: &'a str,
    unit_code: String,
    status: &'a str,
    plot_type: Option<&'a str>,
    block_code: &'a str,
    floor: i32,
    base_price: Money,
    area_m2: Money,
    currency: &'a str,
    bedrooms: i32,
    bathrooms: i32,
}

#[derive(Serialize)]
struct Floor<'a> {
    floor: i32,
    plots: Vec<Unit<'a>>,
}

#[derive(Serialize)]
struct Building<'a> {
    block_code: &'a str,
    block_id: Option<&'a str>,
    name: &'a str,
    floors: Vec<Floor<'a>>,
}

#[derive(Default, Serialize)]
struct Counts {
    total: i64,
    available: i64,
    reserved: i64,
    sold: i64,
    handed_over: i64,
    held: i64,
    blocked: i64,
    under_construction: i64,
    ready: i64,
}

impl Counts {
    fn add(&mut self, status: &str) {
        self.total += 1;
        if matches!(status, "planned" | "ready") {
            self.available += 1;
        }
        let counter = match status {
            "available" => &mut self.available,
            "reserved" => &mut self.reserved,
            "sold" => &mut self.sold,
            "handed_over" => &mut self.handed_over,
            "held" => &mut self.held,
            "blocked" => &mut self.blocked,
            "under_construction" => &mut self.under_construction,
            "ready" => &mut self.ready,
            _ => return,
        };
        *counter += 1;
    }
}

#[derive(Serialize)]
struct Map<'a> {
    development_id: &'a str,
    currency: &'a str,
    blocks: Vec<Building<'a>>,
    summary: Counts,
}

/// `_derive_unit_code`: block, floor and position, or the plot number.
fn unit_code(plot: &PlotResponse, block: &str) -> String {
    let position = plot.position_on_floor.as_deref().filter(|at| !at.is_empty());
    match (plot.level_in_block, position.or(Some(plot.plot_number.as_str()).filter(|at| !at.is_empty()))) {
        (Some(level), Some(position)) if !block.is_empty() => {
            let position = text::py_strip(position);
            let position = if position.is_empty() { "00" } else { position };
            format!("{block}-{level:02}-{position}")
        }
        _ if plot.plot_number.is_empty() => "-".to_owned(),
        _ => plot.plot_number.clone(),
    }
}

/// An amount of the map: a plain zero when there is none, and two decimals at most.
fn shown(amount: Money) -> Money {
    if amount.0.is_zero() {
        Money(Decimal::ZERO)
    } else if amount.0.scale() > 2 {
        amount.round(2)
    } else {
        amount
    }
}

async fn inventory_map(ctx: Ctx, user: Principal) -> Outcome {
    let development = ctx.id("dev_id")?;
    allowed(&ctx, &user, of::DEVELOPMENT, development).await?;
    let currency: String = sqlx::query_scalar(CURRENCY).bind(development).fetch_one(&ctx.pool).await.map_err(failed)?;
    let plots: Vec<PlotResponse> = under(&ctx, MAP_PLOTS, development).await?;
    let blocks: Vec<Block> = sqlx::query_as(MAP_BLOCKS).bind(development).fetch_all(&ctx.pool).await.map_err(failed)?;
    let blocks: HashMap<&str, &Block> = blocks.iter().map(|block| (block.id.as_str(), block)).collect();

    // The blocks in the order their first plot comes in, which settles two blocks of one code.
    let mut found: Vec<(Option<&Block>, Vec<&PlotResponse>)> = Vec::new();
    let mut places: HashMap<Option<&str>, usize> = HashMap::new();
    let mut summary = Counts::default();
    for plot in &plots {
        summary.add(&plot.status);
        let block = plot.block_id.as_ref().and_then(|id| blocks.get(id.0.as_str()).copied());
        let place = *places.entry(block.map(|block| block.id.as_str())).or_insert_with(|| {
            found.push((block, Vec::new()));
            found.len() - 1
        });
        found[place].1.push(plot);
    }
    let code_of = |block: Option<&'_ Block>| match block {
        Some(block) if !block.code.is_empty() => block.code.clone(),
        _ => "-".to_owned(),
    };
    found.sort_by_cached_key(|(block, _)| {
        let code = code_of(*block);
        (code == "-", code)
    });

    let buildings = found
        .into_iter()
        .map(|(block, plots)| {
            let code = block.map(|block| block.code.as_str()).filter(|code| !code.is_empty()).unwrap_or("-");
            let mut floors: BTreeMap<i32, Vec<&PlotResponse>> = BTreeMap::new();
            for plot in plots {
                floors.entry(plot.level_in_block.unwrap_or(0)).or_default().push(plot);
            }
            let floors = floors
                .into_iter()
                .rev()
                .map(|(floor, mut plots)| {
                    plots.sort_by(|a, b| {
                        let at = |plot: &PlotResponse| plot.position_on_floor.clone().unwrap_or_default();
                        at(a).cmp(&at(b)).then_with(|| a.plot_number.cmp(&b.plot_number))
                    });
                    let plots = plots
                        .into_iter()
                        .map(|plot| Unit {
                            id: &plot.id.0,
                            unit_code: unit_code(plot, code),
                            status: &plot.status,
                            plot_type: plot.house_type_label.as_deref(),
                            block_code: code,
                            floor,
                            base_price: shown(plot.price_base),
                            area_m2: shown(plot.area_m2),
                            currency: if plot.currency.is_empty() { &currency } else { &plot.currency },
                            bedrooms: plot.bedrooms,
                            bathrooms: plot.bathrooms,
                        })
                        .collect();
                    Floor { floor, plots }
                })
                .collect();
            Building {
                block_code: code,
                block_id: block.map(|block| block.id.as_str()),
                name: block.map_or("Unassigned", |block| &block.name),
                floors,
            }
        })
        .collect();
    Reply::json(&Map { development_id: development, currency: &currency, blocks: buildings, summary })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_half_goes_to_the_even_side() {
        assert_eq!(share(1, 3).to_string(), "33.33");
        assert_eq!(share(1, 32).to_string(), "3.12");
        assert_eq!(share(3, 32).to_string(), "9.38");
        assert_eq!(share(0, 0).to_string(), "0.00");
    }
}
