//! The brief of a project and what its rules read.

use std::collections::HashMap;

use oe_core::{
    Ctx, Stop,
    body::day,
    catalogues::{self, Pin},
    governance,
    stored::{Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, PgConnection};
use time::Date;

use crate::{
    KIND, NAMED, rules,
    specification::{self, REQUIREMENTS},
};

#[derive(FromRow)]
pub struct Brief {
    pub id: String,
    pub status: String,
    pub catalogue_source: String,
    pub catalogue_id: String,
    pub catalogue_version: i32,
    pub version: i32,
    pub title: String,
    pub summary: String,
    pub requirement_set_id: Option<String>,
    pub schedule_id: Option<String>,
    pub operation_proof_date: Option<String>,
    pub governance_document_id: Option<String>,
    pub submitted_by: Option<String>,
    pub submitted_at: Option<String>,
    pub approved_by: Option<String>,
    pub approved_at: Option<String>,
    pub approval_source: String,
    pub bound_snapshot: String,
    pub bound_requirements_hash: Option<String>,
}

macro_rules! brief_sql {
    ($lock:literal) => {
        concat!(
            "SELECT id, status, catalogue_source, catalogue_id, catalogue_version, version, title, summary, requirement_set_id, \
             schedule_id, operation_proof_date::text AS operation_proof_date, governance_document_id, submitted_by, \
             replace(to_char(submitted_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
                     '.000000+', '+') AS submitted_at, approved_by, \
             replace(to_char(approved_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
                     '.000000+', '+') AS approved_at, approval_source, \
             COALESCE(bound_snapshot::text, 'null') AS bound_snapshot, bound_requirements_hash \
             FROM oe_engbrief_brief WHERE project_id = $1",
            $lock
        )
    };
}

pub async fn brief(ctx: &Ctx, db: &mut PgConnection, lock: bool) -> Result<Option<Brief>, Stop> {
    let sql = if lock { brief_sql!(" FOR UPDATE") } else { brief_sql!("") };
    sqlx::query_as(sql).bind(ctx.project()?).fetch_optional(db).await.map_err(failed)
}

pub async fn required(ctx: &Ctx, db: &mut PgConnection, lock: bool) -> Result<Brief, Stop> {
    brief(ctx, db, lock).await?.ok_or(Stop::Forward("a project without a brief"))
}

/// A day as the database writes it.
pub fn date(text: Option<&str>) -> Result<Option<Date>, Stop> {
    let read = |text: &str| day(&Value::from(text)).ok_or(Stop::Forward("a day in another form"));
    text.map(read).transpose()
}

pub fn catalogue(ctx: &Ctx, brief: &Brief) -> Result<rules::Catalogue, Stop> {
    let pin = Pin {
        catalogue_source: brief.catalogue_source.clone(),
        catalogue_id: brief.catalogue_id.clone(),
        catalogue_version: brief.catalogue_version,
    };
    let body = (*catalogues::pinned(ctx, KIND, &pin, NAMED)?).clone();
    serde_json::from_value(Value::Object(body)).map_err(|_| Stop::Forward("a catalogue in another form"))
}

pub async fn gates(ctx: &Ctx) -> Result<Vec<governance::Gate>, Stop> {
    match governance::catalogue(ctx).await? {
        Some(model) => governance::gates(ctx, &model).await,
        None => Ok(Vec::new()),
    }
}

/// A milestone with the fields in the order of `milestone_dict`.
#[derive(Serialize, FromRow)]
pub struct Milestone {
    pub id: String,
    pub code: String,
    pub kind_code: String,
    pub name: String,
    pub planned_date: Option<String>,
    pub lead_days: i32,
    pub successor_id: Option<String>,
    pub gate_code: Option<String>,
    pub permit_requirement_id: Option<String>,
    pub activity_id: Option<String>,
}

pub async fn milestones(ctx: &Ctx, db: &mut PgConnection) -> Result<Vec<Milestone>, Stop> {
    let sql = "SELECT id, code, kind_code, name, planned_date::text AS planned_date, lead_days, successor_id, \
               gate_code, permit_requirement_id, activity_id FROM oe_engbrief_milestone \
               WHERE project_id = $1 ORDER BY sort_order, code";
    sqlx::query_as(sql).bind(ctx.project()?).fetch_all(db).await.map_err(failed)
}

pub fn ruled(rows: &[Milestone]) -> Result<Vec<rules::Milestone>, Stop> {
    let one = |row: &Milestone| {
        Ok(rules::Milestone {
            id: row.id.clone(),
            code: row.code.clone(),
            kind_code: row.kind_code.clone(),
            planned: date(row.planned_date.as_deref())?,
            lead_days: row.lead_days,
            successor: row.successor_id.clone(),
            gate_code: row.gate_code.clone(),
            activity: row.activity_id.clone(),
        })
    };
    rows.iter().map(one).collect()
}

pub async fn requirements(db: &mut PgConnection, brief: &Brief) -> Result<Vec<specification::Requirement>, Stop> {
    let Some(set) = &brief.requirement_set_id else { return Ok(Vec::new()) };
    let sql = sqlx::AssertSqlSafe(format!("{REQUIREMENTS} ORDER BY created_at"));
    sqlx::query_as(sql).bind(set).fetch_all(db).await.map_err(failed)
}

/// The first day of each of these activities of the brief's schedule.
async fn activities(db: &mut PgConnection, brief: &Brief, ids: &[&str]) -> Result<HashMap<String, String>, Stop> {
    let Some(schedule) = brief.schedule_id.as_ref().filter(|_| !ids.is_empty()) else { return Ok(HashMap::new()) };
    let sql = "SELECT id, left(COALESCE(start_date, 'None'), 10) FROM oe_schedule_activity \
                WHERE schedule_id = $1 AND id = ANY($2)";
    let rows: Vec<(String, String)> =
        sqlx::query_as(sql).bind(schedule).bind(ids).fetch_all(db).await.map_err(failed)?;
    Ok(rows.into_iter().collect())
}

/// `_rule_inputs`, with the requirements as the hash reads them.
pub struct Loaded {
    pub catalogue: rules::Catalogue,
    pub inputs: rules::Inputs,
    pub rows: Vec<Milestone>,
    pub gates: Vec<governance::Gate>,
}

pub async fn inputs(ctx: &Ctx, db: &mut PgConnection, brief: &Brief) -> Result<Loaded, Stop> {
    let project = ctx.project()?;
    let catalogue = catalogue(ctx, brief)?;
    let rows = milestones(ctx, db).await?;
    if rows.iter().any(|row| row.permit_requirement_id.is_some()) {
        return Err(Stop::Forward("the state of a permit requirement"));
    }
    let gates = gates(ctx).await?;
    let requirements = requirements(db, brief).await?;
    let sql = "SELECT id, topic_code, decision, COALESCE(NULLIF(requirement_ids::text, 'null'), '[]') \
                 FROM oe_engbrief_concept WHERE project_id = $1 ORDER BY sort_order, code";
    let concepts: Vec<(String, String, String, Stored<Vec<String>>)> =
        sqlx::query_as(sql).bind(project).fetch_all(&mut *db).await.map_err(failed)?;
    let sql = "SELECT id, kind_code, unit, COALESCE(quantity > 0 AND quantity <> 'NaN', false) \
                 FROM oe_engbrief_programme WHERE project_id = $1 ORDER BY sort_order, code";
    let programme: Vec<(String, String, String, bool)> =
        sqlx::query_as(sql).bind(project).fetch_all(&mut *db).await.map_err(failed)?;
    let linked: Vec<&str> = rows.iter().filter_map(|row| row.activity_id.as_deref()).collect();
    let activities = activities(db, brief, &linked).await?;
    let inputs = rules::Inputs {
        requirements: requirements.iter().map(specification::Requirement::ruled).collect(),
        concepts: concepts
            .into_iter()
            .map(|(id, topic_code, decision, ids)| rules::Concept { id, topic_code, decision, requirement_ids: ids.0 })
            .collect(),
        programme: programme
            .into_iter()
            .map(|(id, kind_code, unit, counted)| rules::Line { id, kind_code, unit, counted })
            .collect(),
        milestones: ruled(&rows)?,
        gates: gates
            .iter()
            .map(|gate| rules::Gate {
                code: gate.code.clone(),
                status: gate.status.clone(),
                target: gate.target_date,
                activity: gate.schedule_activity_id.as_ref().map(|id| id.0.clone()),
            })
            .collect(),
        operation_proof: date(brief.operation_proof_date.as_deref())?,
        activities,
    };
    Ok(Loaded { catalogue, inputs, rows, gates })
}
