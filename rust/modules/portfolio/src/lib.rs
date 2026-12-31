//! The portfolio: its tree of nodes, the links between schedules and the critical path below a node.

mod cpm;

use std::collections::{HashMap, HashSet};

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, failed},
};
use serde::Serialize;

const READ: &str = "portfolio.read";

#[must_use]
pub fn module() -> Module {
    let of_schedule =
        Access::NoProject { permission: Some(READ), reason: "the handler checks the project of the schedule" };
    let of_node = Access::NoProject {
        permission: Some(READ),
        reason: "the handler takes only schedules of projects the user may open",
    };
    let module = Module::new("portfolio")
        .get("tree", "/api/v1/portfolio/tree/", Access::Permission(READ), State::On, tree)
        .get("cross_links", "/api/v1/portfolio/cross-links/", of_schedule, State::On, cross_links)
        .get("node_cpm", "/api/v1/portfolio/nodes/{node_id}/cpm/", of_node, State::On, cpm::read);
    write::declare(module)
}

mod write;

#[derive(sqlx::FromRow)]
struct Row {
    id: String,
    parent_id: Option<String>,
    node_type: String,
    name: String,
    code: String,
    sort_order: i32,
}

#[derive(Serialize)]
struct Node<'a> {
    id: &'a str,
    parent_id: Option<&'a str>,
    node_type: &'a str,
    name: &'a str,
    code: &'a str,
    sort_order: i32,
    project_ids: Vec<&'a str>,
    children: Vec<Node<'a>>,
}

const NODES: &str =
    "SELECT t.id, t.parent_id, t.node_type, t.name, t.code, t.sort_order FROM oe_portfolio_node t ORDER BY t.ctid";
/// The projects the user may open, without the archived ones.
const PROJECTS: &str = "SELECT t.node_id, j.id FROM oe_portfolio_membership t \
     JOIN oe_projects_project j ON j.id = t.project_id WHERE j.status <> 'archived' AND ($2::bool OR j.owner_id = $1 \
         OR EXISTS (SELECT 1 FROM oe_teams_membership m JOIN oe_teams_team x ON x.id = m.team_id \
                    WHERE x.project_id = j.id AND m.user_id = $1) \
         OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
            IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $1))";

struct Tree<'a> {
    /// By parent, in their order.
    children: HashMap<Option<&'a str>, Vec<&'a Row>>,
    projects: HashMap<&'a str, Vec<&'a str>>,
    everything: bool,
}

impl<'a> Tree<'a> {
    fn new(rows: &'a [Row], projects: &'a [(String, String)], everything: bool) -> Self {
        let known: HashSet<&str> = rows.iter().map(|row| row.id.as_str()).collect();
        let mut children: HashMap<Option<&str>, Vec<&Row>> = HashMap::new();
        for row in rows {
            // A node whose parent is gone is a root.
            children.entry(row.parent_id.as_deref().filter(|id| known.contains(id))).or_default().push(row);
        }
        for list in children.values_mut() {
            list.sort_by(|a, b| (a.sort_order, &a.name).cmp(&(b.sort_order, &b.name)));
        }
        let mut direct: HashMap<&str, Vec<&str>> = HashMap::new();
        for (node, project) in projects {
            direct.entry(node).or_default().push(project);
        }
        direct.values_mut().for_each(|list| list.sort_unstable());
        Self { children, projects: direct, everything }
    }

    /// The nodes below `parent` that are visible or have a visible node below them.
    fn below(&self, parent: Option<&'a str>) -> Vec<Node<'a>> {
        let rows = self.children.get(&parent).into_iter().flatten();
        let node = |row: &&'a Row| {
            let children = self.below(Some(&row.id));
            let project_ids = self.projects.get(row.id.as_str()).cloned().unwrap_or_default();
            (self.everything || !project_ids.is_empty() || !children.is_empty()).then(|| Node {
                id: &row.id,
                parent_id: parent,
                node_type: &row.node_type,
                name: &row.name,
                code: &row.code,
                sort_order: row.sort_order,
                project_ids,
                children,
            })
        };
        rows.filter_map(node).collect()
    }
}

async fn tree(ctx: Ctx, user: Principal) -> Outcome {
    let rows: Vec<Row> = sqlx::query_as(NODES).fetch_all(&ctx.pool).await.map_err(failed)?;
    let projects: Vec<(String, String)> =
        sqlx::query_as(PROJECTS).bind(&user.id).bind(user.is_admin()).fetch_all(&ctx.pool).await?;
    Reply::json(&Tree::new(&rows, &projects, user.is_admin()).below(None))
}

#[derive(Serialize, sqlx::FromRow)]
struct Link {
    id: Id,
    predecessor_schedule_id: Id,
    predecessor_activity_id: Id,
    predecessor_schedule_name: Option<String>,
    predecessor_activity_name: Option<String>,
    successor_schedule_id: Id,
    successor_activity_id: Id,
    successor_schedule_name: Option<String>,
    successor_activity_name: Option<String>,
    dep_type: String,
    lag_days: i32,
    created_at: String,
    updated_at: String,
}

const PROJECT: &str = "SELECT project_id FROM oe_schedule_schedule WHERE id = $1";
const LINKS: &str = concat!(
    "SELECT t.id, t.predecessor_schedule_id, t.predecessor_activity_id, ps.name AS predecessor_schedule_name, \
     pa.name AS predecessor_activity_name, t.successor_schedule_id, t.successor_activity_id, \
     ss.name AS successor_schedule_name, sa.name AS successor_activity_name, t.dep_type, t.lag_days, ",
    moment!("t.created_at"),
    " AS created_at, ",
    moment!("t.updated_at"),
    " AS updated_at FROM oe_portfolio_cross_link t \
     LEFT JOIN oe_schedule_schedule ps ON ps.id = t.predecessor_schedule_id \
     LEFT JOIN oe_schedule_activity pa ON pa.id = t.predecessor_activity_id \
     LEFT JOIN oe_schedule_schedule ss ON ss.id = t.successor_schedule_id \
     LEFT JOIN oe_schedule_activity sa ON sa.id = t.successor_activity_id \
     WHERE t.predecessor_schedule_id = $1 OR t.successor_schedule_id = $1 ORDER BY t.ctid"
);

async fn cross_links(ctx: Ctx, user: Principal) -> Outcome {
    let schedule = ask::required(ask::id(&ctx, "schedule_id")?)?;
    let project: Option<String> = sqlx::query_scalar(PROJECT).bind(schedule).fetch_optional(&ctx.pool).await?;
    let project = project.ok_or(Stop::Forward("no such schedule"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared)
        .await
        .map_err(|_| Stop::Forward("Python words this refusal"))?;
    let links: Vec<Link> = sqlx::query_as(LINKS).bind(schedule).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&links)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn row(id: &str, parent: Option<&str>, order: i32) -> Row {
        let text = |text: &str| text.to_owned();
        Row {
            id: text(id),
            parent_id: parent.map(text),
            node_type: text("programme"),
            name: text(id),
            code: String::new(),
            sort_order: order,
        }
    }

    #[test]
    fn only_what_leads_to_a_project() {
        let rows = [row("b", None, 1), row("a", Some("gone"), 1), row("c", Some("b"), 0), row("d", Some("b"), 0)];
        let projects = [("c".to_owned(), "p".to_owned())];
        let tree = Tree::new(&rows, &projects, false).below(None);
        assert_eq!((tree.len(), tree[0].id, tree[0].children.len()), (1, "b", 1));
        let tree = Tree::new(&rows, &projects, true).below(None);
        assert_eq!((tree[0].id, tree[0].parent_id, tree[1].children.len()), ("a", None, 2));
    }
}
