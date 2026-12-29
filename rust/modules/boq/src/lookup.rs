//! Where in a project a resource code is already in use.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    num::{Num, Plain},
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;

use crate::stored::{Fields, float_or_zero, text_of};

/// Every list of resources of the project, the oldest line first.
const RESOURCES: &str = "\
    SELECT x.id, x.ordinal, x.description, (x.metadata->'resources')::text AS resources \
      FROM oe_boq_position x JOIN oe_boq_boq b ON b.id = x.boq_id \
     WHERE b.project_id = $1 AND x.metadata->'resources' IS NOT NULL ORDER BY x.created_at, x.sort_order";

#[derive(sqlx::FromRow)]
struct Row {
    id: String,
    ordinal: String,
    description: String,
    resources: String,
}

#[derive(Serialize)]
struct Match<'a> {
    code: &'a str,
    name: String,
    r#type: String,
    unit: String,
    unit_rate: Plain,
    currency: String,
    position_id: &'a str,
    position_ordinal: &'a str,
    position_description: &'a str,
}

#[derive(Serialize)]
struct Answer<'a> {
    found: bool,
    code: &'a str,
    r#match: Option<Match<'a>>,
}

/// Whether Python's `casefold` makes both texts one.
fn same(a: &str, b: &str) -> Result<bool, Stop> {
    if a == b || (a.is_ascii() && b.is_ascii()) {
        return Ok(a.eq_ignore_ascii_case(b));
    }
    let fold = |text: &str| text.to_lowercase().to_uppercase().to_lowercase();
    if fold(a) == fold(b) { Err(Stop::Forward("two spellings of a code outside ASCII")) } else { Ok(false) }
}

/// The first resource with this code, and the code as it is stored.
fn find(rows: &[Row], wanted: &str) -> Result<Option<(usize, String, Fields)>, Stop> {
    for (at, row) in rows.iter().enumerate() {
        let list: Value =
            serde_json::from_str(&row.resources).map_err(|_| Stop::Forward("a stored record of another shape"))?;
        let Value::Array(list) = list else { continue };
        for resource in list {
            let Value::Object(resource) = resource else { continue };
            let code = py_strip(&text_of(&resource, "code")?).to_owned();
            if !code.is_empty() && same(&code, wanted)? {
                return Ok(Some((at, code, resource)));
            }
        }
    }
    Ok(None)
}

pub async fn resource(ctx: Ctx, _: Principal) -> Outcome {
    let code = ctx.query("code").ok_or(Stop::Forward("Python refuses a request without a code"))?;
    if code.chars().count() > 128 {
        return Err(Stop::Forward("Python refuses a code of this length"));
    }
    let code = py_strip(code);
    if code.is_empty() {
        return Reply::json(&Answer { found: false, code, r#match: None });
    }
    let rows: Vec<Row> = sqlx::query_as(RESOURCES).bind(ctx.project()?).fetch_all(&ctx.pool).await?;
    let Some((at, code, resource)) = find(&rows, code)? else {
        return Reply::json(&Answer { found: false, code, r#match: None });
    };
    let text = |name| text_of(&resource, name).map(String::from);
    let mut name = code.clone();
    for field in ["name", "description", "resource_name"] {
        let label = text_of(&resource, field)?;
        if !py_strip(&label).is_empty() {
            py_strip(&label).clone_into(&mut name);
            break;
        }
    }
    let found = Match {
        code: &code,
        name,
        r#type: text("type")?,
        unit: text("unit")?,
        unit_rate: Plain(Num::of_float(float_or_zero(resource.get("unit_rate"))?)?),
        currency: text("currency")?,
        position_id: &rows[at].id,
        position_ordinal: &rows[at].ordinal,
        position_description: &rows[at].description,
    };
    Reply::json(&Answer { found: true, code: &code, r#match: Some(found) })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn codes() {
        assert!(same("Ab-1", "aB-1").unwrap() && same("Ü1", "Ü1").unwrap());
        assert!(!same("0040", "040").unwrap() && !same("Ü1", "U1").unwrap());
        assert!(same("ü1", "Ü1").is_err() && same("ß", "SS").is_err());
    }

    #[test]
    fn the_first_match_wins() {
        let row = |resources: &str| Row {
            id: String::new(),
            ordinal: String::new(),
            description: String::new(),
            resources: resources.into(),
        };
        let rows = [
            row("null"),
            row(r#"[5, {"code": ""}, {"code": "x"}]"#),
            row(r#"[{"code": 40}, {"code": " a1 "}]"#),
            row(r#"[{"code":"A1"}]"#),
        ];
        let at = |code| find(&rows, code).unwrap().map(|(at, code, _)| (at, code));
        assert_eq!(at("A1"), Some((2, "a1".into())));
        assert_eq!(at("40"), Some((2, "40".into())));
        assert_eq!(at("nothing"), None);
        assert!(find(&[row(r#"[{"code": ["a"]}]"#)], "a").is_err());
    }
}
