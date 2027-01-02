//! What a payroll export of a period would hold, before it is made. The arithmetic of
//! `payroll_export.py`.

use std::collections::{BTreeMap, BTreeSet};

use http::StatusCode;
use oe_core::{
    Ctx, Outcome, Principal, Refusal, Reply, Rule, Stop, ask, projects, stored::failed, text::is_id, text::py_strip,
};
use rust_decimal::{Decimal, RoundingStrategy};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use sqlx::FromRow;

const SAMPLE: usize = 20;

#[derive(Debug, Default, Deserialize)]
pub(crate) struct Column {
    #[serde(default)]
    header: String,
    #[serde(default)]
    source: String,
    #[serde(default)]
    constant: String,
}

/// The stored layout as `ExportProfile.from_dict` reads it. A value of another kind than the API
/// stores is left to Python.
#[derive(Debug, Deserialize)]
pub(crate) struct Layout {
    #[serde(default)]
    columns: Vec<Column>,
    #[serde(default)]
    delimiter: Option<String>,
    #[serde(default)]
    decimal: Option<String>,
    #[serde(default)]
    date_format: Option<String>,
    #[serde(default)]
    encoding: Option<String>,
    #[serde(default)]
    grouping: Option<String>,
    #[serde(default)]
    week_start: Option<i64>,
    #[serde(default)]
    include_daywork: Option<bool>,
    #[serde(default)]
    include_header: Option<bool>,
    #[serde(default)]
    fallback_to_code: Option<bool>,
    #[serde(default)]
    day_threshold: Option<String>,
    #[serde(default)]
    pay_codes: BTreeMap<String, String>,
}

fn or<'a>(value: Option<&'a str>, other: &'a str) -> &'a str {
    value.filter(|value| !value.is_empty()).unwrap_or(other)
}

#[derive(Debug, Clone, FromRow)]
pub(crate) struct HourLine {
    resource_id: String,
    worker_name: String,
    payroll_ref: String,
    resource_code: String,
    /// `YYYY-MM-DD`.
    work_date: String,
    /// The day itself, or the last day of its week, as the layout groups. Filled by the query.
    period_date: String,
    project_id: String,
    project_code: String,
    cost_code: String,
    hour_type: String,
    hours: Decimal,
    reversal: bool,
    is_daywork: bool,
}

/// Worker, period date, project, cost code, hour type.
type Key = (String, String, String, String, String);

pub(crate) struct Row {
    pub(crate) key: Key,
    worker_ref: String,
    worker_name: String,
    project_code: String,
    pub(crate) hours: Decimal,
    pub(crate) correction: bool,
}

#[derive(Serialize)]
pub(crate) struct Issue {
    rule_id: &'static str,
    pub(crate) severity: &'static str,
    message: String,
    /// In the order Python names them.
    details: Map<String, Value>,
}

fn issue(rule_id: &'static str, severity: &'static str, message: String, params: &[(&'static str, &str)]) -> Issue {
    let mut details = Map::new();
    details.insert("message_key".to_owned(), Value::String(format!("validation.{rule_id}")));
    details.extend(params.iter().map(|(name, value)| ((*name).to_owned(), Value::String((*value).to_owned()))));
    Issue { rule_id, severity, message, details }
}

fn cents(value: Decimal) -> Decimal {
    let mut value = value.round_dp_with_strategy(2, RoundingStrategy::MidpointAwayFromZero);
    value.rescale(2);
    value
}

fn key_of(line: &HourLine) -> Key {
    let hour_type = or(Some(line.hour_type.as_str()), "regular");
    (
        line.resource_id.clone(),
        line.period_date.clone(),
        line.project_id.clone(),
        py_strip(&line.cost_code).to_owned(),
        hour_type.to_owned(),
    )
}

fn signed(line: &HourLine) -> Decimal {
    if line.reversal { -line.hours } else { line.hours }
}

impl Layout {
    fn usable(&self, line: &HourLine) -> bool {
        self.include_daywork.unwrap_or(true) || !line.is_daywork
    }

    fn worker_ref(&self, line: &HourLine) -> String {
        let own = py_strip(&line.payroll_ref);
        if !own.is_empty() {
            return own.to_owned();
        }
        let fallback = self.fallback_to_code.unwrap_or(false);
        if fallback { py_strip(&line.resource_code).to_owned() } else { String::new() }
    }

    fn pay_code(&self, hour_type: &str) -> Option<&str> {
        self.pay_codes.get(hour_type).map(String::as_str).filter(|code| !py_strip(code).is_empty())
    }

    fn current_hours(&self, lines: &[&HourLine]) -> BTreeMap<Key, Decimal> {
        let mut out = BTreeMap::new();
        for line in lines.iter().filter(|line| self.usable(line)) {
            *out.entry(key_of(line)).or_insert(Decimal::ZERO) += signed(line);
        }
        out
    }

    /// A key of the period is exported when it never was. A key that was exported, of any date,
    /// gives a correction when its hours are no longer the sum of the earlier exports.
    fn plan(&self, lines: &[&HourLine], exported: &BTreeMap<Key, Decimal>, from: &str, to: &str) -> Vec<Row> {
        let current = self.current_hours(lines);
        let mut meta: BTreeMap<Key, &HourLine> = BTreeMap::new();
        for line in lines {
            meta.entry(key_of(line)).or_insert(line);
        }
        let keys: BTreeSet<&Key> = current.keys().chain(exported.keys()).collect();
        let mut rows = Vec::new();
        for key in keys {
            let before = cents(exported.get(key).copied().unwrap_or(Decimal::ZERO));
            let now = cents(current.get(key).copied().unwrap_or(Decimal::ZERO));
            let was_exported = exported.contains_key(key);
            let in_period = from <= key.1.as_str() && key.1.as_str() <= to;
            if (!was_exported && !in_period) || now == before {
                continue;
            }
            let line = meta.get(key).copied();
            rows.push(Row {
                key: key.clone(),
                worker_ref: line.map(|line| self.worker_ref(line)).unwrap_or_default(),
                worker_name: line.map(|line| line.worker_name.clone()).unwrap_or_default(),
                project_code: line.map(|line| line.project_code.clone()).unwrap_or_default(),
                hours: now - before,
                correction: was_exported,
            });
        }
        rows.sort_by(|a, b| {
            let of = |row: &Row| self.pay_code(&row.key.4).unwrap_or(&row.key.4).to_owned();
            (&a.worker_ref, &a.key.1, &a.project_code, &a.key.3, of(a)).cmp(&(
                &b.worker_ref,
                &b.key.1,
                &b.project_code,
                &b.key.3,
                of(b),
            ))
        });
        rows
    }

    fn check(&self, name: &str, lines: &[&HourLine], unapproved: &[String], overlapping: &[String]) -> Vec<Issue> {
        let mut issues = Vec::new();
        let live: Vec<&HourLine> = lines.iter().copied().filter(|line| self.usable(line)).collect();
        let shown = |line: &HourLine| or(Some(line.worker_name.as_str()), &line.resource_code).to_owned();

        let mut seen = BTreeSet::new();
        let mut missing: Vec<(&str, String)> = live
            .iter()
            .filter(|line| self.worker_ref(line).is_empty() && seen.insert(line.resource_id.as_str()))
            .map(|line| (line.resource_id.as_str(), shown(line)))
            .collect();
        missing.sort_by(|a, b| a.1.cmp(&b.1));
        for (resource, worker) in &missing {
            let message = format!("{worker} has no payroll reference; set it on the resource.");
            let params = [("worker", worker.as_str()), ("resource_id", *resource)];
            issues.push(issue("payexp.worker_without_ref", "error", message, &params));
        }

        let mut per_day: BTreeMap<(&str, &str), Decimal> = BTreeMap::new();
        let mut names: BTreeMap<&str, String> = BTreeMap::new();
        for line in &live {
            *per_day.entry((line.resource_id.as_str(), line.work_date.as_str())).or_insert(Decimal::ZERO) +=
                signed(line);
            names.insert(line.resource_id.as_str(), shown(line));
        }
        let name_of = |resource: &str| names.get(resource).cloned().unwrap_or_default();
        let mut days: Vec<(&(&str, &str), &Decimal)> = per_day.iter().collect();
        days.sort_by_key(|((resource, day), _)| (name_of(resource), *day));
        let threshold: Option<Decimal> = self.day_threshold.as_deref().and_then(|value| value.parse().ok());
        for ((resource, day), total) in days {
            let worker = name_of(resource);
            let hours = cents(*total).to_string();
            let params = [("worker", worker.as_str()), ("h", hours.as_str()), ("date", *day)];
            if *total > Decimal::from(24) {
                let message = format!("{worker} has {hours} h on {day} across projects.");
                issues.push(issue("payexp.day_over_24h", "error", message, &params));
            } else if threshold.is_some_and(|most| *total > most) {
                let message = format!("{worker} has {hours} h on {day}, above the profile threshold.");
                issues.push(issue("payexp.day_over_threshold", "warning", message, &params));
            }
        }

        let paid = self.columns.iter().any(|column| column.source == "pay_code");
        let kinds: BTreeSet<&str> = live.iter().map(|line| or(Some(line.hour_type.as_str()), "regular")).collect();
        for kind in kinds {
            if paid && self.pay_code(kind).is_none() {
                let message = format!("Hour type {kind} has no pay code in profile {name}.");
                issues.push(issue("payexp.hour_type_unmapped", "error", message, &[("t", kind), ("p", name)]));
            }
        }
        if live.iter().any(|line| py_strip(&line.cost_code).is_empty()) {
            let message = "Line without cost code exported under project only.".to_owned();
            issues.push(issue("payexp.cost_code_missing", "warning", message, &[]));
        }
        for reference in unapproved {
            let message = format!("Timesheet {reference} not approved; left out.");
            issues.push(issue("payexp.not_approved", "info", message, &[("ref", reference)]));
        }
        for run in overlapping {
            let message = format!("Period overlaps run {run}; only corrections will be added.");
            issues.push(issue("payexp.period_overlap", "warning", message, &[("r", run)]));
        }

        let mut by_day: BTreeMap<(String, String), Decimal> = BTreeMap::new();
        for ((resource, day, ..), hours) in self.current_hours(&live) {
            *by_day.entry((resource, day)).or_insert(Decimal::ZERO) += hours;
        }
        let mut below: Vec<(String, String)> =
            by_day.into_iter().filter(|(_, total)| *total < Decimal::ZERO).map(|(key, _)| key).collect();
        below.sort_by_key(|(resource, day)| (name_of(resource), day.clone()));
        for (resource, day) in below {
            let worker = names.get(resource.as_str()).cloned().unwrap_or_else(|| resource.clone());
            let message = format!("Net hours for {worker}/{day} below zero after reversals.");
            let params = [("worker", worker.as_str()), ("date", day.as_str())];
            issues.push(issue("payexp.negative_total", "error", message, &params));
        }
        issues
    }

    fn date(&self, day: &str) -> String {
        let (year, month, day) = (&day[..4], &day[5..7], &day[8..10]);
        or(self.date_format.as_deref(), "DD.MM.YYYY")
            .replace("YYYY", year)
            .replace("YY", &year[2..])
            .replace("MM", month)
            .replace("DD", day)
    }

    fn cell(&self, row: &Row, column: &Column) -> String {
        match column.source.as_str() {
            "" => column.constant.clone(),
            "worker_ref" => row.worker_ref.clone(),
            "worker_name" => row.worker_name.clone(),
            "date" => self.date(&row.key.1),
            "project_code" => row.project_code.clone(),
            "cost_code" => row.key.3.clone(),
            "hour_type" => row.key.4.clone(),
            "pay_code" => self.pay_code(&row.key.4).unwrap_or_default().to_owned(),
            "hours" => {
                let text = cents(row.hours).to_string();
                let mark = or(self.decimal.as_deref(), ",");
                if mark == "." { text } else { text.replace('.', mark) }
            }
            "correction" => {
                if row.correction {
                    "1".to_owned()
                } else {
                    String::new()
                }
            }
            _ => String::new(),
        }
    }

    /// The file: the header and the rows, with `?` for a letter its encoding lacks.
    pub(crate) fn file(&self, rows: &[Row]) -> Result<String, Stop> {
        let delimiter = or(self.delimiter.as_deref(), ";");
        let mut chars = delimiter.chars();
        let (Some(delimiter), None) = (chars.next(), chars.next()) else {
            return Err(Stop::Forward("a delimiter that is not one character"));
        };
        let mut text = String::new();
        let mut write = |cells: Vec<String>| {
            // A row of one empty cell is quoted, so it is not an empty line.
            if cells.len() == 1 && cells[0].is_empty() {
                text.push_str("\"\"");
            }
            for (at, cell) in cells.iter().enumerate() {
                if at > 0 {
                    text.push(delimiter);
                }
                if cell.contains([delimiter, '"', '\r', '\n']) {
                    text.push('"');
                    text.push_str(&cell.replace('"', "\"\""));
                    text.push('"');
                } else {
                    text.push_str(cell);
                }
            }
            text.push_str("\r\n");
        };
        if self.include_header.unwrap_or(true) {
            write(self.columns.iter().map(|column| column.header.clone()).collect());
        }
        for row in rows {
            write(self.columns.iter().map(|column| self.cell(row, column)).collect());
        }
        Ok(encoded(&text, self.encoding()))
    }

    pub(crate) fn encoding(&self) -> &str {
        self.encoding.as_deref().unwrap_or("utf-8")
    }
}

/// The letters of `cp1252` between 0x80 and 0x9F, and where each stands.
const HIGH: &str = "€‚ƒ„…†‡ˆ‰Š‹ŒŽ‘’“”•–—˜™š›œžŸ";
const HIGH_BYTES: [u8; 27] = [
    0x80, 0x82, 0x83, 0x84, 0x85, 0x86, 0x87, 0x88, 0x89, 0x8A, 0x8B, 0x8C, 0x8E, 0x91, 0x92, 0x93, 0x94, 0x95, 0x96,
    0x97, 0x98, 0x99, 0x9A, 0x9B, 0x9C, 0x9E, 0x9F,
];

/// `text.encode(encoding, errors="replace")`, or `None` for an encoding no layout can name.
pub(crate) fn bytes(text: &str, encoding: &str) -> Option<Vec<u8>> {
    let single = |c: char| {
        let high = || HIGH.chars().position(|known| known == c).map(|at| HIGH_BYTES[at]);
        let plain = u8::try_from(u32::from(c)).ok();
        match encoding {
            "latin-1" => plain,
            _ => plain.filter(|byte| !(0x80..0xA0).contains(byte)).or_else(high),
        }
    };
    match encoding {
        "utf-8" => Some(text.as_bytes().to_vec()),
        "utf-8-sig" => Some(["\u{feff}".as_bytes(), text.as_bytes()].concat()),
        "latin-1" | "cp1252" => Some(text.chars().map(|c| single(c).unwrap_or(b'?')).collect()),
        _ => None,
    }
}

/// What is left of the text after it is written in `encoding` with `?` for what it lacks.
fn encoded(text: &str, encoding: &str) -> String {
    let keep = |c: char| match encoding {
        "latin-1" => u32::from(c) <= 0xFF,
        "cp1252" => u32::from(c) < 0x80 || (0xA0..=0xFF).contains(&u32::from(c)) || HIGH.contains(c),
        _ => true,
    };
    text.chars().map(|c| if keep(c) { c } else { '?' }).collect()
}

/// `str.splitlines`.
fn split_lines(text: &str) -> Vec<String> {
    let ends = |c: char| {
        matches!(c, '\n' | '\r' | '\x0b' | '\x0c' | '\x1c' | '\x1d' | '\x1e' | '\u{85}' | '\u{2028}' | '\u{2029}')
    };
    let mut lines = Vec::new();
    let mut line = String::new();
    let mut chars = text.chars().peekable();
    while let Some(c) = chars.next() {
        if ends(c) {
            if c == '\r' && chars.peek() == Some(&'\n') {
                chars.next();
            }
            lines.push(std::mem::take(&mut line));
        } else {
            line.push(c);
        }
    }
    if !line.is_empty() {
        lines.push(line);
    }
    lines
}

#[derive(Serialize)]
struct Sample {
    worker_ref: String,
    worker_name: String,
    date: String,
    project_code: String,
    cost_code: String,
    hour_type: String,
    pay_code: String,
    hours: Decimal,
    correction: bool,
}

#[derive(Serialize)]
struct Preview<'a> {
    workers: usize,
    rows: usize,
    hours: Decimal,
    corrections: usize,
    issues: &'a [Issue],
    blocked: bool,
    overlapping_runs: &'a [String],
    sample: Vec<Sample>,
    preview_lines: Vec<String>,
}

/// `accessible_project_ids(live_only=True)`: what an administrator sees, or the projects the user
/// owns or reaches through a team or a company.
const LIVE: &str = "\
    SELECT p.id FROM oe_projects_project p WHERE p.status <> 'archived' AND ($1::bool OR p.owner_id = $2 \
        OR p.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                     WHERE m.user_id = $2) \
        OR COALESCE(p.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
           IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $2))";

const BASELINE: &str = "\
    SELECT resource_id, work_date::text AS day, project_id, COALESCE(cost_code, '') AS cost_code, \
           COALESCE(NULLIF(hour_type, ''), 'regular') AS hour_type, COALESCE(sum(hours), 0) AS hours \
      FROM oe_field_time_payroll_run_line WHERE project_id = ANY($1) \
     GROUP BY resource_id, work_date, project_id, cost_code, hour_type";

/// `$4` is the day a week starts on, Monday being 0, or null when the layout does not group by week.
const HOURS: &str = "\
    SELECT r.id AS resource_id, r.name AS worker_name, COALESCE(r.payroll_ref, '') AS payroll_ref, \
           r.code AS resource_code, s.date::text AS work_date, \
           (s.date + COALESCE((($4::int + 6 - (extract(isodow FROM s.date)::int - 1)) % 7), 0))::text AS period_date, \
           p.id AS project_id, COALESCE(NULLIF(p.project_code, ''), p.name) AS project_code, \
           COALESCE(l.cost_code, '') AS cost_code, COALESCE(NULLIF(l.hour_type, ''), 'regular') AS hour_type, \
           COALESCE(l.hours, 0) AS hours, s.reverses_id IS NOT NULL AS reversal, \
           COALESCE(l.is_daywork, false) AS is_daywork \
      FROM oe_field_time_line l JOIN oe_field_time_timesheet s ON s.id = l.timesheet_id \
      JOIN oe_resources_resource r ON r.id = l.resource_id \
      JOIN oe_projects_project p ON p.id = s.project_id \
     WHERE s.date >= $1::date AND s.date <= $2::date AND s.status IN ('approved', 'reversed') \
       AND s.project_id = ANY($3) \
     ORDER BY s.date, s.id, l.id";

const PENDING: &str = "\
    SELECT reference FROM oe_field_time_timesheet \
     WHERE date >= $1::date AND date <= $2::date AND status IN ('draft', 'submitted') AND project_id = ANY($3) \
       AND reference <> '' ORDER BY date, reference";

/// The query of the route, read before the permission is used.
pub(crate) fn query(ctx: &Ctx) -> Result<(), Stop> {
    ask::required(ask::id(ctx, "profile_id")?)?;
    ask::required(ask::day(ctx, "period_from")?)?;
    ask::required(ask::day(ctx, "period_to")?)?;
    if ctx.queries("project_id").into_iter().all(is_id) {
        Ok(())
    } else {
        Err(Stop::Forward("a project id in another spelling"))
    }
}

#[derive(FromRow)]
struct Baseline {
    resource_id: String,
    day: String,
    project_id: String,
    cost_code: String,
    hour_type: String,
    hours: Decimal,
}

/// What a run would hold, `PayrollService.plan`.
pub(crate) struct Plan {
    /// The projects it covers: the chosen ones, or every live one the user reaches.
    pub(crate) scope: Vec<String>,
    pub(crate) layout: Layout,
    pub(crate) rows: Vec<Row>,
    pub(crate) issues: Vec<Issue>,
    overlapping: Vec<String>,
}

impl Plan {
    pub(crate) fn workers(&self) -> usize {
        self.rows.iter().map(|row| row.key.0.as_str()).collect::<BTreeSet<_>>().len()
    }

    pub(crate) fn hours(&self) -> Decimal {
        self.rows.iter().fold(Decimal::ZERO, |sum, row| sum + row.hours)
    }

    pub(crate) fn corrections(&self) -> usize {
        self.rows.iter().filter(|row| row.correction).count()
    }

    pub(crate) fn blocked(&self) -> bool {
        self.issues.iter().any(|issue| issue.severity == "error")
    }
}

pub(crate) async fn plan(
    ctx: &Ctx,
    user: &Principal,
    profile: &str,
    (from, to): (&str, &str),
    chosen: Vec<String>,
) -> Result<Plan, Stop> {
    for project in &chosen {
        projects::check(&ctx.pool, project, user, Rule::Shared).await?;
    }
    let scope: Vec<String> = if chosen.is_empty() {
        sqlx::query_scalar(LIVE).bind(user.is_admin()).bind(&user.id).fetch_all(&ctx.pool).await.map_err(failed)?
    } else {
        chosen
    };
    let refused = |detail: &str| Stop::from(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail));
    let days: i32 = sqlx::query_scalar("SELECT $2::date - $1::date").bind(from).bind(to).fetch_one(&ctx.pool).await?;
    if days < 0 {
        return Err(refused("The period ends before it starts"));
    }
    if days > 400 {
        return Err(refused("The period is longer than 400 days"));
    }
    let stored: Option<(String, String)> =
        sqlx::query_as("SELECT name, config::text FROM oe_field_time_payroll_profile WHERE id = $1")
            .bind(profile)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let Some((name, config)) = stored else {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Export profile not found").into());
    };
    let layout: Layout = serde_json::from_str::<Value>(&config)
        .and_then(serde_json::from_value)
        .map_err(|_| Stop::Forward("a stored layout with other kinds of values"))?;

    let baseline: Vec<Baseline> = sqlx::query_as(BASELINE).bind(&scope).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut exported: BTreeMap<Key, Decimal> = BTreeMap::new();
    for row in baseline {
        let key = (row.resource_id, row.day, row.project_id, row.cost_code, row.hour_type);
        *exported.entry(key).or_insert(Decimal::ZERO) += row.hours;
    }
    let earliest = exported.keys().map(|key| key.1.as_str()).fold(from, |first, day| first.min(day));
    let week: Option<i32> = (layout.grouping.as_deref() == Some("week"))
        .then(|| i32::try_from(layout.week_start.unwrap_or(0).rem_euclid(7)).unwrap_or(0));
    let lines: Vec<HourLine> = sqlx::query_as(HOURS)
        .bind(earliest)
        .bind(to)
        .bind(&scope)
        .bind(week)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let pending: Vec<String> =
        sqlx::query_scalar(PENDING).bind(earliest).bind(to).bind(&scope).fetch_all(&ctx.pool).await.map_err(failed)?;
    let overlapping: Vec<i32> = sqlx::query_scalar(
        "SELECT number::int4 FROM oe_field_time_payroll_run \
          WHERE period_from <= $2::date AND period_to >= $1::date ORDER BY number",
    )
    .bind(from)
    .bind(to)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let overlapping: Vec<String> = overlapping.into_iter().map(|number| format!("R{number}")).collect();

    let all: Vec<&HourLine> = lines.iter().collect();
    let rows = layout.plan(&all, &exported, from, to);
    let in_period: Vec<&HourLine> =
        lines.iter().filter(|line| from <= line.work_date.as_str() && line.work_date.as_str() <= to).collect();
    let issues = layout.check(&name, &in_period, &pending, &overlapping);
    Ok(Plan { scope, layout, rows, issues, overlapping })
}

pub(crate) async fn preview(ctx: Ctx, user: Principal) -> Outcome {
    query(&ctx)?;
    let profile = ask::required(ctx.query("profile_id"))?;
    let from = ask::required(ctx.query("period_from"))?;
    let to = ask::required(ctx.query("period_to"))?;
    let chosen = ctx.queries("project_id").into_iter().map(str::to_owned).collect();
    let plan = plan(&ctx, &user, profile, (from, to), chosen).await?;
    let (rows, layout) = (&plan.rows, &plan.layout);
    let preview_lines = split_lines(&layout.file(&rows[..rows.len().min(3)])?);
    Reply::json(&Preview {
        workers: plan.workers(),
        rows: rows.len(),
        hours: plan.hours(),
        corrections: plan.corrections(),
        blocked: plan.blocked(),
        issues: &plan.issues,
        overlapping_runs: &plan.overlapping,
        sample: rows
            .iter()
            .take(SAMPLE)
            .map(|row| Sample {
                worker_ref: row.worker_ref.clone(),
                worker_name: row.worker_name.clone(),
                date: row.key.1.clone(),
                project_code: row.project_code.clone(),
                cost_code: row.key.3.clone(),
                hour_type: row.key.4.clone(),
                pay_code: layout.pay_code(&row.key.4).unwrap_or_default().to_owned(),
                hours: row.hours,
                correction: row.correction,
            })
            .collect(),
        preview_lines,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn line(resource: &str, day: &str, hours: &str, reversal: bool) -> HourLine {
        HourLine {
            resource_id: resource.into(),
            worker_name: resource.into(),
            payroll_ref: "7".into(),
            resource_code: String::new(),
            work_date: day.into(),
            period_date: day.into(),
            project_id: "p".into(),
            project_code: "P-1".into(),
            cost_code: " 01 ".into(),
            hour_type: "regular".into(),
            hours: hours.parse().unwrap(),
            reversal,
            is_daywork: false,
        }
    }

    fn layout() -> Layout {
        serde_json::from_value(serde_json::json!({
            "columns": [{"header": "Ref", "source": "worker_ref"}, {"header": "Hours;h", "source": "hours"},
                        {"header": "Date", "source": "date"}],
            "date_format": "DD.MM.YY",
        }))
        .unwrap()
    }

    #[test]
    fn a_reversal_after_an_export_is_a_correction() {
        let worked = [line("a", "2026-05-02", "8.00", false), line("a", "2026-05-02", "8.00", true)];
        let lines: Vec<&HourLine> = worked.iter().collect();
        let exported = BTreeMap::from([(key_of(&worked[0]), "8.00".parse().unwrap())]);
        let rows = layout().plan(&lines, &exported, "2026-06-01", "2026-06-30");
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0].hours.to_string(), "-8.00");
        assert!(rows[0].correction);
        assert_eq!(split_lines(&layout().file(&rows).unwrap()), ["Ref;\"Hours;h\";Date", "7;-8,00;02.05.26"]);
    }

    #[test]
    fn letters_an_encoding_lacks() {
        assert_eq!(encoded("Łódź €", "cp1252"), "?ód? €");
        assert_eq!(encoded("Łódź €", "latin-1"), "?ód? ?");
        assert_eq!(bytes("Łé€Ÿ", "cp1252").unwrap(), [b'?', 0xE9, 0x80, 0x9F]);
        assert_eq!(bytes("é€", "latin-1").unwrap(), [0xE9, b'?']);
        assert_eq!(bytes("a", "utf-8-sig").unwrap(), [0xEF, 0xBB, 0xBF, b'a']);
        assert_eq!(bytes("a", "utf-16"), None);
        assert_eq!(split_lines("a\r\nb\u{2028}c"), ["a", "b", "c"]);
    }
}
