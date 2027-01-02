//! What the rule set `project_governance` finds in a project, as in `validators.py`.

use std::collections::HashMap;

use oe_core::{
    Ctx, Outcome, Principal, Stop, Texts, ask,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::Value;

use crate::{common, conditions, reads::page};

const ERROR: &str = "error";
const WARNING: &str = "warning";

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
            let base = format!("governance.rules.{key}");
            let suggestion = self.texts.say(&format!("{base}.suggestion"), &[])?;
            (self.texts.say(&format!("{base}.fail"), values)?, Some(suggestion))
        };
        let rule_id = format!("project_governance.{key}");
        self.found.push(Found { rule_id, passed, severity, message, element_ref: about.to_owned(), suggestion });
        Ok(())
    }
}

#[derive(sqlx::FromRow)]
struct Condition {
    id: Id,
    status: String,
    due_date: String,
}

#[derive(sqlx::FromRow)]
struct Decision {
    gate_code: String,
    decided_by: Id,
    snapshot: Option<String>,
}

/// Whether the four-eyes rule was on at this decision and the decider held one of the areas.
fn own_decision(decision: &Decision) -> Result<Option<bool>, Stop> {
    let unread = Stop::Forward("Python reads a snapshot written this way");
    let snapshot: Value = match &decision.snapshot {
        Some(text) => serde_json::from_str(text).map_err(|_| unread)?,
        None => Value::Null,
    };
    match snapshot.get("four_eyes") {
        None | Some(Value::Null | Value::Bool(false)) => return Ok(None),
        Some(Value::Bool(true)) => {}
        Some(_) => return Err(Stop::Forward("Python reads a snapshot written this way")),
    }
    let areas = snapshot.get("areas").and_then(Value::as_array).into_iter().flatten();
    let decider = decision.decided_by.0.as_str();
    let held = areas.filter(|area| area.get("applicable") != Some(&Value::Bool(false))).any(|area| {
        ["owner_user_id", "deputy_user_id"].iter().any(|name| area.get(name).and_then(Value::as_str) == Some(decider))
    });
    Ok(Some(held))
}

pub async fn validate_project(ctx: Ctx, _: Principal) -> Outcome {
    let sent = ask::day(&ctx, "today")?;
    let project = ctx.project()?;
    let mut db = ctx.pool.acquire().await?;
    common::require_model(&ctx, &mut db, false).await?;
    let today = match sent {
        Some(day) => day.to_string(),
        None => conditions::today(&mut db).await?,
    };
    let areas = common::areas(&mut db, project, false).await?;
    let by_id: HashMap<&str, &common::Area> = areas.iter().map(|area| (area.id.0.as_str(), area)).collect();
    let mut documents = common::documents(&mut db, project).await?;
    documents.retain(|document| by_id.contains_key(document.area_id.0.as_str()));
    let gates = common::gates(&mut db, project, false).await?;
    let gates = common::gates_out(&mut db, gates, None).await?;
    let mut book = Book { texts: ctx.texts(&format!("modules/{}/messages", common::MODULE))?, found: Vec::new() };

    for area in areas.iter().filter(|area| area.applicable) {
        let code = area.code.as_str();
        book.add(("area_has_owner", ERROR), area.owner_user_id.is_some(), code, &[("area", code)])?;
    }
    for gate in gates.iter().filter(|gate| !gate.historic && gate.status != "decided") {
        let required = documents.iter().any(|document| {
            by_id[document.area_id.0.as_str()].applicable && document.required_at_gates.0.contains(&gate.code)
        });
        book.add(("required_documents_defined", WARNING), required, &gate.code, &[("gate", &gate.code)])?;
    }
    for document in documents.iter().filter(|document| document.status == "binding") {
        let current = common::current_revision(&mut db, document.container_id.as_ref()).await?;
        let bound = document.bound_revision_id.as_ref().map(|id| id.0.as_str());
        let same = current.as_deref().is_none_or(|current| current.is_empty() || Some(current) == bound);
        let values = [("document", document.doc_type.as_str())];
        book.add(("binding_document_unchanged", WARNING), same, &document.id.0, &values)?;
    }
    let waiting: Vec<Condition> = sqlx::query_as(
        "SELECT id, status, due_date FROM oe_governance_condition \
          WHERE project_id = $1 AND status IN ('open', 'overdue') ORDER BY due_date, created_at",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    for condition in &waiting {
        let due: String = condition.due_date.chars().take(10).collect();
        let passed = due.is_empty() || due >= today;
        let values = [("condition", condition.id.0.as_str()), ("due", due.as_str())];
        book.add(("conditions_not_overdue", ERROR), passed, &condition.id.0, &values)?;
    }
    let mut planned: Vec<&common::GateOut> = gates.iter().filter(|gate| !gate.historic).collect();
    planned.sort_by_key(|gate| gate.sort_order);
    let mut previous: Option<String> = None;
    for gate in planned {
        let day: String = gate.target_date.chars().take(10).collect();
        if day.is_empty() {
            continue;
        }
        if let Some(before) = &previous {
            let values = [("gate", gate.code.as_str()), ("date", day.as_str()), ("previous", before.as_str())];
            book.add(("gate_date_after_previous", WARNING), day >= *before, &gate.code, &values)?;
        }
        previous = Some(day);
    }
    let decisions: Vec<Decision> = sqlx::query_as(
        "SELECT gate_code, decided_by, snapshot::text AS snapshot FROM oe_governance_decision \
          WHERE project_id = $1 ORDER BY decided_at, attempt_no",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    for decision in &decisions {
        if let Some(held) = own_decision(decision)? {
            let values = [("gate", decision.gate_code.as_str())];
            book.add(("decision_by_entitled_user", ERROR), !held, &decision.gate_code, &values)?;
        }
    }
    for area in areas.iter().filter(|area| !area.applicable) {
        let code = area.code.as_str();
        let reasoned = !area.na_rationale.trim().is_empty();
        book.add(("not_applicable_has_rationale", ERROR), reasoned, code, &[("area", code)])?;
    }
    page(book.found)
}
