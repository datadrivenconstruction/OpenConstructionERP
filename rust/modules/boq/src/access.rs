//! Who may open a bill: the owner of its project, a member of it, an administrator.
//!
//! Python writes its refusals in the reader's language, so every refusal is left to it.

use oe_core::{Ctx, Principal, Stop};

/// The project of a bill and whether the user belongs to it, through a team of the project or
/// through the company that owns it. A project that names no company belongs to the default one.
macro_rules! door {
    ($from:literal) => {
        concat!(
            "SELECT p.id AS project, p.owner_id AS owner, ",
            "(EXISTS (SELECT 1 FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id ",
            "WHERE t.project_id = p.id AND m.user_id = $2) ",
            "OR EXISTS (SELECT 1 FROM oe_legal_entities_member c WHERE c.user_id = $2 ",
            "AND c.legal_entity_id = COALESCE(p.legal_entity_id, ",
            "(SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)))) AS member ",
            "FROM ",
            $from,
            " LEFT JOIN oe_projects_project p ON p.id = b.project_id WHERE "
        )
    };
}

const BILL: &str = concat!(door!("oe_boq_boq b"), "b.id = $1");
const POSITION: &str = concat!(door!("oe_boq_position x JOIN oe_boq_boq b ON b.id = x.boq_id"), "x.id = $1");

#[derive(sqlx::FromRow)]
struct Facts {
    project: Option<String>,
    owner: Option<String>,
    member: bool,
}

async fn check(ctx: &Ctx, user: &Principal, sql: &'static str, id: &str) -> Result<String, Stop> {
    let facts: Option<Facts> = sqlx::query_as(sql).bind(id).bind(&user.id).fetch_optional(&ctx.pool).await?;
    decide(facts, user.is_admin(), &user.id)
}

fn decide(facts: Option<Facts>, admin: bool, user: &str) -> Result<String, Stop> {
    match facts {
        Some(Facts { project: Some(project), owner, member }) if admin || member || owner.as_deref() == Some(user) => {
            Ok(project)
        }
        _ => Err(Stop::Forward("Python translates this refusal")),
    }
}

/// The bill in the path, after the check.
pub async fn bill<'a>(ctx: &'a Ctx, user: &Principal) -> Result<&'a str, Stop> {
    let id = ctx.id("boq_id")?;
    check(ctx, user, BILL, id).await?;
    Ok(id)
}

/// A bill that is not the one in the path, or named in a body, after the same check.
pub async fn named_bill(ctx: &Ctx, user: &Principal, id: &str) -> Result<(), Stop> {
    check(ctx, user, BILL, id).await.map(drop)
}

/// The position in the path and its project, after the check.
pub async fn position<'a>(ctx: &'a Ctx, user: &Principal) -> Result<(&'a str, String), Stop> {
    let id = ctx.id("position_id")?;
    Ok((id, check(ctx, user, POSITION, id).await?))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn who_may_open_a_bill() {
        let facts = |project: Option<&str>, member| {
            Some(Facts { project: project.map(Into::into), owner: Some("ann".into()), member })
        };
        assert!(decide(facts(Some("p"), false), false, "ann").is_ok());
        assert!(decide(facts(Some("p"), true), false, "ben").is_ok());
        assert!(decide(facts(Some("p"), false), true, "ben").is_ok());
        assert!(decide(facts(Some("p"), false), false, "ben").is_err());
        assert!(decide(facts(None, false), true, "ann").is_err());
        assert!(decide(None, true, "ann").is_err());
    }
}
