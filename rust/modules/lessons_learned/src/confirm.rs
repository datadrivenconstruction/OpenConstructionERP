//! A lesson is confirmed, and from then on other projects see it.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, History, Principal, Refusal, Reply, Rule, Stop, Update, Written, projects, stored::failed,
};
use serde_json::json;

use super::{RULES, Row, findings, known, lessons, shown};

pub async fn confirm(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("lesson_id")?;
    let row: Option<Row> =
        sqlx::query_as(lessons!("l.id = $1 FOR UPDATE")).bind(id).fetch_optional(change.db()).await.map_err(failed)?;
    let mut row = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Lesson not found"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    ctx.state.runs_as_shipped(RULES)?;
    known(&row)?;
    let history = History::Silent("Python writes none for this");
    let events = Events::Silent("and publishes no event");
    if row.status == "confirmed" {
        return Ok(change.done(Reply::json(&shown(row))?, history, events));
    }
    row.status = "confirmed".into();
    let errors: Vec<_> =
        findings(&row).iter().filter(|found| found.severity == "error").map(|found| found.rule_id).collect();
    if !errors.is_empty() {
        let detail = json!({"code": "lesson_incomplete", "rules": errors});
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    }
    let now = change.now().await?;
    let mut update = Update::new("oe_lessons_learned_lesson");
    update.put("status", "confirmed", "");
    update.put("confirmed_by", user.id.as_str(), "");
    update.put("confirmed_at", now.as_str(), "::text::timestamptz");
    update.run(id, change.db()).await?;
    row.confirmed_by = Some(user.id.clone());
    row.confirmed_at = Some(now);
    Ok(change.done(Reply::json(&shown(row))?, history, events))
}
