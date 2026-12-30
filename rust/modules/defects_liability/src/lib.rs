//! Warranties after handover, the defects raised under them and what may be released.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment,
    stored::{Fraction, Id, Record, Stored, failed},
};
use serde::Serialize;
use sqlx::FromRow;

mod regimes;
mod register;

const READ: &str = "defects_liability.read";

#[must_use]
pub fn module() -> Module {
    let project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let module = Module::new("defects_liability")
        .get(
            "list_warranties",
            "/api/v1/defects-liability/projects/{project_id}/warranties",
            project,
            State::On,
            warranties,
        )
        .reading(|ctx| ask::id(ctx, "subcontractor_id").map(|_| ()))
        .get(
            "get_warranty",
            "/api/v1/defects-liability/projects/{project_id}/warranties/{warranty_id}",
            project,
            State::On,
            warranty,
        )
        .get("list_defects", "/api/v1/defects-liability/projects/{project_id}/defects", project, State::On, defects)
        .reading(|ctx| ask::id(ctx, "warranty_id").map(|_| ()))
        .get(
            "get_register",
            "/api/v1/defects-liability/projects/{project_id}/register",
            project,
            State::On,
            register::register,
        )
        .reading(|ctx| register::horizon(ctx).map(|_| ()))
        .get(
            "get_retention_release_readiness",
            "/api/v1/defects-liability/projects/{project_id}/retention-release-readiness",
            project,
            State::On,
            register::readiness,
        );
    write::declare(module)
}

#[derive(Serialize, FromRow)]
struct Warranty {
    id: Id,
    project_id: Id,
    reference: String,
    title: String,
    element_description: Option<String>,
    subcontractor_id: Option<Id>,
    subcontractor_name: Option<String>,
    work_package: Option<String>,
    warranty_type: Option<String>,
    handover_date: Option<String>,
    warranty_start_date: Option<String>,
    warranty_months: Option<i32>,
    warranty_end_date: Option<String>,
    limitation_regime: Option<String>,
    dlp_end_date: Option<String>,
    status: String,
    retention_release_date: Option<String>,
    contract_id: Option<Id>,
    document_id: Option<Id>,
    sort_order: i32,
    notes: Option<String>,
    created_by: Option<Id>,
    created_at: String,
    updated_at: String,
    #[sqlx(skip)]
    limitation_statute: Option<&'static str>,
    #[sqlx(skip)]
    limitation_months: Option<i32>,
    limitation_end_date: Option<String>,
}

impl Warranty {
    /// Name the law behind the chosen regime.
    fn cited(mut self) -> Self {
        if let Some(regime) = regimes::find(self.limitation_regime.as_deref()) {
            self.limitation_statute = Some(regime.statute);
            self.limitation_months = Some(regime.months);
        }
        self
    }
}

/// `$2` and `$3` are the regimes and their months. Months added to the last day of a long month end
/// on the last day of a short one, in PostgreSQL as in Python.
macro_rules! warranties {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.project_id, t.reference, t.title, t.element_description, t.subcontractor_id, \
             t.subcontractor_name, t.work_package, t.warranty_type, t.handover_date::text AS handover_date, \
             t.warranty_start_date::text AS warranty_start_date, t.warranty_months, \
             t.warranty_end_date::text AS warranty_end_date, t.limitation_regime, \
             t.dlp_end_date::text AS dlp_end_date, t.status, \
             t.retention_release_date::text AS retention_release_date, t.contract_id, t.document_id, \
             t.sort_order, t.notes, t.created_by, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at, (coalesce(t.warranty_start_date, t.handover_date) + make_interval(months => \
               ($3::int[])[array_position($2::text[], t.limitation_regime::text)]))::date::text AS limitation_end_date \
             FROM oe_dlp_warranty t WHERE t.project_id = $1 ",
            $rest
        )
    };
}

/// A word of a fixed set; Python answers any other with its own refusal, after the project check.
fn one_of<'a>(ctx: &'a Ctx, name: &str, allowed: &[&str]) -> Result<Option<&'a str>, Stop> {
    match ctx.query(name) {
        Some(value) if !allowed.contains(&value) => Err(Stop::Forward("a filter Python refuses")),
        value => Ok(value),
    }
}

async fn warranties(ctx: Ctx, _: Principal) -> Outcome {
    let status = one_of(&ctx, "status", &register::STATUSES)?;
    let kind = one_of(&ctx, "warranty_type", &register::TYPES)?;
    let package = ask::text(&ctx, "work_package", 0, 10_000)?;
    let rows: Vec<Warranty> = sqlx::query_as(warranties!(
        "AND ($4::text IS NULL OR t.status = $4) AND ($5::text IS NULL OR t.subcontractor_id = $5) \
         AND ($6::text IS NULL OR t.work_package = $6) AND ($7::text IS NULL OR t.warranty_type = $7) \
         ORDER BY t.sort_order, t.created_at"
    ))
    .bind(ctx.project()?)
    .bind(regimes::codes())
    .bind(regimes::months())
    .bind(status)
    .bind(ask::id(&ctx, "subcontractor_id")?)
    .bind(package)
    .bind(kind)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows.into_iter().map(Warranty::cited).collect::<Vec<_>>())
}

async fn warranty(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<Warranty> = sqlx::query_as(warranties!("AND t.id = $4"))
        .bind(ctx.project()?)
        .bind(regimes::codes())
        .bind(regimes::months())
        .bind(ctx.id("warranty_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such warranty"))?.cited())
}

mod write;

#[derive(Serialize, FromRow)]
struct Defect {
    id: Id,
    project_id: Id,
    warranty_id: Id,
    reference: String,
    description: String,
    severity: Option<String>,
    raised_date: Option<String>,
    due_date: Option<String>,
    status: String,
    rectified_date: Option<String>,
    responsible_party: Option<String>,
    punchlist_id: Option<String>,
    ncr_id: Option<String>,
    photos: Stored<Vec<Record>>,
    geo_lat: Option<Fraction>,
    geo_lon: Option<Fraction>,
    created_by: Option<Id>,
    created_at: String,
    updated_at: String,
}

async fn defects(ctx: Ctx, _: Principal) -> Outcome {
    let status = one_of(&ctx, "status", &["open", "rectifying", "rectified", "rejected", "closed"])?;
    let severity = one_of(&ctx, "severity", &["minor", "major", "critical"])?;
    let project = ctx.project()?;
    let warranty = ask::id(&ctx, "warranty_id")?;
    if let Some(warranty) = warranty {
        let found: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT FROM oe_dlp_warranty WHERE id = $1 AND project_id = $2)")
                .bind(warranty)
                .bind(project)
                .fetch_one(&ctx.pool)
                .await?;
        if !found {
            return Err(Stop::Forward("no such warranty"));
        }
    }
    let rows: Vec<Defect> = sqlx::query_as(concat!(
        "SELECT t.id, t.project_id, t.warranty_id, t.reference, t.description, t.severity, \
         t.raised_date::text AS raised_date, t.due_date::text AS due_date, t.status, \
         t.rectified_date::text AS rectified_date, t.responsible_party, t.punchlist_id, t.ncr_id, \
         t.photos::text AS photos, t.geo_lat, t.geo_lon, t.created_by, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_dlp_defect t \
         WHERE t.project_id = $1 AND ($2::text IS NULL OR t.warranty_id = $2) \
           AND ($3::text IS NULL OR t.status = $3) AND ($4::text IS NULL OR t.severity = $4) \
         ORDER BY t.created_at"
    ))
    .bind(project)
    .bind(warranty)
    .bind(status)
    .bind(severity)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}
