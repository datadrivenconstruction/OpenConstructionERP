//! The issues of the requirements specification, and whether the last one still says what the
//! requirements say now.

use std::fmt::Write;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::json;
use sha2::{Digest, Sha256};
use sqlx::FromRow;

use crate::NAMED;

#[derive(Serialize, FromRow)]
struct Issue {
    id: Id,
    version_no: i32,
    title: String,
    issued_at: String,
    issued_by: Option<Id>,
    document_id: Option<Id>,
    requirements_hash: String,
    requirement_count: i32,
    note: String,
}

const ISSUES: &str = "\
    SELECT id, version_no, title, issued_by, document_id, requirements_hash, requirement_count, note, \
           replace(to_char(issued_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
                   '.000000+', '+') AS issued_at \
      FROM oe_engbrief_issue WHERE project_id = $1 ORDER BY version_no DESC";

/// The fields stand in the order of their names, as `json.dumps(..., sort_keys=True)` has them.
#[derive(Default, Serialize, FromRow)]
struct Requirement {
    attribute: String,
    category: String,
    constraint_type: String,
    constraint_value: String,
    entity: String,
    id: String,
    originator: String,
    originator_role: String,
    phase: String,
    priority: String,
    rationale: String,
    source_ref: String,
    status: String,
    unit: String,
    verification_method: String,
}

const REQUIREMENTS: &str = "\
    SELECT id, entity, attribute, constraint_type, constraint_value, unit, category, priority, verification_method, \
           originator, originator_role, source_ref, rationale, phase, status \
      FROM oe_requirements_item WHERE requirement_set_id = $1";

/// `requirements_hash`. Python writes everything outside of ASCII as an escape.
fn hash(rows: &mut [Requirement]) -> Result<String, Stop> {
    rows.sort_by(|a, b| a.id.cmp(&b.id));
    let text = serde_json::to_string(rows).map_err(|_| Stop::Forward("requirements that are no JSON"))?;
    let mut plain = String::with_capacity(text.len());
    for letter in text.chars() {
        if letter.is_ascii() && letter != '\u{7f}' {
            plain.push(letter);
        } else {
            for unit in letter.encode_utf16(&mut [0; 2]) {
                // Writing into a string cannot fail.
                let _ = write!(plain, "\\u{unit:04x}");
            }
        }
    }
    Ok(Sha256::digest(plain).iter().map(|byte| format!("{byte:02x}")).collect())
}

pub(crate) async fn issues(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let sql = "SELECT requirement_set_id FROM oe_engbrief_brief WHERE project_id = $1";
    let brief: Option<Option<String>> = sqlx::query_scalar(sql).bind(project).fetch_optional(&ctx.pool).await?;
    let set = brief.ok_or_else(|| NAMED.not_found(&ctx, "brief_missing"))?;
    let mut rows: Vec<Requirement> = match set {
        None => Vec::new(),
        Some(set) => sqlx::query_as(REQUIREMENTS).bind(set).fetch_all(&ctx.pool).await.map_err(failed)?,
    };
    let now = hash(&mut rows)?;
    let items: Vec<Issue> = sqlx::query_as(ISSUES).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let latest = items.first();
    let current = latest.is_some_and(|issue| issue.requirements_hash == now);
    let stale = latest.is_some() && !current;
    let detail = match latest {
        None => "not_issued".to_owned(),
        Some(issue) if current => format!("v{}", issue.version_no),
        Some(issue) => format!("stale_since_v{}", issue.version_no),
    };
    Reply::json(&json!({
        "items": items,
        "current": current,
        "stale": stale,
        "requirement_count": rows.len(),
        "detail": detail,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_same_hash_as_python() {
        let of = |id: &str, entity: &str| Requirement {
            id: id.to_owned(),
            entity: entity.to_owned(),
            ..Requirement::default()
        };
        assert_eq!(hash(&mut []).ok().unwrap(), "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945");
        let mut rows = [of("b", "Tür \u{7f}\"\n"), of("a", "\u{1f3d7}")];
        assert_eq!(hash(&mut rows).ok().unwrap(), "786aee8724079f9a81b8b694d852c21b5cf52f7d6207622dd0df22a64d7b1937");
    }
}
