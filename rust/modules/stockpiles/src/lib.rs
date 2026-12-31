//! Stockpiles: the piles of a project with their surveys, one pile, and the totals.

mod edit;
mod write;

use http::Method;
use std::collections::HashMap;

use http::StatusCode;
use oe_core::{
    Access, Ctx, Db, Module, Outcome, PageQuery, Principal, Refusal, Reply, Rule, State, Stop, ask, moment,
    num::Num,
    projects,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

const PERMISSION: Option<&str> = Some("survey.read");
const UNWRITTEN: Stop = Stop::Forward("a survey could not be written");

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: PERMISSION, rule: Rule::Shared };
    let by_row = Access::NoProject { permission: PERMISSION, reason: "the handler checks the project of the pile" };
    let removal =
        Access::NoProject { permission: Some("survey.write"), reason: "the handler checks the project of the pile" };
    edit::declare(Module::new("stockpiles"))
        .get("list_stockpiles", "/api/v1/stockpiles/projects/{project_id}/stockpiles", of_project, State::On, listed)
        .reading(|ctx| {
            locale(ctx)?;
            page(ctx).map(drop)
        })
        .get("summary", "/api/v1/stockpiles/projects/{project_id}/summary", of_project, State::On, summary)
        .get("get_stockpile", "/api/v1/stockpiles/stockpiles/{stockpile_id}", by_row, State::On, one)
        .write(
            "delete_survey",
            Method::DELETE,
            "/api/v1/stockpiles/surveys/{survey_id}",
            removal,
            State::On,
            write::delete,
        )
        .write(
            "delete_stockpile",
            Method::DELETE,
            "/api/v1/stockpiles/stockpiles/{stockpile_id}",
            removal,
            State::On,
            write::delete_stockpile,
        )
        .write(
            "propose_adjustment",
            Method::POST,
            "/api/v1/stockpiles/surveys/{survey_id}/propose-adjustment",
            removal,
            State::On,
            write::propose,
        )
}

fn locale(ctx: &Ctx) -> Result<&str, Stop> {
    Ok(ask::text(ctx, "locale", 0, 10)?.unwrap_or("en"))
}

fn page(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 1000, 5000)
}

macro_rules! piles {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.project_id, t.code, t.name, t.material, t.location_note, t.base_surface_id, t.base_name, ",
            "t.site_inventory_item_id, t.book_tonnes::float8 AS book_tonnes, ",
            "t.variance_tolerance_pct::float8 AS variance_tolerance_pct, t.note, ",
            moment!("t.created_at"),
            " AS created_at FROM oe_stockpile t WHERE ",
            $rest
        )
    };
}
pub(crate) use piles;

const SURVEYS: &str = concat!(
    "SELECT t.id, t.stockpile_id, to_char(t.surveyed_on, 'YYYY-MM-DD') AS surveyed_on, t.source_kind, ",
    "t.pile_surface_id, t.pile_name, t.volume_m3::float8 AS volume_m3, t.cell_size_m::float8 AS cell_size_m, ",
    "t.coverage_pct::float8 AS coverage_pct, t.crs_epsg, t.density_t_m3::float8 AS density_t_m3, t.density_source, ",
    "t.tonnes::float8 AS tonnes, t.book_tonnes::float8 AS book_tonnes, t.variance_t::float8 AS variance_t, ",
    "t.variance_pct::float8 AS variance_pct, t.status, t.note, ",
    moment!("t.created_at"),
    " AS created_at FROM oe_stockpile_survey t WHERE t.stockpile_id = ANY($1) ",
    "ORDER BY t.surveyed_on DESC, t.created_at DESC"
);

/// The latest proposal of every survey.
const ADJUSTMENTS: &str = concat!(
    "SELECT DISTINCT ON (t.survey_id) t.id, t.survey_id, t.stockpile_id, t.delta_t::float8 AS delta_t, t.status, ",
    "t.movement_id, t.note, t.confirmed_by_name, ",
    moment!("t.confirmed_at"),
    " AS confirmed_at, ",
    moment!("t.created_at"),
    " AS created_at FROM oe_stockpile_adjustment t JOIN oe_stockpile_survey s ON s.id = t.survey_id ",
    "WHERE s.stockpile_id = ANY($1) ORDER BY t.survey_id, t.created_at DESC, t.id DESC"
);

const ONE_ADJUSTMENT: &str = concat!(
    "SELECT id, survey_id, stockpile_id, delta_t::float8 AS delta_t, status, movement_id, note, confirmed_by_name, ",
    moment!("confirmed_at"),
    " AS confirmed_at, ",
    moment!("created_at"),
    " AS created_at FROM oe_stockpile_adjustment WHERE id = $1"
);

#[derive(Serialize)]
struct Finding {
    rule_id: &'static str,
    severity: &'static str,
    message: String,
    suggestion: &'static str,
    element_ref: String,
}

#[derive(Serialize, FromRow)]
struct Adjustment {
    id: Id,
    survey_id: Id,
    stockpile_id: Id,
    delta_t: f64,
    status: String,
    movement_id: Option<Id>,
    note: String,
    confirmed_by_name: String,
    confirmed_at: Option<String>,
    created_at: Option<String>,
}

#[derive(Serialize, FromRow)]
struct Survey {
    id: Id,
    stockpile_id: Id,
    surveyed_on: String,
    source_kind: String,
    pile_surface_id: Option<Id>,
    pile_name: String,
    volume_m3: f64,
    cell_size_m: Option<f64>,
    coverage_pct: Option<f64>,
    crs_epsg: Option<i32>,
    density_t_m3: f64,
    density_source: String,
    tonnes: f64,
    book_tonnes: Option<f64>,
    variance_t: Option<f64>,
    variance_pct: Option<f64>,
    status: String,
    note: String,
    #[sqlx(skip)]
    findings: Vec<Finding>,
    #[sqlx(skip)]
    adjustment: Option<Adjustment>,
    created_at: Option<String>,
}

#[derive(FromRow)]
struct Pile {
    id: Id,
    project_id: Id,
    code: String,
    name: String,
    material: String,
    location_note: String,
    base_surface_id: Option<Id>,
    base_name: String,
    site_inventory_item_id: Option<Id>,
    book_tonnes: Option<f64>,
    variance_tolerance_pct: Option<f64>,
    note: String,
    created_at: Option<String>,
}

#[derive(Serialize)]
struct Shown {
    id: Id,
    project_id: Id,
    code: String,
    name: String,
    material: String,
    location_note: String,
    base_surface_id: Option<Id>,
    base_name: String,
    site_inventory_item_id: Option<Id>,
    book_tonnes: Option<f64>,
    variance_tolerance_pct: Option<f64>,
    note: String,
    survey_count: usize,
    last_survey: Option<Value>,
    created_at: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    surveys: Option<Vec<Survey>>,
}

/// `f"{value:.2f}"` without the zeros at its end.
fn short(value: f64) -> String {
    let text = format!("{value:.2}");
    text.trim_end_matches('0').trim_end_matches('.').to_owned()
}

/// What the two rules of a survey find. Other languages than English are worded by Python.
fn findings(survey: &Survey, pile: &Pile, locale: &str) -> Result<Vec<Finding>, Stop> {
    let mut found = Vec::new();
    let mut find = |rule_id, message, suggestion| {
        found.push(Finding { rule_id, severity: "warning", message, suggestion, element_ref: pile.code.clone() });
    };
    if py_strip(&survey.density_source).to_lowercase() == "assumed" {
        find(
            "STK-001",
            "The density is assumed, not measured: the tonnes are only as reliable as that guess.".to_owned(),
            "Weigh a sample or take the density from the supplier's delivery notes.",
        );
    }
    let tolerance = pile.variance_tolerance_pct.unwrap_or(3.0);
    if let Some(percent) = survey.variance_pct.filter(|percent| percent.abs() > tolerance) {
        find(
            "STK-002",
            format!(
                "The survey differs from the book stock by {} %, beyond the {} % tolerance.",
                short(percent),
                short(tolerance)
            ),
            "Check the density and the base surface, then propose an adjustment and confirm it if the gap is real.",
        );
    }
    if !found.is_empty() && locale != "en" {
        return Err(Stop::Forward("a finding in another language than English"));
    }
    Ok(found)
}

async fn shown(pool: &Db, piles: Vec<Pile>, locale: &str, detail: bool) -> Result<Vec<Shown>, Stop> {
    let ids: Vec<&str> = piles.iter().map(|pile| pile.id.0.as_str()).collect();
    let surveys: Vec<Survey> = sqlx::query_as(SURVEYS).bind(&ids).fetch_all(pool).await.map_err(failed)?;
    let adjustments: Vec<Adjustment> = sqlx::query_as(ADJUSTMENTS).bind(&ids).fetch_all(pool).await.map_err(failed)?;
    assemble(piles, surveys, adjustments, locale, detail)
}

/// The piles with what was read about them.
fn assemble(
    piles: Vec<Pile>,
    surveys: Vec<Survey>,
    adjustments: Vec<Adjustment>,
    locale: &str,
    detail: bool,
) -> Result<Vec<Shown>, Stop> {
    let mut adjustments: HashMap<String, Adjustment> =
        adjustments.into_iter().map(|adjustment| (adjustment.survey_id.0.clone(), adjustment)).collect();
    let mut of_pile: HashMap<String, Vec<Survey>> = HashMap::new();
    for survey in surveys {
        of_pile.entry(survey.stockpile_id.0.clone()).or_default().push(survey);
    }
    let mut shown = Vec::with_capacity(piles.len());
    for pile in piles {
        let mut surveys = of_pile.remove(&pile.id.0).unwrap_or_default();
        for survey in &mut surveys {
            survey.findings = findings(survey, &pile, locale)?;
            survey.adjustment = adjustments.remove(&survey.id.0);
        }
        shown.push(Shown {
            id: pile.id,
            project_id: pile.project_id,
            code: pile.code,
            name: pile.name,
            material: pile.material,
            location_note: pile.location_note,
            base_surface_id: pile.base_surface_id,
            base_name: pile.base_name,
            site_inventory_item_id: pile.site_inventory_item_id,
            book_tonnes: pile.book_tonnes,
            variance_tolerance_pct: pile.variance_tolerance_pct,
            note: pile.note,
            survey_count: surveys.len(),
            last_survey: surveys.first().map(serde_json::to_value).transpose().map_err(|_| UNWRITTEN)?,
            created_at: pile.created_at,
            surveys: detail.then_some(surveys),
        });
    }
    Ok(shown)
}

#[derive(Serialize)]
struct Listed {
    items: Vec<Shown>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn listed(ctx: Ctx, _: Principal) -> Outcome {
    let (locale, page, project) = (locale(&ctx)?, page(&ctx)?, ctx.project()?);
    let total = sqlx::query_scalar("SELECT count(*) FROM oe_stockpile WHERE project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;
    let piles = sqlx::query_as(piles!("t.project_id = $1 ORDER BY t.code LIMIT $2 OFFSET $3"))
        .bind(project)
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let items = shown(&ctx.pool, piles, locale, false).await?;
    Reply::json(&Listed { items, total, offset: page.offset, limit: page.limit })
}

async fn one(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("stockpile_id")?;
    let locale = locale(&ctx)?;
    let pile: Pile = sqlx::query_as(piles!("t.id = $1"))
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?
        .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Stockpile not found"))?;
    projects::check(&ctx.pool, &pile.project_id.0, &user, Rule::Shared).await?;
    let shown = shown(&ctx.pool, vec![pile], locale, true).await?;
    Reply::json(&shown.first())
}

#[derive(Serialize)]
struct Summary {
    stockpiles: usize,
    surveyed_tonnes: f64,
    book_tonnes: f64,
    variance_pct: Option<f64>,
    surveyed_stockpiles: usize,
}

const LATEST: &str = "\
    SELECT DISTINCT ON (stockpile_id) tonnes::text, book_tonnes::text FROM oe_stockpile_survey \
     WHERE project_id = $1 ORDER BY stockpile_id, surveyed_on DESC, created_at DESC";

fn read(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored quantity that is not finite"))
}

async fn summary(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let books: Vec<Option<String>> =
        sqlx::query_scalar("SELECT book_tonnes::text FROM oe_stockpile WHERE project_id = $1")
            .bind(project)
            .fetch_all(&ctx.pool)
            .await?;
    let latest: Vec<(String, Option<String>)> = sqlx::query_as(LATEST).bind(project).fetch_all(&ctx.pool).await?;
    let (mut surveyed, mut at_survey, mut book) = (Num::ZERO, Num::ZERO, Num::ZERO);
    for tonnes in books.iter().flatten() {
        book = book.plus(read(tonnes)?)?;
    }
    for (tonnes, expected) in &latest {
        surveyed = surveyed.plus(read(tonnes)?)?;
        if let Some(expected) = expected {
            at_survey = at_survey.plus(read(expected)?)?;
        }
    }
    // Without a book, or with one that adds up to nothing, there is no share to tell.
    let variance = if at_survey.is_zero() {
        None
    } else {
        let gap = surveyed.minus(at_survey)?.round(2)?;
        Some(gap.over(at_survey)?.times(Num::HUNDRED)?.round(2)?.float()?)
    };
    Reply::json(&Summary {
        stockpiles: books.len(),
        surveyed_tonnes: surveyed.float()?,
        book_tonnes: book.float()?,
        variance_pct: variance,
        surveyed_stockpiles: latest.len(),
    })
}

#[cfg(test)]
mod tests {
    use super::short;

    #[test]
    fn zeros_at_the_end_go() {
        assert_eq!([10.0, 2.5, -0.05, 0.0].map(short), ["10", "2.5", "-0.05", "0"]);
    }
}
