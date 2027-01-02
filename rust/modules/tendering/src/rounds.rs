//! Negotiated offers of bidders, round by round, and the sum each would make.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Outcome, Principal, Reply, Stop, Written, ask,
    bill::{amount_of, minor_units},
    body::{self, Fields, Input},
    moment, new_id,
    num::{Num, Plain},
};
use serde::Serialize;
use serde_json::Value;

use crate::{
    bill_reads::unsealed,
    packages::opened,
    write::{done, held, refused, sealed_gate},
};

const LUMP_SUM: &str = "lump_sum";
const OPEN: [&str; 4] = ["draft", "issued", "collecting", "evaluating"];

#[derive(sqlx::FromRow)]
struct Stored {
    id: String,
    package_id: String,
    bid_id: String,
    round_no: i32,
    pricing_mode: String,
    lines_total: String,
    lump_sum: Option<String>,
    discount_percent: String,
    note: String,
    is_final: bool,
    approved_by: Option<String>,
    approved_at: Option<String>,
    created_at: Option<String>,
    total_amount: String,
    currency: String,
    line_items: String,
}

macro_rules! select_rounds {
    ($filter:literal) => {
        concat!(
            "SELECT r.id, r.package_id, r.bid_id, r.round_no, r.pricing_mode, r.lines_total::text AS lines_total, \
             r.lump_sum::text AS lump_sum, r.discount_percent::text AS discount_percent, r.note, r.is_final, \
             r.approved_by, ",
            moment!("r.approved_at"),
            " AS approved_at, ",
            moment!("r.created_at"),
            " AS created_at, b.total_amount, b.currency, b.line_items::text AS line_items \
             FROM oe_tendering_negotiation_round r JOIN oe_tendering_bid b ON b.id = r.bid_id ",
            $filter
        )
    };
}

#[derive(Serialize)]
struct Round {
    id: String,
    package_id: String,
    bid_id: String,
    round_no: i32,
    pricing_mode: String,
    lines_total: String,
    lump_sum: Option<String>,
    discount_percent: String,
    offer_total: String,
    contract_sum: String,
    note: String,
    is_final: bool,
    approved_by: Option<String>,
    approved_at: Option<String>,
    created_at: Option<String>,
}

fn number(text: &str) -> Result<Num, Stop> {
    Ok(Num::read(text)?.unwrap_or(Num::ZERO))
}

/// The priced lines of a bid added up, quantity by unit rate.
pub(crate) fn lines_total(line_items: &str) -> Result<Num, Stop> {
    let items = match serde_json::from_str::<Value>(line_items) {
        Ok(Value::Array(items)) => items,
        Ok(Value::Null) => Vec::new(),
        _ => return Err(Stop::Forward("priced lines of another shape")),
    };
    items.iter().filter_map(Value::as_object).try_fold(Num::ZERO, |total, line| {
        total.plus(amount_of(line.get("quantity"))?.times(amount_of(line.get("unit_rate"))?)?)
    })
}

/// The decimals a sum of this currency is rounded to.
pub(crate) fn places(currency: &str) -> u32 {
    let code = currency.trim().to_uppercase();
    if code.is_empty() { 2 } else { minor_units(&code) }
}

/// `compute_award` of a round on its own: what is offered and what it comes to after the discount.
fn figures(row: &Stored) -> Result<(Num, Num), Stop> {
    let lines = lines_total(&row.line_items)?;
    let named = row.lump_sum.as_deref().filter(|_| row.pricing_mode == LUMP_SUM);
    let lump = match named {
        Some(named) => Some(number(named)?),
        None if row.pricing_mode == LUMP_SUM || lines.is_zero() => Some(number(&row.total_amount)?),
        None => None,
    };
    let places = places(&row.currency);
    let offer = lump.unwrap_or(lines).round(places)?;
    let kept = Num::HUNDRED.minus(number(&row.discount_percent)?)?;
    let contract = offer.times(kept)?.over(Num::HUNDRED)?.round(places)?;
    Ok((offer, contract))
}

fn shown(row: Stored) -> Result<Round, Stop> {
    let (offer, contract) = figures(&row)?;
    Ok(Round {
        id: row.id,
        package_id: row.package_id,
        bid_id: row.bid_id,
        round_no: row.round_no,
        pricing_mode: row.pricing_mode,
        lines_total: row.lines_total,
        lump_sum: row.lump_sum,
        discount_percent: row.discount_percent,
        offer_total: offer.to_string(),
        contract_sum: contract.to_string(),
        note: row.note,
        is_final: row.is_final,
        approved_by: row.approved_by,
        approved_at: row.approved_at,
        created_at: row.created_at,
    })
}

#[derive(Serialize)]
struct Rounds {
    items: Vec<Round>,
    total: usize,
    offset: usize,
    limit: usize,
}

pub(crate) async fn list(ctx: Ctx, user: Principal) -> Outcome {
    opened(&ctx, &user).await?;
    unsealed(&ctx).await?;
    let rows: Vec<Stored> =
        sqlx::query_as(select_rounds!("WHERE r.package_id = $1 ORDER BY r.bid_id COLLATE \"C\", r.round_no"))
            .bind(ctx.id("package_id")?)
            .fetch_all(&ctx.pool)
            .await?;
    let items = rows.into_iter().map(shown).collect::<Result<Vec<_>, _>>()?;
    let total = items.len();
    Reply::json(&Rounds { items, total, offset: 0, limit: total.max(1) })
}

// ── A new round ──

pub(crate) struct NewRound {
    mode: String,
    lump_sum: Option<Num>,
    discount: Num,
    note: String,
}

impl Input for NewRound {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let money = body::decimal(18, 2);
        let percent = body::decimal(7, 4);
        let lump_sum = fields.get("lump_sum", money)?.optional();
        let discount = fields.get("discount_percent", percent)?.or(Num::ZERO)?;
        let hundred = discount.compare(Num::HUNDRED)? != std::cmp::Ordering::Greater;
        if discount.is_negative() || !hundred || lump_sum.is_some_and(Num::is_negative) {
            return Err(Stop::Forward("an offer Python refuses"));
        }
        let modes = ["unit_price", LUMP_SUM];
        Ok(Self {
            mode: fields.get("pricing_mode", body::one_of(&modes))?.or("unit_price".to_owned())?,
            lump_sum,
            discount,
            note: fields.get("note", body::stripped(0, 5000))?.or(String::new())?,
        })
    }
}

/// The package of a write on its rounds: open, and not under a seal Python has to note.
async fn negotiable(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<String, Stop> {
    let package = held(ctx, user, change, ctx.id("package_id")?).await?;
    sealed_gate(change.db(), &package.id).await?;
    if !OPEN.contains(&package.status.as_str()) {
        return Err(Stop::Forward("a decided package, which Python words"));
    }
    Ok(package.id)
}

pub(crate) async fn add(ctx: Ctx, user: Principal, new: NewRound, mut change: Change) -> Result<Written, Stop> {
    let bid = ctx.id("bid_id")?;
    let package = negotiable(&ctx, &user, &mut change).await?;
    let offer: Option<(String, String, String, String)> = sqlx::query_as(
        "SELECT package_id, total_amount, currency, line_items::text FROM oe_tendering_bid WHERE id = $1",
    )
    .bind(bid)
    .fetch_optional(change.db())
    .await?;
    let Some((_, total_amount, currency, line_items)) = offer.filter(|offer| offer.0 == package) else {
        return Err(Stop::Forward("no such bid of this package"));
    };
    if new.mode == LUMP_SUM && new.lump_sum.is_none() {
        return Err(Stop::Forward("a lump sum without its amount"));
    }
    let round_no: i32 = sqlx::query_scalar(
        "SELECT coalesce(max(round_no), 0) + 1 FROM oe_tendering_negotiation_round WHERE package_id = $1 AND bid_id = $2",
    )
    .bind(&package)
    .bind(bid)
    .fetch_one(change.db())
    .await?;
    let lines = lines_total(&line_items)?.round(places(&currency))?;
    let lump_sum = new.lump_sum.filter(|_| new.mode == LUMP_SUM);
    let id = new_id();
    let created_at: Option<String> = sqlx::query_scalar(concat!(
        "INSERT INTO oe_tendering_negotiation_round (id, created_at, updated_at, package_id, bid_id, round_no, \
         pricing_mode, lines_total, lump_sum, discount_percent, note, is_final, approval_verdict, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric, $7::text::numeric, $8::text::numeric, $9, false, \
         '{}', $10 FROM clock_timestamp() t RETURNING ",
        moment!("created_at")
    ))
    .bind(&id)
    .bind(&package)
    .bind(bid)
    .bind(round_no)
    .bind(&new.mode)
    .bind(Plain(lines).to_string())
    .bind(lump_sum.map(|sum| Plain(sum).to_string()))
    .bind(Plain(new.discount).to_string())
    .bind(&new.note)
    .bind(&user.id)
    .fetch_one(change.db())
    .await?;
    // The reply shows the values as they were set, before the columns pad their decimals.
    let round = shown(Stored {
        id,
        package_id: package,
        bid_id: bid.to_owned(),
        round_no,
        pricing_mode: new.mode,
        lines_total: lines.to_string(),
        lump_sum: lump_sum.map(|sum| sum.to_string()),
        discount_percent: new.discount.to_string(),
        note: new.note,
        is_final: false,
        approved_by: None,
        approved_at: None,
        created_at,
        total_amount,
        currency,
        line_items,
    })?;
    Ok(done(change, Reply::json(&round)?.created()))
}

// ── The final offer ──

pub(crate) async fn mark_final(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let round = ctx.id("round_id")?;
    let finally = ask::flag(&ctx, "final")?.unwrap_or(true);
    let package = negotiable(&ctx, &user, &mut change).await?;
    let of: Option<(String, String)> =
        sqlx::query_as("SELECT package_id, bid_id FROM oe_tendering_negotiation_round WHERE id = $1 FOR UPDATE")
            .bind(round)
            .fetch_optional(change.db())
            .await?;
    let Some((_, bid)) = of.filter(|of| of.0 == package) else {
        return Err(refused(StatusCode::NOT_FOUND, "Negotiation round not found"));
    };
    // The other final offer of the bidder gives up its mark; a row that stays as it was is not touched.
    sqlx::query(
        "UPDATE oe_tendering_negotiation_round SET is_final = false, approved_by = NULL, approved_at = NULL, \
         approval_verdict = '{}', updated_at = clock_timestamp() \
          WHERE package_id = $1 AND bid_id = $2 AND id <> $3 AND is_final",
    )
    .bind(&package)
    .bind(&bid)
    .bind(round)
    .execute(change.db())
    .await?;
    sqlx::query(
        "UPDATE oe_tendering_negotiation_round SET is_final = $2, approved_by = NULL, approved_at = NULL, \
         approval_verdict = '{}', updated_at = clock_timestamp() WHERE id = $1 AND (is_final <> $2 \
         OR approved_by IS NOT NULL OR approved_at IS NOT NULL OR approval_verdict::text <> '{}')",
    )
    .bind(round)
    .bind(finally)
    .execute(change.db())
    .await?;
    let row: Stored = sqlx::query_as(select_rounds!("WHERE r.id = $1")).bind(round).fetch_one(change.db()).await?;
    Ok(done(change, Reply::json(&shown(row)?)?))
}
