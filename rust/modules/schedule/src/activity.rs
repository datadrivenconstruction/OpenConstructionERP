//! An activity as `router._activity_to_response` writes it.

use oe_core::{
    Money, Stop, moment,
    num::{float_of, sure},
    stored::{Record, Stored},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Value, json};

pub const SELECT: &str = concat!(
    "SELECT t.id, t.schedule_id, t.parent_id, t.name, t.description, t.wbs_code, t.start_date, t.end_date, ",
    "t.duration_days, t.progress_pct, t.status, t.activity_type, t.dependencies::text AS dependencies, ",
    "t.resources::text AS resources, t.boq_position_ids::text AS boq_position_ids, t.color, t.sort_order, ",
    "t.metadata::text AS metadata, ",
    moment!("t.created_at"),
    " AS created_at, ",
    moment!("t.updated_at"),
    " AS updated_at, t.early_start, t.early_finish, t.late_start, t.late_finish, t.total_float, t.free_float, ",
    "t.is_critical, t.client_visible, t.task_type, t.constraint_type, t.constraint_date, t.activity_code, ",
    "t.bim_element_ids::text AS bim_element_ids, t.calendar_id, t.assignee_id, t.assignee_text, t.cost_planned, ",
    "t.cost_actual, t.percent_complete_type, t.remaining_duration, t.budgeted_units, t.installed_units ",
    "FROM oe_schedule_activity t "
);

#[derive(sqlx::FromRow)]
pub struct ActivityRow {
    id: String,
    schedule_id: String,
    parent_id: Option<String>,
    name: String,
    description: String,
    wbs_code: String,
    start_date: String,
    end_date: String,
    duration_days: i32,
    progress_pct: String,
    status: String,
    activity_type: String,
    pub dependencies: Stored<Option<Vec<Value>>>,
    resources: Stored<Option<Vec<Record>>>,
    boq_position_ids: Stored<Option<Vec<String>>>,
    color: String,
    pub sort_order: i32,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
    pub early_start: Option<String>,
    early_finish: Option<String>,
    late_start: Option<String>,
    late_finish: Option<String>,
    total_float: Option<i32>,
    free_float: Option<i32>,
    is_critical: bool,
    client_visible: bool,
    task_type: String,
    constraint_type: Option<String>,
    constraint_date: Option<String>,
    activity_code: Option<String>,
    bim_element_ids: Option<Stored<Option<Vec<String>>>>,
    calendar_id: Option<String>,
    assignee_id: Option<String>,
    assignee_text: Option<String>,
    pub cost_planned: Option<Money>,
    pub cost_actual: Option<Money>,
    percent_complete_type: String,
    remaining_duration: Option<i32>,
    pub budgeted_units: Option<Money>,
    pub installed_units: Option<Money>,
}

#[derive(Serialize)]
pub struct Activity {
    id: String,
    schedule_id: String,
    parent_id: Option<String>,
    name: String,
    description: String,
    wbs_code: String,
    start_date: String,
    end_date: String,
    duration_days: i32,
    progress_pct: f64,
    // Python does not copy the two actual dates into the answer.
    actual_start: (),
    actual_end: (),
    status: String,
    activity_type: String,
    dependencies: Vec<Value>,
    resources: Vec<Record>,
    boq_position_ids: Vec<String>,
    color: String,
    sort_order: i32,
    #[serde(rename = "metadata_")]
    metadata: Record,
    created_at: String,
    updated_at: String,
    early_start: Option<String>,
    early_finish: Option<String>,
    late_start: Option<String>,
    late_finish: Option<String>,
    total_float: Option<i32>,
    free_float: Option<i32>,
    is_critical: bool,
    client_visible: bool,
    task_type: &'static str,
    constraint_type: Option<String>,
    constraint_date: Option<String>,
    activity_code: Option<String>,
    bim_element_ids: Option<Vec<String>>,
    calendar_id: Option<String>,
    assignee_id: Option<String>,
    assignee_text: Option<String>,
    cost_planned: Option<Money>,
    cost_actual: Option<Money>,
    percent_complete_type: String,
    remaining_duration: Option<i32>,
    budgeted_units: Option<Money>,
    installed_units: Option<Money>,
}

/// `_str_to_float`: what is no finite number counts as zero.
pub fn number(text: &str) -> Result<f64, Stop> {
    sure(float_of(text)?.unwrap_or(0.0))
}

/// A stored amount that goes through `float` into a `Decimal` and is written as one.
pub fn cost(text: &str) -> Result<String, Stop> {
    Ok(format!("{:?}", number(text)?))
}

/// `task_types.normalize_task_type`.
fn task_type(stored: &str) -> &'static str {
    let text = py_strip(stored).to_lowercase();
    ["construct", "demolish", "temporary", "install", "maintain"]
        .into_iter()
        .find(|known| *known == text)
        .unwrap_or("construct")
}

/// `router._normalize_dependencies`: a bare id is a finish-to-start link without lag.
fn dependencies(stored: Option<Vec<Value>>) -> Result<Vec<Value>, Stop> {
    stored
        .unwrap_or_default()
        .into_iter()
        .map(|link| match link {
            Value::String(id) => Ok(json!({"activity_id": id, "type": "FS", "lag_days": 0})),
            Value::Object(_) => Ok(link),
            _ => Err(Stop::Forward("a link of another shape")),
        })
        .collect()
}

pub fn activity(row: ActivityRow) -> Result<Activity, Stop> {
    Ok(Activity {
        progress_pct: number(&row.progress_pct)?,
        actual_start: (),
        actual_end: (),
        dependencies: dependencies(row.dependencies.0)?,
        resources: row.resources.0.unwrap_or_default(),
        boq_position_ids: row.boq_position_ids.0.unwrap_or_default(),
        task_type: task_type(&row.task_type),
        bim_element_ids: row.bim_element_ids.and_then(|ids| ids.0),
        percent_complete_type: if row.percent_complete_type.is_empty() {
            "physical".into()
        } else {
            row.percent_complete_type
        },
        id: row.id,
        schedule_id: row.schedule_id,
        parent_id: row.parent_id,
        name: row.name,
        description: row.description,
        wbs_code: row.wbs_code,
        start_date: row.start_date,
        end_date: row.end_date,
        duration_days: row.duration_days,
        status: row.status,
        activity_type: row.activity_type,
        color: row.color,
        sort_order: row.sort_order,
        metadata: row.metadata.0,
        created_at: row.created_at,
        updated_at: row.updated_at,
        early_start: row.early_start,
        early_finish: row.early_finish,
        late_start: row.late_start,
        late_finish: row.late_finish,
        total_float: row.total_float,
        free_float: row.free_float,
        is_critical: row.is_critical,
        client_visible: row.client_visible,
        constraint_type: row.constraint_type,
        constraint_date: row.constraint_date,
        activity_code: row.activity_code,
        calendar_id: row.calendar_id,
        assignee_id: row.assignee_id,
        assignee_text: row.assignee_text,
        cost_planned: row.cost_planned,
        cost_actual: row.cost_actual,
        remaining_duration: row.remaining_duration,
        budgeted_units: row.budgeted_units,
        installed_units: row.installed_units,
    })
}
