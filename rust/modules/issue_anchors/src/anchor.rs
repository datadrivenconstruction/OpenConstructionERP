//! `LocationAnchor` of `schemas.py`, as it is sent, stored and answered.

use oe_core::{
    Fields, Stop,
    body::{list, one_of, record, text, whole},
    stored::{Record, plain},
};
use serde::Serialize;
use serde_json::Value;

const ORIGINS: &[&str] = &["sheet_click", "markup", "model_selection", "manual"];

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Sheet {
    pub document_id: String,
    pub file_version_id: Option<String>,
    pub page: i64,
    pub x: f64,
    pub y: f64,
    region: Option<Vec<[f64; 2]>>,
    page_width: Option<f64>,
    page_height: Option<f64>,
    pub revision_code: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Model {
    pub bim_model_id: String,
    pub element_stable_ids: Vec<String>,
    camera: Option<Record>,
}

/// A sheet, a model or both.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Anchor {
    pub sheet: Option<Sheet>,
    pub model: Option<Model>,
    markup_id: Option<String>,
    origin: String,
}

fn number(value: &Value) -> Option<f64> {
    value.as_f64().filter(|number| plain(*number))
}

fn share(value: &Value) -> Option<f64> {
    number(value).filter(|share| (0.0..=1.0).contains(share))
}

fn length(value: &Value) -> Option<f64> {
    number(value).filter(|length| *length > 0.0)
}

fn point(value: &Value) -> Option<[f64; 2]> {
    list(2, 2, share)(value)?.try_into().ok()
}

fn sheet(fields: Fields) -> Result<Sheet, Stop> {
    Ok(Sheet {
        document_id: fields.get("document_id", text(1, 36))?.required()?,
        file_version_id: fields.get("file_version_id", text(0, 36))?.optional(),
        page: fields.get("page", whole(1, 100_000))?.or(1)?,
        x: fields.get("x", share)?.required()?,
        y: fields.get("y", share)?.required()?,
        region: fields.get("region", list(3, 500, point))?.optional(),
        page_width: fields.get("page_width", length)?.optional(),
        page_height: fields.get("page_height", length)?.optional(),
        revision_code: fields.get("revision_code", text(0, 50))?.optional(),
    })
}

fn model(fields: Fields) -> Result<Model, Stop> {
    Ok(Model {
        bim_model_id: fields.get("bim_model_id", text(1, 36))?.required()?,
        element_stable_ids: fields.get("element_stable_ids", list(0, 500, text(0, usize::MAX)))?.or(Vec::new())?,
        camera: fields.get("camera", record)?.optional(),
    })
}

impl Anchor {
    pub fn read(fields: &Fields) -> Result<Self, Stop> {
        let anchor = Self {
            sheet: fields.get("sheet", |value| sheet(Fields::of(value)?).ok())?.optional(),
            model: fields.get("model", |value| model(Fields::of(value)?).ok())?.optional(),
            markup_id: fields.get("markup_id", text(0, 36))?.optional(),
            origin: fields.get("origin", one_of(ORIGINS))?.or("manual".to_owned())?,
        };
        if anchor.sheet.is_none() && anchor.model.is_none() {
            return Err(Stop::Forward("an anchor without a place"));
        }
        Ok(anchor)
    }

    pub fn of(value: &Value) -> Option<Self> {
        Self::read(&Fields::of(value)?).ok()
    }

    /// `model_dump(exclude_none=True)`, which leaves the camera as it is.
    pub fn stored(&self) -> Result<Record, Stop> {
        let bare = |value: Value| match value {
            Value::Object(mut fields) => {
                fields.retain(|_, value| !value.is_null());
                Ok(fields)
            }
            _ => Err(Stop::Forward("an anchor that is no record")),
        };
        let value = serde_json::to_value(self).map_err(|_| Stop::Forward("an anchor that is no record"))?;
        let mut fields = bare(value)?;
        for part in ["sheet", "model"] {
            if let Some(value) = fields.get_mut(part) {
                *value = Value::Object(bare(value.take())?);
            }
        }
        Ok(fields)
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn an_anchor_is_stored_without_what_it_lacks() {
        let sent = json!({
            "sheet": {"document_id": "d", "x": 0, "y": 0.5, "region": null, "extra": 1},
            "model": {"bim_model_id": "m", "camera": {"position": null}},
        });
        let anchor = Anchor::of(&sent).unwrap();
        let stored = json!({
            "sheet": {"document_id": "d", "page": 1, "x": 0.0, "y": 0.5},
            "model": {"bim_model_id": "m", "element_stable_ids": [], "camera": {"position": null}},
            "origin": "manual",
        });
        assert_eq!(serde_json::to_string(&anchor.stored().unwrap()).unwrap(), stored.to_string());
        assert_eq!(Anchor::of(&stored), Some(anchor));
    }

    #[test]
    fn what_python_refuses_or_rewrites_is_left_to_it() {
        let sheet = |change: Value| {
            let mut sheet = json!({"document_id": "d", "x": 0.1, "y": 0.2});
            sheet.as_object_mut().unwrap().extend(change.as_object().unwrap().clone());
            Anchor::of(&json!({"sheet": sheet}))
        };
        assert!(sheet(json!({"region": [[0, 0], [1, 0], [1, 1]], "page_width": 842})).is_some());
        for wrong in [
            json!({"x": 1.1}),
            json!({"x": "0.1"}),
            json!({"page": 0}),
            json!({"document_id": ""}),
            json!({"region": [[0, 0], [1, 0]]}),
            json!({"region": [[0, 0], [1, 0], [1, 1, 1]]}),
            json!({"page_width": 0}),
        ] {
            assert!(sheet(wrong.clone()).is_none(), "{wrong}");
        }
        for wrong in [json!({}), json!({"sheet": null}), json!({"model": {}}), json!([])] {
            assert!(Anchor::of(&wrong).is_none(), "{wrong}");
        }
    }
}
