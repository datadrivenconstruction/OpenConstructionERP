//! The saved CAD extraction sessions, what can be asked about their elements, the bill lines a
//! drawing can be scoped to, the past table imports and the plain changes. Uploading, converting, measuring and everything
//! that calls a model stay with Python.

mod batches;
mod cad;
mod reads;
mod write;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask,
    num::Num,
    projects,
    stored::{Fraction, Id, failed},
    text::py_strip,
};
use serde::Serialize;
use sqlx::FromRow;

const READ: &str = "takeoff.read";

#[must_use]
pub fn module() -> Module {
    // Both take the project from the query, so the handler checks it itself.
    let read = Access::NoProject { permission: Some(READ), reason: "the handler checks a named project" };
    let of_project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let module = Module::new("takeoff")
        .get("cad_data_list_sessions", "/api/v1/takeoff/cad-data/sessions/", read, State::On, sessions)
        .reading(|ctx| Listing::read(ctx).map(drop))
        .get("scope_boq_lines", "/api/v1/takeoff/scope/boq-lines/", read, State::On, boq_lines)
        .reading(|ctx| Search::read(ctx).map(drop))
        .get("import_batches", "/api/v1/takeoff/import/batches/", of_project, State::On, batches::import_batches);
    reads::routes(write::routes(cad::routes(module)))
}

struct Listing<'a> {
    project: Option<&'a str>,
    saved_only: bool,
}

impl<'a> Listing<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            project: match ctx.query("project_id") {
                Some("") | None => None,
                _ => ask::id(ctx, "project_id")?,
            },
            saved_only: ask::flag(ctx, "saved_only")?.unwrap_or(false),
        })
    }
}

#[derive(Serialize, FromRow)]
struct Session {
    session_id: String,
    display_name: String,
    filename: String,
    file_format: String,
    element_count: Option<i32>,
    extraction_time: Option<Fraction>,
    project_id: Option<String>,
    is_permanent: bool,
    created_at: Option<String>,
}

/// The sessions still alive that `$1` may see: everything for an administrator, else their own and
/// those of projects they own.
const SESSIONS: &str = concat!(
    "SELECT s.session_id, COALESCE(NULLIF(s.display_name, ''), s.filename) AS display_name, s.filename, ",
    "s.file_format, s.element_count, s.extraction_time::float8 AS extraction_time, s.project_id, ",
    "COALESCE(s.is_permanent, false) AS is_permanent, ",
    // As `datetime.isoformat` writes it.
    "replace(to_char(s.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), ",
    "'.000000+', '+') AS created_at FROM oe_takeoff_cad_session s ",
    "WHERE (s.is_permanent OR NOT $2 AND s.expires_at > now()) ",
    "AND (EXISTS (SELECT FROM oe_users_user u WHERE u.id = $1 AND u.role = 'admin') OR s.user_id = $1 ",
    "OR s.project_id IN (SELECT p.id FROM oe_projects_project p WHERE p.owner_id = $1)) ",
    "AND ($3::text IS NULL OR s.project_id = $3) ORDER BY s.created_at DESC"
);

async fn sessions(ctx: Ctx, user: Principal) -> Outcome {
    let asked = Listing::read(&ctx)?;
    if let Some(project) = asked.project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let rows: Vec<Session> = sqlx::query_as(SESSIONS)
        .bind(&user.id)
        .bind(asked.saved_only)
        .bind(asked.project)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

struct Search<'a> {
    project: &'a str,
    wanted: &'a str,
}

impl<'a> Search<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            project: ask::required(ask::id(ctx, "project_id")?)?,
            wanted: py_strip(ask::text(ctx, "q", 0, 200)?.unwrap_or_default()),
        })
    }
}

#[derive(FromRow)]
struct Position {
    id: Id,
    ordinal: String,
    description: String,
    unit: String,
    quantity: Option<String>,
    unit_rate: Option<String>,
}

const LINES: usize = 50;

const POSITIONS: &str = concat!(
    "SELECT p.id, COALESCE(p.ordinal, '') AS ordinal, COALESCE(p.description, '') AS description, ",
    "COALESCE(p.unit, '') AS unit, p.quantity::text AS quantity, p.unit_rate::text AS unit_rate ",
    "FROM oe_boq_position p JOIN oe_boq_boq b ON p.boq_id = b.id WHERE b.project_id = $1 ",
    "AND ($2 = '' OR strpos(lower(p.ordinal), lower($2)) > 0 OR strpos(lower(p.description), lower($2)) > 0) ",
    "ORDER BY b.created_at, p.sort_order, p.ordinal LIMIT 200"
);

/// Whether a stored amount is absent, unreadable or nothing.
fn nothing(amount: Option<&str>) -> Result<bool, Stop> {
    let Some(text) = amount else { return Ok(true) };
    Ok(Num::read(py_strip(text))?.is_none_or(Num::is_zero))
}

/// A heading of the bill: no unit of its own and neither quantity nor rate.
fn heading(line: &Position) -> Result<bool, Stop> {
    let unit = py_strip(&line.unit);
    Ok((unit.is_empty() || unit.eq_ignore_ascii_case("section"))
        && nothing(line.quantity.as_deref())?
        && nothing(line.unit_rate.as_deref())?)
}

#[derive(Serialize)]
struct Line {
    position_id: Id,
    ordinal: String,
    description: String,
}

#[derive(Serialize)]
struct Lines {
    items: Vec<Line>,
    truncated: bool,
}

async fn boq_lines(ctx: Ctx, user: Principal) -> Outcome {
    let asked = Search::read(&ctx)?;
    if !ctx.holds(&user, "boq.read")? {
        return Err(Stop::Forward("Python words this refusal"));
    }
    projects::check(&ctx.pool, asked.project, &user, Rule::Shared).await?;
    let rows: Vec<Position> =
        sqlx::query_as(POSITIONS).bind(asked.project).bind(asked.wanted).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut items = Vec::new();
    let mut truncated = false;
    for row in rows {
        if heading(&row)? {
            continue;
        }
        if items.len() == LINES {
            truncated = true;
            break;
        }
        items.push(Line { position_id: row.id, ordinal: row.ordinal, description: row.description });
    }
    Reply::json(&Lines { items, truncated })
}
