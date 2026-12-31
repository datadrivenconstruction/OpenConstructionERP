//! Field reports: the reports of a project with their logs and documents, and the templates.

mod edits;
mod lines;
mod logs;
mod reports;
mod rules;
mod summary;
mod templates;
mod write;

use http::{Method, StatusCode};
use oe_core::{
    Access, Ctx, Db, Finding, Module, Outcome, Principal, Refusal, Reply, Rule, State, Stop, moment, projects,
    stored::{Fraction, Id, Record, Stored, failed},
};
use serde::Serialize;
use time::{Date, Month};

const TEMPLATE: &str = "/api/v1/fieldreports/templates/{template_id}";
const REPORT: &str = "/api/v1/fieldreports/reports/{report_id}";

#[must_use]
pub fn module() -> Module {
    let permission = Some("fieldreports.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project the report belongs to" };
    let template = Access::NoProject { permission, reason: "the handler checks the project the query names" };
    let writing = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the row",
    };
    let new_template = Access::ProjectInBody { permission: Some("fieldreports.create"), rule: Rule::Shared };
    let (change, delete) = (writing("fieldreports.update"), writing("fieldreports.delete"));
    let module = Module::new("fieldreports")
        .get("summary", "/api/v1/fieldreports/reports/summary/", of_project, State::On, summary::answer)
        .get("calendar", "/api/v1/fieldreports/reports/calendar/", of_project, State::On, calendar)
        .reading(|ctx| month(ctx).map(drop))
        .get("detail", "/api/v1/fieldreports/reports/{report_id}", by_id, State::On, detail)
        .get("workforce", "/api/v1/fieldreports/reports/{report_id}/workforce/", by_id, State::On, logs::workforce)
        .get("equipment", "/api/v1/fieldreports/reports/{report_id}/equipment/", by_id, State::On, logs::equipment)
        .get("templates", "/api/v1/fieldreports/templates/", of_project, State::On, templates::list)
        .get("template", "/api/v1/fieldreports/templates/{template_id}", template, State::On, templates::detail)
        .write_body(
            "create_template",
            Method::POST,
            "/api/v1/fieldreports/templates/",
            new_template,
            State::On,
            write::create_template,
        )
        .write_body("update_template", Method::PATCH, TEMPLATE, change, State::On, write::update_template)
        .write("delete_template", Method::DELETE, TEMPLATE, delete, State::On, write::delete_template)
        .write("delete_report", Method::DELETE, REPORT, delete, State::On, write::delete_report)
        .write_body(
            "link_documents",
            Method::POST,
            "/api/v1/fieldreports/reports/{report_id}/link-documents/",
            change,
            State::On,
            write::link_documents,
        )
        .write(
            "delete_workforce_log",
            Method::DELETE,
            "/api/v1/fieldreports/workforce/{entry_id}",
            delete,
            State::On,
            write::delete_workforce,
        )
        .write(
            "delete_equipment_log",
            Method::DELETE,
            "/api/v1/fieldreports/equipment/{entry_id}",
            delete,
            State::On,
            write::delete_equipment,
        );
    edits::declare(reports::declare(lines::declare(module, change), change), change)
}

#[derive(Serialize, sqlx::FromRow)]
struct Report {
    id: Id,
    project_id: Id,
    #[sqlx(rename = "day")]
    report_date: String,
    report_type: String,
    weather_condition: String,
    temperature_c: Option<Fraction>,
    wind_speed: Option<String>,
    precipitation: Option<String>,
    humidity: Option<i32>,
    workforce: Stored<Vec<Record>>,
    equipment_on_site: Stored<Vec<String>>,
    work_performed: String,
    delays: Option<String>,
    delay_hours: Fraction,
    visitors: Option<String>,
    deliveries: Option<String>,
    safety_incidents: Option<String>,
    materials_used: Stored<Vec<String>>,
    photos: Stored<Vec<String>>,
    notes: Option<String>,
    signature_by: Option<String>,
    signature_data: Option<String>,
    status: String,
    approved_by: Option<Id>,
    approved_at: Option<String>,
    document_ids: Stored<Vec<String>>,
    created_by: Option<Id>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
    /// Only a write finds something here.
    #[sqlx(skip)]
    validation_warnings: Vec<Finding>,
}

macro_rules! rows {
    ($rest:literal) => {
        concat!(
            "SELECT r.id, r.project_id, to_char(r.report_date, 'YYYY-MM-DD') AS day, r.report_type, ",
            "r.weather_condition, r.temperature_c, r.wind_speed, r.precipitation, r.humidity, ",
            "COALESCE(NULLIF(r.workforce::text, 'null'), '[]') AS workforce, ",
            "COALESCE(NULLIF(r.equipment_on_site::text, 'null'), '[]') AS equipment_on_site, r.work_performed, ",
            "r.delays, r.delay_hours, r.visitors, r.deliveries, r.safety_incidents, ",
            "COALESCE(NULLIF(r.materials_used::text, 'null'), '[]') AS materials_used, ",
            "COALESCE(NULLIF(r.photos::text, 'null'), '[]') AS photos, r.notes, r.signature_by, r.signature_data, ",
            "r.status, r.approved_by, ",
            moment!("r.approved_at"),
            " AS approved_at, COALESCE(NULLIF(r.document_ids::text, 'null'), '[]') AS document_ids, r.created_by, ",
            "r.metadata::text AS metadata, ",
            moment!("r.created_at"),
            " AS created_at, ",
            moment!("r.updated_at"),
            " AS updated_at FROM oe_fieldreports_report r WHERE ",
            $rest
        )
    };
}

pub(crate) use rows;

const MONTH: &str = rows!("r.project_id = $1 AND r.report_date >= $2 AND r.report_date < $3 ORDER BY r.report_date");
const ONE: &str = rows!("r.id = $1");

/// The first day of the month in the query and of the one after it.
fn month(ctx: &Ctx) -> Result<(Date, Date), Stop> {
    ctx.query("month").and_then(days).ok_or(Stop::Forward("a month Python may refuse"))
}

fn days(text: &str) -> Option<(Date, Date)> {
    let shaped = text.bytes().enumerate().all(|(at, b)| if at == 4 { b == b'-' } else { b.is_ascii_digit() });
    if text.len() != 7 || !shaped {
        return None;
    }
    let (year, month): (i32, u8) = (text[..4].parse().ok()?, text[5..].parse().ok()?);
    let month = Month::try_from(month).ok()?;
    if !(1..9999).contains(&year) {
        return None;
    }
    let next = if month == Month::December { year + 1 } else { year };
    Some((Date::from_calendar_date(year, month, 1).ok()?, Date::from_calendar_date(next, month.next(), 1).ok()?))
}

async fn calendar(ctx: Ctx, _: Principal) -> Outcome {
    let (first, next) = month(&ctx)?;
    let rows = sqlx::query_as(MONTH).bind(ctx.project()?).bind(first).bind(next);
    let rows: Vec<Report> = rows.fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("report_id")?;
    let row: Option<Report> = sqlx::query_as(ONE).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or_else(missing)?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&row)
}

fn missing() -> Refusal {
    Refusal::new(StatusCode::NOT_FOUND, "Field report not found")
}

/// Let the user pass who may open the project of the report.
async fn check(pool: &Db, report: &str, user: &Principal) -> Result<(), Stop> {
    let project: Option<Id> = sqlx::query_scalar("SELECT project_id FROM oe_fieldreports_report WHERE id = $1")
        .bind(report)
        .fetch_optional(pool)
        .await
        .map_err(failed)?;
    projects::check(pool, &project.ok_or_else(missing)?.0, user, Rule::Shared).await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn months() {
        let texts = |text| days(text).map(|(first, next)| [first.to_string(), next.to_string()]);
        assert_eq!(texts("2026-02").unwrap(), ["2026-02-01", "2026-03-01"]);
        assert_eq!(texts("2026-12").unwrap(), ["2026-12-01", "2027-01-01"]);
        for other in ["2026-13", "2026-00", "0000-01", "9999-12", "2026-1", "2026-011", "2026/01", ""] {
            assert!(texts(other).is_none(), "{other}");
        }
    }
}
