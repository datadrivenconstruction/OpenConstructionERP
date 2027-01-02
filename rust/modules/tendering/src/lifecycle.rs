//! A package is raised, changed and cancelled, gets a bid, and is sealed and opened.

use http::StatusCode;
use oe_core::{
    Audit, Change, Ctx, Event, Events, Field, History, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{self, Fields, Input},
    json::{dumps, truthy},
    moment, new_id, projects,
    stored::{self, failed},
};
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::{
    mirror,
    package_reads::{StoredBid, bid, select_bid, select_bids},
    packages::{Package, Row, object, sealed_deadline, select_packages},
    staff::sealed_view,
    write::{Held, bid_of, held, refused},
};

type Meta = Map<String, Value>;

fn event(name: &'static str, package: &str, data: Value) -> Event {
    Event { name, source_module: "oe_tendering", object: format!("tender_package:{package}"), data }
}

fn silent() -> History {
    History::Silent("Python writes no history here")
}

fn alike(meta: Meta) -> Result<String, Stop> {
    let value = Value::Object(meta);
    if !stored::alike(&value) {
        return Err(Stop::Forward("a number Python writes another way"));
    }
    Ok(dumps(&value))
}

async fn isoformat(change: &mut Change) -> Result<String, Stop> {
    Ok(change.now().await?.replace('Z', "+00:00"))
}

/// `written` is what the write set: Python answers with its own key order, the column has another.
async fn package_reply(db: &mut PgConnection, id: &str, written: Option<Meta>) -> Result<Reply, Stop> {
    let row: Row =
        sqlx::query_as(concat!(select_packages!(), "WHERE p.id = $1")).bind(id).fetch_one(db).await.map_err(failed)?;
    let mut package = Package::new(row)?;
    if let Some(written) = written {
        package.metadata = written;
    }
    Reply::json(&package)
}

// ── Create ──

pub(crate) struct NewPackage {
    project: String,
    boq: Option<String>,
    name: String,
    description: String,
    deadline: Option<String>,
    metadata: Meta,
}

impl Input for NewPackage {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", body::id)?.required()?,
            boq: fields.get("boq_id", body::id)?.optional(),
            name: fields.get("name", body::stripped(1, 255))?.required()?,
            description: fields.get("description", body::stripped(0, usize::MAX))?.or(String::new())?,
            deadline: fields.get("deadline", body::stripped(0, 100))?.optional(),
            metadata: fields.get("metadata", body::record)?.or(Map::new())?,
        })
    }
}

pub(crate) async fn create_package(
    ctx: Ctx,
    user: Principal,
    new: NewPackage,
    mut change: Change,
) -> Result<Written, Stop> {
    projects::check(&ctx.pool, &new.project, &user, Rule::Shared).await?;
    if let Some(boq) = &new.boq {
        let there: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_boq_boq WHERE id = $1)")
            .bind(boq)
            .fetch_one(change.db())
            .await?;
        if !there {
            return Err(Stop::Forward("a bill that is not there"));
        }
    }
    let mut metadata = Map::new();
    metadata.insert("insurance_required".into(), true.into());
    metadata.extend(new.metadata);
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_tendering_package (id, created_at, updated_at, project_id, boq_id, name, description, \
         status, deadline, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, 'draft', $6, $7::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.boq)
    .bind(&new.name)
    .bind(&new.description)
    .bind(&new.deadline)
    .bind(alike(metadata.clone())?)
    .execute(change.db())
    .await?;
    mirror::refresh(change.db(), &id).await?;
    let data = json!({
        "package_id": id, "project_id": new.project, "boq_id": new.boq, "name": new.name, "deadline": new.deadline,
    });
    let sent = vec![event("tendering.package.created", &id, data)];
    let reply = package_reply(change.db(), &id, Some(metadata)).await?.created();
    Ok(change.done(reply, silent(), Events::Send(sent)))
}

// ── Change ──

pub(crate) struct Patch {
    name: Option<String>,
    description: Option<String>,
    status: Option<String>,
    deadline: Field<String>,
    metadata: Option<Meta>,
    insurance: Option<bool>,
}

/// A field that may be missing but whose `null` is Python's.
fn present<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Absent => Ok(None),
        other => other.required().map(Some),
    }
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("budget_override", |value| Some(value.clone()))? != Field::Absent
            || fields.get("resource_scope", |value| Some(value.clone()))? != Field::Absent
        {
            return Err(Stop::Forward("a budget or scope, which Python folds in"));
        }
        let states = ["draft", "issued", "collecting", "evaluating", "awarded", "closed"];
        Ok(Self {
            name: present(fields.get("name", body::stripped(1, 255))?)?,
            description: present(fields.get("description", body::stripped(0, usize::MAX))?)?,
            status: present(fields.get("status", body::one_of(&states))?)?,
            deadline: fields.get("deadline", body::stripped(0, 100))?,
            metadata: present(fields.get("metadata", body::record)?)?,
            insurance: fields.get("insurance_required", body::flag)?.optional(),
        })
    }
}

fn may_become(from: &str, to: &str) -> bool {
    let allowed: &[&str] = match from {
        "draft" => &["issued", "closed"],
        "issued" => &["collecting", "closed"],
        "collecting" => &["evaluating", "closed"],
        "evaluating" => &["awarded", "closed"],
        "awarded" => &["closed"],
        _ => &[],
    };
    allowed.contains(&to)
}

pub(crate) async fn update_package(
    ctx: Ctx,
    user: Principal,
    patch: Patch,
    mut change: Change,
) -> Result<Written, Stop> {
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    let deadline = patch.deadline.sent();
    if deadline.as_ref().is_some_and(|new| *new != package.deadline) {
        let sealed: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_tendering_sealing WHERE package_id = $1)")
                .bind(&package.id)
                .fetch_one(change.db())
                .await?;
        if sealed {
            return Err(Stop::Forward("the deadline of a sealed package"));
        }
    }
    let old = object(&package.metadata)?;
    let mut incoming = patch.metadata;
    if let Some(insurance) = patch.insurance {
        incoming.get_or_insert_default().insert("insurance_required".into(), insurance.into());
    }
    let mut metadata = incoming.map(|incoming| {
        let mut merged = old.clone();
        merged.extend(incoming);
        merged
    });
    let mut status = patch.status;
    if let Some(new) = &status {
        if new == "awarded" && ["collecting", "evaluating"].contains(&package.status.as_str()) {
            return Err(refused(
                StatusCode::CONFLICT,
                "A package is awarded by applying the winning bid, which records the winner and writes its \
                 rates into the BOQ. Use apply-winner instead of changing the status.",
            ));
        }
        if *new == package.status {
            status = None;
        } else if !may_become(&package.status, new) {
            let detail = format!("Illegal package transition: '{}' → '{new}'", package.status);
            return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
        } else {
            let stamp = match new.as_str() {
                "issued" => Some("issued_at"),
                "closed" => Some("closed_at"),
                "awarded" => Some("awarded_at"),
                _ => None,
            };
            if let Some(stamp) = stamp.filter(|stamp| !old.contains_key(*stamp)) {
                let mut stamped = old.clone();
                stamped.insert(stamp.into(), isoformat(&mut change).await?.into());
                stamped.extend(metadata.unwrap_or_default());
                metadata = Some(stamped);
            }
        }
    }
    let mut fields = Vec::new();
    let named = [
        ("name", patch.name.is_some()),
        ("description", patch.description.is_some()),
        ("status", status.is_some()),
        ("deadline", deadline.is_some()),
        ("metadata_", metadata.is_some()),
    ];
    fields.extend(named.into_iter().filter_map(|(name, set)| set.then_some(name)));
    if fields.is_empty() {
        let reply = package_reply(change.db(), &package.id, None).await?;
        return Ok(change.done(reply, silent(), Events::Silent("nothing changed")));
    }
    let stored = metadata.clone().map(alike).transpose()?;
    sqlx::query(
        "UPDATE oe_tendering_package SET name = coalesce($2, name), description = coalesce($3, description), \
         status = coalesce($4, status), deadline = CASE WHEN $5 THEN $6 ELSE deadline END, \
         metadata = coalesce($7::text::json, metadata::json), updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&package.id)
    .bind(&patch.name)
    .bind(&patch.description)
    .bind(&status)
    .bind(deadline.is_some())
    .bind(deadline.flatten())
    .bind(stored)
    .execute(change.db())
    .await?;
    mirror::refresh(change.db(), &package.id).await?;
    let data = json!({"package_id": package.id, "updated_fields": fields});
    let sent = vec![event("tendering.package.updated", &package.id, data)];
    let reply = package_reply(change.db(), &package.id, metadata).await?;
    Ok(change.done(reply, silent(), Events::Send(sent)))
}

// ── Cancel ──

pub(crate) struct Reason(String);

impl Input for Reason {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("reason", body::stripped(0, 2000))?.or(String::new())?))
    }
}

pub(crate) async fn cancel_package(
    ctx: Ctx,
    user: Principal,
    reason: Reason,
    mut change: Change,
) -> Result<Written, Stop> {
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    if ["awarded", "closed"].contains(&package.status.as_str()) {
        let detail = json!({"code": "package_decided", "status": package.status});
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let mut meta = object(&package.metadata)?;
    let now = isoformat(&mut change).await?;
    let closed = meta.get("closed_at").filter(|at| truthy(at)).cloned().unwrap_or_else(|| now.clone().into());
    meta.insert("cancelled_at".into(), now.into());
    meta.insert("cancelled_by".into(), user.id.clone().into());
    meta.insert("cancel_reason".into(), reason.0.clone().into());
    meta.insert("closed_at".into(), closed);
    sqlx::query(
        "UPDATE oe_tendering_package SET status = 'closed', metadata = $2::text::json, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&package.id)
    .bind(alike(meta.clone())?)
    .execute(change.db())
    .await?;
    mirror::refresh(change.db(), &package.id).await?;
    let data = json!({"package_id": package.id, "project_id": package.project_id, "reason": reason.0});
    let sent = vec![event("tendering.package.cancelled", &package.id, data)];
    let reply = package_reply(change.db(), &package.id, Some(meta)).await?;
    Ok(change.done(reply, silent(), Events::Send(sent)))
}

// ── A bid entered by the buyer ──

pub(crate) struct NewBid {
    company: String,
    email: String,
    total: String,
    currency: String,
    submitted_at: Option<String>,
    status: String,
    notes: String,
    metadata: Meta,
}

/// `_finite_total` of the plain spellings; another one is Python's to judge.
fn plain_total(text: &str) -> bool {
    let digits = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
    let (whole, part) = text.split_once('.').unwrap_or((text, "0"));
    digits(whole) && digits(part) && whole.len() <= 20
}

/// `^[^\s@]+@[^\s@]+\.[^\s@]+$`
pub(crate) fn is_email(text: &str) -> bool {
    let Some((name, host)) = text.split_once('@') else { return false };
    let dotted = host.char_indices().any(|(at, mark)| mark == '.' && at > 0 && at + 1 < host.len());
    !name.is_empty() && !host.contains('@') && dotted && !text.contains(char::is_whitespace)
}

impl Input for NewBid {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if !fields.get("line_items", |value| value.as_array().cloned())?.or(Vec::new())?.is_empty() {
            return Err(Stop::Forward("priced lines, which Python writes"));
        }
        let states = ["pending", "submitted", "accepted", "rejected"];
        let email = fields.get("contact_email", body::stripped(0, 255))?.or(String::new())?;
        if !email.is_empty() && !is_email(&email) {
            return Err(Stop::Forward("an address Python refuses"));
        }
        let mut total = fields.get("total_amount", body::stripped(0, 50))?.or("0".to_owned())?;
        if total.is_empty() {
            "0".clone_into(&mut total);
        }
        if !plain_total(&total) {
            return Err(Stop::Forward("a total written in another way"));
        }
        Ok(Self {
            company: fields.get("company_name", body::stripped(1, 255))?.required()?,
            email,
            total,
            currency: fields.get("currency", body::stripped(0, 10))?.or(String::new())?.to_uppercase(),
            submitted_at: fields.get("submitted_at", body::stripped(0, 20))?.optional().filter(|at| !at.is_empty()),
            status: fields.get("status", body::one_of(&states))?.or("pending".to_owned())?,
            notes: fields.get("notes", body::stripped(0, 10_000))?.or(String::new())?,
            metadata: fields.get("metadata", body::record)?.or(Map::new())?,
        })
    }
}

/// An open package that is behind collecting moves there with its first bid.
async fn collecting(change: &mut Change, package: &Held, mut meta: Meta) -> Result<(), Stop> {
    if !["draft", "issued"].contains(&package.status.as_str()) {
        return Ok(());
    }
    let now = isoformat(change).await?;
    meta.entry("issued_at").or_insert_with(|| now.clone().into());
    meta.entry("collecting_at").or_insert_with(|| now.clone().into());
    meta.insert("status_advanced".into(), json!({"from": package.status, "to": "collecting", "at": now}));
    sqlx::query(
        "UPDATE oe_tendering_package SET status = 'collecting', metadata = $2::text::json, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&package.id)
    .bind(alike(meta)?)
    .execute(change.db())
    .await?;
    Ok(())
}

pub(crate) async fn create_bid(ctx: Ctx, user: Principal, new: NewBid, mut change: Change) -> Result<Written, Stop> {
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    if ["awarded", "closed"].contains(&package.status.as_str()) {
        let detail = format!("Package is '{}' and accepts no new bids", package.status);
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let sealed: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_tendering_sealing WHERE package_id = $1)")
        .bind(&package.id)
        .fetch_one(change.db())
        .await?;
    if sealed {
        return Err(refused(StatusCode::CONFLICT, "sealed_not_opened"));
    }
    let meta = object(&package.metadata)?;
    let revision = match meta.get("boq_revision_no") {
        None | Some(Value::Null) => 0,
        Some(value) => value.as_i64().ok_or(Stop::Forward("a revision number of another shape"))?,
    };
    let mut metadata = Map::new();
    metadata.insert("boq_revision_no".into(), revision.into());
    metadata.extend(new.metadata);
    let currency = if new.currency.is_empty() {
        let stored: Option<String> = sqlx::query_scalar("SELECT currency FROM oe_projects_project WHERE id = $1")
            .bind(&package.project_id)
            .fetch_one(change.db())
            .await?;
        oe_core::text::py_strip(&stored.unwrap_or_default()).to_uppercase()
    } else {
        new.currency
    };
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_tendering_bid (id, created_at, updated_at, package_id, company_name, contact_email, \
         total_amount, currency, submitted_at, status, notes, line_items, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, \
                coalesce($7, CASE WHEN $8 = 'submitted' THEN to_char(t AT TIME ZONE 'UTC', \
                'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"') END), $8, $9, '[]'::json, $10::text::json \
           FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&package.id)
    .bind(&new.company)
    .bind(&new.email)
    .bind(&new.total)
    .bind(&currency)
    .bind(&new.submitted_at)
    .bind(&new.status)
    .bind(&new.notes)
    .bind(alike(metadata.clone())?)
    .execute(change.db())
    .await?;
    collecting(&mut change, &package, meta).await?;
    mirror::refresh(change.db(), &package.id).await?;
    let data = json!({
        "bid_id": id, "package_id": package.id, "company_name": new.company, "status": new.status,
        "total_amount": new.total, "currency": currency,
    });
    let sent = vec![event("tendering.bid.created", &package.id, data)];
    let row: StoredBid = sqlx::query_as(select_bid!()).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let mut entered = bid(row)?;
    entered.metadata = metadata;
    let reply = Reply::json(&entered)?.created();
    Ok(change.done(reply, silent(), Events::Send(sent)))
}

// ── Change a bid ──

pub(crate) struct BidPatch {
    company: Option<String>,
    email: Option<String>,
    total: Option<String>,
    currency: Option<String>,
    submitted_at: Field<String>,
    status: Option<String>,
    notes: Option<String>,
    metadata: Option<Meta>,
}

impl Input for BidPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("line_items", |value| Some(value.clone()))? != Field::Absent {
            return Err(Stop::Forward("priced lines, which Python writes"));
        }
        let email = present(fields.get("contact_email", body::stripped(0, 255))?)?;
        if email.as_ref().is_some_and(|email| !email.is_empty() && !is_email(email)) {
            return Err(Stop::Forward("an address Python refuses"));
        }
        let total = present(fields.get("total_amount", body::stripped(0, 50))?)?;
        if total.as_ref().is_some_and(|total| !plain_total(total)) {
            return Err(Stop::Forward("a total written in another way"));
        }
        let status = present(fields.get("status", body::one_of(&["pending", "submitted", "accepted", "rejected"]))?)?;
        if status.as_ref().is_some_and(|status| status == "accepted" || status == "rejected") {
            return Err(Stop::Forward("an award decision, which Python takes"));
        }
        Ok(Self {
            company: present(fields.get("company_name", body::stripped(1, 255))?)?,
            email,
            total,
            currency: present(fields.get("currency", body::stripped(0, 10))?)?,
            submitted_at: fields.get("submitted_at", body::stripped(0, 20))?,
            status,
            notes: present(fields.get("notes", body::stripped(0, 10_000))?)?,
            metadata: present(fields.get("metadata", body::record)?)?,
        })
    }
}

#[derive(sqlx::FromRow)]
struct Stands {
    total_amount: String,
    currency: String,
    status: String,
    metadata: Option<String>,
    package_status: String,
    sealed: bool,
}

pub(crate) async fn update_bid(
    ctx: Ctx,
    user: Principal,
    patch: BidPatch,
    mut change: Change,
) -> Result<Written, Stop> {
    let (package, id) = bid_of(&ctx, &user, &mut change).await?;
    let stands: Stands = sqlx::query_as(
        "SELECT b.total_amount, b.currency, b.status, b.metadata::text AS metadata, p.status AS package_status, \
                EXISTS (SELECT 1 FROM oe_tendering_sealing s WHERE s.package_id = p.id) AS sealed \
           FROM oe_tendering_bid b JOIN oe_tendering_package p ON p.id = b.package_id WHERE b.id = $1",
    )
    .bind(&id)
    .fetch_one(change.db())
    .await?;
    if stands.sealed {
        return Err(Stop::Forward("a bid of a sealed package"));
    }
    let frozen = ["awarded", "closed"].contains(&stands.package_status.as_str());
    let unseats = stands.status == "accepted" && patch.status.as_ref().is_some_and(|new| *new != stands.status);
    if frozen && unseats {
        return Err(Stop::Forward("the winner of a decided package"));
    }
    let money = patch.total.as_ref().is_some_and(|new| *new != stands.total_amount)
        || patch.currency.as_ref().is_some_and(|new| *new != stands.currency);
    if frozen && money {
        let detail = format!(
            "Bid is locked - package is '{}'. Its total, currency and line items cannot change after the award \
             or close.",
            stands.package_status
        );
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let metadata = match patch.metadata {
        Some(incoming) => {
            let mut merged = object(stands.metadata.as_deref().unwrap_or("{}"))?;
            merged.extend(incoming);
            Some(merged)
        }
        None => None,
    };
    let submitted = patch.submitted_at.sent();
    let named = [
        ("company_name", patch.company.is_some()),
        ("contact_email", patch.email.is_some()),
        ("total_amount", patch.total.is_some()),
        ("currency", patch.currency.is_some()),
        ("submitted_at", submitted.is_some()),
        ("status", patch.status.is_some()),
        ("notes", patch.notes.is_some()),
        ("metadata_", metadata.is_some()),
    ];
    let fields: Vec<&str> = named.into_iter().filter_map(|(name, sent)| sent.then_some(name)).collect();
    if !fields.is_empty() {
        sqlx::query(
            "UPDATE oe_tendering_bid SET company_name = coalesce($2, company_name), \
             contact_email = coalesce($3, contact_email), total_amount = coalesce($4, total_amount), \
             currency = coalesce($5, currency), submitted_at = CASE WHEN $6 THEN $7 ELSE submitted_at END, \
             status = coalesce($8, status), notes = coalesce($9, notes), \
             metadata = coalesce($10::text::json, metadata::json), updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(&id)
        .bind(&patch.company)
        .bind(&patch.email)
        .bind(&patch.total)
        .bind(&patch.currency)
        .bind(submitted.is_some())
        .bind(submitted.flatten())
        .bind(&patch.status)
        .bind(&patch.notes)
        .bind(metadata.clone().map(alike).transpose()?)
        .execute(change.db())
        .await?;
    }
    if !fields.is_empty() {
        mirror::refresh(change.db(), &package).await?;
    }
    let row: StoredBid = sqlx::query_as(select_bid!()).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let mut changed = bid(row)?;
    if let Some(metadata) = metadata {
        changed.metadata = metadata;
    }
    let sent = if fields.is_empty() {
        Vec::new()
    } else {
        vec![event("tendering.bid.updated", &package, json!({"bid_id": id, "updated_fields": fields}))]
    };
    Ok(change.done(Reply::json(&changed)?, silent(), Events::Send(sent)))
}

// ── Sealed mode and opening ──

pub(crate) struct Mode {
    sealed: bool,
    dual: bool,
}

impl Input for Mode {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mode = fields.get("mode", body::one_of(&["informal", "sealed"]))?.required()?;
        Ok(Self { sealed: mode == "sealed", dual: fields.get("dual_opening", body::flag)?.or(false)? })
    }
}

#[derive(sqlx::FromRow)]
struct Seal {
    dual_opening: bool,
    first_approver_id: Option<String>,
    opened: bool,
}

async fn seal_of(change: &mut Change, package: &str) -> Result<Option<Seal>, Stop> {
    Ok(sqlx::query_as(
        "SELECT dual_opening, first_approver_id, opened_at IS NOT NULL AS opened FROM oe_tendering_sealing \
          WHERE package_id = $1 FOR UPDATE",
    )
    .bind(package)
    .fetch_optional(change.db())
    .await?)
}

async fn audited(
    change: &mut Change,
    action: &'static str,
    package: &str,
    user: &Principal,
    details: Value,
) -> Result<(), Stop> {
    let entry = Audit {
        action,
        entity_type: "tender_sealed",
        entity_id: Some(package.to_owned()),
        user_id: Some(user.id.clone()),
        details: details.as_object().cloned().unwrap_or_default(),
        ..Audit::default()
    };
    change.audit(&entry).await
}

/// Is the instant still ahead of the server clock?
async fn ahead(change: &mut Change, instant: &str) -> Result<bool, Stop> {
    Ok(sqlx::query_scalar("SELECT $1::text::timestamptz > clock_timestamp()")
        .bind(instant)
        .fetch_one(change.db())
        .await?)
}

pub(crate) async fn submission_mode(ctx: Ctx, user: Principal, new: Mode, mut change: Change) -> Result<Written, Stop> {
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    if ["awarded", "closed"].contains(&package.status.as_str()) {
        return Err(refused(StatusCode::CONFLICT, "package_decided"));
    }
    let seal = seal_of(&mut change, &package.id).await?;
    if seal.as_ref().is_some_and(|seal| seal.opened) {
        return Err(refused(StatusCode::CONFLICT, "sealed_already_opened"));
    }
    if new.sealed != seal.is_some() {
        let bids: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_tendering_bid WHERE package_id = $1)")
            .bind(&package.id)
            .fetch_one(change.db())
            .await?;
        if bids {
            return Err(refused(StatusCode::CONFLICT, "sealed_bids_exist"));
        }
    }
    if !new.sealed {
        if seal.is_some() {
            sqlx::query("DELETE FROM oe_tendering_sealing WHERE package_id = $1")
                .bind(&package.id)
                .execute(change.db())
                .await?;
            audited(&mut change, "mode_informal", &package.id, &user, json!({})).await?;
        }
    } else {
        if package.deadline.as_deref().unwrap_or_default().trim().is_empty() {
            return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "sealed_deadline_required"));
        }
        let Some(due) = sealed_deadline(package.deadline.as_deref())? else {
            return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "sealed_deadline_needs_time_and_zone"));
        };
        if !ahead(&mut change, &due).await? {
            return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "sealed_deadline_in_past"));
        }
        match seal {
            None => {
                sqlx::query(
                    "INSERT INTO oe_tendering_sealing (id, created_at, updated_at, package_id, dual_opening, \
                     created_by) SELECT $1, t, t, $2, $3, $4 FROM clock_timestamp() t",
                )
                .bind(new_id())
                .bind(&package.id)
                .bind(new.dual)
                .bind(&user.id)
                .execute(change.db())
                .await?;
            }
            Some(seal) => {
                let begun = seal.first_approver_id.is_some_and(|who| !who.is_empty());
                if begun && seal.dual_opening != new.dual {
                    return Err(refused(StatusCode::CONFLICT, "sealed_opening_in_progress"));
                }
                if seal.dual_opening != new.dual {
                    sqlx::query(
                        "UPDATE oe_tendering_sealing SET dual_opening = $2, updated_at = clock_timestamp() \
                          WHERE package_id = $1",
                    )
                    .bind(&package.id)
                    .bind(new.dual)
                    .execute(change.db())
                    .await?;
                }
            }
        }
        audited(&mut change, "mode_sealed", &package.id, &user, json!({"dual_opening": new.dual})).await?;
    }
    let reply = package_reply(change.db(), &package.id, None).await?;
    Ok(change.done(reply, silent(), Events::Silent("Python publishes none here")))
}

pub(crate) async fn open_sealed(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    let Some(seal) = seal_of(&mut change, &package.id).await? else {
        return Err(refused(StatusCode::CONFLICT, "not_sealed"));
    };
    if seal.opened {
        return Err(refused(StatusCode::CONFLICT, "sealed_already_opened"));
    }
    // The refusal is audited by Python and then rolled back with its request.
    let due = sealed_deadline(package.deadline.as_deref())?;
    let passed = match &due {
        Some(due) => !ahead(&mut change, due).await?,
        None => false,
    };
    if !passed {
        return Err(refused(StatusCode::CONFLICT, "sealed_deadline_not_passed"));
    }
    let first = seal.first_approver_id.filter(|who| !who.is_empty());
    let mut sent = Vec::new();
    if seal.dual_opening && first.is_none() {
        sqlx::query(
            "UPDATE oe_tendering_sealing SET first_approver_id = $2, first_approved_at = clock_timestamp(), \
             updated_at = clock_timestamp() WHERE package_id = $1",
        )
        .bind(&package.id)
        .bind(&user.id)
        .execute(change.db())
        .await?;
        audited(&mut change, "open_first_approval", &package.id, &user, json!({})).await?;
    } else {
        if seal.dual_opening && first.as_deref() == Some(user.id.as_str()) {
            return Err(refused(StatusCode::CONFLICT, "sealed_second_opener_must_differ"));
        }
        sqlx::query(
            "UPDATE oe_tendering_sealing SET opened_at = clock_timestamp(), opened_by = $2, \
             updated_at = clock_timestamp() WHERE package_id = $1",
        )
        .bind(&package.id)
        .bind(&user.id)
        .execute(change.db())
        .await?;
        let details = json!({"dual_opening": seal.dual_opening, "first_approver_id": first});
        audited(&mut change, "open", &package.id, &user, details).await?;
        sent.push(event("tendering.sealed.opened", &package.id, json!({"package_id": package.id})));
    }
    let view = sealed_view(change.db(), &package.id, package.deadline.as_deref()).await?;
    let events = if sent.is_empty() { Events::Silent("the first of two opens nothing") } else { Events::Send(sent) };
    Ok(change.done(Reply::json(&view)?, silent(), events))
}
