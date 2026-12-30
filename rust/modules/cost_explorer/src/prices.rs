//! Where the price of a resource sits across the works that use it.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, stored::failed, visible_costs};
use rust_decimal::{Decimal, RoundingStrategy};
use serde::Serialize;
use sqlx::FromRow;

const UNSURE: Stop = Stop::Forward("Python reads this value");

/// `service._REGION_CURRENCY_FALLBACK`.
pub(crate) const CURRENCIES: &[(&str, &str)] = &[
    ("DE_BERLIN", "EUR"),
    ("DE_MUNICH", "EUR"),
    ("AT_VIENNA", "EUR"),
    ("CH_ZURICH", "CHF"),
    ("USA_USD", "USD"),
    ("GB_LONDON", "GBP"),
    ("CA_TORONTO", "CAD"),
    ("AU_SYDNEY", "AUD"),
    ("IN_MUMBAI", "INR"),
    ("NG_LAGOS", "NGN"),
    ("ZA_JOHANNESBURG", "ZAR"),
    ("KE_NAIROBI", "KES"),
    ("GH_ACCRA", "GHS"),
    ("UG_KAMPALA", "UGX"),
    ("TZ_DARESSALAAM", "TZS"),
    ("FR_PARIS", "EUR"),
    ("SN_DAKAR", "XOF"),
    ("CI_ABIDJAN", "XOF"),
    ("CM_DOUALA", "XAF"),
    ("ES_MADRID", "EUR"),
    ("IT_ROME", "EUR"),
    ("PT_LISBON", "EUR"),
    ("BR_SAOPAULO", "BRL"),
    ("AO_LUANDA", "AOA"),
    ("MX_MEXICO", "MXN"),
    ("AR_BUENOSAIRES", "ARS"),
    ("RU_STPETERSBURG", "RUB"),
    ("RU_MOSCOW", "RUB"),
    ("PL_WARSAW", "PLN"),
    ("CZ_PRAGUE", "CZK"),
    ("RO_BUCHAREST", "RON"),
    ("NL_AMSTERDAM", "EUR"),
    ("SV_STOCKHOLM", "SEK"),
    ("ZH_SHANGHAI", "CNY"),
    ("JP_TOKYO", "JPY"),
    ("KR_SEOUL", "KRW"),
    ("TR_ISTANBUL", "TRY"),
    ("AE_DUBAI", "AED"),
    ("MA_CASABLANCA", "MAD"),
    ("EG_CAIRO", "EGP"),
    ("TN_TUNIS", "TND"),
    ("ID_JAKARTA", "IDR"),
    ("MN_ULAANBAATAR", "MNT"),
    ("BG_SOFIA", "BGN"),
    ("HR_ZAGREB", "EUR"),
    ("NZ_AUCKLAND", "NZD"),
    ("TH_BANGKOK", "THB"),
    ("VI_HANOI", "VND"),
    ("ZH_CHINA", "CNY"),
    ("TR_NATIONAL", "TRY"),
    ("BR_NATIONAL", "BRL"),
    ("ES_ANDALUCIA", "EUR"),
    ("IT_TOSCANA", "EUR"),
    ("GR_NATIONAL", "EUR"),
    ("VN_NATIONAL", "VND"),
    ("ID_NATIONAL", "IDR"),
    ("UK_GBP", "GBP"),
    ("ENG_TORONTO", "CAD"),
    ("SP_BARCELONA", "EUR"),
    ("PT_SAOPAULO", "BRL"),
    ("AR_DUBAI", "AED"),
    ("HI_MUMBAI", "INR"),
    ("CS_PRAGUE", "CZK"),
    ("JA_TOKYO", "JPY"),
    ("KO_SEOUL", "KRW"),
    ("MX_MEXICOCITY", "MXN"),
    ("DE_HAMBURG", "EUR"),
    ("BE_BRUSSELS", "EUR"),
    ("IE_DUBLIN", "EUR"),
    ("USA_NEWYORK", "USD"),
    ("SA_RIYADH", "SAR"),
];

/// A stored price as `Decimal(value)` reads it: nothing for an empty one, and left to Python in
/// any spelling it would write back another way.
pub(crate) fn price(text: &str) -> Result<Decimal, Stop> {
    if text.is_empty() {
        return Ok(Decimal::ZERO);
    }
    let digits = text.strip_prefix('-').unwrap_or(text);
    let (whole, fraction) = digits.split_once('.').map_or((digits, None), |(w, f)| (w, Some(f)));
    let all_digits = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
    // Sixteen digits are far below both `MAX_ABS_PRICE` and what the sum can hold.
    let plain = all_digits(whole)
        && (whole == "0" || !whole.starts_with('0'))
        && fraction.is_none_or(|f| all_digits(f) && f.len() <= 6)
        && digits.len() <= 16;
    if !plain {
        return Err(UNSURE);
    }
    Decimal::from_str_exact(text).map_err(|_| UNSURE)
}

/// `_percentile` at `quarters` quarters of the way.
fn percentile(sorted: &[Decimal], quarters: usize) -> Result<Decimal, Stop> {
    let [only] = sorted else {
        let position = quarters * (sorted.len() - 1);
        let low = sorted[position / 4];
        let high = sorted[(position / 4 + 1).min(sorted.len() - 1)];
        // `str()` of the fraction: "0.0", "0.25", "0.5" or "0.75".
        let fraction = [Decimal::new(0, 1), Decimal::new(25, 2), Decimal::new(5, 1), Decimal::new(75, 2)][position % 4];
        let spread = low.scale().max(high.scale());
        let step = (high - low).checked_mul(fraction).ok_or(UNSURE)?;
        let mut value = low + step;
        value.rescale(low.scale().max(spread + fraction.scale()));
        return Ok(value);
    };
    Ok(*only)
}

#[derive(Serialize)]
struct Stats {
    count: usize,
    min: String,
    p25: String,
    median: String,
    p75: String,
    max: String,
    mean: String,
    currency: &'static str,
}

fn stats(prices: &[String], currency: &'static str) -> Result<Stats, Stop> {
    let mut values = Vec::with_capacity(prices.len());
    for text in prices {
        let value = price(text)?;
        if value > Decimal::ZERO {
            values.push(value);
        }
    }
    // Equal numbers keep their order, and their spelling with it.
    values.sort();
    let zero = || "0".to_owned();
    let (Some(min), Some(max)) = (values.first(), values.last()) else {
        return Ok(Stats {
            count: 0,
            min: zero(),
            p25: zero(),
            median: zero(),
            p75: zero(),
            max: zero(),
            mean: zero(),
            currency,
        });
    };
    let mut sum = Decimal::ZERO;
    for value in &values {
        sum = sum.checked_add(*value).ok_or(UNSURE)?;
    }
    let mut mean = sum
        .checked_div(Decimal::from(values.len()))
        .ok_or(UNSURE)?
        .round_dp_with_strategy(2, RoundingStrategy::MidpointAwayFromZero);
    mean.rescale(2);
    Ok(Stats {
        count: values.len(),
        min: min.to_string(),
        p25: percentile(&values, 1)?.to_string(),
        median: percentile(&values, 2)?.to_string(),
        p75: percentile(&values, 3)?.to_string(),
        max: max.to_string(),
        mean: mean.to_string(),
        currency,
    })
}

#[derive(FromRow, Default)]
struct Resource {
    name: String,
    resource_type: String,
    unit: String,
}

#[derive(Serialize, FromRow)]
struct PerRegion {
    region: Option<String>,
    unit: String,
    base_price: String,
    min_price: String,
    max_price: String,
    currency: String,
}

#[derive(Serialize, FromRow)]
struct Work {
    cost_item_id: String,
    code: String,
    description: String,
    region: Option<String>,
    quantity: String,
    unit_rate: String,
}

/// The edges of `$1` whose work the caller may read: `$2` the caller, `$3` an administrator.
macro_rules! edges {
    () => {
        concat!(
            " FROM oe_cost_item_resource e JOIN oe_costs_item i ON i.id = e.cost_item_id AND ",
            visible_costs!("i", "$2", "$3"),
            " WHERE e.resource_code = $1 AND i.is_active "
        )
    };
}

pub async fn price_intelligence(ctx: Ctx, user: Principal) -> Outcome {
    let code = ctx.word("resource_code")?;
    let region = ctx.query("region");
    let admin = user.is_admin();

    let resource = "SELECT c.name, c.resource_type, c.unit FROM oe_catalog_resource c \
                    WHERE c.resource_code = $1 AND ($2::text IS NULL OR c.region = $2) LIMIT 1";
    let mut found: Option<Resource> =
        sqlx::query_as(resource).bind(code).bind(region).fetch_optional(&ctx.pool).await.map_err(failed)?;
    if found.is_none() && region.is_some() {
        found =
            sqlx::query_as(resource).bind(code).bind(None::<&str>).fetch_optional(&ctx.pool).await.map_err(failed)?;
    }
    let found = found.unwrap_or_default();

    let dominant: Option<String> = match region {
        Some(asked) => Some(asked.to_owned()),
        None => sqlx::query_scalar(concat!(
            "SELECT e.region",
            edges!(),
            "AND e.region IS NOT NULL GROUP BY e.region ORDER BY count(*) DESC LIMIT 1"
        ))
        .bind(code)
        .bind(&user.id)
        .bind(admin)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?,
    };
    let rates: Vec<String> = sqlx::query_scalar(concat!(
        "SELECT e.unit_rate",
        edges!(),
        "AND ($4::text IS NULL OR e.region = $4) ORDER BY e.cost_item_id LIMIT 5000"
    ))
    .bind(code)
    .bind(&user.id)
    .bind(admin)
    .bind(dominant.as_deref())
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let currency = dominant.as_deref().map_or("", |name| {
        let name = oe_core::text::py_strip(name).to_uppercase();
        CURRENCIES.iter().find(|(key, _)| *key == name).map_or("", |&(_, currency)| currency)
    });
    let usage: i64 = sqlx::query_scalar(concat!(
        "SELECT count(DISTINCT e.cost_item_id)",
        edges!(),
        "AND ($4::text IS NULL OR e.region = $4)"
    ))
    .bind(code)
    .bind(&user.id)
    .bind(admin)
    .bind(region)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    let by_region: Vec<PerRegion> = sqlx::query_as(
        "SELECT c.region, c.unit, c.base_price, c.min_price, c.max_price, c.currency \
         FROM oe_catalog_resource c WHERE c.resource_code = $1 LIMIT 50",
    )
    .bind(code)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let top: Vec<Work> = sqlx::query_as(concat!(
        "SELECT e.cost_item_id::text AS cost_item_id, e.rate_code AS code, i.description, e.region, ",
        "e.quantity, e.unit_rate",
        edges!(),
        "AND ($4::text IS NULL OR e.region = $4) LIMIT 20"
    ))
    .bind(code)
    .bind(&user.id)
    .bind(admin)
    .bind(region)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;

    #[derive(Serialize)]
    struct Answer<'a> {
        resource_code: &'a str,
        resource_name: String,
        resource_type: String,
        unit: String,
        stats: Stats,
        stats_region: Option<String>,
        usage_count: i64,
        by_region: Vec<PerRegion>,
        top_works: Vec<Work>,
    }
    Reply::json(&Answer {
        resource_code: code,
        resource_name: found.name,
        resource_type: found.resource_type,
        unit: found.unit,
        stats: stats(&rates, currency)?,
        stats_region: dominant,
        usage_count: usage,
        by_region,
        top_works: top,
    })
}
