//! Labour by trade and week over every project, `workforce_demand.py`: what activities and staffing
//! positions ask for, against the people, crews and subcontractors there are.

use std::collections::HashMap;

use oe_core::{
    Access, Ctx, Fail, Found, Module, Outcome, Principal, Reply, RuleSet, Severity, State, Stop, ask, num::Num,
    stored::failed, text::day, text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;
use time::{Date, Duration};

use crate::{planning::OPEN, written};

pub(crate) fn declare(module: Module) -> Module {
    let company = Access::Permission("resources.read");
    let path = "/api/v1/resources/portfolio/workforce-demand";
    module.get("portfolio_workforce_demand", path, company, State::On, demand)
}

const ZERO: Num = Num::new(0, 0);
const WORK_WEEK: Num = Num::new(5, 0);
const HOURS_PER_WEEK: Num = Num::new(40, 0);
const LABOUR: [&str; 7] = ["labor", "labour", "person", "crew", "worker", "manpower", "staff"];
/// What a cell lists by name. The others are only counted.
const LISTED: usize = 8;

fn whole(days: i64) -> Num {
    Num::new(u128::from(days.max(0).unsigned_abs()), 0)
}

/// Monday to Friday between the two days, both counted.
fn working_days(start: Date, end: Date) -> i64 {
    let days = (end - start).whole_days() + 1;
    if days <= 0 {
        return 0;
    }
    let first = i64::from(start.weekday().number_days_from_monday());
    days / 7 * 5 + (0..days % 7).filter(|day| (first + day) % 7 < 5).count() as i64
}

/// `_dec`: what is no finite number is zero.
fn number(value: Option<&Value>) -> Result<Num, Stop> {
    let read = match value {
        Some(Value::String(text)) => Num::read(text)?,
        Some(Value::Number(number)) if number.is_f64() => {
            Some(Num::of_float(number.as_f64().ok_or(Stop::Forward("a number Python writes its own way"))?)?)
        }
        Some(Value::Number(number)) => Num::read(&number.to_string())?,
        _ => None,
    };
    Ok(read.unwrap_or(ZERO))
}

/// The first of the keys with more than nothing.
fn first_of(fields: &Map<String, Value>, keys: &[&str]) -> Result<Option<Num>, Stop> {
    for key in keys {
        let value = number(fields.get(*key))?;
        if value.is_positive() {
            return Ok(Some(value));
        }
    }
    Ok(None)
}

/// A value Python takes for something, as the text it has to be.
pub(crate) fn said(value: Option<&Value>) -> Result<Option<&str>, Stop> {
    let empty = match value {
        None | Some(Value::Null | Value::Bool(false)) => true,
        Some(Value::Number(number)) => number.as_f64() == Some(0.0),
        Some(Value::String(text)) => text.is_empty(),
        Some(Value::Array(items)) => items.is_empty(),
        Some(Value::Object(fields)) => fields.is_empty(),
        Some(Value::Bool(true)) => false,
    };
    match value {
        _ if empty => Ok(None),
        Some(Value::String(text)) => Ok(Some(text)),
        _ => Err(Stop::Forward("a word that is no text")),
    }
}

/// `_as_date`: the first ten characters as a day.
fn as_day(text: &str) -> Result<Option<Date>, Stop> {
    let head: String = py_strip(text).chars().take(10).collect();
    match day(&head) {
        None if head.contains('W') => Err(Stop::Forward("a day written by its week")),
        found => Ok(found),
    }
}

/// Free texts for trades and the skill codes they mean.
#[derive(Default)]
struct Trades {
    known: HashMap<String, String>,
    labels: HashMap<String, String>,
}

impl Trades {
    fn new(skills: &[(String, String)]) -> Self {
        let mut trades = Self::default();
        for (code, name) in skills {
            let key = py_strip(code).to_lowercase();
            trades.labels.insert(key.clone(), if name.is_empty() { code } else { name }.clone());
            trades.known.insert(key.clone(), key.clone());
            if !name.is_empty() {
                trades.known.insert(py_strip(name).to_lowercase(), key.clone());
            }
            if let Some(short) = key.strip_prefix("trade.") {
                trades.known.insert(short.to_owned(), key.clone());
            }
        }
        trades
    }

    /// The trade a text means, empty for a blank one.
    fn key(&mut self, text: &str) -> String {
        let text = py_strip(text);
        let low = text.to_lowercase();
        if low.is_empty() {
            return low;
        }
        let full = || self.known.get(&format!("trade.{low}"));
        if let Some(found) = self.known.get(&low).filter(|key| !key.is_empty()).or_else(full) {
            return found.clone();
        }
        self.labels.entry(low.clone()).or_insert_with(|| text.to_owned());
        low
    }
}

#[derive(Clone, Copy)]
enum Amount {
    Hours(Num),
    Heads(Num),
}

/// What one labour line of an activity or one position asks for.
struct Need {
    kind: &'static str,
    id: String,
    name: String,
    project: Option<String>,
    project_name: String,
    trade: String,
    start: Date,
    end: Date,
    amount: Amount,
}

impl Need {
    fn in_week(&self, monday: Date, sunday: Date) -> Result<Num, Stop> {
        let overlap = working_days(self.start.max(monday), self.end.min(sunday));
        if overlap == 0 {
            return Ok(ZERO);
        }
        match self.amount {
            Amount::Hours(hours) => {
                let total = whole(working_days(self.start, self.end).max(1));
                hours.times(whole(overlap))?.over(total)?.over(HOURS_PER_WEEK)
            }
            Amount::Heads(heads) => heads.times(whole(overlap))?.over(WORK_WEEK),
        }
    }
}

struct Supply {
    trades: Vec<String>,
    heads: Num,
    away: Vec<(Date, Date)>,
}

impl Supply {
    fn in_week(&self, monday: Date, sunday: Date) -> Result<Num, Stop> {
        let away: i64 = self.away.iter().map(|(from, to)| working_days((*from).max(monday), (*to).min(sunday))).sum();
        let shared = Num::new(self.trades.len() as u128, 0);
        self.heads.times(whole(5 - away))?.over(WORK_WEEK)?.over(shared)
    }
}

#[derive(FromRow)]
struct ActivityRow {
    id: String,
    name: String,
    project_id: Option<String>,
    project_name: String,
    start_date: String,
    end_date: String,
    status: String,
    progress: String,
    resources: String,
}

/// `activity_demand`
fn of_activity(row: &ActivityRow, trades: &mut Trades, needs: &mut Vec<Need>) -> Result<(), Stop> {
    let (start, end) = (as_day(&row.start_date)?, as_day(&row.end_date)?);
    let progress = Num::read(&row.progress)?.unwrap_or(ZERO);
    let (Some(start), Some(end)) = (start, end) else { return Ok(()) };
    if end < start || row.status.to_lowercase() == "completed" || progress.compare(Num::HUNDRED)?.is_ge() {
        return Ok(());
    }
    let done = if progress.is_positive() { progress } else { ZERO };
    let remaining = Num::HUNDRED.minus(done)?.over(Num::HUNDRED)?;
    let lines = match serde_json::from_str(&row.resources) {
        Ok(Value::Array(lines)) => lines,
        // Python finds no line in an object or a text, and fails on a number.
        Ok(Value::Null | Value::Object(_) | Value::String(_) | Value::Bool(false)) => return Ok(()),
        _ => return Err(Stop::Forward("labour of an activity in another shape")),
    };
    for line in lines.iter().filter_map(Value::as_object) {
        let kind = line.get("type").and_then(Value::as_str).unwrap_or_default();
        if !LABOUR.contains(&py_strip(kind).to_lowercase().as_str()) {
            continue;
        }
        let mut trade = "";
        for key in ["trade", "role", "skill", "craft"] {
            if let Some(found) = said(line.get(key))? {
                trade = found;
                break;
            }
        }
        let trade = trades.key(trade);
        let hours = first_of(line, &["hours", "man_hours", "units", "quantity"])?;
        let heads = first_of(line, &["headcount", "crew_size", "count"])?;
        let amount = match (hours, heads) {
            (Some(hours), _) => Amount::Hours(hours.times(remaining)?),
            (None, Some(heads)) => Amount::Heads(heads),
            (None, None) => {
                let percent = if line.contains_key("allocation_pct") {
                    number(line.get("allocation_pct"))?
                } else {
                    Num::HUNDRED
                };
                if !percent.is_positive() {
                    continue;
                }
                Amount::Heads(percent.over(Num::HUNDRED)?)
            }
        };
        needs.push(Need {
            kind: "activity",
            id: row.id.clone(),
            name: row.name.clone(),
            project: row.project_id.clone(),
            project_name: row.project_name.clone(),
            trade,
            start,
            end,
            amount,
        });
    }
    Ok(())
}

async fn activities(ctx: &Ctx, from: Date, to: Date, trades: &mut Trades) -> Result<Vec<Need>, Stop> {
    let rows: Vec<ActivityRow> = sqlx::query_as(
        "SELECT a.id, a.name, s.project_id, COALESCE(p.name, '') AS project_name, a.start_date, a.end_date, \
         a.status, a.progress_pct AS progress, COALESCE(a.resources::text, 'null') AS resources \
         FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON s.id = a.schedule_id \
         LEFT JOIN oe_projects_project p ON p.id = s.project_id \
         WHERE a.start_date <= $1 AND a.end_date >= $2",
    )
    .bind(format!("{}T99", written(to)))
    .bind(written(from))
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut needs = Vec::new();
    for row in &rows {
        of_activity(row, trades, &mut needs)?;
    }
    Ok(needs)
}

#[derive(FromRow)]
struct Position {
    id: String,
    project_id: String,
    project_name: String,
    role_code: String,
    name: String,
    fte: String,
    headcount: i64,
    entry_date: Option<Date>,
    exit_date: Option<Date>,
}

async fn positions(ctx: &Ctx, from: Date, to: Date, trades: &mut Trades) -> Result<Vec<Need>, Stop> {
    let rows: Vec<Position> = sqlx::query_as(
        "SELECT t.id, t.project_id, COALESCE(p.name, '') AS project_name, t.role_code, \
         COALESCE(NULLIF(t.title, ''), NULLIF(t.custom_label, ''), t.role_code) AS name, t.fte::text AS fte, \
         t.headcount::bigint AS headcount, t.entry_date, t.exit_date \
         FROM oe_staffing_position t LEFT JOIN oe_projects_project p ON p.id = t.project_id \
         WHERE t.status <> 'cancelled'",
    )
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut needs = Vec::new();
    for row in rows {
        let (start, end) = (row.entry_date.unwrap_or(from), row.exit_date.unwrap_or(to));
        let heads = Num::read(&row.fte)?.unwrap_or(ZERO).times(whole(row.headcount))?;
        if end < from || start > to || end < start || !heads.is_positive() {
            continue;
        }
        needs.push(Need {
            kind: "staffing",
            id: row.id,
            name: row.name,
            project: Some(row.project_id),
            project_name: row.project_name,
            trade: trades.key(&row.role_code),
            start,
            end,
            amount: Amount::Heads(heads),
        });
    }
    Ok(needs)
}

#[derive(FromRow)]
struct Able {
    id: String,
    resource_type: String,
    capacity: Option<i64>,
    metadata: String,
    with_members: bool,
}

/// Who there is, and how many subcontractors do not say how many they are.
async fn supplies(ctx: &Ctx, from: Date, to: Date, trades: &mut Trades) -> Result<(Vec<Supply>, u32), Stop> {
    let rows: Vec<Able> = sqlx::query_as(
        "SELECT r.id, r.resource_type, r.capacity_percent::bigint AS capacity, \
         COALESCE(r.metadata::text, 'null') AS metadata, EXISTS (SELECT 1 FROM oe_resources_resource_link l \
         WHERE l.primary_resource_id = r.id AND l.link_type = 'crew_member') AS with_members \
         FROM oe_resources_resource r \
         WHERE r.status = 'active' AND r.resource_type IN ('person', 'crew', 'subcontractor')",
    )
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let ids: Vec<&str> = rows.iter().map(|row| row.id.as_str()).collect();
    let skilled: Vec<(String, String)> = sqlx::query_as(
        "SELECT h.resource_id, s.code FROM oe_resources_resource_skill h \
         JOIN oe_resources_skill s ON s.id = h.skill_id WHERE s.category = 'trade' AND h.resource_id = ANY($1)",
    )
    .bind(&ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut skills: HashMap<String, Vec<String>> = HashMap::new();
    for (resource, code) in skilled {
        skills.entry(resource).or_default().push(trades.key(&code));
    }
    let windows: Vec<(String, Date, Date)> = sqlx::query_as(
        "SELECT resource_id, (start_at AT TIME ZONE 'UTC')::date, \
         ((end_at - interval '1 microsecond') AT TIME ZONE 'UTC')::date FROM oe_resources_availability_window \
         WHERE resource_id = ANY($1) AND window_type IN ('unavailable', 'holiday', 'sick') \
         AND (end_at AT TIME ZONE 'UTC') > $2::date::timestamp \
         AND (start_at AT TIME ZONE 'UTC') < ($3::date + 1)::timestamp",
    )
    .bind(&ids)
    .bind(from)
    .bind(to)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut away: HashMap<String, Vec<(Date, Date)>> = HashMap::new();
    for (resource, first, last) in windows {
        away.entry(resource).or_default().push((first, last));
    }
    let (mut found, mut unknown) = (Vec::new(), 0);
    for row in rows {
        let about = match serde_json::from_str(&row.metadata) {
            Ok(Value::Object(fields)) => fields,
            _ => Map::new(),
        };
        let heads = match row.resource_type.as_str() {
            "person" => {
                let percent = Num::read(&row.capacity.unwrap_or(100).to_string())?.unwrap_or(ZERO);
                percent.over(Num::HUNDRED)?
            }
            "crew" if row.with_members => continue,
            "crew" => first_of(&about, &["crew_size", "headcount"])?.unwrap_or(Num::ONE),
            _ => {
                let Some(heads) = first_of(&about, &["headcount", "capacity_headcount"])? else {
                    unknown += 1;
                    continue;
                };
                heads
            }
        };
        let own = match skills.remove(&row.id) {
            Some(own) => own,
            None => vec![trades.key(said(about.get("trade"))?.unwrap_or_default())],
        };
        found.push(Supply { trades: own, heads, away: away.remove(&row.id).unwrap_or_default() });
    }
    Ok((found, unknown))
}

#[derive(Serialize)]
struct Week {
    index: usize,
    start: String,
    end: String,
    label: String,
}

#[derive(Serialize)]
struct Contributor {
    kind: &'static str,
    id: String,
    name: String,
    project_id: Option<String>,
    project_name: String,
    fte: String,
    start: String,
    end: String,
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    masked: bool,
}

#[derive(Serialize)]
struct Cell {
    week_index: usize,
    demand_fte: String,
    available_fte: String,
    gap_fte: String,
    status: &'static str,
    contributors: Vec<Contributor>,
    more_contributors: usize,
}

#[derive(Serialize)]
struct TradeRow {
    trade: String,
    label: String,
    unassigned: bool,
    available_resources: u32,
    peak_demand_fte: String,
    peak_shortfall_fte: String,
    short_weeks: u32,
    cells: Vec<Cell>,
    #[serde(skip)]
    shortfall: Num,
}

#[derive(Serialize)]
struct Told {
    rule_id: String,
    severity: Severity,
    message: String,
    suggestion: Option<String>,
    element_ref: String,
}

#[derive(Serialize)]
struct Forecast {
    weeks: Vec<Week>,
    hours_per_fte_week: String,
    trades: Vec<TradeRow>,
    short_trades: usize,
    start: String,
    end: String,
    capacity_unknown: u32,
    findings: Vec<Told>,
}

fn status(demand: Num, available: Num) -> Result<&'static str, Stop> {
    if !demand.is_positive() && !available.is_positive() {
        return Ok("idle");
    }
    if demand.compare(available.plus(Num::new(5, 2))?)?.is_gt() {
        return Ok("short");
    }
    if demand.compare(available.times(Num::new(9, 1))?)?.is_ge() {
        return Ok("tight");
    }
    let spare = available.minus(demand)?.compare(Num::ONE)?.is_ge();
    let ample = available.compare(demand.times(Num::new(125, 2))?)?.is_gt();
    Ok(if spare && ample { "surplus" } else { "balanced" })
}

/// One trade while it is summed: a number for each week.
struct Slot<'a> {
    trade: &'a str,
    demand: Vec<Num>,
    available: Vec<Num>,
    needs: Vec<Vec<(Num, &'a Need)>>,
    people: u32,
}

/// The trades in the order they were first met.
struct Slots<'a> {
    weeks: usize,
    places: HashMap<&'a str, usize>,
    all: Vec<Slot<'a>>,
}

impl<'a> Slots<'a> {
    fn of(&mut self, trade: &'a str) -> &mut Slot<'a> {
        let (weeks, all) = (self.weeks, &mut self.all);
        let at = *self.places.entry(trade).or_insert_with(|| {
            all.push(Slot {
                trade,
                demand: vec![ZERO; weeks],
                available: vec![ZERO; weeks],
                needs: (0..weeks).map(|_| Vec::new()).collect(),
                people: 0,
            });
            all.len() - 1
        });
        &mut self.all[at]
    }
}

/// `compute_workforce`. `hidden` says which projects the reader may not open.
fn rows(
    needs: &[Need],
    supplies: &[Supply],
    weeks: &[(Date, Date)],
    labels: &HashMap<String, String>,
    hidden: impl Fn(&Need) -> bool,
) -> Result<Vec<TradeRow>, Stop> {
    let mut slots = Slots { weeks: weeks.len(), places: HashMap::new(), all: Vec::new() };
    for need in needs {
        let slot = slots.of(&need.trade);
        for (at, (monday, sunday)) in weeks.iter().enumerate() {
            let fte = need.in_week(*monday, *sunday)?;
            if fte.is_positive() {
                slot.demand[at] = slot.demand[at].plus(fte)?;
                slot.needs[at].push((fte, need));
            }
        }
    }
    for supply in supplies {
        for (place, trade) in supply.trades.iter().enumerate() {
            let slot = slots.of(trade);
            slot.people += u32::from(!supply.trades[..place].contains(trade));
            for (at, (monday, sunday)) in weeks.iter().enumerate() {
                slot.available[at] = slot.available[at].plus(supply.in_week(*monday, *sunday)?)?;
            }
        }
    }
    let shown = |number: Num| Ok::<_, Stop>(number.round_even(2)?.to_string());
    let mut rows = Vec::new();
    for slot in slots.all {
        let (mut peak, mut shortfall, mut short_weeks) = (ZERO, ZERO, 0);
        let mut cells = Vec::new();
        for (at, mut behind) in slot.needs.into_iter().enumerate() {
            let (demand, available) = (slot.demand[at], slot.available[at]);
            let status = status(demand, available)?;
            short_weeks += u32::from(status == "short");
            if demand.compare(peak)?.is_gt() {
                peak = demand;
            }
            let lacking = demand.minus(available)?;
            if lacking.compare(shortfall)?.is_gt() {
                shortfall = lacking;
            }
            let mut unsure = Ok(());
            behind.sort_by(|a, b| {
                b.0.compare(a.0).unwrap_or_else(|stop| {
                    unsure = Err(stop);
                    std::cmp::Ordering::Equal
                })
            });
            unsure?;
            let more_contributors = behind.len().saturating_sub(LISTED);
            let contributors = behind.into_iter().take(LISTED).map(|(fte, need)| -> Result<Contributor, Stop> {
                let masked = hidden(need);
                let open = |text: &String| if masked { String::new() } else { text.clone() };
                Ok(Contributor {
                    kind: need.kind,
                    id: open(&need.id),
                    name: open(&need.name),
                    project_id: need.project.clone().filter(|_| !masked),
                    project_name: open(&need.project_name),
                    fte: shown(fte)?,
                    start: written(need.start),
                    end: written(need.end),
                    masked,
                })
            });
            cells.push(Cell {
                week_index: at,
                demand_fte: shown(demand)?,
                available_fte: shown(available)?,
                gap_fte: shown(available.minus(demand)?)?,
                status,
                contributors: contributors.collect::<Result<_, Stop>>()?,
                more_contributors,
            });
        }
        let shortfall = shortfall.round_even(2)?;
        let label = labels.get(slot.trade).map_or(slot.trade, String::as_str);
        rows.push(TradeRow {
            trade: slot.trade.to_owned(),
            label: if slot.trade.is_empty() { String::new() } else { label.to_owned() },
            unassigned: slot.trade.is_empty(),
            available_resources: slot.people,
            peak_demand_fte: shown(peak)?,
            peak_shortfall_fte: shortfall.to_string(),
            short_weeks,
            cells,
            shortfall,
        });
    }
    let mut unsure = Ok(());
    rows.sort_by(|a, b| {
        let most = b.shortfall.compare(a.shortfall).unwrap_or_else(|stop| {
            unsure = Err(stop);
            std::cmp::Ordering::Equal
        });
        let label = |row: &TradeRow| row.label.to_lowercase();
        most.then(b.short_weeks.cmp(&a.short_weeks)).then_with(|| label(a).cmp(&label(b)))
    });
    unsure?;
    Ok(rows)
}

/// The labour lines without a trade: id and name of the activity and the name of its project.
struct Untraded(Vec<(String, String, String)>);

fn without_trade(lines: &Untraded) -> Found {
    let fail = |(id, name, project): &(String, String, String)| {
        Fail::new("", id).with("activity", if name.is_empty() { id } else { name }).with("project", project)
    };
    Ok(lines.0.iter().map(fail).collect())
}

/// `WORKFORCE_RULES` in `app/core/validation/rules/field_productivity.py`.
static RULES: RuleSet<Untraded> =
    RuleSet { name: "workforce", checks: &[("workforce.activity_labour_without_trade", without_trade)] };

/// The Monday and the Sunday of every week from that of `start`.
fn calendar(start: Date, count: i64) -> Option<Vec<(Date, Date)>> {
    let monday = start.checked_sub(Duration::days(start.weekday().number_days_from_monday().into()))?;
    let week = |at: i64| {
        let first = monday.checked_add(Duration::days(7 * at))?;
        Some((first, first.checked_add(Duration::days(6))?))
    };
    (0..count).map(week).collect()
}

async fn demand(ctx: Ctx, user: Principal) -> Outcome {
    let start = ask::required(ask::day(&ctx, "start")?)?;
    let count = ask::whole(&ctx, "weeks", 1, 52)?.unwrap_or(12);
    let weeks = calendar(start, count).ok_or(Stop::Forward("a week outside the calendar"))?;
    let (from, to) = (weeks[0].0, weeks[weeks.len() - 1].1);
    let skills: Vec<(String, String)> =
        sqlx::query_as("SELECT code, name FROM oe_resources_skill WHERE category = 'trade'")
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    let mut trades = Trades::new(&skills);
    let mut needs = activities(&ctx, from, to, &mut trades).await?;
    needs.extend(positions(&ctx, from, to, &mut trades).await?);
    let (supplies, capacity_unknown) = supplies(&ctx, from, to, &mut trades).await?;
    let mut open: Vec<String> = Vec::new();
    if !user.is_admin() {
        let projects: Vec<&str> = needs.iter().filter_map(|need| need.project.as_deref()).collect();
        open = sqlx::query_scalar(OPEN).bind(&projects).bind(&user.id).fetch_all(&ctx.pool).await.map_err(failed)?;
    }
    let hidden = |need: &Need| !user.is_admin() && need.project.as_ref().is_some_and(|project| !open.contains(project));
    let rows = rows(&needs, &supplies, &weeks, &trades.labels, hidden)?;
    let untraded = needs.iter().filter(|need| need.kind == "activity" && need.trade.is_empty() && !hidden(need));
    let untraded =
        Untraded(untraded.map(|need| (need.id.clone(), need.name.clone(), need.project_name.clone())).collect());
    let findings = RULES.rows(&ctx, &untraded, "")?.into_iter().filter(|row| !row.passed).map(|row| Told {
        rule_id: row.rule_id,
        severity: row.severity,
        message: row.message,
        suggestion: row.suggestion,
        element_ref: row.element_ref,
    });
    let week = |(index, (monday, sunday)): (usize, &(Date, Date))| Week {
        index,
        start: written(*monday),
        end: written(*sunday),
        label: format!("W{:02}", monday.iso_week()),
    };
    Reply::json(&Forecast {
        weeks: weeks.iter().enumerate().map(week).collect(),
        hours_per_fte_week: HOURS_PER_WEEK.to_string(),
        short_trades: rows.iter().filter(|row| row.short_weeks > 0).count(),
        trades: rows,
        start: written(from),
        end: written(to),
        capacity_unknown,
        findings: findings.collect(),
    })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;
    use crate::days::tests::day as date;

    fn trades() -> Trades {
        Trades::new(&[("trade.Carpentry".into(), "Carpentry works".into())])
    }

    #[test]
    fn one_trade_has_many_names() {
        let mut trades = trades();
        for text in ["carpentry", " Trade.Carpentry", "CARPENTRY WORKS "] {
            assert_eq!(trades.key(text), "trade.carpentry", "{text}");
        }
        assert_eq!(trades.key("  "), "");
        assert_eq!((trades.key("Fitter"), trades.key("FITTER")), ("fitter".into(), "fitter".into()));
        assert_eq!(trades.labels["fitter"], "Fitter");
    }

    #[test]
    fn weekdays_between() {
        assert_eq!(working_days(date("2026-05-01"), date("2026-05-01")), 1);
        assert_eq!(working_days(date("2026-05-02"), date("2026-05-03")), 0);
        assert_eq!(working_days(date("2026-05-01"), date("2026-05-18")), 12);
        assert_eq!(working_days(date("2026-05-04"), date("2026-05-01")), 0);
    }

    fn activity(resources: &Value) -> ActivityRow {
        ActivityRow {
            id: "a".into(),
            name: String::new(),
            project_id: Some("p".into()),
            project_name: "P".into(),
            start_date: "2026-05-04T08:00:00".into(),
            end_date: "2026-05-15".into(),
            status: "in_progress".into(),
            progress: "50".into(),
            resources: resources.to_string(),
        }
    }

    #[test]
    fn hours_are_spread_over_the_weeks() {
        let mut trades = trades();
        let mut needs = Vec::new();
        let labour = json!([
            {"type": "Labor", "trade": "carpentry", "hours": 160},
            {"type": "crew", "allocation_pct": 50},
            {"type": "material", "hours": 9},
            {"type": "crew", "allocation_pct": null},
        ]);
        of_activity(&activity(&labour), &mut trades, &mut needs).unwrap();
        assert_eq!(needs.len(), 2);
        let weeks = calendar(date("2026-05-06"), 3).unwrap();
        let man = Supply {
            trades: vec!["trade.carpentry".into()],
            heads: Num::ONE,
            away: vec![(date("2026-05-08"), date("2026-05-11"))],
        };
        let rows = rows(&needs, &[man], &weeks, &trades.labels, |_| false).unwrap();
        assert_eq!((rows[0].trade.as_str(), rows[0].peak_shortfall_fte.as_str()), ("", "0.50"));
        let cells: Vec<_> = rows[1]
            .cells
            .iter()
            .map(|cell| (cell.demand_fte.as_str(), cell.available_fte.as_str(), cell.gap_fte.as_str(), cell.status))
            .collect();
        assert_eq!(
            cells,
            [
                ("1.00", "0.80", "-0.20", "short"),
                ("1.00", "0.80", "-0.20", "short"),
                ("0.00", "1.00", "1.00", "surplus")
            ]
        );
        assert_eq!(rows[1].label, "Carpentry works");
    }
}
