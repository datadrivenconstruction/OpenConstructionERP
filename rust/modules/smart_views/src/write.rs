//! A view made, taken from a preset, changed and removed. Every refusal is left to Python, and so are
//! the share links, which are signed there.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::{id, list, one_of, stripped},
    json, moment,
    stored::Id,
    write::{Event, Update, new_id},
};
use serde_json::{Value, json};

use crate::{Row, View, record, rules::Rule, view};

const REFUSED: Stop = Stop::Forward("Python words this refusal");
const UNRECORDED: &str = "Python keeps no history of a view";
const SCOPES: [&str; 3] = ["user", "project", "federation"];
const DEFAULTS: [&str; 2] = ["show_all", "hide_all"];
/// The rules of the built-in views, as `presets.py` has them.
const PRESET_RULES: &str = include_str!("presets.json");

fn rules(sent: Vec<Value>) -> Result<Vec<Rule>, Stop> {
    sent.into_iter().map(Rule::read).collect()
}

/// `_initial_legend_from_rules`
fn legend(rules: &[Rule]) -> String {
    rules
        .iter()
        .find_map(Rule::paints_by)
        .map_or_else(|| "null".to_owned(), |by| json::dumps(&json!({"__property__": by})))
}

fn written(rules: &[Rule]) -> Result<String, Stop> {
    let value = serde_json::to_value(rules).map_err(|_| REFUSED)?;
    Ok(json::dumps(&value))
}

fn shown(view: &View) -> Events {
    changed(&view.id.0, &view.scope_type, &view.scope_id.0, &view.created_by.0, view.share_token.is_some(), "created")
}

fn changed(view: &str, scope: &str, scope_id: &str, owner: &str, shared: bool, reason: &str) -> Events {
    let data = json!({
        "view_id": view,
        "scope_type": scope,
        "scope_id": scope_id,
        "owner_id": owner,
        "shared": shared,
        "reason": reason,
    });
    let name = "smart_views.visibility_changed";
    Events::Send(vec![Event { name, source_module: "oe_smart_views", object: format!("smart_view:{view}"), data }])
}

/// `_verify_scope`: what is not the caller's is refused by Python.
async fn verify(change: &mut Change, scope: &str, scope_id: &str, user: &str) -> Result<(), Stop> {
    let owner: Option<String> =
        match scope {
            "user" => Some(scope_id.to_owned()),
            "project" => {
                sqlx::query_scalar("SELECT owner_id::text FROM oe_projects_project WHERE id = $1")
                    .bind(scope_id)
                    .fetch_optional(change.db())
                    .await?
            }
            _ => sqlx::query_scalar(
                "SELECT p.owner_id::text FROM oe_bim_federation f JOIN oe_projects_project p ON p.id = f.project_id \
                 WHERE f.id = $1",
            )
            .bind(scope_id)
            .fetch_optional(change.db())
            .await?,
        };
    if owner.as_deref() == Some(user) { Ok(()) } else { Err(REFUSED) }
}

struct Fresh {
    scope_type: String,
    scope_id: String,
    name: String,
    description: Option<String>,
    folder: Option<String>,
    rules: Vec<Rule>,
    default_action: String,
}

const INSERT: &str = concat!(
    "INSERT INTO oe_smart_view (id, created_at, updated_at, scope_type, scope_id, name, description, folder, rules, ",
    "default_action, color_legend, created_by) SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::json, $8, ",
    "$9::text::json, $10 FROM clock_timestamp() t RETURNING ",
    moment!("created_at")
);

/// `create_view`. The answer has the values as they were sent: Python does not read the row again.
async fn add(user: &Principal, fresh: Fresh, mut change: Change) -> Result<Written, Stop> {
    let view_id = new_id();
    let painted = legend(&fresh.rules);
    let at: String = sqlx::query_scalar(INSERT)
        .bind(&view_id)
        .bind(&fresh.scope_type)
        .bind(&fresh.scope_id)
        .bind(&fresh.name)
        .bind(&fresh.description)
        .bind(&fresh.folder)
        .bind(written(&fresh.rules)?)
        .bind(&fresh.default_action)
        .bind(&painted)
        .bind(&user.id)
        .fetch_one(change.db())
        .await?;
    let made = View {
        id: Id(view_id),
        scope_type: fresh.scope_type,
        scope_id: Id(fresh.scope_id),
        name: fresh.name,
        description: fresh.description,
        folder: fresh.folder,
        rules: fresh.rules,
        default_action: fresh.default_action,
        color_legend: (painted != "null").then(|| record(&painted)).transpose()?,
        created_by: Id(user.id.clone()),
        created_at: at.clone(),
        updated_at: at,
        share_token: None,
    };
    let events = shown(&made);
    Ok(change.done(Reply::json(&made)?.created(), History::Silent(UNRECORDED), events))
}

pub(crate) struct NewView(Fresh);

impl Input for NewView {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(Fresh {
            scope_type: fields.get("scope_type", one_of(&SCOPES))?.or("user".to_owned())?,
            scope_id: fields.get("scope_id", id)?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            description: fields.get("description", stripped(0, 4096))?.optional(),
            folder: fields.get("folder", stripped(0, 255))?.optional().filter(|folder| !folder.is_empty()),
            rules: rules(fields.get("rules", list(0, 64, |rule: &Value| Some(rule.clone())))?.or(Vec::new())?)?,
            default_action: fields.get("default_action", one_of(&DEFAULTS))?.or("show_all".to_owned())?,
        }))
    }
}

pub(crate) async fn create_smart_view(
    _: Ctx,
    user: Principal,
    NewView(fresh): NewView,
    mut change: Change,
) -> Result<Written, Stop> {
    verify(&mut change, &fresh.scope_type, &fresh.scope_id, &user.id).await?;
    add(&user, fresh, change).await
}

pub(crate) struct Install {
    scope_type: String,
    scope_id: String,
}

impl Input for Install {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            scope_type: fields.get("scope_type", one_of(&SCOPES))?.required()?,
            scope_id: fields.get("scope_id", id)?.required()?,
        })
    }
}

pub(crate) async fn install_smart_view_preset(
    ctx: Ctx,
    user: Principal,
    sent: Install,
    mut change: Change,
) -> Result<Written, Stop> {
    let preset_id = ctx.word("preset_id")?;
    let preset = crate::PRESETS.iter().find(|preset| preset.preset_id == preset_id).ok_or(REFUSED)?;
    verify(&mut change, &sent.scope_type, &sent.scope_id, &user.id).await?;
    let same: Vec<String> = sqlx::query_scalar(
        "SELECT id::text FROM oe_smart_view WHERE created_by = $1 AND scope_type = $2 AND scope_id = $3 AND name = $4",
    )
    .bind(&user.id)
    .bind(&sent.scope_type)
    .bind(&sent.scope_id)
    .bind(preset.name)
    .fetch_all(change.db())
    .await?;
    match same.as_slice() {
        [] => {}
        [existing] => {
            let row = read(&mut change, &user.id, existing).await?;
            let reply = Reply::json(&view(row)?)?.created();
            return Ok(change.done(reply, History::Silent(UNRECORDED), Events::Silent("nothing was made")));
        }
        _ => return Err(Stop::Forward("Python fails on two views of this name")),
    }
    let mut stored: Value = serde_json::from_str(PRESET_RULES).map_err(|_| REFUSED)?;
    let stored = stored.get_mut(preset_id).ok_or(REFUSED)?;
    let Value::Array(sent_rules) = stored["rules"].take() else { return Err(REFUSED) };
    let fresh = Fresh {
        scope_type: sent.scope_type,
        scope_id: sent.scope_id,
        name: preset.name.to_owned(),
        description: Some(preset.description.to_owned()),
        folder: None,
        rules: rules(sent_rules)?,
        default_action: stored["default_action"].as_str().ok_or(REFUSED)?.to_owned(),
    };
    add(&user, fresh, change).await
}

/// The view as this user may read it, locked.
async fn read(change: &mut Change, user: &str, view_id: &str) -> Result<Row, Stop> {
    let row: Option<Row> = sqlx::query_as(crate::views!("AND t.id = $3 FOR UPDATE OF t"))
        .bind(user)
        .bind(true)
        .bind(view_id)
        .fetch_optional(change.db())
        .await?;
    row.ok_or(REFUSED)
}

pub(crate) struct Edit {
    name: Option<String>,
    description: Option<String>,
    folder: Option<String>,
    rules: Option<Vec<Rule>>,
    default_action: Option<String>,
}

impl Input for Edit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.optional(),
            description: fields.get("description", stripped(0, 4096))?.optional(),
            folder: fields.get("folder", stripped(0, 255))?.optional(),
            rules: fields
                .get("rules", list(0, 64, |rule: &Value| Some(rule.clone())))?
                .optional()
                .map(rules)
                .transpose()?,
            default_action: fields.get("default_action", one_of(&DEFAULTS))?.optional(),
        })
    }
}

pub(crate) async fn update_smart_view(
    ctx: Ctx,
    user: Principal,
    edit: Edit,
    mut change: Change,
) -> Result<Written, Stop> {
    let view_id = ctx.id("view_id")?;
    let row = read(&mut change, &user.id, view_id).await?;
    if row.created_by.0 != user.id {
        return Err(REFUSED);
    }
    // Python compares with the stored value, not with what its model makes of it.
    let stored = |text: Option<&str>| serde_json::from_str::<Value>(text.unwrap_or("null")).map_err(|_| REFUSED);
    let (old_rules, old_legend) = (stored(Some(&row.rules))?, stored(row.color_legend.as_deref())?);
    let old = view(row)?;
    let mut update = Update::new("oe_smart_view");
    if let Some(name) = edit.name {
        update.set("name", &old.name, name);
    }
    if let Some(description) = edit.description {
        update.set("description", &old.description, Some(description));
    }
    if let Some(folder) = edit.folder {
        update.set("folder", &old.folder, Some(folder).filter(|folder| !folder.is_empty()));
    }
    if let Some(action) = edit.default_action {
        update.set("default_action", &old.default_action, action);
    }
    if let Some(sent) = edit.rules {
        if serde_json::to_value(&sent).map_err(|_| REFUSED)? != old_rules {
            update.put("rules", written(&sent)?, "::text::json");
        }
        let painted = legend(&sent);
        if stored(Some(&painted))? != old_legend {
            update.put("color_legend", painted, "::text::json");
        }
    }
    update.run(view_id, change.db()).await?;
    let new = view(read(&mut change, &user.id, view_id).await?)?;
    let events =
        changed(view_id, &new.scope_type, &new.scope_id.0, &new.created_by.0, new.share_token.is_some(), "updated");
    Ok(change.done(Reply::json(&new)?, History::Silent(UNRECORDED), events))
}

pub(crate) async fn delete_smart_view(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let view_id = ctx.id("view_id")?;
    let row = read(&mut change, &user.id, view_id).await?;
    if row.created_by.0 != user.id {
        return Err(REFUSED);
    }
    let events =
        changed(view_id, &row.scope_type, &row.scope_id.0, &row.created_by.0, row.share_token.is_some(), "deleted");
    sqlx::query("DELETE FROM oe_smart_view WHERE id = $1").bind(view_id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), History::Silent(UNRECORDED), events))
}
