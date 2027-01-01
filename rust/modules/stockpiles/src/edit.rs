//! Stockpiles and their surveys as they are typed. A survey measured from a surface, a point file and
//! the booking into the inventory are Python's, and so is every refusal but those of the server.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written,
    body::{amount, day, id, one_of, text},
    moment, new_id,
    num::Num,
    projects,
    stored::failed,
    text::py_strip,
};
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{ADJUSTMENTS, Adjustment, Pile, SURVEYS, Shown, Survey, assemble, findings, locale, piles, write::audit};

const DENSITY_SOURCES: [&str; 3] = ["measured", "supplier", "assumed"];
const SILENT: Events = Events::Silent("Python publishes nothing about a stockpile");

pub fn declare(module: Module) -> Module {
    let write = Some("survey.write");
    let project = Access::Project { permission: write, rule: Rule::Shared };
    let by_row = Access::NoProject { permission: write, reason: "the handler checks the project of the row" };
    module
        .write_body(
            "create_stockpile",
            Method::POST,
            "/api/v1/stockpiles/projects/{project_id}/stockpiles",
            project,
            State::On,
            create_stockpile,
        )
        .write_body(
            "update_stockpile",
            Method::PATCH,
            "/api/v1/stockpiles/stockpiles/{stockpile_id}",
            by_row,
            State::On,
            update_stockpile,
        )
        .write_body(
            "add_survey",
            Method::POST,
            "/api/v1/stockpiles/stockpiles/{stockpile_id}/surveys",
            by_row,
            State::On,
            add_survey,
        )
        .write_body(
            "update_survey",
            Method::PATCH,
            "/api/v1/stockpiles/surveys/{survey_id}",
            by_row,
            State::On,
            update_survey,
        )
        .write(
            "cancel_adjustment",
            Method::POST,
            "/api/v1/stockpiles/adjustments/{adjustment_id}/cancel",
            by_row,
            State::On,
            cancel_adjustment,
        )
}

/// A `float` sent as a number, within the range of the schema, which looks at it before it is rounded.
fn number(above: bool, most: u128) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        let sent = value.is_number().then(|| amount(value)).flatten()?;
        let low = sent.compare(Num::ZERO).ok()?;
        let fits = (low.is_gt() || !above && low.is_eq()) && sent.compare(Num::new(most, 0)).ok()?.is_le();
        fits.then_some(sent)
    }
}

fn date(value: &Value) -> Option<String> {
    day(value).and(value.as_str()).map(str::to_owned)
}

fn stored(value: &str) -> Result<Num, Stop> {
    Num::read(value)?.ok_or(Stop::Forward("a stored quantity that is not finite"))
}

fn optional(value: Option<&str>) -> Result<Option<Num>, Stop> {
    value.map(stored).transpose()
}

fn rounded(value: Option<Num>, places: u32) -> Result<Option<Num>, Stop> {
    value.map(|value| value.round(places)).transpose()
}

fn written(value: Option<Num>) -> Option<String> {
    value.map(|value| value.to_string())
}

fn same(a: Option<Num>, b: Option<Num>) -> Result<bool, Stop> {
    Ok(match (a, b) {
        (Some(a), Some(b)) => a.compare(b)?.is_eq(),
        (None, None) => true,
        _ => false,
    })
}

/// Put a quantity where it differs, as the ORM does.
fn set_number(update: &mut Update, column: &'static str, old: Option<Num>, new: Option<Num>) -> Result<(), Stop> {
    if !same(old, new)? {
        update.put(column, written(new), "::text::numeric");
    }
    Ok(())
}

/// `calc.tonnes` and `calc.variance`.
struct Figures {
    tonnes: Num,
    book: Option<Num>,
    delta: Option<Num>,
    percent: Option<Num>,
}

fn figures(volume: Num, density: Num, book: Option<Num>) -> Result<Figures, Stop> {
    let tonnes = volume.round(3)?.times(density)?.round(2)?;
    let delta = book.map(|book| tonnes.minus(book).and_then(|gap| gap.round(2))).transpose()?;
    let percent = match (delta, book) {
        (Some(delta), Some(book)) if !book.is_zero() => Some(delta.over(book)?.times(Num::HUNDRED)?.round(2)?),
        _ => None,
    };
    Ok(Figures { tonnes, book, delta, percent })
}

async fn pile(change: &mut Change, id: &str) -> Result<Pile, Stop> {
    let found: Option<Pile> = sqlx::query_as(piles!("t.id = $1 FOR NO KEY UPDATE"))
        .bind(id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    found.ok_or(Stop::Forward("no such stockpile"))
}

/// One pile as the API shows it, read in the transaction of the change. Always in English, as Python does here.
async fn detail(ctx: &Ctx, change: &mut Change, id: &str) -> Result<Shown, Stop> {
    let pile = pile(change, id).await?;
    let ids = [id];
    let surveys: Vec<Survey> = sqlx::query_as(SURVEYS).bind(&ids[..]).fetch_all(change.db()).await.map_err(failed)?;
    let adjustments: Vec<Adjustment> =
        sqlx::query_as(ADJUSTMENTS).bind(&ids[..]).fetch_all(change.db()).await.map_err(failed)?;
    let shown = assemble(ctx, vec![pile], surveys, adjustments, "en", true)?;
    shown.into_iter().next().ok_or(Stop::Forward("a stockpile that is gone"))
}

/// One survey with what the rules find and the given adjustment.
async fn survey_out(
    ctx: &Ctx,
    change: &mut Change,
    pile_id: &str,
    survey_id: &str,
    adjustment: Option<Adjustment>,
    language: &str,
) -> Result<Survey, Stop> {
    let pile = pile(change, pile_id).await?;
    let ids = [pile_id];
    let surveys: Vec<Survey> = sqlx::query_as(SURVEYS).bind(&ids[..]).fetch_all(change.db()).await.map_err(failed)?;
    let mut survey =
        surveys.into_iter().find(|survey| survey.id.0 == survey_id).ok_or(Stop::Forward("a survey that is gone"))?;
    survey.findings = findings(ctx, &survey, &pile, language)?;
    survey.adjustment = adjustment;
    Ok(survey)
}

async fn surface_name(change: &mut Change, project: &str, surface: &str) -> Result<String, Stop> {
    let found: Option<String> =
        sqlx::query_scalar("SELECT name FROM oe_survey_surface WHERE id = $1 AND project_id = $2")
            .bind(surface)
            .bind(project)
            .fetch_optional(change.db())
            .await?;
    found.ok_or(Stop::Forward("a surface Python does not find"))
}

/// `_next_code`
fn next_code(codes: &[String]) -> String {
    let tail = |code: &String| code.strip_prefix("SP-")?.parse::<u64>().ok();
    format!("SP-{:03}", codes.iter().filter_map(tail).max().unwrap_or(0) + 1)
}

struct NewPile {
    name: String,
    material: String,
    location_note: String,
    base_surface_id: Option<String>,
    book_tonnes: Option<Num>,
    tolerance: Option<Num>,
    item_id: Option<String>,
    note: String,
}

impl Input for NewPile {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let points = fields.get("base_text", text(0, 6_000_000))?.or(String::new())?;
        if !py_strip(&points).is_empty() {
            return Err(Stop::Forward("a point file to read"));
        }
        fields.get("base_filename", text(0, 255))?.or(String::new())?;
        Ok(Self {
            name: fields.get("name", text(1, 255))?.required()?,
            material: fields.get("material", text(0, 120))?.or(String::new())?,
            location_note: fields.get("location_note", text(0, 255))?.or(String::new())?,
            base_surface_id: fields.get("base_surface_id", id)?.optional(),
            book_tonnes: fields.get("book_tonnes", number(false, 10_000_000_000))?.optional(),
            tolerance: fields.get("variance_tolerance_pct", number(false, 100))?.optional(),
            item_id: fields.get("site_inventory_item_id", id)?.optional(),
            note: fields.get("note", text(0, 2000))?.or(String::new())?,
        })
    }
}

async fn create_stockpile(ctx: Ctx, user: Principal, new: NewPile, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let base_name = match &new.base_surface_id {
        Some(surface) => surface_name(&mut change, &project, surface).await?,
        None => String::new(),
    };
    let codes: Vec<String> = sqlx::query_scalar("SELECT code FROM oe_stockpile WHERE project_id = $1")
        .bind(&project)
        .fetch_all(change.db())
        .await?;
    let code = next_code(&codes);
    let pile_id = new_id();
    sqlx::query(
        "INSERT INTO oe_stockpile (id, created_at, updated_at, project_id, code, name, material, location_note, \
         base_surface_id, base_name, site_inventory_item_id, book_tonnes, variance_tolerance_pct, note, created_by) \
         SELECT $1, c, c, $2, $3, $4, $5, $6, $7, $8, $9, $10::text::numeric, $11::text::numeric, $12, $13 \
         FROM clock_timestamp() c",
    )
    .bind(&pile_id)
    .bind(&project)
    .bind(&code)
    .bind(py_strip(&new.name))
    .bind(py_strip(&new.material))
    .bind(py_strip(&new.location_note))
    .bind(&new.base_surface_id)
    .bind(&base_name)
    .bind(&new.item_id)
    .bind(written(rounded(new.book_tonnes, 3)?))
    .bind(written(rounded(new.tolerance, 2)?))
    .bind(&new.note)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let details = Map::from_iter([("code".to_owned(), json!(code)), ("project_id".to_owned(), json!(project))]);
    let entry = audit(&mut change, &user, ("create", "stockpile"), pile_id.clone(), details).await?;
    let reply = Reply::json(&detail(&ctx, &mut change, &pile_id).await?)?.created();
    Ok(change.done(reply, History::Rows(vec![entry]), SILENT))
}

struct PilePatch {
    name: Option<Option<String>>,
    material: Option<Option<String>>,
    location_note: Option<Option<String>>,
    base_surface_id: Option<Option<String>>,
    book_tonnes: Option<Option<Num>>,
    tolerance: Option<Option<Num>>,
    item_id: Option<Option<String>>,
    note: Option<Option<String>>,
}

impl Input for PilePatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", text(1, 255))?.sent(),
            material: fields.get("material", text(0, 120))?.sent(),
            location_note: fields.get("location_note", text(0, 255))?.sent(),
            base_surface_id: fields.get("base_surface_id", id)?.sent(),
            book_tonnes: fields.get("book_tonnes", number(false, 10_000_000_000))?.sent(),
            tolerance: fields.get("variance_tolerance_pct", number(false, 100))?.sent(),
            item_id: fields.get("site_inventory_item_id", id)?.sent(),
            note: fields.get("note", text(0, 2000))?.sent(),
        })
    }
}

impl PilePatch {
    /// The names that were sent, sorted as `sorted(model_fields_set)`.
    fn sent(&self) -> Vec<&'static str> {
        [
            ("base_surface_id", self.base_surface_id.is_some()),
            ("book_tonnes", self.book_tonnes.is_some()),
            ("location_note", self.location_note.is_some()),
            ("material", self.material.is_some()),
            ("name", self.name.is_some()),
            ("note", self.note.is_some()),
            ("site_inventory_item_id", self.item_id.is_some()),
            ("variance_tolerance_pct", self.tolerance.is_some()),
        ]
        .into_iter()
        .filter_map(|(name, sent)| sent.then_some(name))
        .collect()
    }
}

#[derive(FromRow)]
struct OldPile {
    project_id: String,
    code: String,
    name: String,
    material: String,
    location_note: String,
    base_surface_id: Option<String>,
    base_name: String,
    site_inventory_item_id: Option<String>,
    book_tonnes: Option<String>,
    variance_tolerance_pct: Option<String>,
    note: String,
}

/// A survey as it is stored, with what the arithmetic needs.
#[derive(FromRow)]
struct OldSurvey {
    id: String,
    project_id: String,
    stockpile_id: String,
    surveyed_on: String,
    source_kind: String,
    pile_surface_id: Option<String>,
    pile_name: String,
    volume_m3: String,
    cell_size_m: Option<String>,
    coverage_pct: Option<String>,
    crs_epsg: Option<i32>,
    density_t_m3: String,
    density_source: String,
    tonnes: String,
    book_tonnes: Option<String>,
    variance_t: Option<String>,
    variance_pct: Option<String>,
    status: String,
    note: String,
}

macro_rules! old_surveys {
    ($rest:literal) => {
        concat!(
            "SELECT id, project_id, stockpile_id, to_char(surveyed_on, 'YYYY-MM-DD') AS surveyed_on, source_kind, ",
            "pile_surface_id, pile_name, volume_m3::text AS volume_m3, cell_size_m::text AS cell_size_m, ",
            "coverage_pct::text AS coverage_pct, crs_epsg, density_t_m3::text AS density_t_m3, density_source, ",
            "tonnes::text AS tonnes, book_tonnes::text AS book_tonnes, variance_t::text AS variance_t, ",
            "variance_pct::text AS variance_pct, status, note FROM oe_stockpile_survey WHERE ",
            $rest
        )
    };
}

async fn update_stockpile(ctx: Ctx, user: Principal, patch: PilePatch, mut change: Change) -> Result<Written, Stop> {
    let pile_id = ctx.id("stockpile_id")?.to_owned();
    let old: Option<OldPile> = sqlx::query_as(
        "SELECT project_id, code, name, material, location_note, base_surface_id, base_name, site_inventory_item_id, \
         book_tonnes::text AS book_tonnes, variance_tolerance_pct::text AS variance_tolerance_pct, note \
         FROM oe_stockpile WHERE id = $1 FOR NO KEY UPDATE",
    )
    .bind(&pile_id)
    .fetch_optional(change.db())
    .await?;
    let old = old.ok_or(Stop::Forward("no such stockpile"))?;
    projects::check(&ctx.pool, &old.project_id, &user, Rule::Shared).await?;
    let sent = patch.sent();
    let recomputes = patch.book_tonnes.is_some() || patch.base_surface_id.is_some();
    let mut update = Update::new("oe_stockpile");
    if let Some(Some(name)) = patch.name {
        update.set("name", &old.name, py_strip(&name).to_owned());
    }
    if let Some(Some(material)) = patch.material {
        update.set("material", &old.material, py_strip(&material).to_owned());
    }
    if let Some(Some(location)) = patch.location_note {
        update.set("location_note", &old.location_note, py_strip(&location).to_owned());
    }
    if let Some(Some(note)) = patch.note {
        update.set("note", &old.note, note);
    }
    if let Some(surface) = patch.base_surface_id {
        let base_name = match &surface {
            Some(surface) => surface_name(&mut change, &old.project_id, surface).await?,
            None => String::new(),
        };
        update.set("base_surface_id", &old.base_surface_id, surface);
        update.set("base_name", &old.base_name, base_name);
    }
    if let Some(tolerance) = patch.tolerance {
        let before = optional(old.variance_tolerance_pct.as_deref())?;
        set_number(&mut update, "variance_tolerance_pct", before, rounded(tolerance, 2)?)?;
    }
    if let Some(item) = patch.item_id {
        update.set("site_inventory_item_id", &old.site_inventory_item_id, item);
    }
    let mut book = optional(old.book_tonnes.as_deref())?;
    if let Some(sent_book) = patch.book_tonnes {
        let new = rounded(sent_book, 3)?;
        set_number(&mut update, "book_tonnes", book, new)?;
        book = new;
    }
    update.run(&pile_id, change.db()).await?;
    if recomputes {
        let open: Vec<OldSurvey> =
            sqlx::query_as(old_surveys!("stockpile_id = $1 AND status = 'open' ORDER BY id FOR NO KEY UPDATE"))
                .bind(&pile_id)
                .fetch_all(change.db())
                .await?;
        for survey in &open {
            if survey.source_kind == "surface" {
                return Err(Stop::Forward("a survey measured from a surface"));
            }
            let figures = figures(stored(&survey.volume_m3)?, stored(&survey.density_t_m3)?, book)?;
            let mut update = Update::new("oe_stockpile_survey");
            unmeasured(&mut update, survey)?;
            set_figures(&mut update, survey, &figures)?;
            update.run(&survey.id, change.db()).await?;
        }
    }
    let details = Map::from_iter([("code".to_owned(), json!(old.code)), ("fields".to_owned(), json!(sent))]);
    let entry = audit(&mut change, &user, ("update", "stockpile"), pile_id.clone(), details).await?;
    let reply = Reply::json(&detail(&ctx, &mut change, &pile_id).await?)?;
    Ok(change.done(reply, History::Rows(vec![entry]), SILENT))
}

/// `_measure` of a survey without a surface: what only a surface gives is emptied.
fn unmeasured(update: &mut Update, old: &OldSurvey) -> Result<(), Stop> {
    set_number(update, "cell_size_m", optional(old.cell_size_m.as_deref())?, None)?;
    set_number(update, "coverage_pct", optional(old.coverage_pct.as_deref())?, None)?;
    update.set("crs_epsg", &old.crs_epsg, None);
    Ok(())
}

fn set_figures(update: &mut Update, old: &OldSurvey, new: &Figures) -> Result<(), Stop> {
    set_number(update, "tonnes", Some(stored(&old.tonnes)?), Some(new.tonnes))?;
    set_number(update, "book_tonnes", optional(old.book_tonnes.as_deref())?, new.book)?;
    set_number(update, "variance_t", optional(old.variance_t.as_deref())?, new.delta)?;
    set_number(update, "variance_pct", optional(old.variance_pct.as_deref())?, new.percent)
}

struct NewSurvey {
    surveyed_on: Option<String>,
    volume: Num,
    density: Num,
    density_source: String,
    note: String,
}

impl Input for NewSurvey {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let points = fields.get("pile_text", text(0, 6_000_000))?.or(String::new())?;
        if !py_strip(&points).is_empty() || fields.get("pile_surface_id", id)?.optional().is_some() {
            return Err(Stop::Forward("a survey measured from a surface"));
        }
        fields.get("pile_filename", text(0, 255))?.or(String::new())?;
        // Typed volumes have no cell, whatever is sent.
        fields.get("cell_size_m", number(true, 1000))?.optional();
        Ok(Self {
            surveyed_on: fields.get("surveyed_on", date)?.optional(),
            volume: fields.get("volume_m3", number(true, 1_000_000_000))?.required()?,
            density: fields.get("density_t_m3", number(true, 25))?.required()?,
            density_source: fields.get("density_source", one_of(&DENSITY_SOURCES))?.or("assumed".to_owned())?,
            note: fields.get("note", text(0, 2000))?.or(String::new())?,
        })
    }
}

async fn add_survey(ctx: Ctx, user: Principal, new: NewSurvey, mut change: Change) -> Result<Written, Stop> {
    let language = locale(&ctx)?.to_owned();
    let pile_id = ctx.id("stockpile_id")?.to_owned();
    let pile = pile(&mut change, &pile_id).await?;
    let project = pile.project_id.0.clone();
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let book: Option<String> = sqlx::query_scalar("SELECT book_tonnes::text FROM oe_stockpile WHERE id = $1")
        .bind(&pile_id)
        .fetch_one(change.db())
        .await?;
    let (volume, density) = (new.volume.round(3)?, new.density.round(4)?);
    let figures = figures(volume, density, optional(book.as_deref())?)?;
    let survey_id = new_id();
    sqlx::query(
        "INSERT INTO oe_stockpile_survey (id, created_at, updated_at, project_id, stockpile_id, surveyed_on, \
         source_kind, pile_name, volume_m3, density_t_m3, density_source, tonnes, book_tonnes, variance_t, \
         variance_pct, status, note, details, created_by) \
         SELECT $1, c, c, $2, $3, COALESCE($4::date, (c AT TIME ZONE 'utc')::date), 'typed', '', $5::text::numeric, \
         $6::text::numeric, $7, $8::text::numeric, $9::text::numeric, $10::text::numeric, $11::text::numeric, \
         'open', $12, '{}', $13 FROM clock_timestamp() c",
    )
    .bind(&survey_id)
    .bind(&project)
    .bind(&pile_id)
    .bind(&new.surveyed_on)
    .bind(volume.to_string())
    .bind(density.to_string())
    .bind(&new.density_source)
    .bind(figures.tonnes.to_string())
    .bind(written(figures.book))
    .bind(written(figures.delta))
    .bind(written(figures.percent))
    .bind(&new.note)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let details = Map::from_iter([("code".to_owned(), json!(pile.code)), ("project_id".to_owned(), json!(project))]);
    let entry = audit(&mut change, &user, ("create", "stockpile_survey"), survey_id.clone(), details).await?;
    let reply = Reply::json(&survey_out(&ctx, &mut change, &pile_id, &survey_id, None, &language).await?)?.created();
    Ok(change.done(reply, History::Rows(vec![entry]), SILENT))
}

struct SurveyPatch {
    surveyed_on: Option<String>,
    pile_surface_id: Option<String>,
    volume: Option<Num>,
    density: Option<Num>,
    density_source: Option<String>,
    note: Option<String>,
}

impl Input for SurveyPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // A null is ignored everywhere here; the cell of a typed volume is emptied anyway.
        fields.get("cell_size_m", number(true, 1000))?.optional();
        Ok(Self {
            surveyed_on: fields.get("surveyed_on", date)?.optional(),
            pile_surface_id: fields.get("pile_surface_id", id)?.optional(),
            volume: fields.get("volume_m3", number(true, 1_000_000_000))?.optional(),
            density: fields.get("density_t_m3", number(true, 25))?.optional(),
            density_source: fields.get("density_source", one_of(&DENSITY_SOURCES))?.optional(),
            note: fields.get("note", text(0, 2000))?.optional(),
        })
    }
}

async fn update_survey(ctx: Ctx, user: Principal, patch: SurveyPatch, mut change: Change) -> Result<Written, Stop> {
    let language = locale(&ctx)?.to_owned();
    let survey_id = ctx.id("survey_id")?.to_owned();
    let old: Option<OldSurvey> =
        sqlx::query_as(old_surveys!("id = $1 FOR NO KEY UPDATE")).bind(&survey_id).fetch_optional(change.db()).await?;
    let old = old.ok_or(Stop::Forward("no such survey"))?;
    projects::check(&ctx.pool, &old.project_id, &user, Rule::Shared).await?;
    if old.status == "booked" {
        return Err(Stop::Forward("a booked survey"));
    }
    let typed = patch.volume.is_some() || (patch.pile_surface_id.is_none() && old.source_kind != "surface");
    if !typed {
        return Err(Stop::Forward("a survey measured from a surface"));
    }
    let (code, book): (String, Option<String>) =
        sqlx::query_as("SELECT code, book_tonnes::text FROM oe_stockpile WHERE id = $1")
            .bind(&old.stockpile_id)
            .fetch_one(change.db())
            .await?;
    let mut update = Update::new("oe_stockpile_survey");
    if let Some(on) = patch.surveyed_on.filter(|on| *on != old.surveyed_on) {
        update.put("surveyed_on", on, "::date");
    }
    let mut volume = stored(&old.volume_m3)?;
    if let Some(sent) = patch.volume {
        update.set("source_kind", &old.source_kind, "typed".to_owned());
        update.set("pile_surface_id", &old.pile_surface_id, None);
        update.set("pile_name", &old.pile_name, String::new());
        let new = sent.round(3)?;
        set_number(&mut update, "volume_m3", Some(volume), Some(new))?;
        volume = new;
    }
    let mut density = stored(&old.density_t_m3)?;
    if let Some(sent) = patch.density {
        let new = sent.round(4)?;
        set_number(&mut update, "density_t_m3", Some(density), Some(new))?;
        density = new;
    }
    if let Some(source) = patch.density_source {
        update.set("density_source", &old.density_source, source);
    }
    if let Some(note) = patch.note {
        update.set("note", &old.note, note);
    }
    let figures = figures(volume, density, optional(book.as_deref())?)?;
    unmeasured(&mut update, &old)?;
    set_figures(&mut update, &old, &figures)?;
    update.run(&survey_id, change.db()).await?;
    let details = Map::from_iter([("code".to_owned(), json!(code)), ("project_id".to_owned(), json!(old.project_id))]);
    let entry = audit(&mut change, &user, ("update", "stockpile_survey"), survey_id.clone(), details).await?;

    // A proposal that is still open follows the new gap, and goes when there is none.
    let ids = [old.stockpile_id.as_str()];
    let latest: Vec<Adjustment> =
        sqlx::query_as(ADJUSTMENTS).bind(&ids[..]).fetch_all(change.db()).await.map_err(failed)?;
    let mut adjustment = latest.into_iter().find(|adjustment| adjustment.survey_id.0 == survey_id);
    if let Some(proposed) = adjustment.as_mut().filter(|adjustment| adjustment.status == "proposed") {
        let delta = figures.delta.unwrap_or(Num::ZERO);
        if delta.is_zero() {
            "cancelled".clone_into(&mut proposed.status);
        }
        sqlx::query(
            "UPDATE oe_stockpile_adjustment SET delta_t = $2::text::numeric, status = $3, \
             updated_at = clock_timestamp() WHERE id = $1 AND (delta_t <> $2::text::numeric OR status <> $3)",
        )
        .bind(&proposed.id.0)
        .bind(delta.to_string())
        .bind(&proposed.status)
        .execute(change.db())
        .await?;
        proposed.delta_t = delta.float()?;
    }
    let shown = survey_out(&ctx, &mut change, &old.stockpile_id, &survey_id, adjustment, &language).await?;
    let reply = Reply::json(&shown)?;
    Ok(change.done(reply, History::Rows(vec![entry]), SILENT))
}

async fn cancel_adjustment(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let language = locale(&ctx)?.to_owned();
    let adjustment_id = ctx.id("adjustment_id")?.to_owned();
    let found: Option<(String, String, String, String)> = sqlx::query_as(
        "SELECT project_id, stockpile_id, survey_id, status FROM oe_stockpile_adjustment WHERE id = $1 \
         FOR NO KEY UPDATE",
    )
    .bind(&adjustment_id)
    .fetch_optional(change.db())
    .await?;
    let (project, pile_id, survey_id, status) =
        found.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Adjustment not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status != "proposed" {
        return Err(Stop::Forward("an adjustment that is no proposal any more"));
    }
    sqlx::query(
        "UPDATE oe_stockpile_adjustment SET status = 'cancelled', updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&adjustment_id)
    .execute(change.db())
    .await?;
    let details = Map::from_iter([("status".to_owned(), json!("cancelled"))]);
    let entry = audit(&mut change, &user, ("update", "stockpile_adjustment"), adjustment_id.clone(), details).await?;
    let adjustment: Adjustment = sqlx::query_as(concat!(
        "SELECT t.id, t.survey_id, t.stockpile_id, t.delta_t::float8 AS delta_t, t.status, t.movement_id, t.note, ",
        "t.confirmed_by_name, ",
        moment!("t.confirmed_at"),
        " AS confirmed_at, ",
        moment!("t.created_at"),
        " AS created_at FROM oe_stockpile_adjustment t WHERE t.id = $1"
    ))
    .bind(&adjustment_id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let shown = survey_out(&ctx, &mut change, &pile_id, &survey_id, Some(adjustment), &language).await?;
    let reply = Reply::json(&shown)?;
    Ok(change.done(reply, History::Rows(vec![entry]), SILENT))
}
