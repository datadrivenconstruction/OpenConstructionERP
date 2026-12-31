//! The board as `BoardOut` shows it: `service.view` and `logic.py`.

use oe_core::{Ctx, Outcome, Principal, Reply, Rule, Stop, num::Num, projects, stored, text::py_strip};
use serde_json::{Value, json};
use sqlx::{FromRow, PgConnection};

use crate::rules;

pub const ODD: Stop = Stop::Forward("a stored board value of another shape");

/// `to_decimal`: what a stored text says, `default` for nothing or no number.
pub fn held(text: &str, default: Num) -> Result<Num, Stop> {
    let text = py_strip(text).replace(' ', "");
    // `normalize` stores whole tens with an exponent, as in "1E+1".
    if let Some((mantissa, exponent)) = text.split_once("E+") {
        let zeros: u32 = exponent.parse().ok().filter(|zeros| *zeros <= 12).ok_or(ODD)?;
        let mantissa = Num::read(mantissa)?.ok_or(ODD)?;
        return mantissa.times(Num::new(10u128.pow(zeros), 0));
    }
    Ok(Num::read(&text)?.unwrap_or(default))
}

/// `money`
pub fn money(value: Num) -> Result<Num, Stop> {
    value.round(2)
}

/// `fmt`
pub fn fmt(value: Num) -> Result<String, Stop> {
    let text = money(value)?.to_string();
    // Python keeps the sign of an amount that rounds to nothing.
    if text.starts_with('-') && money(value)?.is_zero() {
        return Err(Stop::Forward("a negative nothing"));
    }
    Ok(text)
}

#[derive(FromRow)]
pub struct Head {
    pub id: String,
    pub project_id: String,
    pub tender_id: String,
    pub currency: String,
    pub overhead_pct: String,
    pub risk_pct: String,
    pub profit_pct: String,
    pub settings: String,
    pub status: String,
    pub version: i32,
    pub markup_rev: i32,
}

const HEAD: &str = "SELECT id, project_id, tender_id, currency, overhead_pct, risk_pct, profit_pct, \
     settings::text AS settings, status, version, markup_rev FROM oe_bid_day_board WHERE id = $1";

#[derive(FromRow)]
pub struct Row {
    pub id: String,
    pub bid_package_id: Option<String>,
    pub name: String,
    pub kind: String,
    pub plug_amount: String,
    pub chosen_quote_id: Option<String>,
    pub sort_order: i32,
    pub rev: i32,
    #[sqlx(skip)]
    pub quotes: Vec<Quote>,
}

const ROWS: &str = "SELECT id, bid_package_id, name, kind, plug_amount, chosen_quote_id, sort_order, rev \
     FROM oe_bid_day_row WHERE board_id = $1 ORDER BY sort_order";

#[derive(FromRow)]
pub struct Quote {
    pub id: String,
    pub row_id: String,
    pub source: String,
    pub channel: String,
    pub vendor: String,
    pub amount: String,
    pub source_amount: Option<String>,
    pub currency: String,
    pub fx_rate: String,
    pub received_at: Option<String>,
    /// Whole days since it was received.
    pub age: Option<i64>,
    pub note: String,
    pub exclusions: String,
    pub rev: i32,
}

const QUOTES: &str = concat!(
    "SELECT q.id, q.row_id, q.source, q.channel, q.vendor, q.amount, q.source_amount, q.currency, q.fx_rate, ",
    oe_core::moment!("q.received_at"),
    " AS received_at, floor(extract(epoch FROM (now() - q.received_at)) / 86400)::int8 AS age, q.note, \
     q.exclusions::text AS exclusions, q.rev FROM oe_bid_day_quote q JOIN oe_bid_day_row r ON r.id = q.row_id \
     WHERE r.board_id = $1 ORDER BY q.created_at"
);

impl Quote {
    pub fn exclusions(&self) -> Result<Vec<Value>, Stop> {
        let list: Value = serde_json::from_str(&self.exclusions).map_err(|_| ODD)?;
        let text = |item: &Value, key: &str| item.get(key).is_some_and(Value::is_string);
        match list {
            Value::Array(items)
                if items.iter().all(|item| {
                    item.as_object().is_some_and(|fields| fields.len() == 4)
                        && ["id", "text", "status", "plug_amount"].iter().all(|key| text(item, key))
                }) =>
            {
                Ok(items)
            }
            _ => Err(ODD),
        }
    }

    pub fn as_quoted(&self) -> Result<Num, Stop> {
        money(held(&self.amount, Num::ZERO)?.times(held(&self.fx_rate, Num::ONE)?)?)
    }

    pub fn plugs(&self) -> Result<Num, Stop> {
        let mut sum = Num::ZERO;
        for item in self.exclusions()?.iter().filter(|item| item["status"] == "plugged") {
            sum = sum.plus(held(item["plug_amount"].as_str().unwrap_or_default(), Num::ZERO)?)?;
        }
        Ok(sum)
    }

    pub fn adjusted(&self) -> Result<Num, Stop> {
        money(self.as_quoted()?.plus(self.plugs()?)?)
    }

    pub fn open(&self) -> Result<usize, Stop> {
        Ok(self.exclusions()?.iter().filter(|item| item["status"] == "open").count())
    }
}

impl Row {
    pub fn chosen(&self) -> Option<&Quote> {
        self.quotes.iter().find(|quote| Some(&quote.id) == self.chosen_quote_id.as_ref())
    }

    pub fn value(&self) -> Result<Num, Stop> {
        match self.chosen() {
            Some(quote) => quote.adjusted(),
            None => money(held(&self.plug_amount, Num::ZERO)?),
        }
    }
}

pub struct Board {
    pub head: Head,
    pub rows: Vec<Row>,
}

pub async fn head(db: &mut PgConnection, id: &str, lock: bool) -> Result<Option<Head>, Stop> {
    let lock = if lock { " FOR UPDATE" } else { "" };
    Ok(sqlx::query_as(sqlx::AssertSqlSafe(format!("{HEAD}{lock}"))).bind(id).fetch_optional(db).await?)
}

pub async fn load(db: &mut PgConnection, head: Head) -> Result<Board, Stop> {
    let mut rows: Vec<Row> = sqlx::query_as(ROWS).bind(&head.id).fetch_all(&mut *db).await?;
    let quotes: Vec<Quote> = sqlx::query_as(QUOTES).bind(&head.id).fetch_all(&mut *db).await?;
    for quote in quotes {
        if let Some(row) = rows.iter_mut().find(|row| row.id == quote.row_id) {
            row.quotes.push(quote);
        }
    }
    Ok(Board { head, rows })
}

/// `direct`, the markups on it and the bid total.
pub struct Totals {
    pub direct: Num,
    pub estimate: Num,
    pub overhead: Num,
    pub risk: Num,
    pub profit: Num,
    pub total: Num,
    pub estimate_total: Num,
}

impl Board {
    pub fn totals(&self) -> Result<Totals, Stop> {
        let (mut direct, mut estimate) = (Num::ZERO, Num::ZERO);
        for row in &self.rows {
            direct = direct.plus(row.value()?)?;
            estimate = estimate.plus(money(held(&row.plug_amount, Num::ZERO)?)?)?;
        }
        let share = |base: Num, pct: &str| money(base.times(held(pct, Num::ZERO)?)?.over(Num::HUNDRED)?);
        let head = &self.head;
        let overhead = share(direct, &head.overhead_pct)?;
        let risk = share(direct, &head.risk_pct)?;
        let profit = share(direct.plus(overhead)?.plus(risk)?, &head.profit_pct)?;
        let total = direct.plus(overhead.plus(risk)?.plus(profit)?)?;
        let mut estimate_total =
            estimate.plus(share(estimate, &head.overhead_pct)?)?.plus(share(estimate, &head.risk_pct)?)?;
        estimate_total = estimate_total.plus(share(estimate_total, &head.profit_pct)?)?;
        Ok(Totals { direct, estimate, overhead, risk, profit, total, estimate_total })
    }
}

/// `suggest`
fn suggest(row: &Row) -> Result<Value, Stop> {
    let mut ranked = Vec::new();
    for quote in &row.quotes {
        ranked.push((quote.adjusted()?, quote));
    }
    // `compare` cannot fail for figures already worked out.
    ranked.sort_by(|a, b| {
        a.0.compare(b.0).unwrap_or(std::cmp::Ordering::Equal).then_with(|| a.1.vendor.cmp(&b.1.vendor))
    });
    let Some(&(lowest, best)) = ranked.first() else { return Ok(Value::Null) };
    let mut confidence: i32 = 60;
    let mut reasons = vec!["lowest_adjusted"];
    let mut gap = Num::ZERO;
    if let Some(&(second, _)) = ranked.get(1) {
        if second.is_positive() {
            gap = second.minus(lowest)?.over(second)?.times(Num::HUNDRED)?;
        }
        if ranked.len() >= 3 {
            confidence += 15;
            reasons.push("competitive");
        }
        if gap.compare(Num::new(3, 0))?.is_ge() {
            confidence += 10;
            reasons.push("clear_gap");
        } else if gap.compare(Num::ONE)?.is_lt() {
            confidence -= 10;
            reasons.push("close_call");
        }
    } else {
        confidence -= 30;
        reasons.push("single_quote");
    }
    let open = best.open()?;
    if open != 0 {
        confidence -= 20;
        reasons.push("open_exclusions");
    } else if best.plugs()?.is_positive() {
        reasons.push("plugged_scope");
    }
    let gap: f64 = gap.round_even(1)?.to_string().parse().map_err(|_| ODD)?;
    Ok(json!({
        "quote_id": best.id,
        "vendor": best.vendor,
        "adjusted": fmt(lowest)?,
        "confidence": f64::from(confidence.clamp(5, 95)) / 100.0,
        "reasons": reasons,
        "gap_pct": gap,
        "open_exclusions": open,
        "is_chosen": Some(&best.id) == row.chosen_quote_id.as_ref(),
    }))
}

/// `int(settings.get("stale_days") or 30)` and the limit of the deviation, as text.
fn limits(head: &Head) -> Result<(i64, String), Stop> {
    let settings: Value = serde_json::from_str(&head.settings).map_err(|_| ODD)?;
    let days = match settings.get("stale_days") {
        None | Some(Value::Null) => 30,
        Some(value) => match value.as_i64().ok_or(ODD)? {
            0 => 30,
            days => days,
        },
    };
    let limit = match settings.get("deviation_pct_limit") {
        None | Some(Value::Null) => "10".to_owned(),
        Some(Value::String(text)) if text.is_empty() => "10".to_owned(),
        Some(Value::String(text)) => text.clone(),
        Some(_) => return Err(ODD),
    };
    Ok((days, limit))
}

#[derive(FromRow)]
struct Snapshot {
    id: String,
    created_at: String,
    submitted_by_name: String,
    currency: String,
    bid_total: String,
    note: String,
    content_sha256: String,
    pushed_at: Option<String>,
}

const SNAPSHOTS: &str = concat!(
    "SELECT id, ",
    oe_core::moment!("created_at"),
    " AS created_at, submitted_by_name, currency, bid_total, note, content_sha256, ",
    oe_core::moment!("pushed_at"),
    " AS pushed_at FROM oe_bid_day_snapshot WHERE board_id = $1 ORDER BY oe_bid_day_snapshot.created_at DESC"
);

#[derive(FromRow)]
struct Event {
    id: String,
    created_at: String,
    user_name: String,
    kind: String,
    message: String,
    delta: String,
    total_after: String,
    params: String,
}

const EVENTS: &str = concat!(
    "SELECT id, ",
    oe_core::moment!("created_at"),
    " AS created_at, user_name, kind, message, delta, total_after, params::text AS params \
     FROM oe_bid_day_event WHERE board_id = $1 ORDER BY oe_bid_day_event.created_at DESC LIMIT 60"
);

pub async fn view(ctx: &Ctx, db: &mut PgConnection, board: &Board) -> Result<Value, Stop> {
    let head = &board.head;
    let tender: Option<(String, Option<String>)> =
        sqlx::query_as("SELECT name, deadline FROM oe_tendering_package WHERE id = $1")
            .bind(&head.tender_id)
            .fetch_optional(&mut *db)
            .await?;
    let (tender_name, deadline) = tender.ok_or_else(|| crate::write::missing("Tender"))?;
    let snapshots: Vec<Snapshot> = sqlx::query_as(SNAPSHOTS).bind(&head.id).fetch_all(&mut *db).await?;
    let events: Vec<Event> = sqlx::query_as(EVENTS).bind(&head.id).fetch_all(&mut *db).await?;
    let totals = board.totals()?;
    let last = snapshots.first().map(|snapshot| held(&snapshot.bid_total, Num::ZERO)).transpose()?;
    let mut rows = Vec::new();
    for row in &board.rows {
        let value = row.value()?;
        let mut quotes = Vec::new();
        for quote in &row.quotes {
            quotes.push(json!({
                "id": quote.id,
                "source": quote.source,
                "channel": quote.channel,
                "vendor": quote.vendor,
                "amount": quote.amount,
                "source_amount": quote.source_amount,
                "currency": quote.currency,
                "fx_rate": quote.fx_rate,
                "received_at": quote.received_at,
                "note": quote.note,
                "exclusions": quote.exclusions()?,
                "as_quoted": fmt(quote.as_quoted()?)?,
                "adjusted": fmt(quote.adjusted()?)?,
                "open_exclusions": quote.open()?,
                "is_chosen": Some(&quote.id) == row.chosen_quote_id.as_ref(),
                "rev": quote.rev,
            }));
        }
        rows.push(json!({
            "id": row.id,
            "bid_package_id": row.bid_package_id,
            "name": row.name,
            "kind": row.kind,
            "plug_amount": row.plug_amount,
            "chosen_quote_id": row.chosen_quote_id,
            "value": fmt(value)?,
            "delta_vs_plug": fmt(value.minus(money(held(&row.plug_amount, Num::ZERO)?)?)?)?,
            "suggestion": suggest(row)?,
            "quotes": quotes,
            "rev": row.rev,
        }));
    }
    let (stale_days, limit) = limits(head)?;
    let findings = rules::check(ctx, board, &totals, stale_days, &limit)?;
    let shown = |event: Event| -> Result<Value, Stop> {
        let params: Value = serde_json::from_str(&event.params).map_err(|_| ODD)?;
        if !params.is_object() || !stored::alike(&params) {
            return Err(ODD);
        }
        Ok(json!({
            "id": event.id,
            "created_at": event.created_at,
            "user_name": event.user_name,
            "kind": event.kind,
            "message": event.message,
            "delta": event.delta,
            "total_after": event.total_after,
            "params": params,
        }))
    };
    let snapshot = |snapshot: Snapshot| {
        json!({
            "id": snapshot.id,
            "created_at": snapshot.created_at,
            "submitted_by_name": snapshot.submitted_by_name,
            "currency": snapshot.currency,
            "bid_total": snapshot.bid_total,
            "note": snapshot.note,
            "content_sha256": snapshot.content_sha256,
            "pushed_at": snapshot.pushed_at,
        })
    };
    let markup = totals.overhead.plus(totals.risk)?.plus(totals.profit)?;
    Ok(json!({
        "id": head.id,
        "project_id": head.project_id,
        "tender_id": head.tender_id,
        "tender_name": tender_name,
        "deadline": deadline,
        "currency": head.currency,
        "status": head.status,
        "version": head.version,
        "markup_rev": head.markup_rev,
        "overhead_pct": head.overhead_pct,
        "risk_pct": head.risk_pct,
        "profit_pct": head.profit_pct,
        "stale_days": stale_days,
        "deviation_pct_limit": limit,
        "totals": {
            "direct": fmt(totals.direct)?,
            "overhead": fmt(totals.overhead)?,
            "risk": fmt(totals.risk)?,
            "profit": fmt(totals.profit)?,
            "markup": fmt(markup)?,
            "bid_total": fmt(totals.total)?,
            "estimate_direct": fmt(totals.estimate)?,
            "estimate_total": fmt(totals.estimate_total)?,
            "vs_estimate": fmt(totals.direct.minus(totals.estimate)?)?,
            "last_snapshot_total": last.map(fmt).transpose()?,
            "delta_vs_snapshot": last.map(|last| fmt(totals.total.minus(last)?)).transpose()?,
        },
        "rows": rows,
        "events": events.into_iter().map(shown).collect::<Result<Vec<_>, Stop>>()?,
        "findings": findings,
        "snapshots": snapshots.into_iter().map(snapshot).collect::<Vec<_>>(),
    }))
}

pub async fn get(ctx: Ctx, user: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    let Some(head) = head(&mut db, ctx.id("board_id")?, false).await? else {
        return Err(crate::write::missing("Board"));
    };
    projects::check(&ctx.pool, &head.project_id, &user, Rule::Shared).await?;
    let board = load(&mut db, head).await?;
    Reply::json(&view(&ctx, &mut db, &board).await?)
}
