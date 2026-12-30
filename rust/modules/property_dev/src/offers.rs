//! What a plot costs: with the choices of its buyer, by a price matrix and by a price list.
//!
//! The conditions of a rule are free form. One that Python may read in more ways than one is
//! left to Python.

use oe_core::{
    Ctx, Module, Money, Outcome, Principal, Reply, State, Stop, ask,
    json::truthy,
    stored::{Id, Record, Stored},
    text::{day, py_strip},
};
use rust_decimal::Decimal;
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;
use time::{Date, OffsetDateTime};

use crate::{
    READ, allowed,
    boards::cents,
    fetch, of,
    pricing::{MATRIX, RULES},
    record,
    records::*,
    registers::{ACTIVE_OPTIONS, GROUPS, HOUSE_TYPE, PLOT, VARIANT, all},
    screens::InOrder,
    text, under, wanted,
};

const UNSURE: Stop = Stop::Forward("a condition Python reads its own way");

const BUYERS: &str = "SELECT id FROM oe_property_dev_buyer WHERE plot_id = $1 LIMIT 2";
const SELECTION: &str = all!(
    buyer_selection_response,
    "oe_property_dev_buyer_selection",
    "WHERE t.buyer_id = $1 ORDER BY t.created_at DESC LIMIT 1"
);
const ITEMS: &str = concat!(
    "SELECT t.id, t.selection_id, t.option_id, t.quantity, t.unit_price_snapshot, t.total_price, t.currency, \
     t.included_in_production, t.metadata::text AS metadata, ",
    oe_core::moment!("t.created_at"),
    " AS created_at, ",
    oe_core::moment!("t.updated_at"),
    " AS updated_at FROM oe_property_dev_buyer_selection_item t WHERE t.selection_id = $1 ORDER BY t.created_at, t.id"
);
/// The list, when the plot `$2` is of the same development, with the price it sets for the plot.
const LISTED: &str = "SELECT l.currency AS list_currency, p.currency AS plot_currency, \
     COALESCE(e.base_price, p.price_base) AS base FROM oe_property_dev_price_list l \
     JOIN oe_property_dev_plot p ON p.id = $2 AND p.development_id = l.development_id \
     LEFT JOIN oe_property_dev_price_list_entry e ON e.price_list_id = l.id AND e.plot_id = p.id WHERE l.id = $1";
const CUSTOMER: &str = "SELECT b.metadata::text AS metadata, (SELECT count(*) FROM oe_property_dev_reservation r \
     WHERE r.buyer_id = b.id AND r.status IN ('active', 'converted')) AS reservations \
     FROM oe_property_dev_buyer b WHERE b.id = $1";

pub fn declare(module: Module) -> Module {
    module
        .get(
            "plot_configurator",
            "/api/v1/property-dev/plots/{plot_id}/configurator",
            record(READ),
            State::On,
            configurator,
        )
        .get(
            "preview_price_on_plot",
            "/api/v1/property-dev/price-matrices/{matrix_id}/preview-on-plot/{plot_id}",
            record(READ),
            State::On,
            preview,
        )
        .get("quote_price", "/api/v1/property-dev/price-lists/{price_list_id}/quote/", record(READ), State::On, quote)
}

/// A product Python and this side both write out in full, without rounding.
fn times(a: Decimal, b: Decimal) -> Result<Decimal, Stop> {
    let digits = |number: Decimal| number.mantissa().unsigned_abs().checked_ilog10().unwrap_or(0) + 1;
    if digits(a) + digits(b) > 28 || a.scale() + b.scale() > 28 {
        return Err(Stop::Forward("a product with too many digits"));
    }
    if a.is_zero() || b.is_zero() {
        // Python keeps the decimals of a product that is zero.
        return Ok(Decimal::new(0, a.scale() + b.scale()));
    }
    a.checked_mul(b).ok_or(Stop::Forward("a product that is too large"))
}

#[derive(Serialize, FromRow)]
pub(crate) struct Item {
    pub(crate) id: Id,
    pub(crate) selection_id: Id,
    pub(crate) option_id: Id,
    pub(crate) quantity: i32,
    pub(crate) unit_price_snapshot: Money,
    pub(crate) total_price: Money,
    pub(crate) currency: String,
    pub(crate) included_in_production: bool,
    pub(crate) metadata: Stored<Record>,
    pub(crate) created_at: String,
    pub(crate) updated_at: String,
}

#[derive(Serialize)]
struct Pricing<'a> {
    plot_id: &'a str,
    base_price: Money,
    variant_modifier_value: Money,
    selections_total: Money,
    final_price: Money,
    currency: &'a str,
}

#[derive(Serialize)]
struct Configurator<'a> {
    plot: &'a PlotResponse,
    house_type: Option<HouseTypeResponse>,
    variant: Option<HouseTypeVariantResponse>,
    option_groups: Vec<BuyerOptionGroupResponse>,
    options_by_group: InOrder<Vec<BuyerOptionResponse>>,
    current_selection: Option<BuyerSelectionResponse>,
    current_items: Vec<Item>,
    pricing: Pricing<'a>,
}

/// The share of a price, with the decimals Python's division leaves.
fn share(price: Decimal, percent: Decimal) -> Result<Decimal, Stop> {
    if price.is_zero() && percent < Decimal::ZERO || percent.is_zero() && price < Decimal::ZERO {
        return Err(Stop::Forward("a zero below zero"));
    }
    let product = times(price, percent)?;
    let least = product.scale();
    let mut value = times(product, Decimal::new(1, 2))?.normalize();
    if value.scale() < least {
        value.rescale(least);
    }
    Ok(value)
}

async fn configurator(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("plot_id")?;
    allowed(&ctx, &user, of::PLOT, id).await?;
    let plot: PlotResponse = fetch(&ctx, PLOT, id).await?;
    let house_type: Option<HouseTypeResponse> = match &plot.house_type_id {
        Some(id) => under(&ctx, HOUSE_TYPE, &id.0).await?.pop(),
        None => None,
    };
    let variant: Option<HouseTypeVariantResponse> = match &plot.house_type_variant_id {
        Some(id) => under(&ctx, VARIANT, &id.0).await?.pop(),
        None => None,
    };
    let option_groups: Vec<BuyerOptionGroupResponse> = under(&ctx, GROUPS, &plot.development_id.0).await?;
    let mut options_by_group = Vec::with_capacity(option_groups.len());
    for group in &option_groups {
        options_by_group.push((group.id.0.clone(), under(&ctx, ACTIVE_OPTIONS, &group.id.0).await?));
    }
    let buyers: Vec<String> = sqlx::query_scalar(BUYERS).bind(id).fetch_all(&ctx.pool).await?;
    let current_selection: Option<BuyerSelectionResponse> = match &buyers[..] {
        [] => None,
        [buyer] => under(&ctx, SELECTION, buyer).await?.pop(),
        _ => return Err(Stop::Forward("a plot with two buyers, which Python trips over")),
    };
    let current_items: Vec<Item> = match &current_selection {
        Some(selection) => under(&ctx, ITEMS, &selection.id.0).await?,
        None => Vec::new(),
    };
    let base = plot.price_base.0;
    let modifier = variant.as_ref().map_or(Ok(Decimal::ZERO), |variant| share(base, variant.modifier_pct.0))?;
    let selected = current_items.iter().fold(Decimal::ZERO, |sum, item| sum + item.total_price.0);
    let mut total = base + modifier + selected;
    total.rescale(base.scale().max(modifier.scale()).max(selected.scale()));
    Reply::json(&Configurator {
        pricing: Pricing {
            plot_id: id,
            base_price: plot.price_base,
            variant_modifier_value: Money(modifier),
            selections_total: Money(selected),
            final_price: Money(total),
            currency: &plot.currency,
        },
        plot: &plot,
        house_type,
        variant,
        option_groups,
        options_by_group: InOrder(options_by_group),
        current_selection,
        current_items,
    })
}

/// A number of a rule as `Decimal(str(value))` reads it, when it is written the plain way.
fn number(value: &Value) -> Result<Decimal, Stop> {
    let written = match value {
        Value::Number(number) => number.to_string(),
        Value::String(text) => text.clone(),
        _ => return Err(UNSURE),
    };
    let digits = written.strip_prefix('-').unwrap_or(&written);
    let (whole, part) = digits.split_once('.').unwrap_or((digits, "0"));
    let plain = |text: &str| !text.is_empty() && text.bytes().all(|byte| byte.is_ascii_digit());
    if written.len() > 20 || !plain(whole) || !plain(part) || digits.len() < written.len() && !truthy_digits(digits) {
        return Err(UNSURE);
    }
    written.parse().map_err(|_| UNSURE)
}

/// Whether it is not a zero, which Python writes with its sign.
fn truthy_digits(digits: &str) -> bool {
    digits.bytes().any(|byte| matches!(byte, b'1'..=b'9'))
}

fn whole(value: &Value) -> Result<i64, Stop> {
    value.as_i64().ok_or(UNSURE)
}

fn words(value: &Value) -> Result<&str, Stop> {
    value.as_str().ok_or(UNSURE)
}

/// What the condition names, unless it is empty.
fn named<'a>(condition: &'a Record, name: &str) -> Result<Option<&'a str>, Stop> {
    condition.get(name).filter(|value| truthy(value)).map(words).transpose()
}

/// Whether a rule of a price matrix holds for the plot.
fn holds(kind: &str, condition: &Record, plot: &PlotResponse, on: &str) -> Result<bool, Stop> {
    // Python trips over a plot without any metadata when a rule asks for it.
    let noted = || Some(&plot.metadata.0).filter(|noted| !noted.is_empty()).ok_or(UNSURE);
    let same = |name: &str, target: &str| match noted()?.get(name) {
        None | Some(Value::Null) => Ok(false),
        Some(value) => Ok(words(value)? == target),
    };
    match kind {
        "floor" => {
            let Some(level) = plot.level_in_block.map(i64::from) else { return Ok(false) };
            let bound = |name: &str| condition.get(name).filter(|value| !value.is_null()).map(whole).transpose();
            Ok(bound("min")?.is_none_or(|least| level >= least) && bound("max")?.is_none_or(|most| level <= most))
        }
        "view" => named(condition, "value")?.map_or(Ok(false), |target| same("view", target)),
        "orientation" => {
            Ok(named(condition, "value")?.is_some_and(|target| plot.orientation.as_deref() == Some(target)))
        }
        "corner" => {
            let noted = noted()?;
            let corner = ["is_corner", "corner"].iter().any(|name| noted.get(*name).is_some_and(truthy));
            Ok(corner == condition.get("value").is_none_or(truthy))
        }
        "launch_discount" => Ok(named(condition, "before")?.is_some_and(|before| on < before)),
        "phase_escalator" => named(condition, "phase_code")?.map_or(Ok(false), |code| same("phase_code", code)),
        _ => Ok(false),
    }
}

#[derive(Serialize)]
struct Applied<'a> {
    factor_type: &'a str,
    condition: &'a Record,
    multiplier: Money,
}

#[derive(Serialize)]
struct Preview<'a> {
    plot_id: &'a str,
    matrix_id: &'a str,
    currency: &'a str,
    base_price_per_m2: Money,
    area_m2: Money,
    base_price: Money,
    applied_rules: Vec<Applied<'a>>,
    combined_multiplier: Money,
    final_price: Money,
}

/// The rules of the matrix that hold for the plot, and what they come to.
fn applied<'a>(
    rules: &'a [Value],
    nothing: &'a Record,
    plot: &PlotResponse,
    on: &str,
) -> Result<(Vec<Applied<'a>>, Decimal), Stop> {
    let (mut found, mut combined) = (Vec::new(), Decimal::ONE);
    for rule in rules.iter().filter_map(Value::as_object) {
        let factor_type = match rule.get("factor_type") {
            None | Some(Value::Null) => continue,
            Some(kind) => words(kind)?,
        };
        let condition = match rule.get("condition").filter(|condition| truthy(condition)) {
            None => nothing,
            Some(condition) => condition.as_object().ok_or(UNSURE)?,
        };
        let multiplier = rule.get("multiplier").filter(|value| truthy(value)).map_or(Ok(Decimal::ONE), number)?;
        if holds(factor_type, condition, plot, on)? {
            combined = times(combined, multiplier)?;
            found.push(Applied { factor_type, condition, multiplier: Money(multiplier) });
        }
    }
    Ok((found, combined))
}

async fn preview(ctx: Ctx, user: Principal) -> Outcome {
    let (matrix_id, plot_id) = (ctx.id("matrix_id")?, ctx.id("plot_id")?);
    let today = OffsetDateTime::now_utc().date().to_string();
    let on = ctx.query("on_date").unwrap_or(&today);
    // Python looks at the form alone, so there may be no such day.
    let form = |(at, byte): (usize, u8)| if at == 4 || at == 7 { byte == b'-' } else { byte.is_ascii_digit() };
    if on.len() != 10 || !on.bytes().enumerate().all(form) {
        return Err(Stop::Forward("a day Python refuses"));
    }
    allowed(&ctx, &user, of::PRICE_MATRIX, matrix_id).await?;
    allowed(&ctx, &user, of::PLOT, plot_id).await?;
    let matrix: PriceMatrixResponse = fetch(&ctx, MATRIX, matrix_id).await?;
    let plot: PlotResponse = fetch(&ctx, PLOT, plot_id).await?;
    let or_zero = |amount: Money| if amount.0.is_zero() { Money(Decimal::ZERO) } else { amount };
    let base = cents(times(plot.area_m2.0, matrix.base_price_per_m2.0)?);
    let nothing = Record::new();
    let (applied_rules, combined) = applied(&matrix.rules.0, &nothing, &plot, on)?;
    Reply::json(&Preview {
        plot_id,
        matrix_id,
        currency: &matrix.currency,
        base_price_per_m2: matrix.base_price_per_m2,
        area_m2: or_zero(plot.area_m2),
        base_price: Money(base),
        applied_rules,
        combined_multiplier: Money(combined).round(4),
        final_price: Money(times(base, combined)?).round(2),
    })
}

#[derive(FromRow)]
struct Listed {
    list_currency: String,
    plot_currency: String,
    base: Decimal,
}

#[derive(FromRow)]
struct Customer {
    metadata: Stored<Record>,
    reservations: i64,
}

/// What a rule of a price list is held against.
struct Offer<'a> {
    plot: &'a PlotResponse,
    customer: Option<Customer>,
    promo_code: Option<&'a str>,
    on: Date,
}

/// Python's `strip().lower()`.
fn folded(text: &str) -> String {
    py_strip(text).to_lowercase()
}

impl Offer<'_> {
    fn noted(&self, name: &str) -> Option<&Value> {
        self.plot.metadata.0.get(name).filter(|value| !value.is_null())
    }

    fn open(&self, rule: &PricingRuleResponse) -> Result<bool, Stop> {
        let starts = since(Some(&rule.effective_from))?;
        let ends = since(rule.effective_to.as_deref())?;
        Ok(starts.is_none_or(|starts| self.on >= starts)
            && ends.is_none_or(|ends| self.on <= ends)
            && rule.max_uses.is_none_or(|most| rule.times_used < most))
    }

    /// Whether a rule of the price list holds for the plot and its buyer.
    fn meets(&self, rule: &PricingRuleResponse) -> Result<bool, Stop> {
        if !self.open(rule)? {
            return Ok(false);
        }
        let condition = &rule.condition_json.0;
        let threshold = |name: &str, usual: i64| condition.get(name).map_or(Ok(usual), whole);
        match folded(&rule.rule_type).as_str() {
            "early_bird" => Ok(since(named(condition, "before")?)?.is_some_and(|before| self.on < before)),
            "view_premium" => {
                let Some(values) = condition.get("values").filter(|values| truthy(values)) else { return Ok(false) };
                let values = values.as_array().ok_or(UNSURE)?.iter().map(words).collect::<Result<Vec<_>, _>>()?;
                let (own, name) = match condition.get("plot_attribute").map_or(Ok("view"), words)? {
                    "view" | "view_type" => (self.plot.view_type.as_deref(), "view_type"),
                    "orientation" => (self.plot.orientation.as_deref(), "orientation"),
                    _ => return Err(UNSURE),
                };
                let own = own.map_or_else(|| self.noted(name).map(words).transpose(), |own| Ok(Some(own)))?;
                Ok(own.map(folded).is_some_and(|own| values.iter().any(|value| folded(value) == own)))
            }
            "floor_premium" => {
                let noted = || self.noted("level_in_block").or_else(|| self.noted("floor")).map(whole).transpose();
                let floor = self.plot.level_in_block.map_or_else(noted, |floor| Ok(Some(i64::from(floor))))?;
                let Some(floor) = floor else { return Ok(false) };
                match (condition.get("floor"), condition.get("min_floor")) {
                    (Some(only), _) => Ok(floor == whole(only)?),
                    (None, Some(least)) => Ok(floor >= whole(least)?),
                    (None, None) => Ok(false),
                }
            }
            "corner_premium" => {
                if condition.get("plot_attribute").map_or(Ok("is_corner"), words)? != "is_corner" {
                    return Err(UNSURE);
                }
                let corner = match self.noted("is_corner") {
                    None => return Ok(false),
                    Some(Value::String(text)) => matches!(folded(text).as_str(), "1" | "true" | "yes" | "y"),
                    Some(value) => truthy(value),
                };
                Ok(corner == condition.get("value").is_none_or(truthy))
            }
            "size_premium" => {
                let bound = |name: &str| condition.get(name).map(number).transpose();
                let (least, most) = (bound("min_area_m2")?, bound("max_area_m2")?);
                let area = self.plot.area_m2.0;
                Ok((least.is_some() || most.is_some())
                    && least.is_none_or(|least| area >= least)
                    && most.is_none_or(|most| area <= most))
            }
            "promo_code" => {
                let Some(given) = self.promo_code.filter(|given| !given.is_empty()) else { return Ok(false) };
                let code = folded(condition.get("code").map_or(Ok(""), words)?);
                Ok(!code.is_empty() && code == folded(given))
            }
            "friends_family" => {
                let Some(customer) = &self.customer else { return Ok(false) };
                let Some(Value::Array(tags)) = customer.metadata.0.get("tags") else { return Ok(false) };
                let wanted = folded(condition.get("buyer_tag").map_or(Ok("ff"), words)?);
                let tags = tags.iter().filter(|tag| truthy(tag)).map(words).collect::<Result<Vec<_>, _>>()?;
                Ok(tags.into_iter().any(|tag| folded(tag) == wanted))
            }
            "loyalty" => {
                let reservations = self.customer.as_ref().map_or(0, |customer| customer.reservations);
                Ok(reservations >= threshold("prior_purchases_min", 1)?)
            }
            "bulk_buy" => Ok(threshold("min_plots", 2)? <= 1),
            _ => Ok(false),
        }
    }
}

/// The day a text starts with, or none for an empty one.
fn since(text: Option<&str>) -> Result<Option<Date>, Stop> {
    let Some(text) = text.filter(|text| !text.is_empty()) else { return Ok(None) };
    let start: String = text.chars().take(10).collect();
    day(&start).map(Some).ok_or(Stop::Forward("a day Python may read differently"))
}

#[derive(Serialize)]
struct Line<'a> {
    rule_id: Option<&'a str>,
    rule_name: &'a str,
    rule_type: &'a str,
    pct: Option<Money>,
    fixed: Option<Money>,
    amount: Money,
}

#[derive(Serialize)]
struct Quote<'a> {
    plot_id: &'a str,
    base_price: Money,
    lines: Vec<Line<'a>>,
    total: Money,
    currency: &'a str,
    computed_at: String,
    price_list_id: &'a str,
}

/// The price before the rules, a line for each that holds, and the price after them.
fn waterfall<'a>(
    offer: &Offer<'_>,
    rules: &'a [PricingRuleResponse],
    base: Money,
) -> Result<(Vec<Line<'a>>, Money), Stop> {
    let first =
        Line { rule_id: None, rule_name: "Base price", rule_type: "base", pct: None, fixed: None, amount: base };
    let (mut lines, mut total) = (vec![first], base);
    for rule in rules {
        if !offer.meets(rule)? {
            continue;
        }
        let pct = Some(rule.adjustment_pct).filter(|pct| !pct.0.is_zero());
        let mut change = Decimal::ZERO;
        if let Some(pct) = pct {
            change += times(total.0, times(pct.0, Decimal::new(1, 2))?)?;
        }
        if let Some(fixed) = rule.adjustment_fixed {
            change += fixed.0;
        }
        let amount = Money(change).round(2);
        total = Money(total.0 + amount.0).round(2);
        let name = if rule.name.is_empty() { &rule.rule_type } else { &rule.name };
        lines.push(Line {
            rule_id: Some(&rule.id.0),
            rule_name: name.trim(),
            rule_type: rule.rule_type.trim(),
            pct,
            fixed: rule.adjustment_fixed,
            amount,
        });
    }
    Ok((lines, total))
}

/// The time as an answer of Python carries it.
fn moment(now: OffsetDateTime) -> String {
    let (day, clock) = (now.date(), now.time());
    let decimals = if clock.microsecond() == 0 { String::new() } else { format!(".{:06}", clock.microsecond()) };
    format!("{day}T{:02}:{:02}:{:02}{decimals}Z", clock.hour(), clock.minute(), clock.second())
}

async fn quote(ctx: Ctx, user: Principal) -> Outcome {
    let list = ctx.id("price_list_id")?;
    let plot_id = wanted(&ctx, "plot_id")?;
    let promo_code = text(&ctx, "promo_code")?;
    if promo_code.is_some_and(|code| code.chars().count() > 80) {
        return Err(Stop::Forward("a code that is too long"));
    }
    let buyer = ask::id(&ctx, "buyer_id")?;
    let on = ask::day(&ctx, "quote_date")?.unwrap_or_else(|| OffsetDateTime::now_utc().date());
    allowed(&ctx, &user, of::PRICE_LIST, list).await?;
    allowed(&ctx, &user, of::PLOT, plot_id).await?;
    let customer = match buyer {
        None => None,
        Some(buyer) => {
            allowed(&ctx, &user, of::BUYER, buyer).await?;
            Some(fetch::<Customer>(&ctx, CUSTOMER, buyer).await?)
        }
    };
    let listed: Option<Listed> = sqlx::query_as(LISTED).bind(list).bind(plot_id).fetch_optional(&ctx.pool).await?;
    let listed = listed.ok_or(Stop::Forward("a plot of another development, which Python refuses"))?;
    let plot: PlotResponse = fetch(&ctx, PLOT, plot_id).await?;
    let mut rules: Vec<PricingRuleResponse> = under(&ctx, RULES, list).await?;
    rules.retain(|rule| rule.active);
    let order = |rule: &PricingRuleResponse| if rule.priority == 0 { 100 } else { rule.priority };
    rules.sort_by(|a, b| order(a).cmp(&order(b)).then_with(|| a.name.cmp(&b.name)));

    let base_price = Money(listed.base).round(2);
    let offer = Offer { plot: &plot, customer, promo_code, on };
    let (lines, total) = waterfall(&offer, &rules, base_price)?;
    let currency = if listed.list_currency.is_empty() { &listed.plot_currency } else { &listed.list_currency };
    Reply::json(&Quote {
        plot_id,
        base_price,
        lines,
        total,
        currency: currency.trim(),
        computed_at: moment(OffsetDateTime::now_utc()),
        price_list_id: list,
    })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn numbers_as_python_reads_them() {
        let of = |value: Value| number(&value).ok().map(|number| number.to_string());
        assert_eq!(of(json!("1.050")).as_deref(), Some("1.050"));
        assert_eq!(of(json!(1.05)).as_deref(), Some("1.05"));
        assert_eq!(of(json!(-3)).as_deref(), Some("-3"));
        for odd in [json!(" 1"), json!("1e3"), json!("-0"), json!(true), json!(".5"), json!("")] {
            assert_eq!(of(odd), None);
        }
    }

    #[test]
    fn a_share_keeps_the_decimals_of_the_product() {
        let of = |price, percent| share(Decimal::new(price, 2), Decimal::new(percent, 2)).ok().unwrap().to_string();
        assert_eq!(of(10_000_000, -250), "-2500.0000");
        assert_eq!(of(12_345_675, 333), "4111.109775");
        assert_eq!(of(0, 500), "0.0000");
    }

    #[test]
    fn a_long_product_is_left_to_python() {
        let long = Decimal::new(i64::MAX, 2);
        assert!(times(long, long).is_err());
        assert!(times(long, Decimal::new(105, 2)).is_ok());
    }
}
