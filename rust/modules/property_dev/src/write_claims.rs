//! Warranty claims, and the price matrices of a development.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{amount, id, list, stripped},
    json, new_id,
    num::Num,
    stored::Record,
};
use serde_json::Value;

use crate::{
    allowed,
    common::*,
    of,
    pricing::MATRIX,
    record,
    records::*,
    registers::{CLAIM, in_warranty},
};

const CLAIM_CATEGORIES: [&str; 6] = ["defect", "snag", "service", "structural", "cosmetic", "mep"];
const CLAIM_SEVERITIES: [&str; 3] = ["minor", "major", "critical"];
const CLAIM_STATUSES: [&str; 5] = ["raised", "under_review", "accepted", "rejected", "closed"];
const MATRIX_STATUSES: [&str; 4] = ["draft", "active", "expired", "archived"];
const FACTORS: [&str; 6] = ["floor", "view", "orientation", "corner", "launch_discount", "phase_escalator"];

pub fn declare(module: Module) -> Module {
    let process = "property_dev.process_warranty";
    let owned = "property_dev.owner_scoped_delete";
    module
        .write_body(
            "update_warranty_claim",
            Method::PATCH,
            "/api/v1/property-dev/warranty-claims/{w_id}",
            record(process),
            State::On,
            update_claim,
        )
        .write(
            "delete_warranty_claim",
            Method::DELETE,
            "/api/v1/property-dev/warranty-claims/{w_id}",
            record(owned),
            State::On,
            delete_claim,
        )
        .write(
            "accept_warranty_claim",
            Method::POST,
            "/api/v1/property-dev/warranty/{w_id}/accept",
            record(process),
            State::On,
            |ctx, user, change| step(ctx, user, change, "accepted", Some("accepted_at")),
        )
        .write(
            "reject_warranty_claim",
            Method::POST,
            "/api/v1/property-dev/warranty/{w_id}/reject",
            record(process),
            State::On,
            |ctx, user, change| step(ctx, user, change, "rejected", None),
        )
        .write(
            "close_warranty_claim",
            Method::POST,
            "/api/v1/property-dev/warranty/{w_id}/close",
            record(process),
            State::On,
            |ctx, user, change| step(ctx, user, change, "closed", Some("closed_at")),
        )
        .write_body(
            "create_price_matrix",
            Method::POST,
            "/api/v1/property-dev/price-matrices/",
            Access::Permission("property_dev.create"),
            State::On,
            create_matrix,
        )
        .write_body(
            "update_price_matrix",
            Method::PATCH,
            "/api/v1/property-dev/price-matrices/{matrix_id}",
            record("property_dev.update"),
            State::On,
            update_matrix,
        )
        .write(
            "delete_price_matrix",
            Method::DELETE,
            "/api/v1/property-dev/price-matrices/{matrix_id}",
            record(owned),
            State::On,
            delete_matrix,
        )
}

// Warranty claims.

/// `_WARRANTY_TRANSITIONS`.
fn may_become(current: &str, next: &str) -> bool {
    let allowed: &[&str] = match current {
        "raised" => &["under_review", "accepted", "rejected", "closed"],
        "under_review" => &["accepted", "rejected", "closed"],
        "accepted" | "rejected" => &["closed"],
        _ => &[],
    };
    current == next || allowed.contains(&next)
}

/// The claim in the path, locked, as it is stored.
async fn own_claim<'a>(
    ctx: &'a Ctx,
    user: &Principal,
    change: &mut Change,
) -> Result<(&'a str, WarrantyClaimResponse), Stop> {
    let id = mine_at(ctx, user, "w_id", of::WARRANTY).await?;
    hold(change, lock!("oe_property_dev_warranty_claim"), id).await?;
    Ok((id, stored(change, CLAIM, id).await?))
}

/// Store the change and answer the claim with whether it is within warranty.
async fn answered(mut change: Change, update: Update, id: &str) -> Result<Written, Stop> {
    update.run(id, change.db()).await?;
    let mut row: WarrantyClaimResponse = stored(&mut change, CLAIM, id).await?;
    row.is_in_warranty = in_warranty(&row)?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

async fn step(
    ctx: Ctx,
    user: Principal,
    mut change: Change,
    next: &'static str,
    day: Option<&'static str>,
) -> Result<Written, Stop> {
    let (id, before) = own_claim(&ctx, &user, &mut change).await?;
    if !may_become(&before.status, next) {
        return Err(REFUSED);
    }
    let mut update = Update::new("oe_property_dev_warranty_claim");
    update.put("status", next, "");
    if let Some(column) = day {
        let today: String = change.now().await?.chars().take(10).collect();
        update.put(column, today, "");
    }
    answered(change, update, id).await
}

struct ClaimChange {
    category: Option<String>,
    severity: Option<String>,
    description: Option<String>,
    photos: Option<Vec<String>>,
    status: Option<String>,
    assigned: Option<Option<String>>,
    deadline: Option<Option<String>>,
    handover: Option<Option<String>>,
    resolution: Option<Option<String>>,
    accepted: Option<Option<String>>,
    closed: Option<Option<String>>,
    ticket: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for ClaimChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let photos = list(0, usize::MAX, stripped(0, usize::MAX));
        Ok(Self {
            category: filled(fields.get("category", choice(&CLAIM_CATEGORIES))?)?,
            severity: filled(fields.get("severity", choice(&CLAIM_SEVERITIES))?)?,
            description: filled(fields.get("description", stripped(1, usize::MAX))?)?,
            photos: filled(fields.get("photos", photos)?)?,
            status: filled(fields.get("status", choice(&CLAIM_STATUSES))?)?,
            assigned: fields.get("assigned_to_user_id", id)?.sent(),
            deadline: fields.get("sla_deadline", dated)?.sent(),
            handover: fields.get("handover_id", id)?.sent(),
            resolution: fields.get("resolution_notes", words(usize::MAX))?.sent(),
            accepted: fields.get("accepted_at", dated)?.sent(),
            closed: fields.get("closed_at", dated)?.sent(),
            ticket: fields.get("linked_service_ticket_id", id)?.sent(),
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

async fn update_claim(ctx: Ctx, user: Principal, sent: ClaimChange, mut change: Change) -> Result<Written, Stop> {
    let (id, before) = own_claim(&ctx, &user, &mut change).await?;
    if sent.status.as_deref().is_some_and(|next| !may_become(&before.status, next)) {
        return Err(REFUSED);
    }
    // Python takes any handover. One of another unit is left to it.
    if let Some(Some(handover)) = &sent.handover {
        let of_the_unit: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_property_dev_handover WHERE id = $1 AND plot_id = $2)")
                .bind(handover)
                .bind(&before.plot_id.0)
                .fetch_one(change.db())
                .await?;
        if !of_the_unit {
            return Err(REFUSED);
        }
    }
    let photos = sent.photos.map(|photos| json::dumps(&Value::Array(photos.into_iter().map(Value::String).collect())));
    let mut update = Update::new("oe_property_dev_warranty_claim");
    put(&mut update, "category", sent.category, "");
    put(&mut update, "severity", sent.severity, "");
    put(&mut update, "description", sent.description, "");
    put(&mut update, "photos", photos, "::text::json");
    put(&mut update, "status", sent.status, "");
    put(&mut update, "assigned_to_user_id", sent.assigned, "");
    put(&mut update, "sla_deadline", sent.deadline, "");
    put(&mut update, "handover_id", sent.handover, "");
    put(&mut update, "resolution_notes", sent.resolution, "");
    put(&mut update, "accepted_at", sent.accepted, "");
    put(&mut update, "closed_at", sent.closed, "");
    put(&mut update, "linked_service_ticket_id", sent.ticket, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    answered(change, update, id).await
}

async fn delete_claim(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "w_id", of::WARRANTY).await?;
    let lock = lock!("oe_property_dev_warranty_claim");
    remove(change, lock, "DELETE FROM oe_property_dev_warranty_claim WHERE id = $1", id).await
}

// Price matrices.

/// A `PriceMatrixRule` as it is stored. Its texts are not stripped.
fn rule(value: &Value) -> Option<Value> {
    let sent = value.as_object()?;
    let factor = sent.get("factor_type")?.as_str().filter(|factor| FACTORS.contains(factor))?;
    let condition = match sent.get("condition") {
        None => Record::new(),
        Some(condition) => condition.as_object()?.clone(),
    };
    let multiplier = amount(sent.get("multiplier")?)?;
    // `FiniteDecimal` stops below 1e22.
    let most = Num::new(10u128.pow(22), 0);
    if multiplier.is_negative()
        || !multiplier.compare(Num::ZERO).ok()?.is_gt()
        || !multiplier.compare(most).ok()?.is_lt()
    {
        return None;
    }
    let mut kept = Record::new();
    kept.insert("factor_type".into(), Value::String(factor.to_owned()));
    kept.insert("condition".into(), Value::Object(condition));
    kept.insert("multiplier".into(), Value::String(multiplier.to_string()));
    Some(Value::Object(kept))
}

fn rules_text(rules: Vec<Value>) -> String {
    json::dumps(&Value::Array(rules))
}

struct NewMatrix {
    development: String,
    name: String,
    base: Num,
    currency: String,
    from: String,
    to: Option<String>,
    rules: Vec<Value>,
    status: String,
    version: i32,
    metadata: Record,
}

impl Input for NewMatrix {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let new = Self {
            development: fields.get("development_id", id)?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            base: fields.get("base_price_per_m2", price(15, 2))?.required()?,
            currency: fields.get("currency", capitals(3, 8))?.required()?,
            from: fields.get("effective_from", dated)?.required()?,
            to: fields.get("effective_to", dated)?.optional(),
            rules: fields.get("rules", list(0, usize::MAX, rule))?.or(Vec::new())?,
            status: fields.get("status", choice(&MATRIX_STATUSES))?.or("draft".into())?,
            version: fields.get("version", count(1, i32::MAX))?.or(1)?,
            metadata: fields.get("metadata", meta)?.or(Record::new())?,
        };
        if new.to.as_ref().is_some_and(|to| new.from > *to) {
            return Err(REFUSED);
        }
        Ok(new)
    }
}

async fn create_matrix(ctx: Ctx, user: Principal, new: NewMatrix, mut change: Change) -> Result<Written, Stop> {
    allowed(&ctx, &user, of::DEVELOPMENT, &new.development).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_property_dev_price_matrix (id, created_at, updated_at, development_id, name, \
         base_price_per_m2, currency, effective_from, effective_to, rules, status, version, metadata) \
         SELECT $1, t, t, $2, $3, $4::text::numeric, $5, $6, $7, $8::text::json, $9, $10, $11::text::json \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.development)
    .bind(&new.name)
    .bind(new.base.to_string())
    .bind(&new.currency)
    .bind(&new.from)
    .bind(&new.to)
    .bind(rules_text(new.rules.clone()))
    .bind(&new.status)
    .bind(new.version)
    .bind(dumped(new.metadata.clone()))
    .execute(change.db())
    .await?;
    let mut row: PriceMatrixResponse = stored(&mut change, MATRIX, &id).await?;
    row.base_price_per_m2 = amounted(new.base)?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.ordered_as(&new.rules)?.created();
    Ok(done(change, reply))
}

struct MatrixChange {
    name: Option<String>,
    base: Option<Num>,
    currency: Option<String>,
    from: Option<String>,
    to: Option<Option<String>>,
    rules: Option<Vec<Value>>,
    status: Option<String>,
    version: Option<i32>,
    metadata: Option<Record>,
}

impl Input for MatrixChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", stripped(1, 255))?)?,
            base: filled(fields.get("base_price_per_m2", price(15, 2))?)?,
            currency: filled(fields.get("currency", stripped(3, 8))?)?,
            from: filled(fields.get("effective_from", dated)?)?,
            to: fields.get("effective_to", dated)?.sent(),
            rules: filled(fields.get("rules", list(0, usize::MAX, rule))?)?,
            status: filled(fields.get("status", choice(&MATRIX_STATUSES))?)?,
            version: filled(fields.get("version", count(1, i32::MAX))?)?,
            metadata: filled(fields.get("metadata", meta)?)?,
        })
    }
}

async fn update_matrix(ctx: Ctx, user: Principal, sent: MatrixChange, mut change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "matrix_id", of::PRICE_MATRIX).await?;
    hold(&mut change, lock!("oe_property_dev_price_matrix"), id).await?;
    let before: PriceMatrixResponse = stored(&mut change, MATRIX, id).await?;
    let mut update = Update::new("oe_property_dev_price_matrix");
    put(&mut update, "name", sent.name, "");
    put(&mut update, "base_price_per_m2", text_of(sent.base), "::text::numeric");
    put(&mut update, "currency", sent.currency, "");
    put(&mut update, "effective_from", sent.from, "");
    put(&mut update, "effective_to", sent.to, "");
    put(&mut update, "rules", sent.rules.map(rules_text), "::text::json");
    put(&mut update, "status", sent.status, "");
    put(&mut update, "version", sent.version, "");
    put_meta(&mut update, before.metadata.0, sent.metadata);
    changed::<PriceMatrixResponse>(change, update, MATRIX, id).await
}

async fn delete_matrix(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let id = mine_at(&ctx, &user, "matrix_id", of::PRICE_MATRIX).await?;
    let lock = lock!("oe_property_dev_price_matrix");
    remove(change, lock, "DELETE FROM oe_property_dev_price_matrix WHERE id = $1", id).await
}
