//! A new cost item, sent in full or taken from a priced line of a bill.
//! The writes that empty the caches of the Python server stay there.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{self, amount, id, text},
    json::dumps,
    new_id,
    num::Num,
    projects,
    stored::alike,
    text::py_strip,
};
use serde_json::{Map, Value, json};

use crate::{item, not_found, number::plain};

type Record = Map<String, Value>;

/// Largest unit rate a catalogue row may carry.
const MAX_RATE: Num = Num::new(1_000_000_000_000_000, 0);

pub struct New {
    code: String,
    description: String,
    descriptions: Record,
    unit: String,
    rate: Num,
    currency: String,
    source: String,
    classification: Record,
    components: Vec<Record>,
    tags: Vec<String>,
    region: Option<String>,
    mass_per_unit: String,
    mass_basis: String,
    catalog: Option<String>,
    metadata: Record,
}

fn named(least: usize, most: usize) -> impl Fn(&Value) -> Option<String> {
    move |value| text(least, most)(value).map(|text| py_strip(&text).to_owned()).filter(|text| !text.is_empty())
}

fn texts(value: &Value) -> Option<Record> {
    value.as_object().filter(|record| record.values().all(Value::is_string)).cloned()
}

/// The kind goes last, as Python writes it. Its other spellings are for Python to translate.
fn classification(value: &Value) -> Option<Record> {
    let mut record = texts(value)?;
    if let Some(kind) = record.shift_remove("resource_type") {
        if !matches!(kind.as_str()?, "labor" | "material" | "equipment" | "subcontractor" | "other") {
            return None;
        }
        record.insert("resource_type".into(), kind);
    }
    Some(record)
}

/// `factor` is an older word for the quantity of a component.
fn component(value: &Value) -> Option<Record> {
    let mut component = value.as_object().filter(|_| alike(value))?.clone();
    if let Some(factor) = component.get("factor").cloned() {
        let missing = component.get("quantity").is_none_or(|old| old.is_null() || old.as_str() == Some(""));
        if !missing {
            return None;
        }
        component.insert("quantity".into(), factor);
    }
    Some(component)
}

fn mass(value: &Value) -> Option<String> {
    let text = match value {
        Value::String(text) if text.is_empty() => return Some(String::new()),
        Value::String(text) => py_strip(text).to_owned(),
        Value::Number(number) if alike(value) => number.to_string(),
        _ => return None,
    };
    plain(&text).filter(|mass| !mass.is_sign_negative()).map(|mass| mass.to_string())
}

fn basis(value: &Value) -> Option<String> {
    let text = py_strip(&text(0, 10)(value)?).to_lowercase();
    match text.as_str() {
        "" | "t" | "kg" => Some(text),
        "tonne" | "tonnes" | "ton" | "te" => Some("t".to_owned()),
        _ => None,
    }
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let rate = |value: &Value| {
            let rate = amount(value).filter(|rate| rate.is_zero() || !rate.is_negative())?;
            rate.compare(MAX_RATE).is_ok_and(std::cmp::Ordering::is_le).then_some(rate)
        };
        let record = |value: &Value| value.as_object().filter(|_| alike(value)).cloned();
        let most = usize::MAX;
        Ok(Self {
            code: fields.get("code", named(1, 100))?.required()?,
            description: fields.get("description", text(0, most))?.or(String::new())?,
            descriptions: fields.get("descriptions", texts)?.or(Record::new())?,
            unit: fields.get("unit", named(1, 20))?.required()?,
            rate: fields.get("rate", rate)?.required()?,
            currency: fields.get("currency", text(0, 10))?.or(String::new())?,
            source: fields.get("source", text(0, 50))?.or("cwicr".to_owned())?,
            classification: fields.get("classification", classification)?.or(Record::new())?,
            components: fields.get("components", body::list(0, most, component))?.or(Vec::new())?,
            tags: fields.get("tags", body::list(0, most, text(0, most)))?.or(Vec::new())?,
            region: fields.get("region", text(0, 50))?.optional(),
            mass_per_unit: fields.get("mass_per_unit", mass)?.optional().unwrap_or_default(),
            mass_basis: fields.get("mass_basis", basis)?.or(String::new())?,
            catalog: fields.get("catalog_id", id)?.optional(),
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        })
    }
}

/// The currency of a catalogue, for its owner and for an administrator.
async fn own_catalog(change: &mut Change, user: &Principal, catalog: Option<&str>) -> Result<Option<String>, Stop> {
    let Some(catalog) = catalog else { return Ok(None) };
    let found: Option<(Option<String>, String)> =
        sqlx::query_as("SELECT created_by, currency FROM oe_costs_catalog WHERE id = $1")
            .bind(catalog)
            .fetch_optional(change.db())
            .await?;
    match found {
        Some((owner, currency)) if user.is_admin() || owner.as_ref() == Some(&user.id) => Ok(Some(currency)),
        _ => Err(not_found("Cost catalog not found").into()),
    }
}

/// `CostItemService.create_cost_item`
async fn add(mut change: Change, new: New, of_catalog: Option<String>) -> Result<Written, Stop> {
    let holders: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_costs_item WHERE code = $1 AND region IS NOT DISTINCT FROM $2")
            .bind(&new.code)
            .bind(&new.region)
            .fetch_one(change.db())
            .await?;
    match holders {
        0 => {}
        1 => {
            let region = new.region.as_deref().filter(|region| !region.is_empty()).unwrap_or("global");
            let detail = format!("Cost item with code '{}' already exists for region '{region}'", new.code);
            return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
        }
        _ => return Err(Stop::Forward("a code that several items hold")),
    }
    let currency = match of_catalog {
        Some(currency) if py_strip(&new.currency).is_empty() => currency,
        _ => new.currency,
    };
    let blank = py_strip(&currency).is_empty();
    if blank && new.region.as_deref().is_some_and(|region| !py_strip(region).is_empty()) {
        return Err(Stop::Forward("a currency that Python takes from the region"));
    }
    let id = new_id();
    let descriptions = Value::Object(new.descriptions);
    let classification = Value::Object(new.classification);
    let components: Vec<Value> = new.components.into_iter().map(Value::Object).collect();
    let metadata = Value::Object(new.metadata);
    sqlx::query(
        "INSERT INTO oe_costs_item (id, created_at, updated_at, code, description, descriptions, unit, rate, \
         currency, source, classification, components, tags, region, mass_per_unit, mass_basis, catalog_id, \
         is_active, metadata) \
         SELECT $1, t, t, $2, $3, $4::text::json, $5, $6, $7, $8, $9::text::json, $10::text::json, $11::text::json, \
         $12, $13, $14, $15, true, $16::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.code)
    .bind(new.description)
    .bind(dumps(&descriptions))
    .bind(new.unit)
    .bind(new.rate.to_string())
    .bind(if blank { "" } else { currency.as_str() })
    .bind(new.source)
    .bind(dumps(&classification))
    .bind(dumps(&json!(components)))
    .bind(dumps(&json!(new.tags)))
    .bind(new.region)
    .bind(new.mass_per_unit)
    .bind(new.mass_basis)
    .bind(new.catalog)
    .bind(dumps(&metadata))
    .execute(change.db())
    .await?;
    let mut reply = Reply::json(&item::fresh(change.db(), &id).await?)?.created();
    for written in [&descriptions, &classification, &metadata].into_iter().chain(&components) {
        reply = reply.ordered_as(written)?;
    }
    let data = json!({"item_id": id, "code": new.code});
    let object = format!("cost_item:{id}");
    let sent = vec![Event { name: "costs.item.created", source_module: "oe_costs", object, data }];
    Ok(change.done(reply, History::Silent("cost items keep no history"), Events::Send(sent)))
}

pub async fn create(_: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let currency = own_catalog(&mut change, &user, new.catalog.as_deref()).await?;
    add(change, new, currency).await
}

pub struct Place {
    code: Option<String>,
    region: Option<String>,
    catalog: Option<String>,
}

impl Input for Place {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", named(1, 100))?.optional(),
            region: fields.get("region", text(1, 50))?.optional(),
            catalog: fields.get("catalog_id", id)?.optional(),
        })
    }
}

#[derive(sqlx::FromRow)]
struct Line {
    project_id: String,
    currency: Option<String>,
    description: Option<String>,
    unit: Option<String>,
    unit_rate: Option<String>,
    metadata: Option<String>,
}

const ODD: Stop = Stop::Forward("a resource of another shape");

/// `str(row.get(name) or missing)`
fn word(row: &Record, name: &str, missing: &str) -> Result<String, Stop> {
    match row.get(name) {
        None | Some(Value::Null) => Ok(missing.to_owned()),
        Some(Value::String(text)) => Ok(if text.is_empty() { missing } else { text.as_str() }.to_owned()),
        Some(_) => Err(ODD),
    }
}

/// `_dec`: whatever is no number counts as zero.
fn number(value: Option<&Value>) -> Result<Num, Stop> {
    let read = match value {
        Some(Value::String(text)) => Num::read(text)?,
        Some(value @ Value::Number(number)) if alike(value) => Num::read(&number.to_string())?,
        Some(Value::Number(_)) => return Err(ODD),
        _ => None,
    };
    Ok(read.unwrap_or(Num::ZERO))
}

/// `components_from_resources`
fn components(resources: Option<&Value>) -> Result<Vec<Record>, Stop> {
    let mut found = Vec::new();
    for row in resources.and_then(Value::as_array).into_iter().flatten().filter_map(Value::as_object) {
        let name = word(row, "name", "")?;
        let name = py_strip(&name);
        if name.is_empty() {
            continue;
        }
        let (quantity, rate) = (number(row.get("quantity"))?, number(row.get("unit_rate"))?);
        let made = json!({
            "name": name,
            "code": word(row, "code", "")?,
            "type": word(row, "type", "other")?,
            "unit": word(row, "unit", "")?,
            "quantity": quantity.to_string(),
            "unit_rate": rate.to_string(),
            "cost": quantity.times(rate)?.round(2)?.to_string(),
        });
        let mut made = made.as_object().cloned().unwrap_or_default();
        let currency = word(row, "currency", "")?;
        if !py_strip(&currency).is_empty() {
            made.insert("currency".into(), py_strip(&currency).into());
        }
        found.push(made);
    }
    Ok(found)
}

/// The item a priced line becomes, and before that the reason it does not.
fn taken(position: &str, line: &Line, place: Place) -> Result<New, Stop> {
    let refused = |detail: &str| Stop::from(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail));
    let unit = py_strip(line.unit.as_deref().unwrap_or_default());
    let description = py_strip(line.description.as_deref().unwrap_or_default());
    if unit.is_empty() || unit.to_lowercase() == "section" || description.is_empty() {
        return Err(refused("position has no unit or description"));
    }
    let meta: Value = serde_json::from_str(line.metadata.as_deref().unwrap_or("{}")).map_err(|_| ODD)?;
    let meta = meta.as_object().ok_or(ODD)?;
    let rate = Num::read(line.unit_rate.as_deref().unwrap_or_default())?.unwrap_or(Num::ZERO);
    if rate.is_negative() && !rate.is_zero() {
        return Err(refused("position has a negative unit rate"));
    }
    let own = word(meta, "currency", "")?;
    let of_project: String = py_strip(line.currency.as_deref().unwrap_or_default()).chars().take(3).collect();
    let currency = if own.is_empty() { of_project.to_uppercase() } else { own };
    let stamped = match meta.get("cost_item_region") {
        Some(Value::String(region)) => py_strip(region),
        _ => "",
    };
    let asked = py_strip(place.region.as_deref().unwrap_or_default());
    let region = [asked, stamped, "CUSTOM"].into_iter().find(|region| !region.is_empty()).unwrap_or_default();
    if currency.chars().count() > 10 || region.chars().count() > 50 || rate.compare(MAX_RATE)?.is_gt() {
        return Err(Stop::Forward("a line that does not fit into a cost item"));
    }
    let unit: String = unit.chars().take(20).collect();
    let short: String = position.chars().filter(|c| *c != '-').take(8).collect();
    Ok(New {
        code: place.code.unwrap_or_else(|| format!("MY-{}", short.to_uppercase())),
        description: description.to_owned(),
        descriptions: Record::new(),
        unit: py_strip(&unit).to_owned(),
        rate,
        currency,
        source: "custom".to_owned(),
        classification: Record::new(),
        components: components(meta.get("resources"))?,
        tags: Vec::new(),
        region: Some(region.to_owned()),
        mass_per_unit: String::new(),
        mass_basis: String::new(),
        catalog: place.catalog,
        metadata: Record::from_iter([("saved_from_boq_position".to_owned(), json!(position))]),
    })
}

pub async fn from_position(ctx: Ctx, user: Principal, place: Place, mut change: Change) -> Result<Written, Stop> {
    let position = ctx.id("position_id")?;
    let line: Option<Line> = sqlx::query_as(
        "SELECT b.project_id, p.currency, l.description, l.unit, l.unit_rate, l.metadata::text AS metadata \
           FROM oe_boq_position l JOIN oe_boq_boq b ON b.id = l.boq_id \
           JOIN oe_projects_project p ON p.id = b.project_id WHERE l.id = $1",
    )
    .bind(position)
    .fetch_optional(change.db())
    .await?;
    let line = line.ok_or_else(|| not_found("Position not found"))?;
    if let Err(stop) = projects::check(&ctx.pool, &line.project_id, &user, Rule::Shared).await {
        let Stop::Refuse(_) = stop else { return Err(stop) };
        // Python asks for the right to the bill first, and refuses it in the language of the reader.
        return Err(not_found(ctx.texts("core/validation/messages")?.say("errors.boq_not_found", &[])?).into());
    }
    let new = taken(position, &line, place)?;
    let currency = own_catalog(&mut change, &user, new.catalog.as_deref()).await?;
    add(change, new, currency).await
}

#[cfg(test)]
mod tests {
    use super::*;

    fn line(unit: &str, rate: &str, metadata: Value) -> Line {
        Line {
            project_id: "p".into(),
            currency: Some(" eur ".into()),
            description: Some(" Wand ".into()),
            unit: Some(unit.into()),
            unit_rate: Some(rate.into()),
            metadata: Some(metadata.to_string()),
        }
    }

    fn save(line: &Line) -> Result<New, Stop> {
        let place = Place { code: None, region: None, catalog: None };
        taken("0a1b2c3d-0000-4000-8000-000000000000", line, place)
    }

    #[test]
    fn a_line_becomes_an_item() {
        let resources = json!([
            {"name": " Beton ", "quantity": 1.05, "unit_rate": "98.5", "currency": "EUR"},
            {"name": "", "quantity": 1}, 7, {"name": "Lohn", "type": "labor", "quantity": "x", "unit_rate": null},
        ]);
        let new = save(&line("m3", "185.50", json!({"resources": resources}))).ok().unwrap();
        assert_eq!(
            (new.code.as_str(), new.currency.as_str(), new.region.as_deref()),
            ("MY-0A1B2C3D", "EUR", Some("CUSTOM"))
        );
        assert_eq!(new.components[0]["cost"], json!("103.43"));
        assert_eq!((&new.components[1]["type"], &new.components[1]["cost"]), (&json!("labor"), &json!("0.00")));
        assert_eq!(new.components.len(), 2);
    }

    #[test]
    fn what_is_no_item() {
        assert!(save(&line("Section", "1", json!({}))).is_err());
        assert!(save(&line(" ", "1", json!({}))).is_err());
        assert!(save(&line("m", "-1", json!({}))).is_err());
        assert!(save(&line("m", "no", json!({}))).is_ok_and(|new| new.rate.is_zero()));
    }

    #[test]
    fn fields_of_an_item() {
        assert_eq!(basis(&json!(" Tonnes ")).as_deref(), Some("t"));
        let kinds = classification(&json!({"resource_type": "labor", "din276": "330"})).unwrap();
        assert_eq!(kinds.keys().collect::<Vec<_>>(), ["din276", "resource_type"]);
        assert!(basis(&json!("lb")).is_none() && mass(&json!("-1")).is_none());
        assert_eq!(mass(&json!(44.7)).as_deref(), Some("44.7"));
        assert_eq!(component(&json!({"factor": 2})).unwrap()["quantity"], json!(2));
        assert!(component(&json!({"factor": 2, "quantity": 2})).is_none());
    }
}
