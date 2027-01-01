//! Writes. Those that raise a non-conformance report are left to Python; only a revocation publishes an event.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop,
    Update, Written,
    body::{amount, flag, id, record, stripped, whole},
    json::{dumps, merged},
    new_id,
    num::Num,
    projects,
    stored::failed,
    text,
};
use serde_json::{Map, Value, json};
use sqlx::{FromRow, Row, postgres::PgRow};

use crate::create::{create_asbuilt, create_inspection, create_material, create_package, create_test};
use crate::generated::{AcceptanceCriterionResponse, HoldGateResponse};
use crate::{
    ASBUILT, AsBuilt, CRITERION, GATE, HANDOVER, Handover, INSPECTION, Inspection, Linked, MATERIAL, Material,
    OF_RECORD, TEST, TestResult, link,
};

/// Text columns the body sends, with what each gets.
type Sent = Vec<(&'static str, Option<String>)>;

/// A field of a change: its name, the least and most characters, and whether the column takes a null.
type Column = (&'static str, usize, usize, bool);

/// The changed columns of one record.
#[derive(Default)]
struct Patch {
    texts: Sent,
    flags: Vec<(&'static str, bool)>,
    /// `specimen_age_days`
    age: Option<Option<i32>>,
    /// `package_refs`, as the text of the JSON column.
    references: Option<String>,
    metadata: Option<Map<String, Value>>,
}

impl Patch {
    fn put(&mut self, name: &'static str, value: Option<Option<String>>, nullable: bool) -> Result<(), Stop> {
        match value {
            Some(None) if !nullable => Err(Stop::Forward("a null for a column that takes none")),
            Some(value) => {
                self.texts.push((name, value));
                Ok(())
            }
            None => Ok(()),
        }
    }

    fn texts(&mut self, fields: &Fields, columns: &[Column]) -> Result<(), Stop> {
        for &(name, least, most, nullable) in columns {
            let value = fields.get(name, stripped(least, most))?.sent();
            self.put(name, value, nullable)?;
        }
        Ok(())
    }

    fn choice(&mut self, fields: &Fields, name: &'static str, allowed: &[&str], nullable: bool) -> Result<(), Stop> {
        let value = fields.get(name, of_these(allowed))?.sent();
        self.put(name, value, nullable)
    }

    fn reference(&mut self, fields: &Fields, name: &'static str) -> Result<(), Stop> {
        let value = fields.get(name, id)?.sent();
        self.put(name, value, true)
    }

    fn flag(&mut self, fields: &Fields, name: &'static str) -> Result<(), Stop> {
        match fields.get(name, flag)?.sent() {
            Some(Some(value)) => self.flags.push((name, value)),
            Some(None) => return Err(Stop::Forward("a null for a column that takes none")),
            None => {}
        }
        Ok(())
    }

    /// A `metadata` of null is dropped, as `_merge_metadata_patch` drops it.
    fn meta(&mut self, fields: &Fields) -> Result<(), Stop> {
        self.metadata = fields.get("metadata", metadata)?.optional();
        Ok(())
    }

    /// The value sent for a text column, if the column was sent.
    fn sent(&self, name: &str) -> Option<Option<&str>> {
        self.texts.iter().find(|(column, _)| *column == name).map(|(_, value)| value.as_deref())
    }

    fn is_empty(&self) -> bool {
        self.texts.is_empty()
            && self.flags.is_empty()
            && self.age.is_none()
            && self.references.is_none()
            && self.metadata.is_none()
    }

    /// Python writes with a statement of its own, so `updated_at` moves even when no value does.
    async fn store(self, change: &mut Change, table: &'static str, row: &str, stored: &str) -> Result<(), Stop> {
        let mut update = Update::new(table);
        for (column, value) in self.texts {
            update.put(column, value, "");
        }
        for (column, value) in self.flags {
            update.put(column, value, "");
        }
        if let Some(age) = self.age {
            update.put("specimen_age_days", age, "");
        }
        if let Some(references) = self.references {
            update.put("package_refs", references, "::text::json");
        }
        if let Some(sent) = self.metadata {
            update.put("metadata", merged(stored, sent)?, "::text::json");
        }
        update.run(row, change.db()).await?;
        Ok(())
    }
}

/// A string of one of these, as `str_strip_whitespace` and a pattern read it.
pub(crate) fn of_these<'a>(allowed: &'a [&'a str]) -> impl Fn(&Value) -> Option<String> + 'a {
    move |value| stripped(0, 100)(value).filter(|text| allowed.contains(&text.as_str()))
}

/// `str_strip_whitespace` strips the keys of a `dict[str, Any]` too.
pub(crate) fn metadata(value: &Value) -> Option<Map<String, Value>> {
    record(value).filter(|fields| fields.keys().all(|key| key.trim() == key && text::py_strip(key) == key))
}

pub(crate) fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("Python writes no history for this change");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

fn refused(status: StatusCode, detail: &str) -> Stop {
    Refusal::new(status, detail).into()
}

fn bad(detail: &str) -> Stop {
    refused(StatusCode::BAD_REQUEST, detail)
}

fn conflict(detail: &str) -> Stop {
    refused(StatusCode::CONFLICT, detail)
}

/// The record of the path, locked, once the user may open its project.
async fn locked(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    sql: &'static str,
    row: &str,
    missing: &str,
) -> Result<PgRow, Stop> {
    let found = sqlx::query(sql).bind(row).fetch_optional(change.db()).await?;
    let found = found.ok_or_else(|| refused(StatusCode::NOT_FOUND, missing))?;
    let project: String = found.try_get("project_id").map_err(failed)?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(found)
}

fn column<'r, T>(row: &'r PgRow, name: &str) -> Result<T, Stop>
where
    T: sqlx::Decode<'r, sqlx::Postgres> + sqlx::Type<sqlx::Postgres>,
{
    row.try_get(name).map_err(failed)
}

/// `refuse_if_locked` of `deletion.py`.
fn keep_locked(subject: &str, status: &str, locked: &[&str], reason: &str) -> Result<(), Stop> {
    if !locked.contains(&status) {
        return Ok(());
    }
    Err(conflict(&format!("This {subject} is {status} and cannot be deleted. {reason}")))
}

/// `refuse_if_held` of `deletion.py`, with the number of each kind of holder.
fn keep_held(subject: &str, holders: &[(i64, &str, &str)], advice: &str) -> Result<(), Stop> {
    match held_phrase(holders) {
        Some(phrase) => {
            Err(conflict(&format!("This {subject} is referenced by {phrase} and cannot be deleted. {advice}")))
        }
        None => Ok(()),
    }
}

fn held_phrase(holders: &[(i64, &str, &str)]) -> Option<String> {
    let mut phrases: Vec<String> = holders
        .iter()
        .filter(|(total, ..)| *total > 0)
        .map(|&(total, one, many)| format!("{total} {}", if total == 1 { one } else { many }))
        .collect();
    let last = phrases.pop()?;
    Some(if phrases.is_empty() { last } else { format!("{} and {last}", phrases.join(", ")) })
}

async fn remove(change: &mut Change, sql: &'static str, row: &str) -> Result<(), Stop> {
    sqlx::query(sql).bind(row).execute(change.db()).await?;
    Ok(())
}

/// Drop the element links of a record, then the record.
async fn remove_linked<T: Linked>(change: &mut Change, sql: &'static str, row: &str) -> Result<(), Stop> {
    sqlx::query("DELETE FROM oe_cc_element_ref WHERE owner_type = $1 AND owner_id = $2")
        .bind(T::OWNER)
        .bind(row)
        .execute(change.db())
        .await?;
    remove(change, sql, row).await
}

/// The record as it now is, with its elements.
async fn answer<T: Linked>(ctx: &Ctx, mut change: Change, sql: &'static str, row: &str) -> Result<Written, Stop> {
    let found: T = sqlx::query_as(sql).bind(row).fetch_one(change.db()).await.map_err(failed)?;
    let mut rows = [found];
    link(ctx, &mut rows).await?;
    let reply = Reply::json(&rows[0])?;
    done(change, reply)
}

/// A criterion or a gate, which have no elements.
async fn plain<T>(mut change: Change, sql: &'static str, row: &str, created: bool) -> Result<Written, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + serde::Serialize + Send + Unpin,
{
    let found: T = sqlx::query_as(sql).bind(row).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&found)?;
    done(change, if created { reply.created() } else { reply })
}

/// The criterion of this id has to be one of the project.
pub(crate) async fn in_project(
    change: &mut Change,
    sql: &'static str,
    row: &str,
    project: &str,
    missing: &str,
) -> Result<(), Stop> {
    let found: Option<String> = sqlx::query_scalar(sql).bind(row).fetch_optional(change.db()).await?;
    if found.as_deref() == Some(project) { Ok(()) } else { Err(refused(StatusCode::NOT_FOUND, missing)) }
}

pub(crate) const CRITERION_PROJECT: &str = "SELECT project_id FROM oe_cc_acceptance_criterion WHERE id = $1";
pub(crate) const NO_CRITERION: &str = "Acceptance criterion not found in this project";

/// A plain decimal. Python's `Decimal` reads more forms than are read here.
fn number(value: &str) -> Result<Num, Stop> {
    amount(&Value::from(value.trim())).ok_or(Stop::Forward("a number in another form"))
}

/// Whether the bounds of a range criterion are surely in order. Python answers the rest.
fn ordered(lower: Option<&str>, upper: Option<&str>) -> Result<(), Stop> {
    let (Some(lower), Some(upper)) = (lower, upper) else { return Ok(()) };
    if lower.is_empty() || upper.is_empty() {
        return Ok(());
    }
    let order = number(lower)?.compare(number(upper)?)?;
    if order.is_gt() { Err(Stop::Forward("bounds that Python refuses")) } else { Ok(()) }
}

// ── Acceptance criteria ──

const RULES: [&str; 5] = ["range", "min", "max", "boolean", "text"];

struct NewCriterion {
    project: String,
    /// The text columns, in the order of the statement.
    texts: Vec<Option<String>>,
    rule: String,
    lower: Option<String>,
    upper: Option<String>,
    active: bool,
    metadata: Value,
}

/// The nullable text columns between `title` and `acceptance_rule`.
const NEW_TEXTS: [(&str, usize); 8] = [
    ("description", 10_000),
    ("standard_ref", 120),
    ("discipline", 50),
    ("category", 80),
    ("characteristic", 255),
    ("method", 10_000),
    ("unit", 40),
    ("nominal_value", 80),
];

impl Input for NewCriterion {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let project = fields.get("project_id", id)?.required()?;
        let mut texts = vec![
            Some(fields.get("code", stripped(1, 80))?.required()?),
            Some(fields.get("title", stripped(1, 500))?.required()?),
        ];
        for (name, most) in NEW_TEXTS {
            texts.push(fields.get(name, stripped(0, most))?.optional());
        }
        let lower = fields.get("tolerance_lower", stripped(0, 80))?.optional();
        let upper = fields.get("tolerance_upper", stripped(0, 80))?.optional();
        let rule = fields.get("acceptance_rule", of_these(&RULES))?.or("text".to_owned())?;
        if rule == "range" {
            ordered(lower.as_deref(), upper.as_deref())?;
        }
        let sent = fields.get("metadata", metadata)?.or(Map::new())?;
        let active = fields.get("is_active", flag)?.or(true)?;
        Ok(Self { project, texts, rule, lower, upper, active, metadata: Value::Object(sent) })
    }
}

async fn create_criterion(_: Ctx, user: Principal, new: NewCriterion, mut change: Change) -> Result<Written, Stop> {
    let row = new_id();
    let mut insert = sqlx::query(
        "INSERT INTO oe_cc_acceptance_criterion (id, created_at, updated_at, project_id, code, title, description, \
         standard_ref, discipline, category, characteristic, method, unit, nominal_value, acceptance_rule, \
         tolerance_lower, tolerance_upper, is_active, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, $18::text::json \
         FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(new.project);
    for value in new.texts {
        insert = insert.bind(value);
    }
    insert
        .bind(new.rule)
        .bind(new.lower)
        .bind(new.upper)
        .bind(new.active)
        .bind(&user.id)
        .bind(dumps(&new.metadata))
        .execute(change.db())
        .await?;
    let stored: AcceptanceCriterionResponse =
        sqlx::query_as(CRITERION).bind(&row).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&stored)?.ordered_as(&new.metadata)?.created();
    done(change, reply)
}

/// `_CRITERION_BOUND_FIELDS`, sorted.
const BOUNDS: [&str; 5] = ["acceptance_rule", "nominal_value", "tolerance_lower", "tolerance_upper", "unit"];

struct CriterionChange(Patch);

impl Input for CriterionChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut patch = Patch::default();
        patch.texts(
            fields,
            &[
                ("code", 1, 80, false),
                ("title", 1, 500, false),
                ("description", 0, 10_000, true),
                ("standard_ref", 0, 120, true),
                ("discipline", 0, 50, true),
                ("category", 0, 80, true),
                ("characteristic", 0, 255, true),
                ("method", 0, 10_000, true),
                ("unit", 0, 40, true),
                ("nominal_value", 0, 80, true),
                ("tolerance_lower", 0, 80, true),
                ("tolerance_upper", 0, 80, true),
            ],
        )?;
        patch.choice(fields, "acceptance_rule", &RULES, false)?;
        patch.flag(fields, "is_active")?;
        patch.meta(fields)?;
        if patch.sent("acceptance_rule") == Some(Some("range")) {
            ordered(patch.sent("tolerance_lower").flatten(), patch.sent("tolerance_upper").flatten())?;
        }
        Ok(Self(patch))
    }
}

async fn update_criterion(
    ctx: Ctx,
    user: Principal,
    CriterionChange(patch): CriterionChange,
    mut change: Change,
) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, code, unit, acceptance_rule, nominal_value, tolerance_lower, \
         tolerance_upper, metadata::text AS metadata FROM oe_cc_acceptance_criterion WHERE id = $1 FOR UPDATE";
    let row = ctx.id("criterion_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, "Acceptance criterion not found").await?;
    if patch.is_empty() {
        return plain::<AcceptanceCriterionResponse>(change, CRITERION, row, false).await;
    }
    let mut moved = Vec::new();
    for name in BOUNDS {
        if let Some(value) = patch.sent(name)
            && value != column::<Option<&str>>(&old, name)?
        {
            moved.push(name);
        }
    }
    if !moved.is_empty() {
        let judged: i64 = sqlx::query_scalar(
            "SELECT (SELECT count(*) FROM oe_cc_inspection WHERE criterion_id = $1) \
             + (SELECT count(*) FROM oe_cc_material_record WHERE criterion_id = $1) \
             + (SELECT count(*) FROM oe_cc_test_result WHERE criterion_id = $1) \
             + (SELECT count(*) FROM oe_cc_asbuilt_record WHERE criterion_id = $1)",
        )
        .bind(row)
        .fetch_one(change.db())
        .await?;
        if judged > 0 {
            let code: &str = column(&old, "code")?;
            return Err(conflict(&format!(
                "Acceptance criterion {code} has {judged} record(s) judged against it, so its {} cannot change. \
                 Create a new criterion with the new bounds and clear the is_active flag on this one.",
                moved.join(", ")
            )));
        }
    }
    patch.store(&mut change, "oe_cc_acceptance_criterion", row, column(&old, "metadata")?).await?;
    plain::<AcceptanceCriterionResponse>(change, CRITERION, row, false).await
}

async fn delete_criterion(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, code FROM oe_cc_acceptance_criterion WHERE id = $1 FOR UPDATE";
    let row = ctx.id("criterion_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, "Acceptance criterion not found").await?;
    let (inspections, materials, tests, asbuilt, gates): (i64, i64, i64, i64, i64) = sqlx::query_as(
        "SELECT (SELECT count(*) FROM oe_cc_inspection WHERE criterion_id = $1), \
         (SELECT count(*) FROM oe_cc_material_record WHERE criterion_id = $1), \
         (SELECT count(*) FROM oe_cc_test_result WHERE criterion_id = $1), \
         (SELECT count(*) FROM oe_cc_asbuilt_record WHERE criterion_id = $1), \
         (SELECT count(*) FROM oe_cc_hold_gate WHERE criterion_id = $1)",
    )
    .bind(row)
    .fetch_one(change.db())
    .await?;
    let code: &str = column(&old, "code")?;
    keep_held(
        &format!("acceptance criterion {code}"),
        &[
            (inspections, "inspection", "inspections"),
            (materials, "material record", "material records"),
            (tests, "test result", "test results"),
            (asbuilt, "as-built record", "as-built records"),
            (gates, "hold gate", "hold gates"),
        ],
        "Point those records at another criterion first, or clear the is_active flag so this one stops being \
         offered on new records while the old ones stay readable.",
    )?;
    remove(&mut change, "DELETE FROM oe_cc_acceptance_criterion WHERE id = $1", row).await?;
    done(change, Reply::nothing())
}

// ── Inspections ──

pub(crate) const INSPECTION_TYPES: [&str; 5] = ["mir", "wir", "ir", "hidden_works", "acceptance"];
pub(crate) const PARTY_ROLES: [&str; 4] = ["qc", "qa", "tpi", "ahj"];
pub(crate) const POINTS: [&str; 4] = ["hold", "witness", "surveillance", "review"];
const INSPECTION_STATES: [&str; 7] = ["draft", "scheduled", "in_progress", "passed", "failed", "closed", "void"];
const RESULTS: [&str; 3] = ["pass", "fail", "conditional"];
const SEVERITIES: [&str; 4] = ["critical", "major", "minor", "observation"];
const NO_INSPECTION: &str = "Inspection not found";

struct InspectionChange(Patch);

impl Input for InspectionChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut patch = Patch::default();
        patch.texts(
            fields,
            &[
                ("title", 1, 500, false),
                ("description", 0, 10_000, true),
                ("location_description", 0, 500, true),
                ("activity_id", 0, 36, true),
                ("scheduled_at", 0, 40, true),
            ],
        )?;
        patch.choice(fields, "inspection_type", &INSPECTION_TYPES, false)?;
        patch.choice(fields, "party_role", &PARTY_ROLES, false)?;
        patch.choice(fields, "intervention_point", &POINTS, true)?;
        patch.choice(fields, "status", &INSPECTION_STATES, false)?;
        patch.reference(fields, "criterion_id")?;
        patch.meta(fields)?;
        Ok(Self(patch))
    }
}

async fn update_inspection(
    ctx: Ctx,
    user: Principal,
    InspectionChange(patch): InspectionChange,
    mut change: Change,
) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, status, inspection_number, criterion_id, metadata::text AS metadata \
         FROM oe_cc_inspection WHERE id = $1 FOR UPDATE";
    let row = ctx.id("inspection_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, NO_INSPECTION).await?;
    let status: &str = column(&old, "status")?;
    if ["closed", "void"].contains(&status) {
        return Err(bad(&format!(
            "This inspection is {status} and can no longer be edited. Create a new inspection to record any further work."
        )));
    }
    let next = patch.sent("status").flatten();
    let judged = |state: &str| state == "passed" || state == "failed";
    if let Some(next) = next.filter(|next| *next != status && judged(next)) {
        return Err(conflict(&format!(
            "An inspection becomes {next} only by recording its result, which stores who performed it and raises \
             the NCR a failure needs. Use the record-result action."
        )));
    }
    if judged(next.unwrap_or(status))
        && let Some(criterion) = patch.sent("criterion_id")
    {
        let stored: Option<&str> = column(&old, "criterion_id")?;
        if criterion.unwrap_or_default() != stored.unwrap_or_default() {
            let number: &str = column(&old, "inspection_number")?;
            return Err(conflict(&format!(
                "Inspection {number} carries a result judged against its criterion, so the criterion can no \
                     longer change. Reopen the inspection to re-inspect against another one."
            )));
        }
    }
    if !patch.is_empty() {
        patch.store(&mut change, "oe_cc_inspection", row, column(&old, "metadata")?).await?;
    }
    answer::<Inspection>(&ctx, change, INSPECTION, row).await
}

async fn delete_inspection(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, status, inspection_number FROM oe_cc_inspection WHERE id = $1 FOR UPDATE";
    let row = ctx.id("inspection_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, NO_INSPECTION).await?;
    let number: &str = column(&old, "inspection_number")?;
    let subject = format!("inspection {number}");
    keep_locked(
        &subject,
        column(&old, "status")?,
        &["passed", "failed", "closed", "void"],
        "An inspection that carries a result is the record of what was checked and by whom, so it stays on the \
         register.",
    )?;
    let (tests, gates, reports): (i64, i64, i64) = sqlx::query_as(
        "SELECT (SELECT count(*) FROM oe_cc_test_result WHERE inspection_id = $1), \
         (SELECT count(*) FROM oe_cc_hold_gate WHERE inspection_id = $1 \
          OR (attached_kind = 'inspection' AND attached_id = $1)), \
         (SELECT count(*) FROM oe_ncr_ncr WHERE linked_inspection_id = $1)",
    )
    .bind(row)
    .fetch_one(change.db())
    .await?;
    keep_held(
        &subject,
        &[
            (tests, "test result", "test results"),
            (gates, "hold gate", "hold gates"),
            (reports, "non-conformance report", "non-conformance reports"),
        ],
        "Detach or remove those records first.",
    )?;
    remove_linked::<Inspection>(&mut change, "DELETE FROM oe_cc_inspection WHERE id = $1", row).await?;
    done(change, Reply::nothing())
}

/// The body of a result, a review or a test outcome.
struct Sheet {
    result: String,
    measured: Option<String>,
    notes: Option<String>,
    at: Option<String>,
}

/// Only a pass is recorded here: a fail or a conditional result raises a non-conformance report.
fn passing(fields: &Fields, result: &str, at: &str) -> Result<Sheet, Stop> {
    let outcome = Sheet {
        result: fields.get(result, of_these(&RESULTS))?.required()?,
        measured: fields.get("measured_value", stripped(0, 80))?.optional(),
        notes: fields.get("notes", stripped(0, 10_000))?.optional(),
        at: fields.get(at, stripped(0, 40))?.optional(),
    };
    fields.get("ncr_severity", of_these(&SEVERITIES))?;
    if outcome.result != "pass" {
        return Err(Stop::Forward("an NCR is raised"));
    }
    Ok(outcome)
}

struct InspectionResult(Sheet);

impl Input for InspectionResult {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        passing(fields, "result", "performed_at").map(Self)
    }
}

async fn record_result(
    ctx: Ctx,
    user: Principal,
    InspectionResult(sent): InspectionResult,
    mut change: Change,
) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, status FROM oe_cc_inspection WHERE id = $1 FOR UPDATE";
    let row = ctx.id("inspection_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, NO_INSPECTION).await?;
    let status: &str = column(&old, "status")?;
    if !["draft", "scheduled", "in_progress"].contains(&status) {
        return Err(bad(&format!(
            "Cannot record a result on an inspection with status '{status}'. A result can only be recorded while \
             the inspection is open."
        )));
    }
    let mut update = Update::new("oe_cc_inspection");
    update.put("result", sent.result, "");
    update.put("status", "passed", "");
    update.put("measured_value", sent.measured, "");
    update.put("result_notes", sent.notes, "");
    update.put("performed_at", sent.at, "");
    update.put("performed_by", user.id.clone(), "");
    update.run(row, change.db()).await?;
    answer::<Inspection>(&ctx, change, INSPECTION, row).await
}

// ── Material records ──

pub(crate) const CERTIFICATES: [&str; 9] = ["2.1", "2.2", "3.1", "3.2", "dop", "ce", "ukca", "coc", "other"];
const OPEN_MATERIAL: [&str; 4] = ["draft", "submitted", "under_review", "superseded"];
const SETTLED_MATERIAL: [&str; 3] = ["accepted", "rejected", "superseded"];
const NO_MATERIAL: &str = "Material record not found";

/// Whether a validity window is surely in order. Python reads more forms of a date and answers the rest.
pub(crate) fn window(from: Option<&str>, until: Option<&str>) -> Result<(), Stop> {
    let (Some(from), Some(until)) = (from, until) else { return Ok(()) };
    if from.is_empty() || until.is_empty() {
        return Ok(());
    }
    let day = |value: &str| value.get(..10).and_then(text::day).ok_or(Stop::Forward("a date in another form"));
    if day(until)? < day(from)? { Err(Stop::Forward("dates that Python refuses")) } else { Ok(()) }
}

struct MaterialChange(Patch);

impl Input for MaterialChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut patch = Patch::default();
        patch.texts(
            fields,
            &[
                ("name", 1, 500, false),
                ("material_type", 0, 80, true),
                ("spec_grade", 0, 255, true),
                ("manufacturer", 0, 255, true),
                ("supplier", 0, 255, true),
                ("supplier_id", 0, 36, true),
                ("product_code", 0, 255, true),
                ("cert_number", 0, 120, true),
                ("cert_issuer", 0, 255, true),
                ("cert_document_id", 0, 36, true),
                ("dop_number", 0, 120, true),
                ("issued_at", 0, 40, true),
                ("valid_from", 0, 40, true),
                ("valid_until", 0, 40, true),
                ("batch_number", 0, 120, true),
                ("heat_number", 0, 120, true),
                ("lot_number", 0, 120, true),
                ("quantity", 0, 80, true),
                ("unit", 0, 40, true),
                ("po_id", 0, 36, true),
                ("gr_id", 0, 36, true),
                ("gr_item_id", 0, 36, true),
                ("received_at", 0, 40, true),
            ],
        )?;
        patch.choice(fields, "cert_type", &CERTIFICATES, true)?;
        patch.choice(fields, "status", &OPEN_MATERIAL, false)?;
        patch.reference(fields, "criterion_id")?;
        patch.flag(fields, "ce_marking")?;
        patch.flag(fields, "ukca_marking")?;
        patch.meta(fields)?;
        window(patch.sent("valid_from").flatten(), patch.sent("valid_until").flatten())?;
        Ok(Self(patch))
    }
}

async fn update_material(
    ctx: Ctx,
    user: Principal,
    MaterialChange(patch): MaterialChange,
    mut change: Change,
) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, status, metadata::text AS metadata \
         FROM oe_cc_material_record WHERE id = $1 FOR UPDATE";
    let row = ctx.id("material_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, NO_MATERIAL).await?;
    let status: &str = column(&old, "status")?;
    if SETTLED_MATERIAL.contains(&status) {
        return Err(bad(&format!(
            "This material record is {status} and can no longer be edited. Create a new record if the material or \
             its certificate changed."
        )));
    }
    if let Some(Some(criterion)) = patch.sent("criterion_id") {
        let found: Option<String> =
            sqlx::query_scalar(CRITERION_PROJECT).bind(criterion).fetch_optional(change.db()).await?;
        let found = found.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Acceptance criterion not found"))?;
        if found != column::<&str>(&old, "project_id")? {
            return Err(refused(StatusCode::NOT_FOUND, NO_CRITERION));
        }
    }
    if !patch.is_empty() {
        patch.store(&mut change, "oe_cc_material_record", row, column(&old, "metadata")?).await?;
    }
    answer::<Material>(&ctx, change, MATERIAL, row).await
}

async fn delete_material(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, status, record_number, reviewed_at \
         FROM oe_cc_material_record WHERE id = $1 FOR UPDATE";
    let row = ctx.id("material_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, NO_MATERIAL).await?;
    let number: &str = column(&old, "record_number")?;
    let subject = format!("material record {number}");
    keep_locked(
        &subject,
        column(&old, "status")?,
        &SETTLED_MATERIAL,
        "A conformity decision was recorded against it, and that decision is part of the evidence that the \
         material was accepted onto the works.",
    )?;
    if let Some(reviewed) = column::<Option<&str>>(&old, "reviewed_at")? {
        return Err(conflict(&format!(
            "This {subject} was reviewed on {reviewed} and cannot be deleted. A conformity decision is part of the \
             evidence that the material was accepted onto the works."
        )));
    }
    let tests: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_cc_test_result WHERE material_record_id = $1")
        .bind(row)
        .fetch_one(change.db())
        .await?;
    keep_held(
        &subject,
        &[(tests, "test result", "test results")],
        "Remove those test results first, or point them at the material record that replaces this one.",
    )?;
    remove_linked::<Material>(&mut change, "DELETE FROM oe_cc_material_record WHERE id = $1", row).await?;
    done(change, Reply::nothing())
}

struct Review(Sheet);

impl Input for Review {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        passing(fields, "decision", "reviewed_at").map(Self)
    }
}

async fn review_material(ctx: Ctx, user: Principal, Review(sent): Review, mut change: Change) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, status FROM oe_cc_material_record WHERE id = $1 FOR UPDATE";
    let row = ctx.id("material_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, NO_MATERIAL).await?;
    let status: &str = column(&old, "status")?;
    if !["draft", "submitted", "under_review"].contains(&status) {
        return Err(bad(&format!(
            "Cannot review a material record with status '{status}'. A decision can only be recorded while the \
             record is still open."
        )));
    }
    let mut update = Update::new("oe_cc_material_record");
    update.put("status", "accepted", "");
    update.put("review_notes", sent.notes, "");
    update.put("reviewed_at", sent.at, "");
    update.put("reviewed_by", user.id.clone(), "");
    update.run(row, change.db()).await?;
    answer::<Material>(&ctx, change, MATERIAL, row).await
}

// ── Test results ──

const TEST_STATES: [&str; 3] = ["draft", "recorded", "void"];
const NO_TEST: &str = "Test result not found";

struct TestChange(Patch);

impl Input for TestChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut patch = Patch::default();
        patch.texts(
            fields,
            &[
                ("title", 1, 500, false),
                ("description", 0, 10_000, true),
                ("inspection_id", 0, 36, true),
                ("sample_id", 0, 120, true),
                ("test_method", 0, 255, true),
                ("lab_name", 0, 255, true),
                ("lab_accreditation", 0, 120, true),
                ("measured_value", 0, 80, true),
                ("unit", 0, 40, true),
                ("sampled_at", 0, 40, true),
            ],
        )?;
        patch.choice(fields, "status", &TEST_STATES, false)?;
        patch.reference(fields, "material_record_id")?;
        patch.reference(fields, "criterion_id")?;
        patch.flag(fields, "is_accredited")?;
        patch.age = fields
            .get("specimen_age_days", whole(0, i64::from(i32::MAX)))?
            .sent()
            .map(|age| age.and_then(|age| i32::try_from(age).ok()));
        patch.meta(fields)?;
        Ok(Self(patch))
    }
}

async fn update_test(
    ctx: Ctx,
    user: Principal,
    TestChange(patch): TestChange,
    mut change: Change,
) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, status, metadata::text AS metadata \
         FROM oe_cc_test_result WHERE id = $1 FOR UPDATE";
    let row = ctx.id("result_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, NO_TEST).await?;
    let status: &str = column(&old, "status")?;
    if ["recorded", "void"].contains(&status) {
        return Err(bad(&format!(
            "This test result is {status} and can no longer be edited. Create a new test result to capture a re-test."
        )));
    }
    if patch.sent("status") == Some(Some("recorded")) {
        return Err(conflict(
            "A test result becomes recorded only by recording its outcome, which stores the result and raises the \
             NCR a fail needs. Use the record-result action.",
        ));
    }
    let project: &str = column(&old, "project_id")?;
    if let Some(Some(criterion)) = patch.sent("criterion_id") {
        let found: Option<String> =
            sqlx::query_scalar(CRITERION_PROJECT).bind(criterion).fetch_optional(change.db()).await?;
        let found = found.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Acceptance criterion not found"))?;
        if found != project {
            return Err(refused(StatusCode::NOT_FOUND, NO_CRITERION));
        }
    }
    if let Some(Some(material)) = patch.sent("material_record_id") {
        const SQL: &str = "SELECT project_id FROM oe_cc_material_record WHERE id = $1";
        let found: Option<String> = sqlx::query_scalar(SQL).bind(material).fetch_optional(change.db()).await?;
        let found = found.ok_or_else(|| refused(StatusCode::NOT_FOUND, NO_MATERIAL))?;
        if found != project {
            return Err(refused(StatusCode::NOT_FOUND, "Material record not found in this project"));
        }
    }
    if !patch.is_empty() {
        patch.store(&mut change, "oe_cc_test_result", row, column(&old, "metadata")?).await?;
    }
    answer::<TestResult>(&ctx, change, TEST, row).await
}

async fn delete_test(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, status, result_number FROM oe_cc_test_result WHERE id = $1 FOR UPDATE";
    let row = ctx.id("result_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, NO_TEST).await?;
    let number: &str = column(&old, "result_number")?;
    keep_locked(
        &format!("test result {number}"),
        column(&old, "status")?,
        &["recorded", "void"],
        "A recorded result is laboratory evidence about a sample. Record a re-test as a new result instead.",
    )?;
    remove_linked::<TestResult>(&mut change, "DELETE FROM oe_cc_test_result WHERE id = $1", row).await?;
    done(change, Reply::nothing())
}

struct TestOutcome(Sheet);

impl Input for TestOutcome {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        passing(fields, "result", "tested_at").map(Self)
    }
}

async fn record_test(
    ctx: Ctx,
    user: Principal,
    TestOutcome(sent): TestOutcome,
    mut change: Change,
) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, status FROM oe_cc_test_result WHERE id = $1 FOR UPDATE";
    let row = ctx.id("result_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, NO_TEST).await?;
    let status: &str = column(&old, "status")?;
    if status != "draft" {
        return Err(bad(&format!(
            "Cannot record a result on a test with status '{status}'. A result can only be recorded once, while the \
             test is still a draft."
        )));
    }
    let mut update = Update::new("oe_cc_test_result");
    update.put("result", sent.result, "");
    update.put("status", "recorded", "");
    update.put("measured_value", sent.measured, "");
    update.put("result_notes", sent.notes, "");
    update.put("tested_at", sent.at, "");
    update.put("performed_by", user.id.clone(), "");
    update.run(row, change.db()).await?;
    answer::<TestResult>(&ctx, change, TEST, row).await
}

// ── As-built records ──

pub(crate) const CAPTURES: [&str; 8] =
    ["laser_scan", "photogrammetry", "total_station", "gnss", "tape", "drone_lidar", "model_extract", "manual"];
pub(crate) const ACCURACIES: [&str; 3] = ["survey", "standard", "coarse"];
pub(crate) const SOURCES: [&str; 5] =
    ["pointcloud_scan", "pointcloud_registration", "takeoff_measurement", "cde_document", "manual"];
const ASBUILT_STATES: [&str; 4] = ["draft", "surveyed", "verified", "superseded"];
const NO_ASBUILT: &str = "As-built record not found";

struct AsBuiltChange(Patch);

impl Input for AsBuiltChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut patch = Patch::default();
        patch.texts(
            fields,
            &[
                ("title", 1, 500, false),
                ("discipline", 0, 50, true),
                ("location_description", 0, 500, true),
                ("instrument", 0, 255, true),
                ("instrument_calibration_ref", 0, 120, true),
                ("accuracy_value", 0, 80, true),
                ("accuracy_unit", 0, 40, true),
                ("coordinate_system", 0, 120, true),
                ("survey_date", 0, 40, true),
                ("surveyed_by", 0, 255, true),
                ("measured_value", 0, 80, true),
                ("source_ref", 0, 36, true),
                ("deviation_map_uri", 0, 2000, true),
            ],
        )?;
        patch.choice(fields, "capture_method", &CAPTURES, false)?;
        patch.choice(fields, "accuracy_class", &ACCURACIES, false)?;
        patch.choice(fields, "source_kind", &SOURCES, false)?;
        patch.choice(fields, "status", &ASBUILT_STATES, false)?;
        patch.reference(fields, "criterion_id")?;
        patch.reference(fields, "location_id")?;
        patch.meta(fields)?;
        Ok(Self(patch))
    }
}

async fn update_asbuilt(
    ctx: Ctx,
    user: Principal,
    AsBuiltChange(patch): AsBuiltChange,
    mut change: Change,
) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, status, record_number, measured_value, criterion_id, \
         metadata::text AS metadata FROM oe_cc_asbuilt_record WHERE id = $1 FOR UPDATE";
    let row = ctx.id("record_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, NO_ASBUILT).await?;
    let status: &str = column(&old, "status")?;
    if ["recorded", "void"].contains(&status) {
        return Err(bad(&format!(
            "This as-built record is {status} and can no longer be edited. A recorded record is part of the legal \
             record; create a new as-built for any change."
        )));
    }
    let project: &str = column(&old, "project_id")?;
    if let Some(Some(location)) = patch.sent("location_id") {
        const SQL: &str = "SELECT project_id FROM oe_locations_location WHERE id = $1";
        let found: Option<String> = sqlx::query_scalar(SQL).bind(location).fetch_optional(change.db()).await?;
        if found.as_deref() != Some(project) {
            return Err(Stop::Forward("a location of another project, which Python words"));
        }
    }
    if let Some(Some(criterion)) = patch.sent("criterion_id") {
        in_project(&mut change, CRITERION_PROJECT, criterion, project, NO_CRITERION).await?;
    }
    let number: &str = column(&old, "record_number")?;
    let next = patch.sent("status").flatten();
    if let Some(next) = next.filter(|next| *next != status) {
        let action = match next {
            "surveyed" => Some("record-survey"),
            "verified" => Some("verify"),
            _ => None,
        };
        if let Some(action) = action {
            return Err(conflict(&format!(
                "An as-built becomes {next} only through its {action} action, which checks the measured value \
                 against the acceptance criterion. Use that action."
            )));
        }
        if ["verified", "superseded"].contains(&status) && !(status == "verified" && next == "superseded") {
            return Err(conflict(&format!(
                "As-built {number} is {status}, the judged record of what was built. A verified record can only be \
                 superseded; create a new as-built for any change."
            )));
        }
    }
    if ["surveyed", "verified", "superseded"].contains(&status) && next.unwrap_or(status) != "draft" {
        let mut changed = Vec::new();
        for (name, shown) in [("measured_value", "measured value"), ("criterion_id", "criterion")] {
            if let Some(value) = patch.sent(name)
                && value.unwrap_or_default() != column::<Option<&str>>(&old, name)?.unwrap_or_default()
            {
                changed.push(shown);
            }
        }
        if !changed.is_empty() {
            let remedy = if status == "surveyed" {
                "Record the survey again to change it."
            } else {
                "Create a new as-built for any change."
            };
            return Err(conflict(&format!(
                "As-built {number} was surveyed against its criterion, so its {} can no longer change in place. \
                 {remedy}",
                changed.join(" and ")
            )));
        }
    }
    if !patch.is_empty() {
        patch.store(&mut change, "oe_cc_asbuilt_record", row, column(&old, "metadata")?).await?;
    }
    answer::<AsBuilt>(&ctx, change, ASBUILT, row).await
}

async fn delete_asbuilt(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, status, record_number FROM oe_cc_asbuilt_record WHERE id = $1 FOR UPDATE";
    let row = ctx.id("record_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, NO_ASBUILT).await?;
    let number: &str = column(&old, "record_number")?;
    keep_locked(
        &format!("as-built record {number}"),
        column(&old, "status")?,
        &["verified", "recorded", "superseded", "void"],
        "It has been judged against its acceptance criterion, and a verified as-built is part of the legal record \
         of what was built. Create a new as-built for any change.",
    )?;
    remove_linked::<AsBuilt>(&mut change, "DELETE FROM oe_cc_asbuilt_record WHERE id = $1", row).await?;
    done(change, Reply::nothing())
}

struct Survey {
    measured: Option<String>,
    deviation: Option<String>,
    accuracy: Option<String>,
    unit: Option<String>,
    date: Option<String>,
    notes: Option<String>,
}

impl Input for Survey {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let read = |name: &str, most: usize| fields.get(name, stripped(0, most)).map(oe_core::Field::optional);
        Ok(Self {
            measured: read("measured_value", 80)?,
            deviation: read("deviation_value", 80)?,
            accuracy: read("accuracy_value", 80)?,
            unit: read("accuracy_unit", 40)?,
            date: read("survey_date", 40)?,
            notes: read("notes", 10_000)?,
        })
    }
}

/// `compute_tolerance_result`
fn tolerance(
    rule: &str,
    lower: Option<&str>,
    upper: Option<&str>,
    measured: Option<&str>,
) -> Result<&'static str, Stop> {
    const UNKNOWN: &str = "not_assessed";
    let given = |value: Option<&str>| match value.filter(|value| !value.is_empty()) {
        Some(value) => number(value).map(Some),
        None => Ok(None),
    };
    if !["min", "max", "range"].contains(&rule) {
        return Ok(UNKNOWN);
    }
    let Some(measured) = given(measured)? else { return Ok(UNKNOWN) };
    let lower = if rule == "max" { None } else { given(lower)? };
    let upper = if rule == "min" { None } else { given(upper)? };
    if (rule != "max" && lower.is_none()) || (rule != "min" && upper.is_none()) {
        return Ok(UNKNOWN);
    }
    let mut within = true;
    if let Some(lower) = lower {
        within &= measured.compare(lower)?.is_ge();
    }
    if let Some(upper) = upper {
        within &= measured.compare(upper)?.is_le();
    }
    Ok(if within { "within" } else { "out_of_tolerance" })
}

async fn record_survey(ctx: Ctx, user: Principal, sent: Survey, mut change: Change) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, status, measured_value, criterion_id, surveyed_by, \
         metadata::text AS metadata FROM oe_cc_asbuilt_record WHERE id = $1 FOR UPDATE";
    let row = ctx.id("record_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, NO_ASBUILT).await?;
    let status: &str = column(&old, "status")?;
    if !["draft", "surveyed"].contains(&status) {
        return Err(bad(&format!(
            "Cannot record a survey on an as-built with status '{status}'. A survey can only be recorded while the \
             record is draft or surveyed."
        )));
    }
    let measured = match sent.measured {
        Some(value) => Some(value),
        None => column(&old, "measured_value")?,
    };
    let mut result = "not_assessed";
    if let Some(criterion) = column::<Option<&str>>(&old, "criterion_id")?.filter(|id| !id.is_empty()) {
        // Python reads other spellings of an id than the column is matched with here.
        if !text::is_id(criterion) {
            return Err(Stop::Forward("a criterion id in another form"));
        }
        const SQL: &str = "SELECT acceptance_rule, tolerance_lower, tolerance_upper \
             FROM oe_cc_acceptance_criterion WHERE id = $1";
        let found: Option<(String, Option<String>, Option<String>)> =
            sqlx::query_as(SQL).bind(criterion).fetch_optional(change.db()).await?;
        if let Some((rule, lower, upper)) = found {
            result = tolerance(&rule, lower.as_deref(), upper.as_deref(), measured.as_deref())?;
        }
    }
    let surveyed_by: Option<&str> = column(&old, "surveyed_by")?;
    let mut update = Update::new("oe_cc_asbuilt_record");
    update.put("status", "surveyed", "");
    update.put("measured_value", measured, "");
    update.put("tolerance_result", result, "");
    for (name, value) in [
        ("deviation_value", sent.deviation),
        ("accuracy_value", sent.accuracy),
        ("accuracy_unit", sent.unit),
        ("survey_date", sent.date),
    ] {
        if let Some(value) = value {
            update.put(name, value, "");
        }
    }
    if let Some(notes) = sent.notes {
        let notes = Map::from_iter([("survey_notes".to_owned(), Value::from(notes))]);
        update.put("metadata", merged(column(&old, "metadata")?, notes)?, "::text::json");
    }
    if surveyed_by.unwrap_or_default().is_empty() {
        update.put("surveyed_by", user.id.clone(), "");
    }
    update.run(row, change.db()).await?;
    answer::<AsBuilt>(&ctx, change, ASBUILT, row).await
}

/// Nothing of the body is used while the record is within tolerance, but it is checked.
struct Verify;

impl Input for Verify {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.get("notes", stripped(0, 10_000))?;
        fields.get("ncr_severity", of_these(&SEVERITIES))?;
        Ok(Self)
    }
}

async fn verify_asbuilt(ctx: Ctx, user: Principal, _: Verify, mut change: Change) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, status, tolerance_result FROM oe_cc_asbuilt_record WHERE id = $1 FOR UPDATE";
    let row = ctx.id("record_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, NO_ASBUILT).await?;
    let status: &str = column(&old, "status")?;
    if status != "surveyed" {
        return Err(bad(&format!(
            "Cannot verify an as-built with status '{status}'. Record the survey first, then verify."
        )));
    }
    if column::<Option<&str>>(&old, "tolerance_result")? == Some("out_of_tolerance") {
        return Err(Stop::Forward("an NCR is raised"));
    }
    let mut update = Update::new("oe_cc_asbuilt_record");
    update.put("status", "verified", "");
    update.run(row, change.db()).await?;
    answer::<AsBuilt>(&ctx, change, ASBUILT, row).await
}

// ── Hold gates ──

const ATTACHABLE: [&str; 4] = ["activity", "handover_package", "inspection", "cx_stage"];
const NO_GATE: &str = "Hold gate not found";

struct GateChange(Patch);

impl Input for GateChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut patch = Patch::default();
        patch.texts(
            fields,
            &[("title", 1, 500, false), ("description", 0, 10_000, true), ("attached_id", 0, 36, true)],
        )?;
        patch.choice(fields, "point_type", &POINTS, false)?;
        patch.choice(fields, "required_party_role", &PARTY_ROLES, false)?;
        patch.choice(fields, "attached_kind", &ATTACHABLE, true)?;
        patch.reference(fields, "inspection_id")?;
        patch.reference(fields, "criterion_id")?;
        patch.flag(fields, "blocks_progress")?;
        patch.meta(fields)?;
        Ok(Self(patch))
    }
}

async fn update_gate(
    ctx: Ctx,
    user: Principal,
    GateChange(patch): GateChange,
    mut change: Change,
) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, status, metadata::text AS metadata \
         FROM oe_cc_hold_gate WHERE id = $1 FOR UPDATE";
    let row = ctx.id("gate_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, NO_GATE).await?;
    let status: &str = column(&old, "status")?;
    if status != "pending" {
        return Err(bad(&format!(
            "This gate is {status} and can no longer be edited; only a pending gate is editable. Create a new gate \
             if a further check is needed."
        )));
    }
    let project: &str = column(&old, "project_id")?;
    if let Some(Some(criterion)) = patch.sent("criterion_id") {
        in_project(&mut change, CRITERION_PROJECT, criterion, project, NO_CRITERION).await?;
    }
    if let Some(Some(inspection)) = patch.sent("inspection_id") {
        const SQL: &str = "SELECT project_id FROM oe_cc_inspection WHERE id = $1";
        in_project(&mut change, SQL, inspection, project, "Inspection not found in this project").await?;
    }
    if !patch.is_empty() {
        patch.store(&mut change, "oe_cc_hold_gate", row, column(&old, "metadata")?).await?;
    }
    plain::<HoldGateResponse>(change, GATE, row, false).await
}

async fn delete_gate(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, status, gate_number FROM oe_cc_hold_gate WHERE id = $1 FOR UPDATE";
    let row = ctx.id("gate_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, NO_GATE).await?;
    let number: &str = column(&old, "gate_number")?;
    keep_locked(
        &format!("gate {number}"),
        column(&old, "status")?,
        &["released", "waived", "void"],
        "It carries the signed decision that let the work past this point, which is the record of who authorised it.",
    )?;
    remove(&mut change, "DELETE FROM oe_cc_hold_gate WHERE id = $1", row).await?;
    done(change, Reply::nothing())
}

// ── Handover packages ──

pub(crate) const REGIMES: [&str; 3] = ["taking_over", "substantial", "practical"];
pub(crate) const COMPLETIONS: [&str; 3] = ["whole", "sectional", "partial"];
const SEALED: [&str; 2] = ["issued", "revoked"];
const NO_HANDOVER: &str = "Handover package not found";

/// `^[a-z0-9][a-z0-9_]*$` of at most 40 characters.
pub(crate) fn regime_code(value: &Value) -> Option<String> {
    stripped(1, 40)(value).filter(|code| {
        !code.starts_with('_') && code.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
    })
}

pub(crate) fn references(value: &Value) -> Option<Value> {
    let items = value.as_array().filter(|items| items.len() <= 200)?;
    let item = stripped(0, usize::MAX);
    items.iter().map(|sent| item(sent).map(Value::from)).collect::<Option<Vec<_>>>().map(Value::Array)
}

struct HandoverChange(Patch);

impl Input for HandoverChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut patch = Patch::default();
        patch.texts(
            fields,
            &[("title", 1, 500, false), ("section_ref", 0, 255, true), ("certificate_no", 0, 120, true)],
        )?;
        patch.choice(fields, "completion_regime", &REGIMES, false)?;
        patch.choice(fields, "completion_type", &COMPLETIONS, false)?;
        let code = fields.get("regime_code", regime_code)?.sent();
        patch.put("regime_code", code, true)?;
        // A list of null is stored as the JSON value.
        patch.references =
            fields.get("package_refs", references)?.sent().map(|refs| dumps(&refs.unwrap_or(Value::Null)));
        patch.meta(fields)?;
        Ok(Self(patch))
    }
}

async fn update_handover(
    ctx: Ctx,
    user: Principal,
    HandoverChange(patch): HandoverChange,
    mut change: Change,
) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, status, metadata::text AS metadata \
         FROM oe_cc_handover_package WHERE id = $1 FOR UPDATE";
    let row = ctx.id("package_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, NO_HANDOVER).await?;
    let status: &str = column(&old, "status")?;
    if SEALED.contains(&status) {
        return Err(bad(&format!(
            "This handover package is {status} and can no longer be edited. Revoke the certificate first if it was \
             issued in error, or create a new package."
        )));
    }
    if !patch.is_empty() {
        patch.store(&mut change, "oe_cc_handover_package", row, column(&old, "metadata")?).await?;
    }
    answer::<Handover>(&ctx, change, HANDOVER, row).await
}

async fn delete_handover(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, status, package_number \
         FROM oe_cc_handover_package WHERE id = $1 FOR UPDATE";
    let row = ctx.id("package_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, NO_HANDOVER).await?;
    let number: &str = column(&old, "package_number")?;
    let subject = format!("handover package {number}");
    keep_locked(
        &subject,
        column(&old, "status")?,
        &SEALED,
        "A completion certificate was signed against it, and that certificate is the evidence behind a contractual \
         completion date.",
    )?;
    let gates: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_cc_hold_gate WHERE attached_kind = 'handover_package' AND attached_id = $1",
    )
    .bind(row)
    .fetch_one(change.db())
    .await?;
    keep_held(&subject, &[(gates, "hold gate", "hold gates")], "Detach those gates from the package first.")?;
    remove_linked::<Handover>(&mut change, "DELETE FROM oe_cc_handover_package WHERE id = $1", row).await?;
    done(change, Reply::nothing())
}

/// The check of the record is in the handler.
const fn holds(permission: &'static str) -> Access {
    Access::NoProject { permission: Some(permission), reason: OF_RECORD }
}

macro_rules! at {
    ($path:literal) => {
        concat!("/api/v1/construction-control/", $path)
    };
}

async fn revoke_handover(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    const LOCK: &str = "SELECT project_id, status FROM oe_cc_handover_package WHERE id = $1 FOR UPDATE";
    let row = ctx.id("package_id")?;
    let old = locked(&ctx, &user, &mut change, LOCK, row, NO_HANDOVER).await?;
    let status: &str = column(&old, "status")?;
    if status != "issued" {
        return Err(bad(&format!(
            "Cannot revoke a handover package with status '{status}'; only an issued package can be revoked"
        )));
    }
    let project: String = column::<&str>(&old, "project_id")?.to_owned();
    sqlx::query("UPDATE oe_cc_handover_package SET status = 'revoked', updated_at = clock_timestamp() WHERE id = $1")
        .bind(row)
        .execute(change.db())
        .await
        .map_err(failed)?;
    let found: Handover = sqlx::query_as(HANDOVER).bind(row).fetch_one(change.db()).await.map_err(failed)?;
    let mut rows = [found];
    link(&ctx, &mut rows).await?;
    let reply = Reply::json(&rows[0])?;
    let event = Event {
        name: "cc.handover.revoked",
        source_module: "construction_control",
        object: format!("handover_package:{row}"),
        data: json!({ "package_id": row, "project_id": project, "revoked_by": user.id }),
    };
    let history = History::Silent("Python writes no history for this change");
    Ok(change.done(reply, history, Events::Send(vec![event])))
}

pub fn declare(module: Module) -> Module {
    let criterion = at!("criteria/{criterion_id}");
    let inspection = at!("inspections/{inspection_id}");
    let material = at!("materials/{material_id}");
    let test = at!("test-results/{result_id}");
    let asbuilt = at!("asbuilt/{record_id}");
    let gate = at!("gates/{gate_id}");
    let package = at!("handover/{package_id}");
    let of_body = Access::ProjectInBody { permission: Some("cc.criterion.create"), rule: Rule::Shared };
    let (patch, post, delete) = (Method::PATCH, Method::POST, Method::DELETE);
    let on = State::On;
    let new_inspection = Access::ProjectInBody { permission: Some("cc.inspection.create"), rule: Rule::Shared };
    let new_material = Access::ProjectInBody { permission: Some("cc.material.create"), rule: Rule::Shared };
    let new_test = Access::ProjectInBody { permission: Some("cc.test.create"), rule: Rule::Shared };
    let new_asbuilt = Access::ProjectInBody { permission: Some("cc.asbuilt.create"), rule: Rule::Shared };
    let new_handover = Access::ProjectInBody { permission: Some("cc.handover.create"), rule: Rule::Shared };
    module
        .write_body("create_inspection", post.clone(), at!("inspections"), new_inspection, on, create_inspection)
        .write_body("create_material", post.clone(), at!("materials"), new_material, on, create_material)
        .write_body("create_test_result", post.clone(), at!("test-results"), new_test, on, create_test)
        .write_body("create_asbuilt", post.clone(), at!("asbuilt"), new_asbuilt, on, create_asbuilt)
        .write_body("create_handover_package", post.clone(), at!("handover"), new_handover, on, create_package)
        .write_body("create_criterion", post.clone(), at!("criteria"), of_body, on, create_criterion)
        .write_body("update_criterion", patch.clone(), criterion, holds("cc.criterion.update"), on, update_criterion)
        .write("delete_criterion", delete.clone(), criterion, holds("cc.criterion.delete"), on, delete_criterion)
        .write_body(
            "update_inspection",
            patch.clone(),
            inspection,
            holds("cc.inspection.update"),
            on,
            update_inspection,
        )
        .write("delete_inspection", delete.clone(), inspection, holds("cc.inspection.delete"), on, delete_inspection)
        .write_body(
            "record_inspection_result",
            post.clone(),
            at!("inspections/{inspection_id}/record-result"),
            holds("cc.inspection.record_result"),
            on,
            record_result,
        )
        .write_body("update_material", patch.clone(), material, holds("cc.material.update"), on, update_material)
        .write("delete_material", delete.clone(), material, holds("cc.material.delete"), on, delete_material)
        .write_body(
            "review_material",
            post.clone(),
            at!("materials/{material_id}/review"),
            holds("cc.material.review"),
            on,
            review_material,
        )
        .write_body("update_test_result", patch.clone(), test, holds("cc.test.update"), on, update_test)
        .write("delete_test_result", delete.clone(), test, holds("cc.test.delete"), on, delete_test)
        .write_body(
            "record_test_result",
            post.clone(),
            at!("test-results/{result_id}/record-result"),
            holds("cc.test.record_result"),
            on,
            record_test,
        )
        .write_body("update_asbuilt", patch.clone(), asbuilt, holds("cc.asbuilt.update"), on, update_asbuilt)
        .write("delete_asbuilt", delete.clone(), asbuilt, holds("cc.asbuilt.delete"), on, delete_asbuilt)
        .write_body(
            "record_asbuilt_survey",
            post.clone(),
            at!("asbuilt/{record_id}/record-survey"),
            holds("cc.asbuilt.update"),
            on,
            record_survey,
        )
        .write_body(
            "verify_asbuilt",
            post,
            at!("asbuilt/{record_id}/verify"),
            holds("cc.asbuilt.verify"),
            on,
            verify_asbuilt,
        )
        .write_body("update_gate", patch.clone(), gate, holds("cc.gate.update"), on, update_gate)
        .write("delete_gate", delete.clone(), gate, holds("cc.gate.delete"), on, delete_gate)
        .write_body("update_handover_package", patch, package, holds("cc.handover.update"), on, update_handover)
        .write("delete_handover_package", delete, package, holds("cc.handover.delete"), on, delete_handover)
        .write(
            "revoke_handover_package",
            Method::POST,
            at!("handover/{package_id}/revoke"),
            holds("cc.handover.issue"),
            on,
            revoke_handover,
        )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn holders() {
        assert_eq!(held_phrase(&[(0, "a", "as")]), None);
        assert_eq!(held_phrase(&[(1, "gate", "gates")]).as_deref(), Some("1 gate"));
        let three = [(2, "test", "tests"), (0, "x", "xs"), (1, "gate", "gates"), (3, "report", "reports")];
        assert_eq!(held_phrase(&three).as_deref(), Some("2 tests, 1 gate and 3 reports"));
    }

    #[test]
    fn tolerances() {
        let is = |rule, lower, upper, measured, expected: &str| {
            assert!(matches!(tolerance(rule, lower, upper, measured), Ok(found) if found == expected));
        };
        is("text", None, None, Some("1"), "not_assessed");
        is("min", Some("2"), None, Some("2.0"), "within");
        is("max", None, Some("2"), Some("2.1"), "out_of_tolerance");
        is("range", Some("1"), None, Some("2"), "not_assessed");
        is("range", Some("1"), Some("3"), Some(""), "not_assessed");
        assert!(tolerance("min", Some("1"), None, Some("12,5")).is_err());
    }
}
