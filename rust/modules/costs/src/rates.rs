//! How far a rate can be trusted, and what it becomes in another region.

use oe_core::{Ctx, Money, Outcome, Principal, Reply, Stop, moment, text::py_strip};
use rust_decimal::{Decimal, RoundingStrategy};
use serde::Serialize;

use crate::{
    not_found,
    number::{plain, times},
};

#[derive(sqlx::FromRow)]
pub struct Use {
    pub id: String,
    source: String,
    rate: String,
    price_as_of: Option<String>,
    price_age: Option<i32>,
    frequency: i64,
    last_used: Option<String>,
    age: Option<i64>,
}

/// What a badge is made of, for the cost items its condition names.
macro_rules! uses {
    () => {
        concat!(
            "SELECT i.id, i.source, i.rate, to_char(i.price_as_of, 'YYYY-MM-DD') AS price_as_of, ",
            "CASE WHEN i.price_as_of IS NOT NULL ",
            "THEN greatest(0, (now() AT TIME ZONE 'UTC')::date - i.price_as_of) END AS price_age, u.frequency, ",
            moment!("u.last_used"),
            " AS last_used, ",
            "CASE WHEN u.last_used IS NOT NULL ",
            "THEN greatest(0, floor(extract(epoch FROM now() - u.last_used) / 86400))::bigint END AS age ",
            "FROM oe_costs_item i CROSS JOIN LATERAL (SELECT count(*) AS frequency, max(used_at) AS last_used ",
            "FROM oe_cost_item_usage WHERE cost_item_id = i.id) u "
        )
    };
}

const USE: &str = concat!(uses!(), "WHERE i.id = $3 AND ", oe_core::visible_costs!("i", "$1", "$2"));
pub const USES: &str = concat!(uses!(), "WHERE i.id = ANY($1) AND ", oe_core::visible_costs!("i", "$2", "$3"));

const NEVER_USED: i64 = 999_999;
/// Days after which a price is due for a new look; a first hint comes after three quarters.
const HORIZON: i32 = 365;
const HINT: i32 = 273;

fn use_band(frequency: i64, age: i64) -> &'static str {
    match (frequency, age) {
        (..=0, _) | (_, 1096..) => "red",
        (10.., ..365) => "green",
        _ => "yellow",
    }
}

fn price_band(age: i32) -> &'static str {
    match age {
        HORIZON.. => "red",
        HINT.. => "yellow",
        _ => "green",
    }
}

/// The rate after `age` days at 3 % a year: compounded over full years, in proportion for the rest,
/// rounded half to even to four decimals.
fn escalated(rate: Decimal, age: i32) -> Result<Option<Money>, Stop> {
    const LONG: Stop = Stop::Forward("a price that is too old or too long to escalate exactly");
    if rate <= Decimal::ZERO {
        return Ok(None);
    }
    let days = u32::try_from(age).map_err(|_| LONG)?;
    let (years, rest) = (days / 365, u128::from(days % 365));
    // Whole numbers only: rate * (103/100)^years * (36500 + 3 * rest)/36500, in units of 0.0001.
    let up = 103_u128.checked_pow(years).and_then(|factor| factor.checked_mul(36_500 + 3 * rest));
    let up =
        up.and_then(|factor| factor.checked_mul(rate.mantissa().unsigned_abs())).and_then(|n| n.checked_mul(10_000));
    let down = 100_u128.checked_pow(years).and_then(|n| n.checked_mul(36_500));
    let down = down.and_then(|n| n.checked_mul(10_u128.pow(rate.scale())));
    let (up, down) = up.zip(down).ok_or(LONG)?;
    let (whole, left) = (up / down, up % down);
    let above = match (left * 2).cmp(&down) {
        std::cmp::Ordering::Less => 0,
        std::cmp::Ordering::Equal => whole % 2,
        std::cmp::Ordering::Greater => 1,
    };
    let units = i128::try_from(whole + above).map_err(|_| LONG)?;
    Decimal::try_from_i128_with_scale(units, 4).map(|value| Some(Money(value))).map_err(|_| LONG)
}

#[derive(Serialize)]
pub struct Certainty {
    cost_item_id: String,
    frequency: i64,
    age_days: i64,
    source: String,
    confidence_badge: &'static str,
    last_used_at: Option<String>,
    price_as_of: Option<String>,
    price_age_days: Option<i32>,
    reprice_due: bool,
    price_freshness_band: Option<&'static str>,
    staleness_horizon_days: i32,
    suggested_reprice_value: Option<Money>,
}

pub fn badge(row: Use) -> Result<Certainty, Stop> {
    let age_days = row.age.unwrap_or(NEVER_USED);
    let due = row.price_age.filter(|age| *age >= HORIZON);
    let suggested = match due {
        None => None,
        Some(age) => escalated(plain(&row.rate).ok_or(Stop::Forward("a rate in another spelling"))?, age)?,
    };
    Ok(Certainty {
        cost_item_id: row.id,
        frequency: row.frequency,
        age_days,
        source: if row.source.is_empty() { "manual".to_owned() } else { row.source },
        confidence_badge: use_band(row.frequency, age_days),
        last_used_at: row.last_used,
        price_as_of: row.price_as_of,
        price_age_days: row.price_age,
        reprice_due: due.is_some(),
        price_freshness_band: row.price_age.map(price_band),
        staleness_horizon_days: HORIZON,
        suggested_reprice_value: suggested,
    })
}

pub async fn certainty(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("item_id")?;
    let row: Option<Use> =
        sqlx::query_as(USE).bind(&user.id).bind(user.is_admin()).bind(id).fetch_optional(&ctx.pool).await?;
    let row = row.ok_or_else(|| not_found(format!("CostItem {id} not found")))?;
    Reply::json(&badge(row)?)
}

/// A required text of 2 to 64 characters. Python writes the refusal of any other.
fn key<'a>(ctx: &'a Ctx, name: &str) -> Result<&'a str, Stop> {
    ctx.query(name)
        .filter(|value| (2..=64).contains(&value.chars().count()))
        .ok_or(Stop::Forward("a missing or unusual key"))
}

#[derive(Serialize, sqlx::FromRow)]
struct Index {
    id: String,
    region_code: String,
    category: String,
    subcategory: Option<String>,
    factor: Money,
    source: String,
    #[serde(rename = "effective_date")]
    effective: String,
    #[serde(rename = "created_at")]
    created: String,
    #[serde(rename = "updated_at")]
    updated: String,
}

const INDICES: &str = concat!(
    "SELECT id, region_code, category, subcategory, factor, source, ",
    "to_char(effective_date, 'YYYY-MM-DD') AS effective, ",
    moment!("created_at"),
    " AS created, ",
    moment!("updated_at"),
    " AS updated FROM oe_regional_indices WHERE upper(region_code) = $1 ",
    "ORDER BY category, subcategory NULLS FIRST, effective_date DESC"
);

pub async fn regional_indices(ctx: Ctx, _: Principal) -> Outcome {
    let region = py_strip(key(&ctx, "region")?).to_uppercase();
    let rows: Vec<Index> = match region.as_str() {
        "" => Vec::new(),
        region => sqlx::query_as(INDICES).bind(region).fetch_all(&ctx.pool).await?,
    };
    Reply::json(&rows)
}

/// The row of the finer slice wins, then the latest that is in force.
const FACTOR: &str = "\
    SELECT factor, source, to_char(effective_date, 'YYYY-MM-DD') FROM oe_regional_indices \
     WHERE upper(region_code) = $1 AND lower(category) = $2 \
       AND effective_date <= (now() AT TIME ZONE 'UTC')::date AND (subcategory IS NULL OR subcategory = $3) \
     ORDER BY subcategory IS NULL, effective_date DESC LIMIT 1";

#[derive(Serialize)]
struct Adjusted {
    region: String,
    category: String,
    base_rate: Money,
    factor_applied: Money,
    adjusted_rate: Money,
    source: String,
    effective_date: Option<String>,
}

fn adjust(base: Decimal, factor: Decimal) -> Option<Money> {
    let mut value = times(base, factor)?.round_dp_with_strategy(4, RoundingStrategy::MidpointNearestEven);
    value.rescale(4);
    (value.scale() == 4).then_some(Money(value))
}

pub async fn regional_adjust(ctx: Ctx, _: Principal) -> Outcome {
    let region = py_strip(key(&ctx, "region")?).to_uppercase();
    let category = py_strip(key(&ctx, "category")?).to_lowercase();
    let base = ctx.query("base_rate").and_then(plain).filter(|base| !base.is_sign_negative());
    let base = base.ok_or(Stop::Forward("a missing or unusual rate"))?;
    let finer = ctx.query("subcategory").filter(|name| !name.is_empty());
    if finer.is_some_and(|name| name.chars().count() > 64) {
        return Err(Stop::Forward("a subcategory that is too long"));
    }
    let finer = finer.map(|name| py_strip(name).to_lowercase());
    let row: Option<(Money, String, String)> = if region.is_empty() || category.is_empty() {
        None
    } else {
        sqlx::query_as(FACTOR).bind(&region).bind(&category).bind(finer).fetch_optional(&ctx.pool).await?
    };
    let baseline = || "baseline".to_owned();
    Reply::json(&match row {
        None => Adjusted {
            region,
            category,
            base_rate: Money(base),
            factor_applied: Money(Decimal::ONE),
            adjusted_rate: Money(base),
            source: baseline(),
            effective_date: None,
        },
        Some((factor, source, effective)) => {
            // A factor of zero or less is a mistake in the data and changes nothing.
            let factor = if factor.0 > Decimal::ZERO { factor.0 } else { Decimal::ONE };
            Adjusted {
                region,
                category,
                base_rate: Money(base),
                factor_applied: Money(factor),
                adjusted_rate: adjust(base, factor).ok_or(Stop::Forward("a rate with too many digits"))?,
                source: if source.is_empty() { baseline() } else { source },
                effective_date: Some(effective),
            }
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn number(text: &str) -> Decimal {
        plain(text).unwrap()
    }

    #[test]
    fn bands() {
        let of = |uses, age| use_band(uses, age);
        assert_eq!([of(0, NEVER_USED), of(1, 0), of(10, 364)], ["red", "yellow", "green"]);
        assert_eq!([of(10, 365), of(3, 1095), of(50, 1096)], ["yellow", "yellow", "red"]);
        assert_eq!([0, 272, 273, 364, 365].map(price_band), ["green", "green", "yellow", "yellow", "red"]);
    }

    /// The expected values are those of `escalated_reprice_value` in Python.
    #[test]
    fn escalates_like_python() {
        let of = |rate: &str, age| escalated(number(rate), age).unwrap().map(|value| value.to_string());
        assert_eq!(of("100", 365).unwrap(), "103.0000");
        assert_eq!(of("0.005", 365).unwrap(), "0.0052");
        assert_eq!(of("0.015", 365).unwrap(), "0.0154");
        assert_eq!(of("123.45", 366).unwrap(), "127.1640");
        assert_eq!(of("99.99", 1000).unwrap(), "108.4335");
        assert_eq!(of("1234567.89", 1825).unwrap(), "1431202.5478");
        assert_eq!(of("0.50", 438).unwrap(), "0.5181");
        assert_eq!(of("0.00", 400), None);
        assert!(escalated(number("100"), 90_000).is_err());
    }

    #[test]
    fn adjusts_like_python() {
        let of = |base: &str, factor: &str| adjust(number(base), number(factor)).unwrap().to_string();
        assert_eq!(of("100", "1.2500"), "125.0000");
        assert_eq!(of("0.00005", "1.0000"), "0.0000");
        assert_eq!(of("0.00015", "1.0000"), "0.0002");
        assert_eq!(of("0", "0.9000"), "0.0000");
    }
}
