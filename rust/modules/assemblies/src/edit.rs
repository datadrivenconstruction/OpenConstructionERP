//! Creating, changing, copying and deleting an assembly and its components, with the rate that
//! follows from them. Parameters, formulas and the tax of components stay with Python, and so does
//! what it refuses.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Event, Events, Field, Fields, History, Input, Module, Principal, Reply, State, Stop, Update,
    Written,
    body::{amount, flag, id, list, one_of, record, stripped, text, whole},
    json::dumps,
    new_id,
    num::{Num, Plain, float_of, sure},
    stored::{alike, failed, plain},
    text::py_strip,
};
use serde_json::{Map, Value, json};

use crate::{
    COMPONENTS, ComponentRow, ONE, Row, number, owner,
    rules::{Judged, Line, RULES},
};

const REFUSED: Stop = Stop::Forward("Python words this refusal");
const ONE_PATH: &str = "/api/v1/assemblies/{assembly_id}";
const PART_PATH: &str = "/api/v1/assemblies/{assembly_id}/components/{component_id}";
/// The largest number a schema of the module takes.
const MOST: f64 = 1e12;

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler lets the owner of the assembly and an admin change it",
    };
    let update = of("assemblies.update");
    module
        .write_body(
            "create_assembly",
            Method::POST,
            "/api/v1/assemblies/",
            Access::Permission("assemblies.create"),
            State::On,
            create_assembly,
        )
        .write_body("update_assembly", Method::PATCH, ONE_PATH, update, State::On, update_assembly)
        .write("delete_assembly", Method::DELETE, ONE_PATH, of("assemblies.delete"), State::On, delete_assembly)
        .write_body(
            "add_component",
            Method::POST,
            "/api/v1/assemblies/{assembly_id}/components/",
            update,
            State::On,
            add_component,
        )
        .write_body("update_component", Method::PATCH, PART_PATH, update, State::On, update_component)
        .write("delete_component", Method::DELETE, PART_PATH, update, State::On, delete_component)
        .write_body(
            "clone_assembly",
            Method::POST,
            "/api/v1/assemblies/{assembly_id}/clone/",
            of("assemblies.create"),
            State::On,
            clone_assembly,
        )
        .write_body(
            "update_tags",
            Method::PATCH,
            "/api/v1/assemblies/{assembly_id}/tags/",
            update,
            State::On,
            update_tags,
        )
}

const NO_HISTORY: History = History::Silent("Python keeps no history of an assembly");

fn event(name: &'static str, assembly: &str, data: Value) -> Events {
    Events::Send(vec![Event { name, source_module: "oe_assemblies", object: format!("assembly:{assembly}"), data }])
}

/// What was sent for a column that takes no null.
fn some<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    field.sent().map(|value| value.ok_or(Stop::Forward("a null where the column takes none"))).transpose()
}

/// `float` with `ge=0` and `le=1e12`
fn factor(value: &Value) -> Option<f64> {
    value.as_f64().filter(|number| (0.0..=MOST).contains(number) && plain(*number))
}

/// `str(value)` of a float.
fn written(value: f64) -> String {
    format!("{value:?}")
}

/// `FiniteDecimal` with `ge=0` and `le=1e12`
fn money(value: &Value) -> Option<Num> {
    let bounded = |amount: &Num| !amount.is_negative() && amount.float().is_ok_and(|value| value < MOST);
    amount(value).filter(bounded)
}

/// The tags as they are stored: small letters, each once, none blank.
fn cleaned(tags: Vec<String>) -> Vec<String> {
    let mut clean: Vec<String> = Vec::new();
    for tag in tags {
        let tag = py_strip(&tag).to_lowercase();
        if !tag.is_empty() && !clean.contains(&tag) {
            clean.push(tag);
        }
    }
    clean
}

/// `_sanitise_regional_factors`: what is no usable factor is dropped.
fn regions(value: &Value) -> Option<Map<String, Value>> {
    let mut kept = Map::new();
    for (region, value) in value.as_object().into_iter().flatten() {
        let region = py_strip(region);
        let factor = match value {
            Value::Number(number) => number.as_f64(),
            Value::String(text) => float_of(text).ok()?,
            _ => None,
        };
        let Some(factor) = factor.filter(|factor| !region.is_empty() && (0.0..=MOST).contains(factor)) else {
            continue;
        };
        if !plain(factor) {
            return None;
        }
        kept.insert(region.to_owned(), factor.into());
    }
    Some(kept)
}

/// Parameters have checks of their own in Python; only their absence is known here.
fn none_of_them(value: &Value) -> Option<()> {
    value.as_array().filter(|list| list.is_empty()).map(drop)
}

struct Patch {
    code: Option<String>,
    name: Option<String>,
    description: Option<String>,
    unit: Option<String>,
    category: Option<String>,
    classification: Option<Map<String, Value>>,
    currency: Option<String>,
    bid_factor: Option<f64>,
    regional_factors: Option<Map<String, Value>>,
    parameters: Option<()>,
    is_template: Option<bool>,
    project_id: Option<Option<String>>,
    is_active: Option<bool>,
    metadata: Option<Option<Map<String, Value>>>,
    tags: Option<Option<Vec<String>>>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The column of the bid factor holds ten characters.
        let bid = |value: &Value| factor(value).filter(|number| written(*number).len() <= 10);
        Ok(Self {
            code: some(fields.get("code", stripped(1, 100))?)?,
            name: some(fields.get("name", stripped(1, 255))?)?,
            description: some(fields.get("description", stripped(0, usize::MAX))?)?,
            unit: some(fields.get("unit", stripped(1, 20))?)?,
            category: some(fields.get("category", stripped(0, 100))?)?,
            classification: some(fields.get("classification", record)?)?,
            currency: some(fields.get("currency", stripped(0, 10))?)?,
            bid_factor: some(fields.get("bid_factor", bid)?)?,
            regional_factors: some(fields.get("regional_factors", regions)?)?,
            parameters: some(fields.get("parameters", none_of_them)?)?,
            is_template: some(fields.get("is_template", flag)?)?,
            project_id: fields.get("project_id", id)?.sent(),
            is_active: some(fields.get("is_active", flag)?)?,
            metadata: fields.get("metadata", record)?.sent(),
            tags: fields.get("tags", list(0, 100, stripped(0, usize::MAX)))?.sent(),
        })
    }
}

struct New {
    code: String,
    name: String,
    unit: String,
    rest: Patch,
}

impl Input for New {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const LEFT_OUT: Stop = Stop::Forward("a field Python asks for");
        let mut rest = Patch::read(ctx, fields)?;
        if matches!(rest.metadata, Some(None)) {
            return Err(Stop::Forward("a null Python refuses"));
        }
        Ok(Self {
            code: rest.code.take().ok_or(LEFT_OUT)?,
            name: rest.name.take().ok_or(LEFT_OUT)?,
            unit: rest.unit.take().ok_or(LEFT_OUT)?,
            rest,
        })
    }
}

async fn read(change: &mut Change, assembly: &str) -> Result<Row, Stop> {
    sqlx::query_as(ONE).bind(assembly).fetch_optional(change.db()).await.map_err(failed)?.ok_or(REFUSED)
}

/// The assembly, locked, when the user may change it.
async fn opened(user: &Principal, change: &mut Change, assembly: &str) -> Result<Row, Stop> {
    sqlx::query("SELECT id FROM oe_assemblies_assembly WHERE id = $1 FOR UPDATE")
        .bind(assembly)
        .execute(change.db())
        .await?;
    let row = read(change, assembly).await?;
    let own = owner(user).is_none_or(|me| row.owner_id.as_ref().is_some_and(|id| id.0 == me));
    if own { Ok(row) } else { Err(REFUSED) }
}

async fn components(change: &mut Change, assembly: &str) -> Result<Vec<ComponentRow>, Stop> {
    sqlx::query_as(COMPONENTS).bind(assembly).fetch_all(change.db()).await.map_err(failed)
}

/// The code belongs to one assembly only.
async fn is_free(change: &mut Change, code: &str) -> Result<(), Stop> {
    let taken: bool = sqlx::query_scalar("SELECT EXISTS (SELECT FROM oe_assemblies_assembly WHERE code = $1)")
        .bind(code)
        .fetch_one(change.db())
        .await?;
    if taken { Err(REFUSED) } else { Ok(()) }
}

/// A project may price the tax of components, which Python does.
async fn without_tax(change: &mut Change, row: &Row) -> Result<(), Stop> {
    let Some(project) = &row.project_id else { return Ok(()) };
    let taxed: Option<Option<bool>> =
        sqlx::query_scalar("SELECT component_tax_enabled FROM oe_projects_project WHERE id = $1")
            .bind(&project.0)
            .fetch_optional(change.db())
            .await?;
    if taxed.flatten() == Some(true) { Err(Stop::Forward("a project with the tax of components")) } else { Ok(()) }
}

/// The answer to a change, with the components counted.
async fn answer(change: &mut Change, assembly: &str) -> Result<Reply, Stop> {
    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_assemblies_component WHERE assembly_id = $1")
        .bind(assembly)
        .fetch_one(change.db())
        .await?;
    Reply::json(&read(change, assembly).await?.answer(count, 0)?)
}

/// `_compute_assembly_total`; what is no number counts as nothing.
fn rate<'a>(totals: impl Iterator<Item = &'a String>, bid_factor: &str) -> Result<String, Stop> {
    let mut sum = Num::ZERO;
    for total in totals {
        if let Some(total) = Num::read(total)? {
            sum = sum.plus(total)?;
        }
    }
    Ok(match Num::read(bid_factor)? {
        Some(factor) => sum.times(factor)?.to_string(),
        None => "0".to_owned(),
    })
}

/// Work out the rate again and return the components it comes from.
async fn recalculate(change: &mut Change, assembly: &str, bid_factor: &str) -> Result<Vec<ComponentRow>, Stop> {
    let rows = components(change, assembly).await?;
    let mut update = Update::new("oe_assemblies_assembly");
    update.put("total_rate", rate(rows.iter().map(|row| &row.total), bid_factor)?, "");
    update.run(assembly, change.db()).await?;
    Ok(rows)
}

fn judged(row: &Row, rows: &[ComponentRow]) -> Judged {
    let line = |component: &ComponentRow| Line {
        id: component.id.0.clone(),
        cost_item: component.cost_item_id.as_ref().map(|id| id.0.clone()),
        description: component.description.clone(),
        factor: component.factor.clone(),
        unit_cost: component.unit_cost.clone(),
    };
    Judged {
        id: row.id.0.clone(),
        code: row.code.clone(),
        currency: row.currency.clone(),
        total_rate: row.total_rate.clone(),
        bid_factor: row.bid_factor.clone(),
        applied: false,
        lines: rows.iter().map(line).collect(),
    }
}

/// Refuse what the change breaks. Python only logs the warnings.
fn enforce(ctx: &Ctx, new: &Judged, stored: &Judged) -> Result<(), Stop> {
    match RULES.gate(ctx, new, Some(stored)) {
        Ok(_) => Ok(()),
        Err(Stop::Refuse(_)) => Err(Stop::Forward("a broken rule, which Python says")),
        Err(other) => Err(other),
    }
}

async fn create_assembly(_: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let New { code, name, unit, rest } = new;
    if rest.project_id.flatten().is_some() {
        return Err(Stop::Forward("an assembly of a project, which Python looks up"));
    }
    is_free(&mut change, &code).await?;
    let assembly = new_id();
    sqlx::query(
        "INSERT INTO oe_assemblies_assembly (id, created_at, updated_at, code, name, description, unit, category, \
         classification, total_rate, currency, bid_factor, regional_factors, parameters, is_template, project_id, \
         owner_id, is_active, metadata) SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::json, '0', $8, $9, \
         $10::text::json, '[]', $11, NULL, $12, true, $13::text::json FROM clock_timestamp() t",
    )
    .bind(&assembly)
    .bind(&code)
    .bind(name)
    .bind(rest.description.unwrap_or_default())
    .bind(unit)
    .bind(rest.category.unwrap_or_default())
    .bind(dumps(&Value::Object(rest.classification.unwrap_or_default())))
    .bind(rest.currency.unwrap_or_else(|| "EUR".to_owned()))
    .bind(written(rest.bid_factor.unwrap_or(1.0)))
    .bind(dumps(&Value::Object(rest.regional_factors.unwrap_or_default())))
    .bind(rest.is_template.unwrap_or(true))
    .bind(&user.id)
    .bind(dumps(&Value::Object(rest.metadata.flatten().unwrap_or_default())))
    .execute(change.db())
    .await?;
    let reply = answer(&mut change, &assembly).await?.created();
    let sent = event("assemblies.assembly.created", &assembly, json!({"assembly_id": assembly, "code": code}));
    Ok(change.done(reply, NO_HISTORY, sent))
}

/// The metadata after a change: a null takes a key away, tags replace those that are kept there.
fn noted(mut metadata: Map<String, Value>, sent: Map<String, Value>, tags: Option<Vec<String>>) -> Map<String, Value> {
    for (key, value) in sent {
        if value.is_null() {
            metadata.shift_remove(&key);
        } else {
            metadata.insert(key, value);
        }
    }
    if let Some(tags) = tags {
        metadata.insert("tags".to_owned(), json!(cleaned(tags)));
    }
    metadata
}

/// Only the owner of a project puts an assembly under it.
async fn owns(user: &Principal, change: &mut Change, project: &str) -> Result<(), Stop> {
    let owned: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT FROM oe_projects_project WHERE id = $1 AND owner_id = $2)")
            .bind(project)
            .bind(&user.id)
            .fetch_one(change.db())
            .await?;
    if owned { Ok(()) } else { Err(REFUSED) }
}

async fn update_assembly(ctx: Ctx, user: Principal, new: Patch, mut change: Change) -> Result<Written, Stop> {
    let assembly = ctx.id("assembly_id")?;
    let old = opened(&user, &mut change, assembly).await?;
    let bid_factor = new.bid_factor.map(written);
    if let Some(bid_factor) = &bid_factor {
        without_tax(&mut change, &old).await?;
        let stored = judged(&old, &components(&mut change, assembly).await?);
        enforce(&ctx, &Judged { bid_factor: bid_factor.clone(), ..stored.clone() }, &stored)?;
    }
    if let Some(Some(project)) = &new.project_id
        && user.role != "admin"
        && old.project_id.as_ref().is_none_or(|old| old.0 != *project)
    {
        owns(&user, &mut change, project).await?;
    }
    if let Some(code) = new.code.as_ref().filter(|code| **code != old.code) {
        is_free(&mut change, code).await?;
    }
    if new.bid_factor.is_some() && new.project_id.is_some() {
        return Err(Stop::Forward("a new rate under another project, whose tax Python looks up"));
    }

    let mut update = Update::new("oe_assemblies_assembly");
    // The event names the fields in this order.
    let mut fields: Vec<&str> = Vec::new();
    macro_rules! put {
        ($name:literal, $value:expr, $cast:literal) => {
            if let Some(value) = $value {
                update.put($name, value, $cast);
                fields.push($name);
            }
        };
    }
    let object = |fields: Map<String, Value>| dumps(&Value::Object(fields));
    let mut written: Vec<Value> =
        [&new.classification, &new.regional_factors].into_iter().flatten().cloned().map(Value::Object).collect();
    put!("code", new.code, "");
    put!("name", new.name, "");
    put!("description", new.description, "");
    put!("unit", new.unit, "");
    put!("category", new.category, "");
    put!("classification", new.classification.map(object), "::text::json");
    put!("currency", new.currency, "");
    put!("bid_factor", bid_factor.clone(), "");
    put!("regional_factors", new.regional_factors.map(object), "::text::json");
    put!("parameters", new.parameters.map(|()| "[]"), "::text::json");
    put!("is_template", new.is_template, "");
    put!("project_id", new.project_id, "");
    put!("is_active", new.is_active, "");
    if new.metadata.is_some() || new.tags.is_some() {
        let metadata = noted(old.metadata.0, new.metadata.flatten().unwrap_or_default(), new.tags.flatten());
        written.push(Value::Object(metadata.clone()));
        update.put("metadata", object(metadata), "::text::json");
        fields.push("metadata_");
    }
    if fields.is_empty() {
        let reply = answer(&mut change, assembly).await?;
        return Ok(change.done(reply, NO_HISTORY, Events::Silent("nothing was sent")));
    }
    update.run(assembly, change.db()).await?;
    if let Some(bid_factor) = bid_factor {
        recalculate(&mut change, assembly, &bid_factor).await?;
    }
    let mut reply = answer(&mut change, assembly).await?;
    for value in &written {
        reply = reply.ordered_as(value)?;
    }
    let sent = event("assemblies.assembly.updated", assembly, json!({"assembly_id": assembly, "fields": fields}));
    Ok(change.done(reply, NO_HISTORY, sent))
}

async fn delete_assembly(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let assembly = ctx.id("assembly_id")?;
    let old = opened(&user, &mut change, assembly).await?;
    sqlx::query("DELETE FROM oe_assemblies_assembly WHERE id = $1").bind(assembly).execute(change.db()).await?;
    let sent = event("assemblies.assembly.deleted", assembly, json!({"assembly_id": assembly, "code": old.code}));
    Ok(change.done(Reply::nothing(), NO_HISTORY, sent))
}

struct Tags(Vec<String>);

impl Input for Tags {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("tags", list(0, 20, text(0, usize::MAX)))?.or(Vec::new())?))
    }
}

async fn update_tags(ctx: Ctx, user: Principal, new: Tags, mut change: Change) -> Result<Written, Stop> {
    let assembly = ctx.id("assembly_id")?;
    let old = opened(&user, &mut change, assembly).await?;
    let tags = cleaned(new.0);
    let mut metadata = old.metadata.0;
    metadata.insert("tags".to_owned(), json!(tags));
    let mut update = Update::new("oe_assemblies_assembly");
    let metadata = Value::Object(metadata);
    update.put("metadata", dumps(&metadata), "::text::json");
    update.run(assembly, change.db()).await?;
    let reply = answer(&mut change, assembly).await?.ordered_as(&metadata)?;
    let sent = event("assemblies.assembly.tags_updated", assembly, json!({"assembly_id": assembly, "tags": tags}));
    Ok(change.done(reply, NO_HISTORY, sent))
}

struct Copied {
    code: Option<String>,
    project: Option<String>,
}

impl Input for Copied {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("new_code", text(1, 100))?.optional(),
            project: fields.get("project_id", id)?.optional(),
        })
    }
}

async fn clone_assembly(ctx: Ctx, user: Principal, new: Copied, mut change: Change) -> Result<Written, Stop> {
    let assembly = ctx.id("assembly_id")?;
    let old = opened(&user, &mut change, assembly).await?;
    if new.project.is_some() {
        return Err(Stop::Forward("a copy for a project, which Python looks up"));
    }
    let code = new.code.unwrap_or_else(|| format!("{}-copy", old.code));
    if code.chars().count() > 100 {
        return Err(Stop::Forward("a code the column has no room for"));
    }
    is_free(&mut change, &code).await?;
    let copy = new_id();
    sqlx::query(
        "INSERT INTO oe_assemblies_assembly (id, created_at, updated_at, code, name, description, unit, category, \
         classification, total_rate, currency, bid_factor, regional_factors, parameters, is_template, project_id, \
         owner_id, is_active, metadata) SELECT $1, t, t, $2, name, description, unit, category, classification, \
         total_rate, currency, bid_factor, regional_factors, parameters, is_template, project_id, $3, true, metadata \
         FROM oe_assemblies_assembly, clock_timestamp() t WHERE id = $4",
    )
    .bind(&copy)
    .bind(&code)
    .bind(&user.id)
    .bind(assembly)
    .execute(change.db())
    .await?;
    let parts: Vec<String> = sqlx::query_scalar("SELECT id FROM oe_assemblies_component WHERE assembly_id = $1")
        .bind(assembly)
        .fetch_all(change.db())
        .await?;
    let copies: Vec<String> = parts.iter().map(|_| new_id()).collect();
    sqlx::query(
        "INSERT INTO oe_assemblies_component (id, created_at, updated_at, assembly_id, cost_item_id, \
         catalog_resource_id, description, resource_type, factor, quantity, quantity_formula, tax_code, tax_rate, \
         tax_status, price_includes_tax, input_tax_treatment, unit, unit_cost, total, sort_order, metadata) \
         SELECT u.copy, t, t, $1, c.cost_item_id, c.catalog_resource_id, c.description, c.resource_type, c.factor, \
         c.quantity, c.quantity_formula, c.tax_code, c.tax_rate, c.tax_status, c.price_includes_tax, \
         c.input_tax_treatment, c.unit, c.unit_cost, c.total, c.sort_order, \
         CASE WHEN json_typeof(c.metadata::json) = 'null' THEN '{}'::json ELSE c.metadata::json END \
         FROM unnest($2::text[], $3::text[]) u(part, copy) JOIN oe_assemblies_component c ON c.id = u.part, \
         clock_timestamp() t",
    )
    .bind(&copy)
    .bind(&parts)
    .bind(&copies)
    .execute(change.db())
    .await?;
    let reply = answer(&mut change, &copy).await?.created();
    let data = json!({"source_id": assembly, "clone_id": copy, "code": code});
    Ok(change.done(reply, NO_HISTORY, event("assemblies.assembly.cloned", &copy, data)))
}

/// The tax profile of a component, which counts only in a project that asks for it.
struct Tax {
    code: Option<Option<String>>,
    rate: Option<Option<String>>,
    status: Option<Option<String>>,
    included: Option<Option<bool>>,
    treatment: Option<Option<String>>,
}

/// A rate from 0 to 100, or nothing for a blank text.
fn percentage(value: &Value) -> Option<Option<String>> {
    let rate = match value {
        Value::String(text) if py_strip(text).is_empty() => return Some(None),
        Value::String(text) if !text.contains(['e', 'E']) => Num::read(text).ok()??,
        Value::Number(number) if !number.is_f64() => Num::read(&number.to_string()).ok()??,
        Value::Number(number) => Num::of_float(number.as_f64().filter(|number| plain(*number))?).ok()?,
        _ => return None,
    };
    let text = rate.to_string();
    let fits = !text.starts_with('-') && rate.float().is_ok_and(|rate| rate <= 100.0) && text.len() <= 20;
    fits.then_some(Some(text))
}

fn tax_code(value: &Value) -> Option<Option<String>> {
    stripped(0, 50)(value).map(|code| Some(code).filter(|code| !code.is_empty()))
}

impl Tax {
    fn read(fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("tax_code", tax_code)?.sent().map(Option::flatten),
            rate: fields.get("tax_rate", percentage)?.sent().map(Option::flatten),
            status: fields.get("tax_status", one_of(&["taxable", "exempt", "out_of_scope"]))?.sent(),
            included: fields.get("price_includes_tax", flag)?.sent(),
            treatment: fields.get("input_tax_treatment", one_of(&["recoverable", "cost_incorporated"]))?.sent(),
        })
    }
}

/// A number in the free fields of a component. What is none is as good as absent.
fn multiplier(metadata: &Map<String, Value>, key: &str) -> Result<Option<Num>, Stop> {
    let number = match metadata.get(key) {
        Some(Value::String(text)) => Num::read(text)?,
        Some(Value::Number(number)) if !number.is_f64() => Num::read(&number.to_string())?,
        Some(Value::Number(number)) => Some(Num::of_float(sure(number.as_f64().unwrap_or_default())?)?),
        _ => None,
    };
    let Some(number) = number.filter(|number| number.is_positive()) else { return Ok(None) };
    Ok((number.float()? <= MOST).then_some(number))
}

/// `_compute_typed_total`: the price of a component with waste, burden or fuel by its kind.
fn total(
    kind: Option<&str>,
    (factor, quantity): (f64, f64),
    unit_cost: Num,
    metadata: &Map<String, Value>,
) -> Result<String, Stop> {
    let base = Num::of_float(factor)?.times(Num::of_float(quantity)?)?.times(unit_cost)?;
    let uplift = |key| -> Result<Num, Stop> {
        match multiplier(metadata, key)? {
            Some(percent) => base.times(Num::ONE.plus(percent.over(Num::HUNDRED)?)?),
            None => Ok(base),
        }
    };
    let total = match kind.unwrap_or_default().to_lowercase().as_str() {
        "material" => uplift("waste_pct")?,
        "labor" => uplift("burden_pct")?,
        "equipment" => match (multiplier(metadata, "rental_days")?, multiplier(metadata, "fuel_cost")?) {
            (Some(days), Some(fuel)) => base.plus(days.times(fuel)?)?,
            _ => base,
        },
        _ => base,
    };
    Ok(total.to_string())
}

/// The answer to a change of a component, where Python takes the price through a float.
fn component(rows: Vec<ComponentRow>, id: &str) -> Result<Reply, Stop> {
    let row = rows.into_iter().find(|row| row.id.0 == id).ok_or(REFUSED)?;
    let unit_cost = Num::of_float(number(&row.unit_cost)?)?;
    let mut answer = row.answer()?;
    answer.unit_cost = Plain(unit_cost);
    Reply::json(&answer)
}

struct Part {
    cost_item: Option<String>,
    resource: Option<String>,
    description: String,
    factor: f64,
    quantity: f64,
    formula: Option<String>,
    unit: String,
    unit_cost: Num,
    kind: Option<String>,
    metadata: Map<String, Value>,
    tax: Tax,
}

/// The syntax of a formula is checked by Python's own engine.
fn no_formula(value: &Value) -> Option<String> {
    value.as_str().filter(|formula| py_strip(formula).is_empty()).map(|_| String::new())
}

impl Input for Part {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let description = fields.get("description", stripped(0, 500))?.or(String::new())?;
        let name = fields.get("name", stripped(0, 500))?.optional().unwrap_or_default();
        let unit_cost = fields.get("unit_cost", money)?.or(Num::ZERO)?;
        let unit_rate = fields.get("unit_rate", money)?.optional().unwrap_or_default();
        Ok(Self {
            cost_item: fields.get("cost_item_id", id)?.optional(),
            resource: fields.get("catalog_resource_id", id)?.optional(),
            description: if description.is_empty() { name } else { description },
            factor: fields.get("factor", factor)?.or(1.0)?,
            quantity: fields.get("quantity", factor)?.or(1.0)?,
            formula: fields.get("quantity_formula", no_formula)?.optional(),
            unit: fields.get("unit", stripped(1, 20))?.required()?,
            unit_cost: if unit_cost.is_positive() { unit_cost } else { unit_rate },
            kind: fields.get("resource_type", stripped(0, 20))?.optional(),
            metadata: fields.get("metadata", record)?.optional().unwrap_or_default(),
            tax: Tax::read(fields)?,
        })
    }
}

/// An assembly whose components can be priced here.
async fn priced_here(user: &Principal, change: &mut Change, assembly: &str) -> Result<Row, Stop> {
    let row = opened(user, change, assembly).await?;
    if !row.parameters.0.is_empty() {
        return Err(Stop::Forward("an assembly with parameters"));
    }
    without_tax(change, &row).await?;
    Ok(row)
}

async fn add_component(ctx: Ctx, user: Principal, new: Part, mut change: Change) -> Result<Written, Stop> {
    let assembly = ctx.id("assembly_id")?;
    let row = priced_here(&user, &mut change, assembly).await?;
    let mut metadata = new.metadata;
    if let Some(kind) = new.kind.as_ref().filter(|kind| !kind.is_empty())
        && !metadata.contains_key("resource_type")
    {
        metadata.insert("resource_type".to_owned(), kind.as_str().into());
    }
    let total = total(new.kind.as_deref(), (new.factor, new.quantity), new.unit_cost, &metadata)?;
    let metadata = Value::Object(metadata);
    let rows = components(&mut change, assembly).await?;
    let place = rows.iter().map(|row| row.sort_order).max().unwrap_or(-1);
    let stored = judged(&row, &rows);
    let mut after = stored.clone();
    after.lines.push(Line {
        id: String::new(),
        cost_item: new.cost_item.clone(),
        description: new.description.clone(),
        factor: written(new.factor),
        unit_cost: new.unit_cost.to_string(),
    });
    enforce(&ctx, &after, &stored)?;

    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_assemblies_component (id, created_at, updated_at, assembly_id, cost_item_id, \
         catalog_resource_id, description, resource_type, factor, quantity, quantity_formula, unit, unit_cost, total, \
         tax_code, tax_rate, tax_status, price_includes_tax, input_tax_treatment, sort_order, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, $18, \
         $19::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(assembly)
    .bind(new.cost_item)
    .bind(new.resource)
    .bind(new.description)
    .bind(new.kind)
    .bind(written(new.factor))
    .bind(written(new.quantity))
    .bind(new.formula)
    .bind(new.unit)
    .bind(new.unit_cost.to_string())
    .bind(total)
    .bind(new.tax.code.flatten())
    .bind(new.tax.rate.flatten())
    .bind(new.tax.status.flatten())
    .bind(new.tax.included.flatten())
    .bind(new.tax.treatment.flatten())
    .bind(place.checked_add(1).ok_or(Stop::Forward("no place left"))?)
    .bind(dumps(&metadata))
    .execute(change.db())
    .await?;
    let rows = recalculate(&mut change, assembly, &row.bid_factor).await?;
    // Python reads the component again after the total, so its metadata is in the order of the column.
    let reply = component(rows, &id)?.created();
    let data = json!({"component_id": id, "assembly_id": assembly});
    Ok(change.done(reply, NO_HISTORY, event("assemblies.component.created", assembly, data)))
}

struct PartPatch {
    tax: Tax,
    cost_item_id: Option<Option<String>>,
    catalog_resource_id: Option<Option<String>>,
    description: Option<String>,
    factor: Option<f64>,
    quantity: Option<f64>,
    quantity_formula: Option<()>,
    unit: Option<String>,
    unit_cost: Option<Num>,
    resource_type: Option<Option<String>>,
    sort_order: Option<i32>,
    metadata: Option<Map<String, Value>>,
}

impl Input for PartPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let place = |value: &Value| whole(i64::from(i32::MIN), i64::from(i32::MAX))(value)?.try_into().ok();
        Ok(Self {
            tax: Tax::read(fields)?,
            cost_item_id: fields.get("cost_item_id", id)?.sent(),
            catalog_resource_id: fields.get("catalog_resource_id", id)?.sent(),
            description: some(fields.get("description", stripped(0, 500))?)?,
            factor: some(fields.get("factor", factor)?)?,
            quantity: some(fields.get("quantity", factor)?)?,
            // A blank formula and a null both take the formula away.
            quantity_formula: fields.get("quantity_formula", no_formula)?.sent().map(drop),
            unit: some(fields.get("unit", stripped(1, 20))?)?,
            unit_cost: some(fields.get("unit_cost", money)?)?,
            resource_type: fields.get("resource_type", stripped(0, 20))?.sent(),
            sort_order: some(fields.get("sort_order", place)?)?,
            metadata: some(fields.get("metadata", record)?)?,
        })
    }
}

async fn update_component(ctx: Ctx, user: Principal, new: PartPatch, mut change: Change) -> Result<Written, Stop> {
    let (assembly, id) = (ctx.id("assembly_id")?, ctx.id("component_id")?);
    let row = priced_here(&user, &mut change, assembly).await?;
    let rows = components(&mut change, assembly).await?;
    let old = rows.iter().find(|row| row.id.0 == id).ok_or(REFUSED)?;
    let factor = new.factor.map_or_else(|| old.factor.clone(), written);
    let quantity = new.quantity.map_or_else(|| old.quantity.clone(), written);
    let unit_cost = new.unit_cost.map_or_else(|| old.unit_cost.clone(), |cost| cost.to_string());

    let stored = judged(&row, &rows);
    let mut after = stored.clone();
    for line in after.lines.iter_mut().filter(|line| line.id == id) {
        line.factor.clone_from(&factor);
        line.unit_cost.clone_from(&unit_cost);
    }
    enforce(&ctx, &after, &stored)?;

    let metadata = new.metadata.as_ref().unwrap_or(&old.metadata.0);
    if !metadata.values().all(alike) {
        return Err(Stop::Forward("a stored number in another form"));
    }
    let kind = new.resource_type.as_ref().unwrap_or(&old.resource_type);
    let numbers = (number(&factor)?, number(&quantity)?);
    let total = total(kind.as_deref(), numbers, Num::of_float(number(&unit_cost)?)?, metadata)?;

    let mut update = Update::new("oe_assemblies_component");
    // The event names the fields in this order.
    let mut fields: Vec<&str> = Vec::new();
    macro_rules! put {
        ($name:literal, $value:expr) => {
            if let Some(value) = $value {
                update.put($name, value, "");
                fields.push($name);
            }
        };
    }
    put!("tax_code", new.tax.code);
    put!("tax_rate", new.tax.rate);
    put!("tax_status", new.tax.status);
    put!("price_includes_tax", new.tax.included);
    put!("input_tax_treatment", new.tax.treatment);
    put!("cost_item_id", new.cost_item_id);
    put!("catalog_resource_id", new.catalog_resource_id);
    put!("description", new.description);
    put!("factor", new.factor.map(|_| factor));
    put!("quantity", new.quantity.map(|_| quantity));
    put!("quantity_formula", new.quantity_formula.map(|()| None::<String>));
    put!("unit", new.unit);
    put!("unit_cost", new.unit_cost.map(|_| unit_cost));
    put!("resource_type", new.resource_type.clone());
    put!("sort_order", new.sort_order);
    let metadata = new.metadata.map(Value::Object);
    if let Some(metadata) = &metadata {
        update.put("metadata", dumps(metadata), "::text::json");
        fields.push("metadata_");
    }
    update.put("total", total, "");
    fields.push("total");
    update.run(id, change.db()).await?;
    let rows = recalculate(&mut change, assembly, &row.bid_factor).await?;
    let mut reply = component(rows, id)?;
    if let Some(metadata) = &metadata {
        reply = reply.ordered_as(metadata)?;
    }
    let data = json!({"component_id": id, "assembly_id": assembly, "fields": fields});
    Ok(change.done(reply, NO_HISTORY, event("assemblies.component.updated", assembly, data)))
}

async fn delete_component(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (assembly, id) = (ctx.id("assembly_id")?, ctx.id("component_id")?);
    let row = opened(&user, &mut change, assembly).await?;
    without_tax(&mut change, &row).await?;
    let gone = sqlx::query("DELETE FROM oe_assemblies_component WHERE id = $1 AND assembly_id = $2")
        .bind(id)
        .bind(assembly)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(REFUSED);
    }
    recalculate(&mut change, assembly, &row.bid_factor).await?;
    let data = json!({"component_id": id, "assembly_id": assembly});
    Ok(change.done(Reply::nothing(), NO_HISTORY, event("assemblies.component.deleted", assembly, data)))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn priced(kind: &str, numbers: (f64, f64), unit_cost: &str, metadata: &Value) -> String {
        let unit_cost = Num::read(unit_cost).unwrap().unwrap();
        total(Some(kind), numbers, unit_cost, metadata.as_object().unwrap()).unwrap()
    }

    #[test]
    fn totals_as_python_writes_them() {
        assert_eq!(priced("", (1.0, 2.5), "10.00", &json!({})), "25.0000");
        assert_eq!(priced("Material", (1.0, 2.0), "10", &json!({"waste_pct": 5})), "21.0000");
        assert_eq!(priced("material", (1.0, 2.0), "10", &json!({"waste_pct": "Infinity"})), "20.00");
        assert_eq!(priced("labor", (0.5, 8.0), "40", &json!({"burden_pct": " 12.5 "})), "180.00000");
        assert_eq!(priced("equipment", (1.0, 1.0), "100", &json!({"rental_days": 3, "fuel_cost": 20.5})), "161.50");
        assert_eq!(priced("equipment", (1.0, 1.0), "100", &json!({"rental_days": 3, "fuel_cost": -1})), "100.00");
    }

    #[test]
    fn the_rate_of_an_assembly() {
        let totals = ["25.00".to_owned(), "NaN".to_owned(), "0.125".to_owned()];
        assert_eq!(rate(totals.iter(), "1.15").unwrap(), "28.89375");
        assert_eq!(rate(totals.iter(), "Infinity").unwrap(), "0");
        assert_eq!(rate([].iter(), "1.0").unwrap(), "0.0");
    }

    #[test]
    fn regions_that_are_no_factor_are_dropped() {
        let sent = json!({" de ": 1, "at": "1.2", "x": "NaN", "y": -1, "z": true, " ": 1, "w": {}, "v": null});
        assert_eq!(Value::Object(regions(&sent).unwrap()), json!({"de": 1.0, "at": 1.2}));
        assert_eq!(regions(&json!("de")), Some(Map::new()));
    }

    #[test]
    fn tags_and_metadata() {
        assert_eq!(cleaned(vec![" Wand ".to_owned(), "wand".to_owned(), " ".to_owned()]), ["wand"]);
        let stored = json!({"a": 1, "b": 2}).as_object().unwrap().clone();
        let sent = json!({"a": null, "c": 3}).as_object().unwrap().clone();
        let after = noted(stored, sent, Some(vec!["X".to_owned()]));
        assert_eq!(dumps(&Value::Object(after)), r#"{"b": 2, "c": 3, "tags": ["x"]}"#);
    }

    #[test]
    fn rates_of_tax() {
        assert_eq!(percentage(&json!("19.0")), Some(Some("19.0".to_owned())));
        assert_eq!((percentage(&json!(" ")), percentage(&json!(18))), (Some(None), Some(Some("18".to_owned()))));
        assert_eq!((percentage(&json!("101")), percentage(&json!(-1)), percentage(&json!("x"))), (None, None, None));
    }
}
