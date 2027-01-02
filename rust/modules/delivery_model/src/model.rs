//! The delivery model itself: reading it with what the caller may do, setting it, and the steps that
//! withdraw a proposal, open a binding decision again or give that up. A project under governance is
//! left to Python, which asks the gates, and so is a proposal awaiting approval.

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule,
    State, Stop,
    body::{self, Field},
    catalogues, new_id,
    stored::Record,
    write::{Update, Written},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::items::{list_of, text_of};
use crate::{
    NAMED, READ,
    items::effective_form,
    write::{activity, editing, quiet, refused, word},
};

const KIND: &str = "delivery_forms";
const SOURCES: &[&str] = &["shipped", "tenant"];

pub(crate) fn routes(m: Module) -> Module {
    let read = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let edit = Access::Project { permission: Some("delivery_model.edit"), rule: Rule::Shared };
    let manage = Access::Project { permission: Some("delivery_model.manage"), rule: Rule::Shared };
    m.get("get_model", "/api/v1/delivery-model/projects/{project_id}/model", read, State::On, get_model)
        .write_body(
            "change_catalogue",
            Method::POST,
            "/api/v1/delivery-model/projects/{project_id}/model/catalogue",
            manage,
            State::On,
            change_catalogue,
        )
        .write_body(
            "set_model",
            Method::PUT,
            "/api/v1/delivery-model/projects/{project_id}/model",
            manage,
            State::On,
            set_model,
        )
        .write_body(
            "patch_model",
            Method::PATCH,
            "/api/v1/delivery-model/projects/{project_id}/model",
            edit,
            State::On,
            patch_model,
        )
        .write(
            "withdraw_decision",
            Method::POST,
            "/api/v1/delivery-model/projects/{project_id}/decision/withdraw",
            manage,
            State::On,
            withdraw,
        )
        .write_body(
            "reopen_model",
            Method::POST,
            "/api/v1/delivery-model/projects/{project_id}/model/reopen",
            manage,
            State::On,
            reopen,
        )
        .write(
            "close_reopening",
            Method::POST,
            "/api/v1/delivery-model/projects/{project_id}/model/reopen/close",
            manage,
            State::On,
            close_reopening,
        )
}

#[derive(FromRow)]
struct Row {
    id: String,
    catalogue_source: String,
    catalogue_id: String,
    catalogue_version: i32,
    selected_form_code: Option<String>,
    status: String,
    underground_risk_sharing: bool,
    owner_capability: Option<String>,
    change_request_id: Option<String>,
    current_decision_id: Option<String>,
    version: i32,
}

/// A project under governance has gates and a frame document, which only Python reads.
async fn ungoverned(ctx: &Ctx, db: &mut PgConnection) -> Result<(), Stop> {
    let governed: bool = sqlx::query_scalar("SELECT EXISTS (SELECT FROM oe_governance_model WHERE project_id = $1)")
        .bind(ctx.project()?)
        .fetch_one(db)
        .await?;
    if governed { Err(Stop::Forward("Python asks the gates of the project")) } else { Ok(()) }
}

/// The model of the project; `lock` takes the row as every writer does.
async fn row(ctx: &Ctx, db: &mut PgConnection, lock: bool) -> Result<Row, Stop> {
    ungoverned(ctx, db).await?;
    let sql = if lock {
        "SELECT id, catalogue_source, catalogue_id, catalogue_version, selected_form_code, status, \
         underground_risk_sharing, owner_capability::text AS owner_capability, change_request_id, \
         current_decision_id, version FROM oe_delivery_model_model WHERE project_id = $1 FOR UPDATE"
    } else {
        "SELECT id, catalogue_source, catalogue_id, catalogue_version, selected_form_code, status, \
         underground_risk_sharing, owner_capability::text AS owner_capability, change_request_id, \
         current_decision_id, version FROM oe_delivery_model_model WHERE project_id = $1"
    };
    let found: Option<Row> = sqlx::query_as(sql).bind(ctx.project()?).fetch_optional(db).await?;
    found.ok_or_else(refused)
}

/// The approved decision, the newest first: its id and form.
async fn approved(ctx: &Ctx, db: &mut PgConnection) -> Result<Option<(String, String)>, Stop> {
    Ok(sqlx::query_as(
        "SELECT id, form_code FROM oe_delivery_model_decision WHERE project_id = $1 AND status = 'approved' \
         ORDER BY created_at DESC LIMIT 1",
    )
    .bind(ctx.project()?)
    .fetch_optional(db)
    .await?)
}

#[derive(Serialize)]
struct Can {
    applies: bool,
    allowed: bool,
    reason: Option<&'static str>,
}

#[derive(Serialize)]
struct Actions {
    edit: Can,
    propose: Can,
    withdraw: Can,
    approve: Can,
    reopen: Can,
    close_reopening: Can,
}

#[derive(Serialize)]
struct Carrier {
    document_id: Option<String>,
    document_type: Option<String>,
    document_status: Option<String>,
    missing_reason: Option<String>,
}

#[derive(Serialize)]
struct View {
    id: String,
    project_id: String,
    catalogue_source: String,
    catalogue_id: String,
    catalogue_version: i32,
    selected_form_code: Option<String>,
    selected_form: Option<Map<String, Value>>,
    status: String,
    underground_risk_sharing: bool,
    owner_capability: Value,
    carrier: Carrier,
    gates_in_use: bool,
    change_request_id: Option<String>,
    current_decision_id: Option<String>,
    approval_blocked_reason: Option<String>,
    can: Actions,
    version: i32,
}

fn capability(text: Option<&str>) -> Result<Value, Stop> {
    let value: Value =
        serde_json::from_str(text.unwrap_or("null")).map_err(|_| Stop::Forward("a capability of another form"))?;
    Ok(match value {
        Value::Null => json!({}),
        other => other,
    })
}

/// `model_view` of a project without gates.
async fn view(ctx: &Ctx, user: &Principal, db: &mut PgConnection) -> Result<View, Stop> {
    let model = row(ctx, db, false).await?;
    if model.status == "proposed" {
        return Err(Stop::Forward("Python asks whether the proposal is ready for approval"));
    }
    if matches!(model.status.as_str(), "reopened" | "under_evaluation") && model.change_request_id.is_some() {
        return Err(Stop::Forward("a change request may have been settled"));
    }
    let pin = catalogues::Pin {
        catalogue_source: model.catalogue_source.clone(),
        catalogue_id: model.catalogue_id.clone(),
        catalogue_version: model.catalogue_version,
    };
    let catalogue = catalogues::pinned(ctx, KIND, &pin, NAMED)?;
    let selected_form = match &model.selected_form_code {
        Some(code) => effective_form(ctx, db, &catalogue, code).await?,
        None => None,
    };
    let blocked: Option<String> = match &model.current_decision_id {
        Some(id) => {
            sqlx::query_scalar(
                "SELECT approval_blocked_reason FROM oe_delivery_model_decision WHERE project_id = $1 AND id = $2",
            )
            .bind(ctx.project()?)
            .bind(id)
            .fetch_optional(&mut *db)
            .await?
        }
        None => None,
    };
    let has_approved = approved(ctx, db).await?.is_some();

    let status = model.status.as_str();
    let editable = matches!(status, "draft" | "under_evaluation" | "reopened");
    let reopening = matches!(status, "reopened" | "under_evaluation") && has_approved;
    let manages = ctx.holds(user, "delivery_model.manage")?;
    let edit_denied = if !ctx.holds(user, "delivery_model.edit")? {
        Some("permission_missing")
    } else if manages {
        None
    } else {
        // Without a frame document no area owner stands in for a manager.
        Some("not_area_owner")
    };
    let can = |applies: bool, denied: Option<&'static str>, block: Option<&'static str>| {
        let reason = denied.or(block);
        Can { applies, allowed: applies && reason.is_none(), reason }
    };
    let managed = (!manages).then_some("permission_missing");
    let propose = match status {
        "draft" => Some("single_option_decision"),
        "under_evaluation" | "reopened" => None,
        _ => Some("model_not_editable"),
    };
    let actions = Actions {
        edit: can(editable, edit_denied, (!editable).then_some("model_not_editable")),
        propose: can(editable, managed, propose),
        withdraw: can(false, managed, Some("decision_not_pending")),
        approve: can(false, managed, Some("decision_not_proposed")),
        reopen: can(status == "binding", managed, (status != "binding").then_some("model_not_binding")),
        close_reopening: can(reopening, managed, (!reopening).then_some("reopening_not_open")),
    };
    Ok(View {
        project_id: ctx.project()?.to_owned(),
        selected_form,
        owner_capability: capability(model.owner_capability.as_deref())?,
        carrier: Carrier { document_id: None, document_type: None, document_status: None, missing_reason: None },
        gates_in_use: false,
        approval_blocked_reason: blocked.filter(|reason| !reason.is_empty()),
        can: actions,
        id: model.id,
        catalogue_source: model.catalogue_source,
        catalogue_id: model.catalogue_id,
        catalogue_version: model.catalogue_version,
        selected_form_code: model.selected_form_code,
        status: model.status,
        underground_risk_sharing: model.underground_risk_sharing,
        change_request_id: model.change_request_id,
        current_decision_id: model.current_decision_id,
        version: model.version,
    })
}

async fn get_model(ctx: Ctx, user: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&view(&ctx, &user, &mut db).await?)
}

async fn reply(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Reply, Stop> {
    Reply::json(&view(ctx, user, change.db()).await?)
}

struct Set {
    source: String,
    id: Option<String>,
    version: Option<i64>,
}

impl Input for Set {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["catalogue_source", "catalogue_id", "catalogue_version"])?;
        Ok(Self {
            source: fields.get("catalogue_source", word(SOURCES))?.or("shipped".to_owned())?,
            id: fields.get("catalogue_id", body::stripped(0, 64))?.optional(),
            version: fields.get("catalogue_version", body::whole(i64::MIN, i64::MAX))?.optional(),
        })
    }
}

/// The pin of a new model and the body it names.
async fn pin_of(ctx: &Ctx, change: &mut Change, new: Set) -> Result<(String, i64, std::sync::Arc<Record>), Stop> {
    let (source, id, version) = match new.id {
        Some(id) => (new.source, id, new.version),
        None => {
            let country: Option<String> =
                sqlx::query_scalar("SELECT country_code FROM oe_projects_project WHERE id = $1")
                    .bind(ctx.project()?)
                    .fetch_one(change.db())
                    .await?;
            let pin = catalogues::starts_with(ctx, KIND, country.as_deref())?;
            (pin.catalogue_source, pin.catalogue_id, Some(pin.catalogue_version.into()))
        }
    };
    if source != "shipped" {
        return Err(Stop::Forward("a catalogue that does not come with the code"));
    }
    let body = catalogues::body(ctx, KIND, &id, version)?.ok_or_else(refused)?;
    let version = body.get("version").and_then(Value::as_i64).ok_or_else(refused)?;
    Ok((id, version, body))
}

async fn set_model(ctx: Ctx, user: Principal, new: Set, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    ungoverned(&ctx, change.db()).await?;
    let project = ctx.project()?;
    let there: bool = sqlx::query_scalar("SELECT EXISTS (SELECT FROM oe_delivery_model_model WHERE project_id = $1)")
        .bind(project)
        .fetch_one(change.db())
        .await?;
    if there {
        return Err(refused());
    }
    let (catalogue_id, version, body) = pin_of(&ctx, &mut change, new).await?;
    let pinned = i32::try_from(version).map_err(|_| refused())?;
    let id = new_id();
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_delivery_model_model (id, created_at, updated_at, project_id, catalogue_source, catalogue_id, \
         catalogue_version, status, underground_risk_sharing, owner_capability, created_by, version) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, 'shipped', $4, $5, 'draft', false, '{}', $6, 1)",
    )
    .bind(&id)
    .bind(&now)
    .bind(project)
    .bind(&catalogue_id)
    .bind(pinned)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let criteria = body.get("criteria").and_then(Value::as_array).map(Vec::as_slice).unwrap_or_default();
    for (order, criterion) in (0_i32..).zip(criteria) {
        let code = criterion.get("code").and_then(Value::as_str).ok_or_else(refused)?;
        let weight = criterion.get("default_weight").and_then(Value::as_str).ok_or_else(refused)?;
        let now = change.now().await?;
        sqlx::query(
            "INSERT INTO oe_delivery_model_criterion (id, created_at, updated_at, project_id, code, weight, \
             sort_order) VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5::text::numeric, $6)",
        )
        .bind(new_id())
        .bind(&now)
        .bind(project)
        .bind(code)
        .bind(weight)
        .bind(order)
        .execute(change.db())
        .await?;
    }
    let reply = reply(&ctx, &user, &mut change).await?.created();
    let history = activity("delivery_model", &id, "model_created", json!({"catalogue": catalogue_id}));
    let told = told(
        "delivery_model.model.set",
        &id,
        json!({"project_id": project, "catalogue_id": catalogue_id, "version": version}),
    );
    Ok(change.done(reply, history, told))
}

fn told(name: &'static str, id: &str, data: Value) -> Events {
    Events::Send(vec![Event { name, source_module: "delivery_model", object: format!("delivery_model:{id}"), data }])
}

struct Repin {
    source: String,
    id: String,
    version: Option<i64>,
    forms: Record,
    categories: Record,
}

impl Input for Repin {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const NAMES: &[&str] =
            &["catalogue_source", "catalogue_id", "catalogue_version", "form_mapping", "category_mapping"];
        fields.only_known(NAMES)?;
        let texts = |value: &Value| body::record(value).filter(|map| map.values().all(Value::is_string));
        Ok(Self {
            source: fields.get("catalogue_source", word(SOURCES))?.required()?,
            id: fields.get("catalogue_id", body::stripped(0, 64))?.required()?,
            version: fields.get("catalogue_version", body::whole(i64::MIN, i64::MAX))?.optional(),
            forms: fields.get("form_mapping", texts)?.or(Record::default())?,
            categories: fields.get("category_mapping", texts)?.or(Record::default())?,
        })
    }
}

fn codes<'a>(body: &'a Record, name: &str) -> Vec<&'a str> {
    list_of(body, name).iter().filter_map(|entry| text_of(entry, "code")).collect()
}

/// `change_catalogue` (rule 15): the pin moves, and the forms and risks follow the mapping of the caller.
/// Every refusal, and an option with overrides to check against its new form, is left to Python.
async fn change_catalogue(ctx: Ctx, user: Principal, new: Repin, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    ungoverned(&ctx, change.db()).await?;
    let project = ctx.project()?;
    let model = row(&ctx, change.db(), true).await?;
    if !matches!(model.status.as_str(), "draft" | "under_evaluation" | "reopened") || new.source != "shipped" {
        return Err(refused());
    }
    let body = catalogues::body(&ctx, KIND, &new.id, new.version)?.ok_or_else(refused)?;
    let version = body.get("version").and_then(Value::as_i64).and_then(|v| i32::try_from(v).ok());
    let version = version.ok_or_else(refused)?;
    let forms = codes(&body, "forms");
    let categories = codes(&body, "risk_categories");
    let target = |code: &str| {
        let mapped = new.forms.get(code).and_then(Value::as_str);
        if forms.contains(&code) { Some(code.to_owned()) } else { mapped.map(str::to_owned) }
    };
    let options: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT id, form_code, coalesce(overrides::text, '{}') FROM oe_delivery_model_option WHERE project_id = $1",
    )
    .bind(project)
    .fetch_all(change.db())
    .await?;
    let mut taken: Vec<String> = Vec::with_capacity(options.len());
    let mut moves = Vec::new();
    for (id, form, overrides) in &options {
        let to = target(form).ok_or_else(refused)?;
        if !forms.contains(&to.as_str()) || taken.contains(&to) {
            return Err(refused());
        }
        if !matches!(overrides.as_str(), "{}" | "null") {
            return Err(Stop::Forward("overrides to check against the new form"));
        }
        if &to != form {
            moves.push((id.clone(), to.clone()));
        }
        taken.push(to);
    }
    let selected = model.selected_form_code.as_deref().filter(|code| !code.is_empty());
    let selected_to = match selected {
        Some(code) if !forms.contains(&code) => Some(target(code).ok_or_else(refused)?),
        _ => None,
    };
    if new.categories.values().filter_map(Value::as_str).any(|to| !categories.contains(&to)) {
        return Err(refused());
    }

    let now = change.now().await?;
    for (id, to) in moves {
        sqlx::query(
            "UPDATE oe_delivery_model_option SET form_code = $2, updated_at = $3::text::timestamptz WHERE id = $1",
        )
        .bind(id)
        .bind(to)
        .bind(&now)
        .execute(change.db())
        .await?;
    }
    let allocations: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT id, category_code, status FROM oe_delivery_model_allocation WHERE project_id = $1 FOR UPDATE",
    )
    .bind(project)
    .fetch_all(change.db())
    .await?;
    let mut held: Vec<String> = allocations.iter().map(|(_, code, _)| code.clone()).collect();
    for (id, code, status) in &allocations {
        if categories.contains(&code.as_str()) {
            continue;
        }
        let to = new.categories.get(code).and_then(Value::as_str).filter(|to| !held.iter().any(|had| had == to));
        let sql = match to {
            Some(_) => {
                "UPDATE oe_delivery_model_allocation SET category_code = $2, \
                        updated_at = $3::text::timestamptz WHERE id = $1"
            }
            None if status != "unconfirmed" => {
                "UPDATE oe_delivery_model_allocation SET status = $2, \
                        updated_at = $3::text::timestamptz WHERE id = $1"
            }
            None => continue,
        };
        sqlx::query(sql).bind(id).bind(to.unwrap_or("unconfirmed")).bind(&now).execute(change.db()).await?;
        if let Some(to) = to {
            held.retain(|had| had != code);
            held.push(to.to_owned());
        }
    }
    let have: Vec<String> = sqlx::query_scalar("SELECT code FROM oe_delivery_model_criterion WHERE project_id = $1")
        .bind(project)
        .fetch_all(change.db())
        .await?;
    for (order, code) in (100_i32..).zip(codes(&body, "criteria")) {
        if have.iter().any(|had| had == code) {
            continue;
        }
        sqlx::query(
            "INSERT INTO oe_delivery_model_criterion (id, created_at, updated_at, project_id, code, weight, \
             sort_order) VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, 0, $5)",
        )
        .bind(new_id())
        .bind(&now)
        .bind(project)
        .bind(code)
        .bind(order)
        .execute(change.db())
        .await?;
    }
    let before = format!("{}:{}@{}", model.catalogue_source, model.catalogue_id, model.catalogue_version);
    let repinned =
        model.catalogue_source != "shipped" || model.catalogue_id != new.id || model.catalogue_version != version;
    if repinned || selected_to.is_some() {
        sqlx::query(
            "UPDATE oe_delivery_model_model SET catalogue_source = 'shipped', catalogue_id = $2, \
             catalogue_version = $3, selected_form_code = coalesce($4, selected_form_code), version = version + 1, \
             updated_at = $5::text::timestamptz WHERE id = $1",
        )
        .bind(&model.id)
        .bind(&new.id)
        .bind(version)
        .bind(selected_to)
        .bind(&now)
        .execute(change.db())
        .await?;
    }
    let reply = reply(&ctx, &user, &mut change).await?;
    let history = History::Between {
        before: Some(json!({"catalogue": before})),
        after: None,
        history: Box::new(activity("delivery_model", &model.id, "catalogue_changed", json!({}))),
    };
    let told = told(
        "delivery_model.model.catalogue_changed",
        &model.id,
        json!({"project_id": project, "catalogue_id": new.id}),
    );
    Ok(change.done(reply, history, told))
}

struct Patch {
    underground_risk_sharing: Option<bool>,
    owner_capability: Option<Value>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["underground_risk_sharing", "owner_capability"])?;
        let underground_risk_sharing = match fields.get("underground_risk_sharing", body::flag)? {
            Field::Is(flag) => Some(flag),
            Field::Absent => None,
            Field::Null => return Err(refused()),
        };
        let owner_capability = match fields.get("owner_capability", Some)? {
            Field::Is(value) => Some(owner(value)?),
            Field::Absent => None,
            Field::Null => return Err(refused()),
        };
        Ok(Self { underground_risk_sharing, owner_capability })
    }
}

/// `OwnerCapability.model_dump()`.
fn owner(value: &Value) -> Result<Value, Stop> {
    let fields = Fields::of(value).ok_or_else(refused)?;
    fields.only_known(&["owner_has_design_team", "owner_has_cm_capacity", "public_client", "funding_source"])?;
    let design = fields.get("owner_has_design_team", body::flag)?.optional();
    let managing = fields.get("owner_has_cm_capacity", body::flag)?.optional();
    let public = fields.get("public_client", body::flag)?.optional();
    let funding = match fields.get("funding_source", body::stripped(0, 120))? {
        Field::Is(text) => text,
        Field::Absent => String::new(),
        Field::Null => return Err(refused()),
    };
    Ok(json!({
        "owner_has_design_team": design,
        "owner_has_cm_capacity": managing,
        "public_client": public,
        "funding_source": funding,
    }))
}

async fn patch_model(ctx: Ctx, user: Principal, patch: Patch, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    let model = row(&ctx, change.db(), true).await?;
    if !matches!(model.status.as_str(), "draft" | "under_evaluation" | "reopened") {
        return Err(refused());
    }
    let mut update = Update::new("oe_delivery_model_model");
    let mut changed = false;
    if let Some(flag) = patch.underground_risk_sharing
        && flag != model.underground_risk_sharing
    {
        update.set("underground_risk_sharing", &model.underground_risk_sharing, flag);
        changed = true;
    }
    if let Some(sent) = patch.owner_capability
        && sent != capability(model.owner_capability.as_deref())?
    {
        sqlx::query("UPDATE oe_delivery_model_model SET owner_capability = $2::text::json WHERE id = $1")
            .bind(&model.id)
            .bind(sent.to_string())
            .execute(change.db())
            .await?;
        changed = true;
    }
    if changed {
        update.set("version", &model.version, model.version + 1);
        update.run(&model.id, change.db()).await?;
    }
    let reply = reply(&ctx, &user, &mut change).await?;
    let history = activity("delivery_model", &model.id, "model_updated", json!({}));
    Ok(change.done(reply, history, quiet()))
}

/// The two rows of a move of the model: the state machine's and the module's own.
fn moved(ctx: &Ctx, id: &str, from: &str, to: &str, description: &str, reason: Option<&str>) -> Result<History, Stop> {
    let mut metadata = Map::new();
    metadata.insert("transition_description".to_owned(), Value::from(description));
    metadata.insert("project_id".to_owned(), Value::from(ctx.project()?));
    if let Some(reason) = reason {
        metadata.insert("reason".to_owned(), Value::from(reason));
    }
    let row = Activity {
        entity_type: "delivery_model",
        entity_id: id.to_owned(),
        action: "status_changed",
        module: None,
        metadata,
    };
    Ok(History::Moved { row, from: from.to_owned(), to: to.to_owned() })
}

async fn withdraw(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    let model = row(&ctx, change.db(), true).await?;
    if model.status != "proposed" {
        return Err(refused());
    }
    if let Some(decision) = &model.current_decision_id {
        let now = change.now().await?;
        sqlx::query(
            "UPDATE oe_delivery_model_decision SET status = 'withdrawn', approval_blocked_reason = '', \
             updated_at = $3::text::timestamptz WHERE project_id = $1 AND id = $2 AND status = 'proposed'",
        )
        .bind(ctx.project()?)
        .bind(decision)
        .bind(&now)
        .execute(change.db())
        .await?;
    }
    let approved = approved(&ctx, change.db()).await?;
    let (decision, form) = approved.map_or((None, None), |(id, form)| (Some(id), Some(form)));
    let mut update = Update::new("oe_delivery_model_model");
    update.set("selected_form_code", &model.selected_form_code, form);
    update.set("current_decision_id", &model.current_decision_id, decision);
    update.set("status", &model.status, "under_evaluation".to_owned());
    update.set("version", &model.version, model.version + 1);
    update.run(&model.id, change.db()).await?;
    let reply = reply(&ctx, &user, &mut change).await?;
    let history = History::Several(vec![
        moved(&ctx, &model.id, "proposed", "under_evaluation", "proposal withdrawn", None)?,
        activity("delivery_model", &model.id, "decision_withdrawn", json!({})),
    ]);
    Ok(change.done(reply, history, quiet()))
}

struct Reopen(Option<String>);

impl Input for Reopen {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["reason"])?;
        Ok(Self(fields.get("reason", body::stripped(0, 2000))?.optional()))
    }
}

async fn reopen(ctx: Ctx, user: Principal, Reopen(reason): Reopen, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    let model = row(&ctx, change.db(), true).await?;
    let why = reason.unwrap_or_default();
    let why = why.trim();
    if model.status != "binding" || why.is_empty() {
        return Err(refused());
    }
    let mut update = Update::new("oe_delivery_model_model");
    update.set("status", &model.status, "reopened".to_owned());
    update.set("version", &model.version, model.version + 1);
    update.run(&model.id, change.db()).await?;
    let reply = reply(&ctx, &user, &mut change).await?;
    let history = History::Several(vec![
        moved(&ctx, &model.id, "binding", "reopened", "frame change request opened", Some(why))?,
        activity("delivery_model", &model.id, "model_reopened", json!({"reason": why})),
    ]);
    Ok(change.done(reply, history, quiet()))
}

/// The allocations as the approved decision froze them; what it does not know goes.
async fn restore(ctx: &Ctx, change: &mut Change, decision: &str) -> Result<(), Stop> {
    let snapshot: Option<String> =
        sqlx::query_scalar("SELECT snapshot::text FROM oe_delivery_model_decision WHERE id = $1")
            .bind(decision)
            .fetch_one(change.db())
            .await?;
    let snapshot: Value = serde_json::from_str(snapshot.as_deref().unwrap_or("null"))
        .map_err(|_| Stop::Forward("a snapshot of another form"))?;
    let frozen = snapshot.get("allocations").and_then(Value::as_array).map(Vec::as_slice).unwrap_or_default();
    let rows: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT id, category_code, status FROM oe_delivery_model_allocation WHERE project_id = $1 \
         ORDER BY category_code FOR UPDATE",
    )
    .bind(ctx.project()?)
    .fetch_all(change.db())
    .await?;
    for (id, category, status) in rows {
        let was = frozen.iter().find(|entry| entry.get("category_code").and_then(Value::as_str) == Some(&category));
        let Some(was) = was else {
            sqlx::query("DELETE FROM oe_delivery_model_allocation WHERE id = $1")
                .bind(&id)
                .execute(change.db())
                .await?;
            continue;
        };
        let text = |name: &str| was.get(name).and_then(Value::as_str).filter(|text| !text.is_empty());
        let shares =
            was.get("shares").filter(|shares| !shares.is_null()).map_or_else(|| "{}".to_owned(), Value::to_string);
        let applies = !was.get("not_applicable").and_then(Value::as_bool).unwrap_or(false);
        let kept = if status == "link_missing" { status.as_str() } else { text("status").unwrap_or("confirmed") };
        let now = change.now().await?;
        sqlx::query(
            "UPDATE oe_delivery_model_allocation SET party = $2, basis = $3, shares = $4::text::json, rationale = $5, \
             not_applicable = $6, status = $7, updated_at = $8::text::timestamptz WHERE id = $1 AND (party, basis, \
             shares::jsonb, rationale, not_applicable, status) IS DISTINCT FROM ($2, $3, $4::text::jsonb, $5, $6, $7)",
        )
        .bind(&id)
        .bind(was.get("party").and_then(Value::as_str))
        .bind(text("basis").unwrap_or("contract"))
        .bind(shares)
        .bind(text("rationale").unwrap_or(""))
        .bind(!applies)
        .bind(kept)
        .bind(&now)
        .execute(change.db())
        .await?;
    }
    Ok(())
}

async fn close_reopening(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    let model = row(&ctx, change.db(), true).await?;
    let from = match model.status.as_str() {
        "reopened" | "under_evaluation" => model.status.clone(),
        _ => return Err(refused()),
    };
    let (decision, form) = approved(&ctx, change.db()).await?.ok_or_else(refused)?;
    restore(&ctx, &mut change, &decision).await?;
    let mut update = Update::new("oe_delivery_model_model");
    update.set("selected_form_code", &model.selected_form_code, Some(form));
    update.set("current_decision_id", &model.current_decision_id, Some(decision));
    update.set("change_request_id", &model.change_request_id, None::<String>);
    update.set("status", &model.status, "binding".to_owned());
    update.set("version", &model.version, model.version + 1);
    update.run(&model.id, change.db()).await?;
    let reply = reply(&ctx, &user, &mut change).await?;
    let reason = "reopening_closed";
    let description = "reopening closed, decision in force stays";
    let history = History::Several(vec![
        moved(&ctx, &model.id, &from, "binding", description, Some(reason))?,
        activity("delivery_model", &model.id, reason, json!({"reason": reason})),
    ]);
    let data = json!({"project_id": ctx.project()?, "reason": reason});
    Ok(change.done(reply, history, told("delivery_model.model.reopening_closed", &model.id, data)))
}
