//! Where an item may be moved to: every project with an authority matrix that the person may see,
//! with its working items.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, stored::Id, stored::failed};
use serde::Serialize;

/// `fsm.WORKING`.
const WORKING: [&str; 5] = ["planned", "released", "partially_released", "committed", "re_release_required"];

#[derive(Serialize, sqlx::FromRow)]
struct Target {
    id: Id,
    code: String,
    title: String,
    #[serde(skip)]
    project_id: Id,
}

#[derive(Serialize)]
struct Flag {
    allowed: bool,
    reason: Option<&'static str>,
}

#[derive(Serialize)]
struct Project {
    project_id: Id,
    project_name: String,
    same_project: bool,
    can: Flag,
    items: Vec<Target>,
}

#[derive(Serialize)]
struct Page {
    items: Vec<Project>,
    total: usize,
    offset: i64,
    limit: usize,
}

/// `$1` the caller, `$2` whether an administrator, `$3` the project of the item.
const PROJECTS: &str = "\
    SELECT p.id, p.name FROM oe_projects_project p \
      JOIN oe_commitment_matrix m ON m.project_id = p.id \
     WHERE $2::bool OR p.id = $3 OR p.owner_id = $1 \
        OR p.id IN (SELECT t.project_id FROM oe_teams_membership x JOIN oe_teams_team t ON t.id = x.team_id \
                     WHERE x.user_id = $1) \
        OR coalesce(p.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
           IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $1) \
     ORDER BY p.name";

pub async fn transfer_targets(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let item = ctx.id("item_id")?;
    let status: Option<String> =
        sqlx::query_scalar("SELECT status FROM oe_commitment_item WHERE project_id = $1 AND id = $2")
            .bind(project)
            .bind(item)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let status = status.ok_or(Stop::Forward("Python words the refusal"))?;
    let refusal = match status.as_str() {
        "release_requested" => Some("release_pending"),
        status if WORKING.contains(&status) => None,
        _ => Some("invalid_transition"),
    };
    let linked: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_commitment_link WHERE project_id = $1 AND item_id = $2)")
            .bind(project)
            .bind(item)
            .fetch_one(&ctx.pool)
            .await
            .map_err(failed)?;
    let mut found: Vec<(Id, String)> = sqlx::query_as(PROJECTS)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(project)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    // The project of the item first, then by name as Python compares texts.
    found.sort_by(|a, b| (a.0.0 != project, &a.1).cmp(&(b.0.0 != project, &b.1)));
    let ids: Vec<String> = found.iter().map(|(id, _)| id.0.clone()).collect();
    let mut targets: Vec<Target> = sqlx::query_as(
        "SELECT id, code, title, project_id FROM oe_commitment_item \
         WHERE project_id = ANY($1) AND id <> $2 AND status = ANY($3) ORDER BY code",
    )
    .bind(&ids)
    .bind(item)
    .bind(&WORKING[..])
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let items: Vec<Project> = found
        .into_iter()
        .map(|(id, name)| {
            let same_project = id.0 == project;
            let reason = refusal.or((linked && !same_project).then_some("transfer_links_stay_in_project"));
            let (items, rest): (Vec<Target>, Vec<Target>) =
                std::mem::take(&mut targets).into_iter().partition(|target| target.project_id.0 == id.0);
            targets = rest;
            let can = Flag { allowed: reason.is_none(), reason };
            Project { project_id: id, project_name: name, same_project, can, items }
        })
        .collect();
    Reply::json(&Page { total: items.len(), limit: items.len(), offset: 0, items })
}
