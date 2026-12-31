//! Saving a step of the setup and dropping the naming mask of a folder. Python keeps no history of
//! either on these routes.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{flag, one_of, stripped, whole},
    moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::register::{Container, ContainerRow, ONE, visible};

const HISTORY: History = History::Silent("the setup and the naming mask keep no history");
const LEVELS: [&str; 4] = ["not_started", "forming", "operational", "mature"];

#[derive(Serialize, FromRow)]
struct Settings {
    id: Id,
    project_id: Id,
    naming_convention: String,
    suitability_set: String,
    review_preset_key: Option<String>,
    review_route_id: Option<Id>,
    role_assignments: Stored<Record>,
    go_live_gate_enabled: bool,
    min_readiness_level: String,
    setup_completed: bool,
    setup_step: i32,
    created_at: String,
    updated_at: String,
}

/// Sent fields only. A `null` for a column that takes none, and the role map, which Python checks
/// against its own list of roles, are left to it.
pub struct Setup {
    naming: Option<String>,
    suitability: Option<String>,
    preset: Option<Option<String>>,
    gate: Option<bool>,
    level: Option<String>,
    completed: Option<bool>,
    step: Option<i32>,
}

fn level(value: &Value) -> Option<String> {
    stripped(0, 100)(value).filter(|text| one_of(&LEVELS)(&Value::from(text.as_str())).is_some())
}

fn step(value: &Value) -> Option<i32> {
    whole(0, 20)(value).and_then(|step| i32::try_from(step).ok())
}

fn kept<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(Some(value)) => Ok(Some(value)),
        None => Ok(None),
        Some(None) => Err(Stop::Forward("a null for a column that takes none")),
    }
}

impl Input for Setup {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("role_assignments", |_| None::<()>)?.sent().is_some() {
            return Err(Stop::Forward("a role map"));
        }
        Ok(Self {
            naming: kept(fields.get("naming_convention", stripped(0, 500))?.sent())?,
            suitability: kept(fields.get("suitability_set", stripped(0, 50))?.sent())?,
            preset: fields.get("review_preset_key", stripped(0, 100))?.sent(),
            gate: kept(fields.get("go_live_gate_enabled", flag)?.sent())?,
            level: kept(fields.get("min_readiness_level", level)?.sent())?,
            completed: kept(fields.get("setup_completed", flag)?.sent())?,
            step: kept(fields.get("setup_step", step)?.sent())?,
        })
    }
}

pub async fn settings(ctx: Ctx, _: Principal, new: Setup, mut change: Change) -> Result<Written, Stop> {
    let row: Option<Settings> = sqlx::query_as(concat!(
        "SELECT t.id, t.project_id, t.naming_convention, t.suitability_set, t.review_preset_key, \
         t.review_route_id, t.role_assignments::text AS role_assignments, t.go_live_gate_enabled, \
         t.min_readiness_level, t.setup_completed, t.setup_step, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_cde_settings t WHERE t.project_id = $1 FOR UPDATE"
    ))
    .bind(ctx.project()?)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    // The first save of a project makes the row with the defaults of the model, which Python holds.
    let mut row = row.ok_or(Stop::Forward("a project without settings yet"))?;
    let mut update = Update::new("oe_cde_settings");
    if let Some(value) = new.naming {
        update.set("naming_convention", &row.naming_convention, value.clone());
        row.naming_convention = value;
    }
    if let Some(value) = new.suitability {
        update.set("suitability_set", &row.suitability_set, value.clone());
        row.suitability_set = value;
    }
    if let Some(value) = new.preset {
        update.set("review_preset_key", &row.review_preset_key, value.clone());
        row.review_preset_key = value;
    }
    if let Some(value) = new.gate {
        update.set("go_live_gate_enabled", &row.go_live_gate_enabled, value);
        row.go_live_gate_enabled = value;
    }
    if let Some(value) = new.level {
        update.set("min_readiness_level", &row.min_readiness_level, value.clone());
        row.min_readiness_level = value;
    }
    if let Some(value) = new.completed {
        update.set("setup_completed", &row.setup_completed, value);
        row.setup_completed = value;
    }
    if let Some(value) = new.step {
        update.set("setup_step", &row.setup_step, value);
        row.setup_step = value;
    }
    if let Some(at) = update.run(&row.id.0, change.db()).await? {
        row.updated_at = at;
    }
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, HISTORY, Events::Silent("saving a step publishes no event")))
}

/// The folder inherits again. Python tells of it also when there was no mask.
pub async fn delete_folder_naming(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    let folder = ctx.id("folder_id")?;
    sqlx::query("DELETE FROM oe_cde_naming_rule WHERE project_id = $1 AND scope_key = $2")
        .bind(project)
        .bind(folder)
        .execute(change.db())
        .await?;
    let event = Event {
        name: "cde.naming.rules_updated",
        source_module: "oe_cde",
        object: format!("cde_naming:{project}"),
        data: json!({"project_id": project, "scope": folder, "mode": null, "preset_id": null}),
    };
    Ok(change.done(Reply::empty(), HISTORY, Events::Send(vec![event])))
}

/// The columns of a container that a change sets. Naming parts and `metadata` pass through registries of
/// the Python process (code checkers, server keys), so a body with one of them is left to it.
pub struct ContainerChange {
    columns: Vec<(&'static str, Option<String>)>,
}

const CONTAINER_REGISTERED: [&str; 8] = [
    "container_code",
    "originator_code",
    "functional_breakdown",
    "spatial_breakdown",
    "form_code",
    "discipline_code",
    "sequence_number",
    "metadata",
];

impl Input for ContainerChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        for name in CONTAINER_REGISTERED {
            if fields.get(name, |_| None::<()>)?.sent().is_some() {
                return Err(Stop::Forward("a naming part or metadata"));
            }
        }
        let system = |value: &Value| {
            stripped(0, 100)(value).filter(|text| ["uniclass", "din276", "csi"].contains(&text.as_str()))
        };
        let mut columns = Vec::new();
        if let Some(value) = fields.get("classification_system", system)?.sent() {
            columns.push(("classification_system", value));
        }
        for (name, most) in [
            ("classification_code", 50),
            ("suitability_code", 10),
            ("description", usize::MAX),
            ("security_classification", 50),
        ] {
            if let Some(value) = fields.get(name, stripped(0, most))?.sent() {
                columns.push((name, value));
            }
        }
        if let Some(title) = kept(fields.get("title", stripped(1, 500))?.sent())? {
            columns.push(("title", Some(title)));
        }
        Ok(Self { columns })
    }
}

/// `codes_for_state`
fn suitability(state: &str) -> &'static [&'static str] {
    match state {
        "wip" => &["S0"],
        "shared" => &["S1", "S2", "S3", "S4", "S6", "S7"],
        "published" => &["A1", "A2", "A3", "A4", "A5"],
        "archived" => &["AR"],
        _ => &[],
    }
}

/// `validate_suitability_for_state`
fn fits(code: Option<&str>, state: &str) -> Result<(), Stop> {
    let Some(code) = code.filter(|code| !code.trim().is_empty()) else { return Ok(()) };
    let allowed = suitability(state);
    if allowed.contains(&code) {
        return Ok(());
    }
    if allowed.is_empty() || !code.bytes().all(|b| b.is_ascii_alphanumeric() || b" -_.".contains(&b)) {
        return Err(Stop::Forward("a code or state that Python words"));
    }
    let listed = allowed.iter().map(|code| format!("'{code}'")).collect::<Vec<_>>().join(", ");
    let reason = format!("Suitability code '{code}' is not allowed in state '{state}'. Allowed codes: [{listed}]");
    Err(Refusal::new(StatusCode::BAD_REQUEST, reason).into())
}

pub async fn container(ctx: Ctx, user: Principal, sent: ContainerChange, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("container_id")?;
    visible(&ctx, &user, row).await?;
    const LOCK: &str = "SELECT cde_state, suitability_code FROM oe_cde_container WHERE id = $1 FOR UPDATE";
    let (state, code): (String, Option<String>) = sqlx::query_as(LOCK).bind(row).fetch_one(change.db()).await?;
    if state == "archived" {
        return Err(Refusal::new(StatusCode::BAD_REQUEST, "Cannot edit an archived container").into());
    }
    if !sent.columns.is_empty() {
        let next = sent.columns.iter().find(|(name, _)| *name == "suitability_code");
        fits(next.map_or(code.as_deref(), |(_, value)| value.as_deref()), &state)?;
        let mut update = Update::new("oe_cde_container");
        for (column, value) in sent.columns {
            update.put(column, value, "");
        }
        update.run(row, change.db()).await?;
    }
    let found: ContainerRow = sqlx::query_as(ONE).bind(row).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&Container::new(found)?)?;
    let history = History::Silent("Python writes no history for a change of a container");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}
