//! The checks of the rule set `tasks`, `validators.py` of the module.

use oe_core::{
    Fail, Found, RuleSet,
    json::truthy,
    text::{day, py_strip},
};
use serde_json::Value;

/// A task as it will be after the write.
pub struct Judged {
    pub id: String,
    pub task_type: String,
    pub status: String,
    /// Only a due date that is written is judged.
    pub due_date: Option<String>,
    pub responsible_id: Option<String>,
    /// The name of a contact, from the metadata.
    pub assignee_name: Value,
    pub checklist: Vec<Value>,
    pub result: Option<String>,
}

pub static RULES: RuleSet<Judged> = RuleSet {
    name: "tasks",
    checks: &[
        ("tasks.due_date_exists", due_date_exists),
        ("tasks.checklist_closed", checklist_closed),
        ("tasks.decision_recorded", decision_recorded),
        ("tasks.owner_assigned", owner_assigned),
    ],
};

fn blank(text: Option<&String>) -> bool {
    text.is_none_or(|text| py_strip(text).is_empty())
}

fn due_date_exists(task: &Judged) -> Found {
    Ok(match &task.due_date {
        Some(due) if !blank(Some(due)) && day(due).is_none() => {
            vec![Fail::new("date_invalid", &task.id).with("field", "due_date").with("value", due)]
        }
        _ => Vec::new(),
    })
}

fn checklist_closed(task: &Judged) -> Found {
    let items: Vec<&Value> = task.checklist.iter().filter(|item| item.is_object()).collect();
    let open = items.iter().filter(|item| !item.get("completed").is_some_and(truthy)).count();
    if task.status != "completed" || open == 0 {
        return Ok(Vec::new());
    }
    Ok(vec![Fail::new("checklist_open", &task.id).with("count", open).with("total", items.len())])
}

fn decision_recorded(task: &Judged) -> Found {
    let missing = task.task_type == "decision" && task.status == "completed" && blank(task.result.as_ref());
    Ok(if missing { vec![Fail::new("decision_unrecorded", &task.id)] } else { Vec::new() })
}

fn owner_assigned(task: &Judged) -> Found {
    let owed = matches!(task.status.as_str(), "open" | "in_progress")
        && !matches!(task.task_type.as_str(), "personal" | "information" | "topic");
    let named = match &task.assignee_name {
        Value::Null => false,
        Value::String(name) => !py_strip(name).is_empty(),
        _ => true,
    };
    let missing = owed && !named && blank(task.responsible_id.as_ref());
    Ok(if missing { vec![Fail::new("owner_missing", &task.id)] } else { Vec::new() })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn task(status: &str) -> Judged {
        Judged {
            id: "t".to_owned(),
            task_type: "task".to_owned(),
            status: status.to_owned(),
            due_date: None,
            responsible_id: None,
            assignee_name: Value::Null,
            checklist: Vec::new(),
            result: None,
        }
    }

    #[test]
    fn a_due_date_is_on_the_calendar() {
        let due = |day: &str| due_date_exists(&Judged { due_date: Some(day.to_owned()), ..task("draft") }).unwrap();
        assert!(due("2026-02-28").is_empty() && due("").is_empty());
        let wrong = Fail::new("date_invalid", "t").with("field", "due_date").with("value", "2026-02-31");
        assert_eq!(due("2026-02-31"), [wrong]);
    }

    #[test]
    fn a_completed_task_leaves_nothing_open() {
        let checklist = vec![json!({"completed": true}), json!({"text": "a"}), json!("b")];
        let open = Judged { checklist, ..task("completed") };
        assert_eq!(
            checklist_closed(&open).unwrap(),
            [Fail::new("checklist_open", "t").with("count", 1).with("total", 2)]
        );
        assert!(checklist_closed(&Judged { status: "open".to_owned(), ..open }).unwrap().is_empty());
        let decision = Judged { task_type: "decision".to_owned(), result: Some(" ".to_owned()), ..task("completed") };
        assert_eq!(decision_recorded(&decision).unwrap().len(), 1);
        assert!(decision_recorded(&Judged { result: Some("yes".to_owned()), ..decision }).unwrap().is_empty());
    }

    #[test]
    fn work_under_way_has_somebody() {
        assert_eq!(owner_assigned(&task("open")).unwrap(), [Fail::new("owner_missing", "t")]);
        assert!(owner_assigned(&task("draft")).unwrap().is_empty());
        assert!(owner_assigned(&Judged { task_type: "topic".to_owned(), ..task("open") }).unwrap().is_empty());
        assert!(owner_assigned(&Judged { assignee_name: json!("Kolonne"), ..task("open") }).unwrap().is_empty());
        assert!(owner_assigned(&Judged { responsible_id: Some("a".to_owned()), ..task("open") }).unwrap().is_empty());
    }
}
