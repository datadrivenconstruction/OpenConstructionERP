//! The recorded openings of the seals a person may see.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    seal_id: Id,
    seal_label: String,
    requested_by: Option<Id>,
    requested_by_name: String,
    reason: String,
    reference_type: String,
    reference_id: Option<Id>,
    reference_label: String,
    scope: String,
    scope_ordinals: Stored<Vec<String>>,
    attendees: Stored<Vec<Record>>,
    one_party_reason: String,
    status: String,
    requested: String,
    opened: Option<String>,
    closed: Option<String>,
    hash_check: Option<String>,
    hash_seen: Option<String>,
    minutes_document_id: Option<Id>,
    positions_viewed: Stored<Vec<String>>,
    /// Whole days since it was opened, or else asked for.
    days: i64,
}

#[derive(Serialize)]
struct Finding {
    rule_id: &'static str,
    code: &'static str,
    severity: &'static str,
    message: String,
}

#[derive(Serialize)]
struct Opening {
    id: Id,
    seal_id: Id,
    seal_label: String,
    requested_by: Option<Id>,
    requested_by_name: String,
    reason: String,
    reference_type: String,
    reference_id: Option<Id>,
    reference_label: String,
    scope: String,
    scope_ordinals: Vec<String>,
    attendees: Vec<Record>,
    one_party_reason: String,
    status: String,
    requested_at: String,
    opened_at: Option<String>,
    closed_at: Option<String>,
    hash_check: Option<String>,
    hash_seen: Option<String>,
    minutes_document_id: Option<Id>,
    positions_viewed: Vec<String>,
    findings: Vec<Finding>,
}

#[derive(Serialize)]
struct Openings {
    items: Vec<Opening>,
    total: usize,
}

/// `$1` the caller, `$2` whether an administrator, `$3` the one seal asked for, `$4` the one
/// project, `$5` the status. A named seal was checked before; the others are narrowed as
/// `accessible_project_ids` does it.
const OPENINGS: &str = concat!(
    "SELECT o.id, o.seal_id, s.label AS seal_label, o.requested_by, ",
    "coalesce(nullif(u.full_name, ''), u.email, '') AS requested_by_name, o.reason, o.reference_type, ",
    "o.reference_id, o.reference_label, o.scope, o.scope_ordinals::text AS scope_ordinals, ",
    "o.attendees::text AS attendees, o.one_party_reason, o.status, ",
    moment!("o.requested_at"),
    " AS requested, ",
    moment!("o.opened_at"),
    " AS opened, ",
    moment!("o.closed_at"),
    " AS closed, o.hash_check, o.hash_seen, o.minutes_document_id, ",
    "o.positions_viewed::text AS positions_viewed, ",
    "floor(extract(epoch FROM now() - coalesce(o.opened_at, o.requested_at)) / 86400)::bigint AS days ",
    "FROM oe_estimate_archive_opening o ",
    "JOIN oe_estimate_archive_seal s ON s.id = o.seal_id ",
    "LEFT JOIN oe_users_user u ON u.id = o.requested_by ",
    "WHERE (o.seal_id = $3 OR ($3::text IS NULL AND ($4::text IS NULL OR s.project_id = $4) ",
    "AND ($2::bool OR s.project_id IN (SELECT j.id FROM oe_projects_project j WHERE j.owner_id = $1 ",
    "OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id ",
    "WHERE m.user_id = $1) ",
    "OR coalesce(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) ",
    "IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $1))))) ",
    "AND ($5::text IS NULL OR o.status = $5) ORDER BY o.requested_at DESC"
);

/// The reminder about an opening that was asked for or opened and left so for over a week.
fn findings(ctx: &Ctx, row: &Row) -> Result<Vec<Finding>, Stop> {
    if !matches!(row.status.as_str(), "requested" | "open") || row.days <= 7 {
        return Ok(Vec::new());
    }
    let short: String = row.id.0.chars().take(8).collect();
    let named = if row.reference_label.is_empty() { &short } else { &row.reference_label };
    let days = row.days.to_string();
    let message = ctx
        .texts("core/validation/messages")?
        .say("estimate_archive.arc_open_not_closed.fail", &[("id", named), ("days", &days)])?;
    Ok(vec![Finding {
        rule_id: "estimate_archive.open_not_closed",
        code: "ARC_OPEN_NOT_CLOSED",
        severity: "warning",
        message,
    }])
}

pub async fn openings(ctx: Ctx, user: Principal) -> Outcome {
    let seal = ask::id(&ctx, "seal_id")?;
    let project = ask::id(&ctx, "project_id")?;
    let status = ask::text(&ctx, "status", 0, 20)?.filter(|status| !status.is_empty());
    if let Some(seal) = seal {
        let of: Option<String> =
            sqlx::query_scalar("SELECT project_id::text FROM oe_estimate_archive_seal WHERE id = $1")
                .bind(seal)
                .fetch_optional(&ctx.pool)
                .await
                .map_err(failed)?;
        let of = of.ok_or(Stop::Forward("no such sealed estimate, which Python says"))?;
        projects::check(&ctx.pool, &of, &user, Rule::Shared).await?;
    } else if let Some(project) = project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let rows: Vec<Row> = sqlx::query_as(OPENINGS)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(seal)
        .bind(project)
        .bind(status)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let items = rows
        .into_iter()
        .map(|row| {
            Ok(Opening {
                findings: findings(&ctx, &row)?,
                id: row.id,
                seal_id: row.seal_id,
                seal_label: row.seal_label,
                requested_by: row.requested_by,
                requested_by_name: row.requested_by_name,
                reason: row.reason,
                reference_type: row.reference_type,
                reference_id: row.reference_id,
                reference_label: row.reference_label,
                scope: row.scope,
                scope_ordinals: row.scope_ordinals.0,
                attendees: row.attendees.0,
                one_party_reason: row.one_party_reason,
                status: row.status,
                requested_at: row.requested,
                opened_at: row.opened,
                closed_at: row.closed,
                hash_check: row.hash_check,
                hash_seen: row.hash_seen,
                minutes_document_id: row.minutes_document_id,
                positions_viewed: row.positions_viewed.0,
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&Openings { total: items.len(), items })
}
