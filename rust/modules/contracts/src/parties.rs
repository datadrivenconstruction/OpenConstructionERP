//! The party register of a contract. A contract with a signing session is left to Python, which
//! locks a sealed one and re-hashes an open one.

use oe_core::{
    Change, Ctx, Fields, Input, Principal, Reply, Stop, Update, Written,
    body::{flag, id, stripped},
    json, new_id,
    stored::{Record, failed},
};
use serde_json::Value;

use crate::{
    records::Party,
    resolve,
    write::{choice, created, locked, may_change, meta, new_meta, put, same_contract, stored},
};

const PARTIES: &str = "oe_contracts_party";
const ROLES: [&str; 8] =
    ["employer", "contractor", "subcontractor", "consultant", "architect", "engineer", "guarantor", "other"];
const TYPES: [&str; 4] = ["contact", "subcontractor", "user", "external"];

async fn unsigned(change: &mut Change, contract: &str) -> Result<(), Stop> {
    let signing: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_signing_session WHERE document_ref = 'contract:' || $1)")
            .bind(contract)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    if signing { Err(Stop::Forward("a contract that collects signatures")) } else { Ok(()) }
}

async fn contract_of(change: &mut Change, id: &str) -> Result<String, Stop> {
    let contract: String = sqlx::query_scalar("SELECT contract_id FROM oe_contracts_party WHERE id = $1")
        .bind(id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    Ok(contract)
}

pub struct NewParty {
    contract: String,
    role: String,
    kind: String,
    party: Option<String>,
    name: String,
    primary: bool,
    details: Record,
    metadata: Record,
}

impl Input for NewParty {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            contract: fields.get("contract_id", id)?.required()?,
            role: fields.get("party_role", choice(&ROLES))?.or("other".into())?,
            kind: fields.get("party_type", choice(&TYPES))?.or("external".into())?,
            party: fields.get("party_id", id)?.optional(),
            name: fields.get("display_name", stripped(0, 500))?.or(String::new())?,
            primary: fields.get("is_primary", flag)?.or(false)?,
            details: fields.get("contact_details", meta)?.or(Record::new())?,
            metadata: new_meta(fields)?,
        })
    }
}

pub async fn create(ctx: Ctx, user: Principal, new: NewParty, mut change: Change) -> Result<Written, Stop> {
    same_contract(&ctx, &new.contract)?;
    may_change(&ctx, &user, &mut change, &new.contract).await?;
    unsigned(&mut change, &new.contract).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_contracts_party (id, created_at, updated_at, contract_id, party_role, party_type, party_id, \
         display_name, is_primary, contact_details, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8::text::json, $9::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.contract)
    .bind(&new.role)
    .bind(&new.kind)
    .bind(&new.party)
    .bind(&new.name)
    .bind(new.primary)
    .bind(json::dumps(&Value::Object(new.details.clone())))
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await?;
    let mut row: Party = stored(&mut change, crate::PARTY, &id).await?;
    // The stored order of the keys is the database's; the answer keeps the sent one.
    row.contact_details.0 = new.details;
    row.metadata.0 = new.metadata;
    created(change, &resolve(row))
}

pub struct PartyChange {
    role: Option<String>,
    kind: Option<String>,
    party: Option<String>,
    name: Option<String>,
    primary: Option<bool>,
    details: Option<Record>,
    metadata: Option<Record>,
}

impl Input for PartyChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let metadata = fields.get("metadata", meta)?.sent();
        // Python answers a `metadata` of null in its own way.
        if matches!(metadata, Some(None)) {
            return Err(Stop::Forward("a metadata of null"));
        }
        Ok(Self {
            role: fields.get("party_role", choice(&ROLES))?.optional(),
            kind: fields.get("party_type", choice(&TYPES))?.optional(),
            party: fields.get("party_id", id)?.optional(),
            name: fields.get("display_name", stripped(0, 500))?.optional(),
            primary: fields.get("is_primary", flag)?.optional(),
            details: fields.get("contact_details", meta)?.optional(),
            metadata: metadata.flatten(),
        })
    }
}

pub async fn update(ctx: Ctx, user: Principal, sent: PartyChange, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, PARTIES, "party_id").await?;
    let contract = contract_of(&mut change, &id).await?;
    unsigned(&mut change, &contract).await?;
    let row: Party = stored(&mut change, crate::PARTY, &id).await?;
    let mut update = Update::new(PARTIES);
    put(&mut update, "party_role", sent.role, "");
    put(&mut update, "party_type", sent.kind, "");
    put(&mut update, "party_id", sent.party, "");
    put(&mut update, "display_name", sent.name, "");
    put(&mut update, "is_primary", sent.primary, "");
    put(&mut update, "contact_details", sent.details.map(|d| json::dumps(&Value::Object(d))), "::text::json");
    if let Some(sent) = sent.metadata {
        let mut merged = row.metadata.0;
        merged.extend(sent);
        update.put("metadata", json::dumps(&Value::Object(merged)), "::text::json");
    }
    update.run(&id, change.db()).await?;
    let row: Party = stored(&mut change, crate::PARTY, &id).await?;
    let reply = Reply::json(&resolve(row))?;
    Ok(crate::write::done(change, reply))
}

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, PARTIES, "party_id").await?;
    let contract = contract_of(&mut change, &id).await?;
    unsigned(&mut change, &contract).await?;
    crate::write::remove(&mut change, PARTIES, &id).await?;
    Ok(crate::write::done(change, Reply::nothing()))
}
