//! Owner-furnished items and agreements: the two lists with their findings, and their writes. A
//! project under governance is left to Python, which asks the gates whether procurement is released,
//! and so is an item that the plant register holds.

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule,
    State, Stop,
    body::{self, Field},
    catalogues, new_id,
    write::{Update, Written},
};
use rust_decimal::Decimal;
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection, Row, postgres::PgRow};

use crate::{
    NAMED, READ,
    compare::effective,
    write::{activity, dashed, editing, given, model, package_code, quiet, refused, word},
};

const ITEM_KINDS: &[&str] = &["equipment", "material", "design", "service", "utility"];
const INSTALLERS: &[&str] = &["owner", "package"];
const ROUTES: &[&str] = &["rfq", "purchase_order", "requisition", "framework", "existing_stock", "none_yet"];
const STATES: &[&str] = &["identified", "route_set", "ordered", "delivered", "handed_to_installer"];
const GROUPS: &[&str] = &["contract_form", "land_tenure", "utility_contract", "user_agreement", "partner_structure"];
const ITEM_STATES: &[&str] = &["draft", "negotiating", "agreed", "signed", "terminated"];
const PRICE_BASES: &[&str] =
    &["remeasure", "lump_sum", "gmp", "target_cost", "cost_reimbursable", "availability_payment"];
const LINKS: &[(&str, &str)] =
    &[("rfq", "oe_rfq_rfq"), ("purchase_order", "oe_procurement_po"), ("requisition", "oe_procurement_requisition")];

pub(crate) fn routes(m: Module) -> Module {
    let read = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let edit = Access::Project { permission: Some("delivery_model.edit"), rule: Rule::Shared };
    m.get("list_ofi", "/api/v1/delivery-model/projects/{project_id}/ofi", read, State::On, list_ofi)
        .write_body(
            "create_ofi",
            Method::POST,
            "/api/v1/delivery-model/projects/{project_id}/ofi",
            edit,
            State::On,
            create_ofi,
        )
        .write_body(
            "update_ofi",
            Method::PATCH,
            "/api/v1/delivery-model/projects/{project_id}/ofi/{ofi_id}",
            edit,
            State::On,
            update_ofi,
        )
        .write_body(
            "set_ofi_route",
            Method::PUT,
            "/api/v1/delivery-model/projects/{project_id}/ofi/{ofi_id}/route",
            edit,
            State::On,
            set_route,
        )
        .write_body(
            "set_ofi_status",
            Method::POST,
            "/api/v1/delivery-model/projects/{project_id}/ofi/{ofi_id}/status",
            edit,
            State::On,
            set_status,
        )
        .get(
            "list_contract_items",
            "/api/v1/delivery-model/projects/{project_id}/contract-items",
            read,
            State::On,
            list_items,
        )
        .write_body(
            "create_contract_item",
            Method::POST,
            "/api/v1/delivery-model/projects/{project_id}/contract-items",
            edit,
            State::On,
            create_item,
        )
        .write_body(
            "update_contract_item",
            Method::PATCH,
            "/api/v1/delivery-model/projects/{project_id}/contract-items/{item_id}",
            edit,
            State::On,
            update_item,
        )
}

#[derive(Serialize)]
struct Finding {
    code: &'static str,
    severity: &'static str,
    #[serde(rename = "ref")]
    on: String,
    params: Value,
}

fn error(code: &'static str, on: &str, params: Value) -> Finding {
    Finding { code, severity: "error", on: on.to_owned(), params }
}

fn warning(code: &'static str, on: &str, params: Value) -> Finding {
    Finding { code, severity: "warning", on: on.to_owned(), params }
}

/// The plan has to be there, and no governance model may decide when procurement is released.
async fn planned(ctx: &Ctx, db: &mut PgConnection) -> Result<(), Stop> {
    let (started, governed): (bool, bool) = sqlx::query_as(
        "SELECT EXISTS (SELECT FROM oe_delivery_model_model WHERE project_id = $1), \
                EXISTS (SELECT FROM oe_governance_model WHERE project_id = $1)",
    )
    .bind(ctx.project()?)
    .fetch_one(db)
    .await?;
    if !started {
        return Err(refused());
    }
    if governed {
        return Err(Stop::Forward("Python asks the gates whether procurement is released"));
    }
    Ok(())
}

/// A day as the schema writes it; another text in the column is read in Python.
fn day(text: Option<&str>) -> Result<Option<&str>, Stop> {
    let Some(text) = text.filter(|text| !text.is_empty()) else { return Ok(None) };
    let value = Value::from(text);
    if dashed(&value).is_none() || body::day(&value).is_none() {
        return Err(Stop::Forward("a date of another form"));
    }
    Ok(Some(text))
}

// ── owner-furnished items ────────────────────────────────────────────────

#[derive(FromRow)]
struct Supplied {
    id: String,
    code: String,
    description: String,
    item_kind: String,
    install_by: String,
    package_id: Option<String>,
    procurement_route: String,
    link_kind: Option<String>,
    link_id: String,
    linked: bool,
    linked_status: Option<String>,
    arrival: Option<String>,
    schedule_activity_id: Option<String>,
    need_by_date: Option<String>,
    expected_delivery_date: Option<String>,
    enquiry_date: Option<String>,
    lead_time_days: Option<i32>,
    plant_item_id: Option<String>,
    status: String,
}

#[derive(Serialize)]
struct Link {
    kind: String,
    id: String,
    status: Option<String>,
    missing: bool,
}

#[derive(Serialize)]
struct Item {
    id: String,
    code: String,
    description: String,
    item_kind: String,
    install_by: String,
    package_id: Option<String>,
    procurement_route: String,
    link: Option<Link>,
    schedule_activity_id: Option<String>,
    need_by_date: Option<String>,
    expected_delivery_date: Option<String>,
    enquiry_date: Option<String>,
    lead_time_days: Option<i32>,
    plant_item_id: Option<String>,
    status: String,
    plant_item: Option<()>,
    dates_source: &'static str,
    latest_order_date: Option<()>,
    findings: Vec<Finding>,
}

/// `ofi_views`: every item by its code, with rules 10 and 11.
async fn items(ctx: &Ctx, db: &mut PgConnection) -> Result<Vec<Item>, Stop> {
    let project = ctx.project()?;
    planned(ctx, db).await?;
    let found: Vec<Supplied> = sqlx::query_as(
        "SELECT o.id, o.code, o.description, o.item_kind, o.install_by, o.package_id, o.procurement_route, \
                o.link_kind, coalesce(o.link_id, 'None') AS link_id, l.found IS NOT NULL AS linked, \
                l.status AS linked_status, l.arrival, o.schedule_activity_id, o.need_by_date, \
                o.expected_delivery_date, o.enquiry_date, o.lead_time_days, o.plant_item_id, o.status \
           FROM oe_delivery_model_ofi o \
           LEFT JOIN LATERAL ( \
                SELECT true AS found, status::text AS status, NULL::text AS arrival \
                  FROM oe_rfq_rfq WHERE o.link_kind = 'rfq' AND id = o.link_id \
                UNION ALL SELECT true, status::text, delivery_date::text \
                  FROM oe_procurement_po WHERE o.link_kind = 'purchase_order' AND id = o.link_id \
                UNION ALL SELECT true, status::text, estimated_delivery_date::text \
                  FROM oe_procurement_requisition WHERE o.link_kind = 'requisition' AND id = o.link_id \
           ) l ON true \
          WHERE o.project_id = $1 ORDER BY o.code",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    let packages: Vec<(String, Option<String>)> = sqlx::query_as(
        "SELECT id, need_date FROM oe_delivery_model_package WHERE project_id = $1 AND status <> 'cancelled'",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    let mut out = Vec::with_capacity(found.len());
    for row in found {
        if row.plant_item_id.is_some() {
            return Err(Stop::Forward("an item that the plant register holds"));
        }
        let link_kind = row.link_kind.filter(|kind| !kind.is_empty());
        let expected = row.arrival.filter(|day| !day.is_empty()).or(row.expected_delivery_date);
        let mut findings = Vec::new();
        if !matches!(row.status.as_str(), "delivered" | "handed_to_installer") {
            let package = row.package_id.as_deref().and_then(|id| packages.iter().find(|(found, _)| found == id));
            let no_route = matches!(row.procurement_route.as_str(), "" | "none_yet");
            let no_installer = row.install_by == "package" && package.is_none();
            if no_route || no_installer {
                let params = json!({"route": !no_route, "installer": !no_installer});
                findings.push(warning("ofi_without_route", &row.code, params));
            }
            let arrives = day(expected.as_deref())?;
            let needed = day(package.and_then(|(_, need)| need.as_deref()))?;
            if let (Some(arrives), Some(needed)) = (arrives, needed)
                && arrives > needed
            {
                let params = json!({"expected": arrives, "needed": needed});
                findings.push(warning("ofi_late_for_installer", &row.code, params));
            }
        }
        out.push(Item {
            id: row.id,
            code: row.code,
            description: row.description,
            item_kind: row.item_kind,
            install_by: row.install_by,
            package_id: row.package_id,
            procurement_route: row.procurement_route,
            link: link_kind.map(|kind| Link { kind, id: row.link_id, status: row.linked_status, missing: !row.linked }),
            schedule_activity_id: row.schedule_activity_id,
            need_by_date: row.need_by_date,
            expected_delivery_date: expected,
            enquiry_date: row.enquiry_date,
            lead_time_days: row.lead_time_days,
            plant_item_id: None,
            status: row.status,
            plant_item: None,
            dates_source: "own",
            latest_order_date: None,
            findings,
        });
    }
    Ok(out)
}

/// The findings of the supplies, in the order of the items.
pub(crate) async fn item_findings(ctx: &Ctx, db: &mut PgConnection) -> Result<Vec<Value>, Stop> {
    let found = items(ctx, db).await?.into_iter().flat_map(|item| item.findings);
    found.map(|finding| serde_json::to_value(finding).map_err(|_| refused())).collect()
}

async fn list_ofi(ctx: Ctx, _: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    crate::page(items(&ctx, &mut db).await?)
}

async fn item_view(ctx: &Ctx, change: &mut Change, id: &str) -> Result<Reply, Stop> {
    let found = items(ctx, change.db()).await?;
    Reply::json(&found.into_iter().find(|item| item.id == id).ok_or_else(refused)?)
}

fn event(ctx: &Ctx, name: &'static str, object: &str, key: &str, id: &str) -> Result<Events, Stop> {
    let mut data = json!({"project_id": ctx.project()?});
    data[key] = Value::from(id);
    let object = format!("{object}:{id}");
    Ok(Events::Send(vec![Event { name, source_module: "delivery_model", object, data }]))
}

/// The package is one of this project.
async fn own_package(ctx: &Ctx, change: &mut Change, package: Option<&str>) -> Result<(), Stop> {
    let Some(package) = package else { return Ok(()) };
    let there: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT FROM oe_delivery_model_package WHERE id = $1 AND project_id = $2)")
            .bind(package)
            .bind(ctx.project()?)
            .fetch_one(change.db())
            .await?;
    if there { Ok(()) } else { Err(refused()) }
}

struct NewItem {
    code: String,
    description: String,
    item_kind: String,
    install_by: String,
    package_id: Option<String>,
    need_by_date: Option<String>,
    expected_delivery_date: Option<String>,
    enquiry_date: Option<String>,
    lead_time_days: Option<i32>,
    schedule_activity_id: Option<String>,
}

fn days(value: &Value) -> Option<i32> {
    body::whole(0, 3650)(value).and_then(|days| i32::try_from(days).ok())
}

impl Input for NewItem {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "code",
            "description",
            "item_kind",
            "install_by",
            "package_id",
            "need_by_date",
            "expected_delivery_date",
            "enquiry_date",
            "lead_time_days",
            "schedule_activity_id",
            "plant_item_id",
        ])?;
        if fields.get("plant_item_id", body::id)?.optional().is_some() {
            return Err(Stop::Forward("an item of the plant register"));
        }
        Ok(Self {
            code: fields.get("code", package_code)?.required()?,
            description: fields.get("description", body::stripped(1, 5000))?.required()?,
            item_kind: fields.get("item_kind", word(ITEM_KINDS))?.or("equipment".to_owned())?,
            install_by: fields.get("install_by", word(INSTALLERS))?.or("package".to_owned())?,
            package_id: fields.get("package_id", body::id)?.optional(),
            need_by_date: fields.get("need_by_date", dashed)?.optional(),
            expected_delivery_date: fields.get("expected_delivery_date", dashed)?.optional(),
            enquiry_date: fields.get("enquiry_date", dashed)?.optional(),
            lead_time_days: fields.get("lead_time_days", days)?.optional(),
            schedule_activity_id: fields.get("schedule_activity_id", body::id)?.optional(),
        })
    }
}

async fn create_ofi(ctx: Ctx, user: Principal, new: NewItem, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    model(&ctx, &mut change).await?;
    let project = ctx.project()?;
    let taken: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT FROM oe_delivery_model_ofi WHERE project_id = $1 AND code = $2)")
            .bind(project)
            .bind(&new.code)
            .fetch_one(change.db())
            .await?;
    if taken {
        return Err(refused());
    }
    own_package(&ctx, &mut change, new.package_id.as_deref()).await?;
    let id = new_id();
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_delivery_model_ofi (id, created_at, updated_at, project_id, code, description, item_kind, \
         install_by, package_id, procurement_route, need_by_date, expected_delivery_date, enquiry_date, \
         lead_time_days, schedule_activity_id, status) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8, 'none_yet', $9, $10, $11, \
         $12, $13, 'identified')",
    )
    .bind(&id)
    .bind(&now)
    .bind(project)
    .bind(&new.code)
    .bind(new.description)
    .bind(new.item_kind)
    .bind(new.install_by)
    .bind(new.package_id)
    .bind(new.need_by_date)
    .bind(new.expected_delivery_date)
    .bind(new.enquiry_date)
    .bind(new.lead_time_days)
    .bind(new.schedule_activity_id)
    .execute(change.db())
    .await?;
    let reply = item_view(&ctx, &mut change, &id).await?.created();
    let history = activity("delivery_ofi", &id, "ofi_created", json!({"code": new.code}));
    let events = event(&ctx, "delivery_model.ofi.created", "delivery_ofi", "ofi_id", &id)?;
    Ok(change.done(reply, history, events))
}

/// Text columns as sent: absent, `null` or a value.
type Sent = Vec<(&'static str, Option<Option<String>>)>;

/// A column that takes no `null`.
fn kept<'a>(
    fields: &Fields<'a>,
    name: &'static str,
    read: impl FnOnce(&'a Value) -> Option<String>,
) -> Result<(&'static str, Option<Option<String>>), Stop> {
    Ok((name, given(fields.get(name, read)?)?.map(Some)))
}

fn cleared<'a>(
    fields: &Fields<'a>,
    name: &'static str,
    read: impl FnOnce(&'a Value) -> Option<String>,
) -> Result<(&'static str, Option<Option<String>>), Stop> {
    let field: Field<String> = fields.get(name, read)?;
    Ok((name, field.sent()))
}

/// Puts what was sent over what the row holds.
fn merge(update: &mut Update, row: &PgRow, sent: Sent) -> Result<(), Stop> {
    for (name, value) in sent {
        let Some(value) = value else { continue };
        let old: Option<String> = row.try_get(name)?;
        update.set(name, &old, value);
    }
    Ok(())
}

struct ItemPatch {
    texts: Sent,
    lead_time_days: Option<Option<i32>>,
}

impl Input for ItemPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "description",
            "item_kind",
            "install_by",
            "package_id",
            "need_by_date",
            "expected_delivery_date",
            "enquiry_date",
            "lead_time_days",
            "schedule_activity_id",
            "plant_item_id",
        ])?;
        if fields.get("plant_item_id", body::id)?.optional().is_some() {
            return Err(Stop::Forward("an item of the plant register"));
        }
        Ok(Self {
            texts: vec![
                kept(fields, "description", body::stripped(1, 5000))?,
                kept(fields, "item_kind", word(ITEM_KINDS))?,
                kept(fields, "install_by", word(INSTALLERS))?,
                cleared(fields, "package_id", body::id)?,
                cleared(fields, "need_by_date", dashed)?,
                cleared(fields, "expected_delivery_date", dashed)?,
                cleared(fields, "enquiry_date", dashed)?,
                cleared(fields, "schedule_activity_id", body::id)?,
            ],
            lead_time_days: fields.get("lead_time_days", days)?.sent(),
        })
    }
}

/// The row a writer of one item takes. One that the plant register holds is Python's.
async fn held_item(ctx: &Ctx, change: &mut Change, id: &str) -> Result<PgRow, Stop> {
    let row = sqlx::query(
        "SELECT description, item_kind, install_by, package_id, need_by_date, expected_delivery_date, enquiry_date, \
                schedule_activity_id, lead_time_days, procurement_route, link_kind, link_id, status, plant_item_id \
           FROM oe_delivery_model_ofi WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(id)
    .bind(ctx.project()?)
    .fetch_optional(change.db())
    .await?
    .ok_or_else(refused)?;
    if row.try_get::<Option<String>, _>("plant_item_id")?.is_some() {
        return Err(Stop::Forward("an item that the plant register holds"));
    }
    Ok(row)
}

async fn update_ofi(ctx: Ctx, user: Principal, patch: ItemPatch, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    let id = ctx.id("ofi_id")?;
    let row = held_item(&ctx, &mut change, id).await?;
    if let Some((_, Some(Some(package)))) = patch.texts.iter().find(|(name, _)| *name == "package_id") {
        own_package(&ctx, &mut change, Some(package)).await?;
    }
    let mut update = Update::new("oe_delivery_model_ofi");
    merge(&mut update, &row, patch.texts)?;
    if let Some(days) = patch.lead_time_days {
        update.set("lead_time_days", &row.try_get::<Option<i32>, _>("lead_time_days")?, days);
    }
    update.run(id, change.db()).await?;
    let reply = item_view(&ctx, &mut change, id).await?;
    let history = activity("delivery_ofi", id, "ofi_updated", Value::Null);
    Ok(change.done(reply, history, quiet()))
}

struct Routed {
    route: String,
    link: Option<(&'static str, &'static str, String)>,
}

impl Input for Routed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["procurement_route", "link_kind", "link_id"])?;
        let route = fields.get("procurement_route", word(ROUTES))?.required()?;
        let kind = fields.get("link_kind", body::stripped(0, usize::MAX))?.optional();
        let id = fields.get("link_id", body::id)?.optional();
        let link = match (kind, id) {
            (None, None) => None,
            (Some(kind), Some(id)) => {
                let (kind, table) = LINKS.iter().find(|(known, _)| *known == kind).copied().ok_or_else(refused)?;
                Some((kind, table, id))
            }
            _ => return Err(refused()),
        };
        Ok(Self { route, link })
    }
}

/// The history row the state machine writes for a move of an item.
fn moved(ctx: &Ctx, id: &str, from: &str, to: &str, description: &str) -> Result<History, Stop> {
    let mut metadata = Map::new();
    metadata.insert("transition_description".to_owned(), Value::from(description));
    metadata.insert("project_id".to_owned(), Value::from(ctx.project()?));
    let row = Activity {
        entity_type: "delivery_ofi",
        entity_id: id.to_owned(),
        action: "status_changed",
        module: None,
        metadata,
    };
    Ok(History::Moved { row, from: from.to_owned(), to: to.to_owned() })
}

async fn set_route(ctx: Ctx, user: Principal, new: Routed, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    let id = ctx.id("ofi_id")?;
    let row = held_item(&ctx, &mut change, id).await?;
    if let Some((_, table, link)) = &new.link {
        let mut sql = sqlx::QueryBuilder::<sqlx::Postgres>::new("SELECT EXISTS (SELECT FROM ");
        sql.push(*table).push(" WHERE id = ").push_bind(link);
        sql.push(" AND project_id = ").push_bind(ctx.project()?).push(")");
        let there: bool = sql.build_query_scalar().fetch_one(change.db()).await?;
        if !there {
            return Err(refused());
        }
    }
    let status: String = row.try_get("status")?;
    let next = match (new.route.as_str(), status.as_str()) {
        ("none_yet", "route_set") => Some(("identified", "route cleared")),
        ("none_yet", _) => None,
        (_, "identified") => Some(("route_set", "procurement route set")),
        _ => None,
    };
    let (kind, link) = match new.link {
        Some((kind, _, link)) => (Some(kind.to_owned()), Some(link)),
        None => (None, None),
    };
    let mut update = Update::new("oe_delivery_model_ofi");
    update.set("procurement_route", &row.try_get::<String, _>("procurement_route")?, new.route.clone());
    update.set("link_kind", &row.try_get::<Option<String>, _>("link_kind")?, kind);
    update.set("link_id", &row.try_get::<Option<String>, _>("link_id")?, link);
    if let Some((to, _)) = next {
        update.set("status", &status, to.to_owned());
    }
    update.run(id, change.db()).await?;
    let reply = item_view(&ctx, &mut change, id).await?;
    let mut history = Vec::new();
    if let Some((to, description)) = next {
        history.push(moved(&ctx, id, &status, to, description)?);
    }
    history.push(activity("delivery_ofi", id, "ofi_route_set", json!({"route": new.route})));
    Ok(change.done(reply, History::Several(history), quiet()))
}

struct Reached(String);

impl Input for Reached {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["status"])?;
        Ok(Self(fields.get("status", word(STATES))?.required()?))
    }
}

async fn set_status(ctx: Ctx, user: Principal, Reached(to): Reached, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    let id = ctx.id("ofi_id")?;
    let row = held_item(&ctx, &mut change, id).await?;
    let from: String = row.try_get("status")?;
    if to != "identified" && row.try_get::<String, _>("procurement_route")? == "none_yet" {
        return Err(refused());
    }
    let description = match (from.as_str(), to.as_str()) {
        ("identified", "route_set") => "procurement route set",
        ("route_set", "identified") => "route cleared",
        ("route_set", "ordered") => "ordered",
        ("ordered", "route_set") => "order cancelled",
        ("ordered", "delivered") => "delivered",
        ("delivered", "handed_to_installer") => "handed to the installing package",
        _ => return Err(refused()),
    };
    let mut update = Update::new("oe_delivery_model_ofi");
    update.set("status", &from, to.clone());
    update.run(id, change.db()).await?;
    let reply = item_view(&ctx, &mut change, id).await?;
    let history = moved(&ctx, id, &from, &to, description)?;
    Ok(change.done(reply, history, quiet()))
}

// ── agreements ───────────────────────────────────────────────────────────

#[derive(Serialize, FromRow)]
struct Agreement {
    id: String,
    code: String,
    group_code: String,
    kind_code: String,
    title: String,
    counterparty: String,
    package_id: Option<String>,
    status: String,
    reference: String,
    start_date: Option<String>,
    end_date: Option<String>,
    price_basis: Option<String>,
    share_percent: Option<String>,
    notes: String,
    #[sqlx(skip)]
    kind_known: bool,
    #[sqlx(skip)]
    findings: Vec<Finding>,
}

pub(crate) fn list_of<'a>(record: &'a Map<String, Value>, key: &str) -> &'a [Value] {
    record.get(key).and_then(Value::as_array).map_or(&[], Vec::as_slice)
}

pub(crate) fn text_of<'a>(value: &'a Value, key: &str) -> Option<&'a str> {
    value.get(key).and_then(Value::as_str)
}

/// The form of the catalogue with the overrides of the option of the project over it.
pub(crate) async fn effective_form(
    ctx: &Ctx,
    db: &mut PgConnection,
    catalogue: &Map<String, Value>,
    code: &str,
) -> Result<Option<Map<String, Value>>, Stop> {
    let Some(form) = list_of(catalogue, "forms").iter().find(|form| text_of(form, "code") == Some(code)) else {
        return Ok(None);
    };
    let overrides: Option<String> = sqlx::query_scalar(
        "SELECT overrides::text FROM oe_delivery_model_option WHERE project_id = $1 AND form_code = $2",
    )
    .bind(ctx.project()?)
    .bind(code)
    .fetch_optional(db)
    .await?;
    let overrides: Option<Map<String, Value>> = serde_json::from_str(overrides.as_deref().unwrap_or("null"))
        .map_err(|_| Stop::Forward("overrides of another form"))?;
    effective(form, &overrides.unwrap_or_default()).map(Some)
}

/// The price bases of the chosen form, as an option of the project may have changed them.
async fn price_bases(
    ctx: &Ctx,
    db: &mut PgConnection,
    catalogue: &Map<String, Value>,
) -> Result<Option<Vec<String>>, Stop> {
    let code: Option<String> =
        sqlx::query_scalar("SELECT selected_form_code FROM oe_delivery_model_model WHERE project_id = $1")
            .bind(ctx.project()?)
            .fetch_one(&mut *db)
            .await?;
    let Some(code) = code else { return Ok(None) };
    let Some(form) = effective_form(ctx, db, catalogue, &code).await? else { return Ok(None) };
    let bases: Vec<String> = form
        .get("allowed_price_bases")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter_map(|basis| basis.as_str().map(str::to_owned))
        .collect();
    if !bases.is_empty() {
        return Ok(Some(bases));
    }
    Ok(Some(form.get("price_basis_at_award").and_then(Value::as_str).map(str::to_owned).into_iter().collect()))
}

pub(crate) async fn catalogue_of(ctx: &Ctx) -> Result<std::sync::Arc<oe_core::stored::Record>, Stop> {
    let pin = catalogues::pin(ctx, "oe_delivery_model_model").await?.ok_or_else(refused)?;
    catalogues::pinned(ctx, "delivery_forms", &pin, NAMED)
}

/// `contract_item_views`: by group and code, with the rules of the agreements.
async fn agreements(ctx: &Ctx, db: &mut PgConnection) -> Result<Vec<Agreement>, Stop> {
    planned(ctx, db).await?;
    let catalogue = catalogue_of(ctx).await?;
    let mut rows: Vec<Agreement> = sqlx::query_as(
        "SELECT id, code, group_code, kind_code, title, counterparty, package_id, status, reference, start_date, \
                end_date, price_basis, share_percent, notes \
           FROM oe_delivery_model_contract_item WHERE project_id = $1 ORDER BY group_code, code",
    )
    .bind(ctx.project()?)
    .fetch_all(&mut *db)
    .await?;
    let bases = price_bases(ctx, db, &catalogue).await?;
    let kinds = list_of(&catalogue, "contract_kinds");
    let mut partners = Decimal::ZERO;
    let mut shared = false;
    for row in &mut rows {
        row.kind_known = kinds.iter().any(|kind| {
            text_of(kind, "group") == Some(&row.group_code) && text_of(kind, "code") == Some(&row.kind_code)
        });
        let mut findings = Vec::new();
        if !kinds.is_empty() && !row.kind_known {
            findings.push(error("contract_item_kind_unknown", &row.code, json!({"kind": row.kind_code})));
        }
        let (start, end) = (day(row.start_date.as_deref())?, day(row.end_date.as_deref())?);
        if let (Some(start), Some(end)) = (start, end)
            && end < start
        {
            findings.push(error("contract_item_dates_invalid", &row.code, json!({"start": start, "end": end})));
        }
        if matches!(row.status.as_str(), "agreed" | "signed") && row.counterparty.trim().is_empty() {
            let params = json!({"status": row.status});
            findings.push(error("contract_item_without_counterparty", &row.code, params));
        }
        if let (Some(bases), Some(basis)) = (&bases, row.price_basis.as_deref().filter(|basis| !basis.is_empty()))
            && row.group_code == "contract_form"
            && !bases.iter().any(|known| known == basis)
        {
            let params = json!({"basis": basis});
            findings.push(warning("contract_form_price_basis_inconsistent", &row.code, params));
        }
        if row.group_code == "partner_structure"
            && row.status != "terminated"
            && let Some(share) = row.share_percent.as_deref().filter(|share| !share.is_empty())
        {
            let share = percent(&Value::from(share)).and_then(|share| share.parse::<Decimal>().ok());
            partners += share.ok_or(Stop::Forward("a share of another form"))?;
            shared = true;
        }
        row.findings = findings;
    }
    // Python files these findings under the group, so only an agreement with that code shows them.
    if shared && partners != Decimal::ONE_HUNDRED {
        let total = partners.to_string();
        for row in rows.iter_mut().filter(|row| row.code == "partner_structure") {
            let params = json!({"total": total});
            row.findings.push(error("partner_shares_not_100", "partner_structure", params));
        }
    }
    Ok(rows)
}

async fn list_items(ctx: Ctx, _: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    crate::page(agreements(&ctx, &mut db).await?)
}

async fn agreement_view(ctx: &Ctx, change: &mut Change, id: &str) -> Result<Reply, Stop> {
    let found = agreements(ctx, change.db()).await?;
    Reply::json(&found.into_iter().find(|row| row.id == id).ok_or_else(refused)?)
}

/// `^(100(\.0{1,4})?|\d{1,2}(\.\d{1,4})?)$`.
fn percent(value: &Value) -> Option<String> {
    body::stripped(1, 10)(value).filter(|text| {
        let (whole, part) = text.split_once('.').map_or((text.as_str(), None), |(whole, part)| (whole, Some(part)));
        let digits = |text: &str, most| (1..=most).contains(&text.len()) && text.bytes().all(|b| b.is_ascii_digit());
        let part_fits = part.is_none_or(|part| digits(part, 4));
        part_fits && (digits(whole, 2) || whole == "100" && part.is_none_or(|part| part.bytes().all(|b| b == b'0')))
    })
}

/// `^[a-z0-9][a-z0-9_]*$`.
fn kind_code(value: &Value) -> Option<String> {
    body::stripped(1, 64)(value).filter(|code| {
        !code.starts_with('_') && code.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
    })
}

/// A catalogue without contract kinds accepts any code; one with kinds is closed.
fn known_kind(ctx_catalogue: &Map<String, Value>, group: &str, kind: &str) -> Result<(), Stop> {
    let kinds = list_of(ctx_catalogue, "contract_kinds");
    let known = kinds.iter().any(|k| text_of(k, "group") == Some(group) && text_of(k, "code") == Some(kind));
    if kinds.is_empty() || known { Ok(()) } else { Err(refused()) }
}

struct NewAgreement {
    code: String,
    group_code: String,
    kind_code: String,
    title: String,
    counterparty: String,
    package_id: Option<String>,
    status: String,
    reference: String,
    start_date: Option<String>,
    end_date: Option<String>,
    price_basis: Option<String>,
    share_percent: Option<String>,
    notes: String,
}

impl Input for NewAgreement {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "code",
            "group_code",
            "kind_code",
            "title",
            "counterparty",
            "package_id",
            "status",
            "reference",
            "start_date",
            "end_date",
            "price_basis",
            "share_percent",
            "notes",
        ])?;
        let text = |name: &str, most| fields.get(name, body::stripped(0, most))?.or(String::new());
        let new = Self {
            code: fields.get("code", package_code)?.required()?,
            group_code: fields.get("group_code", word(GROUPS))?.required()?,
            kind_code: fields.get("kind_code", kind_code)?.required()?,
            title: text("title", 500)?,
            counterparty: text("counterparty", 255)?,
            package_id: fields.get("package_id", body::id)?.optional(),
            status: fields.get("status", word(ITEM_STATES))?.or("draft".to_owned())?,
            reference: text("reference", 120)?,
            start_date: fields.get("start_date", dashed)?.optional(),
            end_date: fields.get("end_date", dashed)?.optional(),
            price_basis: fields.get("price_basis", word(PRICE_BASES))?.optional(),
            share_percent: fields.get("share_percent", percent)?.optional(),
            notes: text("notes", 5000)?,
        };
        let foreign_basis = new.price_basis.is_some() && new.group_code != "contract_form";
        if foreign_basis || new.share_percent.is_some() && new.group_code != "partner_structure" {
            return Err(refused());
        }
        Ok(new)
    }
}

async fn create_item(ctx: Ctx, user: Principal, new: NewAgreement, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    model(&ctx, &mut change).await?;
    let project = ctx.project()?;
    let taken: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT FROM oe_delivery_model_contract_item WHERE project_id = $1 AND code = $2)",
    )
    .bind(project)
    .bind(&new.code)
    .fetch_one(change.db())
    .await?;
    if taken {
        return Err(refused());
    }
    own_package(&ctx, &mut change, new.package_id.as_deref()).await?;
    known_kind(&*catalogue_of(&ctx).await?, &new.group_code, &new.kind_code)?;
    let id = new_id();
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_delivery_model_contract_item (id, created_at, updated_at, project_id, code, group_code, \
         kind_code, title, counterparty, package_id, status, reference, start_date, end_date, price_basis, \
         share_percent, notes) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, \
         $14, $15, $16)",
    )
    .bind(&id)
    .bind(&now)
    .bind(project)
    .bind(&new.code)
    .bind(new.group_code)
    .bind(new.kind_code)
    .bind(new.title)
    .bind(new.counterparty)
    .bind(new.package_id)
    .bind(new.status)
    .bind(new.reference)
    .bind(new.start_date)
    .bind(new.end_date)
    .bind(new.price_basis)
    .bind(new.share_percent)
    .bind(new.notes)
    .execute(change.db())
    .await?;
    let reply = agreement_view(&ctx, &mut change, &id).await?.created();
    let history = activity("delivery_contract_item", &id, "contract_item_created", json!({"code": new.code}));
    let events = event(&ctx, "delivery_model.contract_item.created", "delivery_contract_item", "item_id", &id)?;
    Ok(change.done(reply, history, events))
}

struct AgreementPatch(Sent);

impl Input for AgreementPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "kind_code",
            "title",
            "counterparty",
            "package_id",
            "status",
            "reference",
            "start_date",
            "end_date",
            "price_basis",
            "share_percent",
            "notes",
        ])?;
        Ok(Self(vec![
            kept(fields, "kind_code", kind_code)?,
            kept(fields, "title", body::stripped(0, 500))?,
            kept(fields, "counterparty", body::stripped(0, 255))?,
            cleared(fields, "package_id", body::id)?,
            kept(fields, "status", word(ITEM_STATES))?,
            kept(fields, "reference", body::stripped(0, 120))?,
            cleared(fields, "start_date", dashed)?,
            cleared(fields, "end_date", dashed)?,
            cleared(fields, "price_basis", word(PRICE_BASES))?,
            cleared(fields, "share_percent", percent)?,
            kept(fields, "notes", body::stripped(0, 5000))?,
        ]))
    }
}

async fn update_item(
    ctx: Ctx,
    user: Principal,
    AgreementPatch(sent): AgreementPatch,
    mut change: Change,
) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    let id = ctx.id("item_id")?;
    let row = sqlx::query(
        "SELECT group_code, kind_code, title, counterparty, package_id, status, reference, start_date, end_date, \
                price_basis, share_percent, notes \
           FROM oe_delivery_model_contract_item WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(id)
    .bind(ctx.project()?)
    .fetch_optional(change.db())
    .await?
    .ok_or_else(refused)?;
    let group: String = row.try_get("group_code")?;
    let sent_value = |name: &str| sent.iter().find(|(found, _)| *found == name).and_then(|(_, value)| value.clone());
    own_package(&ctx, &mut change, sent_value("package_id").flatten().as_deref()).await?;
    if let Some(Some(kind)) = sent_value("kind_code") {
        known_kind(&*catalogue_of(&ctx).await?, &group, &kind)?;
    }
    let foreign_basis = sent_value("price_basis").flatten().is_some() && group != "contract_form";
    if foreign_basis || sent_value("share_percent").flatten().is_some() && group != "partner_structure" {
        return Err(refused());
    }
    let mut update = Update::new("oe_delivery_model_contract_item");
    merge(&mut update, &row, sent)?;
    update.run(id, change.db()).await?;
    let reply = agreement_view(&ctx, &mut change, id).await?;
    let history = activity("delivery_contract_item", id, "contract_item_updated", Value::Null);
    Ok(change.done(reply, history, quiet()))
}
