//! The writes that tell the other modules: a snag found, money matched with the bank, prices put in force.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Written,
    body::{id, stripped},
    new_id,
    num::Num,
    stored::Record,
};
use serde_json::{Value, json};

use crate::{allowed, common::*, money::TRANSACTION, of, pricing::MATRIX, record, records::*, registers::SNAG};

const CATEGORIES: [&str; 10] = [
    "cosmetic",
    "functional",
    "structural",
    "mechanical",
    "electrical",
    "plumbing",
    "finishing",
    "exterior",
    "general",
    "safety",
];
const SEVERITIES: [&str; 4] = ["cosmetic", "minor", "major", "safety"];
const STATUSES: [&str; 4] = ["open", "in_progress", "fixed", "wont_fix"];
const BUYER: &str = "SELECT EXISTS (SELECT 1 FROM oe_property_dev_buyer WHERE id = $1)";
const PRICES: &str = concat!("SELECT ", price_list_response!(), "FROM oe_property_dev_price_list t WHERE t.id = $1");

pub fn declare(module: Module) -> Module {
    module
        .write_body(
            "create_snag",
            Method::POST,
            "/api/v1/property-dev/snags/",
            Access::Permission("property_dev.handover"),
            State::On,
            create_snag,
        )
        .write_body(
            "reconcile_escrow_transaction",
            Method::POST,
            "/api/v1/property-dev/escrow-transactions/{tx_id}/reconcile",
            record("property_dev.escrow.reconcile"),
            State::On,
            reconcile,
        )
        .write(
            "activate_price_matrix",
            Method::POST,
            "/api/v1/property-dev/price-matrices/{matrix_id}/activate",
            record("property_dev.price_matrix.activate"),
            State::On,
            activate_matrix,
        )
        .write(
            "activate_price_list",
            Method::POST,
            "/api/v1/property-dev/price-lists/{price_list_id}/activate/",
            record("property_dev.contract_buyer"),
            State::On,
            activate_list,
        )
}

fn told(change: Change, reply: Reply, name: &'static str, object: String, data: Value) -> Written {
    let history = History::Silent("Python logs no activity for these records");
    change.done(reply, history, Events::Send(vec![Event { name, source_module: "property_dev", object, data }]))
}

struct NewSnag {
    handover: String,
    buyer: Option<String>,
    category: String,
    location: Option<String>,
    severity: String,
    description: String,
    status: String,
    reported: Option<String>,
    cost: Option<Num>,
    metadata: Record,
}

impl Input for NewSnag {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            handover: fields.get("handover_id", id)?.required()?,
            buyer: fields.get("buyer_id", id)?.optional(),
            category: fields.get("category", choice(&CATEGORIES))?.or("general".to_owned())?,
            location: fields.get("location_in_plot", words(255))?.optional(),
            severity: fields.get("severity", choice(&SEVERITIES))?.or("minor".to_owned())?,
            description: fields.get("description", stripped(1, usize::MAX))?.required()?,
            status: fields.get("status", choice(&STATUSES))?.or("open".to_owned())?,
            reported: fields.get("reported_at", dated)?.optional(),
            cost: filled(fields.get("cost_impact", price(18, 2))?)?,
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        })
    }
}

async fn create_snag(ctx: Ctx, user: Principal, new: NewSnag, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::HANDOVER, &new.handover).await?;
    if let Some(buyer) = &new.buyer
        && !says(&mut change, BUYER, buyer).await?
    {
        return Err(Stop::Forward("a buyer that is not on file, which Python fails on"));
    }
    let reported = match new.reported {
        Some(day) => day,
        None => change.now().await?.chars().take(10).collect(),
    };
    let cost = new.cost.unwrap_or(Num::new(0, 0));
    let key = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_snag (id, created_at, updated_at, handover_id, buyer_id, category, \
         location_in_plot, severity, description, status, reported_at, cost_impact, photos, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10::text::numeric, '[]'::json, $11::text::json \
         FROM clock_timestamp() t",
    )
    .bind(&key)
    .bind(&new.handover)
    .bind(&new.buyer)
    .bind(&new.category)
    .bind(&new.location)
    .bind(&new.severity)
    .bind(&new.description)
    .bind(&new.status)
    .bind(&reported)
    .bind(cost.to_string())
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let mut row: SnagResponse = stored(&mut change, SNAG, &key).await?;
    // Python answers with the digits that were sent, not with the column's.
    row.cost_impact = amounted(cost)?;
    let data = json!({
        "snag_id": key,
        "handover_id": new.handover,
        "buyer_id": new.buyer,
        "category": new.category,
        "severity": new.severity,
        "description": new.description.chars().take(200).collect::<String>(),
        "cost_impact": cost.to_string(),
    });
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(told(change, reply, "property_dev.snag.created", format!("snag:{key}"), data))
}

struct Matched(String);

impl Input for Matched {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("bank_reference", stripped(1, 255))?.required()?))
    }
}

async fn reconcile(
    ctx: Ctx,
    user: Principal,
    Matched(reference): Matched,
    mut change: Change,
) -> Result<Written, Stop> {
    let key = mine_at(&ctx, &user, "tx_id", of::ESCROW_TRANSACTION).await?;
    hold(&mut change, lock!("oe_property_dev_escrow_transaction"), key).await?;
    let before: EscrowTransactionResponse = stored(&mut change, TRANSACTION, key).await?;
    match before.reconciliation_state.as_str() {
        "matched" => {
            let reply = Reply::json(&before)?;
            return Ok(done(change, reply));
        }
        "unreconciled" | "disputed" => {}
        _ => return Err(Stop::Forward("a state Python refuses to match from")),
    }
    sqlx::query(
        "UPDATE oe_property_dev_escrow_transaction SET reconciliation_state = 'matched', bank_reference = $2, \
         reconciled_at = clock_timestamp(), reconciled_by_user_id = $3, updated_at = now() WHERE id = $1",
    )
    .bind(key)
    .bind(&reference)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let row: EscrowTransactionResponse = stored(&mut change, TRANSACTION, key).await?;
    let data = json!({"transaction_id": key, "bank_reference": reference, "reconciled_by_user_id": user.id});
    let reply = Reply::json(&row)?;
    let object = format!("escrow_transaction:{key}");
    Ok(told(change, reply, "property_dev.escrow.transaction.reconciled", object, data))
}

async fn activate_matrix(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let key = mine_at(&ctx, &user, "matrix_id", of::PRICE_MATRIX).await?;
    hold(&mut change, lock!("oe_property_dev_price_matrix"), key).await?;
    let before: PriceMatrixResponse = stored(&mut change, MATRIX, key).await?;
    if before.status == "active" {
        let reply = Reply::json(&before)?;
        return Ok(done(change, reply));
    }
    sqlx::query("UPDATE oe_property_dev_price_matrix SET status = 'active', updated_at = now() WHERE id = $1")
        .bind(key)
        .execute(change.db())
        .await?;
    let row: PriceMatrixResponse = stored(&mut change, MATRIX, key).await?;
    let data = json!({
        "matrix_id": key,
        "development_id": row.development_id,
        "version": row.version,
        "effective_from": row.effective_from,
    });
    let reply = Reply::json(&row)?;
    Ok(told(change, reply, "property_dev.price_matrix.activated", format!("price_matrix:{key}"), data))
}

async fn activate_list(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let key = mine_at(&ctx, &user, "price_list_id", of::PRICE_LIST).await?;
    hold(&mut change, lock!("oe_property_dev_price_list"), key).await?;
    let before: PriceListResponse = stored(&mut change, PRICES, key).await?;
    match before.status.as_str() {
        "active" => {
            let reply = Reply::json(&before)?;
            return Ok(done(change, reply));
        }
        "superseded" => return Err(Stop::Forward("Python refuses to activate a superseded list")),
        _ => {}
    }
    // The one in force of the same development gives way.
    sqlx::query(
        "UPDATE oe_property_dev_price_list SET status = 'superseded', updated_at = now() \
         WHERE development_id = (SELECT development_id FROM oe_property_dev_price_list WHERE id = $1) \
         AND status = 'active' AND id <> $1",
    )
    .bind(key)
    .execute(change.db())
    .await?;
    sqlx::query("UPDATE oe_property_dev_price_list SET status = 'active', updated_at = now() WHERE id = $1")
        .bind(key)
        .execute(change.db())
        .await?;
    let row: PriceListResponse = stored(&mut change, PRICES, key).await?;
    let data = json!({"price_list_id": key, "development_id": row.development_id});
    let reply = Reply::json(&row)?;
    Ok(told(change, reply, "property_dev.price_list.activated", format!("price_list:{key}"), data))
}
