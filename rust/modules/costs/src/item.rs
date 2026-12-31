//! One cost item, with everything the picker and the bill of quantities need to add it.

use oe_core::{Ctx, Money, Outcome, Principal, Reply, Stop, json::truthy, moment, stored::alike, text::py_strip};
use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

use crate::{
    hazards::hazards_in,
    not_found,
    number::{plain, plus, times},
    words,
};

#[derive(sqlx::FromRow)]
struct Row {
    id: String,
    code: String,
    description: String,
    descriptions: String,
    unit: String,
    rate: String,
    currency: String,
    source: String,
    classification: String,
    components: String,
    tags: String,
    region: Option<String>,
    mass_per_unit: String,
    mass_basis: String,
    catalog_id: Option<String>,
    of_others: bool,
    is_active: bool,
    metadata: String,
    price_as_of: Option<String>,
    created: String,
    updated: String,
}

macro_rules! read_item {
    ($($scope:tt)+) => {
        concat!(
    "SELECT i.id, i.code, i.description, i.descriptions::text AS descriptions, i.unit, i.rate, i.currency, i.source, ",
    "i.classification::text AS classification, i.components::text AS components, i.tags::text AS tags, i.region, ",
    "i.mass_per_unit, i.mass_basis, i.catalog_id, i.is_active, i.metadata::text AS metadata, ",
    "i.catalog_id IS NOT NULL AND NOT EXISTS ",
    "(SELECT FROM oe_costs_catalog c WHERE c.id = i.catalog_id AND c.created_by = $1) AS of_others, ",
    "to_char(i.price_as_of, 'YYYY-MM-DD') AS price_as_of, ",
    moment!("i.created_at"),
    " AS created, ",
    moment!("i.updated_at"),
    " AS updated FROM oe_costs_item i WHERE i.id = $3 AND ",
    $($scope)+
)
    };
}

const ITEM: &str = read_item!(oe_core::visible_costs!("i", "$1", "$2"));
/// An item this request wrote. Python answers it as it is stored, without translating its codes.
const FRESH: &str = read_item!("$1 = '' AND $2");

#[derive(Serialize)]
pub struct Item {
    id: String,
    code: String,
    description: String,
    descriptions: Map<String, Value>,
    unit: String,
    rate: Money,
    currency: String,
    source: String,
    classification: Map<String, Value>,
    components: Vec<Map<String, Value>>,
    tags: Vec<String>,
    region: Option<String>,
    mass_per_unit: String,
    mass_basis: String,
    catalog_id: Option<String>,
    is_active: bool,
    metadata_: Map<String, Value>,
    price_as_of: Option<String>,
    created_at: String,
    updated_at: String,
    resource_type: Option<String>,
    buildup_rate: Option<Money>,
    hazards: Vec<&'static str>,
}

const ODD: Stop = Stop::Forward("a stored cost item of another shape");

fn stored<T: for<'a> Deserialize<'a>>(text: &str) -> Result<T, Stop> {
    serde_json::from_str(text).map_err(|_| ODD)
}

/// A record that Python accepts only when it maps text to text.
fn texts(text: &str) -> Result<Map<String, Value>, Stop> {
    let record: Map<String, Value> = stored(text)?;
    if record.values().all(Value::is_string) { Ok(record) } else { Err(ODD) }
}

/// The spellings in use are Python's to read; an item saved by the application has one of these.
fn resource_type(classification: &Map<String, Value>) -> Result<Option<String>, Stop> {
    match classification.get("resource_type").and_then(Value::as_str).map(py_strip) {
        None | Some("") => Ok(None),
        Some(known @ ("labor" | "material" | "equipment" | "subcontractor" | "other")) => Ok(Some(known.to_owned())),
        Some(_) => Err(Stop::Forward("a resource type in another spelling")),
    }
}

/// `Decimal(str(value))` in Python, where anything that is no number counts as zero.
fn amount(value: Option<&Value>) -> Result<Decimal, Stop> {
    let text = match value {
        Some(Value::Number(number)) => number.to_string(),
        Some(Value::String(text)) => text.clone(),
        _ => return Ok(Decimal::ZERO),
    };
    match plain(&text) {
        Some(number) => Ok(number),
        None if text.is_ascii() && !text.bytes().any(|b| b.is_ascii_digit()) => Ok(Decimal::ZERO),
        None => Err(Stop::Forward("an amount in another spelling")),
    }
}

/// Whether a record leaves the choice between variants, and with it the rate, to the estimator.
fn has_variants(record: &Map<String, Value>, variants: &str, stats: &str) -> bool {
    record.get(variants).and_then(Value::as_array).is_some_and(|all| all.len() >= 2)
        && record.get(stats).is_some_and(truthy)
}

/// What a bill line costs when the item is added with its components.
fn buildup(components: &[Map<String, Value>], metadata: &Map<String, Value>) -> Result<Option<Money>, Stop> {
    let varies = has_variants(metadata, "variants", "variant_stats")
        || components.iter().any(|one| has_variants(one, "available_variants", "available_variant_stats"));
    if components.is_empty() || varies {
        return Ok(None);
    }
    const LONG: Stop = Stop::Forward("an amount with more digits than can be kept exactly");
    let mut total = Decimal::ZERO;
    for component in components {
        let mut cost = amount(component.get("cost"))?;
        if cost.is_zero() {
            let quantity = match component.get("quantity") {
                None | Some(Value::Null) => Decimal::ONE,
                given => amount(given)?,
            };
            cost = times(quantity, amount(component.get("unit_rate"))?).ok_or(LONG)?;
        }
        total = plus(total, cost).ok_or(LONG)?;
    }
    Ok(Some(Money(total).round(2)))
}

impl Item {
    fn read(row: Row, words: Option<&std::collections::HashMap<String, String>>) -> Result<Self, Stop> {
        if py_strip(&row.currency).is_empty() && row.region.as_ref().is_some_and(|region| !region.is_empty()) {
            return Err(Stop::Forward("a currency that Python takes from the region"));
        }
        let descriptions = texts(&row.descriptions)?;
        let mut classification = texts(&row.classification)?;
        let mut components: Vec<Map<String, Value>> = stored(&row.components)?;
        let mut metadata: Map<String, Value> = stored(&row.metadata)?;
        if !metadata.values().all(alike) || !components.iter().all(|one| one.values().all(alike)) {
            return Err(Stop::Forward("a fraction that Python writes in another way"));
        }
        let named = descriptions.values().filter_map(Value::as_str);
        let hazards = hazards_in(std::iter::once(row.description.as_str()).chain(named));
        let resource_type = resource_type(&classification)?;
        let buildup_rate = buildup(&components, &metadata)?;
        if let Some(words) = words {
            words::localize(words, &mut classification, &mut metadata, &mut components);
        }
        Ok(Self {
            id: row.id,
            code: row.code,
            description: row.description,
            descriptions,
            unit: row.unit,
            rate: Money(plain(&row.rate).ok_or(ODD)?),
            currency: row.currency,
            source: row.source,
            classification,
            components,
            tags: stored(&row.tags)?,
            region: row.region,
            mass_per_unit: row.mass_per_unit,
            mass_basis: row.mass_basis,
            catalog_id: row.catalog_id,
            is_active: row.is_active,
            metadata_: metadata,
            price_as_of: row.price_as_of,
            created_at: row.created,
            updated_at: row.updated,
            resource_type,
            buildup_rate,
            hazards,
        })
    }
}

pub async fn item(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("item_id")?;
    let words = words::of(&ctx)?;
    let row: Option<Row> =
        sqlx::query_as(ITEM).bind(&user.id).bind(user.is_admin()).bind(id).fetch_optional(&ctx.pool).await?;
    let row = row.ok_or_else(|| not_found("Cost item not found"))?;
    if row.of_others {
        return Err(Stop::Forward("an administrator reads a catalogue of somebody else"));
    }
    Reply::json(&Item::read(row, Some(words))?)
}

pub async fn fresh(db: &mut sqlx::PgConnection, id: &str) -> Result<Item, Stop> {
    Item::read(sqlx::query_as(FRESH).bind("").bind(true).bind(id).fetch_one(db).await?, None)
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn rate(components: Value, metadata: Value) -> Result<Option<String>, ()> {
        let components: Vec<Map<String, Value>> = serde_json::from_value(components).unwrap();
        let metadata: Map<String, Value> = serde_json::from_value(metadata).unwrap();
        buildup(&components, &metadata).map(|rate| rate.map(|rate| rate.to_string())).map_err(|_| ())
    }

    #[test]
    fn adds_up_the_components() {
        let sum = |components: Value| rate(components, json!({}));
        assert_eq!(sum(json!([])), Ok(None));
        assert_eq!(sum(json!([{}])), Ok(Some("0.00".into())));
        assert_eq!(sum(json!([{"cost": 1.005}, {"cost": "2"}])), Ok(Some("3.01".into())));
        assert_eq!(sum(json!([{"cost": 0, "quantity": 0.5, "unit_rate": 0.01}])), Ok(Some("0.01".into())));
        assert_eq!(sum(json!([{"cost": null, "unit_rate": 7}])), Ok(Some("7.00".into())));
        assert_eq!(sum(json!([{"quantity": 0, "unit_rate": 7}])), Ok(Some("0.00".into())));
        assert_eq!(sum(json!([{"cost": "n/a", "quantity": "x", "unit_rate": 7}])), Ok(Some("0.00".into())));
        assert_eq!(sum(json!([{"cost": "1e3"}])), Err(()));
        assert_eq!(sum(json!([{"cost": " 5"}])), Err(()));
    }

    #[test]
    fn a_choice_has_no_rate() {
        let stats = json!({"min": 1});
        let two = json!([{}, {}]);
        assert_eq!(rate(json!([{"cost": 1}]), json!({"variants": two, "variant_stats": stats})), Ok(None));
        assert_eq!(rate(json!([{"cost": 1}]), json!({"variants": two, "variant_stats": {}})), Ok(Some("1.00".into())));
        let slot = json!([{"cost": 1, "available_variants": two, "available_variant_stats": stats}]);
        assert_eq!(rate(slot, json!({})), Ok(None));
    }

    #[test]
    fn resource_types() {
        let read = |value: Value| resource_type(json!({"resource_type": value}).as_object().unwrap()).map_err(|_| ());
        assert_eq!(read(json!("labor")), Ok(Some("labor".into())));
        assert_eq!(read(json!(" ")), Ok(None));
        assert_eq!(read(json!("Labour")), Err(()));
        assert!(matches!(resource_type(&Map::new()), Ok(None)));
    }
}
