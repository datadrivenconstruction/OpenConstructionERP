//! Evidence packs: what a project has on record behind a claim, in order of time and with a digest.
//!
//! Python runs the rules of the module over a finished pack. A pack in order of time that is counted
//! as it is built can only miss a name; such a pack is left to Python, which words the finding.

mod pack;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment,
    stored::{Id, failed},
    text::py_strip,
};
use pack::{Entry, Pack};
use sqlx::FromRow;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some("claims_evidence.read"), rule: Rule::Shared };
    Module::new("claims_evidence")
        .get("get_evidence_pack", "/api/v1/claims-evidence/projects/{project_id}/pack", of_project, State::On, evidence)
        .reading(|ctx| Asked::read(ctx).map(drop))
}

struct Asked<'a> {
    subject: &'a str,
    basis: &'a str,
    limit: i64,
}

impl<'a> Asked<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let asked = Self {
            subject: ask::required(ask::text(ctx, "subject_ref", 0, 4096)?)?,
            basis: ask::text(ctx, "basis", 0, 4096)?.unwrap_or("dispute"),
            limit: ask::whole(ctx, "limit", 1, 2000)?.unwrap_or(500),
        };
        if py_strip(asked.subject).is_empty() || py_strip(asked.basis).is_empty() {
            return Err(Stop::Forward("Python refuses a pack without a name"));
        }
        Ok(asked)
    }
}

const ACTIVITY: &str = concat!(
    "SELECT t.id, t.entity_type, t.action, t.module, t.actor_id, t.reason, ",
    moment!("t.created_at"),
    " AS created_at FROM oe_activity_log t WHERE t.parent_entity_id = $1 OR t.entity_id = $1 ",
    "ORDER BY t.created_at DESC, t.id DESC LIMIT $2"
);

#[derive(FromRow)]
struct Activity {
    id: Id,
    entity_type: String,
    action: String,
    module: Option<String>,
    actor_id: Option<Id>,
    reason: Option<String>,
    created_at: String,
}

impl Activity {
    fn entry(self) -> Entry {
        let title = if self.entity_type.is_empty() {
            self.action.clone()
        } else {
            py_strip(&format!("{} {}", self.entity_type, self.action)).to_owned()
        };
        Entry {
            ref_id: self.id.0,
            source_module: or(self.module.unwrap_or_default(), "activity_log"),
            title: or(title, "activity"),
            kind: self.action,
            occurred_at: iso(&self.created_at),
            actor_id: self.actor_id.map(|id| id.0),
            summary: self.reason.unwrap_or_default(),
        }
    }
}

const CHANGES: &str = concat!(
    "SELECT t.id, t.source, t.kind, t.code, t.title, ",
    moment!("t.created_at"),
    " AS created_at FROM (",
    "SELECT id, 'notices' AS source, 'notice' AS kind, code, title, created_at ",
    "FROM oe_variations_notice WHERE project_id = $1 UNION ALL ",
    "SELECT id, 'variations', 'variation_request', code, title, created_at ",
    "FROM oe_variations_request WHERE project_id = $1 UNION ALL ",
    "SELECT id, 'variations', 'variation_order', code, title, created_at ",
    "FROM oe_variations_order WHERE project_id = $1 UNION ALL ",
    "SELECT id, 'changeorders', 'change_order', code, title, created_at ",
    "FROM oe_changeorders_order WHERE project_id = $1 UNION ALL ",
    "SELECT id, 'moc', 'moc_entry', code, title, created_at FROM oe_moc_entry WHERE project_id = $1) t"
);

#[derive(FromRow)]
struct Change {
    id: Id,
    source: String,
    kind: String,
    code: String,
    title: String,
    created_at: String,
}

impl Change {
    fn entry(self) -> Entry {
        let title = or(py_strip(&self.title).to_owned(), &self.code);
        let label = if self.code.is_empty() { title } else { py_strip(&format!("{} {title}", self.code)).to_owned() };
        Entry {
            ref_id: self.id.0,
            source_module: self.source,
            title: or(label, &self.kind),
            kind: self.kind,
            occurred_at: iso(&self.created_at),
            actor_id: None,
            summary: String::new(),
        }
    }
}

fn or(text: String, other: &str) -> String {
    if text.is_empty() { other.to_owned() } else { text }
}

/// The moment as Python's `isoformat` writes it. Such texts of one length order sort by time.
fn iso(moment: &str) -> String {
    moment.replace('Z', "+00:00")
}

async fn evidence(ctx: Ctx, _: Principal) -> Outcome {
    let asked = Asked::read(&ctx)?;
    let project = ctx.project()?;
    let activity: Vec<Activity> =
        sqlx::query_as(ACTIVITY).bind(project).bind(asked.limit).fetch_all(&ctx.pool).await.map_err(failed)?;
    let changes: Vec<Change> = sqlx::query_as(CHANGES).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let entries: Vec<Entry> =
        activity.into_iter().map(Activity::entry).chain(changes.into_iter().map(Change::entry)).collect();
    if entries.iter().any(|entry| py_strip(&entry.source_module).is_empty()) {
        return Err(Stop::Forward("Python refuses an entry without a source"));
    }
    Reply::json(&Pack::new(asked.subject, asked.basis, entries))
}
