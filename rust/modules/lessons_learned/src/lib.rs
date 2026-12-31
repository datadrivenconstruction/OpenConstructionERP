//! The lessons of the projects a user may open, and what past projects say about a situation.

use std::collections::HashSet;

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, projects,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;

mod confirm;
mod write;

/// The rule set of `validators.py`, which `findings` repeats.
const RULES: &str = "lessons_learned";

#[must_use]
pub fn module() -> Module {
    let read = Access::NoProject {
        permission: Some("lessons_learned.read"),
        reason: "the handler checks the project when one is named",
    };
    let one = Access::NoProject {
        permission: Some("lessons_learned.confirm"),
        reason: "the handler checks the project of the lesson",
    };
    let module = Module::new("lessons_learned")
        .get("list_lessons", "/api/v1/lessons-learned/", read, State::On, list_lessons)
        .get("seen_on_past_projects", "/api/v1/lessons-learned/seen", read, State::On, seen)
        .write(
            "confirm_lesson",
            Method::POST,
            "/api/v1/lessons-learned/{lesson_id}/confirm",
            one,
            State::On,
            confirm::confirm,
        );
    write::routes(module)
}

/// The project named in the query, checked.
async fn named<'a>(ctx: &'a Ctx, user: &Principal) -> Result<Option<&'a str>, Stop> {
    let project = ask::id(ctx, "project_id")?;
    if let Some(project) = project {
        projects::check(&ctx.pool, project, user, Rule::Shared).await?;
    }
    Ok(project)
}

/// `$1` the caller, `$2` whether an administrator, as `accessible_project_ids` decides.
macro_rules! accessible {
    () => {
        "($2::bool OR l.project_id IN (SELECT j.id FROM oe_projects_project j WHERE j.owner_id = $1 \
         OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                     WHERE m.user_id = $1) \
         OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
            IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $1)))"
    };
}

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    project_id: Id,
    title: String,
    description: String,
    recommendation: String,
    trade: String,
    cost_code: String,
    risk_category: String,
    impact: String,
    status: String,
    confirmed_by: Option<String>,
    confirmed_at: Option<String>,
    created_at: Option<String>,
}

macro_rules! lessons {
    ($($rest:expr),+) => {
        concat!(
            "SELECT l.id, l.project_id, l.title, l.description, l.recommendation, l.trade, l.cost_code, ",
            "l.risk_category, l.impact, l.status, l.confirmed_by, ",
            oe_core::moment!("l.confirmed_at"),
            " AS confirmed_at, ",
            oe_core::moment!("l.created_at"),
            " AS created_at FROM oe_lessons_learned_lesson l WHERE ",
            $($rest),+
        )
    };
}
pub(crate) use lessons;

#[derive(Serialize)]
struct Finding {
    rule_id: &'static str,
    severity: &'static str,
    message: &'static str,
}

#[derive(Serialize)]
struct Lesson {
    id: Id,
    project_id: Id,
    title: String,
    description: String,
    recommendation: String,
    trade: String,
    cost_code: String,
    risk_category: String,
    impact: String,
    status: String,
    confirmed_by: Option<String>,
    confirmed_at: Option<String>,
    created_at: Option<String>,
    findings: Vec<Finding>,
}

/// The rules of `validators.py`, in their order; only what did not pass.
fn findings(row: &Row) -> Vec<Finding> {
    let blank = |text: &str| py_strip(text).is_empty();
    let error = |rule_id, message| Finding { rule_id, severity: "error", message };
    let mut out = Vec::new();
    if blank(&row.title) {
        out.push(error("lessons_learned.title_required", "title_missing"));
    }
    if blank(&row.trade) && blank(&row.cost_code) && blank(&row.risk_category) {
        out.push(error("lessons_learned.has_tag", "tag_missing"));
    }
    if blank(&row.description) && blank(&row.recommendation) {
        out.push(error("lessons_learned.has_content", "content_missing"));
    }
    if py_strip(&row.status) == "confirmed" && blank(&row.recommendation) {
        out.push(Finding {
            rule_id: "lessons_learned.confirmed_has_recommendation",
            severity: "warning",
            message: "recommendation_missing",
        });
    }
    out
}

fn shown(row: Row) -> Lesson {
    let findings = findings(&row);
    Lesson {
        id: row.id,
        project_id: row.project_id,
        title: row.title,
        description: row.description,
        recommendation: row.recommendation,
        trade: row.trade,
        cost_code: row.cost_code,
        risk_category: row.risk_category,
        impact: row.impact,
        status: row.status,
        confirmed_by: row.confirmed_by,
        confirmed_at: row.confirmed_at,
        created_at: row.created_at,
        findings,
    }
}

fn known(row: &Row) -> Result<(), Stop> {
    let fine = ["low", "medium", "high"].contains(&row.impact.as_str())
        && ["draft", "confirmed"].contains(&row.status.as_str());
    fine.then_some(()).ok_or(Stop::Forward("a stored impact or status Python refuses"))
}

#[derive(Serialize)]
struct Lessons {
    items: Vec<Lesson>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn list_lessons(ctx: Ctx, user: Principal) -> Outcome {
    let project = named(&ctx, &user).await?;
    let status = ask::one_of(&ctx, "status", &["draft", "confirmed"])?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(200);
    // A named project replaces the reach of the caller, which was checked above.
    macro_rules! chosen {
        () => {
            "CASE WHEN $3::text IS NULL THEN "
        };
    }
    let total: i64 = sqlx::query_scalar(concat!(
        "SELECT count(*) FROM oe_lessons_learned_lesson l WHERE ",
        chosen!(),
        accessible!(),
        " ELSE l.project_id::text = $3 END AND ($4::text IS NULL OR l.status = $4)"
    ))
    .bind(&user.id)
    .bind(user.is_admin())
    .bind(project)
    .bind(status)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    let rows: Vec<Row> = sqlx::query_as(lessons!(
        chosen!(),
        accessible!(),
        " ELSE l.project_id::text = $3 END AND ($4::text IS NULL OR l.status = $4) ",
        "ORDER BY l.created_at DESC, l.id OFFSET $5 LIMIT $6"
    ))
    .bind(&user.id)
    .bind(user.is_admin())
    .bind(project)
    .bind(status)
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    ctx.state.runs_as_shipped(RULES)?;
    let mut items = Vec::with_capacity(rows.len());
    for row in rows {
        known(&row)?;
        items.push(shown(row));
    }
    Reply::json(&Lessons { items, total, offset, limit })
}

/// Python's `casefold` for the letters construction text carries; rarer ones are left to Python.
fn fold(text: &str) -> Result<String, Stop> {
    if text.contains(['µ', 'ſ']) || text.chars().any(|c| ('\u{fb00}'..='\u{fb17}').contains(&c)) {
        return Err(Stop::Forward("a letter whose folding is Python's"));
    }
    Ok(py_strip(text).to_lowercase().replace('ß', "ss").replace('ς', "σ"))
}

#[derive(Serialize)]
struct SeenLesson {
    id: Id,
    project_id: Id,
    title: String,
    recommendation: String,
    impact: String,
    matched: Vec<&'static str>,
}

#[derive(Serialize)]
struct Seen {
    projects: usize,
    lessons: usize,
    top: Vec<SeenLesson>,
}

async fn seen(ctx: Ctx, user: Principal) -> Outcome {
    let project = named(&ctx, &user).await?;
    let asked =
        |name: &str, longest: usize| -> Result<String, Stop> { fold(ask::text(&ctx, name, 0, longest)?.unwrap_or("")) };
    let trade = asked("trade", 100)?;
    let code = asked("cost_code", 100)?.replace(' ', "");
    let risk = asked("risk_category", 50)?;
    let untagged = trade.is_empty() && code.is_empty() && risk.is_empty();
    let rows: Vec<Row> = sqlx::query_as(lessons!("l.status = 'confirmed' AND ", accessible!(), " LIMIT 5000"))
        .bind(&user.id)
        .bind(user.is_admin())
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut found = Vec::new();
    for row in rows {
        if project == Some(row.project_id.0.as_str()) {
            continue;
        }
        known(&row)?;
        let mut matched = Vec::new();
        if !trade.is_empty() && trade == fold(&row.trade)? {
            matched.push("trade");
        }
        let own = fold(&row.cost_code)?.replace(' ', "");
        if !code.is_empty() && !own.is_empty() && (code.starts_with(&own) || own.starts_with(&code)) {
            matched.push("cost_code");
        }
        if !risk.is_empty() && risk == fold(&row.risk_category)? {
            matched.push("risk_category");
        }
        if !matched.is_empty() || untagged {
            let rank = match row.impact.as_str() {
                "high" => 0,
                "medium" => 1,
                _ => 2,
            };
            let title = fold(&row.title)?;
            found.push((usize::MAX - matched.len(), rank, title, row, matched));
        }
    }
    found.sort_by(|a, b| (a.0, a.1, &a.2).cmp(&(b.0, b.1, &b.2)));
    let projects = found.iter().map(|(_, _, _, row, _)| row.project_id.0.as_str()).collect::<HashSet<_>>().len();
    let lessons = found.len();
    let top = found
        .into_iter()
        .take(3)
        .map(|(_, _, _, row, matched)| SeenLesson {
            id: row.id,
            project_id: row.project_id,
            title: row.title,
            recommendation: row.recommendation,
            impact: row.impact,
            matched,
        })
        .collect();
    Reply::json(&Seen { projects, lessons, top })
}
