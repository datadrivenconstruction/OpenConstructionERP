//! Cases that users wrote, and the cases a user pinned to a project.

mod write;

use http::{Method, StatusCode};
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Refusal, Reply, Rule, State, Stop, ask, json, projects,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;

const PERMISSION: &str = "cases.read";

#[must_use]
pub fn module() -> Module {
    let own = Access::NoProject { permission: Some(PERMISSION), reason: "a case belongs to its author" };
    let pins = Access::NoProject { permission: Some(PERMISSION), reason: "the handler checks a project that is named" };
    let write = Some("cases.write");
    let of_project = Access::Project { permission: write, rule: Rule::Shared };
    let in_project = Access::ProjectInBody { permission: write, rule: Rule::Shared };
    let case = Access::NoProject { permission: write, reason: "a case belongs to its author" };
    Module::new("cases")
        .get("list_my_pins", "/api/v1/cases/pins/", pins, State::On, pinned)
        .get("list_my_cases", "/api/v1/cases/", Access::Permission(PERMISSION), State::On, listed)
        .get("read_case", "/api/v1/cases/{case_id}", own, State::On, one)
        .write_body("pin_case", Method::POST, "/api/v1/cases/pins/", in_project, State::On, write::pin)
        .write("unpin_case", Method::DELETE, "/api/v1/cases/pins/", of_project, State::On, write::unpin)
        .reading(|ctx| write::named(ctx).map(drop))
        .write_body(
            "reorder_my_pins",
            Method::POST,
            "/api/v1/cases/pins/reorder",
            in_project,
            State::On,
            write::reorder,
        )
        .write("remove_case", Method::DELETE, "/api/v1/cases/{case_id}", case, State::On, write::delete)
        .write_body("fork_case", Method::POST, "/api/v1/cases/{case_id}/duplicate", case, State::On, write::duplicate)
}

macro_rules! pin {
    ($start:literal, $rest:literal) => {
        concat!(
            $start,
            " t.id, t.user_id, t.project_id, t.case_source, t.case_id, t.sort_order, t.note, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
            $rest
        )
    };
}
use pin;

const PINS: &str = pin!(
    "SELECT",
    "FROM oe_cases_pin t WHERE t.user_id = $1 AND ($2::text IS NULL OR t.project_id = $2) \
     ORDER BY t.sort_order, t.created_at"
);

#[derive(Serialize, FromRow)]
struct Pin {
    id: Id,
    user_id: Id,
    project_id: Id,
    case_source: String,
    case_id: String,
    sort_order: i32,
    note: String,
    created_at: String,
    updated_at: String,
}

async fn pinned(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?;
    if let Some(project) = project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let pins: Vec<Pin> =
        sqlx::query_as(PINS).bind(&user.id).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&pins)
}

macro_rules! cases {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.owner_id, t.title, t.description, t.long_description, t.category, ",
            "t.company_types::text AS company_types, t.roles::text AS roles, t.stage, t.est_minutes, t.icon, ",
            "t.steps::text AS steps, t.source_playbook_id, t.is_shared, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at FROM oe_cases_user_case t WHERE ",
            $rest
        )
    };
}
use cases;

#[derive(FromRow)]
struct Row {
    id: Id,
    owner_id: Id,
    title: String,
    description: String,
    long_description: String,
    category: String,
    company_types: String,
    roles: String,
    stage: String,
    est_minutes: i32,
    icon: String,
    steps: String,
    source_playbook_id: String,
    is_shared: bool,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Case {
    id: Id,
    owner_id: Id,
    title: String,
    description: String,
    long_description: String,
    category: String,
    company_types: Vec<String>,
    roles: Vec<String>,
    stage: String,
    est_minutes: i32,
    icon: String,
    steps: Vec<Step>,
    source_playbook_id: String,
    is_shared: bool,
    created_at: String,
    updated_at: String,
    can_edit: bool,
}

#[derive(Serialize)]
struct Step {
    id: String,
    title: String,
    what: String,
    why: String,
    module_label: String,
    to: String,
    icon: String,
    inputs: Vec<String>,
    outputs: Vec<String>,
    inputs_hint: String,
    outputs_hint: String,
}

const UNSURE: Stop = Stop::Forward("a step that Python may refuse");

/// A text of a step without the blanks around it.
fn text(step: &Map<String, Value>, name: &str, shortest: usize, longest: usize) -> Result<String, Stop> {
    let value = match step.get(name) {
        None => "",
        Some(value) => py_strip(value.as_str().ok_or(UNSURE)?),
    };
    if !(shortest..=longest).contains(&value.chars().count()) {
        return Err(UNSURE);
    }
    Ok(value.to_owned())
}

/// The texts of a step's list that say something.
fn texts(step: &Map<String, Value>, name: &str) -> Result<Vec<String>, Stop> {
    let Some(value) = step.get(name) else { return Ok(Vec::new()) };
    let items = value.as_array().filter(|items| items.len() <= 12).ok_or(UNSURE)?;
    let mut texts = Vec::with_capacity(items.len());
    for item in items {
        let text = py_strip(item.as_str().ok_or(UNSURE)?);
        if !text.is_empty() {
            texts.push(text.to_owned());
        }
    }
    Ok(texts)
}

/// Whether Python accepts the text as a path inside the app.
fn inside(to: &str) -> bool {
    let (path, query) = to.split_once('?').map_or((to, ""), |(path, query)| (path, query));
    let only = |text: &str, more: &str| text.chars().all(|c| c.is_ascii_alphanumeric() || more.contains(c));
    path.starts_with('/')
        && !path.starts_with("//")
        && only(path, "-_/.:")
        && only(query, "-_=&%.,:+")
        && !path.split('/').any(|part| part == "..")
}

impl Step {
    fn read(step: &Value) -> Result<Self, Stop> {
        let step = step.as_object().ok_or(UNSURE)?;
        let to = text(step, "to", 1, 300)?;
        if !inside(&to) {
            return Err(UNSURE);
        }
        Ok(Self {
            id: text(step, "id", 1, 64)?,
            title: text(step, "title", 1, 200)?,
            what: text(step, "what", 0, 1000)?,
            why: text(step, "why", 0, 1000)?,
            module_label: text(step, "module_label", 0, 120)?,
            to,
            icon: text(step, "icon", 0, 64)?,
            inputs: texts(step, "inputs")?,
            outputs: texts(step, "outputs")?,
            inputs_hint: text(step, "inputs_hint", 0, 400)?,
            outputs_hint: text(step, "outputs_hint", 0, 400)?,
        })
    }
}

/// A stored list. Python fails on a stored `null`.
fn list(text: &str) -> Result<Vec<Value>, Stop> {
    if text == "null" { Err(Stop::Forward("a stored null instead of a list")) } else { json::list(text) }
}

fn case(row: Row, viewer: &str) -> Result<Case, Stop> {
    let names = |text: &str| -> Result<Vec<String>, Stop> {
        list(text)?.into_iter().map(|item| item.as_str().map(str::to_owned).ok_or(UNSURE)).collect()
    };
    Ok(Case {
        can_edit: row.owner_id.0 == viewer,
        id: row.id,
        owner_id: row.owner_id,
        title: row.title,
        description: row.description,
        long_description: row.long_description,
        category: row.category,
        company_types: names(&row.company_types)?,
        roles: names(&row.roles)?,
        stage: row.stage,
        est_minutes: row.est_minutes,
        icon: row.icon,
        steps: list(&row.steps)?.iter().map(Step::read).collect::<Result<_, _>>()?,
        source_playbook_id: row.source_playbook_id,
        is_shared: row.is_shared,
        created_at: row.created_at,
        updated_at: row.updated_at,
    })
}

async fn listed(ctx: Ctx, user: Principal) -> Outcome {
    let category = ask::text(&ctx, "category", 0, 32)?.filter(|category| !category.is_empty());
    let mine = ask::flag(&ctx, "mine_only")?.unwrap_or(false);
    let rows: Vec<Row> = sqlx::query_as(cases!(
        "(t.owner_id = $1 OR (t.is_shared AND NOT $2)) AND ($3::text IS NULL OR t.category = $3) \
         ORDER BY t.updated_at DESC"
    ))
    .bind(&user.id)
    .bind(mine)
    .bind(category)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let cases = rows.into_iter().map(|row| case(row, &user.id)).collect::<Result<Vec<_>, _>>()?;
    Reply::json(&cases)
}

async fn one(ctx: Ctx, user: Principal) -> Outcome {
    let row: Row = sqlx::query_as(cases!("t.id = $1 AND (t.owner_id = $2 OR t.is_shared)"))
        .bind(ctx.id("case_id")?)
        .bind(&user.id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?
        .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Case not found"))?;
    Reply::json(&case(row, &user.id)?)
}

#[cfg(test)]
mod tests {
    use super::inside;

    #[test]
    fn a_step_stays_inside_the_app() {
        for good in ["/", "/boq", "/projects/:projectId/files", "/reports?tab=cost&x=1,2", "/a?"] {
            assert!(inside(good), "{good}");
        }
        for bad in ["boq", "//evil.example/x", "/../admin", "/a b", "/a?x=/b", "javascript:x"] {
            assert!(!inside(bad), "{bad}");
        }
    }
}
