//! Retrieval: the searches a person keeps for a project. Nobody else sees them.

mod write;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, moment,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, Row as _, postgres::PgRow};

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: None, rule: Rule::Shared };
    let module = Module::new("retrieval").get(
        "list_saved_searches",
        "/api/v1/retrieval/saved-searches",
        of_project,
        State::On,
        saved_searches,
    );
    write::routes(module)
}

#[derive(Serialize, FromRow)]
struct Facets {
    text: String,
    party: String,
    record_type: String,
    date_from: String,
    date_to: String,
    entity: String,
}

#[derive(Serialize)]
struct Finding {
    rule_id: String,
    severity: String,
    message: String,
    suggestion: Option<String>,
}

#[derive(Serialize)]
struct Search {
    id: Id,
    project_id: Id,
    label: String,
    query: Facets,
    signature: String,
    use_count: i32,
    last_used_at: Option<String>,
    created_at: String,
    updated_at: String,
    validation_status: String,
    validation_findings: Vec<Finding>,
}

/// The four fields of a finding; what else was stored with it is not part of the answer.
fn finding(mut stored: Record) -> Option<Finding> {
    let mut text = |name: &str| match stored.shift_remove(name) {
        Some(Value::String(text)) => Some(text),
        _ => None,
    };
    let (rule_id, severity, message) = (text("rule_id")?, text("severity")?, text("message")?);
    let suggestion = match stored.shift_remove("suggestion") {
        None | Some(Value::Null) => None,
        Some(Value::String(text)) => Some(text),
        Some(_) => return None,
    };
    Some(Finding { rule_id, severity, message, suggestion })
}

impl<'r> FromRow<'r, PgRow> for Search {
    fn from_row(row: &'r PgRow) -> Result<Self, sqlx::Error> {
        let Stored(found): Stored<Option<Vec<Record>>> = row.try_get("findings")?;
        let findings: Option<Vec<Finding>> = found.unwrap_or_default().into_iter().map(finding).collect();
        Ok(Self {
            id: row.try_get("id")?,
            project_id: row.try_get("project_id")?,
            label: row.try_get("label")?,
            query: Facets::from_row(row)?,
            signature: row.try_get("signature")?,
            use_count: row.try_get("use_count")?,
            last_used_at: row.try_get("last_used_at")?,
            created_at: row.try_get("created_at")?,
            updated_at: row.try_get("updated_at")?,
            validation_status: row.try_get("validation_status")?,
            validation_findings: findings.ok_or_else(|| sqlx::Error::ColumnDecode {
                index: "findings".into(),
                source: "a finding of another shape".into(),
            })?,
        })
    }
}

#[derive(Serialize)]
struct Listed {
    count: usize,
    results: Vec<Search>,
}

/// The last used ones first, and no more of them than Python hands out.
const SAVED: &str = concat!(
    "SELECT s.id, s.project_id, s.label, s.text, s.party, s.record_type, s.date_from, s.date_to, s.entity, \
     s.signature, s.use_count, s.validation_status, s.validation_findings::text AS findings, ",
    moment!("s.last_used_at"),
    " AS last_used_at, ",
    moment!("s.created_at"),
    " AS created_at, ",
    moment!("s.updated_at"),
    " AS updated_at FROM oe_retrieval_saved_search s WHERE s.user_id = $1 AND s.project_id = $2 \
     ORDER BY s.last_used_at DESC NULLS LAST, s.created_at DESC LIMIT 30"
);

async fn saved_searches(ctx: Ctx, user: Principal) -> Outcome {
    let results: Vec<Search> =
        sqlx::query_as(SAVED).bind(&user.id).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    if results
        .windows(2)
        .any(|pair| (&pair[0].last_used_at, &pair[0].created_at) == (&pair[1].last_used_at, &pair[1].created_at))
    {
        return Err(Stop::Forward("searches in an order only the database knows"));
    }
    Reply::json(&Listed { count: results.len(), results })
}
