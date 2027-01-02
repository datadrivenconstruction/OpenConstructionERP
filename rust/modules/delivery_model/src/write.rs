//! Writes of the package plan, and the removal of options, owner-furnished items and agreements.
//! Refusals are left to Python, which words them in the language of the caller.

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule,
    State, Stop,
    body::{self, Field},
    catalogues, new_id,
    write::{Update, Written},
};
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{NAMED, Package, READ, rows};

const MODULE: &str = "delivery_model";
pub(crate) const EDITABLE: &[&str] = &["draft", "under_evaluation", "reopened"];
const KINDS: &[&str] = &[
    "design",
    "construction",
    "design_and_construction",
    "supply",
    "supply_and_install",
    "management_services",
    "operation",
    "project_agreement",
];
const CONTRACTING: &[&str] = &["owner", "manager"];
const PRICE_BASES: &[&str] =
    &["remeasure", "lump_sum", "gmp", "target_cost", "cost_reimbursable", "availability_payment"];
/// A kind of link, the table of the records it points at and what hides a row of it. Python does not
/// find the copy of a package that another module still writes.
const LINKS: &[(&str, &str, &str)] = &[
    ("bid_package", "oe_bid_management_package", " AND legacy_source IS NULL"),
    ("tender_package", "oe_tendering_package", ""),
    ("rfq", "oe_rfq_rfq", ""),
    ("subcontract_agreement", "oe_subcontractors_agreement", ""),
    ("contract", "oe_contracts_contract", ""),
];
const FIELDS: &[&str] = &[
    "title",
    "kind",
    "designs",
    "builds",
    "supplies",
    "manages",
    "party",
    "contracting_party",
    "price_basis",
    "standard_form",
    "parent_id",
    "scope",
    "wbs_ref",
    "boq_ref",
    "need_date",
];

pub(crate) const fn refused() -> Stop {
    Stop::Forward("Python translates this refusal")
}

pub(crate) fn routes(m: Module) -> Module {
    let edit = Access::Project { permission: Some("delivery_model.edit"), rule: Rule::Shared };
    let catalogues = Access::NoProject { permission: Some(READ), reason: "a catalogue belongs to its author" };
    m.get("list_catalogues", "/api/v1/delivery-model/catalogues", catalogues, State::On, list_catalogues)
        .write_body(
            "create_package",
            Method::POST,
            "/api/v1/delivery-model/projects/{project_id}/packages",
            edit,
            State::On,
            create_package,
        )
        .write_body(
            "update_package",
            Method::PATCH,
            "/api/v1/delivery-model/projects/{project_id}/packages/{package_id}",
            edit,
            State::On,
            update_package,
        )
        .write(
            "delete_package",
            Method::DELETE,
            "/api/v1/delivery-model/projects/{project_id}/packages/{package_id}",
            edit,
            State::On,
            delete_package,
        )
        .write_body(
            "set_package_status",
            Method::POST,
            "/api/v1/delivery-model/projects/{project_id}/packages/{package_id}/status",
            edit,
            State::On,
            set_status,
        )
        .write_body(
            "link_package",
            Method::PUT,
            "/api/v1/delivery-model/projects/{project_id}/packages/{package_id}/link",
            edit,
            State::On,
            link_package,
        )
        .write(
            "unlink_package",
            Method::DELETE,
            "/api/v1/delivery-model/projects/{project_id}/packages/{package_id}/link",
            edit,
            State::On,
            unlink_package,
        )
        .write(
            "delete_option",
            Method::DELETE,
            "/api/v1/delivery-model/projects/{project_id}/options/{option_id}",
            edit,
            State::On,
            delete_option,
        )
        .write(
            "delete_ofi",
            Method::DELETE,
            "/api/v1/delivery-model/projects/{project_id}/ofi/{ofi_id}",
            edit,
            State::On,
            delete_ofi,
        )
        .write(
            "delete_contract_item",
            Method::DELETE,
            "/api/v1/delivery-model/projects/{project_id}/contract-items/{item_id}",
            edit,
            State::On,
            delete_contract_item,
        )
}

async fn list_catalogues(ctx: Ctx, user: Principal) -> Outcome {
    catalogues::page(&catalogues::available(&ctx, &user, "delivery_forms", None).await?)
}

/// `_require_editor`: a manager edits; for anyone else the area that hosts the plan decides.
pub(crate) fn editing(ctx: &Ctx, user: &Principal) -> Result<(), Stop> {
    if ctx.holds(user, "delivery_model.manage")? {
        Ok(())
    } else {
        Err(Stop::Forward("Python asks whose area the plan is in"))
    }
}

/// `require_model(lock=True)`: the row every writer of the plan takes. Returns its state.
pub(crate) async fn model(ctx: &Ctx, change: &mut Change) -> Result<String, Stop> {
    let status: Option<String> =
        sqlx::query_scalar("SELECT status FROM oe_delivery_model_model WHERE project_id = $1 FOR UPDATE")
            .bind(ctx.project()?)
            .fetch_optional(change.db())
            .await?;
    status.ok_or_else(refused)
}

/// The party has to be one the pinned catalogue knows.
async fn known_party(ctx: &Ctx, party: &str) -> Result<(), Stop> {
    let pin = catalogues::pin(ctx, "oe_delivery_model_model").await?.ok_or_else(refused)?;
    let body = catalogues::pinned(ctx, "delivery_forms", &pin, NAMED)?;
    let parties = body.get("parties").and_then(Value::as_array);
    let known = parties.is_some_and(|all| all.iter().any(|p| p.get("code").and_then(Value::as_str) == Some(party)));
    if known { Ok(()) } else { Err(refused()) }
}

/// The parent is a package of this project, and following the parents does not come back.
async fn parent(ctx: &Ctx, change: &mut Change, parent: &str, own: Option<&str>) -> Result<(), Stop> {
    let all: Vec<(String, Option<String>)> =
        sqlx::query_as("SELECT id, parent_id FROM oe_delivery_model_package WHERE project_id = $1")
            .bind(ctx.project()?)
            .fetch_all(change.db())
            .await?;
    let above = |id: &str| all.iter().find(|(found, _)| found == id).map(|(_, above)| above.as_deref());
    if own == Some(parent) || above(parent).is_none() {
        return Err(refused());
    }
    let mut current = Some(parent);
    for _ in 0..=all.len() {
        let Some(id) = current else { return Ok(()) };
        if own == Some(id) {
            return Err(refused());
        }
        current = above(id).flatten();
    }
    Ok(())
}

/// What a patch compares with, read under a lock.
#[derive(FromRow)]
struct Old {
    title: String,
    kind: String,
    designs: bool,
    builds: bool,
    supplies: bool,
    manages: bool,
    party: String,
    contracting_party: String,
    price_basis: Option<String>,
    standard_form: String,
    parent_id: Option<String>,
    scope: String,
    wbs_ref: String,
    boq_ref: String,
    need_date: Option<String>,
    sort_order: i32,
    status: String,
    link_kind: Option<String>,
    link_id: Option<String>,
}

async fn held(ctx: &Ctx, change: &mut Change, id: &str) -> Result<Old, Stop> {
    let old: Option<Old> = sqlx::query_as(
        "SELECT title, kind, designs, builds, supplies, manages, party, contracting_party, price_basis, \
                standard_form, parent_id, scope, wbs_ref, boq_ref, need_date, sort_order, status, link_kind, link_id \
           FROM oe_delivery_model_package WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(id)
    .bind(ctx.project()?)
    .fetch_optional(change.db())
    .await?;
    old.ok_or_else(refused)
}

/// `_package_out`: the package as the list shows it.
async fn view(ctx: &Ctx, change: &mut Change, id: &str) -> Result<Reply, Stop> {
    let found: Vec<Package> = rows(change.db(), ctx.project()?, Some(id)).await?;
    Reply::json(&found.first().ok_or_else(refused)?.planned())
}

pub(crate) fn activity(entity_type: &'static str, id: &str, action: &'static str, metadata: Value) -> History {
    let metadata = match metadata {
        Value::Object(fields) => fields,
        _ => Map::new(),
    };
    History::Rows(vec![Activity { entity_type, entity_id: id.to_owned(), action, module: Some(MODULE), metadata }])
}

/// The event of a change of a package: the project and the package, and `kind` for a link.
fn told(ctx: &Ctx, name: &'static str, id: &str, kind: Option<&str>) -> Result<Events, Stop> {
    let mut data = json!({"project_id": ctx.project()?, "package_id": id});
    if let Some(kind) = kind {
        data["kind"] = Value::from(kind);
    }
    let object = format!("delivery_package:{id}");
    Ok(Events::Send(vec![Event { name, source_module: MODULE, object, data }]))
}

pub(crate) fn quiet() -> Events {
    Events::Silent("Python publishes no event for this change")
}

pub(crate) fn word(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| body::stripped(0, usize::MAX)(value).filter(|text| allowed.contains(&text.as_str()))
}

/// `^[A-Za-z0-9][A-Za-z0-9_.\-]*$`.
pub(crate) fn package_code(value: &Value) -> Option<String> {
    body::stripped(1, 64)(value).filter(|code| {
        code.starts_with(|c: char| c.is_ascii_alphanumeric())
            && code.chars().all(|c| c.is_ascii_alphanumeric() || "_.-".contains(c))
    })
}

/// `^\d{4}-\d{2}-\d{2}$`.
pub(crate) fn dashed(value: &Value) -> Option<String> {
    body::stripped(10, 10)(value).filter(|day| {
        day.bytes().enumerate().all(|(i, b)| if i == 4 || i == 7 { b == b'-' } else { b.is_ascii_digit() })
    })
}

struct NewPackage {
    code: String,
    title: String,
    kind: String,
    designs: bool,
    builds: bool,
    supplies: bool,
    manages: bool,
    party: String,
    contracting_party: String,
    price_basis: Option<String>,
    standard_form: String,
    parent_id: Option<String>,
    scope: String,
    wbs_ref: String,
    boq_ref: String,
    need_date: Option<String>,
}

impl Input for NewPackage {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut known = FIELDS.to_vec();
        known.push("code");
        fields.only_known(&known)?;
        let text = |name: &str, most| fields.get(name, body::stripped(0, most))?.or(String::new());
        let flag = |name: &str| fields.get(name, body::flag)?.or(false);
        Ok(Self {
            code: fields.get("code", package_code)?.required()?,
            title: fields.get("title", body::stripped(1, 500))?.required()?,
            kind: fields.get("kind", word(KINDS))?.required()?,
            designs: flag("designs")?,
            builds: flag("builds")?,
            supplies: flag("supplies")?,
            manages: flag("manages")?,
            party: fields.get("party", body::stripped(0, 40))?.or("contractor".to_owned())?,
            contracting_party: fields.get("contracting_party", word(CONTRACTING))?.or("owner".to_owned())?,
            price_basis: fields.get("price_basis", word(PRICE_BASES))?.optional(),
            standard_form: text("standard_form", 120)?,
            parent_id: fields.get("parent_id", body::id)?.optional(),
            scope: text("scope", 10_000)?,
            wbs_ref: text("wbs_ref", 120)?,
            boq_ref: text("boq_ref", 120)?,
            need_date: fields.get("need_date", dashed)?.optional(),
        })
    }
}

async fn create_package(ctx: Ctx, user: Principal, new: NewPackage, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    model(&ctx, &mut change).await?;
    known_party(&ctx, &new.party).await?;
    let project = ctx.project()?;
    let taken: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT FROM oe_delivery_model_package WHERE project_id = $1 AND code = $2)")
            .bind(project)
            .bind(&new.code)
            .fetch_one(change.db())
            .await?;
    if taken {
        return Err(refused());
    }
    if let Some(above) = &new.parent_id {
        parent(&ctx, &mut change, above, None).await?;
    }
    let id = new_id();
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_delivery_model_package (id, created_at, updated_at, project_id, code, title, kind, designs, \
         builds, supplies, manages, party, contracting_party, price_basis, standard_form, parent_id, scope, wbs_ref, \
         boq_ref, need_date, status, sort_order) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, \
         $14, $15, $16, $17, $18, $19, 'planned', 0)",
    )
    .bind(&id)
    .bind(&now)
    .bind(project)
    .bind(&new.code)
    .bind(new.title)
    .bind(new.kind)
    .bind(new.designs)
    .bind(new.builds)
    .bind(new.supplies)
    .bind(new.manages)
    .bind(new.party)
    .bind(new.contracting_party)
    .bind(new.price_basis)
    .bind(new.standard_form)
    .bind(new.parent_id)
    .bind(new.scope)
    .bind(new.wbs_ref)
    .bind(new.boq_ref)
    .bind(new.need_date)
    .execute(change.db())
    .await?;
    let reply = view(&ctx, &mut change, &id).await?.created();
    let history = activity("delivery_package", &id, "package_created", json!({"code": new.code}));
    let events = told(&ctx, "delivery_model.package.created", &id, None)?;
    Ok(change.done(reply, history, events))
}

/// Every field as sent: absent, `null` or a value.
struct Patch {
    texts: [(&'static str, Option<String>); 8],
    flags: [(&'static str, Option<bool>); 4],
    price_basis: Option<Option<String>>,
    parent_id: Option<Option<String>>,
    need_date: Option<Option<String>>,
    sort_order: Option<i32>,
}

/// A column that takes no `null`.
pub(crate) fn given<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field.sent() {
        None => Ok(None),
        Some(value) => value.map(Some).ok_or_else(refused),
    }
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut known = FIELDS.to_vec();
        known.push("sort_order");
        fields.only_known(&known)?;
        let text = |name: &'static str, least, most| {
            Ok::<_, Stop>((name, given(fields.get(name, body::stripped(least, most))?)?))
        };
        let flag = |name: &'static str| Ok::<_, Stop>((name, given(fields.get(name, body::flag)?)?));
        Ok(Self {
            texts: [
                text("title", 1, 500)?,
                ("kind", given(fields.get("kind", word(KINDS))?)?),
                text("party", 0, 40)?,
                ("contracting_party", given(fields.get("contracting_party", word(CONTRACTING))?)?),
                text("standard_form", 0, 120)?,
                text("scope", 0, 10_000)?,
                text("wbs_ref", 0, 120)?,
                text("boq_ref", 0, 120)?,
            ],
            flags: [flag("designs")?, flag("builds")?, flag("supplies")?, flag("manages")?],
            price_basis: fields.get("price_basis", word(PRICE_BASES))?.sent(),
            parent_id: fields.get("parent_id", body::id)?.sent(),
            need_date: fields.get("need_date", dashed)?.sent(),
            sort_order: given(fields.get("sort_order", body::whole(i32::MIN.into(), i32::MAX.into()))?)?
                .map(|number| i32::try_from(number).map_err(|_| refused()))
                .transpose()?,
        })
    }
}

async fn update_package(ctx: Ctx, user: Principal, patch: Patch, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    model(&ctx, &mut change).await?;
    let id = ctx.id("package_id")?;
    let old = held(&ctx, &mut change, id).await?;
    if let Some((_, Some(party))) = patch.texts.iter().find(|(name, _)| *name == "party") {
        known_party(&ctx, party).await?;
    }
    if let Some(Some(above)) = &patch.parent_id {
        parent(&ctx, &mut change, above, Some(id)).await?;
    }
    let mut update = Update::new("oe_delivery_model_package");
    let texts = [
        &old.title,
        &old.kind,
        &old.party,
        &old.contracting_party,
        &old.standard_form,
        &old.scope,
        &old.wbs_ref,
        &old.boq_ref,
    ];
    for ((column, new), old) in patch.texts.into_iter().zip(texts) {
        if let Some(new) = new {
            update.set(column, old, new);
        }
    }
    for ((column, new), old) in patch.flags.into_iter().zip([old.designs, old.builds, old.supplies, old.manages]) {
        if let Some(new) = new {
            update.set(column, &old, new);
        }
    }
    if let Some(new) = patch.price_basis {
        update.set("price_basis", &old.price_basis, new);
    }
    if let Some(new) = patch.parent_id {
        update.set("parent_id", &old.parent_id, new);
    }
    if let Some(new) = patch.need_date {
        update.set("need_date", &old.need_date, new);
    }
    if let Some(new) = patch.sort_order {
        update.set("sort_order", &old.sort_order, new);
    }
    update.run(id, change.db()).await?;
    let reply = view(&ctx, &mut change, id).await?;
    let history = activity("delivery_package", id, "package_updated", Value::Null);
    let events = told(&ctx, "delivery_model.package.updated", id, None)?;
    Ok(change.done(reply, history, events))
}

async fn delete_package(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    let id = ctx.id("package_id")?;
    let old = held(&ctx, &mut change, id).await?;
    let children: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT FROM oe_delivery_model_package WHERE project_id = $1 AND parent_id = $2)",
    )
    .bind(ctx.project()?)
    .bind(id)
    .fetch_one(change.db())
    .await?;
    if old.link_kind.is_some_and(|kind| !kind.is_empty()) || children {
        return Err(refused());
    }
    sqlx::query("DELETE FROM oe_delivery_model_package WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = activity("delivery_package", id, "package_deleted", Value::Null);
    Ok(change.done(Reply::empty(), history, quiet()))
}

struct Status(String);

impl Input for Status {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["status"])?;
        Ok(Self(fields.get("status", word(&["planned", "closed", "cancelled"]))?.required()?))
    }
}

async fn set_status(ctx: Ctx, user: Principal, Status(to): Status, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    model(&ctx, &mut change).await?;
    let id = ctx.id("package_id")?;
    let from = held(&ctx, &mut change, id).await?.status;
    let description = match (from.as_str(), to.as_str()) {
        ("planned", "closed") => "closed out",
        ("planned", "cancelled") => "cancelled",
        ("closed", "planned") => "reopened",
        ("cancelled", "planned") => "reinstated",
        _ => return Err(refused()),
    };
    let mut update = Update::new("oe_delivery_model_package");
    update.set("status", &from, to.clone());
    update.run(id, change.db()).await?;
    let reply = view(&ctx, &mut change, id).await?;
    let mut metadata = Map::new();
    metadata.insert("transition_description".to_owned(), Value::from(description));
    metadata.insert("project_id".to_owned(), Value::from(ctx.project()?));
    let row = Activity {
        entity_type: "delivery_package",
        entity_id: id.to_owned(),
        action: "status_changed",
        module: None,
        metadata,
    };
    Ok(change.done(reply, History::Moved { row, from, to }, quiet()))
}

struct Linked {
    kind: &'static str,
    table: &'static str,
    shown: &'static str,
    id: String,
}

impl Input for Linked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["link_kind", "link_id"])?;
        let sent = fields.get("link_kind", body::stripped(0, usize::MAX))?.required()?;
        let (kind, table, shown) = LINKS.iter().find(|(kind, ..)| *kind == sent).copied().ok_or_else(refused)?;
        Ok(Self { kind, table, shown, id: fields.get("link_id", body::id)?.required()? })
    }
}

async fn link_package(ctx: Ctx, user: Principal, link: Linked, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    model(&ctx, &mut change).await?;
    let id = ctx.id("package_id")?;
    let old = held(&ctx, &mut change, id).await?;
    let mut sql = sqlx::QueryBuilder::<sqlx::Postgres>::new("SELECT EXISTS (SELECT FROM ");
    sql.push(link.table).push(" WHERE id = ").push_bind(&link.id);
    sql.push(" AND project_id = ").push_bind(ctx.project()?).push(link.shown).push(")");
    let there: bool = sql.build_query_scalar().fetch_one(change.db()).await?;
    if !there {
        return Err(refused());
    }
    let mut update = Update::new("oe_delivery_model_package");
    update.set("link_kind", &old.link_kind, Some(link.kind.to_owned()));
    update.set("link_id", &old.link_id, Some(link.id.clone()));
    update.run(id, change.db()).await?;
    let reply = view(&ctx, &mut change, id).await?;
    let history = activity("delivery_package", id, "package_linked", json!({"kind": link.kind, "id": link.id}));
    let events = told(&ctx, "delivery_model.package.linked", id, Some(link.kind))?;
    Ok(change.done(reply, history, events))
}

async fn unlink_package(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    model(&ctx, &mut change).await?;
    let id = ctx.id("package_id")?;
    let old = held(&ctx, &mut change, id).await?;
    let mut update = Update::new("oe_delivery_model_package");
    update.set("link_kind", &old.link_kind, None::<String>);
    update.set("link_id", &old.link_id, None::<String>);
    update.run(id, change.db()).await?;
    let reply = view(&ctx, &mut change, id).await?;
    let history = activity("delivery_package", id, "package_unlinked", Value::Null);
    Ok(change.done(reply, history, quiet()))
}

async fn delete_option(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    let status = model(&ctx, &mut change).await?;
    if !EDITABLE.contains(&status.as_str()) {
        return Err(refused());
    }
    let id = ctx.id("option_id")?;
    let gone = sqlx::query("DELETE FROM oe_delivery_model_option WHERE id = $1 AND project_id = $2")
        .bind(id)
        .bind(ctx.project()?)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(refused());
    }
    let history = activity("delivery_option", id, "option_deleted", Value::Null);
    Ok(change.done(Reply::empty(), history, quiet()))
}

async fn delete_ofi(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    let id = ctx.id("ofi_id")?;
    // An item a plant item holds is let go by the register, which Python asks.
    let gone =
        sqlx::query("DELETE FROM oe_delivery_model_ofi WHERE id = $1 AND project_id = $2 AND plant_item_id IS NULL")
            .bind(id)
            .bind(ctx.project()?)
            .execute(change.db())
            .await?;
    if gone.rows_affected() == 0 {
        return Err(refused());
    }
    let history = activity("delivery_ofi", id, "ofi_deleted", Value::Null);
    Ok(change.done(Reply::empty(), history, quiet()))
}

async fn delete_contract_item(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    let id = ctx.id("item_id")?;
    let gone = sqlx::query(
        "DELETE FROM oe_delivery_model_contract_item WHERE id = $1 AND project_id = $2 AND status <> 'signed'",
    )
    .bind(id)
    .bind(ctx.project()?)
    .execute(change.db())
    .await?;
    if gone.rows_affected() == 0 {
        return Err(refused());
    }
    let history = activity("delivery_contract_item", id, "contract_item_deleted", Value::Null);
    Ok(change.done(Reply::empty(), history, quiet()))
}
