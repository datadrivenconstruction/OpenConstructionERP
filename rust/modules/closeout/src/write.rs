//! The package as a whole, its checklist slots, their evidence and the sign-off.
//!
//! A change clears the build stamp of the package, so no generated artifact counts as delivered
//! here and the answer needs none of the open-work counts. Whether the caller may see a document
//! is Python's to say, so whatever binds or shows one is left to it.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Refusal, Reply, Rule, State, Stop,
    Written,
    body::{flag, id, list, record, text, whole},
    json, projects,
    stored::{Id, failed},
    text::py_strip,
    write::new_id,
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::{FromRow, PgConnection};

use crate::normalised;

const UNSURE: Stop = Stop::Forward("a body that Python judges");
const NOT_TOLD: &str = "Python publishes nothing for the checklist";
const NO_HISTORY: &str = "Python writes no history for the checklist";
const A_DOCUMENT: Stop = Stop::Forward("Python says who may see the document");
const SOURCES: [&str; 4] = ["cde_document", "generated", "external_url", "manual_upload"];

fn refused(status: StatusCode, message: &str) -> Stop {
    Refusal::new(status, message).into()
}

/// The package of the path, locked, after the caller's access to its project.
async fn package(ctx: &Ctx, user: &Principal, db: &mut PgConnection, package: &str) -> Result<(), Stop> {
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_closeout_package WHERE id = $1 FOR UPDATE")
            .bind(package)
            .fetch_optional(db)
            .await?;
    let project = project.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Closeout package not found"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await
}

/// The package of the slot of the path.
async fn of_slot(ctx: &Ctx, user: &Principal, db: &mut PgConnection, slot: &str) -> Result<String, Stop> {
    let found: Option<String> = sqlx::query_scalar("SELECT package_id FROM oe_closeout_slot WHERE id = $1 FOR UPDATE")
        .bind(slot)
        .fetch_optional(&mut *db)
        .await?;
    let found = found.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Closeout slot not found"))?;
    package(ctx, user, db, &found).await?;
    Ok(found)
}

const STALE: &str = "UPDATE oe_closeout_package SET package_key = NULL, last_built_at = NULL, \
     last_built_job_id = NULL, status = CASE WHEN status = 'issued' THEN 'in_progress' ELSE status END, \
     updated_at = clock_timestamp() WHERE id = $1 AND (package_key IS NOT NULL OR last_built_at IS NOT NULL)";
const SLOTS: &str = "SELECT s.is_required, b.is_verified AS verified \
     FROM oe_closeout_slot s LEFT JOIN LATERAL (SELECT is_verified FROM oe_closeout_binding \
          WHERE slot_id = s.id ORDER BY created_at DESC LIMIT 1) b ON TRUE \
     WHERE s.package_id = $1";
const COUNTED: &str = "UPDATE oe_closeout_package SET required_slot_count = $2, delivered_slot_count = $3, \
     completeness_pct = $4, status = CASE WHEN status = 'issued' THEN status ELSE $5 END, \
     updated_at = clock_timestamp() \
     WHERE id = $1 AND (required_slot_count, delivered_slot_count, completeness_pct, status) \
           IS DISTINCT FROM ($2, $3, $4, CASE WHEN status = 'issued' THEN status ELSE $5 END)";

/// `round(delivered * 100 / required)`, halves to the even number.
fn percent(delivered: i64, required: i64) -> i64 {
    if required == 0 {
        return 100;
    }
    let (whole, rest) = (delivered * 100 / required, delivered * 100 % required);
    whole + i64::from(rest * 2 > required || (rest * 2 == required && whole % 2 != 0))
}

/// `_mark_stale` and `recompute_completeness`.
async fn recompute(db: &mut PgConnection, package: &str) -> Result<(), Stop> {
    sqlx::query(STALE).bind(package).execute(&mut *db).await?;
    let slots: Vec<(bool, Option<bool>)> = sqlx::query_as(SLOTS).bind(package).fetch_all(&mut *db).await?;
    let required = slots.iter().filter(|(required, _)| *required).count();
    let delivered = slots.iter().filter(|(required, verified)| *required && *verified == Some(true)).count();
    let status = if delivered >= required && required > 0 {
        "ready"
    } else if delivered > 0 || slots.iter().any(|(_, bound)| bound.is_some()) {
        "in_progress"
    } else {
        "draft"
    };
    let (required, delivered) =
        (i64::try_from(required).map_err(|_| UNSURE)?, i64::try_from(delivered).map_err(|_| UNSURE)?);
    let small = |value: i64| i32::try_from(value).map_err(|_| UNSURE);
    sqlx::query(COUNTED)
        .bind(package)
        .bind(small(required)?)
        .bind(small(delivered)?)
        .bind(small(percent(delivered, required))?)
        .bind(status)
        .execute(db)
        .await?;
    Ok(())
}

#[derive(FromRow)]
struct SlotRow {
    id: Id,
    package_id: Id,
    slot_key: String,
    title: String,
    category: String,
    discipline: Option<String>,
    is_required: bool,
    source_kind: String,
    generated_artifact: Option<String>,
    ordinal: i32,
    metadata: Option<String>,
}

#[derive(FromRow)]
struct BindingRow {
    id: Id,
    slot_id: Id,
    document_id: Option<Id>,
    external_url: Option<String>,
    is_verified: bool,
    verified_by: Option<String>,
    verified_at: Option<String>,
    suggested_by_ai: bool,
    ai_confidence: Option<String>,
    metadata: Option<String>,
    created_at: Option<String>,
}

const SLOT: &str = "SELECT id, package_id, slot_key, title, category, discipline, is_required, source_kind, \
     generated_artifact, ordinal, metadata::text AS metadata FROM oe_closeout_slot WHERE id = $1";
const BINDING: &str = concat!(
    "SELECT b.id, b.slot_id, b.document_id, b.external_url, b.is_verified, \
     b.verified_by, b.verified_at, b.suggested_by_ai, b.ai_confidence, b.metadata::text AS metadata, ",
    oe_core::moment!("b.created_at"),
    " AS created_at FROM oe_closeout_binding b \
     WHERE b.slot_id = $1 ORDER BY b.created_at DESC LIMIT 1"
);

#[derive(Serialize)]
struct BindingOut {
    id: Id,
    slot_id: Id,
    document_id: Option<Id>,
    document_name: Option<String>,
    external_url: Option<String>,
    is_verified: bool,
    verified_by: Option<String>,
    verified_at: Option<String>,
    suggested_by_ai: bool,
    ai_confidence: Option<String>,
    metadata: Map<String, Value>,
    created_at: Option<String>,
}

#[derive(Serialize)]
struct SlotOut {
    id: Id,
    package_id: Id,
    slot_key: String,
    title: String,
    category: String,
    discipline: Option<String>,
    is_required: bool,
    source_kind: String,
    generated_artifact: Option<String>,
    ordinal: i32,
    metadata: Map<String, Value>,
    status: &'static str,
    binding: Option<BindingOut>,
}

fn stored(metadata: Option<String>) -> Result<Map<String, Value>, Stop> {
    metadata.map_or_else(|| Ok(Map::new()), |text| json::record(&text))
}

/// A slot with its evidence; `delivered` says whether a generated artifact stands without one.
fn view(row: SlotRow, bound: Option<BindingRow>, delivered: bool) -> Result<SlotOut, Stop> {
    if bound.as_ref().is_some_and(|found| found.document_id.is_some()) {
        return Err(A_DOCUMENT);
    }
    let status = match &bound {
        Some(found) if found.is_verified => "verified",
        Some(_) => "bound",
        None if delivered => "bound",
        None => "empty",
    };
    let binding = match bound {
        Some(b) => Some(BindingOut {
            id: b.id,
            slot_id: b.slot_id,
            document_id: b.document_id,
            document_name: None,
            external_url: b.external_url,
            is_verified: b.is_verified,
            verified_by: b.verified_by,
            verified_at: b.verified_at,
            suggested_by_ai: b.suggested_by_ai,
            ai_confidence: b.ai_confidence,
            metadata: stored(b.metadata)?,
            created_at: b.created_at,
        }),
        None => None,
    };
    Ok(SlotOut {
        id: row.id,
        package_id: row.package_id,
        slot_key: row.slot_key,
        title: row.title,
        category: row.category,
        discipline: row.discipline,
        is_required: row.is_required,
        source_kind: row.source_kind,
        generated_artifact: row.generated_artifact,
        ordinal: row.ordinal,
        metadata: stored(row.metadata)?,
        status,
        binding,
    })
}

/// `_slot_response` after a change: the build stamp is gone, so nothing is delivered by a build.
async fn answer(db: &mut PgConnection, slot: &str) -> Result<Reply, Stop> {
    let row: SlotRow = sqlx::query_as(SLOT).bind(slot).fetch_one(&mut *db).await.map_err(failed)?;
    let bound: Option<BindingRow> = sqlx::query_as(BINDING).bind(slot).fetch_optional(db).await.map_err(failed)?;
    Reply::json(&view(row, bound, false)?)
}

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent(NO_HISTORY), Events::Silent(NOT_TOLD))
}

fn source(value: &Value) -> Option<String> {
    value.as_str().filter(|kind| SOURCES.contains(kind)).map(str::to_owned)
}

fn order(value: &Value) -> Option<i64> {
    whole(i64::from(i32::MIN), i64::from(i32::MAX))(value)
}

/// A field with a default that may not be `null`.
fn kept<T>(sent: Option<Option<T>>, other: T) -> Result<T, Stop> {
    match sent {
        None => Ok(other),
        Some(value) => value.ok_or(UNSURE),
    }
}

struct NewSlot {
    slot_key: String,
    title: String,
    category: String,
    discipline: Option<String>,
    is_required: bool,
    source_kind: String,
    generated_artifact: Option<String>,
    ordinal: i64,
    metadata: Map<String, Value>,
}

impl Input for NewSlot {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            slot_key: fields.get("slot_key", text(1, 60))?.required()?,
            title: fields.get("title", text(1, 255))?.required()?,
            category: kept(fields.get("category", text(0, 40))?.sent(), "other".to_owned())?,
            discipline: fields.get("discipline", text(0, 50))?.optional(),
            is_required: kept(fields.get("is_required", flag)?.sent(), true)?,
            source_kind: kept(fields.get("source_kind", source)?.sent(), "cde_document".to_owned())?,
            generated_artifact: fields.get("generated_artifact", text(0, 40))?.optional(),
            ordinal: kept(fields.get("ordinal", order)?.sent(), 0)?,
            metadata: kept(fields.get("metadata", record)?.sent(), Map::new())?,
        })
    }
}

const ADD_SLOT: &str = "INSERT INTO oe_closeout_slot (id, created_at, updated_at, package_id, slot_key, title, \
     category, discipline, is_required, source_kind, generated_artifact, ordinal, metadata) \
     SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::text::json FROM clock_timestamp() t";

async fn add_slot(ctx: Ctx, user: Principal, new: NewSlot, mut change: Change) -> Result<Written, Stop> {
    let parent = ctx.id("package_id")?;
    package(&ctx, &user, change.db(), parent).await?;
    let key = py_strip(&new.slot_key);
    if key.is_empty() {
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "slot_key must not be empty"));
    }
    let taken: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_closeout_slot WHERE package_id = $1 AND slot_key = $2)")
            .bind(parent)
            .bind(key)
            .fetch_one(change.db())
            .await?;
    if taken {
        return Err(refused(StatusCode::CONFLICT, &format!("A slot with key '{key}' already exists in this package")));
    }
    let made = new_id();
    sqlx::query(ADD_SLOT)
        .bind(&made)
        .bind(parent)
        .bind(key)
        .bind(&new.title)
        .bind(&new.category)
        .bind(&new.discipline)
        .bind(new.is_required)
        .bind(&new.source_kind)
        .bind(&new.generated_artifact)
        .bind(i32::try_from(new.ordinal).map_err(|_| UNSURE)?)
        .bind(json::dumps(&Value::Object(new.metadata)))
        .execute(change.db())
        .await?;
    recompute(change.db(), parent).await?;
    let reply = answer(change.db(), &made).await?.created();
    Ok(done(change, reply))
}

/// A field that is left alone when left out or `null`.
struct Edit {
    title: Option<String>,
    category: Option<String>,
    discipline: Option<String>,
    is_required: Option<bool>,
    source_kind: Option<String>,
    generated_artifact: Option<String>,
    ordinal: Option<i64>,
    metadata: Option<Map<String, Value>>,
}

impl Input for Edit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            title: fields.get("title", text(0, 255))?.optional(),
            category: fields.get("category", text(0, 40))?.optional(),
            discipline: fields.get("discipline", text(0, 50))?.optional(),
            is_required: fields.get("is_required", flag)?.optional(),
            source_kind: fields.get("source_kind", source)?.optional(),
            generated_artifact: fields.get("generated_artifact", text(0, 40))?.optional(),
            ordinal: fields.get("ordinal", order)?.optional(),
            metadata: fields.get("metadata", record)?.optional(),
        })
    }
}

const EDIT: &str = "UPDATE oe_closeout_slot SET title = COALESCE($2, title), category = COALESCE($3, category), \
     discipline = COALESCE($4, discipline), is_required = COALESCE($5, is_required), \
     source_kind = COALESCE($6, source_kind), generated_artifact = COALESCE($7, generated_artifact), \
     ordinal = COALESCE($8, ordinal), metadata = COALESCE($9::text, metadata::text)::json, updated_at = clock_timestamp() \
     WHERE id = $1 AND ($9::text IS NOT NULL \
           OR (COALESCE($2, title), COALESCE($3, category), COALESCE($4, discipline), COALESCE($5, is_required), \
               COALESCE($6, source_kind), COALESCE($7, generated_artifact), COALESCE($8, ordinal)) \
              IS DISTINCT FROM (title, category, discipline, is_required, source_kind, generated_artifact, ordinal))";

/// `merge_metadata`, `None` when it changes nothing.
async fn merged(db: &mut PgConnection, slot: &str, sent: Map<String, Value>) -> Result<Option<String>, Stop> {
    let kept: Option<String> = sqlx::query_scalar("SELECT metadata::text FROM oe_closeout_slot WHERE id = $1")
        .bind(slot)
        .fetch_one(db)
        .await?;
    let before = stored(kept)?;
    let mut after = before.clone();
    after.extend(sent);
    Ok((after != before).then(|| json::dumps(&Value::Object(after))))
}

async fn update_slot(ctx: Ctx, user: Principal, edit: Edit, mut change: Change) -> Result<Written, Stop> {
    let slot = ctx.id("slot_id")?;
    let parent = of_slot(&ctx, &user, change.db(), slot).await?;
    let metadata = match edit.metadata {
        Some(sent) => merged(change.db(), slot, sent).await?,
        None => None,
    };
    sqlx::query(EDIT)
        .bind(slot)
        .bind(&edit.title)
        .bind(&edit.category)
        .bind(&edit.discipline)
        .bind(edit.is_required)
        .bind(&edit.source_kind)
        .bind(&edit.generated_artifact)
        .bind(edit.ordinal.map(i32::try_from).transpose().map_err(|_| UNSURE)?)
        .bind(metadata)
        .execute(change.db())
        .await?;
    recompute(change.db(), &parent).await?;
    let reply = answer(change.db(), slot).await?;
    Ok(done(change, reply))
}

async fn delete_slot(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let slot = ctx.id("slot_id")?;
    let parent = of_slot(&ctx, &user, change.db(), slot).await?;
    sqlx::query("DELETE FROM oe_closeout_slot WHERE id = $1").bind(slot).execute(change.db()).await?;
    recompute(change.db(), &parent).await?;
    Ok(done(change, Reply::nothing()))
}

struct Evidence {
    document_id: Option<String>,
    external_url: Option<String>,
    mark_verified: bool,
    metadata: Map<String, Value>,
}

impl Input for Evidence {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            document_id: fields.get("document_id", id)?.optional(),
            external_url: fields.get("external_url", text(0, 1024))?.optional(),
            mark_verified: kept(fields.get("mark_verified", flag)?.sent(), false)?,
            metadata: kept(fields.get("metadata", record)?.sent(), Map::new())?,
        })
    }
}

/// `datetime.now(UTC).isoformat()`
macro_rules! now_iso {
    () => {
        "replace(to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
         '.000000+', '+')"
    };
}

const BIND: &str = concat!(
    "INSERT INTO oe_closeout_binding (id, created_at, updated_at, slot_id, document_id, external_url, is_verified, \
     verified_by, verified_at, suggested_by_ai, metadata) \
     SELECT $1, t, t, $2, $3, $4, $5, $6, CASE WHEN $5 THEN ",
    now_iso!(),
    " END, FALSE, $7::text::json FROM clock_timestamp() t"
);

async fn bind_slot(ctx: Ctx, user: Principal, sent: Evidence, mut change: Change) -> Result<Written, Stop> {
    if sent.document_id.is_some() {
        return Err(A_DOCUMENT);
    }
    let slot = ctx.id("slot_id")?;
    let parent = of_slot(&ctx, &user, change.db(), slot).await?;
    let url = sent.external_url.as_deref().map(py_strip).filter(|url| !url.is_empty());
    if url.is_none() {
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "Provide either document_id or external_url"));
    }
    sqlx::query("DELETE FROM oe_closeout_binding WHERE slot_id = $1").bind(slot).execute(change.db()).await?;
    sqlx::query(BIND)
        .bind(new_id())
        .bind(slot)
        .bind(None::<String>)
        .bind(url)
        .bind(sent.mark_verified)
        .bind(sent.mark_verified.then_some(&user.id))
        .bind(json::dumps(&Value::Object(sent.metadata)))
        .execute(change.db())
        .await?;
    recompute(change.db(), &parent).await?;
    let reply = answer(change.db(), slot).await?;
    Ok(done(change, reply))
}

async fn unbind_slot(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let slot = ctx.id("slot_id")?;
    let parent = of_slot(&ctx, &user, change.db(), slot).await?;
    sqlx::query("DELETE FROM oe_closeout_binding WHERE slot_id = $1").bind(slot).execute(change.db()).await?;
    recompute(change.db(), &parent).await?;
    let reply = answer(change.db(), slot).await?;
    Ok(done(change, reply))
}

struct SignOff {
    is_verified: bool,
}

impl Input for SignOff {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { is_verified: kept(fields.get("is_verified", flag)?.sent(), true)? })
    }
}

const SIGN: &str = concat!(
    "UPDATE oe_closeout_binding SET is_verified = $2, verified_by = $3, verified_at = CASE WHEN $2 THEN ",
    now_iso!(),
    " END, updated_at = clock_timestamp() WHERE id = (SELECT id FROM oe_closeout_binding WHERE slot_id = $1 \
     ORDER BY created_at DESC LIMIT 1) AND ($2 OR is_verified OR verified_by IS NOT NULL OR verified_at IS NOT NULL)"
);

async fn verify_slot(ctx: Ctx, user: Principal, sent: SignOff, mut change: Change) -> Result<Written, Stop> {
    let slot = ctx.id("slot_id")?;
    let parent = of_slot(&ctx, &user, change.db(), slot).await?;
    let bound: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_closeout_binding WHERE slot_id = $1)")
        .bind(slot)
        .fetch_one(change.db())
        .await?;
    if !bound {
        let message = "Slot has no evidence to verify - bind a document first";
        return Err(refused(StatusCode::CONFLICT, message));
    }
    sqlx::query(SIGN)
        .bind(slot)
        .bind(sent.is_verified)
        .bind(sent.is_verified.then_some(&user.id))
        .execute(change.db())
        .await?;
    recompute(change.db(), &parent).await?;
    let reply = answer(change.db(), slot).await?;
    Ok(done(change, reply))
}

#[derive(FromRow)]
struct PackageRow {
    id: Id,
    project_id: String,
    title: String,
    project_type: String,
    status: String,
    checklist_template: String,
    required_slot_count: i32,
    delivered_slot_count: i32,
    completeness_pct: i32,
    last_built_job_id: Option<Id>,
    last_built_at: Option<String>,
    built: bool,
    metadata: Option<String>,
    created_at: Option<String>,
    updated_at: Option<String>,
}

#[derive(Serialize, FromRow)]
struct Outstanding {
    punch: i64,
    inspection: i64,
    commissioning: i64,
    defects: i64,
}

#[derive(Serialize)]
struct PackageOut {
    id: Id,
    project_id: String,
    title: String,
    project_type: String,
    status: String,
    checklist_template: String,
    required_slot_count: i32,
    delivered_slot_count: i32,
    completeness_pct: i32,
    last_built_job_id: Option<Id>,
    last_built_at: Option<String>,
    has_built_package: bool,
    metadata: Map<String, Value>,
    created_at: Option<String>,
    updated_at: Option<String>,
    issued_at: Option<String>,
    issued_by: Option<String>,
    slots: Vec<SlotOut>,
    gaps: Vec<String>,
    ready: bool,
    outstanding_work: Outstanding,
}

const PACKAGE: &str = concat!(
    "SELECT id, project_id, title, project_type, status, checklist_template, required_slot_count, \
     delivered_slot_count, completeness_pct, last_built_job_id, last_built_at, \
     COALESCE(package_key, '') <> '' AS built, metadata::text AS metadata, ",
    oe_core::moment!("created_at"),
    " AS created_at, ",
    oe_core::moment!("updated_at"),
    " AS updated_at FROM oe_closeout_package WHERE "
);
/// `_outstanding_work`
const OUTSTANDING: &str = "SELECT \
     (SELECT count(*) FROM oe_punchlist_item WHERE project_id = $1 \
        AND lower(COALESCE(status, '')) NOT IN ('closed', 'verified')) AS punch, \
     (SELECT count(*) FROM oe_inspections_inspection WHERE project_id = $1 \
        AND lower(COALESCE(result, '')) <> 'pass') AS inspection, \
     (SELECT GREATEST(0, count(*) - count(*) FILTER (WHERE status = 'commissioned')) \
        FROM oe_commissioning_system WHERE project_id = $1) \
     + (SELECT count(*) FROM oe_commissioning_issue i JOIN oe_commissioning_system s ON s.id = i.system_id \
        WHERE s.project_id = $1 AND i.status = 'open' AND i.severity = 'critical') AS commissioning, \
     (SELECT count(*) FROM oe_dlp_defect WHERE project_id = $1 \
        AND lower(COALESCE(status, '')) IN ('open', 'rectifying')) AS defects";
const SLOT_IDS: &str = "SELECT id FROM oe_closeout_slot WHERE package_id = $1 ORDER BY ordinal, slot_key";

/// `_generated_slot_delivered` for the slot of a generated artifact.
fn produced(row: &SlotRow, built: bool, open: &Outstanding) -> bool {
    built
        && row.source_kind == "generated"
        && match row.generated_artifact.as_deref() {
            Some("cobie_xlsx") => true,
            Some("punch_closure_report") => open.punch == 0,
            Some("inspection_cert_pdf") => open.inspection == 0,
            _ => false,
        }
}

fn said(metadata: &Map<String, Value>, key: &str) -> Result<Option<String>, Stop> {
    match metadata.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(Stop::Forward("a stored value of another shape")),
    }
}

/// `_package_response`
async fn whole_view(ctx: &Ctx, row: PackageRow) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    package_view(&mut db, row).await
}

async fn package_view(db: &mut PgConnection, row: PackageRow) -> Outcome {
    let open: Outstanding =
        sqlx::query_as(OUTSTANDING).bind(&row.project_id).fetch_one(&mut *db).await.map_err(failed)?;
    let ids: Vec<String> = sqlx::query_scalar(SLOT_IDS).bind(&row.id.0).fetch_all(&mut *db).await?;
    let (mut slots, mut gaps) = (Vec::with_capacity(ids.len()), Vec::new());
    for id in ids {
        let slot: SlotRow = sqlx::query_as(SLOT).bind(&id).fetch_one(&mut *db).await.map_err(failed)?;
        let bound: Option<BindingRow> =
            sqlx::query_as(BINDING).bind(&id).fetch_optional(&mut *db).await.map_err(failed)?;
        let delivered = produced(&slot, row.built, &open);
        if slot.is_required && !delivered && !bound.as_ref().is_some_and(|found| found.is_verified) {
            gaps.push(slot.title.clone());
        }
        slots.push(view(slot, bound, delivered)?);
    }
    let metadata = stored(row.metadata)?;
    let ready = gaps.is_empty() && row.required_slot_count > 0;
    Reply::json(&PackageOut {
        issued_at: said(&metadata, "issued_at")?,
        issued_by: said(&metadata, "issued_by")?,
        id: row.id,
        project_id: row.project_id,
        title: row.title,
        project_type: row.project_type,
        status: row.status,
        checklist_template: row.checklist_template,
        required_slot_count: row.required_slot_count,
        delivered_slot_count: row.delivered_slot_count,
        completeness_pct: row.completeness_pct,
        last_built_job_id: row.last_built_job_id,
        last_built_at: row.last_built_at,
        has_built_package: row.built,
        metadata,
        created_at: row.created_at,
        updated_at: row.updated_at,
        slots,
        gaps,
        ready,
        outstanding_work: open,
    })
}

async fn found(ctx: &Ctx, column: &str, key: &str) -> Result<PackageRow, Stop> {
    let sql = format!("{PACKAGE}{column} = $1");
    let row: Option<PackageRow> =
        sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(key).fetch_optional(&ctx.pool).await.map_err(failed)?;
    row.ok_or(Stop::Forward("Python translates this refusal"))
}

async fn of_project(ctx: Ctx, _: Principal) -> Outcome {
    let row = found(&ctx, "project_id", ctx.project()?).await?;
    whole_view(&ctx, row).await
}

async fn by_id(ctx: Ctx, user: Principal) -> Outcome {
    let row = found(&ctx, "id", ctx.id("package_id")?).await?;
    projects::check(&ctx.pool, &row.project_id, &user, Rule::Shared).await?;
    whole_view(&ctx, row).await
}

/// A slot of a checklist template: key, title, category, discipline, required, the generated
/// artifact (a slot without one holds a CDE document) and the place in the list.
type SlotDef = (&'static str, &'static str, &'static str, Option<&'static str>, bool, Option<&'static str>, i32);

const AS_BUILT: SlotDef = ("as_built_drawings", "As-built drawing set", "as_built", None, true, None, 10);
const OM_MANUAL: SlotDef = ("om_manual", "O&M manual", "om_manual", None, true, None, 20);
const WARRANTY: SlotDef = ("warranty", "Warranties and guarantees", "warranty", None, true, None, 30);
const COBIE: SlotDef =
    ("cobie_asset_register", "COBie / asset register", "asset_register", None, true, Some("cobie_xlsx"), 40);
const PUNCH: SlotDef =
    ("punch_closure", "Punch list closure evidence", "punch_closure", None, true, Some("punch_closure_report"), 50);
const INSPECTION: SlotDef = (
    "final_inspection_cert",
    "Final inspection certificate",
    "inspection",
    None,
    true,
    Some("inspection_cert_pdf"),
    60,
);
const HS_FILE: SlotDef = ("hs_file", "Health & safety file", "hs_file", None, true, None, 70);
const COMMISSIONING: SlotDef =
    ("commissioning_certs", "Test and commissioning certificates", "commissioning", Some("mechanical"), true, None, 80);
const ACCEPTANCE: SlotDef = ("signed_acceptance", "Signed acceptance certificate", "acceptance", None, true, None, 95);
const ENERGY: SlotDef = ("epc_certificate", "Energy performance certificate", "other", None, false, None, 90);
const SURVEY: SlotDef =
    ("geotechnical_records", "Geotechnical and survey records", "other", Some("civil"), false, None, 100);

fn template(kind: &str) -> Option<&'static [SlotDef]> {
    Some(match kind {
        "commercial" => &[AS_BUILT, OM_MANUAL, WARRANTY, COBIE, PUNCH, INSPECTION, HS_FILE, COMMISSIONING, ACCEPTANCE],
        "residential" => &[AS_BUILT, OM_MANUAL, WARRANTY, PUNCH, INSPECTION, HS_FILE, ACCEPTANCE, ENERGY],
        "infrastructure" => {
            &[AS_BUILT, OM_MANUAL, WARRANTY, COBIE, PUNCH, INSPECTION, HS_FILE, COMMISSIONING, ACCEPTANCE, SURVEY]
        }
        "fitout" => &[AS_BUILT, OM_MANUAL, WARRANTY, PUNCH, INSPECTION, HS_FILE, COMMISSIONING, ACCEPTANCE],
        "custom" => &[AS_BUILT, PUNCH, INSPECTION],
        _ => return None,
    })
}

struct NewPackage {
    project_type: String,
    title: Option<String>,
}

impl Input for NewPackage {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let project_type = kept(fields.get("project_type", text(0, usize::MAX))?.sent(), "commercial".to_owned())?;
        if template(&project_type).is_none() {
            return Err(UNSURE);
        }
        Ok(Self { project_type, title: fields.get("title", text(0, 255))?.optional() })
    }
}

const ADD_PACKAGE: &str = "INSERT INTO oe_closeout_package (id, created_at, updated_at, project_id, title, \
     project_type, status, checklist_template, required_slot_count, delivered_slot_count, completeness_pct, \
     metadata) SELECT $1, t, t, $2, $3, $4, 'draft', $4, 0, 0, 0, '{}'::json FROM clock_timestamp() t";

/// The project's one package, seeded from its template; an existing one is answered as it is.
async fn create_package(ctx: Ctx, _: Principal, new: NewPackage, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let existing: Option<String> = sqlx::query_scalar("SELECT id FROM oe_closeout_package WHERE project_id = $1")
        .bind(project)
        .fetch_optional(change.db())
        .await?;
    let id = match existing {
        Some(id) => id,
        None => {
            let id = new_id();
            let title = new.title.filter(|title| !title.is_empty());
            sqlx::query(ADD_PACKAGE)
                .bind(&id)
                .bind(project)
                .bind(title.as_deref().unwrap_or("Handover & Closeout Package"))
                .bind(&new.project_type)
                .execute(change.db())
                .await?;
            for &(key, title, category, discipline, required, artifact, place) in
                template(&new.project_type).ok_or(UNSURE)?
            {
                sqlx::query(ADD_SLOT)
                    .bind(new_id())
                    .bind(&id)
                    .bind(key)
                    .bind(title)
                    .bind(category)
                    .bind(discipline)
                    .bind(required)
                    .bind(if artifact.is_some() { "generated" } else { "cde_document" })
                    .bind(artifact)
                    .bind(place)
                    .bind("{}")
                    .execute(change.db())
                    .await?;
            }
            recompute(change.db(), &id).await?;
            id
        }
    };
    let sql = format!("{PACKAGE}id = $1");
    let row: PackageRow =
        sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = package_view(change.db(), row).await?.created();
    Ok(done(change, reply))
}

const DOSSIER_BOOLS: [&str; 5] = [
    "require_punch_resolved",
    "require_punch_photos",
    "require_commissioning_complete",
    "require_signed_acceptance",
    "require_verified_evidence",
];

/// The fields of `DossierConfig` that were sent with a value.
struct Checklist(Map<String, Value>);

impl Input for Checklist {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut sent = Map::new();
        let categories = fields.get("required_categories", list(0, usize::MAX, text(0, usize::MAX)))?;
        if let Some(categories) = categories.optional() {
            sent.insert("required_categories".to_owned(), Value::from(categories));
        }
        for name in DOSSIER_BOOLS {
            if let Some(value) = fields.get(name, flag)?.optional() {
                sent.insert(name.to_owned(), Value::from(value));
            }
        }
        if let Some(days) = fields.get("share_expires_in_days", whole(1, 365))?.optional() {
            sent.insert("share_expires_in_days".to_owned(), Value::from(days));
        }
        Ok(Self(sent))
    }
}

async fn put_config(ctx: Ctx, user: Principal, sent: Checklist, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("package_id")?;
    package(&ctx, &user, change.db(), id).await?;
    let kept: Option<String> = sqlx::query_scalar("SELECT metadata::text FROM oe_closeout_package WHERE id = $1")
        .bind(id)
        .fetch_one(change.db())
        .await?;
    let before = stored(kept)?;
    let current = serde_json::to_value(normalised(&before)?).map_err(|_| UNSURE)?;
    let Value::Object(mut merged) = current else { return Err(UNSURE) };
    merged.extend(sent.0);
    let mut wrapped = Map::new();
    wrapped.insert("dossier".to_owned(), Value::Object(merged));
    let config = normalised(&wrapped)?;
    let mut after = before.clone();
    after.insert("dossier".to_owned(), serde_json::to_value(&config).map_err(|_| UNSURE)?);
    if after != before {
        sqlx::query(
            "UPDATE oe_closeout_package SET metadata = $2::text::json, updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(id)
        .bind(json::dumps(&Value::Object(after)))
        .execute(change.db())
        .await?;
    }
    let reply = Reply::json(&config)?;
    Ok(done(change, reply))
}

pub(crate) fn declare(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the package",
    };
    let change = of("closeout.update");
    let of_record = of("closeout.read");
    let read = Access::Project { permission: Some("closeout.read"), rule: Rule::Shared };
    let slot = "/api/v1/closeout/slots/{slot_id}";
    module
        .get("get_project_package", "/api/v1/closeout/projects/{project_id}/package", read, State::On, of_project)
        .get("get_package", "/api/v1/closeout/packages/{package_id}", of_record, State::On, by_id)
        .write_body(
            "create_project_package",
            Method::POST,
            "/api/v1/closeout/projects/{project_id}/package",
            Access::Project { permission: Some("closeout.create"), rule: Rule::Shared },
            State::On,
            create_package,
        )
        .write_body(
            "put_dossier_config",
            Method::PUT,
            "/api/v1/closeout/packages/{package_id}/dossier/config",
            change,
            State::On,
            put_config,
        )
        .write_body(
            "add_slot",
            Method::POST,
            "/api/v1/closeout/packages/{package_id}/slots",
            change,
            State::On,
            add_slot,
        )
        .write_body("update_slot", Method::PATCH, slot, change, State::On, update_slot)
        .write("delete_slot", Method::DELETE, slot, of("closeout.delete"), State::On, delete_slot)
        .write_body("bind_slot", Method::POST, "/api/v1/closeout/slots/{slot_id}/bind", change, State::On, bind_slot)
        .write("unbind_slot", Method::POST, "/api/v1/closeout/slots/{slot_id}/unbind", change, State::On, unbind_slot)
        .write_body(
            "verify_slot",
            Method::POST,
            "/api/v1/closeout/slots/{slot_id}/verify",
            of("closeout.verify"),
            State::On,
            verify_slot,
        )
}
