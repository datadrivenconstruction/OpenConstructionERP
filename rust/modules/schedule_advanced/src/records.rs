//! Work calendars. Their lists are read here, so that a stored value of another shape, which
//! Python would convert, is left to Python.

use oe_core::{
    Money, Stop,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

macro_rules! calendar {
    () => {
        concat!(
            "SELECT c.id, c.project_id, c.name, c.work_days::text AS work_days, c.work_hours_per_day, ",
            "c.holidays::text AS holidays, c.special_shifts::text AS special_shifts, c.is_default, ",
            oe_core::moment!("c.created_at"),
            " AS created_at, ",
            oe_core::moment!("c.updated_at"),
            " AS updated_at FROM oe_schedule_advanced_calendar c "
        )
    };
}

#[derive(sqlx::FromRow)]
pub struct Row {
    id: Id,
    project_id: Id,
    name: String,
    work_days: String,
    work_hours_per_day: Money,
    holidays: Stored<Vec<String>>,
    special_shifts: Stored<Record>,
    is_default: bool,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
pub struct Calendar {
    id: Id,
    project_id: Id,
    name: String,
    work_days: Vec<i64>,
    work_hours_per_day: Money,
    holidays: Vec<String>,
    special_shifts: Record,
    is_default: bool,
    created_at: String,
    updated_at: String,
}

impl Calendar {
    pub fn new(row: Row) -> Result<Self, Stop> {
        Ok(Self {
            work_days: serde_json::from_str(&row.work_days)
                .map_err(|_| Stop::Forward("work days that are no list of whole numbers"))?,
            id: row.id,
            project_id: row.project_id,
            name: row.name,
            work_hours_per_day: row.work_hours_per_day,
            holidays: row.holidays.0,
            special_shifts: row.special_shifts.0,
            is_default: row.is_default,
            created_at: row.created_at,
            updated_at: row.updated_at,
        })
    }
}
