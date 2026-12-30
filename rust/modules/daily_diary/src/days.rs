//! A sealed day goes to the archive, or is opened again.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, History, Module, Principal, Refusal, Reply, State, Stop, Update, Written, ask,
    json,
};
use serde_json::{Value, json};

use crate::{DIARY_TO_CHANGE, Diary, NAME, locked};

const TABLE: &str = "oe_daily_diary_diary";
const NO_HISTORY: History = History::Silent("the diary writes no activity log");

pub fn add(module: Module) -> Module {
    let of_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project the diary belongs to",
    };
    module
        .write(
            "archive_diary",
            Method::POST,
            "/api/v1/daily-diary/diaries/{diary_id}/archive",
            of_record("daily_diary.archive"),
            State::On,
            archive,
        )
        .write(
            "unlock_diary",
            Method::POST,
            "/api/v1/daily-diary/diaries/{diary_id}/unlock",
            of_record("daily_diary.unlock"),
            State::On,
            unlock,
        )
        .reading(|ctx| reason(ctx).map(drop))
}

fn reason(ctx: &Ctx) -> Result<Option<&str>, Stop> {
    ask::text(ctx, "reason", 0, 2000)
}

async fn diary(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Diary, Stop> {
    let missing = Refusal::new(StatusCode::NOT_FOUND, "Daily diary not found").into();
    locked(ctx, user, change, DIARY_TO_CHANGE, "diary_id", missing).await
}

fn told(name: &'static str, diary: &Diary, data: Value) -> Events {
    Events::Send(vec![Event { name, source_module: NAME, object: format!("daily_diary:{}", diary.id.0), data }])
}

async fn archive(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let mut diary = diary(&ctx, &user, &mut change).await?;
    let refused = match diary.status.as_str() {
        "signed" => None,
        "archived" => Some(
            "Cannot transition diary from 'archived' to 'archived' - \
             status flow is open→closed→signed→archived and is one-way."
                .to_owned(),
        ),
        status @ ("open" | "closed") => Some(format!(
            "Cannot archive a '{status}' diary - it must be signed first so the archive carries a sealed snapshot."
        )),
        _ => return Err(Stop::Forward("a diary in a state nobody knows")),
    };
    if let Some(detail) = refused {
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let mut update = Update::new(TABLE);
    update.put("status", "archived", "");
    if let Some(at) = update.run(&diary.id.0, change.db()).await? {
        diary.updated_at = at;
    }
    diary.status = "archived".into();
    let data = json!({"diary_id": diary.id, "project_id": diary.project_id, "archived_by": user.id});
    let events = told("daily_diary.archived", &diary, data);
    let reply = Reply::json(&diary)?;
    Ok(change.done(reply, NO_HISTORY, events))
}

/// The list Python makes of `unlock_history`, where every empty value counts as no history.
fn history(stored: Option<&Value>) -> Result<Vec<Value>, Stop> {
    match stored {
        None | Some(Value::Null | Value::Bool(false)) => Ok(Vec::new()),
        Some(Value::Array(rows)) => Ok(rows.clone()),
        Some(_) => Err(Stop::Forward("a history of another shape")),
    }
}

async fn unlock(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let mut diary = diary(&ctx, &user, &mut change).await?;
    if diary.status == "open" {
        let reply = Reply::json(&diary)?;
        return Ok(change.done(reply, NO_HISTORY, Events::Silent("the diary was open already")));
    }
    if diary.status == "archived" {
        let detail = json!({
            "code": "diary_archived_cannot_unlock",
            "message": "Cannot unlock an archived diary - archive is terminal. Open a new diary instead.",
            "diary_id": diary.id,
            "status": "archived",
        });
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let reason = reason(&ctx)?;
    let now = change.now().await?;
    let mut rows = history(diary.metadata.0.get("unlock_history"))?;
    rows.push(json!({
        "unlocked_by": user.id,
        "unlocked_at": now.replace('Z', "+00:00"),
        "previous_status": diary.status,
        "reason": reason,
    }));
    diary.metadata.0.insert("unlock_history".into(), rows.into());
    let mut update = Update::new(TABLE);
    update.put("status", "open", "");
    update.put("metadata", json::dumps(&Value::Object(diary.metadata.0.clone())), "::text::json");
    if let Some(at) = update.run(&diary.id.0, change.db()).await? {
        diary.updated_at = at;
    }
    diary.status = "open".into();
    let data = json!({"diary_id": diary.id, "project_id": diary.project_id, "unlocked_by": user.id, "reason": reason});
    let events = told("daily_diary.unlocked", &diary, data);
    let reply = Reply::json(&diary)?;
    Ok(change.done(reply, NO_HISTORY, events))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_history_that_is_none() {
        assert!(history(None).unwrap().is_empty() && history(Some(&Value::Null)).unwrap().is_empty());
        assert_eq!(history(Some(&json!([1]))).unwrap(), [json!(1)]);
        assert!(history(Some(&json!({"a": 1}))).is_err() && history(Some(&json!("a"))).is_err());
    }
}
