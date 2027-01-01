//! One period with its lines: reading it, its band and tolerances, and the lines typed by hand.
//! Computing a volume, confirming a draft one, imports and claims stay with Python.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Outcome, Principal, Reply, Rule, RuleSet, Severity, State, Stop,
    Update, Written, ask,
    body::{id, one_of, text},
    moment, new_id,
    num::{Num, sure},
    projects,
    stored::{Id, failed},
    text::py_strip,
};
use serde::{Deserialize, Serialize};
use sqlx::PgConnection;

use crate::{
    Period, periods, rules,
    write::{UNIT_TYPES, column, done, float, owned, refuse},
};

pub(crate) fn declare(module: Module) -> Module {
    let read = Access::NoProject { permission: Some("survey.read"), reason: "the handler checks the project" };
    let write = Access::NoProject { permission: Some("survey.write"), reason: "the handler checks the project" };
    let period = "/api/v1/mine-survey/periods/{period_id}";
    let entry = "/api/v1/mine-survey/entries/{entry_id}";
    module
        .get("get_period", period, read, State::On, get_period)
        .write_body("update_period", Method::PATCH, period, write, State::On, update_period)
        .write("delete_period", Method::DELETE, period, write, State::On, delete_period)
        .write_body(
            "add_entry",
            Method::POST,
            "/api/v1/mine-survey/periods/{period_id}/entries",
            write,
            State::On,
            add_entry,
        )
        .write_body("update_entry", Method::PATCH, entry, write, State::On, update_entry)
        .write_body(
            "confirm_actual",
            Method::POST,
            "/api/v1/mine-survey/entries/{entry_id}/confirm-actual",
            write,
            State::On,
            confirm_actual,
        )
}

#[derive(Serialize)]
struct Actual {
    volume_id: Id,
    code: String,
    status: String,
    method: String,
    cell_size_m: Option<f64>,
    coverage_pct: f64,
    crs_epsg: Option<i32>,
    confirmed_by_name: String,
    confirmed_at: Option<String>,
}

/// `MaterialSplitOut`, read back from what the computation stored.
#[derive(Serialize, Deserialize)]
struct Split {
    parts: Vec<Part>,
    total_m3: f64,
    assigned_m3: f64,
    unassigned_m3: f64,
    coverage_pct: Option<f64>,
    tonnes: Option<f64>,
}

#[derive(Serialize, Deserialize)]
struct Part {
    material: String,
    name: String,
    volume_m3: f64,
    density_t_m3: Option<f64>,
    tonnes: Option<f64>,
}

#[derive(Serialize)]
struct Drive {
    faces: usize,
    advance_m: Option<f64>,
    profiles: usize,
    design_area_m2: Option<f64>,
    mean_actual_m2: Option<f64>,
    overbreak_pct: Option<f64>,
    excess_m3: Option<f64>,
    excess_t: Option<f64>,
    under_count: usize,
}

#[derive(Serialize)]
pub(crate) struct Finding {
    rule_id: String,
    severity: Severity,
    message: String,
    suggestion: String,
    element_ref: String,
}

#[derive(Serialize)]
struct Line {
    id: Id,
    period_id: Id,
    unit_id: Id,
    unit_code: String,
    unit_name: String,
    unit_type: String,
    underground: bool,
    plan_m3: f64,
    plan_t: Option<f64>,
    plan_advance_m: Option<f64>,
    actual_advance_m: Option<f64>,
    advance_pct: Option<f64>,
    density_t_m3: Option<f64>,
    actual_m3: Option<f64>,
    actual: Option<Actual>,
    compliance_pct: Option<f64>,
    survey_t: Option<f64>,
    truck_loads: i32,
    truck_t: Option<f64>,
    truck_factor_pct: Option<f64>,
    truck_source: String,
    claim_entry_id: Option<Id>,
    claimed_m3: Option<f64>,
    claimed_by_name: String,
    claimed_at: Option<String>,
    note: String,
    findings: Vec<Finding>,
    truck_ratio_pct: Option<f64>,
    material_split: Option<Split>,
    drive: Option<Drive>,
}

/// One line with its unit and the limits of its period. Numbers come as text, to be counted exactly.
#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    period_id: Id,
    unit_id: Id,
    unit_code: String,
    unit_name: String,
    unit_type: String,
    unit_density: Option<String>,
    design_from: Option<String>,
    design_to: Option<String>,
    design_area: Option<String>,
    band_lo: Option<f64>,
    band_hi: Option<f64>,
    truck_tolerance: Option<f64>,
    overbreak_tol: Option<String>,
    plan_m3: String,
    plan_t: Option<String>,
    plan_advance: Option<String>,
    actual_advance: Option<String>,
    density: Option<String>,
    actual_volume_id: Option<String>,
    truck_loads: i32,
    truck_t: Option<String>,
    truck_source: String,
    claim_entry_id: Option<Id>,
    claimed_m3: Option<f64>,
    claimed_by_name: String,
    claimed_at: Option<String>,
    note: String,
    split: Option<String>,
}

macro_rules! lines {
    ($clause:literal) => {
        concat!(
            "SELECT e.id, e.period_id, e.unit_id, u.code AS unit_code, u.name AS unit_name, u.unit_type, ",
            "u.density_t_m3::text AS unit_density, u.design_ch_from_m::text AS design_from, ",
            "u.design_ch_to_m::text AS design_to, u.design_area_m2::text AS design_area, ",
            "p.band_lo_pct::float8 AS band_lo, p.band_hi_pct::float8 AS band_hi, ",
            "p.truck_tolerance_pct::float8 AS truck_tolerance, p.overbreak_tol_pct::text AS overbreak_tol, ",
            "e.plan_m3::text AS plan_m3, e.plan_t::text AS plan_t, e.plan_advance_m::text AS plan_advance, ",
            "e.actual_advance_m::text AS actual_advance, e.density_t_m3::text AS density, e.actual_volume_id, ",
            "e.truck_loads, e.truck_t::text AS truck_t, e.truck_source, e.claim_entry_id, ",
            "e.claimed_m3::float8 AS claimed_m3, e.claimed_by_name, ",
            moment!("e.claimed_at"),
            " AS claimed_at, e.note, (e.details -> 'material_split')::text AS split ",
            "FROM oe_mine_period_entry e JOIN oe_mine_unit u ON u.id = e.unit_id ",
            "JOIN oe_mine_period p ON p.id = e.period_id WHERE ",
            $clause
        )
    };
}

#[derive(sqlx::FromRow)]
struct Volume {
    volume_id: Id,
    code: String,
    status: String,
    method: String,
    cell_size_m: Option<f64>,
    coverage_pct: f64,
    crs_epsg: Option<i32>,
    confirmed_by_name: String,
    confirmed_at: Option<String>,
    cut: Option<String>,
}

const VOLUME: &str = concat!(
    "SELECT v.id AS volume_id, v.code, v.status, v.method, v.cell_size_m::float8 AS cell_size_m, ",
    "v.coverage_pct::float8 AS coverage_pct, v.crs_epsg, v.confirmed_by_name, ",
    moment!("v.confirmed_at"),
    " AS confirmed_at, v.cut_m3::text AS cut FROM oe_survey_volume v WHERE v.id = $1"
);

fn number(text: Option<&str>) -> Result<Option<Num>, Stop> {
    let Some(text) = text else { return Ok(None) };
    Num::read(text)?.map(Some).ok_or(Stop::Forward("a stored number of another shape"))
}

fn shown(value: Option<Num>) -> Result<Option<f64>, Stop> {
    value.map(|value| sure(value.float()?)).transpose()
}

/// `quantize(0.01)` of `part / whole * 100`, none unless the whole is above zero.
fn percent(part: Option<Num>, whole: Option<Num>) -> Result<Option<Num>, Stop> {
    let (Some(part), Some(whole)) = (part, whole) else { return Ok(None) };
    if whole.compare(Num::ZERO)?.is_le() {
        return Ok(None);
    }
    Ok(Some(part.over(whole)?.times(Num::HUNDRED)?.round(2)?))
}

/// `truck_factor_pct` of `calc.py`
fn factor(truck: Option<Num>, survey: Option<Num>) -> Result<Option<Num>, Stop> {
    let (Some(truck), Some(survey)) = (truck, survey) else { return Ok(None) };
    percent(Some(truck.minus(survey)?), Some(survey))
}

/// `survey_tonnes` of `calc.py`
fn tonnes(volume: Option<Num>, density: Option<Num>) -> Result<Option<Num>, Stop> {
    let (Some(volume), Some(density)) = (volume, density) else { return Ok(None) };
    Ok(Some(volume.round(3)?.times(density)?.round(2)?))
}

fn smallest_and_largest(values: &[Num]) -> Result<Option<(Num, Num)>, Stop> {
    let Some(&first) = values.first() else { return Ok(None) };
    let (mut low, mut high) = (first, first);
    for &value in values {
        if value.compare(low)?.is_lt() {
            low = value;
        }
        if value.compare(high)?.is_gt() {
            high = value;
        }
    }
    Ok(Some((low, high)))
}

struct Profiles {
    mean: Num,
    overbreak: Num,
    under: usize,
}

/// `drive_profiles` of `calc.py`, without the volumes.
fn profiled(design: Num, areas: &[Num], under_tolerance: Option<Num>) -> Result<Option<Profiles>, Stop> {
    if areas.is_empty() || design.compare(Num::ZERO)?.is_le() {
        return Ok(None);
    }
    let mut sum = Num::ZERO;
    for &area in areas {
        sum = sum.plus(area)?;
    }
    let count = Num::new(areas.len() as u128, 0);
    let mean = sum.over(count)?;
    let overbreak = mean.minus(design)?.over(design)?.times(Num::HUNDRED)?.round(2)?;
    let tolerance = under_tolerance.unwrap_or(Num::ZERO);
    let mut under = 0;
    for &area in areas {
        if design.minus(area)?.over(design)?.times(Num::HUNDRED)?.compare(tolerance)?.is_gt() {
            under += 1;
        }
    }
    Ok(Some(Profiles { mean, overbreak, under }))
}

/// The drive of a unit in a period: what the line shows of it and what its rules look at.
async fn driven(db: &mut PgConnection, row: &Row) -> Result<(Drive, rules::Drive), Stop> {
    let faces: Vec<String> = sqlx::query_scalar(
        "SELECT chainage_m::text FROM oe_mine_drive_face WHERE unit_id = $1 AND period_id = $2 ORDER BY chainage_m",
    )
    .bind(&row.unit_id.0)
    .bind(&row.period_id.0)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let found: Vec<(String, String)> = sqlx::query_as(
        "SELECT chainage_m::text, actual_area_m2::text FROM oe_mine_drive_profile \
         WHERE unit_id = $1 AND period_id = $2 ORDER BY chainage_m",
    )
    .bind(&row.unit_id.0)
    .bind(&row.period_id.0)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let read = |text: &str| -> Result<Num, Stop> {
        number(Some(text))?.ok_or(Stop::Forward("a stored number of another shape"))
    };
    let at = faces.iter().map(|text| read(text)).collect::<Result<Vec<_>, _>>()?;
    let chainages = found.iter().map(|(at, _)| read(at)).collect::<Result<Vec<_>, _>>()?;
    let areas = found.iter().map(|(_, area)| read(area)).collect::<Result<Vec<_>, _>>()?;
    let advance = match smallest_and_largest(&at)? {
        Some((low, high)) if at.len() > 1 => Some(high.minus(low)?.round(2)?),
        _ => None,
    };
    let design = number(row.design_area.as_deref())?;
    let tolerance = number(row.overbreak_tol.as_deref())?;
    let designed = design.filter(|design| !design.is_zero());
    let mut drive = Drive {
        faces: faces.len(),
        advance_m: shown(advance)?,
        profiles: found.len(),
        design_area_m2: shown(design)?,
        mean_actual_m2: None,
        overbreak_pct: None,
        excess_m3: None,
        excess_t: None,
        under_count: 0,
    };
    if let (Some(design), Some((low, high))) = (designed, smallest_and_largest(&chainages)?)
        && let Some(profiles) = profiled(design, &areas, None)?
    {
        let length = match advance {
            Some(advance) => advance,
            None => high.minus(low)?,
        };
        let excess = profiles.mean.minus(design)?.times(length)?.round(3)?;
        drive.mean_actual_m2 = shown(Some(profiles.mean.round(3)?))?;
        drive.overbreak_pct = shown(Some(profiles.overbreak))?;
        drive.excess_m3 = shown(Some(excess))?;
        drive.excess_t = shown(tonnes(Some(excess), number(row.unit_density.as_deref())?)?)?;
        drive.under_count = profiles.under;
    }
    let mut outside = Vec::new();
    if let (Some(from), Some(to)) = (number(row.design_from.as_deref())?, number(row.design_to.as_deref())?) {
        let (low, high) = if from.compare(to)?.is_le() { (from, to) } else { (to, from) };
        for &chainage in &chainages {
            if chainage.compare(low)?.is_lt() || chainage.compare(high)?.is_gt() {
                outside.push(sure(chainage.float()?)?);
            }
        }
    }
    let mut judged = rules::Drive { tolerance_pct: shown(tolerance)?, overbreak_pct: None, under_count: 0, outside };
    if let Some(design) = designed
        && let Some(profiles) = profiled(design, &areas, tolerance)?
    {
        judged.overbreak_pct = shown(Some(profiles.overbreak))?;
        judged.under_count = if tolerance.is_some() { profiles.under } else { 0 };
    }
    Ok((drive, judged))
}

/// `_entry_out`
async fn line(ctx: &Ctx, db: &mut PgConnection, row: Row, locale: &str) -> Result<Line, Stop> {
    let volume: Option<Volume> = match &row.actual_volume_id {
        Some(volume) => sqlx::query_as(VOLUME).bind(volume).fetch_optional(&mut *db).await.map_err(failed)?,
        None => None,
    };
    let split: Option<Split> = match row.split.as_deref().filter(|split| *split != "null" && volume.is_some()) {
        Some(split) => {
            Some(serde_json::from_str(split).map_err(|_| Stop::Forward("a material split of another shape"))?)
        }
        None => None,
    };
    let actual = number(volume.as_ref().and_then(|volume| volume.cut.as_deref()))?;
    let plan = number(Some(&row.plan_m3))?;
    let survey = match split.as_ref().and_then(|split| split.tonnes) {
        Some(tonnes) => Some(Num::of_float(tonnes)?),
        None => tonnes(actual, number(row.density.as_deref())?)?,
    };
    let truck = number(row.truck_t.as_deref())?;
    let compliance = percent(actual, plan)?;
    let factor = factor(truck, survey)?;
    let underground = matches!(row.unit_type.as_str(), "stope" | "drive");
    let (drive, subject_drive) = if underground {
        let (drive, subject_drive) = driven(db, &row).await?;
        (Some(drive), Some(subject_drive))
    } else {
        (None, None)
    };
    let subject = rules::Subject {
        unit: row.unit_name.clone(),
        compliance_pct: shown(compliance)?,
        band_lo: row.band_lo,
        band_hi: row.band_hi,
        truck_factor_pct: shown(factor)?,
        truck_tolerance_pct: row.truck_tolerance,
        material_coverage_pct: split.as_ref().filter(|split| !split.parts.is_empty()).and_then(|s| s.coverage_pct),
        drive: subject_drive,
    };
    let findings = judged(ctx, locale, &rules::RULES, &subject)?;
    let actual_advance = number(row.actual_advance.as_deref())?;
    let plan_advance = number(row.plan_advance.as_deref())?;
    Ok(Line {
        id: row.id,
        period_id: row.period_id,
        unit_id: row.unit_id,
        unit_code: row.unit_code,
        unit_name: row.unit_name,
        unit_type: row.unit_type,
        underground,
        plan_m3: sure(plan.ok_or(Stop::Forward("a line without a planned volume"))?.float()?)?,
        plan_t: shown(number(row.plan_t.as_deref())?)?,
        plan_advance_m: shown(plan_advance)?,
        actual_advance_m: shown(actual_advance)?,
        advance_pct: shown(percent(actual_advance, plan_advance)?)?,
        density_t_m3: shown(number(row.density.as_deref())?)?,
        actual_m3: shown(actual)?,
        actual: volume.map(|volume| Actual {
            volume_id: volume.volume_id,
            code: volume.code,
            status: volume.status,
            method: volume.method,
            cell_size_m: volume.cell_size_m,
            coverage_pct: volume.coverage_pct,
            crs_epsg: volume.crs_epsg,
            confirmed_by_name: volume.confirmed_by_name,
            confirmed_at: volume.confirmed_at,
        }),
        compliance_pct: shown(compliance)?,
        survey_t: shown(survey)?,
        truck_loads: row.truck_loads,
        truck_t: shown(truck)?,
        truck_factor_pct: shown(factor)?,
        truck_source: row.truck_source,
        claim_entry_id: row.claim_entry_id,
        claimed_m3: row.claimed_m3,
        claimed_by_name: row.claimed_by_name,
        claimed_at: row.claimed_at,
        note: row.note,
        findings,
        truck_ratio_pct: shown(percent(truck, survey)?)?,
        material_split: split,
        drive,
    })
}

async fn line_of(ctx: &Ctx, db: &mut PgConnection, id: &str, locale: &str) -> Result<Line, Stop> {
    let row: Row = sqlx::query_as(lines!("e.id = $1")).bind(id).fetch_one(&mut *db).await.map_err(failed)?;
    line(ctx, db, row, locale).await
}

/// `_findings`: what `set` finds against `subject`, as the API shows it.
pub(crate) fn judged<S>(ctx: &Ctx, locale: &str, set: &RuleSet<S>, subject: &S) -> Result<Vec<Finding>, Stop> {
    let findings = set.report(ctx, locale, subject)?.into_iter().map(|finding| Finding {
        rule_id: finding.rule_id,
        severity: finding.severity,
        message: finding.message,
        suggestion: finding.suggestion.unwrap_or_default(),
        element_ref: finding.element_ref,
    });
    Ok(findings.collect())
}

fn locale(ctx: &Ctx) -> Result<&str, Stop> {
    Ok(ask::text(ctx, "locale", 0, 10)?.unwrap_or("en"))
}

#[derive(Serialize)]
struct Totals {
    plan_m3: f64,
    actual_m3: Option<f64>,
    compliance_pct: Option<f64>,
    survey_t: Option<f64>,
    truck_t: Option<f64>,
    truck_factor_pct: Option<f64>,
    units: usize,
}

/// The sum of the answered figures, each read back as Python reads a float; none of none.
fn sum(values: impl Iterator<Item = f64>) -> Result<Option<Num>, Stop> {
    let mut sum = None;
    for value in values {
        sum = Some(sum.unwrap_or(Num::ZERO).plus(Num::of_float(value)?)?);
    }
    Ok(sum)
}

fn totals(lines: &[Line]) -> Result<Totals, Stop> {
    let measured = lines.iter().filter(|line| line.actual_m3.is_some());
    let actual = sum(measured.clone().filter_map(|line| line.actual_m3))?;
    let planned = sum(measured.map(|line| line.plan_m3))?.unwrap_or(Num::ZERO);
    let both = lines.iter().filter(|line| line.truck_t.is_some() && line.survey_t.is_some());
    let truck = sum(both.clone().filter_map(|line| line.truck_t))?;
    let surveyed = sum(both.filter_map(|line| line.survey_t))?.unwrap_or(Num::ZERO);
    Ok(Totals {
        plan_m3: sure(sum(lines.iter().map(|line| line.plan_m3))?.unwrap_or(Num::ZERO).float()?)?,
        actual_m3: shown(actual)?,
        compliance_pct: shown(percent(actual, Some(planned))?)?,
        survey_t: shown(sum(lines.iter().filter_map(|line| line.survey_t))?)?,
        truck_t: shown(truck)?,
        truck_factor_pct: shown(factor(truck, Some(surveyed))?)?,
        units: lines.len(),
    })
}

#[derive(Serialize)]
struct Detail {
    #[serde(flatten)]
    period: Period,
    entries: Vec<Line>,
    totals: Totals,
}

async fn get_period(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("period_id")?;
    let locale = locale(&ctx)?;
    let mut db = ctx.pool.acquire().await?;
    let period: Option<Period> =
        sqlx::query_as(periods!("p.id = $1")).bind(id).fetch_optional(&mut *db).await.map_err(failed)?;
    let period = period.ok_or_else(|| refuse(StatusCode::NOT_FOUND, "Period not found"))?;
    projects::check(&ctx.pool, &period.project_id.0, &user, Rule::Shared).await?;
    let rows: Vec<Row> =
        sqlx::query_as(lines!("e.period_id = $1 AND u.project_id = p.project_id ORDER BY e.created_at"))
            .bind(id)
            .fetch_all(&mut *db)
            .await
            .map_err(failed)?;
    let mut entries = Vec::with_capacity(rows.len());
    for row in rows {
        entries.push(line(&ctx, &mut db, row, locale).await?);
    }
    let totals = totals(&entries)?;
    Reply::json(&Detail { period, entries, totals })
}

async fn period_of(ctx: &Ctx, user: &Principal, change: &mut Change, sql: &'static str) -> Result<String, Stop> {
    owned(ctx, user, change, sql, ctx.id("period_id")?, "Period not found").await
}

struct PeriodPatch {
    /// Each sent one with its value, which may be `null`.
    lo: Option<Option<f64>>,
    hi: Option<Option<f64>>,
    truck: Option<Option<f64>>,
    overbreak: Option<Option<f64>>,
    profile_label: Option<String>,
    note: Option<String>,
}

impl Input for PeriodPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            lo: fields.get("band_lo_pct", float(1000.0, false))?.sent(),
            hi: fields.get("band_hi_pct", float(1000.0, false))?.sent(),
            truck: fields.get("truck_tolerance_pct", float(100.0, false))?.sent(),
            overbreak: fields.get("overbreak_tol_pct", float(100.0, false))?.sent(),
            profile_label: fields.get("profile_label", text(0, 120))?.optional(),
            note: fields.get("note", text(0, 2000))?.optional(),
        })
    }
}

#[derive(sqlx::FromRow)]
struct HeldPeriod {
    lo: Option<String>,
    hi: Option<String>,
    truck: Option<String>,
    overbreak: Option<String>,
    profile_label: String,
    note: String,
}

async fn update_period(ctx: Ctx, user: Principal, new: PeriodPatch, mut change: Change) -> Result<Written, Stop> {
    let sql = "SELECT project_id FROM oe_mine_period WHERE id = $1 FOR NO KEY UPDATE";
    period_of(&ctx, &user, &mut change, sql).await?;
    let id = ctx.id("period_id")?;
    let old: HeldPeriod = sqlx::query_as(
        "SELECT band_lo_pct::text AS lo, band_hi_pct::text AS hi, truck_tolerance_pct::text AS truck, \
         overbreak_tol_pct::text AS overbreak, profile_label, note FROM oe_mine_period WHERE id = $1",
    )
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let mut update = Update::new("oe_mine_period");
    let mut put = |name: &'static str, value: Option<f64>, held: &Option<String>| -> Result<(), Stop> {
        let value = column(value, 2)?;
        if value != *held {
            update.put(name, value, "::text::numeric");
        }
        Ok(())
    };
    if new.lo.is_some() || new.hi.is_some() {
        let kept = |held: &Option<String>| -> Result<Option<f64>, Stop> { shown(number(held.as_deref())?) };
        let lo = match new.lo {
            Some(sent) => sent,
            None => kept(&old.lo)?,
        };
        let hi = match new.hi {
            Some(sent) => sent,
            None => kept(&old.hi)?,
        };
        if lo.is_none() != hi.is_none() || lo.zip(hi).is_some_and(|(lo, hi)| lo > hi) {
            let text = "Set both ends of the compliance band, lower end first, or neither";
            return Err(refuse(StatusCode::UNPROCESSABLE_ENTITY, text));
        }
        put("band_lo_pct", lo, &old.lo)?;
        put("band_hi_pct", hi, &old.hi)?;
    }
    if let Some(truck) = new.truck {
        put("truck_tolerance_pct", truck, &old.truck)?;
    }
    if let Some(overbreak) = new.overbreak {
        put("overbreak_tol_pct", overbreak, &old.overbreak)?;
    }
    if let Some(label) = &new.profile_label {
        update.set("profile_label", &old.profile_label, py_strip(label).to_owned());
    }
    if let Some(note) = new.note {
        update.set("note", &old.note, note);
    }
    update.run(id, change.db()).await?;
    let shown: Period = sqlx::query_as(periods!("p.id = $1")).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&shown)?;
    done(change, reply)
}

async fn delete_period(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let sql = "SELECT project_id FROM oe_mine_period WHERE id = $1 FOR UPDATE";
    period_of(&ctx, &user, &mut change, sql).await?;
    let id = ctx.id("period_id")?;
    let claimed: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_mine_period_entry WHERE period_id = $1 AND claim_entry_id IS NOT NULL)",
    )
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    if claimed {
        return Err(refuse(StatusCode::CONFLICT, "A line of this period is on a progress claim"));
    }
    sqlx::query("DELETE FROM oe_mine_period WHERE id = $1").bind(id).execute(change.db()).await.map_err(failed)?;
    done(change, Reply::empty())
}

struct NewLine {
    unit_id: Option<String>,
    unit_name: String,
    plan_m3: f64,
    plan_t: Option<f64>,
    plan_advance: Option<f64>,
    density: Option<f64>,
}

impl Input for NewLine {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let new = Self {
            unit_id: fields.get("unit_id", id)?.optional(),
            unit_name: fields.get("unit_name", text(0, 255))?.or(String::new())?,
            plan_m3: fields.get("plan_m3", float(1e10, false))?.required()?,
            plan_t: fields.get("plan_t", float(1e11, false))?.optional(),
            plan_advance: fields.get("plan_advance_m", float(1e7, false))?.optional(),
            density: fields.get("density_t_m3", float(30.0, true))?.optional(),
        };
        // Only the type of a unit made on the way needs it, and that is Python's.
        fields.get("unit_type", one_of(&UNIT_TYPES))?.or("bench".to_owned())?;
        if new.unit_id.is_none() && py_strip(&new.unit_name).is_empty() {
            return Err(Stop::Forward("a line without a unit"));
        }
        Ok(new)
    }
}

async fn add_entry(ctx: Ctx, user: Principal, new: NewLine, mut change: Change) -> Result<Written, Stop> {
    let sql = "SELECT project_id FROM oe_mine_period WHERE id = $1 FOR NO KEY UPDATE";
    let project = period_of(&ctx, &user, &mut change, sql).await?;
    let period = ctx.id("period_id")?;
    let locale = locale(&ctx)?;
    let (unit, unit_density): (String, Option<String>) = if let Some(unit) = &new.unit_id {
        sqlx::query_as("SELECT id, density_t_m3::text FROM oe_mine_unit WHERE id = $1 AND project_id = $2")
            .bind(unit)
            .bind(&project)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?
            .ok_or_else(|| refuse(StatusCode::NOT_FOUND, "Unit not found"))?
    } else {
        sqlx::query_as(
            "SELECT id, density_t_m3::text FROM oe_mine_unit WHERE project_id = $1 AND lower(name) = $2 LIMIT 1",
        )
        .bind(&project)
        .bind(py_strip(&new.unit_name).to_lowercase())
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or(Stop::Forward("a unit made on the way, with its audit row"))?
    };
    let there: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_mine_period_entry WHERE period_id = $1 AND unit_id = $2)")
            .bind(period)
            .bind(&unit)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    if there {
        return Err(refuse(StatusCode::CONFLICT, "This unit already has a line in the period"));
    }
    let density = match new.density {
        Some(density) => Some(density),
        None => shown(number(unit_density.as_deref())?)?,
    };
    let plan_t = match (new.plan_t, density) {
        (None, Some(density)) => shown(tonnes(Some(Num::of_float(new.plan_m3)?), Some(Num::of_float(density)?))?)?,
        (plan_t, _) => plan_t,
    };
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_mine_period_entry (id, created_at, updated_at, project_id, period_id, unit_id, plan_m3, \
         plan_t, plan_advance_m, density_t_m3, truck_loads, truck_source, claimed_by_name, note, details, \
         created_by) SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6::text::numeric, $7::text::numeric, \
         $8::text::numeric, 0, '', '', '', '{}'::json, $9 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&project)
    .bind(period)
    .bind(&unit)
    .bind(column(Some(new.plan_m3), 3)?)
    .bind(column(plan_t, 2)?)
    .bind(column(new.plan_advance, 2)?)
    .bind(column(density, 4)?)
    .bind(&user.id)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&line_of(&ctx, change.db(), &id, locale).await?)?;
    done(change, reply.created())
}

/// The id of the line in the path, locked, and whether it is on a claim.
async fn entry_of(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, bool), Stop> {
    let id = ctx.id("entry_id")?;
    let sql = "SELECT project_id FROM oe_mine_period_entry WHERE id = $1 FOR NO KEY UPDATE";
    owned(ctx, user, change, sql, id, "Line not found").await?;
    let claimed: bool = sqlx::query_scalar("SELECT claim_entry_id IS NOT NULL FROM oe_mine_period_entry WHERE id = $1")
        .bind(id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    Ok((id.to_owned(), claimed))
}

struct LinePatch {
    plan_m3: Option<f64>,
    /// Each sent one with its value, which may be `null`.
    others: [Option<Option<f64>>; 4],
    note: Option<String>,
}

const OTHERS: [(&str, u32); 4] = [("plan_t", 2), ("plan_advance_m", 2), ("actual_advance_m", 2), ("density_t_m3", 4)];

impl Input for LinePatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            plan_m3: fields.get("plan_m3", float(1e10, false))?.optional(),
            others: [
                fields.get("plan_t", float(1e11, false))?.sent(),
                fields.get("plan_advance_m", float(1e7, false))?.sent(),
                fields.get("actual_advance_m", float(1e7, false))?.sent(),
                fields.get("density_t_m3", float(30.0, true))?.sent(),
            ],
            note: fields.get("note", text(0, 2000))?.optional(),
        })
    }
}

#[derive(sqlx::FromRow)]
struct HeldLine {
    plan_m3: String,
    plan_t: Option<String>,
    plan_advance_m: Option<String>,
    actual_advance_m: Option<String>,
    density_t_m3: Option<String>,
    note: String,
}

async fn update_entry(ctx: Ctx, user: Principal, new: LinePatch, mut change: Change) -> Result<Written, Stop> {
    let (id, claimed) = entry_of(&ctx, &user, &mut change).await?;
    if claimed {
        return Err(refuse(StatusCode::CONFLICT, "The line is on a progress claim and is locked"));
    }
    let locale = locale(&ctx)?;
    let old: HeldLine = sqlx::query_as(
        "SELECT plan_m3::text AS plan_m3, plan_t::text AS plan_t, plan_advance_m::text AS plan_advance_m, \
         actual_advance_m::text AS actual_advance_m, density_t_m3::text AS density_t_m3, note \
         FROM oe_mine_period_entry WHERE id = $1",
    )
    .bind(&id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let mut update = Update::new("oe_mine_period_entry");
    if let Some(plan) = column(new.plan_m3, 3)?
        && plan != old.plan_m3
    {
        update.put("plan_m3", plan, "::text::numeric");
    }
    let held = [old.plan_t, old.plan_advance_m, old.actual_advance_m, old.density_t_m3];
    for (((name, places), sent), held) in OTHERS.into_iter().zip(new.others).zip(held) {
        let Some(sent) = sent else { continue };
        let value = column(sent, places)?;
        if value != held {
            update.put(name, value, "::text::numeric");
        }
    }
    if let Some(note) = new.note {
        update.set("note", &old.note, note);
    }
    update.run(&id, change.db()).await?;
    let reply = Reply::json(&line_of(&ctx, change.db(), &id, locale).await?)?;
    done(change, reply)
}

struct Acknowledged;

impl Input for Acknowledged {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // Only confirming a draft looks at them, and that is Python's; anything but an empty list goes there.
        let empty = |value: &serde_json::Value| value.as_array().filter(|list| list.is_empty()).map(|_| ());
        fields.get("acknowledge", empty)?.or(())?;
        Ok(Self)
    }
}

/// A line whose volume is confirmed already is only answered again.
async fn confirm_actual(ctx: Ctx, user: Principal, _: Acknowledged, mut change: Change) -> Result<Written, Stop> {
    if !ctx.holds(&user, "survey.confirm")? {
        return Err(Stop::Forward("who may confirm is for Python to say"));
    }
    let (id, _) = entry_of(&ctx, &user, &mut change).await?;
    let locale = locale(&ctx)?;
    let status: Option<String> = sqlx::query_scalar(
        "SELECT v.status FROM oe_mine_period_entry e JOIN oe_survey_volume v ON v.id = e.actual_volume_id \
         WHERE e.id = $1",
    )
    .bind(&id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    match status.as_deref() {
        None => return Err(refuse(StatusCode::UNPROCESSABLE_ENTITY, "Compute the actual first")),
        Some("draft") => return Err(Stop::Forward("confirming a volume")),
        Some(_) => {}
    }
    let reply = Reply::json(&line_of(&ctx, change.db(), &id, locale).await?)?;
    done(change, reply)
}
