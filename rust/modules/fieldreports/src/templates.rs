//! Report templates: the three that come with the program, then those of the project.

use std::sync::LazyLock;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop, projects,
    stored::{Id, Record, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Value, json};

/// `BUILTIN_TEMPLATES` of `builtin_templates.py` as the API shows them.
static BUILT_IN: LazyLock<Vec<Value>> =
    LazyLock::new(|| serde_json::from_str(include_str!("builtin.json")).expect("builtin.json is a list"));

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Template {
    pub(crate) id: Id,
    pub(crate) project_id: Id,
    pub(crate) name: String,
    pub(crate) description: Option<String>,
    pub(crate) report_type: String,
    pub(crate) fields: Stored<Vec<Record>>,
    pub(crate) is_active: bool,
    #[sqlx(skip)]
    pub(crate) is_builtin: bool,
    pub(crate) created_by: Option<String>,
    pub(crate) metadata: Stored<Record>,
    #[sqlx(rename = "created")]
    pub(crate) created_at: String,
    pub(crate) updated_at: String,
}

macro_rules! templates {
    ($rest:literal) => {
        concat!(
            "SELECT id, project_id, name, description, report_type, ",
            "COALESCE(NULLIF(fields::text, 'null'), '[]') AS fields, is_active, created_by, ",
            "metadata::text AS metadata, ",
            oe_core::moment!("created_at"),
            " AS created, ",
            oe_core::moment!("updated_at"),
            " AS updated_at FROM oe_fieldreports_template WHERE ",
            $rest
        )
    };
}

const OWN: &str = templates!("project_id = $1 ORDER BY created_at DESC");
const ONE: &str = templates!("id = $1 AND project_id = $2");

pub(crate) use templates;

const TYPES: [&str; 6] = ["text", "textarea", "number", "select", "date", "checkbox"];

/// A field with its defaults filled in, or nothing if Python would refuse or change it.
pub(crate) fn field(stored: &Record) -> Option<Value> {
    let trimmed = |text: &str| text.trim() == text && py_strip(text) == text;
    let text = |name: &str, default: Option<&'static str>, longest: usize| {
        let text = match stored.get(name) {
            None => default?,
            Some(value) => value.as_str()?,
        };
        (trimmed(text) && text.chars().count() <= longest).then(|| text.to_owned())
    };
    let key = text("key", None, 80)?;
    let label = text("label", None, 200)?;
    let kind = text("type", Some("text"), 20)?;
    let word = |key: &str| !key.is_empty() && key.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_');
    if !word(&key) || label.is_empty() || !TYPES.contains(&kind.as_str()) {
        return None;
    }
    let required = stored.get("required").map_or(Some(false), Value::as_bool)?;
    let none = Vec::new();
    let options = stored.get("options").map_or(Some(&none), Value::as_array)?;
    if options.len() > 100 || !options.iter().all(|option| option.as_str().is_some_and(trimmed)) {
        return None;
    }
    Some(json!({
        "key": key,
        "label": label,
        "type": kind,
        "required": required,
        "options": options,
        "placeholder": text("placeholder", Some(""), 300)?,
        "help_text": text("help_text", Some(""), 500)?,
    }))
}

pub(crate) fn finished(mut template: Template) -> Result<Template, Stop> {
    for stored in &mut template.fields.0 {
        let Some(Value::Object(full)) = field(stored) else {
            return Err(Stop::Forward("a stored template field of another shape"));
        };
        *stored = full;
    }
    Ok(template)
}

#[derive(Serialize)]
#[serde(untagged)]
enum Entry {
    BuiltIn(&'static Value),
    Own(Box<Template>),
}

pub async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Template> = sqlx::query_as(OWN).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    let own = rows.into_iter().map(|row| finished(row).map(|row| Entry::Own(Box::new(row))));
    let all: Vec<Entry> =
        BUILT_IN.iter().map(|template| Ok(Entry::BuiltIn(template))).chain(own).collect::<Result<_, Stop>>()?;
    Reply::json(&all)
}

/// Python translates the refusal of an unknown template, and knows the ids of the built-in ones.
pub async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let (id, project) = (ctx.id("template_id")?, ctx.project()?);
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    let row: Option<Template> =
        sqlx::query_as(ONE).bind(id).bind(project).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&finished(row.ok_or(Stop::Forward("no such template"))?)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn read(value: Value) -> Option<String> {
        field(value.as_object().unwrap()).map(|field| field.to_string())
    }

    #[test]
    fn fields_get_their_defaults() {
        assert_eq!(
            read(json!({"label": "A b", "key": "a_1", "extra": 5})).unwrap(),
            r#"{"key":"a_1","label":"A b","type":"text","required":false,"options":[],"placeholder":"","help_text":""}"#
        );
        for other in [
            json!({"key": "a"}),
            json!({"key": "a b", "label": "x"}),
            json!({"key": "a", "label": " x"}),
            json!({"key": "a", "label": "x", "type": "file"}),
            json!({"key": "a", "label": "x", "required": "yes"}),
            json!({"key": "a", "label": "x", "options": [1]}),
            json!({"key": "a", "label": "x", "placeholder": null}),
        ] {
            assert!(read(other.clone()).is_none(), "{other}");
        }
    }

    #[test]
    fn built_in_templates_are_complete() {
        assert_eq!(BUILT_IN.len(), 3);
        for template in BUILT_IN.iter() {
            for stored in template["fields"].as_array().unwrap() {
                assert_eq!(field(stored.as_object().unwrap()).as_ref(), Some(stored));
            }
        }
    }
}
