//! Stock items: the record of a material. The ledger of its movements stays with Python.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Money, Principal, Refusal, Reply, Rule, State, Stop,
    Update, Written,
    body::{flag, id, record, stripped},
    json::dumps,
    new_id,
    stored::failed,
};
use serde_json::{Map, Value};
use sqlx::PgConnection;

use super::Item;

const ITEM: &str = items!("WHERE t.id = $1 AND t.project_id = $2");
const HELD: &str = items!("WHERE t.id = $1 AND t.project_id = $2 FOR UPDATE");

pub fn declare(module: Module) -> Module {
    let project = Access::Project { permission: Some("site_inventory.write"), rule: Rule::Shared };
    module
        .write_body(
            "create_item",
            Method::POST,
            "/api/v1/site-inventory/projects/{project_id}/items",
            project,
            State::On,
            create_item,
        )
        .write_body(
            "update_item",
            Method::PATCH,
            "/api/v1/site-inventory/projects/{project_id}/items/{item_id}",
            project,
            State::On,
            update_item,
        )
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python writes no history for this change");
    change.done(reply, history, Events::Silent("nor does it publish an event"))
}

/// An amount Python would echo and store exactly as sent: no sign, exponent or spare zero in front,
/// and no more decimals than the column has. Python reads and refuses every other spelling.
fn exact(text: &str) -> Option<Money> {
    let (whole, part) = text.split_once('.').map_or((text, None), |(whole, part)| (whole, Some(part)));
    let digits = |text: &str| !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit());
    let plain = digits(whole)
        && whole.len() <= 14
        && (whole == "0" || !whole.starts_with('0'))
        && part.is_none_or(|part| part.len() <= 4 && digits(part));
    plain.then(|| text.parse().ok().map(Money))?
}

fn amount(value: &Value) -> Option<(String, Money)> {
    let text = stripped(0, 50)(value)?;
    let money = exact(&text)?;
    Some((text, money))
}

/// The fields of an item, each as it was sent or not at all.
struct Sent {
    name: Option<Option<String>>,
    sku: Option<Option<String>>,
    unit: Option<Option<String>>,
    position: Option<Option<String>>,
    request: Option<Option<String>>,
    location: Option<Option<String>>,
    cost: Option<Option<(String, Money)>>,
    currency: Option<Option<String>>,
    reorder: Option<Option<(String, Money)>>,
    active: Option<Option<bool>>,
}

impl Sent {
    fn read(fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.sent(),
            sku: fields.get("sku", stripped(0, 64))?.sent(),
            unit: fields.get("unit", stripped(0, 20))?.sent(),
            position: fields.get("boq_position_id", id)?.sent(),
            request: fields.get("procurement_req_item_id", id)?.sent(),
            location: fields.get("default_location_id", id)?.sent(),
            cost: fields.get("standard_unit_cost", amount)?.sent(),
            currency: fields.get("currency", stripped(0, 10))?.sent(),
            reorder: fields.get("reorder_point", amount)?.sent(),
            active: fields.get("is_active", flag)?.sent(),
        })
    }
}

/// A column that takes no null, which Python would fail on in its own way.
fn filled<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(Stop::Forward("a null for a column that takes none")),
        sent => Ok(sent.flatten()),
    }
}

struct NewItem {
    sent: Sent,
    name: String,
    metadata: Map<String, Value>,
}

impl Input for NewItem {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let name = fields.get("name", stripped(1, 255))?.required()?;
        let metadata = fields.get("metadata", record)?.or(Map::new())?;
        Ok(Self { sent: Sent::read(fields)?, name, metadata })
    }
}

/// The three links of an item have to lie in its own project.
async fn linked(db: &mut PgConnection, project: &str, sent: &Sent) -> Result<(), Stop> {
    let links = [
        (
            &sent.position,
            "SELECT EXISTS (SELECT 1 FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id \
             WHERE p.id = $1 AND b.project_id = $2)",
            "BoQ position not found in this project",
        ),
        (
            &sent.request,
            "SELECT EXISTS (SELECT 1 FROM oe_procurement_req_item i \
             JOIN oe_procurement_requisition r ON r.id = i.requisition_id WHERE i.id = $1 AND r.project_id = $2)",
            "Requisition line not found in this project",
        ),
        (
            &sent.location,
            "SELECT EXISTS (SELECT 1 FROM oe_site_inventory_location WHERE id = $1 AND project_id = $2)",
            "Storage location not found in this project",
        ),
    ];
    for (link, query, refusal) in links {
        let Some(Some(link)) = link else { continue };
        let found: bool =
            sqlx::query_scalar(query).bind(link).bind(project).fetch_one(&mut *db).await.map_err(failed)?;
        if !found {
            return Err(Refusal::new(StatusCode::NOT_FOUND, refusal).into());
        }
    }
    Ok(())
}

async fn create_item(ctx: Ctx, _: Principal, new: NewItem, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let sent = new.sent;
    linked(change.db(), project, &sent).await?;
    // What is left out takes the default; a null is refused where the schema takes none.
    let unit = match sent.unit {
        Some(None) => return Err(Stop::Forward("a null for a text the schema wants")),
        unit => unit.flatten().unwrap_or_default(),
    };
    let currency = match sent.currency {
        Some(None) => return Err(Stop::Forward("a null for a text the schema wants")),
        currency => currency.flatten().unwrap_or_default(),
    };
    let active = match sent.active {
        Some(None) => return Err(Stop::Forward("a null for a flag the schema wants")),
        active => active.flatten().unwrap_or(true),
    };
    let (cost, cost_as_sent) = sent.cost.flatten().unzip();
    let (reorder, reorder_as_sent) = sent.reorder.flatten().unzip();
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_site_inventory_item (id, project_id, name, sku, unit, boq_position_id, \
         procurement_req_item_id, default_location_id, standard_unit_cost, currency, reorder_point, is_active, \
         metadata, created_at, updated_at) \
         SELECT $1, $2, $3, $4, $5, $6, $7, $8, $9::text::numeric, $10, $11::text::numeric, $12, $13::text::json, \
         t, t FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(project)
    .bind(new.name)
    .bind(sent.sku.flatten())
    .bind(unit)
    .bind(sent.position.flatten())
    .bind(sent.request.flatten())
    .bind(sent.location.flatten())
    .bind(cost)
    .bind(currency)
    .bind(reorder)
    .bind(active)
    .bind(dumps(&Value::Object(new.metadata)))
    .execute(change.db())
    .await
    .map_err(failed)?;
    let mut item: Item = sqlx::query_as(ITEM).bind(&row).bind(project).fetch_one(change.db()).await.map_err(failed)?;
    item.standard_unit_cost = cost_as_sent;
    item.reorder_point = reorder_as_sent;
    let reply = Reply::json(&item)?.created();
    Ok(done(change, reply))
}

struct Changed(Sent);

impl Input for Changed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Sent::read(fields).map(Self)
    }
}

async fn update_item(ctx: Ctx, _: Principal, new: Changed, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let row = ctx.id("item_id")?;
    let sent = new.0;
    let old: Option<Item> =
        sqlx::query_as(HELD).bind(row).bind(project).fetch_optional(change.db()).await.map_err(failed)?;
    let old = old.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Stock item not found in this project"))?;
    linked(change.db(), project, &sent).await?;

    let name = filled(sent.name)?;
    let unit = filled(sent.unit)?;
    let currency = filled(sent.currency)?;
    let active = filled(sent.active)?;
    // Amounts compare by value: 2.0 is 2.00.
    let cost_moved = sent.cost.as_ref().is_some_and(|cost| cost.as_ref().map(|c| c.1) != old.standard_unit_cost);
    if unit.as_ref().is_some_and(|unit| *unit != old.unit) || cost_moved {
        let moved: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_site_inventory_movement WHERE item_id = $1 AND project_id = $2)",
        )
        .bind(row)
        .bind(project)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
        if moved {
            return Err(Stop::Forward("Python words the refusal of a change to a moved item"));
        }
    }

    let mut update = Update::new("oe_site_inventory_item");
    if let Some(name) = name {
        update.set("name", &old.name, name);
    }
    if let Some(sku) = sent.sku {
        update.set("sku", &old.sku, sku);
    }
    if let Some(unit) = unit {
        update.set("unit", &old.unit, unit);
    }
    for (column, link, before) in [
        ("boq_position_id", sent.position, &old.boq_position_id),
        ("procurement_req_item_id", sent.request, &old.procurement_req_item_id),
        ("default_location_id", sent.location, &old.default_location_id),
    ] {
        if let Some(link) = link
            && link.as_deref() != before.as_ref().map(|id| id.0.as_str())
        {
            update.put(column, link, "");
        }
    }
    let mut echoed = (None, None);
    if let Some(cost) = sent.cost {
        if cost_moved {
            update.put("standard_unit_cost", cost.as_ref().map(|c| c.0.clone()), "::text::numeric");
        }
        echoed.0 = Some(cost.map(|c| c.1));
    }
    if let Some(currency) = currency {
        update.set("currency", &old.currency, currency);
    }
    if let Some(reorder) = sent.reorder {
        if reorder.as_ref().map(|r| r.1) != old.reorder_point {
            update.put("reorder_point", reorder.as_ref().map(|r| r.0.clone()), "::text::numeric");
        }
        echoed.1 = Some(reorder.map(|r| r.1));
    }
    if let Some(active) = active {
        update.set("is_active", &old.is_active, active);
    }
    update.run(row, change.db()).await?;
    let mut item: Item = sqlx::query_as(ITEM).bind(row).bind(project).fetch_one(change.db()).await.map_err(failed)?;
    // Python answers with the amount as it was sent, not as the column holds it.
    if let Some(cost) = echoed.0 {
        item.standard_unit_cost = cost;
    }
    if let Some(reorder) = echoed.1 {
        item.reorder_point = reorder;
    }
    let reply = Reply::json(&item)?;
    Ok(done(change, reply))
}

#[cfg(test)]
mod tests {
    use super::exact;

    #[test]
    fn only_amounts_python_echoes_as_sent() {
        for text in ["0", "12", "12.50", "0.0001"] {
            assert_eq!(exact(text).map(|money| money.to_string()).as_deref(), Some(text));
        }
        for text in ["", "007", "1e3", "-1", "+1", "1.", ".5", "1.00001", "123456789012345"] {
            assert!(exact(text).is_none(), "{text}");
        }
    }
}
