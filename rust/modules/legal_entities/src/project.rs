//! The company a project belongs to. A company of the contact list, and a change that a rule
//! refuses, are left to Python.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Outcome, Principal, Refusal, Reply, Stop, Written,
    body::id,
    stored::{Record, failed},
};
use serde_json::{Value, json};
use sqlx::PgConnection;

use crate::{read::one, write::missing};

/// The company of the project: the one it names while that exists, else the default one.
async fn entity_of(db: &mut PgConnection, project: &str) -> Result<(Option<Record>, &'static str), Stop> {
    let (named, default): (Option<String>, Option<String>) = sqlx::query_as(
        "SELECT (SELECT e.id::text FROM oe_projects_project p JOIN oe_legal_entities_entity e \
          ON e.id = p.legal_entity_id WHERE p.id = $1), \
         (SELECT id::text FROM oe_legal_entities_entity WHERE is_default LIMIT 1)",
    )
    .bind(project)
    .fetch_one(&mut *db)
    .await
    .map_err(failed)?;
    let source = match (&named, &default) {
        (Some(_), _) => "assigned",
        (None, Some(_)) => "default",
        (None, None) => "none",
    };
    let entity = match named.or(default) {
        Some(found) => one(db, &found).await?,
        None => None,
    };
    Ok((entity, source))
}

async fn issued(db: &mut PgConnection, project: &str) -> Result<i64, Stop> {
    sqlx::query_scalar(
        "SELECT count(*) FROM oe_finance_invoice WHERE project_id = $1 AND invoice_direction = 'receivable' \
         AND status IN ('issued', 'sent', 'approved', 'paid', 'partially_paid', 'overdue')",
    )
    .bind(project)
    .fetch_one(db)
    .await
    .map_err(failed)
}

async fn answer(db: &mut PgConnection, project: &str, warnings: Vec<Value>) -> Result<Reply, Stop> {
    let (entity, source) = entity_of(db, project).await?;
    let (branch, contact, name): (Option<String>, Option<String>, Option<String>) = sqlx::query_as(
        "SELECT p.legal_entity_branch_id::text, c.id::text, coalesce(nullif(c.company_name, ''), \
         nullif(c.legal_name, ''), nullif(c.primary_email, ''), c.id::text) FROM oe_projects_project p \
         LEFT JOIN oe_contacts_contact c ON c.id = p.company_contact_id WHERE p.id = $1",
    )
    .bind(project)
    .fetch_one(&mut *db)
    .await
    .map_err(failed)?;
    let contact = contact.map_or(Value::Null, |found| json!({"id": found, "name": name}));
    Reply::json(&json!({
        "project_id": project,
        "legal_entity": entity,
        "source": source,
        "legal_entity_branch_id": branch,
        "company_contact": contact,
        "issued_invoice_count": issued(db, project).await?,
        "warnings": warnings,
    }))
}

pub(crate) async fn get(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    answer(&mut db, project, Vec::new()).await
}

pub struct Assign {
    entity: Option<String>,
    branch: Option<String>,
}

impl Input for Assign {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        if fields.get("company_contact_id", id)?.optional().is_some() {
            return Err(Stop::Forward("a contact as the company, whose access rules are Python's"));
        }
        Ok(Self {
            entity: fields.get("legal_entity_id", id)?.optional(),
            branch: fields.get("legal_entity_branch_id", id)?.optional(),
        })
    }
}

pub(crate) async fn assign(ctx: Ctx, user: Principal, new: Assign, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let (owner, held): (String, Option<String>) = sqlx::query_as(
        "SELECT owner_id::text, legal_entity_id::text FROM oe_projects_project WHERE id = $1 FOR UPDATE",
    )
    .bind(project)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    // Python resolves the two other titles of an administrator here.
    let admin = matches!(user.role.trim().to_lowercase().as_str(), "admin" | "superuser" | "owner");
    if !admin && owner != user.id {
        return Err(Refusal::new(StatusCode::FORBIDDEN, "Only an admin or the project owner").into());
    }
    let (before, _) = entity_of(change.db(), project).await?;
    if let Some(entity) = new.entity.as_deref().filter(|entity| held.as_deref() != Some(*entity)) {
        let active: Option<bool> = sqlx::query_scalar("SELECT is_active FROM oe_legal_entities_entity WHERE id = $1")
            .bind(entity)
            .fetch_optional(change.db())
            .await?;
        match active {
            None => return Err(missing("Legal entity not found")),
            Some(false) => return Err(Stop::Forward("an inactive company, which Python words")),
            Some(true) => {}
        }
    }
    if let Some(branch) = new.branch.as_deref() {
        let of: Option<String> =
            sqlx::query_scalar("SELECT legal_entity_id::text FROM oe_legal_entities_branch WHERE id = $1")
                .bind(branch)
                .fetch_optional(change.db())
                .await?;
        let of = of.ok_or_else(|| missing("Site not found"))?;
        let company = match new.entity.clone() {
            Some(entity) => Some(entity),
            None => {
                sqlx::query_scalar("SELECT id::text FROM oe_legal_entities_entity WHERE is_default LIMIT 1")
                    .fetch_optional(change.db())
                    .await?
            }
        };
        if company.as_deref() != Some(of.as_str()) {
            return Err(Stop::Forward("a site of another company, which Python words"));
        }
    }
    sqlx::query(
        "UPDATE oe_projects_project SET legal_entity_id = $2, legal_entity_branch_id = $3, company_contact_id = NULL, \
         updated_at = clock_timestamp() WHERE id = $1 AND (legal_entity_id IS DISTINCT FROM $2 \
         OR legal_entity_branch_id IS DISTINCT FROM $3 OR company_contact_id IS NOT NULL)",
    )
    .bind(project)
    .bind(&new.entity)
    .bind(&new.branch)
    .execute(change.db())
    .await?;
    let (after, _) = entity_of(change.db(), project).await?;
    let mut warnings = Vec::new();
    if let (Some(before), Some(after)) = (before, after)
        && before.get("id") != after.get("id")
        && issued(change.db(), project).await? > 0
    {
        warnings.push(json!({
            "rule_id": "entity.cross_entity_reference",
            "severity": "warning",
            "field": "legal_entity_id",
            "message": "Document links records of two legal entities; intercompany billing is not supported yet.",
        }));
    }
    let reply = answer(change.db(), project, warnings).await?;
    Ok(change.done(
        reply,
        History::Silent("legal entities keep no history of this"),
        Events::Silent("and this change publishes no event"),
    ))
}
