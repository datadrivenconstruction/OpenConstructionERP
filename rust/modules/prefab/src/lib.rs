//! Off-site units: the register, one unit with its production events, the board and the figures.
//!
//! What a unit is worth is read from the linked bill position or assembly, never stored.

mod write;

use http::{Method, StatusCode};
use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State, Stop,
    json::texts,
    moment,
    num::Num,
    projects,
    text::{id, py_strip},
};
use serde::Serialize;
use serde_json::{Map, Value};

/// The production stages in their order.
const STAGES: [&str; 7] =
    ["design", "approved_for_production", "in_production", "qa", "dispatched", "delivered", "installed"];
const UNIT_TYPES: [&str; 7] = ["pod", "panel", "module", "skid", "rebar_cage", "volumetric", "other"];
/// The first stage a unit can only reach through the quality gate.
const AFTER_QA: usize = 4;
/// Upper bound on the units of one board.
const BOARD: i64 = 1000;

#[must_use]
pub fn module() -> Module {
    let permission = Some("prefab.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project of the unit" };
    let vocabulary = Access::Permission("prefab.read");
    Module::new("prefab")
        .get("stages", "/api/v1/prefab/stages", vocabulary, State::On, stages)
        .get("stages_slash", "/api/v1/prefab/stages/", vocabulary, State::On, stages)
        .get("stats", "/api/v1/prefab/stats", of_project, State::On, stats)
        .get("stats_slash", "/api/v1/prefab/stats/", of_project, State::On, stats)
        .get("board", "/api/v1/prefab/board", of_project, State::On, board)
        .get("board_slash", "/api/v1/prefab/board/", of_project, State::On, board)
        .get("units", "/api/v1/prefab/units", of_project, State::On, units)
        .reading(|ctx| Filter::read(ctx).map(drop))
        .get("units_slash", "/api/v1/prefab/units/", of_project, State::On, units)
        .reading(|ctx| Filter::read(ctx).map(drop))
        .get("unit", "/api/v1/prefab/units/{unit_id}", by_id, State::On, unit)
        .get("events", "/api/v1/prefab/units/{unit_id}/events/", by_id, State::On, events)
        .write(
            "delete_unit",
            Method::DELETE,
            "/api/v1/prefab/units/{unit_id}",
            Access::NoProject {
                permission: Some("prefab.write"),
                reason: "the handler checks the project of the unit",
            },
            State::On,
            write::delete_unit,
        )
        .write_body(
            "update_unit",
            Method::PATCH,
            "/api/v1/prefab/units/{unit_id}",
            Access::NoProject {
                permission: Some("prefab.write"),
                reason: "the handler checks the project of the unit",
            },
            State::On,
            write::update_unit,
        )
        .write_body(
            "link_unit",
            Method::PATCH,
            "/api/v1/prefab/units/{unit_id}/link",
            Access::NoProject {
                permission: Some("prefab.write"),
                reason: "the handler checks the project of the unit",
            },
            State::On,
            write::link_unit,
        )
}

#[derive(Serialize)]
struct Stage {
    stage: &'static str,
    index: usize,
    is_post_qa: bool,
}

#[derive(Serialize)]
struct Vocabulary {
    stages: Vec<Stage>,
    unit_types: [&'static str; 7],
}

async fn stages(_: Ctx, _: Principal) -> Outcome {
    let stages = STAGES.into_iter().enumerate();
    Reply::json(&Vocabulary {
        stages: stages.map(|(index, stage)| Stage { stage, index, is_post_qa: index >= AFTER_QA }).collect(),
        unit_types: UNIT_TYPES,
    })
}

#[derive(Serialize)]
struct Stats {
    total: i64,
    by_status: Map<String, Value>,
    by_type: Map<String, Value>,
}

async fn counted(ctx: &Ctx, query: &'static str, project: &str) -> Result<Map<String, Value>, Stop> {
    let rows: Vec<(String, i64)> = sqlx::query_as(query).bind(project).fetch_all(&ctx.pool).await?;
    Ok(rows.into_iter().map(|(key, count)| (key, count.into())).collect())
}

async fn stats(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_prefab_unit WHERE project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;
    let by_status =
        counted(&ctx, "SELECT status, count(*) FROM oe_prefab_unit WHERE project_id = $1 GROUP BY status", project)
            .await?;
    let by_type = counted(
        &ctx,
        "SELECT unit_type, count(*) FROM oe_prefab_unit WHERE project_id = $1 GROUP BY unit_type",
        project,
    )
    .await?;
    Reply::json(&Stats { total, by_status, by_type })
}

#[derive(sqlx::FromRow)]
struct Row {
    id: String,
    project_id: String,
    r#ref: String,
    unit_type: String,
    status: String,
    target_install_date: Option<String>,
    drawing_ref: Option<String>,
    bim_element_ids: Option<String>,
    notes: Option<String>,
    created_by: Option<String>,
    qr_token: Option<String>,
    delivery_note_ref: Option<String>,
    element_ref: Option<String>,
    created_at: String,
    updated_at: String,
    boq_position_id: Option<String>,
    assembly_id: Option<String>,
    position_rate: Option<String>,
    assembly_rate: Option<String>,
}

#[derive(Serialize)]
struct Unit {
    id: String,
    project_id: String,
    r#ref: String,
    unit_type: String,
    status: String,
    target_install_date: Option<String>,
    drawing_ref: Option<String>,
    bim_element_ids: Option<Vec<String>>,
    notes: Option<String>,
    created_by: Option<String>,
    qr_token: Option<String>,
    delivery_note_ref: Option<String>,
    element_ref: Option<String>,
    created_at: String,
    updated_at: String,
    boq_position_id: Option<String>,
    assembly_id: Option<String>,
    cost_basis: Option<Num>,
    cost_source: Option<&'static str>,
    completed_fraction: f64,
    earned_value: Option<Num>,
}

/// The place of a stage in the lifecycle, the first one for a stage that is none.
fn place(status: &str) -> usize {
    let status = py_strip(status).to_lowercase();
    STAGES.iter().position(|stage| *stage == status).unwrap_or(0)
}

/// Python's `round(place / 6, 4)`.
fn fraction(place: usize) -> f64 {
    [0.0, 0.1667, 0.3333, 0.5, 0.6667, 0.8333, 1.0][place]
}

/// A stored rate as `Decimal` reads it; what it refuses is no rate.
fn rate(text: &str) -> Result<Option<Num>, Stop> {
    let lower = text.to_ascii_lowercase();
    if lower.contains("nan") || lower.contains("inf") {
        return Err(Stop::Forward("a rate that is no number"));
    }
    Num::read(text)
}

/// The share of the basis that the production has earned, to the cent.
fn earned(basis: Num, place: usize) -> Result<Num, Stop> {
    if place == 0 {
        return Ok(Num::ZERO);
    }
    basis.times(Num::new(place as u128, 0))?.over(Num::new(6, 0))?.round(2)
}

impl Unit {
    fn new(row: Row) -> Result<Self, Stop> {
        let place = place(&row.status);
        let linked = match (row.position_rate, row.assembly_rate) {
            (Some(rate), _) => Some((rate, "boq_position")),
            (None, Some(rate)) => Some((rate, "assembly")),
            (None, None) => None,
        };
        let cost_source = linked.as_ref().map(|(_, source)| *source);
        let cost_basis = match &linked {
            Some((text, _)) => rate(text)?,
            None => None,
        };
        let bim_element_ids = match row.bim_element_ids {
            // A stored `null` is no list, which `texts` would read as an empty one.
            Some(stored) if stored != "null" => Some(texts(&stored)?),
            _ => None,
        };
        Ok(Self {
            id: id(row.id)?,
            project_id: id(row.project_id)?,
            r#ref: row.r#ref,
            unit_type: row.unit_type,
            status: row.status,
            target_install_date: row.target_install_date,
            drawing_ref: row.drawing_ref,
            bim_element_ids,
            notes: row.notes,
            created_by: row.created_by,
            qr_token: row.qr_token,
            delivery_note_ref: row.delivery_note_ref,
            element_ref: row.element_ref,
            created_at: row.created_at,
            updated_at: row.updated_at,
            boq_position_id: row.boq_position_id.map(id).transpose()?,
            assembly_id: row.assembly_id.map(id).transpose()?,
            cost_basis,
            cost_source,
            completed_fraction: fraction(place),
            earned_value: cost_basis.map(|basis| earned(basis, place)).transpose()?,
        })
    }
}

macro_rules! units {
    ($rest:literal) => {
        concat!(
            "SELECT u.id, u.project_id, u.ref, u.unit_type, u.status, ",
            "to_char(u.target_install_date, 'YYYY-MM-DD') AS target_install_date, u.drawing_ref, ",
            "u.bim_element_ids::text AS bim_element_ids, u.notes, u.created_by, u.qr_token, u.delivery_note_ref, ",
            "u.element_ref, ",
            moment!("u.created_at"),
            " AS created_at, ",
            moment!("u.updated_at"),
            " AS updated_at, u.boq_position_id, u.assembly_id, p.unit_rate AS position_rate, ",
            "a.total_rate AS assembly_rate FROM oe_prefab_unit u ",
            "LEFT JOIN oe_boq_position p ON p.id = u.boq_position_id ",
            "LEFT JOIN oe_assemblies_assembly a ON a.id = u.assembly_id WHERE ",
            $rest
        )
    };
}

const OF_PROJECT: &str = units!(
    "u.project_id = $1 AND ($2::text IS NULL OR u.status = $2) AND ($3::text IS NULL OR u.unit_type = $3) \
     ORDER BY u.ref LIMIT $4 OFFSET $5"
);
const ONE: &str = units!("u.id = $1");

struct Filter<'a> {
    page: PageQuery,
    status: Option<&'a str>,
    unit_type: Option<&'a str>,
}

impl<'a> Filter<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let (status, unit_type) = (ctx.query("status"), ctx.query("type"));
        if [status, unit_type].iter().flatten().any(|value| value.contains('\0')) {
            return Err(Stop::Forward("a filter that the database refuses"));
        }
        Ok(Self { page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?, status, unit_type })
    }
}

async fn found(ctx: &Ctx, project: &str, filter: &Filter<'_>, limit: i64) -> Result<Vec<Unit>, Stop> {
    let rows: Vec<Row> = sqlx::query_as(OF_PROJECT)
        .bind(project)
        .bind(filter.status)
        .bind(filter.unit_type)
        .bind(limit)
        .bind(filter.page.offset)
        .fetch_all(&ctx.pool)
        .await?;
    rows.into_iter().map(Unit::new).collect()
}

async fn units(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let filter = Filter::read(&ctx)?;
    Reply::json(&found(&ctx, project, &filter, filter.page.limit).await?)
}

#[derive(Serialize)]
struct Column {
    stage: String,
    count: usize,
    units: Vec<Unit>,
}

#[derive(Serialize)]
struct Board<'a> {
    project_id: &'a str,
    total: i64,
    columns: Vec<Column>,
}

async fn board(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_prefab_unit WHERE project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;
    // The board takes no filter and no page, whatever the query says.
    let all = Filter { page: PageQuery::read(None, None, 50, 100)?, status: None, unit_type: None };
    let mut columns: Vec<Column> =
        STAGES.iter().map(|stage| Column { stage: (*stage).to_owned(), count: 0, units: Vec::new() }).collect();
    for unit in found(&ctx, project, &all, BOARD).await? {
        // A stage outside the lifecycle gets a column of its own, after the others.
        let at = columns.iter().position(|column| column.stage == unit.status).unwrap_or_else(|| {
            columns.push(Column { stage: unit.status.clone(), count: 0, units: Vec::new() });
            columns.len() - 1
        });
        columns[at].count += 1;
        columns[at].units.push(unit);
    }
    Reply::json(&Board { project_id: project, total, columns })
}

/// The unit, if the caller may open its project.
async fn opened(ctx: &Ctx, user: &Principal, unit: &str) -> Result<(), Stop> {
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_prefab_unit WHERE id = $1")
        .bind(unit)
        .fetch_optional(&ctx.pool)
        .await?;
    let project = project.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Prefab unit not found"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(())
}

async fn unit(ctx: Ctx, user: Principal) -> Outcome {
    let unit = ctx.id("unit_id")?;
    opened(&ctx, &user, unit).await?;
    let row: Row = sqlx::query_as(ONE).bind(unit).fetch_one(&ctx.pool).await?;
    Reply::json(&Unit::new(row)?)
}

#[derive(sqlx::FromRow, Serialize)]
struct Event {
    id: String,
    unit_id: String,
    stage: String,
    from_stage: Option<String>,
    at: String,
    note: Option<String>,
    created_by: Option<String>,
}

const EVENTS: &str = concat!(
    "SELECT e.id, e.unit_id, e.stage, e.from_stage, ",
    moment!("e.at"),
    " AS at, e.note, e.created_by FROM oe_prefab_production_event e WHERE e.unit_id = $1 ORDER BY e.at DESC"
);

async fn events(ctx: Ctx, user: Principal) -> Outcome {
    let unit = ctx.id("unit_id")?;
    opened(&ctx, &user, unit).await?;
    let rows: Vec<Event> = sqlx::query_as(EVENTS).bind(unit).fetch_all(&ctx.pool).await?;
    Reply::json(&rows)
}
