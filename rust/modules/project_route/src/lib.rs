//! The delivery route of a project: the recorded assessments.

mod generated;
mod write;

use generated::{ListAssessments, RouteAssessmentResponse, route_assessment_response};
use http::Method;
use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, projects, stored::failed};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let read = Access::Permission("project_route.read");
    let record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    generated::declare(Module::new("project_route"))
        .get("get_meta", "/api/v1/project-route/meta", read, State::On, meta)
        .get("get_route_options", "/api/v1/project-route/route-options", read, State::On, route_options)
        .get("get_work_types", "/api/v1/project-route/work-types", read, State::On, work_types)
        .write(
            "confirm_assessment",
            Method::POST,
            "/api/v1/project-route/assessments/{assessment_id}/confirm",
            record("project_route.update"),
            State::On,
            write::confirm_assessment,
        )
        .write(
            "delete_assessment",
            Method::DELETE,
            "/api/v1/project-route/assessments/{assessment_id}",
            record("project_route.delete"),
            State::On,
            write::delete_assessment,
        )
}

/// One assessment by its id.
const ASSESSMENT: &str =
    concat!("SELECT ", route_assessment_response!(), "FROM oe_project_route_assessment t WHERE t.id = $1");

async fn list_assessments(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListAssessments::read(&ctx)?;
    let rows: Vec<RouteAssessmentResponse> = oe_core::ask::Select::new(concat!(
        "SELECT ",
        route_assessment_response!(),
        "FROM oe_project_route_assessment t"
    ))
    .only("t.project_id =", Some(ctx.project()?))
    .only("t.status =", asked.status)
    .only("t.work_type =", asked.work_type)
    .page("t.created_at DESC", i64::MAX, 0)
    .build_query_as()
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_assessment(ctx: Ctx, user: Principal) -> Outcome {
    let found: Option<RouteAssessmentResponse> =
        sqlx::query_as(ASSESSMENT).bind(ctx.id("assessment_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let found = found.ok_or(Stop::Forward("no such assessment, which Python says"))?;
    projects::check(&ctx.pool, &found.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&found)
}

const WORK_TYPES: &[(&str, [&str; 4])] = &[
    ("new_build", ["New build", "Neubau", "Obra nueva", "Новое строительство"]),
    ("reconstruction", ["Reconstruction", "Umbau", "Reconstrucción", "Реконструкция"]),
    ("capital_repair", ["Capital repair", "Grundinstandsetzung", "Reparación mayor", "Капитальный ремонт"]),
    ("re_equipment", ["Re-equipment", "Umrüstung", "Reequipamiento", "Техническое перевооружение"]),
    ("maintenance", ["Maintenance", "Instandhaltung", "Mantenimiento", "Текущий ремонт"]),
    ("demolition", ["Demolition", "Abbruch", "Demolición", "Снос"]),
    ("change_of_use", ["Change of use", "Nutzungsänderung", "Cambio de uso", "Изменение назначения"]),
    ("other", ["Other", "Sonstige", "Otro", "Другое"]),
];
const ROUTE_OPTIONS: &[(&str, [&str; 4])] = &[
    ("full_permit", ["Full permit", "Vollständige Genehmigung", "Permiso completo", "Полное разрешение"]),
    ("notification", ["Notification", "Anzeigeverfahren", "Notificación", "Уведомление"]),
    (
        "permitted_development",
        ["Permitted development", "Genehmigungsfreies Vorhaben", "Desarrollo permitido", "Разрешённое использование"],
    ),
    ("exempt", ["Exempt", "Genehmigungsfrei", "Exento", "Без разрешения"]),
    (
        "expertise_required",
        ["Expertise required", "Gutachten erforderlich", "Requiere peritaje", "Требуется экспертиза"],
    ),
    ("undetermined", ["Undetermined", "Unbestimmt", "Sin determinar", "Не определено"]),
];

/// The language of a route that takes `LangDep`, among those the label tables speak.
fn column(ctx: &Ctx) -> usize {
    let asked = ctx.query("locale").map(|value| value.trim().to_lowercase()).filter(|value| !value.is_empty());
    let code = asked.unwrap_or_else(|| {
        let first = ctx.accept_language.as_deref().unwrap_or("").split(',').next().unwrap_or("");
        let code = first.split(';').next().unwrap_or("").trim().split('-').next().unwrap_or("").to_lowercase();
        if code.chars().all(char::is_alphabetic) { code } else { String::new() }
    });
    let short: String = code.chars().take(2).collect();
    match short.split(['-', '_']).next() {
        Some("de") => 1,
        Some("es") => 2,
        Some("ru") => 3,
        _ => 0,
    }
}

#[derive(Serialize)]
struct Label {
    code: &'static str,
    label: &'static str,
}

fn labels(table: &'static [(&'static str, [&'static str; 4])], column: usize) -> Vec<Label> {
    table.iter().map(|(code, spoken)| Label { code, label: spoken[column] }).collect()
}

async fn meta(ctx: Ctx, _: Principal) -> Outcome {
    #[derive(Serialize)]
    struct Meta {
        work_types: Vec<Label>,
        route_options: Vec<Label>,
        statuses: [&'static str; 2],
    }
    let column = column(&ctx);
    Reply::json(&Meta {
        work_types: labels(WORK_TYPES, column),
        route_options: labels(ROUTE_OPTIONS, column),
        statuses: ["draft", "confirmed"],
    })
}

async fn route_options(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&labels(ROUTE_OPTIONS, column(&ctx)))
}

async fn work_types(ctx: Ctx, _: Principal) -> Outcome {
    Reply::json(&labels(WORK_TYPES, column(&ctx)))
}
