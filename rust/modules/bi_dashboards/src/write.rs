//! The writes to dashboards, widgets, saved reports, alert rules, filters and benchmark sets. Python
//! keeps no history of them.

use std::{collections::HashMap, sync::Arc};

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop,
    Update, Written, ask,
    body::{decimal, flag, id, list, text, whole},
    json::{self, exact},
    moment, new_id,
    num::{Num, Plain},
    projects,
    stored::{Id, Record, Stored, failed},
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::{Dashboard, Filter, Report, definitions};

pub(crate) const LONG: usize = usize::MAX;
pub(crate) const HISTORY: History = History::Silent("dashboards and their settings keep no history");

pub(crate) fn by(permission: &'static str) -> Access {
    Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the owner or the project of the record",
    }
}

pub(crate) fn routes(module: Module) -> Module {
    let dashboard = by("bi.dashboard.write");
    let alert = by("bi.alert.write");
    module
        .write_body(
            "create_dashboard",
            Method::POST,
            "/api/v1/bi-dashboards/dashboards",
            dashboard,
            State::On,
            create_dashboard,
        )
        .write_body(
            "update_dashboard",
            Method::PATCH,
            "/api/v1/bi-dashboards/dashboards/{dashboard_id}",
            dashboard,
            State::On,
            update_dashboard,
        )
        .write(
            "delete_dashboard",
            Method::DELETE,
            "/api/v1/bi-dashboards/dashboards/{dashboard_id}",
            by("bi.dashboard.delete"),
            State::On,
            delete_dashboard,
        )
        .write(
            "delete_widget",
            Method::DELETE,
            "/api/v1/bi-dashboards/widgets/{widget_id}",
            dashboard,
            State::On,
            delete_widget,
        )
        .write_body(
            "create_report",
            Method::POST,
            "/api/v1/bi-dashboards/reports",
            by("bi.report.write"),
            State::On,
            create_report,
        )
        .write_body("create_alert", Method::POST, "/api/v1/bi-dashboards/alerts", alert, State::On, create_alert)
        .write(
            "toggle_alert",
            Method::PATCH,
            "/api/v1/bi-dashboards/alerts/{alert_id}/toggle",
            alert,
            State::On,
            toggle_alert,
        )
        .reading(|ctx| enabled(ctx).map(drop))
        .write_body(
            "create_filter",
            Method::POST,
            "/api/v1/bi-dashboards/saved-filters",
            by("bi.filter.write"),
            State::On,
            create_filter,
        )
        .write(
            "delete_benchmark_set",
            Method::DELETE,
            "/api/v1/bi-dashboards/performance/benchmark-sets/{set_id}",
            by("bi.filter.write"),
            State::On,
            delete_benchmark_set,
        )
        .write_body(
            "share_filter",
            Method::POST,
            "/api/v1/bi-dashboards/saved-filters/{filter_id}/share",
            by("bi.filter.write"),
            State::On,
            share_filter,
        )
        .write(
            "install_dashboard_template",
            Method::POST,
            "/api/v1/bi-dashboards/dashboard-templates/{code}/install",
            dashboard,
            State::On,
            install_template,
        )
        .reading(|ctx| target(ctx).map(drop))
        .write_body(
            "create_kpi",
            Method::POST,
            "/api/v1/bi-dashboards/kpis",
            by("bi.kpi.write"),
            State::On,
            definitions::create_kpi,
        )
        .write(
            "delete_kpi",
            Method::DELETE,
            "/api/v1/bi-dashboards/kpis/{code}",
            by("bi.kpi.write"),
            State::On,
            definitions::delete_kpi,
        )
}

pub(crate) fn answer(change: Change, reply: Reply) -> Written {
    change.done(reply, HISTORY, Events::Silent("and publish no event"))
}

pub(crate) fn told(name: &'static str, object: String, data: Value) -> Event {
    Event { name, source_module: "oe_bi_dashboards", object, data }
}

pub(crate) fn refusal(status: StatusCode, detail: impl Into<Value>) -> Stop {
    Refusal::new(status, detail).into()
}

pub(crate) fn missing(what: &'static str) -> Stop {
    refusal(StatusCode::NOT_FOUND, what)
}

pub(crate) async fn allowed(ctx: &Ctx, project: Option<&str>, user: &Principal) -> Result<(), Stop> {
    match project {
        Some(project) => projects::check(&ctx.pool, project, user, Rule::Shared).await,
        None => Ok(()),
    }
}

/// A free JSON object that both sides write back alike.
pub(crate) fn object(value: &Value) -> Option<Record> {
    value.as_object().filter(|fields| fields.values().all(exact)).cloned()
}

pub(crate) fn written(record: &Record) -> String {
    json::dumps(&Value::Object(record.clone()))
}

pub(crate) fn listed(records: &[Record]) -> String {
    json::dumps(&Value::Array(records.iter().cloned().map(Value::Object).collect()))
}

/// The moments the database gave a new row.
#[derive(FromRow)]
pub(crate) struct Born {
    pub(crate) created_at: String,
    pub(crate) updated_at: String,
}

macro_rules! born {
    () => {
        concat!(" RETURNING ", moment!("created_at"), " AS created_at, ", moment!("updated_at"), " AS updated_at")
    };
}
pub(crate) use born;

// ── Dashboards ─────────────────────────────────────────────────────────────

fn seconds(value: &Value) -> Option<i32> {
    whole(10, 86_400)(value).and_then(|number| i32::try_from(number).ok())
}

pub struct NewDashboard {
    name: String,
    description: String,
    scope: String,
    role_ref: Option<String>,
    project: Option<String>,
    layout: Record,
    is_default: bool,
    refresh: i32,
    cross_filter: bool,
}

impl Input for NewDashboard {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", text(1, 255))?.required()?,
            description: fields.get("description", text(0, LONG))?.or(String::new())?,
            scope: fields.get("scope", text(0, LONG))?.or("personal".to_owned())?,
            role_ref: fields.get("role_ref", text(0, LONG))?.optional(),
            project: fields.get("project_id", id)?.optional(),
            layout: fields.get("layout_json", object)?.or(Record::new())?,
            is_default: fields.get("is_default", flag)?.or(false)?,
            refresh: fields.get("refresh_interval_seconds", seconds)?.or(300)?,
            cross_filter: fields.get("cross_filter_enabled", flag)?.or(false)?,
        })
    }
}

pub async fn create_dashboard(
    ctx: Ctx,
    user: Principal,
    new: NewDashboard,
    mut change: Change,
) -> Result<Written, Stop> {
    allowed(&ctx, new.project.as_deref(), &user).await?;
    let id = new_id();
    let born: Born = sqlx::query_as(concat!(
        "INSERT INTO oe_bi_dashboards_dashboard (id, created_at, updated_at, name, description, owner_user_id, \
         scope, role_ref, project_id, layout_json, is_default, refresh_interval_seconds, cross_filter_enabled) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7, $8::text::json, $9, $10, $11 FROM clock_timestamp() now",
        born!()
    ))
    .bind(&id)
    .bind(&new.name)
    .bind(&new.description)
    .bind(&user.id)
    .bind(&new.scope)
    .bind(new.role_ref.as_deref())
    .bind(new.project.as_deref())
    .bind(written(&new.layout))
    .bind(new.is_default)
    .bind(new.refresh)
    .bind(new.cross_filter)
    .fetch_one(change.db())
    .await?;
    let row = Dashboard {
        id: Id(id),
        name: new.name,
        description: new.description,
        owner_user_id: Some(Id(user.id)),
        scope: new.scope,
        role_ref: new.role_ref,
        project_id: new.project.map(Id),
        layout_json: Stored(new.layout.clone()),
        is_default: new.is_default,
        refresh_interval_seconds: new.refresh,
        cross_filter_enabled: new.cross_filter,
        created_at: born.created_at,
        updated_at: born.updated_at,
    };
    let reply = Reply::json(&row)?.ordered_as(&new.layout)?.created();
    Ok(answer(change, reply))
}

/// Refuse unless the dashboard is the caller's or the caller is an administrator. Locks the row.
pub(crate) async fn owned(
    change: &mut Change,
    dashboard: &str,
    user: &Principal,
    what: &'static str,
) -> Result<(), Stop> {
    let owner: Option<Option<String>> =
        sqlx::query_scalar("SELECT owner_user_id FROM oe_bi_dashboards_dashboard WHERE id = $1 FOR UPDATE")
            .bind(dashboard)
            .fetch_optional(change.db())
            .await?;
    let owner = owner.ok_or_else(|| missing("Dashboard not found"))?;
    if owner.as_deref() == Some(user.id.as_str()) || user.is_admin() { Ok(()) } else { Err(missing(what)) }
}

/// Every field as `exclude_unset` sends it; a `null` changes nothing.
pub struct DashboardChange {
    name: Option<String>,
    description: Option<String>,
    scope: Option<String>,
    role_ref: Option<String>,
    project: Option<String>,
    layout: Option<Record>,
    is_default: Option<bool>,
    refresh: Option<i32>,
    cross_filter: Option<bool>,
}

impl Input for DashboardChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", text(0, LONG))?.optional(),
            description: fields.get("description", text(0, LONG))?.optional(),
            scope: fields.get("scope", text(0, LONG))?.optional(),
            role_ref: fields.get("role_ref", text(0, LONG))?.optional(),
            project: fields.get("project_id", id)?.optional(),
            layout: fields.get("layout_json", object)?.optional(),
            is_default: fields.get("is_default", flag)?.optional(),
            refresh: fields.get("refresh_interval_seconds", seconds)?.optional(),
            cross_filter: fields.get("cross_filter_enabled", flag)?.optional(),
        })
    }
}

const DASHBOARD: &str = concat!(
    "SELECT d.id, d.name, d.description, d.owner_user_id, d.scope, d.role_ref, d.project_id, ",
    "d.layout_json::text AS layout_json, d.is_default, d.refresh_interval_seconds, d.cross_filter_enabled, ",
    moment!("d.created_at"),
    " AS created_at, ",
    moment!("d.updated_at"),
    " AS updated_at FROM oe_bi_dashboards_dashboard d WHERE d.id = $1"
);

pub async fn update_dashboard(
    ctx: Ctx,
    user: Principal,
    sent: DashboardChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let dashboard = ctx.id("dashboard_id")?;
    owned(&mut change, dashboard, &user, "Dashboard not found").await?;
    allowed(&ctx, sent.project.as_deref(), &user).await?;
    let mut row: Dashboard = sqlx::query_as(DASHBOARD).bind(dashboard).fetch_one(change.db()).await.map_err(failed)?;
    let mut update = Update::new("oe_bi_dashboards_dashboard");
    if let Some(name) = sent.name {
        update.set("name", &row.name, name.clone());
        row.name = name;
    }
    if let Some(description) = sent.description {
        update.set("description", &row.description, description.clone());
        row.description = description;
    }
    if let Some(scope) = sent.scope {
        update.set("scope", &row.scope, scope.clone());
        row.scope = scope;
    }
    if let Some(role) = sent.role_ref {
        if row.role_ref.as_ref() != Some(&role) {
            update.put("role_ref", role.clone(), "");
        }
        row.role_ref = Some(role);
    }
    if let Some(project) = sent.project {
        if row.project_id.as_ref().is_none_or(|old| old.0 != project) {
            update.put("project_id", project.clone(), "");
        }
        row.project_id = Some(Id(project));
    }
    if let Some(layout) = sent.layout {
        if row.layout_json.0 != layout {
            update.put("layout_json", written(&layout), "::text::json");
        }
        row.layout_json = Stored(layout);
    }
    if let Some(is_default) = sent.is_default {
        update.set("is_default", &row.is_default, is_default);
        row.is_default = is_default;
    }
    if let Some(refresh) = sent.refresh {
        update.set("refresh_interval_seconds", &row.refresh_interval_seconds, refresh);
        row.refresh_interval_seconds = refresh;
    }
    if let Some(cross_filter) = sent.cross_filter {
        update.set("cross_filter_enabled", &row.cross_filter_enabled, cross_filter);
        row.cross_filter_enabled = cross_filter;
    }
    if let Some(at) = update.run(dashboard, change.db()).await? {
        row.updated_at = at;
    }
    let reply = Reply::json(&row)?;
    Ok(answer(change, reply))
}

pub async fn delete_dashboard(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let dashboard = ctx.id("dashboard_id")?;
    owned(&mut change, dashboard, &user, "Dashboard not found").await?;
    sqlx::query("DELETE FROM oe_bi_dashboards_dashboard WHERE id = $1").bind(dashboard).execute(change.db()).await?;
    Ok(answer(change, Reply::nothing()))
}

pub async fn delete_widget(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let widget = ctx.id("widget_id")?;
    let dashboard: Option<String> =
        sqlx::query_scalar("SELECT dashboard_id FROM oe_bi_dashboards_widget WHERE id = $1 FOR UPDATE")
            .bind(widget)
            .fetch_optional(change.db())
            .await?;
    let dashboard = dashboard.ok_or_else(|| missing("Widget not found"))?;
    owned(&mut change, &dashboard, &user, "Dashboard not found").await?;
    sqlx::query("DELETE FROM oe_bi_dashboards_widget WHERE id = $1").bind(widget).execute(change.db()).await?;
    Ok(answer(change, Reply::nothing()))
}

// ── Reports ────────────────────────────────────────────────────────────────

fn strings(value: &Value) -> Option<Vec<String>> {
    list(0, LONG, text(0, LONG))(value)
}

pub struct NewReport {
    code: String,
    name: String,
    description: String,
    sources: Vec<String>,
    query: Record,
    format: String,
    template: Option<String>,
    scope: String,
    project: Option<String>,
}

impl Input for NewReport {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", text(1, 64))?.required()?,
            name: fields.get("name", text(1, 255))?.required()?,
            description: fields.get("description", text(0, LONG))?.or(String::new())?,
            sources: fields.get("source_modules", strings)?.or(Vec::new())?,
            query: fields.get("query_spec_json", object)?.or(Record::new())?,
            format: fields.get("output_format", text(0, LONG))?.or("pdf".to_owned())?,
            template: fields.get("template_ref", text(0, LONG))?.optional(),
            scope: fields.get("scope", text(0, LONG))?.or("personal".to_owned())?,
            project: fields.get("project_id", id)?.optional(),
        })
    }
}

pub async fn create_report(ctx: Ctx, user: Principal, new: NewReport, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, new.project.as_deref(), &user).await?;
    let existing: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_bi_dashboards_report_definition WHERE code = $1")
            .bind(&new.code)
            .fetch_optional(change.db())
            .await?;
    if let Some(existing) = existing {
        let detail = format!("A report definition with code '{}' already exists (id={existing}).", new.code);
        return Err(refusal(StatusCode::CONFLICT, detail));
    }
    let id = new_id();
    let born: Born = sqlx::query_as(concat!(
        "INSERT INTO oe_bi_dashboards_report_definition (id, created_at, updated_at, code, name, description, \
         owner_user_id, source_modules, query_spec_json, output_format, template_ref, scope, project_id) \
         SELECT $1, now, now, $2, $3, $4, $5, $6::text::json, $7::text::json, $8, $9, $10, $11 \
         FROM clock_timestamp() now",
        born!()
    ))
    .bind(&id)
    .bind(&new.code)
    .bind(&new.name)
    .bind(&new.description)
    .bind(&user.id)
    .bind(json::dumps(&json!(new.sources)))
    .bind(written(&new.query))
    .bind(&new.format)
    .bind(new.template.as_deref())
    .bind(&new.scope)
    .bind(new.project.as_deref())
    .fetch_one(change.db())
    .await?;
    let row = Report {
        id: Id(id),
        code: new.code,
        name: new.name,
        description: new.description,
        owner_user_id: Some(Id(user.id)),
        source_modules: Stored(new.sources),
        query_spec_json: Stored(new.query),
        output_format: new.format,
        template_ref: new.template,
        scope: new.scope,
        project_id: new.project.map(Id),
        created_at: born.created_at,
        updated_at: born.updated_at,
    };
    let reply = Reply::json(&row)?.created();
    Ok(answer(change, reply))
}

// ── Alert rules ────────────────────────────────────────────────────────────

/// An alert rule as it is answered.
#[derive(Serialize, FromRow)]
struct Alert {
    id: Id,
    name: String,
    kpi_code: String,
    condition: String,
    threshold_value: String,
    threshold_unit: Option<String>,
    severity: String,
    scope_project_id: Option<Id>,
    recipients_json: Stored<Vec<Record>>,
    channels_json: Stored<Vec<String>>,
    throttle_seconds: i32,
    last_triggered_at: Option<String>,
    enabled: bool,
    expression_json: Stored<Record>,
    created_at: String,
    updated_at: String,
}

pub(crate) fn records(value: &Value) -> Option<Vec<Record>> {
    list(0, LONG, object)(value)
}

fn pause(value: &Value) -> Option<i32> {
    whole(0, i32::MAX.into())(value).and_then(|number| i32::try_from(number).ok())
}

/// An expression tree is checked by Python, so only the empty one is read here.
fn no_expression(value: &Value) -> Option<Record> {
    value.as_object().filter(|fields| fields.is_empty()).cloned()
}

pub struct NewAlert {
    name: String,
    kpi_code: String,
    condition: String,
    threshold: Num,
    unit: Option<String>,
    severity: String,
    project: Option<String>,
    recipients: Vec<Record>,
    channels: Vec<String>,
    throttle: i32,
    enabled: bool,
    expression: Record,
}

impl Input for NewAlert {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", text(1, 255))?.required()?,
            kpi_code: fields.get("kpi_code", text(1, 64))?.required()?,
            condition: fields.get("condition", text(0, LONG))?.or("below".to_owned())?,
            threshold: fields.get("threshold_value", decimal(20, 6))?.or(Num::ZERO)?,
            unit: fields.get("threshold_unit", text(0, LONG))?.optional(),
            severity: fields.get("severity", text(0, LONG))?.or("warning".to_owned())?,
            project: fields.get("scope_project_id", id)?.optional(),
            recipients: fields.get("recipients_json", records)?.or(Vec::new())?,
            channels: fields.get("channels_json", strings)?.or(vec!["in_app".to_owned()])?,
            throttle: fields.get("throttle_seconds", pause)?.or(3600)?,
            enabled: fields.get("enabled", flag)?.or(true)?,
            expression: fields.get("expression_json", no_expression)?.or(Record::new())?,
        })
    }
}

pub async fn create_alert(ctx: Ctx, user: Principal, new: NewAlert, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, new.project.as_deref(), &user).await?;
    let id = new_id();
    let born: Born = sqlx::query_as(concat!(
        "INSERT INTO oe_bi_dashboards_alert_rule (id, created_at, updated_at, name, kpi_code, condition, \
         threshold_value, threshold_unit, severity, scope_project_id, recipients_json, channels_json, \
         throttle_seconds, enabled, expression_json) SELECT $1, now, now, $2, $3, $4, $5::text::numeric, $6, $7, $8, \
         $9::text::json, $10::text::json, $11, $12, $13::text::json FROM clock_timestamp() now",
        born!()
    ))
    .bind(&id)
    .bind(&new.name)
    .bind(&new.kpi_code)
    .bind(&new.condition)
    .bind(Plain(new.threshold).to_string())
    .bind(new.unit.as_deref())
    .bind(&new.severity)
    .bind(new.project.as_deref())
    .bind(listed(&new.recipients))
    .bind(json::dumps(&json!(new.channels)))
    .bind(new.throttle)
    .bind(new.enabled)
    .bind(written(&new.expression))
    .fetch_one(change.db())
    .await?;
    let row = Alert {
        id: Id(id),
        name: new.name,
        kpi_code: new.kpi_code,
        condition: new.condition,
        threshold_value: new.threshold.to_string(),
        threshold_unit: new.unit,
        severity: new.severity,
        scope_project_id: new.project.map(Id),
        recipients_json: Stored(new.recipients.clone()),
        channels_json: Stored(new.channels),
        throttle_seconds: new.throttle,
        last_triggered_at: None,
        enabled: new.enabled,
        expression_json: Stored(new.expression.clone()),
        created_at: born.created_at,
        updated_at: born.updated_at,
    };
    let reply = Reply::json(&row)?.ordered_as(&new.expression)?.ordered_as(&new.recipients)?.created();
    Ok(answer(change, reply))
}

const ALERT: &str = concat!(
    "SELECT a.id, a.name, a.kpi_code, a.condition, a.threshold_value::text AS threshold_value, a.threshold_unit, ",
    "a.severity, a.scope_project_id, a.recipients_json::text AS recipients_json, ",
    "a.channels_json::text AS channels_json, a.throttle_seconds, ",
    moment!("a.last_triggered_at"),
    " AS last_triggered_at, a.enabled, a.expression_json::text AS expression_json, ",
    moment!("a.created_at"),
    " AS created_at, ",
    moment!("a.updated_at"),
    " AS updated_at FROM oe_bi_dashboards_alert_rule a WHERE a.id = $1 FOR UPDATE"
);

fn enabled(ctx: &Ctx) -> Result<bool, Stop> {
    ask::required(ask::flag(ctx, "enabled")?)
}

pub async fn toggle_alert(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let enabled = enabled(&ctx)?;
    let row: Option<Alert> =
        sqlx::query_as(ALERT).bind(ctx.id("alert_id")?).fetch_optional(change.db()).await.map_err(failed)?;
    let mut row = row.ok_or_else(|| missing("Alert not found"))?;
    allowed(&ctx, row.scope_project_id.as_ref().map(|project| project.0.as_str()), &user).await?;
    let mut update = Update::new("oe_bi_dashboards_alert_rule");
    update.set("enabled", &row.enabled, enabled);
    row.enabled = enabled;
    if let Some(at) = update.run(&row.id.0, change.db()).await? {
        row.updated_at = at;
    }
    let reply = Reply::json(&row)?;
    Ok(answer(change, reply))
}

// ── Filters and benchmark sets ─────────────────────────────────────────────

pub struct NewFilter {
    name: String,
    scope: String,
    module: String,
    filter: Record,
    is_default: bool,
    shared: Vec<String>,
    project: Option<String>,
}

impl Input for NewFilter {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", text(1, 255))?.required()?,
            scope: fields.get("scope", text(0, LONG))?.or("personal".to_owned())?,
            module: fields.get("module", text(1, 64))?.required()?,
            filter: fields.get("filter_json", object)?.or(Record::new())?,
            is_default: fields.get("is_default", flag)?.or(false)?,
            shared: fields.get("shared_with_user_ids", list(0, LONG, id))?.or(Vec::new())?,
            project: fields.get("project_id", id)?.optional(),
        })
    }
}

pub async fn create_filter(ctx: Ctx, user: Principal, new: NewFilter, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, new.project.as_deref(), &user).await?;
    let id = new_id();
    let created_at: String = sqlx::query_scalar(concat!(
        "INSERT INTO oe_bi_dashboards_saved_filter (id, created_at, updated_at, name, owner_user_id, scope, module, \
         filter_json, is_default, shared_with_user_ids_json, project_id) \
         SELECT $1, now, now, $2, $3, $4, $5, $6::text::json, $7, $8::text::json, $9 FROM clock_timestamp() now \
         RETURNING ",
        moment!("created_at")
    ))
    .bind(&id)
    .bind(&new.name)
    .bind(&user.id)
    .bind(&new.scope)
    .bind(&new.module)
    .bind(written(&new.filter))
    .bind(new.is_default)
    .bind(json::dumps(&json!(new.shared)))
    .bind(new.project.as_deref())
    .fetch_one(change.db())
    .await?;
    let row = Filter {
        id: Id(id),
        name: new.name,
        owner_user_id: Some(Id(user.id)),
        scope: new.scope,
        module: new.module,
        filter_json: Stored(new.filter.clone()),
        is_default: new.is_default,
        shared_with_user_ids_json: Stored(new.shared),
        project_id: new.project.map(Id),
        created_at,
    };
    let reply = Reply::json(&row)?.ordered_as(&new.filter)?.created();
    Ok(answer(change, reply))
}

fn people(value: &Value) -> Option<Vec<String>> {
    list(1, LONG, id)(value)
}

pub struct Sharing {
    with: Vec<String>,
}

impl Input for Sharing {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { with: fields.get("user_ids", people)?.required()? })
    }
}

const FILTER: &str = concat!(
    "SELECT f.id, f.name, f.owner_user_id, f.scope, f.module, f.filter_json::text AS filter_json, f.is_default, ",
    "f.shared_with_user_ids_json::text AS shared_with_user_ids_json, f.project_id, ",
    moment!("f.created_at"),
    " AS created_at FROM oe_bi_dashboards_saved_filter f WHERE f.id = $1 FOR UPDATE"
);

/// Only the owner shares a filter; for everybody else, an administrator too, it is not there.
pub async fn share_filter(ctx: Ctx, user: Principal, sent: Sharing, mut change: Change) -> Result<Written, Stop> {
    let row: Option<Filter> =
        sqlx::query_as(FILTER).bind(ctx.id("filter_id")?).fetch_optional(change.db()).await.map_err(failed)?;
    let mut row = row
        .filter(|row| row.owner_user_id.as_ref().is_some_and(|owner| owner.0 == user.id))
        .ok_or_else(|| missing("Filter not found"))?;
    let readers = &mut row.shared_with_user_ids_json.0;
    let before = readers.len();
    for person in &sent.with {
        if !readers.contains(person) {
            readers.push(person.clone());
        }
    }
    let mut update = Update::new("oe_bi_dashboards_saved_filter");
    if readers.len() > before {
        update.put("shared_with_user_ids_json", json::dumps(&json!(readers)), "::text::json");
    }
    update.run(&row.id.0, change.db()).await?;
    let data = json!({"filter_id": row.id.0, "shared_with": sent.with, "owner_id": user.id});
    let event = told("bi.filter.shared", format!("saved_filter:{}", row.id.0), data);
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, HISTORY, Events::Send(vec![event])))
}

// ── Templates ──────────────────────────────────────────────────────────────

/// A dashboard of the code with its widgets laid out, in which [`NOWHERE`] stands for the project.
#[derive(Deserialize)]
struct Template {
    name: String,
    description: String,
    widgets: Vec<Tile>,
}

#[derive(Deserialize)]
struct Tile {
    widget_type: String,
    kpi_code: String,
    config_json: Value,
    position_x: i32,
    position_y: i32,
    width: i32,
    height: i32,
    order_seq: i32,
}

const NOWHERE: &str = "00000000-0000-0000-0000-000000000000";

const OF_PROJECT: &str = concat!(
    "SELECT d.id, d.name, d.description, d.owner_user_id, d.scope, d.role_ref, d.project_id, ",
    "d.layout_json::text AS layout_json, d.is_default, d.refresh_interval_seconds, d.cross_filter_enabled, ",
    moment!("d.created_at"),
    " AS created_at, ",
    moment!("d.updated_at"),
    " AS updated_at FROM oe_bi_dashboards_dashboard d WHERE d.project_id = $1 AND d.scope = 'project'"
);

fn target(ctx: &Ctx) -> Result<&str, Stop> {
    ask::required(ask::id(ctx, "project_id")?)
}

pub async fn install_template(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (code, project) = (ctx.word("code")?, target(&ctx)?);
    let templates: Arc<HashMap<String, Template>> = ctx.registry("tables/dashboard_templates.json")?;
    let template = templates.get(code).ok_or_else(|| missing("Dashboard template not found"))?;
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    let there: Vec<Dashboard> =
        sqlx::query_as(OF_PROJECT).bind(project).fetch_all(change.db()).await.map_err(failed)?;
    let installed = |row: &&Dashboard| row.layout_json.0.get("template_code").and_then(Value::as_str) == Some(code);
    if let Some(row) = there.iter().find(installed) {
        let reply = Reply::json(row)?;
        return Ok(change.done(reply, HISTORY, Events::Silent("the template is installed already")));
    }
    let id = new_id();
    let mut layout = Record::new();
    layout.insert("template_code".to_owned(), code.into());
    let born: Born = sqlx::query_as(concat!(
        "INSERT INTO oe_bi_dashboards_dashboard (id, created_at, updated_at, name, description, owner_user_id, \
         scope, project_id, layout_json, is_default, refresh_interval_seconds, cross_filter_enabled) \
         SELECT $1, now, now, $2, $3, $4, 'project', $5, $6::text::json, false, 300, false \
         FROM clock_timestamp() now",
        born!()
    ))
    .bind(&id)
    .bind(&template.name)
    .bind(&template.description)
    .bind(&user.id)
    .bind(project)
    .bind(written(&layout))
    .fetch_one(change.db())
    .await?;
    for tile in &template.widgets {
        sqlx::query(
            "INSERT INTO oe_bi_dashboards_widget (id, created_at, updated_at, dashboard_id, widget_type, kpi_code, \
             config_json, position_x, position_y, width, height, order_seq) \
             SELECT $1, now, now, $2, $3, $4, $5::text::json, $6, $7, $8, $9, $10 FROM clock_timestamp() now",
        )
        .bind(new_id())
        .bind(&id)
        .bind(&tile.widget_type)
        .bind(&tile.kpi_code)
        .bind(json::dumps(&tile.config_json).replace(NOWHERE, project))
        .bind(tile.position_x)
        .bind(tile.position_y)
        .bind(tile.width)
        .bind(tile.height)
        .bind(tile.order_seq)
        .execute(change.db())
        .await?;
    }
    let data = json!({"dashboard_id": id, "project_id": project, "template_code": code});
    let event = told("bi.dashboard.template_installed", format!("dashboard:{id}"), data);
    let row = Dashboard {
        id: Id(id),
        name: template.name.clone(),
        description: template.description.clone(),
        owner_user_id: Some(Id(user.id)),
        scope: "project".to_owned(),
        role_ref: None,
        project_id: Some(Id(project.to_owned())),
        layout_json: Stored(layout),
        is_default: false,
        refresh_interval_seconds: 300,
        cross_filter_enabled: false,
        created_at: born.created_at,
        updated_at: born.updated_at,
    };
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, HISTORY, Events::Send(vec![event])))
}

pub async fn delete_benchmark_set(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let gone = sqlx::query("DELETE FROM oe_bi_dashboards_benchmark_set WHERE id = $1 AND owner_user_id = $2")
        .bind(ctx.id("set_id")?)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(missing("Benchmark set not found"));
    }
    Ok(answer(change, Reply::nothing()))
}
