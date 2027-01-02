//! What the writes of the frame share: the worded refusals, the frame row and the changed columns.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Principal, Refusal, Stop, Update,
    catalogues::{self, Pin},
    moment, new_id,
    stored::Record,
};
use serde_json::{Map, Value, json};
use std::{collections::HashMap, sync::Arc};

use crate::{FRAME, KIND, NAMED};

/// `as_detail` of an error of the module, in the language of the reader.
pub(crate) fn refuse(ctx: &Ctx, status: StatusCode, code: &str, info: Option<&str>, violations: Vec<Value>) -> Stop {
    let key = format!("hse_frame.errors.{code}");
    let said = ctx.texts("modules/hse_frame/messages").and_then(|texts| texts.say(&key, &[]));
    let message = match said {
        Ok(message) => message,
        Err(stop) => return stop,
    };
    let mut detail = json!({"code": code, "message_key": key, "message": message});
    if !violations.is_empty() {
        detail["violations"] = violations.into();
    }
    if let Some(info) = info.filter(|info| !info.is_empty()) {
        detail["info"] = info.into();
    }
    Refusal::new(status, detail).into()
}

pub(crate) fn missing(ctx: &Ctx, code: &str) -> Stop {
    refuse(ctx, StatusCode::NOT_FOUND, code, None, Vec::new())
}

pub(crate) fn conflict(ctx: &Ctx, code: &str, info: Option<&str>) -> Stop {
    refuse(ctx, StatusCode::CONFLICT, code, info, Vec::new())
}

pub(crate) fn unfit(ctx: &Ctx, code: &str, info: Option<&str>) -> Stop {
    refuse(ctx, StatusCode::UNPROCESSABLE_ENTITY, code, info, Vec::new())
}

/// `FrameOut` of the frame of the project `$1`.
const ROW: &str = concat!(
    "SELECT json_build_object('id', f.id, 'project_id', f.project_id, 'catalogue_source', f.catalogue_source, ",
    "'catalogue_id', f.catalogue_id, 'catalogue_version', f.catalogue_version, 'state', f.state, ",
    "'governance_doc_id', f.governance_doc_id, 'planned_start', f.planned_start, ",
    "'duration_working_days', f.duration_working_days, 'peak_workers', f.peak_workers, ",
    "'person_days', f.person_days, 'employers_count', f.employers_count, ",
    "'hazardous_work_codes', f.hazardous_work_codes, 'hazardous_works_assessed', f.hazardous_works_assessed, ",
    "'advance_notice_sent_on', f.advance_notice_sent_on, ",
    "'advance_notice_reference', f.advance_notice_reference, 'plan_status', f.plan_status, ",
    "'plan_issued_on', f.plan_issued_on, 'plan_document_id', f.plan_document_id, ",
    "'later_works_status', f.later_works_status, 'notes', f.notes, 'submitted_by', f.submitted_by, ",
    "'submitted_at', ",
    moment!("f.submitted_at"),
    ", 'approved_by', f.approved_by, 'approved_at', ",
    moment!("f.approved_at"),
    ", 'version', f.version)::text FROM oe_hsef_frame f WHERE f.project_id = $1"
);

fn record(text: &str) -> Result<Record, Stop> {
    serde_json::from_str(text).map_err(|_| Stop::Forward("a frame Rust cannot write"))
}

pub(crate) async fn found(ctx: &Ctx) -> Result<Option<Record>, Stop> {
    let row: Option<String> = sqlx::query_scalar(ROW).bind(ctx.project()?).fetch_optional(&ctx.pool).await?;
    row.as_deref().map(record).transpose()
}

/// The frame under a lock, if the project has one.
pub(crate) async fn locked(ctx: &Ctx, change: &mut Change) -> Result<Option<Record>, Stop> {
    let row: Option<String> = sqlx::query_scalar(sqlx::AssertSqlSafe(format!("{ROW} FOR UPDATE")))
        .bind(ctx.project()?)
        .fetch_optional(change.db())
        .await?;
    row.as_deref().map(record).transpose()
}

pub(crate) async fn required(ctx: &Ctx, change: &mut Change) -> Result<Record, Stop> {
    locked(ctx, change).await?.ok_or_else(|| missing(ctx, "frame_missing"))
}

/// `ensure_frame`: the first write of a project gives it the frame of its country.
pub(crate) async fn ensure(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Record, Stop> {
    if let Some(frame) = locked(ctx, change).await? {
        return Ok(frame);
    }
    let pin = catalogues::default_pin(ctx, KIND).await?;
    sqlx::query(
        "INSERT INTO oe_hsef_frame (id, created_at, updated_at, project_id, catalogue_source, catalogue_id, \
         catalogue_version, state, hazardous_work_codes, hazardous_works_assessed, advance_notice_reference, \
         plan_status, later_works_status, notes, created_by, version) \
         SELECT $1, t, t, $2, $3, $4, $5, 'draft', '[]'::json, false, '', 'not_started', 'not_started', '', $6, 1 \
         FROM clock_timestamp() t ON CONFLICT (project_id) DO NOTHING",
    )
    .bind(new_id())
    .bind(ctx.project()?)
    .bind(&pin.catalogue_source)
    .bind(&pin.catalogue_id)
    .bind(pin.catalogue_version)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    required(ctx, change).await
}

pub(crate) fn text<'a>(row: &'a Record, name: &str) -> &'a str {
    row.get(name).and_then(Value::as_str).unwrap_or_default()
}

pub(crate) fn whole(row: &Record, name: &str) -> Option<i64> {
    row.get(name).and_then(Value::as_i64)
}

/// `FRAME_EDITABLE`
pub(crate) fn editable(frame: &Record) -> bool {
    matches!(text(frame, "state"), "draft" | "revising")
}

pub(crate) fn draft(ctx: &Ctx, frame: &Record) -> Result<(), Stop> {
    if editable(frame) { Ok(()) } else { Err(conflict(ctx, "frame_not_editable", Some(text(frame, "state")))) }
}

/// `_open`: there is a frame and it may be changed.
pub(crate) async fn open(ctx: &Ctx, change: &mut Change) -> Result<Record, Stop> {
    let frame = required(ctx, change).await?;
    draft(ctx, &frame)?;
    Ok(frame)
}

/// The catalogue of the frame with those it extends merged in; without a frame that of the country.
pub(crate) async fn catalogue(ctx: &Ctx, frame: Option<&Record>) -> Result<Record, Stop> {
    let pin = match frame {
        Some(frame) => Pin {
            catalogue_source: text(frame, "catalogue_source").to_owned(),
            catalogue_id: text(frame, "catalogue_id").to_owned(),
            catalogue_version: whole(frame, "catalogue_version").and_then(|v| i32::try_from(v).ok()).unwrap_or(1),
        },
        None => match catalogues::pin(ctx, FRAME).await? {
            Some(pin) => pin,
            None => catalogues::default_pin(ctx, KIND).await?,
        },
    };
    catalogues::pinned(ctx, KIND, &pin, NAMED)?;
    let merged: Arc<HashMap<String, Record>> = ctx.registry("tables/hse_frame_catalogues.json")?;
    merged.get(&pin.catalogue_id).cloned().ok_or(Stop::Forward("a catalogue that was not exported"))
}

/// The entries of one group of a catalogue.
pub(crate) fn entries<'a>(catalogue: &'a Record, group: &str) -> Vec<&'a Map<String, Value>> {
    let listed = catalogue.get(group).and_then(Value::as_array).into_iter().flatten();
    listed.filter_map(Value::as_object).collect()
}

pub(crate) fn has_code(catalogue: &Record, group: &str, code: &str) -> bool {
    entries(catalogue, group).iter().any(|entry| text(entry, "code") == code)
}

/// The columns of one row that get another value.
pub(crate) struct Patch {
    pub row: Record,
    update: Update,
}

impl Patch {
    pub(crate) fn of(table: &'static str, row: Record) -> Self {
        Self { row, update: Update::new(table) }
    }

    /// `cast` is the type of the column: `""`, `"::int"`, `"::date"` and so on.
    pub(crate) fn set(&mut self, column: &'static str, cast: &'static str, value: Value) {
        if self.row.get(column) == Some(&value) {
            return;
        }
        let bound = match &value {
            Value::Null => None,
            Value::String(text) => Some(text.clone()),
            other => Some(other.to_string()),
        };
        self.update.put(column, bound, cast);
        self.row.insert(column.to_owned(), value);
    }

    /// Write the row. A `versioned` one counts the change, as the lock column of Python does.
    pub(crate) async fn write(
        mut self,
        versioned: bool,
        change: &mut Change,
    ) -> Result<(Record, Option<String>), Stop> {
        if versioned && self.update.changes() {
            let next = whole(&self.row, "version").unwrap_or(1) + 1;
            self.set("version", "::int", next.into());
        }
        let id = text(&self.row, "id").to_owned();
        let updated = self.update.run(&id, change.db()).await?;
        Ok((self.row, updated))
    }
}

pub(crate) fn object(value: Value) -> Record {
    match value {
        Value::Object(map) => map,
        _ => Map::new(),
    }
}
