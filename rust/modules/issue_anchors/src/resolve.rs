//! What an anchor points at today, `IssueAnchorService.resolve`.

use std::collections::HashMap;

use oe_core::{
    Stop,
    records::{Kind, exists},
    stored::{Id, failed, plain},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::PgConnection;

use crate::anchor::{Anchor, Model, Sheet};

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Problem {
    pub code: &'static str,
    message: String,
    severity: &'static str,
}

#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
pub(crate) struct Centre {
    x: f64,
    y: f64,
    z: f64,
}

#[derive(Debug, Default, Serialize)]
pub struct Resolution {
    pub ok: bool,
    pub problems: Vec<Problem>,
    pub document_exists: Option<bool>,
    pub version_exists: Option<bool>,
    pub current_document_id: Option<String>,
    pub current_revision_code: Option<String>,
    pub model_exists: Option<bool>,
    pub missing_element_ids: Vec<String>,
    pub element_ids: Vec<String>,
    pub centre: Option<Centre>,
}

impl Resolution {
    fn problem(&mut self, code: &'static str, message: impl Into<String>, severity: &'static str) {
        self.problems.push(Problem { code, message: message.into(), severity });
    }
}

pub async fn resolve(db: &mut PgConnection, project: &str, anchor: &Anchor) -> Result<Resolution, Stop> {
    let mut found = Resolution::default();
    if let Some(sheet) = &anchor.sheet {
        on_sheet(&mut *db, project, sheet, &mut found).await?;
    }
    if let Some(model) = &anchor.model {
        in_model(db, project, model, &mut found).await?;
    }
    found.ok = found.problems.iter().all(|problem| problem.severity != "error");
    Ok(found)
}

async fn on_sheet(db: &mut PgConnection, project: &str, sheet: &Sheet, found: &mut Resolution) -> Result<(), Stop> {
    let document = exists(&mut *db, project, Kind::Document, &sheet.document_id).await?;
    found.document_exists = Some(document);
    if document {
        // The newest revision of the chain that no other one has replaced.
        let current: Option<(Id, Option<String>)> = sqlx::query_as(
            "SELECT c.id, c.revision_code FROM oe_documents_document d JOIN oe_documents_document c \
             ON c.id = COALESCE(d.parent_document_id, d.id) \
             OR c.parent_document_id = COALESCE(d.parent_document_id, d.id) \
             WHERE d.id = $1 AND c.is_current_revision IS DISTINCT FROM false \
             ORDER BY c.created_at DESC, c.id DESC LIMIT 1",
        )
        .bind(&sheet.document_id)
        .fetch_optional(&mut *db)
        .await
        .map_err(failed)?;
        if let Some((id, revision)) = current.filter(|(id, _)| id.0 != sheet.document_id) {
            found.current_document_id = Some(id.0);
            found.current_revision_code = revision;
            found.problem("sheet_superseded", "The pin was raised on an earlier revision of the sheet.", "warning");
        }
    } else {
        found.problem("document_missing", "The anchored sheet no longer exists.", "error");
    }
    if let Some(version) = sheet.file_version_id.as_ref().filter(|version| !version.is_empty()) {
        let version = exists(db, project, Kind::FileVersion, version).await?;
        found.version_exists = Some(version);
        if !version {
            found.problem("version_missing", "The anchored file version was deleted.", "error");
        }
    }
    Ok(())
}

async fn in_model(db: &mut PgConnection, project: &str, model: &Model, found: &mut Resolution) -> Result<(), Stop> {
    let exists = exists(&mut *db, project, Kind::BimModel, &model.bim_model_id).await?;
    found.model_exists = Some(exists);
    if !exists {
        found.problem("model_missing", "The anchored model was deleted.", "error");
        return Ok(());
    }
    let wanted = &model.element_stable_ids;
    if wanted.is_empty() {
        return Ok(());
    }
    let rows: Vec<(String, Id, Option<String>)> = sqlx::query_as(
        "SELECT stable_id, id, bounding_box::text FROM oe_bim_element WHERE model_id = $1 AND stable_id = ANY($2)",
    )
    .bind(&model.bim_model_id)
    .bind(wanted)
    .fetch_all(db)
    .await
    .map_err(failed)?;
    let mut ids = HashMap::new();
    let mut boxes = Vec::new();
    for (stable, id, bounds) in rows {
        if let Some(bounds) = bounds {
            let bounds = serde_json::from_str(&bounds).map_err(|_| Stop::Forward("a box that is no JSON"))?;
            boxes.extend(box_of(&bounds)?);
        }
        if ids.insert(stable, id.0).is_some() {
            return Err(Stop::Forward("two elements with one stable id"));
        }
    }
    found.centre = centre_of(&boxes)?;
    for stable in wanted {
        match ids.get(stable) {
            Some(id) => found.element_ids.push(id.clone()),
            None => found.missing_element_ids.push(stable.clone()),
        }
    }
    let gone = found.missing_element_ids.len();
    if gone > 0 {
        let severity = if found.element_ids.is_empty() { "error" } else { "warning" };
        found.problem("elements_missing", format!("{gone} anchored element(s) are no longer in the model."), severity);
    }
    Ok(())
}

/// The least corner and the greatest one.
type Bounds = [f64; 6];

/// `bbox_of`: a box of either stored kind. One that is not complete counts as none.
fn box_of(raw: &Value) -> Result<Option<Bounds>, Stop> {
    let sides: [Option<&Value>; 6] = if raw.get("min_x").is_some() {
        ["min_x", "min_y", "min_z", "max_x", "max_y", "max_z"].map(|name| raw.get(name))
    } else {
        [("min", "x"), ("min", "y"), ("min", "z"), ("max", "x"), ("max", "y"), ("max", "z")]
            .map(|(corner, name)| raw.get(corner).and_then(|corner| corner.get(name)))
    };
    let number = |value: &Value| matches!(value, Value::Number(_) | Value::String(_) | Value::Bool(_));
    if !sides.iter().all(|side| side.is_some_and(number)) {
        return Ok(None);
    }
    let mut bounds = [0.0; 6];
    for (bound, side) in bounds.iter_mut().zip(sides) {
        *bound = side.and_then(Value::as_f64).ok_or(Stop::Forward("a box with texts for numbers"))?;
    }
    Ok(Some(bounds))
}

/// The centre of the box around all boxes.
fn centre_of(boxes: &[Bounds]) -> Result<Option<Centre>, Stop> {
    if boxes.is_empty() {
        return Ok(None);
    }
    let middle = |axis: usize| {
        let least = boxes.iter().map(|bounds| bounds[axis]).fold(f64::INFINITY, f64::min);
        let most = boxes.iter().map(|bounds| bounds[axis + 3]).fold(f64::NEG_INFINITY, f64::max);
        let middle = f64::midpoint(least, most);
        // Python adds before it halves.
        let alike = (least + most).is_finite() && plain(middle);
        if alike { Ok(middle) } else { Err(Stop::Forward("a centre Python writes in another form")) }
    };
    Ok(Some(Centre { x: middle(0)?, y: middle(1)?, z: middle(2)? }))
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn a_box_of_either_kind_is_read() {
        let flat = json!({"min_x": 0, "min_y": 1, "min_z": 2.5, "max_x": 3, "max_y": 4, "max_z": 5});
        let corners = json!({"min": {"x": 0, "y": 1, "z": 2.5}, "max": {"x": 3, "y": 4, "z": 5}});
        for raw in [flat, corners] {
            assert_eq!(box_of(&raw).unwrap(), Some([0.0, 1.0, 2.5, 3.0, 4.0, 5.0]));
        }
        for none in [json!(null), json!([]), json!({}), json!({"min_x": 1}), json!({"min": {"x": 1}, "max": null})] {
            assert_eq!(box_of(&none).unwrap(), None, "{none}");
        }
        assert!(box_of(&json!({"min": {"x": "0", "y": 1, "z": 2}, "max": {"x": 3, "y": 4, "z": 5}})).is_err());
    }

    #[test]
    fn the_centre_is_that_of_all_boxes() {
        assert_eq!(centre_of(&[]).unwrap(), None);
        let centre = centre_of(&[[0.0, 1.0, -4.0, 2.0, 3.0, 0.0], [4.0, 0.0, 0.0, 6.0, 1.0, 4.0]]).unwrap();
        assert_eq!(centre, Some(Centre { x: 3.0, y: 1.5, z: 0.0 }));
        assert!(centre_of(&[[1e-9, 0.0, 0.0, 1e-9, 0.0, 0.0]]).is_err());
    }
}
