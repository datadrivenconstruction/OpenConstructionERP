//! What a person changes on the board. Every change raises the version and is written to the log of
//! the board with what it did to the bid total.

use http::StatusCode;
use oe_core::stored::failed;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{amount, id, list, moment, one_of, text, whole},
    json::dumps,
    new_id,
    num::Num,
    projects,
    stored::failed,
    text::py_strip,
};
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::board::{self, Board, Quote, Row, fmt, held, money};

pub fn missing(what: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, format!("{what} not found")).into()
}

fn conflict(detail: Value) -> Stop {
    Refusal::new(StatusCode::CONFLICT, detail).into()
}

/// The board of the path, held until the change is complete.
async fn open(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Board, Stop> {
    let Some(head) = board::head(change.db(), ctx.id("board_id")?, true).await? else {
        return Err(missing("Board"));
    };
    projects::check(&ctx.pool, &head.project_id, user, Rule::Shared).await?;
    board::load(change.db(), head).await
}

fn editable(board: &Board) -> Result<(), Stop> {
    if board.head.status == "open" {
        return Ok(());
    }
    let message = "The bid was submitted; reopen the board to change it.";
    Err(conflict(json!({"code": "board_frozen", "message": message})))
}

async fn check_rev(
    change: &mut Change,
    board: &Board,
    current: i32,
    sent: Option<i64>,
    what: &str,
) -> Result<(), Stop> {
    if sent.is_none_or(|sent| sent == i64::from(current)) {
        return Ok(());
    }
    let last: Option<(String, String)> = sqlx::query_as(
        "SELECT user_name, message FROM oe_bid_day_event WHERE board_id = $1 ORDER BY created_at DESC LIMIT 1",
    )
    .bind(&board.head.id)
    .fetch_optional(change.db())
    .await?;
    let (by, message) = last.unwrap_or_default();
    Err(conflict(json!({
        "code": "stale_revision",
        "message": format!("{what} was changed by someone else since you loaded it."),
        "current_rev": current,
        "changed_by": by,
        "change": message,
    })))
}

fn row_of<'a>(board: &'a Board, id: &str) -> Result<&'a Row, Stop> {
    board.rows.iter().find(|row| row.id == id).ok_or_else(|| missing("Row"))
}

fn quote_of<'a>(board: &'a Board, id: &str) -> Result<(&'a Row, &'a Quote), Stop> {
    let mut all = board.rows.iter().flat_map(|row| row.quotes.iter().map(move |quote| (row, quote)));
    all.find(|(_, quote)| quote.id == id).ok_or_else(|| missing("Quote"))
}

/// `_log`: raise the version, write what was done and the bid total after it, and answer the board.
async fn log(
    ctx: &Ctx,
    user: &Principal,
    mut change: Change,
    before: Num,
    kind: &str,
    message: &str,
    params: Value,
) -> Result<Written, Stop> {
    let id = ctx.id("board_id")?;
    sqlx::query("UPDATE oe_bid_day_board SET version = version + 1, updated_at = clock_timestamp() WHERE id = $1")
        .bind(id)
        .execute(change.db())
        .await?;
    let head = board::head(change.db(), id, false).await?.ok_or_else(|| missing("Board"))?;
    let board = board::load(change.db(), head).await?;
    let after = total(&board)?;
    let name: Option<(Option<String>, String)> =
        sqlx::query_as("SELECT full_name, email FROM oe_users_user WHERE id = $1")
            .bind(&user.id)
            .fetch_optional(change.db())
            .await?;
    let name = name.map_or_else(String::new, |(full, email)| full.filter(|full| !full.is_empty()).unwrap_or(email));
    let line = format!("{message}; bid total now {} {}", fmt(after)?, board.head.currency);
    sqlx::query(
        "INSERT INTO oe_bid_day_event (id, created_at, updated_at, board_id, user_id, user_name, kind, message, \
         delta, total_after, params) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7, $8, $9::text::json FROM clock_timestamp() now",
    )
    .bind(new_id())
    .bind(id)
    .bind(&user.id)
    .bind(name)
    .bind(kind)
    .bind(py_strip(&line))
    .bind(fmt(after.minus(before)?)?)
    .bind(fmt(after)?)
    .bind(dumps(&params))
    .execute(change.db())
    .await?;
    answer(ctx, change, &board).await
}

async fn answer(ctx: &Ctx, mut change: Change, board: &Board) -> Result<Written, Stop> {
    let reply = Reply::json(&board::view(ctx, change.db(), board).await?)?;
    let kept = History::Silent("the board keeps its own log");
    Ok(change.done(reply, kept, Events::Silent("Python publishes no event")))
}

/// The bid total as the log compares it.
fn total(board: &Board) -> Result<Num, Stop> {
    held(&fmt(board.totals()?.total)?, Num::ZERO)
}

/// `_money`: any figure, printed with every digit it was sent with.
fn figure(value: &Value) -> Option<Num> {
    let number = amount(value)?;
    let rounded = number.round(2).ok()?;
    (!(number.is_negative() && rounded.is_zero())).then_some(number)
}

const KINDS: [&str; 3] = ["subcontract", "material", "other"];
const CHANNELS: [&str; 4] = ["portal", "phone", "email", "other"];
const STATES: [&str; 3] = ["open", "plugged", "included"];

fn rev(fields: &Fields) -> Result<Option<i64>, Stop> {
    Ok(fields.get("rev", whole(i64::MIN, i64::MAX))?.optional())
}

pub struct NewRow {
    name: String,
    kind: String,
    plug: Num,
}

impl Input for NewRow {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", text(1, 500))?.required()?,
            kind: fields.get("kind", one_of(&KINDS))?.or("subcontract".to_owned())?,
            plug: fields.get("plug_amount", figure)?.or(Num::ZERO)?,
        })
    }
}

pub async fn add_row(ctx: Ctx, user: Principal, new: NewRow, mut change: Change) -> Result<Written, Stop> {
    let board = open(&ctx, &user, &mut change).await?;
    editable(&board)?;
    let before = total(&board)?;
    let name = py_strip(&new.name).to_owned();
    let order = board.rows.iter().map(|row| row.sort_order).max().unwrap_or(0) + 1;
    sqlx::query(
        "INSERT INTO oe_bid_day_row (id, created_at, updated_at, board_id, name, kind, plug_amount, sort_order, rev) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, 1 FROM clock_timestamp() now",
    )
    .bind(new_id())
    .bind(&board.head.id)
    .bind(&name)
    .bind(&new.kind)
    .bind(fmt(new.plug)?)
    .bind(order)
    .execute(change.db())
    .await?;
    let message = format!("{name} added");
    log(&ctx, &user, change, before, "row_added", &message, json!({"row": name})).await
}

pub struct RowChange {
    rev: Option<i64>,
    name: Option<String>,
    kind: Option<String>,
    plug: Option<Num>,
}

impl Input for RowChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            rev: rev(fields)?,
            name: fields.get("name", text(0, 500))?.optional(),
            kind: fields.get("kind", one_of(&KINDS))?.optional(),
            plug: fields.get("plug_amount", figure)?.optional(),
        })
    }
}

pub async fn update_row(ctx: Ctx, user: Principal, new: RowChange, mut change: Change) -> Result<Written, Stop> {
    let board = open(&ctx, &user, &mut change).await?;
    editable(&board)?;
    let row = row_of(&board, ctx.id("row_id")?)?;
    check_rev(&mut change, &board, row.rev, new.rev, &row.name).await?;
    let before = total(&board)?;
    let mut update = Update::new("oe_bid_day_row");
    let mut name = row.name.clone();
    if let Some(sent) = new.name.as_deref().map(py_strip).filter(|sent| !sent.is_empty()) {
        sent.clone_into(&mut name);
        update.set("name", &row.name, name.clone());
    }
    if let Some(kind) = new.kind {
        update.set("kind", &row.kind, kind);
    }
    let old = row.plug_amount.clone();
    let mut plug = old.clone();
    if let Some(sent) = new.plug {
        plug = fmt(sent)?;
        update.set("plug_amount", &old, plug.clone());
    }
    update.put("rev", row.rev + 1, "");
    update.run(&row.id, change.db()).await?;
    let message =
        if old == plug { format!("{name} edited") } else { format!("{name} estimate figure {old} -> {plug}") };
    let params = json!({"row": name, "old": old, "new": plug});
    log(&ctx, &user, change, before, "row_updated", &message, params).await
}

pub async fn delete_row(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let board = open(&ctx, &user, &mut change).await?;
    editable(&board)?;
    let row = row_of(&board, ctx.id("row_id")?)?;
    if row.bid_package_id.is_some() {
        let message = "This row is a bid package; remove the package in bid management.";
        return Err(conflict(json!({"code": "row_from_package", "message": message})));
    }
    let before = total(&board)?;
    sqlx::query("DELETE FROM oe_bid_day_quote WHERE row_id = $1").bind(&row.id).execute(change.db()).await?;
    sqlx::query("DELETE FROM oe_bid_day_row WHERE id = $1").bind(&row.id).execute(change.db()).await?;
    let message = format!("{} removed", row.name);
    log(&ctx, &user, change, before, "row_removed", &message, json!({"row": row.name})).await
}

pub struct Choice {
    rev: Option<i64>,
    quote: Option<String>,
}

impl Input for Choice {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { rev: rev(fields)?, quote: fields.get("quote_id", id)?.optional() })
    }
}

pub async fn choose(ctx: Ctx, user: Principal, new: Choice, mut change: Change) -> Result<Written, Stop> {
    let board = open(&ctx, &user, &mut change).await?;
    editable(&board)?;
    let row = row_of(&board, ctx.id("row_id")?)?;
    check_rev(&mut change, &board, row.rev, new.rev, &row.name).await?;
    let before = total(&board)?;
    let mut vendor = String::new();
    if let Some(chosen) = &new.quote {
        let quote = row.quotes.iter().find(|quote| &quote.id == chosen).ok_or_else(|| missing("Quote"))?;
        quote.vendor.clone_into(&mut vendor);
    }
    let mut update = Update::new("oe_bid_day_row");
    update.set("chosen_quote_id", &row.chosen_quote_id, new.quote.clone());
    update.put("rev", row.rev + 1, "");
    update.run(&row.id, change.db()).await?;
    let message = if vendor.is_empty() {
        format!("{}: back to the estimate figure", row.name)
    } else {
        format!("{}: {vendor} chosen", row.name)
    };
    let params = json!({"row": row.name, "vendor": vendor});
    log(&ctx, &user, change, before, "quote_chosen", &message, params).await
}

/// `ExclusionIn`, cleaned as `clean_exclusions` cleans it. The id is filled in by the caller.
fn exclusion(value: &Value) -> Option<(Option<String>, String, String, Num)> {
    let fields = Fields::of(value)?;
    Some((
        fields.get("id", text(0, 40)).ok()?.optional(),
        fields.get("text", text(0, 500)).ok()?.or(String::new()).ok()?,
        fields.get("status", one_of(&STATES)).ok()?.or("open".to_owned()).ok()?,
        fields.get("plug_amount", figure).ok()?.or(Num::ZERO).ok()?,
    ))
}

fn cleaned(sent: Vec<(Option<String>, String, String, Num)>) -> Result<Value, Stop> {
    let mut out = Vec::new();
    for (at, (id, words, status, plug)) in sent.into_iter().enumerate() {
        let id = id.filter(|id| !id.is_empty()).unwrap_or_else(|| format!("x{}", at + 1));
        let plug = if status == "plugged" { fmt(plug)? } else { "0.00".to_owned() };
        out.push(json!({"id": id, "text": words, "status": status, "plug_amount": plug}));
    }
    Ok(Value::Array(out))
}

/// A moment with its zone; one without is read by the zone of the server.
fn zoned(value: &Value) -> Option<String> {
    let shown = moment(value)?.shown();
    let zone = shown.get(19..)?;
    (zone.contains('Z') || zone.contains('+') || zone.contains('-')).then_some(shown)
}

/// `_fx_rate`: 1 for the board's currency, else the first positive rate the project states for it. A
/// currency the project has no rate for is asked of the FX module, which is Python's.
async fn rate(db: &mut PgConnection, board: &Board, currency: &str) -> Result<String, Stop> {
    let own = &board.head.currency;
    if currency.is_empty() || own.is_empty() || currency == own {
        return Ok("1".to_owned());
    }
    let stated: Option<String> = sqlx::query_scalar("SELECT fx_rates::text FROM oe_projects_project WHERE id = $1")
        .bind(&board.head.project_id)
        .fetch_optional(db)
        .await
        .map_err(failed)?
        .flatten();
    let entries: Vec<Value> = stated.and_then(|text| serde_json::from_str(&text).ok()).unwrap_or_default();
    for entry in &entries {
        let code = entry.get("code").and_then(Value::as_str);
        if !code.is_some_and(|code| code.to_uppercase() == currency) {
            continue;
        }
        let text = match entry.get("rate") {
            Some(Value::String(text)) => text.clone(),
            Some(Value::Number(number)) => number.to_string(),
            _ => continue,
        };
        let rate = held(&text, Num::ZERO)?;
        if !rate.is_zero() && !rate.is_negative() {
            return Ok(rate.to_string());
        }
    }
    Err(Stop::Forward("an exchange rate of the FX module"))
}

fn capitals(currency: &str) -> Result<String, Stop> {
    if !currency.is_ascii() {
        return Err(Stop::Forward("a currency Python puts into capitals its own way"));
    }
    Ok(currency.to_ascii_uppercase())
}

pub struct NewQuote {
    vendor: String,
    amount: Num,
    currency: Option<String>,
    channel: String,
    received: Option<String>,
    note: String,
    exclusions: Vec<(Option<String>, String, String, Num)>,
}

impl Input for NewQuote {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            vendor: fields.get("vendor", text(1, 255))?.required()?,
            amount: fields.get("amount", figure)?.required()?,
            currency: fields.get("currency", text(0, 10))?.optional().filter(|currency| !currency.is_empty()),
            channel: fields.get("channel", one_of(&CHANNELS))?.or("phone".to_owned())?,
            received: fields.get("received_at", zoned)?.optional(),
            note: fields.get("note", text(0, 4000))?.or(String::new())?,
            exclusions: fields.get("exclusions", list(0, usize::MAX, exclusion))?.or(Vec::new())?,
        })
    }
}

pub async fn add_quote(ctx: Ctx, user: Principal, new: NewQuote, mut change: Change) -> Result<Written, Stop> {
    let board = open(&ctx, &user, &mut change).await?;
    editable(&board)?;
    let row = row_of(&board, ctx.id("row_id")?)?;
    let before = total(&board)?;
    let currency = capitals(new.currency.as_deref().unwrap_or(&board.head.currency))?;
    let fx = rate(change.db(), &board, &currency).await?;
    let vendor = py_strip(&new.vendor).to_owned();
    let price = fmt(new.amount)?;
    sqlx::query(
        "INSERT INTO oe_bid_day_quote (id, created_at, updated_at, row_id, source, channel, vendor, amount, \
         currency, fx_rate, received_at, note, exclusions, rev, created_by) \
         SELECT $1, now, now, $2, 'late', $3, $4, $5, $6, $7, coalesce($8::text::timestamptz, now), $9, \
         $10::text::json, 1, $11 FROM clock_timestamp() now",
    )
    .bind(new_id())
    .bind(&row.id)
    .bind(&new.channel)
    .bind(&vendor)
    .bind(&price)
    .bind(&currency)
    .bind(&fx)
    .bind(&new.received)
    .bind(&new.note)
    .bind(dumps(&cleaned(new.exclusions)?))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let mut update = Update::new("oe_bid_day_row");
    update.put("rev", row.rev + 1, "");
    update.run(&row.id, change.db()).await?;
    let channel = &new.channel;
    let message = format!("{}: {channel} quote from {vendor} {price} {currency}", row.name);
    let params = json!({
        "row": row.name, "vendor": vendor, "amount": price, "currency": currency, "channel": channel,
    });
    log(&ctx, &user, change, before, "quote_added", &message, params).await
}

pub struct QuoteChange {
    rev: Option<i64>,
    vendor: Option<String>,
    amount: Option<Num>,
    currency: Option<String>,
    received: Option<String>,
    note: Option<String>,
    exclusions: Option<Vec<(Option<String>, String, String, Num)>>,
}

impl Input for QuoteChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            rev: rev(fields)?,
            vendor: fields.get("vendor", text(0, 255))?.optional(),
            amount: fields.get("amount", figure)?.optional(),
            currency: fields.get("currency", text(0, 10))?.optional(),
            received: fields.get("received_at", zoned)?.optional(),
            note: fields.get("note", text(0, 4000))?.optional(),
            exclusions: fields.get("exclusions", list(0, usize::MAX, exclusion))?.optional(),
        })
    }
}

pub async fn update_quote(ctx: Ctx, user: Principal, new: QuoteChange, mut change: Change) -> Result<Written, Stop> {
    let board = open(&ctx, &user, &mut change).await?;
    editable(&board)?;
    let (row, quote) = quote_of(&board, ctx.id("quote_id")?)?;
    check_rev(&mut change, &board, quote.rev, new.rev, &format!("{} ({})", quote.vendor, row.name)).await?;
    let before = total(&board)?;
    let old = quote.adjusted()?;
    let mut update = Update::new("oe_bid_day_quote");
    let mut vendor = quote.vendor.clone();
    if let Some(sent) = new.vendor.as_deref().map(py_strip).filter(|sent| !sent.is_empty()) {
        sent.clone_into(&mut vendor);
        update.set("vendor", &quote.vendor, vendor.clone());
    }
    if let Some(sent) = new.amount {
        update.set("amount", &quote.amount, fmt(sent)?);
    }
    if let Some(sent) = &new.currency {
        let currency = capitals(sent)?;
        if currency != quote.currency {
            update.put("fx_rate", rate(change.db(), &board, &currency).await?, "");
            update.put("currency", currency, "");
        }
    }
    if let Some(received) = new.received {
        update.put("received_at", received, "::text::timestamptz");
    }
    if let Some(note) = new.note {
        update.set("note", &quote.note, note);
    }
    if let Some(sent) = new.exclusions {
        update.put("exclusions", dumps(&cleaned(sent)?), "::text::json");
    }
    update.put("rev", quote.rev + 1, "");
    update.run(&quote.id, change.db()).await?;
    let id = quote.id.clone();
    let head = board::head(change.db(), &board.head.id, false).await?.ok_or_else(|| missing("Board"))?;
    let changed = board::load(change.db(), head).await?;
    let adjusted = quote_of(&changed, &id)?.1.adjusted()?;
    let diff = money(adjusted.minus(old)?)?;
    let message = if diff.is_zero() {
        format!("{}: {vendor} edited", row.name)
    } else {
        let verb = if diff.is_negative() { "cut by" } else { "raised by" };
        format!("{}: {vendor} {verb} {}", row.name, fmt(diff.abs())?)
    };
    let params = json!({"row": row.name, "vendor": vendor, "change": fmt(diff)?, "adjusted": fmt(adjusted)?});
    log(&ctx, &user, change, before, "quote_updated", &message, params).await
}

pub async fn delete_quote(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let board = open(&ctx, &user, &mut change).await?;
    editable(&board)?;
    let (row, quote) = quote_of(&board, ctx.id("quote_id")?)?;
    if !matches!(quote.source.as_str(), "late" | "manual") {
        let message = "This quote came from bid management; withdraw it there.";
        return Err(conflict(json!({"code": "quote_from_source", "message": message})));
    }
    let before = total(&board)?;
    let mut update = Update::new("oe_bid_day_row");
    if row.chosen_quote_id.as_ref() == Some(&quote.id) {
        update.put("chosen_quote_id", None::<String>, "");
    }
    update.put("rev", row.rev + 1, "");
    update.run(&row.id, change.db()).await?;
    sqlx::query("DELETE FROM oe_bid_day_quote WHERE id = $1").bind(&quote.id).execute(change.db()).await?;
    let message = format!("{}: {} removed", row.name, quote.vendor);
    let params = json!({"row": row.name, "vendor": quote.vendor});
    log(&ctx, &user, change, before, "quote_removed", &message, params).await
}

/// `str(Decimal.normalize())`, which writes whole tens with an exponent.
fn normal(value: Num) -> Result<String, Stop> {
    if value.is_zero() {
        return Ok("0".to_owned());
    }
    let mut text = value.abs().to_string();
    if text.contains('.') {
        text = text.trim_end_matches('0').trim_end_matches('.').to_owned();
    }
    if text.starts_with("0.000000") {
        return Err(Stop::Forward("a figure Python writes with an exponent"));
    }
    let digits = text.trim_end_matches('0');
    if !text.contains('.') && digits.len() < text.len() {
        let point = if digits.len() > 1 { "." } else { "" };
        text = format!("{}{point}{}E+{}", &digits[..1], &digits[1..], text.len() - 1);
    }
    Ok(if value.is_negative() { format!("-{text}") } else { text })
}

const MARKUPS: [&str; 3] = ["overhead_pct", "risk_pct", "profit_pct"];

pub struct Markups {
    rev: Option<i64>,
    shares: [Option<Num>; 3],
    stale_days: Option<i64>,
    limit: Option<Num>,
}

fn percent(value: &Value) -> Option<Num> {
    let number = figure(value)?;
    let low = Num::new(100, 0);
    let fits = if number.is_negative() {
        number.abs().compare(low).is_ok_and(|by| by.is_le())
    } else {
        number.compare(Num::new(1000, 0)).is_ok_and(|by| by.is_le())
    };
    fits.then_some(number)
}

impl Input for Markups {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut shares = [None; 3];
        for (held, name) in shares.iter_mut().zip(MARKUPS) {
            *held = fields.get(name, percent)?.optional();
        }
        Ok(Self {
            rev: rev(fields)?,
            shares,
            stale_days: fields.get("stale_days", whole(1, 365))?.optional(),
            limit: fields.get("deviation_pct_limit", percent)?.optional(),
        })
    }
}

pub async fn set_markups(ctx: Ctx, user: Principal, new: Markups, mut change: Change) -> Result<Written, Stop> {
    let board = open(&ctx, &user, &mut change).await?;
    editable(&board)?;
    let head = &board.head;
    check_rev(&mut change, &board, head.markup_rev, new.rev, "Markups").await?;
    let before = total(&board)?;
    let mut update = Update::new("oe_bid_day_board");
    let mut parts = Vec::new();
    let current = [&head.overhead_pct, &head.risk_pct, &head.profit_pct];
    for ((value, name), current) in new.shares.into_iter().zip(MARKUPS).zip(current) {
        let Some(value) = value else { continue };
        if !value.compare(held(current, Num::ZERO)?)?.is_eq() {
            let written = normal(value)?;
            parts.push(format!("{} {written}%", name.trim_end_matches("_pct")));
            update.put(name, written, "");
        }
    }
    let mut settings: Map<String, Value> = oe_core::json::record(&head.settings)?;
    if let Some(days) = new.stale_days {
        settings.insert("stale_days".into(), days.into());
    }
    if let Some(limit) = new.limit {
        settings.insert("deviation_pct_limit".into(), limit.to_string().into());
    }
    update.put("settings", dumps(&Value::Object(settings)), "::text::json");
    update.put("markup_rev", head.markup_rev + 1, "");
    update.run(&head.id, change.db()).await?;
    let said = if parts.is_empty() { "settings".to_owned() } else { parts.join(", ") };
    let message = format!("Markups: {said}");
    log(&ctx, &user, change, before, "markups", &message, json!({"parts": parts})).await
}

pub async fn reopen(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let board = open(&ctx, &user, &mut change).await?;
    if board.head.status == "open" {
        return answer(&ctx, change, &board).await;
    }
    let before = total(&board)?;
    sqlx::query("UPDATE oe_bid_day_board SET status = 'open' WHERE id = $1")
        .bind(&board.head.id)
        .execute(change.db())
        .await?;
    log(&ctx, &user, change, before, "reopened", "Board reopened after submission", json!({})).await
}
