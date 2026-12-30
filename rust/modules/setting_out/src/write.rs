//! Changes of the setting-out defaults and tolerance profiles of a project, and the removal of a
//! request.
//!
//! Python records each of them in its audit log, which mirrors the row into the activity log. No
//! event is published. Every refusal is left to Python.

use oe_core::{
    Activity, Change, Ctx, Events, Fields, History, Input, Principal, Reply, Rule, Stop, Written,
    body::{flag, id, text},
    json, new_id, projects,
    stored::{Id, failed, plain},
};
use serde_json::{Map, Value, json};

use crate::Settings;

const MISSING: Stop = Stop::Forward("Python words this refusal");

/// One row of the audit log, and the activity that Python mirrors it into.
async fn audited(
    change: &mut Change,
    user: &Principal,
    action: &'static str,
    entity_id: &str,
    details: Value,
) -> Result<Activity, Stop> {
    sqlx::query(
        "INSERT INTO oe_core_audit_log (id, action, entity_type, entity_id, user_id, details, created_at, \
         updated_at) SELECT $1, $2, 'setting_out', $3, $4, $5::text::json, t, t FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(action)
    .bind(entity_id)
    .bind(&user.id)
    .bind(json::dumps(&details))
    .execute(change.db())
    .await?;
    let metadata = match details {
        Value::Object(fields) => fields,
        _ => Map::new(),
    };
    Ok(Activity {
        entity_type: "setting_out",
        entity_id: entity_id.to_owned(),
        action,
        module: Some("audit_legacy_shim"),
        metadata,
    })
}

fn done(change: Change, reply: Reply, row: Activity) -> Written {
    change.done(reply, History::Rows(vec![row]), Events::Silent("Python publishes no event"))
}

/// A tolerance in millimetres, sent as a number that both sides write alike.
fn millimetres(value: &Value) -> Option<f64> {
    value.as_f64().filter(|number| *number > 0.0 && *number <= 10_000.0 && plain(*number))
}

/// `dict[str, ToleranceValue]`, with at least one entry.
fn tolerances(value: &Value) -> Option<Vec<(String, f64, Option<f64>)>> {
    let items = value.as_object().filter(|items| !items.is_empty())?;
    items
        .iter()
        .map(|(kind, value)| {
            let item = value.as_object()?;
            let across = millimetres(item.get("h_mm")?)?;
            let up = match item.get("v_mm") {
                None | Some(Value::Null) => None,
                Some(value) => Some(millimetres(value)?),
            };
            Some((kind.clone(), across, up))
        })
        .collect()
}

/// `ToleranceProfileCreate`.
pub(crate) struct NewProfile {
    name: String,
    reference: String,
    items: Vec<(String, f64, Option<f64>)>,
}

impl Input for NewProfile {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", text(1, 255))?.required()?,
            reference: fields.get("reference", text(0, 255))?.or(String::new())?,
            items: fields.get("items", tolerances)?.required()?,
        })
    }
}

pub(crate) async fn create_profile(
    ctx: Ctx,
    user: Principal,
    new: NewProfile,
    mut change: Change,
) -> Result<Written, Stop> {
    let profile_id = new_id();
    let (mut kept, mut shown) = (Map::new(), Map::new());
    for (kind, across, up) in new.items {
        kept.insert(kind.clone(), json!({ "h_mm": across, "v_mm": up }));
        shown.insert(kind, json!({ "h_mm": across, "v_mm": up, "clause": "", "status": "" }));
    }
    let kept = Value::Object(kept);
    sqlx::query(
        "INSERT INTO oe_setting_out_tolerance_profile (id, project_id, name, items, reference, created_by, \
         created_at, updated_at) SELECT $1, $2, $3, $4::text::json, $5, $6, t, t FROM clock_timestamp() t",
    )
    .bind(&profile_id)
    .bind(ctx.project()?)
    .bind(&new.name)
    .bind(json::dumps(&kept))
    .bind(&new.reference)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let details = json!({ "profile": { "name": new.name, "reference": new.reference, "items": kept } });
    let row = audited(&mut change, &user, "create", &profile_id, details).await?;
    let reply = Reply::json(&json!({
        "key": format!("project:{profile_id}"),
        "name": new.name,
        "source": "project",
        "country": "",
        "reference": new.reference,
        "edition": "",
        "items": shown,
    }))?
    .created();
    Ok(done(change, reply, row))
}

/// `SettingsUpdate`.
pub(crate) struct SettingsChange {
    default_tolerance_key: Option<String>,
    auto_ncr: Option<bool>,
}

impl Input for SettingsChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            default_tolerance_key: fields.get("default_tolerance_key", text(0, 80))?.optional(),
            auto_ncr: fields.get("auto_ncr", flag)?.optional(),
        })
    }
}

/// A named profile has to be one of this project. The demo profile and those of the country packs
/// are tables of Python, which judges them.
async fn profile_on_file(change: &mut Change, project: &str, key: &str) -> Result<(), Stop> {
    if key.is_empty() {
        return Ok(());
    }
    let named = key.strip_prefix("project:").and_then(|sent| id(&Value::from(sent))).ok_or(MISSING)?;
    let found: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_setting_out_tolerance_profile WHERE id = $1 AND project_id = $2)",
    )
    .bind(named)
    .bind(project)
    .fetch_one(change.db())
    .await?;
    if found { Ok(()) } else { Err(MISSING) }
}

pub(crate) async fn set_settings(
    ctx: Ctx,
    user: Principal,
    new: SettingsChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    if let Some(key) = &new.default_tolerance_key {
        profile_on_file(&mut change, &project, key).await?;
    }
    let kept: Option<Settings> = sqlx::query_as(
        "SELECT t.default_tolerance_key, t.auto_ncr FROM oe_setting_out_settings t WHERE t.project_id = $1 \
         FOR UPDATE",
    )
    .bind(&project)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let added = kept.is_none();
    let old = kept.unwrap_or(Settings { default_tolerance_key: String::new(), auto_ncr: false });
    let old_details = json!({ "default_tolerance_key": old.default_tolerance_key, "auto_ncr": old.auto_ncr });
    let now = Settings {
        default_tolerance_key: new.default_tolerance_key.clone().unwrap_or(old.default_tolerance_key),
        auto_ncr: new.auto_ncr.unwrap_or(old.auto_ncr),
    };
    let sql = if added {
        "INSERT INTO oe_setting_out_settings (project_id, default_tolerance_key, auto_ncr, id, created_at, \
         updated_at) SELECT $1, $2, $3, $4, t, t FROM clock_timestamp() t ON CONFLICT DO NOTHING"
    } else {
        "UPDATE oe_setting_out_settings SET default_tolerance_key = $2, auto_ncr = $3, \
         updated_at = clock_timestamp() WHERE project_id = $1 AND $4::text IS NOT NULL \
         AND (default_tolerance_key, auto_ncr) IS DISTINCT FROM ($2, $3)"
    };
    let written = sqlx::query(sql)
        .bind(&project)
        .bind(&now.default_tolerance_key)
        .bind(now.auto_ncr)
        .bind(new_id())
        .execute(change.db())
        .await?;
    if added && written.rows_affected() == 0 {
        return Err(Stop::Forward("another request made the settings"));
    }
    // What was sent, without the fields that were not.
    let mut sent = Map::new();
    if let Some(key) = new.default_tolerance_key {
        sent.insert("default_tolerance_key".to_owned(), key.into());
    }
    if let Some(auto_ncr) = new.auto_ncr {
        sent.insert("auto_ncr".to_owned(), auto_ncr.into());
    }
    let details = json!({ "old": old_details, "new": sent });
    let row = audited(&mut change, &user, "settings", &project, details).await?;
    let reply = Reply::json(&now)?;
    Ok(done(change, reply, row))
}

pub(crate) async fn delete_request(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let request_id = ctx.id("request_id")?.to_owned();
    let found: Option<(Id, String, String)> =
        sqlx::query_as("SELECT project_id, code, name FROM oe_setting_out_request WHERE id = $1 FOR UPDATE")
            .bind(&request_id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let (project, code, name) = found.ok_or(MISSING)?;
    projects::check(&ctx.pool, &project.0, &user, Rule::Shared).await.map_err(|_| MISSING)?;
    let row = audited(&mut change, &user, "delete", &request_id, json!({ "code": code, "name": name })).await?;
    for sql in [
        "DELETE FROM oe_setting_out_record WHERE request_id = $1",
        "DELETE FROM oe_setting_out_point WHERE request_id = $1",
        "DELETE FROM oe_setting_out_request WHERE id = $1",
    ] {
        sqlx::query(sql).bind(&request_id).execute(change.db()).await?;
    }
    Ok(done(change, Reply::empty(), row))
}
