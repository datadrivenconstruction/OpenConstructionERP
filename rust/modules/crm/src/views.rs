//! What is calculated over the deals: the board, the pipeline, wins and losses, the months to come,
//! and the feed of touches. Deals of several currencies are added up beside each other, never together.

use std::collections::BTreeMap;

use oe_core::{
    Ctx, Money, Outcome, Principal, Reply, Stop, ask,
    ask::Select,
    moment,
    num::Num,
    stored::{Id, failed},
    text,
    text::py_strip,
};
use serde::{Serialize, Serializer};
use sqlx::FromRow;
use time::{Date, Duration, OffsetDateTime};

use crate::{
    ACTIVITIES, OPPORTUNITIES,
    generated::{ActivityResponse, OpportunityResponse},
};

/// A few values under their names, in the order the names came up.
struct Kept<T>(Vec<(String, T)>);

impl<T> Kept<T> {
    const fn new() -> Self {
        Self(Vec::new())
    }

    fn entry(&mut self, name: &str, first: impl FnOnce() -> T) -> &mut T {
        let at = self.0.iter().position(|(known, _)| known == name).unwrap_or_else(|| {
            self.0.push((name.to_owned(), first()));
            self.0.len() - 1
        });
        &mut self.0[at].1
    }
}

impl<T: Serialize> Serialize for Kept<T> {
    fn serialize<S: Serializer>(&self, to: S) -> Result<S::Ok, S::Error> {
        to.collect_map(self.0.iter().map(|(name, value)| (name, value)))
    }
}

/// Python reads no more deals than this for any of the views.
const MOST: i64 = 10_000;

#[derive(FromRow)]
pub(crate) struct Deal {
    pub(crate) status: String,
    value: Money,
    weighted: Money,
    currency: String,
    stage_id: Id,
    owner_user_id: Option<Id>,
    pub(crate) probability_percent: i32,
    pub(crate) expected_close_date: Option<String>,
    won_at: Option<String>,
    lost_at: Option<String>,
    lost_reason_code: Option<String>,
    created: Date,
}

pub(crate) const DEALS: &str = "\
    SELECT t.status, t.estimated_value AS value, t.weighted_value AS weighted, t.currency, t.stage_id, \
           t.owner_user_id, t.probability_percent, t.expected_close_date, t.won_at, t.lost_at, \
           t.lost_reason_code, (t.created_at AT TIME ZONE 'UTC')::date AS created \
      FROM oe_crm_opportunity t";

async fn deals(ctx: &Ctx, owner: Option<&str>, status: Option<&str>) -> Result<Vec<Deal>, Stop> {
    Select::new(DEALS)
        .only("t.owner_user_id =", owner)
        .only("t.status =", status)
        .page("t.created_at DESC, t.id", MOST, 0)
        .build_query_as()
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)
}

fn number(money: Money) -> Result<Num, Stop> {
    Num::read(&money.to_string())?.ok_or(Stop::Forward("a column that is no number"))
}

impl Deal {
    /// A value of nothing is a bare zero in Python, whatever its places.
    pub(crate) fn value(&self) -> Result<Num, Stop> {
        number(self.value).map(|value| if value.is_zero() { Num::ZERO } else { value })
    }

    pub(crate) fn weighted(&self) -> Result<Num, Stop> {
        number(self.weighted)
    }

    pub(crate) fn currency(&self) -> &str {
        py_strip(&self.currency)
    }
}

#[derive(Debug, Serialize, PartialEq, Eq)]
pub(crate) struct Total {
    pub(crate) currency: String,
    total: String,
}

pub(crate) fn cents(value: Num) -> Result<Num, Stop> {
    value.round(2)
}

pub(crate) fn by_currency<'a>(rows: impl Iterator<Item = (&'a str, Result<Num, Stop>)>) -> Result<Vec<Total>, Stop> {
    let mut sums: BTreeMap<&str, Num> = BTreeMap::new();
    for (currency, amount) in rows {
        let sum = sums.entry(currency).or_default();
        *sum = sum.plus(amount?)?;
    }
    sums.into_iter()
        .map(|(currency, sum)| Ok(Total { currency: currency.to_owned(), total: cents(sum)?.to_string() }))
        .collect()
}

/// More than one currency that is known.
pub(crate) fn mixed<'a>(currencies: impl Iterator<Item = &'a str>) -> bool {
    let mut known = currencies.filter(|currency| !currency.is_empty());
    known.next().is_some_and(|first| known.any(|other| other != first))
}

fn share(part: u32, rest: u32) -> Result<Num, Stop> {
    if part + rest == 0 {
        return Ok(Num::new(0, 2));
    }
    cents(Num::new(part.into(), 0).times(Num::HUNDRED)?.over(Num::new((part + rest).into(), 0))?)
}

fn head(text: &str, chars: usize) -> &str {
    text.char_indices().nth(chars).map_or(text, |(at, _)| &text[..at])
}

/// The day a text begins with, as Python's `fromisoformat` reads its first ten characters.
fn day_of(text: &str) -> Result<Option<Date>, Stop> {
    let text = head(text, 10);
    let day = text::day(text);
    let dashed = text.len() == 10 && text.as_bytes()[4] == b'-' && text.as_bytes()[7] == b'-';
    // Python also knows 20260102 and weeks.
    if day.is_none() && !dashed && text.len() >= 7 && text.bytes().take(4).all(|b| b.is_ascii_digit()) {
        return Err(Stop::Forward("a day in another spelling"));
    }
    Ok(day)
}

#[derive(Serialize)]
struct Stage {
    count: u32,
    weighted: Num,
    total: Num,
}

struct Pipeline {
    open: u32,
    weighted: Num,
    total: Num,
    by_stage: Kept<Stage>,
    win_rate: Num,
    by_currency: Vec<Total>,
    weighted_by_currency: Vec<Total>,
    mixed: bool,
}

fn pipeline(deals: &[Deal], today: Date) -> Result<Pipeline, Stop> {
    let open = || deals.iter().filter(|deal| deal.status == "open");
    let (mut total, mut weighted, mut count) = (Num::ZERO, Num::ZERO, 0);
    let mut by_stage: Kept<Stage> = Kept::new();
    for deal in open() {
        let (value, part) = (deal.value()?, deal.weighted()?);
        total = total.plus(value)?;
        weighted = weighted.plus(part)?;
        count += 1;
        let stage = by_stage.entry(&deal.stage_id.0, || Stage { count: 0, weighted: Num::ZERO, total: Num::ZERO });
        stage.count += 1;
        stage.weighted = stage.weighted.plus(part)?;
        stage.total = stage.total.plus(value)?;
    }
    for (_, stage) in &mut by_stage.0 {
        stage.weighted = cents(stage.weighted)?;
        stage.total = cents(stage.total)?;
    }
    let since = today - Duration::days(30);
    let recent = |status: &str, closed: fn(&Deal) -> Option<&str>| {
        let mut found = 0;
        for deal in deals.iter().filter(|deal| deal.status == status) {
            let day = closed(deal).map(day_of).transpose()?.flatten();
            found += u32::from(day.is_some_and(|day| day >= since));
        }
        Ok::<u32, Stop>(found)
    };
    let won = recent("won", |deal| deal.won_at.as_deref())?;
    let lost = recent("lost", |deal| deal.lost_at.as_deref())?;
    let win_rate = share(won, lost)?;
    let by_currency_total = by_currency(open().map(|deal| (deal.currency(), deal.value())))?;
    Ok(Pipeline {
        open: count,
        weighted: cents(weighted)?,
        total: cents(total)?,
        by_stage,
        win_rate,
        mixed: mixed(by_currency_total.iter().map(|row| row.currency.as_str())),
        by_currency: by_currency_total,
        weighted_by_currency: by_currency(open().map(|deal| (deal.currency(), deal.weighted())))?,
    })
}

#[derive(Serialize)]
struct Metrics {
    open_count: u32,
    weighted_value: Num,
    total_value: Num,
    by_stage: Kept<Stage>,
    win_rate_30d: Num,
    by_currency: Vec<Total>,
    weighted_by_currency: Vec<Total>,
    mixed_currency: bool,
}

pub async fn metrics(ctx: Ctx, _: Principal) -> Outcome {
    let found = pipeline(&deals(&ctx, None, None).await?, OffsetDateTime::now_utc().date())?;
    Reply::json(&Metrics {
        open_count: found.open,
        weighted_value: found.weighted,
        total_value: found.total,
        by_stage: found.by_stage,
        win_rate_30d: found.win_rate,
        by_currency: found.by_currency,
        weighted_by_currency: found.weighted_by_currency,
        mixed_currency: found.mixed,
    })
}

#[derive(Serialize)]
struct Dashboard {
    open_opportunities: u32,
    weighted_value: Num,
    pipeline_value: Num,
    leads_open: i64,
    activities_due_soon: i64,
    win_rate_30d: Num,
    by_stage: Kept<Stage>,
    by_currency: Vec<Total>,
    weighted_by_currency: Vec<Total>,
    mixed_currency: bool,
}

const LEADS_OPEN: &str = "\
    SELECT count(*) FROM (SELECT status, assigned_to FROM oe_crm_lead ORDER BY created_at DESC LIMIT 10000) t \
     WHERE t.status IN ('new', 'qualifying', 'qualified') AND ($1::text IS NULL OR t.assigned_to = $1)";
const DUE_SOON: &str = "\
    SELECT count(*) FROM (SELECT completed_at FROM oe_crm_activity \
                           WHERE ($1::text IS NULL OR owner_user_id = $1) AND due_at <= $2 \
                           ORDER BY created_at DESC LIMIT 10000) t \
     WHERE t.completed_at IS NULL";

pub async fn dashboard(ctx: Ctx, _: Principal) -> Outcome {
    let owner = ask::id(&ctx, "owner_user_id")?;
    let today = OffsetDateTime::now_utc().date();
    let found = pipeline(&deals(&ctx, owner, None).await?, today)?;
    let leads_open: i64 = sqlx::query_scalar(LEADS_OPEN).bind(owner).fetch_one(&ctx.pool).await.map_err(failed)?;
    let activities_due_soon: i64 = sqlx::query_scalar(DUE_SOON)
        .bind(owner)
        .bind((today + Duration::days(7)).to_string())
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Dashboard {
        open_opportunities: found.open,
        weighted_value: found.weighted,
        pipeline_value: found.total,
        leads_open,
        activities_due_soon,
        win_rate_30d: found.win_rate,
        by_stage: found.by_stage,
        by_currency: found.by_currency,
        weighted_by_currency: found.weighted_by_currency,
        mixed_currency: found.mixed,
    })
}

#[derive(Serialize)]
struct WinLoss<'a> {
    period_start: Option<&'a str>,
    period_end: Option<&'a str>,
    won_count: usize,
    lost_count: usize,
    abandoned_count: usize,
    win_rate: Num,
    average_sales_cycle_days: i64,
    lost_reasons_breakdown: Kept<u32>,
    won_value: Num,
    lost_value: Num,
    won_value_by_currency: Vec<Total>,
    lost_value_by_currency: Vec<Total>,
    mixed_currency: bool,
}

/// Days from entry to close, over the deals whose close is a day and not before the entry.
fn cycle(closed: &[(&Deal, Option<&str>)]) -> Result<i64, Stop> {
    let (mut sum, mut count) = (0_i64, 0_i64);
    for (deal, at) in closed {
        let Some(day) = at.map(day_of).transpose()?.flatten() else { continue };
        let days = (day - deal.created).whole_days();
        if days >= 0 {
            sum += days;
            count += 1;
        }
    }
    if count == 0 {
        return Ok(0);
    }
    // Half to even, as Python rounds.
    let (whole, rest) = (sum / count, sum % count);
    let up = 2 * rest > count || (2 * rest == count && whole % 2 == 1);
    Ok(whole + i64::from(up))
}

pub async fn win_loss(ctx: Ctx, _: Principal) -> Outcome {
    let (start, end) = (ctx.query("period_start"), ctx.query("period_end"));
    let rows = deals(&ctx, None, None).await?;
    let inside =
        |day: &str| start.is_none_or(|start| head(day, 10) >= start) && end.is_none_or(|end| head(day, 10) <= end);
    let won: Vec<&Deal> = rows.iter().filter(|deal| deal.status == "won").collect();
    let lost: Vec<&Deal> = rows.iter().filter(|deal| deal.status == "lost").collect();
    let win_rate = share(
        won.iter().filter_map(|deal| deal.won_at.as_deref()).map(|day| u32::from(inside(day))).sum(),
        lost.iter().filter_map(|deal| deal.lost_at.as_deref()).map(|day| u32::from(inside(day))).sum(),
    )?;
    let mut lost_reasons_breakdown: Kept<u32> = Kept::new();
    for deal in &lost {
        let day = deal.lost_at.as_deref().filter(|day| !day.is_empty());
        if day.map_or(start.is_none() && end.is_none(), inside) {
            let reason = deal.lost_reason_code.as_deref().filter(|code| !code.is_empty()).unwrap_or("unspecified");
            *lost_reasons_breakdown.entry(reason, || 0) += 1;
        }
    }
    let closed: Vec<(&Deal, Option<&str>)> = won
        .iter()
        .map(|deal| (*deal, deal.won_at.as_deref()))
        .chain(lost.iter().map(|deal| (*deal, deal.lost_at.as_deref())))
        .collect();
    let sum = |deals: &[&Deal]| deals.iter().try_fold(Num::ZERO, |sum, deal| sum.plus(deal.value()?));
    let split = |deals: &[&Deal]| by_currency(deals.iter().map(|deal| (deal.currency(), deal.value())));
    let (won_value_by_currency, lost_value_by_currency) = (split(&won)?, split(&lost)?);
    let both = won_value_by_currency.iter().chain(&lost_value_by_currency);
    Reply::json(&WinLoss {
        period_start: start,
        period_end: end,
        won_count: won.len(),
        lost_count: lost.len(),
        abandoned_count: rows.iter().filter(|deal| deal.status == "abandoned").count(),
        win_rate,
        average_sales_cycle_days: cycle(&closed)?,
        lost_reasons_breakdown,
        won_value: sum(&won)?,
        lost_value: sum(&lost)?,
        mixed_currency: mixed(both.map(|row| row.currency.as_str())),
        won_value_by_currency,
        lost_value_by_currency,
    })
}

#[derive(Serialize)]
struct Month {
    month: String,
    currency: String,
    expected: Num,
    deals: u32,
}

#[derive(Serialize)]
struct Months {
    rows: Vec<Month>,
    mixed_currency: bool,
}

/// The `YYYY-MM` a text begins with, or nothing.
fn month_of(text: &str) -> Result<&str, Stop> {
    let text = head(text, 7);
    if text.chars().any(|c| !c.is_ascii() && c.is_numeric()) {
        return Err(Stop::Forward("a month in digits of another script"));
    }
    let bytes = text.as_bytes();
    let shape = bytes.len() == 7
        && bytes.iter().enumerate().all(|(at, b)| if at == 4 { *b == b'-' } else { b.is_ascii_digit() })
        && ("01"..="12").contains(&&text[5..]);
    Ok(if shape { text } else { "" })
}

pub async fn revenue_by_month(ctx: Ctx, _: Principal) -> Outcome {
    let rows = deals(&ctx, ask::id(&ctx, "owner_user_id")?, Some("open")).await?;
    // Deals without a month come last.
    let mut cells: BTreeMap<(bool, &str, &str), (Num, u32)> = BTreeMap::new();
    for deal in &rows {
        let month = month_of(deal.expected_close_date.as_deref().unwrap_or(""))?;
        let cell = cells.entry((month.is_empty(), month, deal.currency())).or_default();
        *cell = (cell.0.plus(deal.weighted()?)?, cell.1 + 1);
    }
    let mixed_currency = mixed(cells.keys().map(|key| key.2));
    let rows: Result<Vec<Month>, Stop> = cells
        .into_iter()
        .map(|((_, month, currency), (sum, deals))| {
            Ok(Month { month: month.to_owned(), currency: currency.to_owned(), expected: cents(sum)?, deals })
        })
        .collect();
    Reply::json(&Months { rows: rows?, mixed_currency })
}

#[derive(Serialize, FromRow)]
struct StageRow {
    id: Id,
    code: String,
    name: String,
    display_order: i32,
    default_probability_percent: i32,
    is_final: bool,
    is_won: bool,
    is_lost: bool,
    color: String,
    created_at: String,
    updated_at: String,
}

async fn stage_rows(ctx: &Ctx) -> Result<Vec<StageRow>, Stop> {
    sqlx::query_as(concat!(
        "SELECT t.id, t.code, t.name, t.display_order, t.default_probability_percent, t.is_final, t.is_won, \
         t.is_lost, t.color, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_crm_pipeline_stage t ORDER BY t.display_order, t.id"
    ))
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)
}

pub async fn stages(ctx: Ctx, _: Principal) -> Outcome {
    let rows = stage_rows(&ctx).await?;
    let has = |code: &str| rows.iter().any(|row| row.code == code);
    if !has("bidding") && has("qualified") && has("proposal") {
        return Err(Stop::Forward("Python adds the bidding stage to an older installation"));
    }
    Reply::json(&rows)
}

#[derive(Serialize)]
struct Column {
    stage_id: Id,
    code: String,
    name: String,
    display_order: i32,
    color: String,
    opportunities: Vec<OpportunityResponse>,
}

#[derive(Serialize)]
struct Board {
    columns: Vec<Column>,
}

pub async fn kanban(ctx: Ctx, _: Principal) -> Outcome {
    let owner = ask::id(&ctx, "owner_user_id")?;
    let mut columns: Vec<Column> = stage_rows(&ctx)
        .await?
        .into_iter()
        .map(|stage| Column {
            stage_id: stage.id,
            code: stage.code,
            name: stage.name,
            display_order: stage.display_order,
            color: stage.color,
            opportunities: Vec::new(),
        })
        .collect();
    let deals: Vec<OpportunityResponse> = Select::new(OPPORTUNITIES)
        .only("t.owner_user_id =", owner)
        .only("t.status =", Some("open"))
        .page("t.created_at DESC, t.id", MOST, 0)
        .build_query_as()
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    for deal in deals {
        if let Some(column) = columns.iter_mut().find(|column| column.stage_id.0 == deal.stage_id.0) {
            column.opportunities.push(deal);
        }
    }
    Reply::json(&Board { columns })
}

#[derive(Serialize)]
struct Forecast {
    by_stage: Kept<StageForecast>,
    grand_total: Num,
    grand_weighted: Num,
}

#[derive(Serialize)]
struct StageForecast {
    stage_id: String,
    stage_name: String,
    stage_default_probability: i32,
    count: u32,
    total: Num,
    weighted: Num,
}

pub async fn stage_forecast(ctx: Ctx, _: Principal) -> Outcome {
    let owner = ask::id(&ctx, "owner_user_id")?;
    // The owner is asked for after the newest deals are taken.
    let rows = deals(&ctx, None, None).await?;
    let stages = stage_rows(&ctx).await?;
    let mut by_stage: Kept<StageForecast> = Kept::new();
    let (mut grand_total, mut grand_weighted) = (Num::ZERO, Num::ZERO);
    for deal in rows.iter().filter(|deal| deal.status == "open") {
        if owner.is_some_and(|owner| deal.owner_user_id.as_ref().is_none_or(|id| id.0 != owner)) {
            continue;
        }
        let id = &deal.stage_id.0;
        let (value, weighted) = (deal.value()?, deal.weighted()?);
        let bucket = by_stage.entry(id, || {
            let stage = stages.iter().find(|stage| stage.id.0 == *id);
            let names = stage.map(|stage| [stage.name.as_str(), stage.code.as_str()]).unwrap_or_default();
            StageForecast {
                stage_id: id.clone(),
                stage_name: names.into_iter().find(|name| !name.is_empty()).unwrap_or(id).to_owned(),
                stage_default_probability: stage
                    .map_or(deal.probability_percent, |stage| stage.default_probability_percent),
                count: 0,
                total: Num::ZERO,
                weighted: Num::ZERO,
            }
        });
        bucket.count += 1;
        bucket.total = bucket.total.plus(value)?;
        bucket.weighted = bucket.weighted.plus(weighted)?;
        grand_total = grand_total.plus(value)?;
        grand_weighted = grand_weighted.plus(weighted)?;
    }
    for (_, bucket) in &mut by_stage.0 {
        bucket.total = cents(bucket.total)?;
        bucket.weighted = cents(bucket.weighted)?;
    }
    Reply::json(&Forecast { by_stage, grand_total: cents(grand_total)?, grand_weighted: cents(grand_weighted)? })
}

#[derive(Serialize)]
struct Entry {
    kind: String,
    entry_type: &'static str,
    timestamp: String,
    subject: String,
    body: String,
    /// Only an activity says how it ended, be it with nothing.
    #[serde(skip_serializing_if = "Option::is_none")]
    outcome: Option<Option<String>>,
    source_id: Id,
}

#[derive(FromRow)]
struct Change {
    id: Id,
    from_stage_id: Option<Id>,
    to_stage_id: Id,
    changed_at: Option<String>,
    seconds: Option<i32>,
    created_at: String,
}

const CHANGES: &str = concat!(
    "SELECT t.id, t.from_stage_id, t.to_stage_id, t.changed_at, t.duration_in_previous_seconds AS seconds, ",
    moment!("t.created_at"),
    " AS created_at FROM oe_crm_opportunity_stage_history t WHERE t.opportunity_id = $1 ORDER BY t.created_at"
);

/// `str(datetime)` of a moment as the API writes it.
fn spelled(moment: &str) -> String {
    format!("{}+00:00", moment.trim_end_matches('Z').replace('T', " "))
}

fn said(text: Option<String>) -> Option<String> {
    text.filter(|text| !text.is_empty())
}

fn or_none<T: ToString>(value: Option<T>) -> String {
    value.map_or_else(|| "None".to_owned(), |value| value.to_string())
}

pub async fn timeline(ctx: Ctx, _: Principal) -> Outcome {
    let (account, lead) = (ask::id(&ctx, "account_id")?, ask::id(&ctx, "lead_id")?);
    let deal = ask::id(&ctx, "opportunity_id")?;
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(100);
    let activities: Vec<ActivityResponse> = Select::new(ACTIVITIES)
        .only("t.opportunity_id =", deal)
        .only("t.account_id =", account)
        .only("t.lead_id =", lead)
        .page("t.created_at DESC, t.id", limit, 0)
        .build_query_as()
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut entries: Vec<Entry> = activities
        .into_iter()
        .map(|row| Entry {
            kind: row.kind,
            entry_type: "activity",
            timestamp: said(row.completed_at).or(said(row.due_at)).unwrap_or_else(|| spelled(&row.created_at)),
            subject: row.subject,
            body: row.body,
            outcome: Some(row.outcome),
            source_id: row.id,
        })
        .collect();
    if let Some(deal) = deal {
        let changes: Vec<Change> = sqlx::query_as(CHANGES).bind(deal).fetch_all(&ctx.pool).await.map_err(failed)?;
        entries.extend(changes.into_iter().map(|row| Entry {
            kind: "stage_change".to_owned(),
            entry_type: "stage_history",
            timestamp: said(row.changed_at).unwrap_or_else(|| spelled(&row.created_at)),
            subject: "Stage changed".to_owned(),
            body: format!(
                "{} → {} (duration={}s)",
                or_none(row.from_stage_id.map(|id| id.0)),
                row.to_stage_id.0,
                or_none(row.seconds)
            ),
            outcome: None,
            source_id: row.id,
        }));
    }
    // Equal times keep the order they were read in.
    entries.sort_by(|one, other| other.timestamp.cmp(&one.timestamp));
    entries.truncate(usize::try_from(limit).unwrap_or(0));
    Reply::json(&entries)
}

#[derive(Serialize)]
struct Summary {
    date_from: Option<String>,
    date_to: Option<String>,
    rows: Vec<Touches>,
}

#[derive(Serialize, FromRow)]
struct Touches {
    owner_user_id: Option<Id>,
    calls: i64,
    meetings: i64,
    emails: i64,
    site_visits: i64,
    total: i64,
}

/// Python sorts nobody by the word `None`, between the digits and the letters of an id.
const TOUCHES: &str = "\
    SELECT owner_user_id, count(*) FILTER (WHERE kind = 'call') AS calls, \
           count(*) FILTER (WHERE kind = 'meeting') AS meetings, count(*) FILTER (WHERE kind = 'email') AS emails, \
           count(*) FILTER (WHERE kind = 'site_visit') AS site_visits, count(*) AS total \
      FROM oe_crm_activity \
     WHERE ($1::date IS NULL OR created_at >= $1::date::timestamp AT TIME ZONE 'UTC') \
       AND ($2::date IS NULL OR created_at < ($2::date + 1)::timestamp AT TIME ZONE 'UTC') \
     GROUP BY owner_user_id \
     ORDER BY total DESC, coalesce(owner_user_id::text, 'None') COLLATE \"C\"";

pub async fn summary(ctx: Ctx, _: Principal) -> Outcome {
    let (from, to) = (ask::day(&ctx, "date_from")?, ask::day(&ctx, "date_to")?);
    if from.zip(to).is_some_and(|(from, to)| from > to) {
        return Err(Stop::Forward("a period that ends before it starts"));
    }
    if to == Some(Date::MAX) {
        return Err(Stop::Forward("the last day there is"));
    }
    let rows: Vec<Touches> = sqlx::query_as(TOUCHES).bind(from).bind(to).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Summary { date_from: from.map(|day| day.to_string()), date_to: to.map(|day| day.to_string()), rows })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn days_and_months() {
        assert!(day_of("2026-01-02T10:00:00").unwrap().is_some());
        assert!(day_of("2026-02-30").unwrap().is_none());
        assert!(day_of("0ü won_at shared").unwrap().is_none());
        assert!(day_of("").unwrap().is_none());
        assert!(day_of("20260102").is_err());
        assert_eq!(month_of("2026-12-01").unwrap(), "2026-12");
        assert_eq!(month_of("2026-13-01").unwrap(), "");
        assert_eq!(month_of("soon").unwrap(), "");
    }

    #[test]
    fn currencies_and_shares() {
        let amount = |text: &str| Ok(Num::read(text).unwrap().unwrap());
        let rows = vec![("USD", amount("1.005")), ("", amount("2")), ("USD", amount("1"))];
        let sums = by_currency(rows.into_iter()).unwrap();
        assert_eq!(sums.iter().map(|row| row.total.as_str()).collect::<Vec<_>>(), ["2.00", "2.01"]);
        assert!(!mixed(["", "USD", "USD"].into_iter()));
        assert!(mixed(["EUR", "", "USD"].into_iter()));
        assert_eq!(share(2, 1).unwrap().to_string(), "66.67");
        assert_eq!(share(0, 0).unwrap().to_string(), "0.00");
        assert_eq!(spelled("2025-01-01T00:00:00.000120Z"), "2025-01-01 00:00:00.000120+00:00");
    }
}
