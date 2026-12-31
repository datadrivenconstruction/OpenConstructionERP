//! A report that is still open is removed, one whose correction is verified is closed.

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Entry, Event, Events, History, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    projects, text::py_strip,
};
use serde_json::{Map, json};

use crate::{ONE, Report, Row};

/// Python keeps no history of this and publishes no event.
pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("ncr_id")?;
    let (project, status): (String, String) =
        sqlx::query_as("SELECT project_id, status FROM oe_ncr_ncr WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?
            .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "NCR not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status == "closed" || status == "void" {
        let remedy = if status == "closed" { "" } else { " Voiding already takes it out of the open register." };
        let detail = format!("Cannot delete a {status} NCR: it is kept as the quality record.{remedy}");
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    sqlx::query("DELETE FROM oe_ncr_ncr WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("Python writes none for this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("and publishes no event")))
}

fn refused(detail: impl Into<String>) -> Stop {
    let detail: String = detail.into();
    Refusal::new(StatusCode::BAD_REQUEST, detail).into()
}

/// Whether a text says nothing, as the rules of the module see it.
fn blank(text: Option<&str>) -> bool {
    text.is_none_or(|text| py_strip(text).is_empty())
}

pub async fn close(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("ncr_id")?;
    let (project, status): (String, String) =
        sqlx::query_as("SELECT project_id, status FROM oe_ncr_ncr WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?
            .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "NCR not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    match status.as_str() {
        "verification" => {}
        "closed" => return Err(refused("NCR is already closed")),
        "void" => return Err(refused("Cannot close a voided NCR")),
        _ => {
            return Err(refused(format!(
                "Cannot close an NCR from status '{status}'. \
                 An NCR must be in 'verification' status before it can be closed."
            )));
        }
    }
    let row: Row = sqlx::query_as(ONE).bind(id).fetch_one(change.db()).await?;
    if row.corrective_action.as_deref().is_none_or(str::is_empty) {
        return Err(refused("Cannot close an NCR without a corrective action"));
    }
    let costs = row.cost_impact.as_deref().is_some_and(|cost| !cost.is_empty());
    if blank(row.root_cause.as_deref())
        || blank(row.corrective_action.as_deref())
        || (costs && blank(Some(&row.description)))
    {
        return Err(Stop::Forward("a rule of the module refuses this, and Python words it"));
    }
    let now = change.now().await?;
    let mut update = Update::new("oe_ncr_ncr");
    update.put("status", "closed", "");
    update.put("verified_by", user.id.clone(), "");
    update.put("verified_at", now, "::text::timestamptz");
    update.run(id, change.db()).await?;
    let row: Row = sqlx::query_as(ONE).bind(id).fetch_one(change.db()).await?;

    let mut metadata = Map::new();
    metadata.insert("ncr_number".into(), row.ncr_number.clone().into());
    let moved =
        Activity { entity_type: "ncr", entity_id: id.to_owned(), action: "status_changed", module: None, metadata };
    let history = History::Full(Box::new(Entry {
        from: Some(status),
        to: Some("closed".into()),
        reason: Some("NCR closed via close_ncr()".to_owned()),
        ..Entry::of(moved)
    }));
    let events = if costs {
        Events::Send(vec![Event {
            name: "ncr.closed_with_cost_impact",
            source_module: "ncr",
            object: format!("ncr:{id}"),
            data: json!({
                "ncr_id": id,
                "project_id": row.project_id,
                "ncr_number": row.ncr_number,
                "title": row.title,
                "cost_impact": row.cost_impact,
                "schedule_impact_days": row.schedule_impact_days,
            }),
        }])
    } else {
        Events::Silent("a report without a cost concerns nobody else")
    };
    // Whoever closes a report verifies it, so no rule has a warning left.
    let reply = Reply::json(&Report::new(row)?)?;
    Ok(change.done(reply, history, events))
}
