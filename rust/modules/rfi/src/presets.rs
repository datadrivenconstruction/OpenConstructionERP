//! Copying a shipped catalogue of request types into a project.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, History, Principal, Refusal, Reply, Rule, Stop, Written, json::dumps, new_id, projects,
};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};

/// The files of `modules/rfi/presets`, which Python reads at run time.
const PRESETS: [&str; 2] = [
    include_str!("../../../../backend/app/modules/rfi/presets/general_construction.json"),
    include_str!("../../../../backend/app/modules/rfi/presets/epc_oil_gas.json"),
];

#[derive(Deserialize)]
struct Preset {
    code: String,
    types: Vec<Kind>,
}

#[derive(Deserialize)]
pub struct Kind {
    code: String,
    pub number_prefix: Option<String>,
    pub number_digits: Option<i32>,
    pub name_i18n: Option<Map<String, Value>>,
    pub description_i18n: Option<Map<String, Value>>,
    pub default_response_days: Option<i32>,
    pub required_fields: Option<Vec<String>>,
    pub sort_order: Option<i32>,
}

#[derive(Serialize)]
struct Loaded<'a> {
    preset_code: &'a str,
    created: Vec<String>,
    skipped: Vec<String>,
}

fn shipped(code: &str) -> Result<Option<Preset>, Stop> {
    for file in PRESETS {
        let preset: Preset = serde_json::from_str(file).map_err(|_| Stop::Forward("a preset of another shape"))?;
        if preset.code == code {
            return Ok(Some(preset));
        }
    }
    Ok(None)
}

/// The `RFI` type of the general preset, which a project has before it loads a catalogue.
pub fn default_type() -> Result<Kind, Stop> {
    shipped("general_construction")?
        .and_then(|preset| preset.types.into_iter().find(|kind| kind.code == "RFI"))
        .ok_or(Stop::Forward("a preset without its request type"))
}

pub async fn load(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    let code = ctx.word("preset_code")?;
    let preset = shipped(code)?.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Preset not found"))?;
    let rows: Vec<(String, String)> =
        sqlx::query_as("SELECT code, number_prefix FROM oe_rfi_request_type WHERE project_id = $1")
            .bind(project)
            .fetch_all(change.db())
            .await?;
    let (mut codes, mut prefixes): (Vec<String>, Vec<String>) = rows.into_iter().unzip();
    let (mut created, mut skipped) = (Vec::new(), Vec::new());
    let mut order = 0;
    for kind in preset.types {
        let prefix = kind.number_prefix.filter(|p| !p.is_empty()).unwrap_or_else(|| kind.code.clone());
        let sort_order = kind.sort_order.unwrap_or(order);
        order += 10;
        if codes.contains(&kind.code) || prefixes.contains(&prefix) {
            skipped.push(kind.code);
            continue;
        }
        sqlx::query(
            "INSERT INTO oe_rfi_request_type (id, project_id, code, name_i18n, description_i18n, number_prefix, \
             number_digits, default_response_days, required_fields, is_active, sort_order, preset_code) \
             VALUES ($1, $2, $3, $4::text::json, $5::text::json, $6, $7, $8, $9::text::json, TRUE, $10, $11)",
        )
        .bind(new_id())
        .bind(project)
        .bind(&kind.code)
        .bind(dumps(&Value::Object(kind.name_i18n.unwrap_or_default())))
        .bind(dumps(&Value::Object(kind.description_i18n.unwrap_or_default())))
        .bind(&prefix)
        .bind(kind.number_digits.unwrap_or(4))
        .bind(kind.default_response_days)
        .bind(dumps(&json!(kind.required_fields.unwrap_or_default())))
        .bind(sort_order)
        .bind(&preset.code)
        .execute(change.db())
        .await?;
        codes.push(kind.code.clone());
        prefixes.push(prefix);
        created.push(kind.code);
    }
    let reply = Reply::json(&Loaded { preset_code: &preset.code, created, skipped })?;
    Ok(change.done(
        reply,
        History::Silent("Python keeps no history of a catalogue"),
        Events::Silent("nor does it publish an event for it"),
    ))
}
