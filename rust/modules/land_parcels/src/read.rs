//! The parcel schedule as `service.py` builds it: every answer runs the checks over the live parcels.

use std::collections::{BTreeSet, HashMap};

use oe_core::{
    Ctx, Finding, Principal, Reply, Rule, Severity, Stop, markets, moment,
    num::{Num, Plain},
    projects,
    stored::{Id, failed, plain},
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::{AssertSqlSafe, FromRow, PgConnection, PgExecutor};

use crate::{
    Right,
    profiles::{AREA_DECIMALS, Mark, Profile, corner_limit, profile_for},
    rules::{self, RULES},
};

const MISSING: Stop = Stop::Forward("Python words this refusal");
const UNREADABLE: Stop = Stop::Forward("a stored parcel value that Python reads");

#[derive(Debug, FromRow)]
pub(crate) struct Parcel {
    pub id: Id,
    pub project_id: Id,
    pub parcel_ref: String,
    name: String,
    pub status: String,
    legal_area: Option<Num>,
    computed_area: Option<Num>,
    ring_closed: bool,
    epsg: Option<i32>,
    acquisition_cost: Option<Num>,
    currency: String,
    acquired_on: Option<String>,
    note: String,
    source: String,
    source_filename: String,
    boq_position_id: Option<Id>,
    sent_at: Option<String>,
    parent_ids: Option<String>,
    pub superseded: bool,
}

#[derive(Debug, FromRow)]
pub(crate) struct Point {
    parcel_id: Id,
    seq: i32,
    pub label: String,
    pub e: Num,
    pub n: Num,
    pub mark: String,
    pub accuracy_m: Option<Num>,
    pub corner_status: String,
    accuracy_class: String,
}

const PARCEL: &str = concat!(
    "SELECT id, project_id, parcel_ref, name, status, legal_area::text AS legal_area, \
     computed_area::text AS computed_area, ring_closed, epsg, acquisition_cost::text AS acquisition_cost, currency, acquired_on::text AS acquired_on, note, source, source_filename, boq_position_id, ",
    moment!("sent_at"),
    " AS sent_at, parent_ids::text AS parent_ids, superseded FROM oe_land_parcel "
);

/// What the answers about the parcels of one project are made of.
pub(crate) struct Register {
    /// Also the replaced ones, which the checks leave out.
    pub parcels: Vec<Parcel>,
    points: HashMap<String, Vec<Point>>,
    pub profile: Profile,
    markets: Vec<String>,
    area_pct: Num,
    gap_m: Num,
    zones: Vec<Vec<(f64, f64)>>,
    pub currency: String,
}

/// A ring as `validators._ring` reads it: pairs of numbers.
pub(crate) fn ring(stored: &str) -> Result<Vec<(f64, f64)>, Stop> {
    let points: Option<Vec<(f64, f64)>> = serde_json::from_str(stored).map_err(|_| UNREADABLE)?;
    let points = points.unwrap_or_default();
    if !points.iter().all(|(e, n)| plain(*e) && plain(*n)) {
        return Err(Stop::Forward("a fraction that Python may write in another form"));
    }
    Ok(points)
}

pub(crate) async fn register(
    ctx: &Ctx,
    db: &mut PgConnection,
    markets: &[String],
    project: &str,
) -> Result<Register, Stop> {
    let info: Option<(String, Option<String>)> =
        sqlx::query_as("SELECT currency, country_code FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_optional(&mut *db)
            .await
            .map_err(failed)?;
    let (currency, country) = info.ok_or(MISSING)?;
    let profile = profile_for(markets, country.as_deref())?;
    let parcels: Vec<Parcel> =
        sqlx::query_as(AssertSqlSafe(format!("{PARCEL} WHERE project_id = $1 ORDER BY parcel_ref, id")))
            .bind(project)
            .fetch_all(&mut *db)
            .await
            .map_err(failed)?;
    let ids: Vec<&str> = parcels.iter().map(|p| p.id.0.as_str()).collect();
    let rows: Vec<Point> = sqlx::query_as(
        "SELECT parcel_id, seq, label, e::text AS e, n::text AS n, mark, accuracy_m::text AS accuracy_m, \
         corner_status, accuracy_class FROM oe_land_parcel_point WHERE parcel_id = ANY($1) ORDER BY parcel_id, seq",
    )
    .bind(&ids)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let mut points: HashMap<String, Vec<Point>> = HashMap::new();
    for point in rows {
        points.entry(point.parcel_id.0.clone()).or_default().push(point);
    }
    let settings: Option<(Num, Num)> = sqlx::query_as(
        "SELECT area_tolerance_pct::text, gap_tolerance_m::text FROM oe_land_parcel_settings WHERE project_id = $1",
    )
    .bind(project)
    .fetch_optional(&mut *db)
    .await
    .map_err(failed)?;
    let (area_pct, gap_m) = settings.unwrap_or((Num::ONE, Num::new(5, 2)));
    let stored: Vec<String> =
        sqlx::query_scalar("SELECT ring::text FROM oe_land_work_zone WHERE project_id = $1 ORDER BY created_at")
            .bind(project)
            .fetch_all(&mut *db)
            .await
            .map_err(failed)?;
    let zones = stored.iter().map(|text| ring(text)).collect::<Result<_, _>>()?;
    Ok(Register { parcels, points, profile, markets: markets.to_vec(), area_pct, gap_m, zones, currency })
}

/// `format(value.normalize(), "f")`.
fn trimmed(value: Num) -> String {
    let text = Plain(value).to_string();
    if !text.contains('.') {
        return text;
    }
    text.trim_end_matches('0').trim_end_matches('.').to_owned()
}

impl Register {
    pub fn points(&self, parcel: &str) -> &[Point] {
        self.points.get(parcel).map(Vec::as_slice).unwrap_or_default()
    }

    /// The allowed difference between the areas and how a finding tells it.
    fn tolerance(&self, legal: Num) -> Result<(Num, String), Stop> {
        if let Some(found) = self.profile.tolerance(legal)? {
            let source = &self.profile.tolerance_source;
            let more = if source.is_empty() { String::new() } else { format!(", {source}") };
            return Ok((found, format!("{found} m2{more}")));
        }
        let found = legal.times(self.area_pct)?.over(Num::HUNDRED)?.round_even(2)?;
        Ok((found, format!("{}% config", trimmed(self.area_pct))))
    }

    fn subject(&self) -> Result<rules::Subject, Stop> {
        let mut subject = rules::Subject {
            zones: self.zones.clone(),
            gap_tolerance_m: self.gap_m.float()?,
            ..rules::Subject::default()
        };
        for p in self.parcels.iter().filter(|p| !p.superseded) {
            let points = self.points(&p.id.0);
            let at: Vec<(f64, f64)> =
                points.iter().map(|pt| Ok((pt.e.float()?, pt.n.float()?))).collect::<Result<_, Stop>>()?;
            for (i, point) in points.iter().enumerate() {
                let n = at.len();
                let sides = [(i + n - 1) % n, (i + 1) % n];
                let shorter = sides
                    .into_iter()
                    .filter(|j| n > 1 && *j != i)
                    .map(|j| (at[j].0 - at[i].0).hypot(at[j].1 - at[i].1))
                    .reduce(f64::min)
                    .unwrap_or(0.0);
                let limit = corner_limit(&point.accuracy_class, &self.markets, shorter);
                if let (Some(limit_m), Some(accuracy)) = (limit, point.accuracy_m) {
                    subject.corners.push(rules::Corner {
                        parcel: p.id.0.clone(),
                        label: point.label.clone(),
                        accuracy_m: accuracy.float()?,
                        limit_m,
                    });
                }
            }
            let id_valid =
                if self.profile.id_pattern.is_empty() { None } else { Some(self.profile.id_valid(&p.parcel_ref)?) };
            subject.parcels.push(rules::Parcel {
                id: p.id.0.clone(),
                reference: p.parcel_ref.clone(),
                status: p.status.clone(),
                legal_area: p.legal_area,
                computed_area: p.computed_area.map(|area| area.round(AREA_DECIMALS)).transpose()?,
                closed: p.ring_closed,
                ring: at,
                tolerance: p.legal_area.map(|legal| self.tolerance(legal)).transpose()?,
                id_valid,
                id_label: self.profile.id_label_default.clone(),
                id_example: self.profile.id_example.clone(),
            });
        }
        Ok(subject)
    }

    /// `ParcelService.validate` in `language`.
    pub fn report(&self, ctx: &Ctx, language: &str) -> Result<Report, Stop> {
        let found = RULES.report(ctx, language, &self.subject()?)?;
        let count = |severity: Severity| found.iter().filter(|f| f.severity == severity).count();
        let (errors, warnings, infos) = (count(Severity::Error), count(Severity::Warning), count(Severity::Info));
        let status = match (errors, warnings, infos) {
            (0, 0, 0) => "passed",
            (0, 0, _) => "info",
            (0, ..) => "warnings",
            _ => "errors",
        };
        let findings = found.into_iter().map(Told::of).collect::<Result<_, _>>()?;
        Ok(Report { status, error_count: errors, warning_count: warnings, info_count: infos, findings })
    }

    /// `ParcelService._out`.
    pub fn out(&self, p: &Parcel, rights: &[&Right], report: &Report) -> Result<Out, Stop> {
        if !["needed", "negotiating", "acquired", "expropriation"].contains(&p.status.as_str()) {
            return Err(UNREADABLE);
        }
        let computed = p.computed_area.map(|area| area.round(AREA_DECIMALS)).transpose()?;
        let difference = match (computed, p.legal_area) {
            (Some(computed), Some(legal)) => Some(computed.minus(legal)?.abs().round(AREA_DECIMALS)?),
            _ => None,
        };
        let parent_ids = match &p.parent_ids {
            Some(text) => {
                serde_json::from_str::<Option<Vec<String>>>(text).map_err(|_| UNREADABLE)?.unwrap_or_default()
            }
            None => Vec::new(),
        };
        let told = |f: &&Told| f.element_ref.split(',').any(|part| part == p.id.0);
        let plain = |value: Num| Plain(value).to_string();
        Ok(Out {
            id: p.id.0.clone(),
            parcel_ref: p.parcel_ref.clone(),
            name: p.name.clone(),
            status: p.status.clone(),
            legal_area: p.legal_area.map(trimmed),
            computed_area: computed.map(plain),
            area_diff: difference.map(plain),
            ring_closed: p.ring_closed,
            epsg: p.epsg,
            acquisition_cost: p.acquisition_cost.map(plain),
            currency: p.currency.clone(),
            acquired_on: p.acquired_on.clone(),
            note: p.note.clone(),
            source: p.source.clone(),
            source_filename: p.source_filename.clone(),
            point_count: self.points(&p.id.0).len(),
            rights_count: rights.len(),
            rights_kinds: rights.iter().map(|r| r.kind.clone()).collect::<BTreeSet<_>>().into_iter().collect(),
            boq_position_id: p.boq_position_id.as_ref().map(|id| id.0.clone()),
            sent_at: p.sent_at.clone(),
            parent_ids,
            superseded: p.superseded,
            findings: report.findings.iter().filter(told).cloned().collect(),
        })
    }
}

/// `FindingOut`.
#[derive(Debug, Clone, Serialize)]
pub(crate) struct Told {
    rule_id: String,
    severity: Severity,
    message: String,
    suggestion: Option<String>,
    element_ref: String,
}

impl Told {
    pub fn is(&self, rule: &str) -> bool {
        self.rule_id == rule
    }

    pub fn element(&self) -> &str {
        &self.element_ref
    }

    /// A finding between two parcels names both.
    pub fn of(found: Finding) -> Result<Self, Stop> {
        let whole = serde_json::to_value(&found).map_err(|_| UNREADABLE)?;
        let other = whole["params"]["other"].as_str().unwrap_or_default();
        let element_ref: Vec<&str> =
            [found.element_ref.as_str(), other].into_iter().filter(|part| !part.is_empty()).collect();
        Ok(Self {
            element_ref: element_ref.join(","),
            rule_id: found.rule_id,
            severity: found.severity,
            message: found.message,
            suggestion: found.suggestion,
        })
    }
}

#[derive(Debug, Serialize)]
pub(crate) struct Report {
    status: &'static str,
    error_count: usize,
    warning_count: usize,
    info_count: usize,
    findings: Vec<Told>,
}

#[derive(Debug, Serialize)]
pub(crate) struct Out {
    id: String,
    parcel_ref: String,
    name: String,
    status: String,
    legal_area: Option<String>,
    computed_area: Option<String>,
    area_diff: Option<String>,
    ring_closed: bool,
    epsg: Option<i32>,
    acquisition_cost: Option<String>,
    currency: String,
    acquired_on: Option<String>,
    note: String,
    source: String,
    source_filename: String,
    point_count: usize,
    rights_count: usize,
    rights_kinds: Vec<String>,
    boq_position_id: Option<String>,
    sent_at: Option<String>,
    parent_ids: Vec<String>,
    pub superseded: bool,
    findings: Vec<Told>,
}

#[derive(Debug, Serialize)]
struct Corner {
    label: String,
    e: f64,
    n: f64,
    mark: String,
    accuracy_m: Option<f64>,
    corner_status: String,
    accuracy_class: String,
    seq: i32,
}

#[derive(Debug, Serialize)]
pub(crate) struct Detail {
    #[serde(flatten)]
    base: Out,
    points: Vec<Corner>,
    rights: Vec<Right>,
}

impl Detail {
    /// A write answers with the amount as it was sent, which the column may pad.
    pub fn cost_as_sent(&mut self, cost: Option<String>) {
        if let Some(cost) = cost {
            self.base.acquisition_cost = Some(cost);
        }
    }
}

impl Report {
    pub fn into_findings(self) -> Vec<Told> {
        self.findings
    }
}

/// One parcel as the plan editor reads it.
#[derive(Serialize)]
pub(crate) struct PlanRow {
    id: String,
    #[serde(rename = "ref")]
    reference: String,
    name: String,
    status: String,
    legal_area: Option<String>,
    computed_area: Option<String>,
    tolerance_m2: Option<String>,
    points: serde_json::Value,
}

impl PlanRow {
    pub fn with_points(mut self, points: serde_json::Value) -> Self {
        self.points = points;
        self
    }
}

impl Register {
    pub fn gap_tolerance(&self) -> String {
        Plain(self.gap_m).to_string()
    }

    /// The figures of one parcel in `_context`, without its corners.
    pub fn plan_row(&self, p: &Parcel) -> Result<PlanRow, Stop> {
        let computed = p.computed_area.map(|area| area.round(AREA_DECIMALS)).transpose()?;
        let allowed = p.legal_area.map(|legal| self.tolerance(legal)).transpose()?;
        Ok(PlanRow {
            id: p.id.0.clone(),
            reference: p.parcel_ref.clone(),
            name: p.name.clone(),
            status: p.status.clone(),
            legal_area: p.legal_area.map(|value| Plain(value).to_string()),
            computed_area: computed.map(|value| Plain(value).to_string()),
            tolerance_m2: allowed.map(|(value, _)| Plain(value).to_string()),
            points: serde_json::Value::Null,
        })
    }
}

/// The rights of a project, or of one parcel of it, each with the name of its party.
async fn rights(db: &mut PgConnection, project: &str, parcel: Option<&str>) -> Result<Vec<Right>, Stop> {
    sqlx::query_as(
        "SELECT t.party_id, t.kind, t.share, t.description, t.registry_ref, t.valid_from::text AS valid_from, \
         t.valid_to::text AS valid_to, t.id, t.parcel_id, COALESCE(p.name, '') AS party_name \
         FROM oe_land_right t \
         LEFT JOIN oe_land_party p ON p.id = t.party_id AND p.project_id = t.project_id \
         WHERE t.project_id = $1 AND ($2::text IS NULL OR t.parcel_id = $2) ORDER BY t.created_at, t.id",
    )
    .bind(project)
    .bind(parcel)
    .fetch_all(db)
    .await
    .map_err(failed)
}

/// The parcel of an id, of a project the caller can reach.
/// A read passes the pool: a connection held over the access check, which takes another one, can
/// leave every request waiting for the next.
pub(crate) async fn reachable(ctx: &Ctx, db: impl PgExecutor<'_>, user: &Principal, id: &str) -> Result<Parcel, Stop> {
    let found: Option<Parcel> = sqlx::query_as(AssertSqlSafe(format!("{PARCEL} WHERE id = $1")))
        .bind(id)
        .fetch_optional(db)
        .await
        .map_err(failed)?;
    let found = found.ok_or(MISSING)?;
    projects::check(&ctx.pool, &found.project_id.0, user, Rule::Shared).await.map_err(|_| MISSING)?;
    Ok(found)
}

/// `ParcelService.detail`.
pub(crate) async fn detail(
    ctx: &Ctx,
    db: &mut PgConnection,
    markets: &[String],
    parcel: &Parcel,
    language: &str,
) -> Result<Detail, Stop> {
    let register = register(ctx, db, markets, &parcel.project_id.0).await?;
    let rights = rights(db, &parcel.project_id.0, Some(&parcel.id.0)).await?;
    // A replaced parcel is not among the checked ones, but keeps its corners.
    let report = register.report(ctx, language)?;
    let base = register.out(parcel, &rights.iter().collect::<Vec<_>>(), &report)?;
    let mut points = Vec::new();
    for pt in register.points(&parcel.id.0) {
        if pt.mark.len() > 30 || !pt.mark.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_') {
            return Err(UNREADABLE);
        }
        points.push(Corner {
            label: pt.label.clone(),
            e: pt.e.float()?,
            n: pt.n.float()?,
            mark: pt.mark.clone(),
            accuracy_m: pt.accuracy_m.map(Num::float).transpose()?,
            corner_status: pt.corner_status.clone(),
            accuracy_class: pt.accuracy_class.clone(),
            seq: pt.seq,
        });
    }
    Ok(Detail { base, points, rights })
}

/// The language a route takes as `?locale=`, English without one.
pub(crate) fn locale(ctx: &Ctx) -> Result<&str, Stop> {
    let locale = ctx.query("locale").unwrap_or("en");
    if locale.chars().count() > 10 {
        return Err(Stop::Forward("Python words this refusal"));
    }
    Ok(locale)
}

#[derive(Debug, Serialize)]
struct ProfileOut {
    country: String,
    id_label_key: String,
    id_label_default: String,
    id_example: String,
    area_decimals: u32,
    area_tolerance_source: String,
    export_formats: [&'static str; 3],
    id_pattern: String,
    marks: Vec<Mark>,
}

pub(crate) async fn get_profile(ctx: Ctx, user: Principal) -> oe_core::Outcome {
    let markets = markets::active(&ctx, &user).await?;
    let country: Option<Option<String>> =
        sqlx::query_scalar("SELECT country_code FROM oe_projects_project WHERE id = $1")
            .bind(ctx.project()?)
            .fetch_optional(&ctx.pool)
            .await?;
    let profile = profile_for(&markets, country.ok_or(MISSING)?.as_deref())?;
    Reply::json(&ProfileOut {
        country: profile.country,
        id_label_key: profile.id_label_key,
        id_label_default: profile.id_label_default,
        id_example: profile.id_example,
        area_decimals: AREA_DECIMALS,
        area_tolerance_source: profile.tolerance_source,
        export_formats: ["geojson", "shapefile", "dxf"],
        id_pattern: profile.id_pattern,
        marks: profile.marks,
    })
}

/// The paging and the flag of the parcel list.
pub(crate) fn listing(ctx: &Ctx) -> Result<(i64, i64, bool), Stop> {
    let (offset, limit) = crate::page(ctx)?;
    locale(ctx)?;
    Ok((offset, limit, oe_core::ask::flag(ctx, "include_superseded")?.unwrap_or(false)))
}

#[derive(Debug, Serialize)]
struct Listed {
    items: Vec<Out>,
    total: usize,
    offset: i64,
    limit: i64,
}

pub(crate) async fn list_parcels(ctx: Ctx, user: Principal) -> oe_core::Outcome {
    let (offset, limit, all) = listing(&ctx)?;
    let project = ctx.project()?;
    let markets = markets::active(&ctx, &user).await?;
    let mut db = ctx.pool.acquire().await?;
    let register = register(&ctx, &mut db, &markets, project).await?;
    let rights = rights(&mut db, project, None).await?;
    let report = register.report(&ctx, locale(&ctx)?)?;
    let mut items = Vec::new();
    for parcel in register.parcels.iter().filter(|p| all || !p.superseded) {
        let own: Vec<&Right> = rights.iter().filter(|r| r.parcel_id.0 == parcel.id.0).collect();
        items.push(register.out(parcel, &own, &report)?);
    }
    let total = items.len();
    let items = items
        .into_iter()
        .skip(usize::try_from(offset).unwrap_or(usize::MAX))
        .take(usize::try_from(limit).unwrap_or(usize::MAX))
        .collect();
    Reply::json(&Listed { items, total, offset, limit })
}

#[derive(Debug, Serialize)]
struct Summary {
    parcels: usize,
    acquired: usize,
    total_area: String,
    blocking_works: usize,
    cost_to_acquire: String,
    currency: String,
    findings: usize,
    by_status: Map<String, Value>,
}

pub(crate) async fn summary(ctx: Ctx, user: Principal) -> oe_core::Outcome {
    let markets = markets::active(&ctx, &user).await?;
    let mut db = ctx.pool.acquire().await?;
    let register = register(&ctx, &mut db, &markets, ctx.project()?).await?;
    let report = register.report(&ctx, "en")?;
    let blocking: BTreeSet<&str> =
        report.findings.iter().filter(|f| f.rule_id == "PAR-003").map(|f| f.element_ref.as_str()).collect();
    let mut by_status: Vec<(&str, usize)> = Vec::new();
    let (mut total, mut cost) = (Num::ZERO, Num::ZERO);
    for parcel in &register.parcels {
        match by_status.iter_mut().find(|(status, _)| *status == parcel.status) {
            Some((_, count)) => *count += 1,
            None => by_status.push((&parcel.status, 1)),
        }
        if let Some(area) = parcel.computed_area {
            total = total.plus(area.round(AREA_DECIMALS)?)?;
        }
        if let Some(found) = parcel.acquisition_cost {
            cost = cost.plus(found)?;
        }
    }
    Reply::json(&Summary {
        parcels: register.parcels.len(),
        acquired: by_status.iter().find(|(status, _)| *status == "acquired").map_or(0, |(_, count)| *count),
        total_area: Plain(total.round(AREA_DECIMALS)?).to_string(),
        blocking_works: blocking.len(),
        cost_to_acquire: Plain(cost.round_even(2)?).to_string(),
        currency: register.currency.clone(),
        findings: report.error_count + report.warning_count,
        by_status: by_status.into_iter().map(|(status, count)| (status.to_owned(), Value::from(count))).collect(),
    })
}

pub(crate) async fn get_parcel(ctx: Ctx, user: Principal) -> oe_core::Outcome {
    let language = locale(&ctx)?;
    let parcel = reachable(&ctx, &ctx.pool, &user, ctx.id("parcel_id")?).await?;
    let markets = markets::active(&ctx, &user).await?;
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&detail(&ctx, &mut db, &markets, &parcel, language).await?)
}
