//! The award terms of a package and the award they make: contract sum, lines and the rules on
//! negotiated offers. Firms of the subcontractor directory are judged by Python.

use std::cmp::Ordering;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Field, Outcome, Principal, Refusal, Reply, Stop, Written,
    bill::amount_of,
    body::{self, Fields, Input},
    new_id,
    num::Num,
    text::{is_id, py_strip},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{
    addenda::records,
    bill_reads::unsealed,
    packages::{object, opened},
    rounds::{lines_total, places},
    write::{done, held, refused, sealed_gate},
};

const LUMP_SUM: &str = "lump_sum";
const UNIT_PRICE: &str = "unit_price";
const OPEN: [&str; 4] = ["draft", "issued", "collecting", "evaluating"];
const AWARDABLE: [&str; 2] = ["collecting", "evaluating"];

/// The terms as agreed, numbers as the text Python writes them.
#[derive(Serialize, FromRow)]
struct Terms {
    bid_id: String,
    round_id: Option<String>,
    discount_percent: String,
    lump_sum: Option<String>,
    retention_percent: Option<String>,
    retention_cap_percent: Option<String>,
    payment_discount_percent: Option<String>,
    payment_discount_days: Option<i32>,
    note: String,
}

#[derive(FromRow)]
struct Package {
    id: String,
    project_id: String,
    status: String,
    metadata: String,
}

#[derive(FromRow)]
struct Bid {
    id: String,
    company_name: String,
    currency: String,
    total_amount: String,
    contact_id: Option<String>,
    contact_email: Option<String>,
    line_items: String,
    metadata: String,
}

#[derive(FromRow)]
struct Negotiated {
    id: String,
    round_no: i32,
    pricing_mode: String,
    lump_sum: Option<String>,
    discount_percent: String,
    is_final: bool,
    approved: bool,
}

#[derive(Serialize)]
struct Line {
    index: usize,
    description: String,
    unit: String,
    quantity: String,
    offer_rate: String,
    offer_total: String,
    contract_rate: String,
    contract_total: String,
}

#[derive(Serialize)]
struct Gate {
    subcontractor_id: Option<String>,
    subcontractor_name: Option<String>,
    blocked: bool,
    required_types: Vec<String>,
    requirements_source: &'static str,
    requirements_reference: Option<String>,
    findings: Vec<Value>,
}

#[derive(Serialize)]
struct Rule {
    rule_id: &'static str,
    severity: &'static str,
    message: String,
    element_ref: String,
    suggestion: String,
}

#[derive(Serialize)]
struct Preview {
    package_id: String,
    bid_id: String,
    company_name: String,
    currency: String,
    pricing_mode: String,
    contract_type: &'static str,
    lines_total: String,
    offer_total: String,
    discount_percent: String,
    discount_amount: String,
    contract_sum: String,
    lump_sum_source: Option<&'static str>,
    retention_percent: Option<String>,
    retention_cap_percent: Option<String>,
    retention_cap_amount: Option<String>,
    payment_discount_percent: Option<String>,
    payment_discount_days: Option<i32>,
    round_id: Option<String>,
    round_no: Option<i32>,
    rounds_count: usize,
    revisions_count: usize,
    lines: Vec<Line>,
    gate: Gate,
    blockers: Vec<Rule>,
    warnings: Vec<Rule>,
    can_award: bool,
}

#[derive(Serialize)]
struct Agreed {
    package_id: String,
    package_status: String,
    terms: Option<Terms>,
    preview: Option<Preview>,
    contract_id: Option<String>,
    contract_code: Option<String>,
}

// ── The sum ──

/// `to_decimal`: what is no number counts as nothing.
fn number(text: &str) -> Result<Num, Stop> {
    Ok(Num::read(text)?.unwrap_or(Num::ZERO))
}

fn same(a: Num, b: Num) -> Result<bool, Stop> {
    Ok(a.compare(b)? == Ordering::Equal)
}

fn added(values: &[Num]) -> Result<Num, Stop> {
    values.iter().try_fold(Num::ZERO, |total, value| total.plus(*value))
}

/// `spread_pro_rata`: every line its share, the last one takes what is left.
fn spread(totals: &[Num], target: Num, places: u32) -> Result<Vec<Num>, Stop> {
    let base = added(totals)?;
    let last = totals.len().saturating_sub(1);
    let mut shares = Vec::with_capacity(totals.len());
    for total in &totals[..last] {
        shares.push(if base.is_zero() { Num::ZERO } else { total.times(target)?.over(base)?.round(places)? });
    }
    let rest = if base.is_zero() { target } else { target.minus(added(&shares)?)? };
    shares.push(rest);
    Ok(shares)
}

/// Quantity and unit rate of a line of the bid.
struct Offered {
    quantity: Num,
    rate: Num,
    total: Num,
}

struct Figures {
    contract_type: &'static str,
    lines_total: Num,
    offer_total: Num,
    discount_amount: Num,
    contract_sum: Num,
    line_totals: Vec<Num>,
    line_rates: Vec<Num>,
    retention_cap: Option<Num>,
    source: Option<&'static str>,
}

struct Asked<'a> {
    mode: &'a str,
    bid_total: Num,
    offer_lump: Option<Num>,
    terms_lump: Option<Num>,
    discount: Num,
    cap: Option<Num>,
    places: u32,
}

/// `compute_award`
fn compute(lines: &[Offered], asked: &Asked) -> Result<Figures, Stop> {
    let places = asked.places;
    let totals: Vec<Num> = lines.iter().map(|line| line.total).collect();
    let sum = added(&totals)?;
    let (lump, source) = if let Some(lump) = asked.terms_lump {
        (Some(lump), Some("terms"))
    } else if let Some(lump) = asked.offer_lump {
        (Some(lump), Some("offer"))
    } else if asked.mode == LUMP_SUM || sum.is_zero() {
        (Some(asked.bid_total), Some("bid"))
    } else {
        (None, None)
    };
    let contract_type = if lump.is_some() { LUMP_SUM } else { UNIT_PRICE };
    let offer_total = lump.unwrap_or(sum).round(places)?;
    let kept = Num::HUNDRED.minus(asked.discount)?;
    let contract_sum = offer_total.times(kept)?.over(Num::HUNDRED)?.round(places)?;
    let discount_amount = offer_total.minus(contract_sum)?;

    let mut exact = same(sum.round(places)?, contract_sum)?;
    for total in &totals {
        exact = exact && same(total.round(places)?, *total)?;
    }
    let line_totals = if totals.is_empty() {
        Vec::new()
    } else if exact {
        totals.iter().map(|total| total.round(places)).collect::<Result<_, _>>()?
    } else {
        spread(&totals, contract_sum, places)?
    };

    let factor = kept.over(Num::HUNDRED)?;
    let line_rates = if contract_type == LUMP_SUM || asked.discount.is_zero() {
        lines.iter().map(|line| line.rate).collect()
    } else {
        lines.iter().map(|line| line.rate.times(factor)?.round(4)).collect::<Result<_, _>>()?
    };
    let retention_cap = match asked.cap {
        Some(cap) => Some(contract_sum.times(cap)?.over(Num::HUNDRED)?.round(places)?),
        None => None,
    };
    Ok(Figures {
        contract_type,
        lines_total: sum.round(places)?,
        offer_total,
        discount_amount,
        contract_sum,
        line_totals,
        line_rates,
        retention_cap,
        source,
    })
}

// ── The award ──

/// `str(line.get(name) or "")`
fn word(line: &Map<String, Value>, name: &str) -> Result<String, Stop> {
    match line.get(name) {
        Some(Value::String(text)) => Ok(text.clone()),
        None | Some(Value::Null | Value::Bool(false)) => Ok(String::new()),
        _ => Err(Stop::Forward("a line described by something else than text")),
    }
}

/// A firm the directory holds is judged by Python; any other passes with an empty gate.
async fn gate(db: &mut PgConnection, meta: &Map<String, Value>, bid: &Bid) -> Result<Gate, Stop> {
    let email = py_strip(bid.contact_email.as_deref().unwrap_or_default()).to_lowercase();
    let mut firm: Option<String> = None;
    for recipient in records(meta, "recipients") {
        let listed = recipient.get("email").and_then(Value::as_str).unwrap_or_default();
        if email.is_empty() || py_strip(listed).to_lowercase() != email {
            continue;
        }
        match recipient.get("subcontractor_id") {
            None | Some(Value::Null) => {}
            Some(Value::String(id)) if id.is_empty() => {}
            Some(Value::String(id)) if is_id(id) => firm = Some(id.clone()),
            _ => return Err(Stop::Forward("a directory id in another form")),
        }
    }
    let known: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_subcontractors_subcontractor \
          WHERE id::text = $1 OR (contact_id::text = $2 AND is_active))",
    )
    .bind(firm)
    .bind(&bid.contact_id)
    .fetch_one(db)
    .await?;
    if known {
        return Err(Stop::Forward("a firm of the subcontractor directory"));
    }
    Ok(Gate {
        subcontractor_id: None,
        subcontractor_name: None,
        blocked: false,
        required_types: Vec::new(),
        requirements_source: "fallback",
        requirements_reference: None,
        findings: Vec::new(),
    })
}

async fn preview(
    ctx: &Ctx,
    db: &mut PgConnection,
    package: &Package,
    bid_id: &str,
    terms: Option<&Terms>,
) -> Result<Preview, Stop> {
    let bid: Option<Bid> = sqlx::query_as(
        "SELECT id, company_name, currency, total_amount, contact_id::text AS contact_id, contact_email, \
         line_items::text AS line_items, metadata::text AS metadata FROM oe_tendering_bid \
          WHERE id = $1 AND package_id = $2",
    )
    .bind(bid_id)
    .bind(&package.id)
    .fetch_optional(&mut *db)
    .await?;
    let bid = bid.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Bid not found in this package"))?;
    let rounds: Vec<Negotiated> = sqlx::query_as(
        "SELECT id, round_no, pricing_mode, lump_sum::text AS lump_sum, discount_percent::text AS discount_percent, \
         is_final, approved_at IS NOT NULL AS approved FROM oe_tendering_negotiation_round \
          WHERE package_id = $1 AND bid_id = $2 ORDER BY round_no",
    )
    .bind(&package.id)
    .bind(&bid.id)
    .fetch_all(&mut *db)
    .await?;
    let named = terms.and_then(|terms| terms.round_id.as_deref());
    let last_final = rounds.iter().find(|round| round.is_final);
    let used = rounds.iter().find(|round| Some(round.id.as_str()) == named).or(last_final).or_else(|| rounds.last());

    let odd = || Stop::Forward("a bid of another shape");
    let bid_meta: Value = serde_json::from_str(&bid.metadata).map_err(|_| odd())?;
    let items: Value = serde_json::from_str(&bid.line_items).map_err(|_| odd())?;
    let items: Vec<&Map<String, Value>> = items.as_array().into_iter().flatten().filter_map(Value::as_object).collect();
    let mut lines = Vec::new();
    for item in &items {
        let quantity = amount_of(item.get("quantity"))?;
        let rate = amount_of(item.get("unit_rate"))?;
        lines.push(Offered { quantity, rate, total: quantity.times(rate)? });
    }
    let priced = lines_total(&bid.line_items)?;
    let stated = bid_meta.get("pricing_mode").and_then(Value::as_str);
    let mode = match (used, stated) {
        (Some(round), _) => round.pricing_mode.clone(),
        (None, Some(mode)) if mode == UNIT_PRICE || mode == LUMP_SUM => mode.to_owned(),
        _ if priced.compare(Num::ZERO)? == Ordering::Greater => UNIT_PRICE.to_owned(),
        _ => LUMP_SUM.to_owned(),
    };
    let bid_total = number(&bid.total_amount)?;
    let offer_lump = match used {
        Some(round) if round.pricing_mode == LUMP_SUM => round.lump_sum.as_deref().map(number).transpose()?,
        Some(_) => None,
        None => (mode == LUMP_SUM).then_some(bid_total),
    };
    let optional = |text: Option<&String>| text.map(|text| number(text)).transpose();
    let discount = match (terms, used) {
        (Some(terms), _) => number(&terms.discount_percent)?,
        (None, Some(round)) => number(&round.discount_percent)?,
        (None, None) => Num::ZERO,
    };
    let currency = py_strip(&bid.currency).to_uppercase();
    let figures = compute(
        &lines,
        &Asked {
            mode: &mode,
            bid_total,
            offer_lump,
            terms_lump: optional(terms.and_then(|terms| terms.lump_sum.as_ref()))?,
            discount,
            cap: optional(terms.and_then(|terms| terms.retention_cap_percent.as_ref()))?,
            places: places(&currency),
        },
    )?;
    let meta = object(&package.metadata)?;
    let gate = gate(db, &meta, &bid).await?;
    let mut out = Vec::with_capacity(lines.len());
    for (index, (line, item)) in lines.iter().zip(&items).enumerate() {
        out.push(Line {
            index,
            description: word(item, "description")?,
            unit: word(item, "unit")?,
            quantity: line.quantity.to_string(),
            offer_rate: line.rate.to_string(),
            offer_total: line.total.round(places(&currency))?.to_string(),
            contract_rate: figures.line_rates[index].to_string(),
            contract_total: figures.line_totals[index].to_string(),
        });
    }

    let revisions = bid_meta.get("revisions").and_then(Value::as_array).map_or(0, Vec::len);
    let texts = ctx.texts("core/validation/messages")?;
    let rule = |rule_id: &'static str, severity: &'static str| -> Result<Rule, Stop> {
        Ok(Rule {
            rule_id,
            severity,
            message: texts.say(&format!("{rule_id}.fail"), &[])?,
            element_ref: format!("bid:{}", bid.id),
            suggestion: texts.say(&format!("{rule_id}.suggestion"), &[])?,
        })
    };
    let mut blockers = Vec::new();
    let mut warnings = Vec::new();
    if rounds.is_empty() {
        if revisions > 0 {
            warnings.push(rule("award.no_final_revision", "warning")?);
        }
    } else if last_final.is_none() {
        blockers.push(rule("award.final_offer_required", "error")?);
    }
    if last_final.is_some_and(|round| !round.approved) {
        blockers.push(rule("award.final_offer_not_approved", "error")?);
    }
    let can_award = blockers.is_empty() && AWARDABLE.contains(&package.status.as_str());
    Ok(Preview {
        package_id: package.id.clone(),
        bid_id: bid.id.clone(),
        company_name: bid.company_name.clone(),
        currency,
        pricing_mode: mode,
        contract_type: figures.contract_type,
        lines_total: figures.lines_total.to_string(),
        offer_total: figures.offer_total.to_string(),
        discount_percent: terms.map_or_else(|| discount.to_string(), |terms| terms.discount_percent.clone()),
        discount_amount: figures.discount_amount.to_string(),
        contract_sum: figures.contract_sum.to_string(),
        lump_sum_source: figures.source,
        retention_percent: terms.and_then(|terms| terms.retention_percent.clone()),
        retention_cap_percent: terms.and_then(|terms| terms.retention_cap_percent.clone()),
        retention_cap_amount: figures.retention_cap.map(|cap| cap.to_string()),
        payment_discount_percent: terms.and_then(|terms| terms.payment_discount_percent.clone()),
        payment_discount_days: terms.and_then(|terms| terms.payment_discount_days),
        round_id: used.map(|round| round.id.clone()),
        round_no: used.map(|round| round.round_no),
        rounds_count: rounds.len(),
        revisions_count: revisions,
        lines: out,
        gate,
        blockers,
        warnings,
        can_award,
    })
}

// ── Routes ──

const PACKAGE: &str =
    "SELECT id, project_id, status, metadata::text AS metadata FROM oe_tendering_package WHERE id = $1";

const TERMS: &str = "SELECT bid_id, round_id, discount_percent::text AS discount_percent, lump_sum::text AS lump_sum, \
    retention_percent::text AS retention_percent, retention_cap_percent::text AS retention_cap_percent, \
    payment_discount_percent::text AS payment_discount_percent, payment_discount_days, note \
    FROM oe_tendering_award_terms WHERE package_id = $1";

/// The package of a read, for somebody who may open its project and while it is not sealed.
async fn readable(ctx: &Ctx, user: &Principal) -> Result<Package, Stop> {
    opened(ctx, user).await?;
    unsealed(ctx).await?;
    Ok(sqlx::query_as(PACKAGE).bind(ctx.id("package_id")?).fetch_one(&ctx.pool).await?)
}

pub(crate) async fn read(ctx: Ctx, user: Principal) -> Outcome {
    let package = readable(&ctx, &user).await?;
    if package.status == "awarded" {
        return Err(Stop::Forward("an awarded package, whose contract Python checks"));
    }
    let mut db = ctx.pool.acquire().await?;
    let terms: Option<Terms> = sqlx::query_as(TERMS).bind(&package.id).fetch_optional(&mut *db).await?;
    let made = match &terms {
        Some(terms) => Some(preview(&ctx, &mut db, &package, &terms.bid_id, Some(terms)).await?),
        None => None,
    };
    Reply::json(&Agreed {
        package_id: package.id,
        package_status: package.status,
        terms,
        preview: made,
        contract_id: None,
        contract_code: None,
    })
}

pub(crate) async fn of_bid(ctx: Ctx, user: Principal) -> Outcome {
    let bid = ctx.query("bid_id").filter(|id| is_id(id)).ok_or(Stop::Forward("no bid Python would read"))?.to_owned();
    let package = readable(&ctx, &user).await?;
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&preview(&ctx, &mut db, &package, &bid, None).await?)
}

pub(crate) struct Proposed(Terms);

impl Input for Proposed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let within = |number: Num| -> Result<String, Stop> {
            if number.is_negative() || number.compare(Num::HUNDRED)? == Ordering::Greater {
                return Err(Stop::Forward("a percentage Python refuses"));
            }
            Ok(number.to_string())
        };
        let percent = |name: &str| -> Result<Option<String>, Stop> {
            fields.get(name, body::decimal(7, 4))?.optional().map(within).transpose()
        };
        let lump_sum = fields.get("lump_sum", body::decimal(18, 2))?.optional();
        if lump_sum.is_some_and(Num::is_negative) {
            return Err(Stop::Forward("a sum Python refuses"));
        }
        let days = match fields.get("payment_discount_days", body::whole(0, 365))? {
            Field::Is(days) => i32::try_from(days).ok(),
            Field::Absent | Field::Null => None,
        };
        Ok(Self(Terms {
            bid_id: fields.get("bid_id", body::id)?.required()?,
            round_id: fields.get("round_id", body::id)?.optional(),
            discount_percent: within(fields.get("discount_percent", body::decimal(7, 4))?.or(Num::ZERO)?)?,
            lump_sum: lump_sum.map(|sum| sum.to_string()),
            retention_percent: percent("retention_percent")?,
            retention_cap_percent: percent("retention_cap_percent")?,
            payment_discount_percent: percent("payment_discount_percent")?,
            payment_discount_days: days,
            note: fields.get("note", body::stripped(0, 5000))?.or(String::new())?,
        }))
    }
}

pub(crate) async fn try_out(ctx: Ctx, user: Principal, new: Proposed, mut change: Change) -> Result<Written, Stop> {
    let package = readable(&ctx, &user).await?;
    let reply = Reply::json(&preview(&ctx, change.db(), &package, &new.0.bid_id, Some(&new.0)).await?)?;
    Ok(done(change, reply))
}

pub(crate) async fn save(ctx: Ctx, user: Principal, new: Proposed, mut change: Change) -> Result<Written, Stop> {
    let held = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    sealed_gate(change.db(), &held.id).await?;
    if !OPEN.contains(&held.status.as_str()) {
        let detail =
            json!({"code": "award_terms_frozen", "message": "The package is decided; its award terms are kept."});
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let terms = new.0;
    let bid: Option<String> = sqlx::query_scalar("SELECT id FROM oe_tendering_bid WHERE id = $1 AND package_id = $2")
        .bind(&terms.bid_id)
        .bind(&held.id)
        .fetch_optional(change.db())
        .await?;
    if bid.is_none() {
        return Err(refused(StatusCode::NOT_FOUND, "Bid not found in this package"));
    }
    if let Some(round) = &terms.round_id {
        let of: Option<(String, String)> =
            sqlx::query_as("SELECT package_id, bid_id FROM oe_tendering_negotiation_round WHERE id = $1")
                .bind(round)
                .fetch_optional(change.db())
                .await?;
        let of = of.filter(|(package, _)| *package == held.id);
        let (_, owner) = of.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Negotiation round not found"))?;
        if owner != terms.bid_id {
            let detail = json!({"code": "round_of_another_bid", "message": "The round belongs to another bid."});
            return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
        }
    }
    // A row that already says all this is left alone, as Python leaves it.
    sqlx::query(
        "INSERT INTO oe_tendering_award_terms AS t (id, created_at, updated_at, package_id, bid_id, round_id, \
         discount_percent, lump_sum, retention_percent, retention_cap_percent, payment_discount_percent, \
         payment_discount_days, note, updated_by) \
         SELECT $1, now, now, $2, $3, $4, $5::text::numeric, $6::text::numeric, $7::text::numeric, \
         $8::text::numeric, $9::text::numeric, $10, $11, $12 FROM clock_timestamp() now \
         ON CONFLICT (package_id) DO UPDATE SET bid_id = excluded.bid_id, round_id = excluded.round_id, \
         discount_percent = excluded.discount_percent, lump_sum = excluded.lump_sum, \
         retention_percent = excluded.retention_percent, retention_cap_percent = excluded.retention_cap_percent, \
         payment_discount_percent = excluded.payment_discount_percent, \
         payment_discount_days = excluded.payment_discount_days, note = excluded.note, \
         updated_by = excluded.updated_by, updated_at = excluded.updated_at \
         WHERE (t.bid_id, t.round_id, t.discount_percent, t.lump_sum, t.retention_percent, t.retention_cap_percent, \
         t.payment_discount_percent, t.payment_discount_days, t.note, t.updated_by) IS DISTINCT FROM \
         (excluded.bid_id, excluded.round_id, excluded.discount_percent, excluded.lump_sum, \
         excluded.retention_percent, excluded.retention_cap_percent, excluded.payment_discount_percent, \
         excluded.payment_discount_days, excluded.note, excluded.updated_by)",
    )
    .bind(new_id())
    .bind(&held.id)
    .bind(&terms.bid_id)
    .bind(&terms.round_id)
    .bind(&terms.discount_percent)
    .bind(&terms.lump_sum)
    .bind(&terms.retention_percent)
    .bind(&terms.retention_cap_percent)
    .bind(&terms.payment_discount_percent)
    .bind(terms.payment_discount_days)
    .bind(&terms.note)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let package: Package = sqlx::query_as(PACKAGE).bind(&held.id).fetch_one(change.db()).await?;
    let made = preview(&ctx, change.db(), &package, &terms.bid_id, Some(&terms)).await?;
    let reply = Reply::json(&Agreed {
        package_id: package.id,
        package_status: package.status,
        terms: Some(terms),
        preview: Some(made),
        contract_id: None,
        contract_code: None,
    })?;
    Ok(done(change, reply))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_last_line_takes_the_rest() {
        let ten = Num::new(10, 0);
        let shares = spread(&[ten, ten, ten], Num::new(10, 0), 2).unwrap_or_default();
        let shown: Vec<String> = shares.iter().map(ToString::to_string).collect();
        assert_eq!(shown, ["3.33", "3.33", "3.34"]);
    }
}
