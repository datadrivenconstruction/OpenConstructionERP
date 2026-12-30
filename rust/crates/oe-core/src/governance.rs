//! What other modules read of the stage gates of a project, `project_governance/public.py`. Only a
//! catalogue that ships with the code is read here.

use std::{collections::HashMap, sync::Arc};

use serde::{Deserialize, Serialize};
use sqlx::FromRow;
use time::Date;

use crate::{
    Ctx, Stop,
    catalogues::{self, Pin},
    stored::{Id, Record, failed},
    text::day,
};

const KIND: &str = "phase_model";

#[derive(Deserialize)]
pub struct Phase {
    pub code: String,
    pub order: i64,
    #[serde(default)]
    pub enables: Vec<String>,
}

#[derive(Deserialize)]
pub struct Point {
    pub code: String,
    pub to_phase: String,
    pub name_key: Option<String>,
    pub labels: Option<Record>,
}

#[derive(Deserialize)]
pub struct Document {
    pub code: String,
    pub area: String,
    #[serde(default)]
    pub hosts: Vec<String>,
}

/// The parts of a phase model that other modules ask about.
#[derive(Deserialize)]
pub struct Catalogue {
    pub phases: Vec<Phase>,
    pub gates: Vec<Point>,
    pub document_types: Vec<Document>,
}

impl Catalogue {
    /// The document type another module writes into.
    #[must_use]
    pub fn host(&self, subject: &str) -> Option<&Document> {
        self.document_types.iter().find(|document| document.hosts.iter().any(|host| host == subject))
    }

    fn label(&self, code: &str) -> Label {
        let point = self.gates.iter().find(|point| point.code == code);
        Label {
            key: point.and_then(|point| point.name_key.clone()).filter(|key| !key.is_empty()),
            text: point.and_then(|point| point.labels.clone()).filter(|labels| !labels.is_empty()),
        }
    }
}

/// `project_catalogue`: nothing for a project without stage gates or with a pin that leads nowhere.
pub async fn catalogue(ctx: &Ctx) -> Result<Option<Arc<Catalogue>>, Stop> {
    let sql = "SELECT catalogue_source, catalogue_id, catalogue_version FROM oe_governance_model WHERE project_id = $1";
    let pin: Option<Pin> = sqlx::query_as(sql).bind(ctx.project()?).fetch_optional(&ctx.pool).await?;
    let Some(pin) = pin else { return Ok(None) };
    if pin.catalogue_source != "shipped" {
        return Err(Stop::Forward("a phase model that does not come with the code"));
    }
    if catalogues::body(ctx, KIND, &pin.catalogue_id, Some(pin.catalogue_version.into()))?.is_none() {
        return Ok(None);
    }
    ctx.registry(format!("tables/catalogues/{KIND}/{}.json", pin.catalogue_id)).map(Some)
}

/// A name that is a key of the texts or is written out by language.
#[derive(Debug, Clone, Serialize)]
pub struct Label {
    pub key: Option<String>,
    pub text: Option<Record>,
}

pub struct Gate {
    pub id: Id,
    pub code: String,
    pub label: Label,
    pub order: usize,
    pub status: String,
    pub from_phase: String,
    pub to_phase: String,
    pub target_date: Option<Date>,
    pub schedule_activity_id: Option<Id>,
}

#[derive(FromRow)]
struct Row {
    id: Id,
    code: String,
    sort_order: i32,
    status: String,
    from_phase: String,
    to_phase: String,
    target_date: String,
    schedule_activity_id: Option<Id>,
}

/// The first ten characters as a day. Python reads more spellings than one, so those are its own.
fn planned(text: &str) -> Result<Option<Date>, Stop> {
    let text: String = text.chars().take(10).collect();
    match day(&text) {
        None if !text.is_empty() => Err(Stop::Forward("a planned day in another form")),
        found => Ok(found),
    }
}

/// `project_gates` in plan order. The schedule owns the day of a gate that is linked to it.
pub async fn gates(ctx: &Ctx, catalogue: &Catalogue) -> Result<Vec<Gate>, Stop> {
    let mut rows: Vec<Row> = sqlx::query_as(
        "SELECT id, code, sort_order, status, from_phase, to_phase, target_date, schedule_activity_id \
           FROM oe_governance_gate WHERE project_id = $1 AND NOT historic",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    rows.sort_by(|a, b| (a.sort_order, &a.code).cmp(&(b.sort_order, &b.code)));
    let linked: Vec<&str> = rows.iter().filter_map(|row| Some(row.schedule_activity_id.as_ref()?.0.as_str())).collect();
    let mut days: HashMap<String, String> = HashMap::new();
    if !linked.is_empty() {
        let sql = "SELECT id, COALESCE(NULLIF(end_date, ''), start_date, '') FROM oe_schedule_activity \
                    WHERE id = ANY($1)";
        let found: Vec<(String, String)> = sqlx::query_as(sql).bind(&linked).fetch_all(&ctx.pool).await?;
        days.extend(found);
    }
    let gate = |(at, row): (usize, Row)| {
        let link = row.schedule_activity_id.as_ref().and_then(|id| days.get(&id.0)).filter(|day| !day.is_empty());
        Ok(Gate {
            label: catalogue.label(&row.code),
            target_date: planned(link.unwrap_or(&row.target_date))?,
            order: at + 1,
            id: row.id,
            code: row.code,
            status: row.status,
            from_phase: row.from_phase,
            to_phase: row.to_phase,
            schedule_activity_id: row.schedule_activity_id,
        })
    };
    rows.into_iter().enumerate().map(gate).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn days_of_a_plan() {
        assert_eq!(planned("2026-03-01T08:00").ok().unwrap(), day("2026-03-01"));
        assert_eq!(planned("").ok().unwrap(), None);
        assert!(planned("20260301").is_err());
    }

    #[test]
    fn what_a_catalogue_says() {
        let model: Catalogue = serde_json::from_value(serde_json::json!({
            "phases": [],
            "gates": [{"code": "a", "to_phase": "b", "name_key": "k", "labels": null}],
            "document_types": [
                {"code": "x", "area": "1", "hosts": []}, {"code": "y", "area": "2", "hosts": ["design"]},
            ],
        }))
        .unwrap();
        assert_eq!(model.host("design").map(|found| found.code.as_str()), Some("y"));
        assert!(model.host("permits").is_none());
        assert_eq!(serde_json::to_string(&model.label("a")).unwrap(), r#"{"key":"k","text":null}"#);
        assert_eq!(serde_json::to_string(&model.label("z")).unwrap(), r#"{"key":null,"text":null}"#);
    }
}
