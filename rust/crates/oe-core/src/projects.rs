//! Who may open a project. Every route of a project asks here, through [`crate::Access`].

use http::StatusCode;
use serde_json::json;

use crate::{Db, Principal, Refusal, Stop};

/// Python has five versions of the check.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Rule {
    /// `dependencies.verify_project_access`, used by every module but `projects`.
    Shared,
    /// The check of the `projects` module itself, for reading.
    Own,
    /// The same module, for what only the owner and an administrator may see.
    Owner,
    /// The check of the `boq` module: no archived project, and Python words every refusal.
    Live,
    /// The check of the `geo_hub` module: an administrator passes, also for a project that is not
    /// on file, and Python words every refusal.
    Mapped,
}

#[derive(sqlx::FromRow)]
struct Facts {
    owner: Option<String>,
    archived: bool,
    /// Through a team of the project or through the company that owns it.
    member: bool,
    /// Whether the user belongs to any company at all.
    in_a_company: bool,
}

/// A project that names no company belongs to the default one.
const FACTS: &str = "\
    SELECT p.owner_id AS owner, p.status = 'archived' AS archived, \
           (EXISTS (SELECT 1 FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                     WHERE t.project_id = p.id AND m.user_id = $2) \
            OR EXISTS (SELECT 1 FROM oe_legal_entities_member c WHERE c.user_id = $2 \
                        AND c.legal_entity_id = COALESCE(p.legal_entity_id, \
                            (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)))) AS member, \
           EXISTS (SELECT 1 FROM oe_legal_entities_member WHERE user_id = $2) AS in_a_company \
      FROM oe_projects_project p WHERE p.id = $1";

/// Let the user pass, refuse as Python does, or leave it to Python.
pub async fn check(pool: &Db, project: &str, user: &Principal, rule: Rule) -> Result<(), Stop> {
    let facts: Option<Facts> = sqlx::query_as(FACTS).bind(project).bind(&user.id).fetch_optional(pool).await?;
    decide(facts.as_ref(), user, rule)
}

/// The rule itself, in one place.
fn decide(facts: Option<&Facts>, user: &Principal, rule: Rule) -> Result<(), Stop> {
    if rule == Rule::Mapped {
        if user.is_admin() {
            return Ok(());
        }
        return decide(facts, user, Rule::Shared).map_err(|_| Stop::Forward("Python words this refusal"));
    }
    let not_found = || Stop::from(Refusal::new(StatusCode::NOT_FOUND, "Project not found"));
    let facts = match (facts, rule) {
        (Some(facts), Rule::Shared) => facts,
        (Some(facts), _) if !facts.archived => facts,
        (None, Rule::Shared) => return Err(not_found()),
        _ => return Err(Stop::Forward("Python translates this refusal")),
    };
    if user.is_admin() || facts.owner.as_deref() == Some(user.id.as_str()) {
        return Ok(());
    }
    if rule == Rule::Owner {
        return Err(Refusal::new(StatusCode::FORBIDDEN, "You do not have access to this project").into());
    }
    if facts.member {
        return Ok(());
    }
    if rule == Rule::Live {
        return Err(Stop::Forward("Python translates this refusal"));
    }
    if rule == Rule::Own && facts.in_a_company {
        let detail = json!({
            "code": "legal_entities.forbidden",
            "message": "This project belongs to a company you are not a member of.",
        });
        return Err(Refusal::new(StatusCode::FORBIDDEN, detail).into());
    }
    Err(not_found())
}

#[cfg(test)]
mod tests {
    use serde_json::Value;

    use super::*;

    fn answer(facts: Option<Facts>, role: &str, rule: Rule) -> u16 {
        let user = Principal { id: "me".into(), role: role.into(), metadata: Value::Null };
        match decide(facts.as_ref(), &user, rule) {
            Ok(()) => 200,
            Err(Stop::Refuse(refusal)) => refusal.status.as_u16(),
            Err(Stop::Forward(_)) => 0,
        }
    }

    fn project(owner: &str, archived: bool, member: bool, in_a_company: bool) -> Option<Facts> {
        Some(Facts { owner: Some(owner.into()), archived, member, in_a_company })
    }

    #[test]
    fn the_shared_rule() {
        let ask = |facts, role| answer(facts, role, Rule::Shared);
        assert_eq!(ask(None, "admin"), 404);
        assert_eq!(ask(project("me", true, false, false), "viewer"), 200);
        assert_eq!(ask(project("you", false, true, false), "viewer"), 200);
        assert_eq!(ask(project("you", false, false, true), "manager"), 404);
        assert_eq!(ask(project("you", false, false, false), "admin"), 200);
        assert_eq!(ask(project("you", false, false, false), "superuser"), 404);
    }

    #[test]
    fn the_rule_of_the_projects_module() {
        let ask = |facts, role| answer(facts, role, Rule::Own);
        assert_eq!(ask(None, "admin"), 0);
        assert_eq!(ask(project("me", true, true, false), "admin"), 0);
        assert_eq!(ask(project("me", false, false, false), "viewer"), 200);
        assert_eq!(ask(project("you", false, false, true), "manager"), 403);
        assert_eq!(ask(project("you", false, false, false), "manager"), 404);
    }

    #[test]
    fn the_rule_for_owners() {
        let ask = |facts, role| answer(facts, role, Rule::Owner);
        assert_eq!(ask(None, "admin"), 0);
        assert_eq!(ask(project("me", true, true, false), "admin"), 0);
        assert_eq!(ask(project("me", false, false, false), "viewer"), 200);
        assert_eq!(ask(project("you", false, false, false), "admin"), 200);
        assert_eq!(ask(project("you", false, true, true), "manager"), 403);
    }

    #[test]
    fn the_rule_of_the_map() {
        let ask = |facts, role| answer(facts, role, Rule::Mapped);
        assert_eq!(ask(None, "admin"), 200);
        assert_eq!(ask(None, "manager"), 0);
        assert_eq!(ask(project("me", true, false, false), "viewer"), 200);
        assert_eq!(ask(project("you", false, true, true), "viewer"), 200);
        assert_eq!(ask(project("you", false, false, false), "admin"), 200);
        assert_eq!(ask(project("you", false, false, true), "manager"), 0);
    }

    #[test]
    fn the_rule_of_the_bills() {
        let ask = |facts, role| answer(facts, role, Rule::Live);
        assert_eq!(ask(None, "admin"), 0);
        assert_eq!(ask(project("me", true, true, false), "admin"), 0);
        assert_eq!(ask(project("me", false, false, false), "viewer"), 200);
        assert_eq!(ask(project("you", false, true, true), "viewer"), 200);
        assert_eq!(ask(project("you", false, false, false), "admin"), 200);
        assert_eq!(ask(project("you", false, false, true), "manager"), 0);
    }
}
