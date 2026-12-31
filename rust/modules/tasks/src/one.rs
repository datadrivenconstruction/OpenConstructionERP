//! Changing, completing and deleting one task, which other modules hear of.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, Field, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State,
    Stop, Update, Written,
    body::{flag, id, list, one_of, record, stripped, text},
    json, projects,
};
use serde_json::{Map, Value, json};

use crate::{
    ONE, Row, Task,
    rules::{Judged, RULES},
    today,
    write::audited,
};

const PATH: &str = "/api/v1/tasks/{task_id}";
const NO_NULL: Stop = Stop::Forward("a null where the column takes none");

pub(crate) fn routes(module: Module) -> Module {
    let by_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the task",
    };
    module
        .write_body("update_task", Method::PATCH, PATH, by_record("tasks.update"), State::On, update_task)
        .write("delete_task", Method::DELETE, PATH, by_record("tasks.delete"), State::On, delete_task)
        .write_body(
            "complete_task",
            Method::POST,
            "/api/v1/tasks/{task_id}/complete/",
            by_record("tasks.update"),
            State::On,
            complete_task,
        )
}

fn event(name: &'static str, task: &str, data: Value) -> Event {
    Event { name, source_module: "oe_tasks", object: format!("task:{task}"), data }
}

/// The task, locked, when it is open to the user.
async fn opened(ctx: &Ctx, user: &Principal, change: &mut Change, task: &str) -> Result<Row, Stop> {
    sqlx::query("SELECT 1 FROM oe_tasks_task WHERE id = $1 FOR UPDATE").bind(task).execute(change.db()).await?;
    let row: Option<Row> = sqlx::query_as(ONE).bind(task).fetch_optional(change.db()).await?;
    let row = row
        .filter(|row| !row.is_private || row.created_by.as_deref() == Some(user.id.as_str()))
        .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Task not found"))?;
    projects::check(&ctx.pool, &row.project_id, user, Rule::Shared).await?;
    Ok(row)
}

/// The columns with text of a patch, in the order of the schema.
#[derive(Default)]
struct Patch {
    task_type: Option<String>,
    title: Option<String>,
    description: Option<Option<String>>,
    checklist: Option<Option<Vec<Value>>>,
    responsible_id: Option<Option<String>>,
    persons_involved: Option<Option<Vec<String>>>,
    due_date: Option<Option<String>>,
    milestone_id: Option<Option<String>>,
    meeting_id: Option<Option<String>>,
    status: Option<String>,
    priority: Option<String>,
    result: Option<Option<String>>,
    is_private: Option<bool>,
    depends_on: Option<Option<String>>,
    metadata: Option<Map<String, Value>>,
    contact: Option<Option<String>>,
}

/// An entry of a checklist with the fields that were sent, `model_dump(exclude_unset=True)`.
fn entry(value: &Value) -> Option<Value> {
    let sent = value.as_object()?;
    let mut kept = Map::new();
    if let Some(id) = sent.get("id") {
        kept.insert("id".to_owned(), if id.is_null() { Value::Null } else { text(0, usize::MAX)(id)?.into() });
    }
    kept.insert("text".to_owned(), text(1, 500)(sent.get("text")?)?.into());
    if let Some(completed) = sent.get("completed") {
        kept.insert("completed".to_owned(), flag(completed)?.into());
    }
    Some(Value::Object(kept))
}

/// `^\d{4}-\d{2}-\d{2}$`; other digits than these are left to Python.
fn due(value: &Value) -> Option<String> {
    let shape = |(at, b): (usize, u8)| if at == 4 || at == 7 { b == b'-' } else { b.is_ascii_digit() };
    stripped(10, 10)(value).filter(|day| day.len() == 10 && day.bytes().enumerate().all(shape))
}

/// What was sent for a column that takes no null.
fn some<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    field.sent().map(|value| value.ok_or(NO_NULL)).transpose()
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let all = usize::MAX;
        Ok(Self {
            task_type: some(fields.get("task_type", stripped(1, 50))?)?,
            title: some(fields.get("title", stripped(1, 500))?)?,
            description: fields.get("description", stripped(0, 5000))?.sent(),
            checklist: fields.get("checklist", list(0, all, entry))?.sent(),
            responsible_id: fields.get("responsible_id", stripped(0, 36))?.sent(),
            persons_involved: fields.get("persons_involved", list(0, all, stripped(0, all)))?.sent(),
            due_date: fields.get("due_date", due)?.sent(),
            milestone_id: fields.get("milestone_id", stripped(0, 36))?.sent(),
            meeting_id: fields.get("meeting_id", stripped(0, 36))?.sent(),
            status: some(fields.get("status", stripped(1, 50))?)?,
            priority: some(fields.get("priority", one_of(&["low", "normal", "high", "urgent"]))?)?,
            result: fields.get("result", stripped(0, 5000))?.sent(),
            is_private: some(fields.get("is_private", flag)?)?,
            depends_on: fields.get("depends_on", id)?.sent(),
            metadata: some(fields.get("metadata", record)?)?,
            contact: fields.get("assignee_contact_id", id)?.sent(),
        })
    }
}

/// The user behind a contact and the name of the contact, `_contact_assignee`.
async fn contact(user: &Principal, change: &mut Change, contact: &str) -> Result<(Option<String>, String), Stop> {
    type Found = (bool, Option<String>, Option<String>, Option<String>, Option<String>, Option<String>);
    let found: Option<Found> = sqlx::query_as(
        "SELECT is_active AND ($2 OR tenant_id::text = $3 OR created_by::text = $3) IS TRUE, user_id::text, \
         first_name, last_name, company_name, primary_email FROM oe_contacts_contact WHERE id = $1",
    )
    .bind(contact)
    .bind(user.is_admin())
    .bind(&user.id)
    .fetch_optional(change.db())
    .await?;
    let Some((true, account, first, last, company, email)) = found else {
        return Err(Stop::Forward("a contact that Python refuses"));
    };
    let person: Vec<String> = [first, last].into_iter().flatten().filter(|part| !part.is_empty()).collect();
    let name = [Some(person.join(" ")), company, email].into_iter().flatten().find(|name| !name.is_empty());
    Ok((account.filter(|account| !account.is_empty()), name.unwrap_or_default()))
}

/// Whether a task may wait for another: one of its project, whose own chain does not lead back.
async fn no_cycle(change: &mut Change, task: &str, project: &str, first: &str) -> Result<(), Stop> {
    let mut visited = vec![task.to_owned()];
    let mut next = Some(first.to_owned());
    while let Some(id) = next {
        if visited.contains(&id) {
            return Err(Stop::Forward("a circle of tasks, which Python says"));
        }
        let found: Option<(String, Option<String>)> =
            sqlx::query_as("SELECT project_id, depends_on FROM oe_tasks_task WHERE id = $1")
                .bind(&id)
                .fetch_optional(change.db())
                .await?;
        next = match found {
            Some((of, after)) if of == project => after,
            _ => return Err(Stop::Forward("a task to wait for that is not in the project, which Python says")),
        };
        visited.push(id);
    }
    Ok(())
}

fn may_move(from: &str, to: &str) -> bool {
    match from {
        "draft" => matches!(to, "open" | "in_progress" | "completed"),
        "open" => matches!(to, "in_progress" | "completed" | "draft"),
        "in_progress" => matches!(to, "completed" | "open"),
        "completed" => matches!(to, "open" | "in_progress"),
        _ => false,
    }
}

async fn update_task(ctx: Ctx, user: Principal, mut new: Patch, mut change: Change) -> Result<Written, Stop> {
    let task = ctx.id("task_id")?;
    let old = opened(&ctx, &user, &mut change, task).await?;
    let mut late_responsible = false;
    if let Some(picked) = new.contact.take() {
        let fields = new.metadata.get_or_insert_default();
        fields.insert("assignee_contact_id".to_owned(), json!(picked));
        if let Some(picked) = picked {
            let (account, name) = contact(&user, &mut change, &picked).await?;
            fields.insert("assignee_name".to_owned(), name.into());
            late_responsible = new.responsible_id.is_none();
            new.responsible_id = Some(account);
        }
    }
    let moves = new.status.as_ref().filter(|status| **status != old.status);
    if old.status == "completed" && moves.is_none() {
        return Err(Stop::Forward("an edit of a completed task, which Python refuses"));
    }
    if let Some(Some(first)) = &new.depends_on {
        no_cycle(&mut change, task, &old.project_id, first).await?;
    }
    if moves.is_some_and(|status| !may_move(&old.status, status)) {
        return Err(Stop::Forward("a move of the status that Python refuses"));
    }

    let metadata = new.metadata.map(|sent| json::merged(&old.metadata, sent)).transpose()?;
    let after: Value = serde_json::from_str(metadata.as_ref().unwrap_or(&old.metadata))
        .map_err(|_| Stop::Forward("a stored record of another shape"))?;
    let judged = Judged {
        id: task.to_owned(),
        task_type: new.task_type.as_ref().unwrap_or(&old.task_type).clone(),
        status: new.status.as_ref().unwrap_or(&old.status).clone(),
        due_date: new.due_date.clone().flatten(),
        responsible_id: new.responsible_id.as_ref().unwrap_or(&old.responsible_id).clone(),
        assignee_name: after.get("assignee_name").cloned().unwrap_or(Value::Null),
        checklist: match &new.checklist {
            Some(sent) => sent.clone().unwrap_or_default(),
            None => json::list(&old.checklist)?,
        },
        result: new.result.as_ref().unwrap_or(&old.result).clone(),
    };

    let mut update = Update::new("oe_tasks_task");
    let mut sent: Vec<&str> = Vec::new();
    macro_rules! put {
        ($($field:ident),+) => {$(
            if let Some(value) = new.$field {
                update.put(stringify!($field), value, "");
                sent.push(stringify!($field));
            }
        )+};
    }
    macro_rules! put_json {
        ($field:ident) => {
            if let Some(value) = new.$field {
                update.put(stringify!($field), json::dumps(&json!(value)), "::text::json");
                sent.push(stringify!($field));
            }
        };
    }
    let before = old.responsible_id.as_ref().filter(|person| !person.is_empty());
    let assigned = new.responsible_id.clone().flatten().filter(|to| Some(to) != before);
    put!(task_type, title, description);
    put_json!(checklist);
    put!(responsible_id);
    put_json!(persons_involved);
    put!(due_date, milestone_id, meeting_id, status, priority, result, is_private, depends_on);
    if let Some(metadata) = metadata {
        update.put("metadata", metadata, "::text::json");
        sent.push("metadata_");
    }
    if late_responsible {
        // Python learns of the user behind the contact after it has read the other fields.
        sent.retain(|name| *name != "responsible_id");
        let at = sent.len() - 1;
        sent.insert(at, "responsible_id");
    }
    if sent.is_empty() {
        let reply = Reply::json(&Task::new(old, &today())?)?;
        return Ok(change.done(reply, History::Silent("nothing was sent"), Events::Silent("nothing was sent")));
    }

    let warnings = RULES.gate(&ctx, &judged, None)?;
    update.run(task, change.db()).await?;
    let row: Row = sqlx::query_as(ONE).bind(task).fetch_one(change.db()).await?;
    let details = json!({"title": short(&row.title), "updated_fields": sent});
    let history = audited(&mut change, &user, task, details).await?;
    let mut events = vec![updated(task, &row.project_id, &sent)];
    if let Some(to) = assigned {
        let data = json!({
            "project_id": row.project_id,
            "task_id": task,
            "title": row.title,
            "responsible_id": to,
            "assigned_by": user.id,
        });
        events.push(event("task.assigned", task, data));
    }
    let answer = Task { validation_warnings: warnings, ..Task::new(row, &today())? };
    Ok(change.done(Reply::json(&answer)?, history, Events::Send(events)))
}

fn short(title: &str) -> String {
    title.chars().take(100).collect()
}

fn updated(task: &str, project: &str, fields: &[&str]) -> Event {
    event("tasks.task.updated", task, json!({"task_id": task, "project_id": project, "updated_fields": fields}))
}

async fn delete_task(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let task = ctx.id("task_id")?;
    let row = opened(&ctx, &user, &mut change, task).await?;
    sqlx::query("DELETE FROM oe_tasks_task WHERE id = $1").bind(task).execute(change.db()).await?;
    let data = json!({"task_id": task, "project_id": row.project_id});
    let events = Events::Send(vec![event("tasks.task.deleted", task, data)]);
    Ok(change.done(Reply::nothing(), History::Silent("Python writes no history for a deleted task"), events))
}

struct Done {
    result: Option<String>,
}

impl Input for Done {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { result: fields.get("result", text(0, 2000))?.optional() })
    }
}

async fn complete_task(ctx: Ctx, user: Principal, done: Done, mut change: Change) -> Result<Written, Stop> {
    let task = ctx.id("task_id")?;
    let old = opened(&ctx, &user, &mut change, task).await?;
    if old.status == "completed" {
        return Err(Stop::Forward("a task that is completed, which Python says"));
    }
    if let Some(first) = &old.depends_on {
        let status: Option<String> = sqlx::query_scalar("SELECT status FROM oe_tasks_task WHERE id = $1")
            .bind(first)
            .fetch_optional(change.db())
            .await?;
        if status.is_some_and(|status| status != "completed") {
            return Err(Stop::Forward("a task that waits for another, which Python says"));
        }
    }
    let metadata: Value =
        serde_json::from_str(&old.metadata).map_err(|_| Stop::Forward("a stored record of another shape"))?;
    let judged = Judged {
        id: task.to_owned(),
        task_type: old.task_type,
        status: "completed".to_owned(),
        due_date: None,
        responsible_id: old.responsible_id,
        assignee_name: metadata.get("assignee_name").cloned().unwrap_or(Value::Null),
        checklist: json::list(&old.checklist)?,
        result: done.result.clone().or(old.result),
    };
    let warnings = RULES.gate(&ctx, &judged, None)?;
    let mut fields = vec!["status"];
    let mut update = Update::new("oe_tasks_task");
    update.put("status", "completed".to_owned(), "");
    if let Some(result) = done.result {
        update.put("result", result, "");
        fields.push("result");
    }
    update.run(task, change.db()).await?;
    let row: Row = sqlx::query_as(ONE).bind(task).fetch_one(change.db()).await?;
    let details = json!({"title": short(&row.title), "updated_fields": fields, "completed": true});
    let history = audited(&mut change, &user, task, details).await?;
    let events = Events::Send(vec![updated(task, &row.project_id, &fields)]);
    let answer = Task { validation_warnings: warnings, ..Task::new(row, &today())? };
    Ok(change.done(Reply::json(&answer)?, history, events))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_entry_keeps_what_was_sent() {
        assert_eq!(
            entry(&json!({"completed": true, "text": " a ", "x": 1})),
            Some(json!({"text": " a ", "completed": true}))
        );
        assert_eq!(entry(&json!({"text": "a", "id": null})), Some(json!({"id": null, "text": "a"})));
        assert_eq!(entry(&json!({"text": ""})), None);
        assert_eq!(entry(&json!({"id": "1"})), None);
    }

    #[test]
    fn a_due_date_has_a_shape() {
        assert_eq!(due(&json!(" 2026-02-31 ")), Some("2026-02-31".to_owned()));
        assert_eq!(due(&json!("2026-2-31")), None);
        assert_eq!(due(&json!("2026-02-3x")), None);
    }

    #[test]
    fn moves() {
        assert!(may_move("completed", "open") && may_move("draft", "completed"));
        assert!(!may_move("in_progress", "draft") && !may_move("open", "done") && !may_move("odd", "open"));
    }
}
