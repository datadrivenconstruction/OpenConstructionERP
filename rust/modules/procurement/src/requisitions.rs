//! What a project's purchase requisitions were set up with, hold, changed and became.

use std::collections::{BTreeMap, HashMap};

use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop, ask, moment,
    num::{Num, Plain},
    projects,
    stored::{Id, alike, failed},
    text,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::orders::missing;

const OTHER: Stop = Stop::Forward("stored settings that Python reads its own way");

#[derive(Serialize)]
struct Step {
    user_id: String,
    name: Option<String>,
    state: &'static str,
    decided_at: Option<String>,
    comment: Option<String>,
    band_from: Option<String>,
    band_currency: Option<String>,
    role: Option<String>,
    can_decide: Option<bool>,
    decide_reason: Option<String>,
}

#[derive(Serialize)]
struct Band {
    from_amount: String,
    approvers: Vec<Step>,
    roles: Vec<String>,
}

#[derive(Serialize)]
struct Bands {
    currency: String,
    bands: Vec<Band>,
}

#[derive(Serialize)]
struct Settings<'a> {
    project_id: &'a str,
    order_owner: String,
    default_approvers: Vec<Step>,
    approval_bands: Option<Bands>,
}

/// A list of people's ids, or of texts, as stored. Nothing stored is an empty list.
fn texts(value: Option<&Value>, people: bool) -> Result<Vec<String>, Stop> {
    match value {
        None | Some(Value::Null) => Ok(Vec::new()),
        Some(Value::Array(list)) => list
            .iter()
            .map(|one| one.as_str().filter(|one| !people || text::is_id(one)).map(str::to_owned).ok_or(OTHER))
            .collect(),
        Some(_) => Err(OTHER),
    }
}

fn parsed(text: Option<&str>) -> Result<Value, Stop> {
    text.map_or(Ok(Value::Null), serde_json::from_str).map_err(|_| OTHER)
}

pub(crate) async fn settings(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let row: Option<(Option<String>, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT order_owner, default_approval_chain::text, approval_bands::text \
         FROM oe_procurement_project_settings WHERE project_id = $1",
    )
    .bind(project)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let (owner, chain, bands) = row.unwrap_or_default();
    let chain = texts(Some(&parsed(chain.as_deref())?), true)?;
    let stored = parsed(bands.as_deref())?;
    let mut listed: Vec<(String, Vec<String>, Vec<String>)> = Vec::new();
    match stored.get("bands") {
        None | Some(Value::Null) => {}
        Some(Value::Array(list)) => {
            for band in list {
                let from = band.get("from_amount").and_then(Value::as_str).ok_or(OTHER)?.to_owned();
                listed.push((from, texts(band.get("approvers"), true)?, texts(band.get("roles"), false)?));
            }
        }
        Some(_) => return Err(OTHER),
    }
    let currency = match stored.get("currency") {
        None | Some(Value::Null) => String::new(),
        Some(Value::String(currency)) => currency.clone(),
        Some(_) => return Err(OTHER),
    };
    let wanted: Vec<&str> =
        chain.iter().chain(listed.iter().flat_map(|(_, people, _)| people)).map(String::as_str).collect();
    let names: Vec<(String, Option<String>)> =
        sqlx::query_as("SELECT id, full_name FROM oe_users_user WHERE id = ANY($1)")
            .bind(wanted)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    let names: HashMap<String, String> =
        names.into_iter().filter_map(|(id, name)| Some((id, name.filter(|name| !name.is_empty())?))).collect();
    let steps = |people: Vec<String>| -> Vec<Step> {
        people
            .into_iter()
            .map(|user_id| Step {
                name: names.get(&user_id).cloned(),
                user_id,
                state: "waiting",
                decided_at: None,
                comment: None,
                band_from: None,
                band_currency: None,
                role: None,
                can_decide: None,
                decide_reason: None,
            })
            .collect()
    };
    let approval_bands = (!listed.is_empty()).then(|| Bands {
        currency,
        bands: listed
            .into_iter()
            .map(|(from_amount, people, roles)| Band { from_amount, approvers: steps(people), roles })
            .collect(),
    });
    Reply::json(&Settings {
        project_id: project,
        order_owner: owner.filter(|owner| owner == "external").unwrap_or_else(|| "ocerp".to_owned()),
        default_approvers: steps(chain),
        approval_bands,
    })
}

#[derive(Serialize)]
struct Held {
    boq_position_id: String,
    resource_key: String,
    unit: String,
    covered_quantity: Plain,
}

#[derive(Serialize)]
struct Coverage<'a> {
    project_id: &'a str,
    sources: Vec<Held>,
}

/// What requisitions from submitted onwards hold per position, resource and unit.
pub(crate) async fn coverage(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let rows: Vec<(String, String, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT s.boq_position_id, s.resource_key, s.unit, s.quantity FROM oe_procurement_req_item_source s \
         JOIN oe_procurement_req_item i ON i.id = s.item_id \
         JOIN oe_procurement_requisition r ON r.id = i.requisition_id \
         WHERE r.project_id = $1 AND r.status IN ('submitted', 'approved', 'ordered', 'received', 'consumed') \
         AND s.boq_position_id IS NOT NULL AND s.resource_key IS NOT NULL",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut held: BTreeMap<(String, String, String), Num> = BTreeMap::new();
    for (position, resource, unit, quantity) in rows {
        let unit = text::py_strip(unit.as_deref().unwrap_or_default()).to_lowercase();
        // What is no finite number counts as nothing.
        let quantity = Num::read(quantity.as_deref().unwrap_or_default())?.unwrap_or(Num::ZERO);
        let sum = held.entry((position, resource, unit)).or_insert(Num::ZERO);
        *sum = sum.plus(quantity)?;
    }
    let sources = held
        .into_iter()
        .map(|((boq_position_id, resource_key, unit), sum)| Held {
            boq_position_id,
            resource_key,
            unit,
            covered_quantity: Plain(sum),
        })
        .collect();
    Reply::json(&Coverage { project_id: project, sources })
}

/// A cursor this server issued: the moment and the id of an entry. Python answers any other.
fn decode(cursor: &str) -> Result<(String, String), Stop> {
    const UNSURE: Stop = Stop::Forward("a cursor that Python reads or refuses");
    let raw = URL_SAFE_NO_PAD.decode(cursor).ok().and_then(|raw| String::from_utf8(raw).ok()).ok_or(UNSURE)?;
    let (stamp, id) = raw.split_once('|').ok_or(UNSURE)?;
    let shaped = |shape: &str| {
        stamp.len() == shape.len()
            && stamp.bytes().zip(shape.bytes()).all(|(c, s)| if s == b'0' { c.is_ascii_digit() } else { c == s })
    };
    let written = shaped("0000-00-00T00:00:00+00:00") || shaped("0000-00-00T00:00:00.000000+00:00");
    let real = written
        && text::day(&stamp[..10]).is_some()
        && &stamp[11..13] < "24"
        && &stamp[14..16] < "60"
        && &stamp[17..19] < "60";
    if !real || !text::is_id(id) {
        return Err(UNSURE);
    }
    Ok((stamp.to_owned(), id.to_owned()))
}

#[derive(FromRow)]
struct Stored {
    id: String,
    stamp: String,
    occurred_at: String,
    requisition_id: String,
    req_number: Option<String>,
    event: String,
    status: String,
    row_version: i32,
    actor_id: Option<String>,
    payload: Option<String>,
}

#[derive(Serialize)]
struct Entry {
    id: String,
    cursor: String,
    occurred_at: String,
    requisition_id: String,
    req_number: Option<String>,
    event: String,
    status: String,
    row_version: i32,
    actor_id: Option<String>,
    payload: Value,
}

#[derive(Serialize)]
struct Feed<'a> {
    items: Vec<Entry>,
    next_cursor: Option<String>,
    settled_before: &'a str,
    has_more: bool,
}

const CHANGES: &str = concat!(
    "SELECT id, replace(to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
     '.000000+00:00', '+00:00') AS stamp, ",
    moment!("created_at"),
    " AS occurred_at, requisition_id, req_number, event, status, row_version, actor_id, payload::text AS payload \
     FROM oe_procurement_req_change WHERE project_id = $1 AND created_at < $2::timestamptz \
     AND ($3::text IS NULL OR requisition_id = $3) \
     AND ($4::text IS NULL OR created_at > $4::timestamptz OR (created_at = $4::timestamptz AND id > $5)) \
     ORDER BY created_at, id LIMIT $6"
);

pub(crate) async fn feed(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let after = ask::text(&ctx, "after", 0, 200)?;
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(100);
    let settle = ask::whole(&ctx, "settle_seconds", 0, 600)?.unwrap_or(5);
    let requisition = ask::id(&ctx, "requisition_id")?;
    let from = after.filter(|after| !after.is_empty()).map(decode).transpose()?;
    let (stamp, last) = from.unzip();
    let horizon: String = sqlx::query_scalar(concat!(
        "SELECT ",
        moment!("h"),
        " FROM (SELECT clock_timestamp() - $1::bigint * interval '1 second' AS h) x"
    ))
    .bind(settle)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut rows: Vec<Stored> = sqlx::query_as(CHANGES)
        .bind(project)
        .bind(horizon.as_str())
        .bind(requisition)
        .bind(stamp)
        .bind(last)
        .bind(limit + 1)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let most = usize::try_from(limit).unwrap_or(usize::MAX);
    let has_more = rows.len() > most;
    rows.truncate(most);
    let items = rows
        .into_iter()
        .map(|row| {
            let payload = match parsed(row.payload.as_deref())? {
                Value::Null => Value::Object(serde_json::Map::new()),
                payload @ Value::Object(_) if alike(&payload) => payload,
                _ => return Err(OTHER),
            };
            Ok(Entry {
                cursor: URL_SAFE_NO_PAD.encode(format!("{}|{}", row.stamp, row.id)),
                id: row.id,
                occurred_at: row.occurred_at,
                requisition_id: row.requisition_id,
                req_number: row.req_number,
                event: row.event,
                status: row.status,
                row_version: row.row_version,
                actor_id: row.actor_id,
                payload,
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    let next_cursor = items.last().map(|item| item.cursor.clone()).or_else(|| after.map(str::to_owned));
    Reply::json(&Feed { items, next_cursor, settled_before: &horizon, has_more })
}

#[derive(FromRow)]
struct Fed {
    requisition_id: String,
    req_number: Option<String>,
    requisition_status: String,
    requisition_item_id: String,
    description: String,
    line_unit: Option<String>,
    quantity_requested: String,
    quantity_ordered: String,
    resource_key: Option<String>,
    source_quantity: String,
    source_unit: Option<String>,
}

#[derive(FromRow, Serialize, Clone)]
struct OrderLine {
    po_id: String,
    po_number: Option<String>,
    po_status: Option<String>,
    po_item_id: String,
    quantity: String,
    unit: Option<String>,
    po_delivery_date: Option<String>,
    supplier_confirmed_delivery_date: Option<String>,
    #[serde(skip)]
    requisition_item_id: String,
}

#[derive(Serialize)]
struct Traced {
    requisition_id: String,
    req_number: Option<String>,
    requisition_status: String,
    requisition_item_id: String,
    description: String,
    line_unit: Option<String>,
    quantity_requested: String,
    quantity_ordered: String,
    resource_key: Option<String>,
    source_quantity: String,
    source_unit: Option<String>,
    purchase_orders: Vec<OrderLine>,
}

#[derive(Serialize)]
struct OfPosition<'a> {
    boq_position_id: &'a str,
    items: Vec<Traced>,
}

pub(crate) async fn trace_position(ctx: Ctx, user: Principal) -> Outcome {
    let position = ctx.id("boq_position_id")?;
    let project = ctx.project()?;
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    let rows: Vec<Fed> = sqlx::query_as(
        "SELECT r.id AS requisition_id, r.req_number, r.status AS requisition_status, i.id AS requisition_item_id, \
         i.description, i.unit AS line_unit, i.quantity_requested, i.quantity_ordered, s.resource_key, \
         s.quantity AS source_quantity, s.unit AS source_unit FROM oe_procurement_req_item_source s \
         JOIN oe_procurement_req_item i ON i.id = s.item_id \
         JOIN oe_procurement_requisition r ON r.id = i.requisition_id \
         WHERE s.boq_position_id = $1 AND r.project_id = $2 \
         ORDER BY r.created_at, r.id, i.sort_order, s.sort_order",
    )
    .bind(position)
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let lines: Vec<&str> = rows.iter().map(|row| row.requisition_item_id.as_str()).collect();
    let orders: Vec<OrderLine> = sqlx::query_as(
        "SELECT l.po_id, o.po_number, o.status AS po_status, l.id AS po_item_id, l.quantity, l.unit, \
         o.delivery_date AS po_delivery_date, o.supplier_confirmed_delivery_date, l.requisition_item_id \
         FROM oe_procurement_po_item l JOIN oe_procurement_po o ON o.id = l.po_id \
         WHERE l.requisition_item_id = ANY($1) ORDER BY o.created_at, l.sort_order",
    )
    .bind(lines)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let items = rows
        .into_iter()
        .map(|row| Traced {
            purchase_orders: orders
                .iter()
                .filter(|order| order.requisition_item_id == row.requisition_item_id)
                .cloned()
                .collect(),
            requisition_id: row.requisition_id,
            req_number: row.req_number,
            requisition_status: row.requisition_status,
            requisition_item_id: row.requisition_item_id,
            description: row.description,
            line_unit: row.line_unit,
            quantity_requested: row.quantity_requested,
            quantity_ordered: row.quantity_ordered,
            resource_key: row.resource_key,
            source_quantity: row.source_quantity,
            source_unit: row.source_unit,
        })
        .collect();
    Reply::json(&OfPosition { boq_position_id: position, items })
}

#[derive(FromRow)]
struct Source {
    item_id: String,
    boq_position_id: Option<String>,
    position_ordinal: Option<String>,
    position_description: Option<String>,
    resource_key: Option<String>,
    quantity: String,
    unit: Option<String>,
}

#[derive(Serialize)]
struct Behind {
    boq_position_id: Option<String>,
    position_ordinal: Option<String>,
    position_description: Option<String>,
    resource_key: Option<String>,
    quantity: String,
    unit: Option<String>,
}

#[derive(FromRow)]
struct Ordered {
    po_item_id: String,
    description: String,
    quantity: String,
    unit: Option<String>,
    requisition_item_id: Option<String>,
    requisition_id: Option<String>,
}

#[derive(Serialize)]
struct Line {
    po_item_id: String,
    description: String,
    quantity: String,
    unit: Option<String>,
    requisition_item_id: Option<String>,
    requisition_id: Option<String>,
    req_number: Option<String>,
    sources: Vec<Behind>,
}

#[derive(FromRow, Serialize)]
struct Requisition {
    id: String,
    req_number: Option<String>,
    status: String,
    title: Option<String>,
}

#[derive(Serialize)]
struct OfOrder<'a> {
    po_id: &'a str,
    po_number: Option<String>,
    po_status: Option<String>,
    requisitions: Vec<Requisition>,
    lines: Vec<Line>,
}

pub(crate) async fn trace_order(ctx: Ctx, user: Principal) -> Outcome {
    let order = ctx.id("po_id")?;
    let found: Option<(Id, Option<String>, Option<String>)> =
        sqlx::query_as("SELECT project_id, po_number, status FROM oe_procurement_po WHERE id = $1")
            .bind(order)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let (project, po_number, po_status) = found.ok_or_else(missing)?;
    projects::check(&ctx.pool, &project.0, &user, Rule::Shared).await?;
    let ordered: Vec<Ordered> = sqlx::query_as(
        "SELECT l.id AS po_item_id, l.description, l.quantity, l.unit, l.requisition_item_id, i.requisition_id \
         FROM oe_procurement_po_item l LEFT JOIN oe_procurement_req_item i ON i.id = l.requisition_item_id \
         WHERE l.po_id = $1 ORDER BY l.sort_order",
    )
    .bind(order)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let linked: Vec<&str> = ordered.iter().filter_map(|line| line.requisition_id.as_deref()).collect();
    let requisitions: Vec<Requisition> = sqlx::query_as(
        "SELECT id, req_number, status, title FROM oe_procurement_requisition \
         WHERE po_id = $1 OR id = ANY($2) ORDER BY req_number, id",
    )
    .bind(order)
    .bind(linked)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let items: Vec<&str> = ordered.iter().filter_map(|line| line.requisition_item_id.as_deref()).collect();
    let sources: Vec<Source> = sqlx::query_as(
        "SELECT s.item_id, s.boq_position_id, p.ordinal AS position_ordinal, p.description AS position_description, \
         s.resource_key, s.quantity, s.unit FROM oe_procurement_req_item_source s \
         LEFT JOIN oe_boq_position p ON p.id = s.boq_position_id WHERE s.item_id = ANY($1) ORDER BY s.sort_order",
    )
    .bind(items)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let lines = ordered
        .into_iter()
        .map(|line| {
            let held = line.requisition_id.as_ref().and(line.requisition_item_id.as_ref());
            let of_line = sources.iter().filter(|source| held == Some(&source.item_id));
            Line {
                req_number: requisitions
                    .iter()
                    .find(|requisition| line.requisition_id.as_ref() == Some(&requisition.id))
                    .and_then(|requisition| requisition.req_number.clone()),
                sources: of_line
                    .map(|source| Behind {
                        boq_position_id: source.boq_position_id.clone(),
                        position_ordinal: source.position_ordinal.clone(),
                        position_description: source.position_description.clone(),
                        resource_key: source.resource_key.clone(),
                        quantity: source.quantity.clone(),
                        unit: source.unit.clone(),
                    })
                    .collect(),
                po_item_id: line.po_item_id,
                description: line.description,
                quantity: line.quantity,
                unit: line.unit,
                requisition_item_id: line.requisition_item_id,
                requisition_id: line.requisition_id,
            }
        })
        .collect();
    Reply::json(&OfOrder { po_id: order, po_number, po_status, requisitions, lines })
}
