//! An opening moves along its workflow. Who has to be told, or a check on site to be ordered, is left
//! to Python with the whole request.

use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Reply, Rule, Stop, Update, Written,
    body::{one_of, text},
    json, projects,
    stored::alike,
};
use serde_json::{Value, json};
use time::{Duration, OffsetDateTime};

use crate::{
    Opening,
    gated::{found, state, unreadable},
    rules::RULES,
};

/// The permission a status needs besides reading. `resolved` is not set by hand.
const NEEDED: [(&str, &str); 9] = [
    ("submitted", "openings.update"),
    ("draft", "openings.update"),
    ("withdrawn", "openings.update"),
    ("under_review", "openings.approve"),
    ("approved", "openings.approve"),
    ("approved_with_changes", "openings.approve"),
    ("rejected", "openings.approve"),
    ("built", "openings.verify"),
    ("verified", "openings.verify"),
];

pub struct Move {
    to: &'static str,
    permission: &'static str,
    note: Option<String>,
}

impl Input for Move {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let to = fields.get("to_status", one_of(&NEEDED.map(|(status, _)| status)))?.required()?;
        let known = NEEDED.into_iter().find(|(status, _)| *status == to);
        let (to, permission) = known.ok_or(Stop::Forward("a status Python knows"))?;
        Ok(Self { to, permission, note: fields.get("note", text(0, 5000))?.optional() })
    }
}

fn is_decision(status: &str) -> bool {
    matches!(status, "approved" | "approved_with_changes" | "rejected")
}

fn said(text: Option<&String>) -> bool {
    text.is_some_and(|text| !text.is_empty())
}

/// Whether the move has a consequence in another module: a notification or an inspection.
fn reaches_out(opening: &Opening, to: &str, owner: Option<&str>, actor: &str) -> bool {
    let told = match to {
        "submitted" if said(opening.reviewer_id.as_ref()) => opening.reviewer_id.as_deref(),
        "submitted" => owner,
        _ if is_decision(to) => opening.created_by.as_deref(),
        _ => None,
    };
    let sealed = opening.firestop_required || opening.sleeve_required || said(opening.fire_rating_required.as_ref());
    told.is_some_and(|user| !user.is_empty() && user != actor) || (to == "built" && sealed)
}

pub async fn transition_opening(ctx: Ctx, user: Principal, new: Move, mut change: Change) -> Result<Written, Stop> {
    if !ctx.holds(&user, new.permission)? {
        return Err(Stop::Forward("a permission the user lacks"));
    }
    let id = ctx.id("opening_id")?;
    let row: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_openings_request WHERE id = $1 FOR UPDATE")
        .bind(id)
        .fetch_optional(change.db())
        .await?;
    let project = row.ok_or(Stop::Forward("no such opening"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let opening = found(id, &mut change).await?;
    let to = new.to;
    if !opening.allowed_transitions.contains(&to) {
        return Err(Stop::Forward("a move the workflow does not know"));
    }
    let owner: Option<String> = sqlx::query_scalar("SELECT owner_id FROM oe_projects_project WHERE id = $1")
        .bind(&project)
        .fetch_optional(change.db())
        .await?
        .flatten();
    if reaches_out(&opening, to, owner.as_deref(), &user.id) {
        return Err(Stop::Forward("a move that other modules hear of"));
    }

    let Value::Object(old) = serde_json::to_value(&opening).map_err(unreadable)? else {
        return Err(Stop::Forward("an opening that is no record"));
    };
    let today = OffsetDateTime::now_utc().date();
    let mut subject = state(&old, &[], today)?;
    to.clone_into(&mut subject.status);
    let decision = new.note.clone().filter(|note| !note.is_empty()).or_else(|| opening.decision_note.clone());
    if is_decision(to) {
        subject.decision_note.clone_from(&decision);
    }
    let operation = format!("transition:{to}");
    let warnings = RULES.gate_quality(&ctx, (&operation, "opening request"), &subject, None)?;

    let now = change.now().await?.replace('Z', "+00:00");
    let at = |now: &str| Some(now.to_owned());
    let mut update = Update::new("oe_openings_request");
    let mut revision = opening.revision;
    match to {
        "submitted" => {
            update.put("submitted_at", at(&now), "::text::timestamptz");
            if opening.due_date.is_none() {
                // Python looks the settings up in between, which writes the first half.
                std::mem::replace(&mut update, Update::new("oe_openings_request")).run(id, change.db()).await?;
                let days: Option<i32> =
                    sqlx::query_scalar("SELECT review_days FROM oe_openings_settings WHERE project_id = $1")
                        .bind(&project)
                        .fetch_optional(change.db())
                        .await?;
                let due = today.checked_add(Duration::days(days.unwrap_or(10).into()));
                update.put("due_date", due.ok_or(Stop::Forward("a day after the last one"))?, "");
            }
        }
        "draft" => {
            revision = revision.checked_add(1).ok_or(Stop::Forward("too many revisions"))?;
            update.put("revision", revision, "");
            update.put("decided_at", None::<String>, "::text::timestamptz");
        }
        "built" => update.put("built_at", at(&now), "::text::timestamptz"),
        "verified" => {
            update.put("verified_at", at(&now), "::text::timestamptz");
            update.put("verified_by", user.id.clone(), "");
        }
        _ if is_decision(to) => {
            update.put("decided_at", at(&now), "::text::timestamptz");
            update.put("decided_by", user.id.clone(), "");
            update.put("decision_note", decision, "");
        }
        _ => {}
    }
    update.put("status", to, "");
    let mut history = old["history"].as_array().cloned().unwrap_or_default();
    history.push(json!({
        "rev": revision,
        "ts": now,
        "actor": user.id,
        "action": "status",
        "from_status": opening.status,
        "to_status": to,
        "changes": {},
        "note": new.note,
    }));
    let history = Value::Array(history);
    if !alike(&history) {
        return Err(Stop::Forward("a history Python writes in another form"));
    }
    update.put("history", json::dumps(&history), "::text::json");
    update.run(id, change.db()).await?;

    let event = Event {
        name: "openings.request.status_changed",
        source_module: "openings",
        object: format!("opening_request:{id}"),
        data: json!({
            "project_id": project,
            "opening_id": id,
            "number": opening.number,
            "from_status": opening.status,
            "to_status": to,
            "actor": user.id,
            "reviewer_id": opening.reviewer_id,
            "created_by": opening.created_by,
        }),
    };
    let mut moved = found(id, &mut change).await?;
    moved.validation_warnings =
        warnings.iter().map(serde_json::to_value).collect::<Result<_, _>>().map_err(unreadable)?;
    let reply = Reply::json(&moved)?.ordered_as(&history)?;
    Ok(change.done(reply, History::Silent("the request keeps its own"), Events::Send(vec![event])))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_move_needs_a_permission() {
        for status in ["draft", "submitted", "under_review", "approved", "rejected", "built", "verified"] {
            for to in crate::transitions(status) {
                assert!(NEEDED.iter().any(|(known, _)| known == to), "{to}");
            }
        }
        assert!(is_decision("approved_with_changes") && !is_decision("built"));
    }
}
