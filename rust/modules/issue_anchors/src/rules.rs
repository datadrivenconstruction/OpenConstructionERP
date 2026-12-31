//! The checks of the rule set `issue_anchors`, `validators.py` of the module.

use oe_core::{Fail, Found, RuleSet};

use crate::{anchor::Anchor, resolve::Resolution};

/// An anchor about to be saved, and what it points at.
pub struct Subject {
    pub anchor: Anchor,
    pub found: Resolution,
}

pub static RULES: RuleSet<Subject> = RuleSet {
    name: "issue_anchors",
    checks: &[
        ("issue_anchors.sheet_exists", sheet_exists),
        ("issue_anchors.model_elements_exist", model_elements_exist),
        ("issue_anchors.sheet_current_revision", sheet_current_revision),
    ],
};

fn sheet_exists(Subject { anchor, found }: &Subject) -> Found {
    let Some(sheet) = &anchor.sheet else { return Ok(Vec::new()) };
    let document = &sheet.document_id;
    if found.document_exists == Some(false) {
        return Ok(vec![Fail::new("sheet_missing", document).with("document", document)]);
    }
    if found.version_exists == Some(false) {
        let version = sheet.file_version_id.clone().unwrap_or_default();
        return Ok(vec![Fail::new("version_missing", document).with("version", version)]);
    }
    Ok(Vec::new())
}

fn model_elements_exist(Subject { anchor, found }: &Subject) -> Found {
    let Some(model) = &anchor.model else { return Ok(Vec::new()) };
    let model = &model.bim_model_id;
    if found.model_exists == Some(false) {
        return Ok(vec![Fail::new("model_missing", model).with("model", model)]);
    }
    let Some(first) = found.missing_element_ids.first() else { return Ok(Vec::new()) };
    let fail = Fail::new("elements_missing", model).with("count", found.missing_element_ids.len());
    Ok(vec![fail.with("first", first)])
}

fn sheet_current_revision(Subject { anchor, found }: &Subject) -> Found {
    let Some(sheet) = &anchor.sheet else { return Ok(Vec::new()) };
    if found.current_document_id.as_ref().is_none_or(|current| *current == sheet.document_id) {
        return Ok(Vec::new());
    }
    let revision = sheet.revision_code.clone().unwrap_or_default();
    Ok(vec![Fail::new("sheet_superseded", &sheet.document_id).warning().with("revision", revision)])
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn subject(found: Resolution) -> Subject {
        let anchor = json!({
            "sheet": {"document_id": "d1", "file_version_id": "v1", "x": 0.5, "y": 0.5, "revision_code": "A"},
            "model": {"bim_model_id": "m1", "element_stable_ids": ["e1", "e2"]},
        });
        Subject { anchor: Anchor::of(&anchor).unwrap(), found }
    }

    #[test]
    fn a_deleted_sheet_or_version_is_no_place() {
        let gone =
            subject(Resolution { document_exists: Some(false), version_exists: Some(false), ..Resolution::default() });
        assert_eq!(sheet_exists(&gone).unwrap(), [Fail::new("sheet_missing", "d1").with("document", "d1")]);
        let old =
            subject(Resolution { document_exists: Some(true), version_exists: Some(false), ..Resolution::default() });
        assert_eq!(sheet_exists(&old).unwrap(), [Fail::new("version_missing", "d1").with("version", "v1")]);
        assert_eq!(sheet_exists(&subject(Resolution::default())).unwrap(), []);
    }

    #[test]
    fn every_element_is_in_the_model() {
        let gone = subject(Resolution { model_exists: Some(false), ..Resolution::default() });
        assert_eq!(model_elements_exist(&gone).unwrap(), [Fail::new("model_missing", "m1").with("model", "m1")]);
        let missing_element_ids = vec!["e2".to_owned()];
        let less = subject(Resolution { model_exists: Some(true), missing_element_ids, ..Resolution::default() });
        let fail = Fail::new("elements_missing", "m1").with("count", 1).with("first", "e2");
        assert_eq!(model_elements_exist(&less).unwrap(), [fail]);
    }

    #[test]
    fn a_pin_on_an_earlier_revision_is_told() {
        let found = |current: Option<&str>| Resolution {
            current_document_id: current.map(str::to_owned),
            ..Resolution::default()
        };
        let fail = Fail::new("sheet_superseded", "d1").warning().with("revision", "A");
        assert_eq!(sheet_current_revision(&subject(found(Some("d2")))).unwrap(), [fail]);
        assert_eq!(sheet_current_revision(&subject(found(None))).unwrap(), []);
    }
}
