//! What the rule set `permits` finds in a project, as in `validators.py`.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, Texts,
    stored::{Id, failed},
    workdays::Workdays,
};
use serde::Serialize;
use sqlx::FromRow;

use crate::{
    Condition, Page,
    applications::Edge,
    counted, filings,
    outlook::{Row, Snapshot, snapshot, timeline, today},
    register::warning,
    types::{Type, Types, types},
};

const OPEN: [&str; 4] = ["open", "evidence_submitted", "discharge_applied", "breach"];

#[derive(Serialize)]
struct Found {
    rule_id: String,
    passed: bool,
    severity: &'static str,
    message: String,
    element_ref: String,
    suggestion: Option<String>,
}

struct Book {
    texts: Texts,
    found: Vec<Found>,
}

impl Book {
    fn add(
        &mut self,
        (key, severity): (&str, &'static str),
        passed: bool,
        about: &str,
        values: &[(&str, &str)],
    ) -> Result<(), Stop> {
        let (message, suggestion) = if passed {
            (self.texts.say("common.ok", &[])?, None)
        } else {
            let base = format!("permits.rules.{key}");
            let suggestion = self.texts.say(&format!("{base}.suggestion"), &[])?;
            (self.texts.say(&format!("{base}.fail"), values)?, Some(suggestion))
        };
        let rule_id = format!("permits.{key}");
        self.found.push(Found { rule_id, passed, severity, message, element_ref: about.to_owned(), suggestion });
        Ok(())
    }
}

/// `find_cycle`: the first way that comes back to where it was.
fn cycle(edges: &[Edge]) -> Option<Vec<&str>> {
    fn visit<'a>(
        node: &'a str,
        graph: &HashMap<&'a str, Vec<&'a str>>,
        way: &mut Vec<&'a str>,
        seen: &mut HashSet<&'a str>,
    ) -> Option<Vec<&'a str>> {
        seen.insert(node);
        way.push(node);
        for next in graph.get(node).into_iter().flatten().copied() {
            if let Some(at) = way.iter().position(|held| *held == next) {
                let mut found = way[at..].to_vec();
                found.push(next);
                return Some(found);
            }
            if !seen.contains(next)
                && let Some(found) = visit(next, graph, way, seen)
            {
                return Some(found);
            }
        }
        way.pop();
        None
    }
    let mut graph: HashMap<&str, Vec<&str>> = HashMap::new();
    for edge in edges {
        graph.entry(&edge.requirement).or_default().push(&edge.other);
    }
    let mut seen = HashSet::new();
    for edge in edges {
        if !seen.contains(edge.requirement.as_str())
            && let Some(found) = visit(&edge.requirement, &graph, &mut Vec::new(), &mut seen)
        {
            return Some(found);
        }
    }
    None
}

#[derive(FromRow)]
struct Filing {
    id: Id,
    referenced: bool,
}

#[derive(FromRow)]
struct Permit {
    id: Id,
    decision_id: Id,
    valid_until: Option<String>,
    /// Days left, of a permit that can still lapse.
    days: Option<i32>,
}

#[derive(FromRow)]
struct Release {
    id: Id,
    proven: bool,
}

/// The decision that now stands on each application, in the order the first ones came.
fn standing(all: Vec<filings::Decision>) -> Vec<filings::Decision> {
    let mut at: HashMap<String, usize> = HashMap::new();
    let mut standing: Vec<filings::Decision> = Vec::new();
    for decision in all {
        match at.get(&decision.application_id.0) {
            Some(held) => standing[*held] = decision,
            None => {
                at.insert(decision.application_id.0.clone(), standing.len());
                standing.push(decision);
            }
        }
    }
    standing
}

fn unconfirmed(kind: &Type) -> bool {
    let asks = |status: &Option<String>| status.as_deref() == Some("unconfirmed");
    let clock = asks(&kind.clock.review_status) && kind.clock.period("").flatten().is_some_and(|it| it.period != 0);
    clock || kind.validity.as_ref().is_some_and(|held| asks(&held.review_status) && held.lapse_if_not_started.is_some())
}

struct Payload {
    snapshot: Snapshot,
    rows: Vec<Row>,
    filings: Vec<Filing>,
    decisions: Vec<filings::Decision>,
    permits: Vec<Permit>,
    conditions: Vec<Condition>,
    releases: Vec<Release>,
}

fn check(book: &mut Book, held: &Payload, types: Option<&Types>, today: &str) -> Result<(), Stop> {
    for line in held.snapshot.lines.iter().filter(|line| line.need.applicable) {
        let named = !line.applicant_role.is_empty() && line.responsible;
        let values = [("code", line.permit_type_code.as_str())];
        book.add(("requirement_has_applicant_and_owner", "error"), named, &line.need.id, &values)?;
    }
    let found = cycle(&held.snapshot.edges);
    let way = found.as_ref().map(|nodes| nodes.join(" -> ")).unwrap_or_default();
    book.add(("dependency_acyclic", "error"), found.is_none(), "roadmap", &[("cycle", way.as_str())])?;
    for row in held.rows.iter().filter(|row| row.needed_by.is_some()) {
        let days = row.conflict_days.to_string();
        let passed = !row.schedule_conflict || row.conflict_accepted;
        book.add(("forecast_before_needed_by", "warning"), passed, &row.requirement_id, &[("days", days.as_str())])?;
    }
    for filing in &held.filings {
        book.add(("application_has_authority_reference", "warning"), filing.referenced, &filing.id.0, &[])?;
    }
    for decision in held.decisions.iter().filter(|decision| decision.outcome != "withdrawn") {
        let noticed = decision.document_revision_id.is_some();
        book.add(("decision_has_notice_document", "warning"), noticed, &decision.id.0, &[])?;
    }
    let decided: HashMap<&str, &str> =
        held.permits.iter().map(|permit| (permit.id.0.as_str(), permit.decision_id.0.as_str())).collect();
    let stated: HashSet<&str> =
        held.conditions.iter().filter_map(|row| decided.get(row.permit_id.0.as_str()).copied()).collect();
    for decision in held.decisions.iter().filter(|decision| decision.outcome == "granted_with_conditions") {
        let passed = stated.contains(decision.id.0.as_str()) && !decision.conditions_pending;
        book.add(("conditional_grant_has_conditions", "error"), passed, &decision.id.0, &[])?;
    }
    let open = |row: &&Condition| OPEN.contains(&row.state.as_str());
    for row in held.conditions.iter().filter(open) {
        let passed = !row.trigger.is_empty() && row.owner_user_id.is_some();
        book.add(("condition_has_trigger_and_owner", "error"), passed, &row.id.0, &[("number", row.number.as_str())])?;
    }
    for row in &held.conditions {
        if let Some(due) = &row.due_date {
            let overdue = open(&row) && due.as_str() < today;
            let values = [("number", row.number.as_str()), ("due", due.as_str())];
            book.add(("condition_due_not_passed", "error"), !overdue, &row.id.0, &values)?;
        }
    }
    for row in held.conditions.iter().filter(|row| row.kind == "suspensive" && row.trigger == "before_start") {
        let values = [("number", row.number.as_str())];
        book.add(("suspensive_condition_blocks_start", "error"), !open(&row), &row.id.0, &values)?;
    }
    for release in &held.releases {
        book.add(("discharge_has_evidence_and_verifier", "error"), release.proven, &release.id.0, &[])?;
    }
    for permit in &held.permits {
        if let (Some(days), Some(until)) = (permit.days, &permit.valid_until) {
            let passed = warning(days).is_none();
            book.add(("permit_not_lapsing", "warning"), passed, &permit.id.0, &[("until", until.as_str())])?;
        }
    }
    let Some(types) = types else { return Ok(()) };
    for kind in types.all() {
        if kind.clock.period("").flatten().is_some() {
            let sourced = kind.clock.source_url.as_ref().is_some_and(|url| !url.is_empty());
            book.add(("catalogue_figures_have_source", "error"), sourced, &kind.code, &[("code", kind.code.as_str())])?;
        }
    }
    for line in &held.snapshot.lines {
        let passed = !types.get(&line.permit_type_code).is_some_and(unconfirmed);
        let values = [("code", line.permit_type_code.as_str())];
        book.add(("unconfirmed_figure_used", "warning"), passed, &line.need.id, &values)?;
    }
    Ok(())
}

pub(crate) async fn validation(ctx: Ctx, _: Principal) -> Outcome {
    let (project, today) = (ctx.project()?, today(&ctx)?);
    let types = types(&ctx).await?;
    let days = Workdays::of_project(&ctx).await?;
    let mut db = ctx.pool.acquire().await?;
    let snapshot = snapshot(&mut db, project).await?;
    let rows = match &types {
        Some(types) => timeline(&mut db, project, (types, &days), &snapshot, today).await?,
        None => Vec::new(),
    };
    let filings = sqlx::query_as(
        "SELECT id, authority_reference <> '' AS referenced FROM oe_permits_application \
          WHERE project_id = $1 AND status IN ('submitted', 'validated', 'under_review', 'info_requested', 'decided') \
          ORDER BY attempt, created_at",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let decisions = standing(filings::decisions(&mut db, project).await?);
    let permits = sqlx::query_as(
        "SELECT id, decision_id, valid_until::text AS valid_until, \
                CASE WHEN status IN ('in_force', 'lapsed') THEN valid_until - $2 END AS days \
           FROM oe_permits_permit WHERE project_id = $1 ORDER BY created_at",
    )
    .bind(project)
    .bind(today)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let conditions = counted(&mut db, project).await?;
    let releases = sqlx::query_as(
        "SELECT id, coalesce(json_array_length(evidence_snapshot::text::json), 0) > 0 AND verifier_user_id IS NOT NULL \
                AND verifier_user_id IS DISTINCT FROM decided_by AS proven \
           FROM oe_permits_condition_discharge WHERE project_id = $1 AND mode = 'self_certified' ORDER BY created_at",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    drop(db);
    let mut book = Book { texts: ctx.texts("modules/permits/messages")?, found: Vec::new() };
    let held = Payload { snapshot, rows, filings, decisions, permits, conditions, releases };
    check(&mut book, &held, types.as_ref(), &today.to_string())?;
    Reply::json(&Page { total: book.found.len(), offset: 0, limit: book.found.len(), items: book.found })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn edge(requirement: &str, other: &str) -> Edge {
        Edge { requirement: requirement.to_owned(), other: other.to_owned(), on: "granted".to_owned() }
    }

    #[test]
    fn a_cycle_names_its_way() {
        assert_eq!(cycle(&[edge("a", "b"), edge("b", "c"), edge("a", "c")]), None);
        let round = [edge("a", "b"), edge("b", "c"), edge("c", "b")];
        assert_eq!(cycle(&round), Some(vec!["b", "c", "b"]));
        assert_eq!(cycle(&[edge("a", "a")]), Some(vec!["a", "a"]));
    }
}
