//! Removals and the proposal of an adjustment. Python notes every change in the audit log, which it also
//! mirrors into the history.

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Events, History, Principal, Refusal, Reply, Rule, Stop, Written, new_id, projects,
};
use serde_json::{Map, Value};

use crate::{Adjustment, ONE_ADJUSTMENT, locale, survey_out};

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("survey_id")?.to_owned();
    let (project, status): (String, String) =
        sqlx::query_as("SELECT project_id, status FROM oe_stockpile_survey WHERE id = $1 FOR UPDATE")
            .bind(&id)
            .fetch_optional(change.db())
            .await?
            .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Survey not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status == "booked" {
        let detail = "This survey is booked in the inventory and cannot change";
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let details = Map::from_iter([("project_id".to_owned(), Value::String(project))]);
    let entry = audit(&mut change, &user, ("delete", "stockpile_survey"), id.clone(), details).await?;
    sqlx::query("DELETE FROM oe_stockpile_survey WHERE id = $1").bind(&id).execute(change.db()).await?;
    Ok(change.done(Reply::empty(), History::Rows(vec![entry]), Events::Silent("and publishes no event")))
}

/// `audit_log` of Python: a row of the audit log and its copy in the history.
pub async fn audit(
    change: &mut Change,
    user: &Principal,
    (action, entity_type): (&'static str, &'static str),
    id: String,
    details: Map<String, Value>,
) -> Result<Activity, Stop> {
    sqlx::query(
        "INSERT INTO oe_core_audit_log (id, created_at, updated_at, action, entity_type, entity_id, user_id, details) \
         SELECT $1, now, now, $2, $3, $4, $5, $6::text::json FROM clock_timestamp() now",
    )
    .bind(new_id())
    .bind(action)
    .bind(entity_type)
    .bind(&id)
    .bind(&user.id)
    .bind(oe_core::json::dumps(&Value::Object(details.clone())))
    .execute(change.db())
    .await?;
    Ok(Activity { entity_type, entity_id: id, action, module: Some("audit_legacy_shim"), metadata: details })
}

fn done(change: Change, reply: Reply, entry: Activity) -> Written {
    change.done(reply, History::Rows(vec![entry]), Events::Silent("stockpiles publishes no event for these"))
}

pub async fn delete_stockpile(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("stockpile_id")?.to_owned();
    let (project, code): (String, String) =
        sqlx::query_as("SELECT project_id, code FROM oe_stockpile WHERE id = $1 FOR UPDATE")
            .bind(&id)
            .fetch_optional(change.db())
            .await?
            .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Stockpile not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let booked: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_stockpile_survey WHERE stockpile_id = $1 AND status = 'booked')",
    )
    .bind(&id)
    .fetch_one(change.db())
    .await?;
    if booked {
        let detail = "A survey of this stockpile is booked in the inventory";
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let details =
        Map::from_iter([("code".to_owned(), Value::String(code)), ("project_id".to_owned(), Value::String(project))]);
    let entry = audit(&mut change, &user, ("delete", "stockpile"), id.clone(), details).await?;
    sqlx::query("DELETE FROM oe_stockpile WHERE id = $1").bind(&id).execute(change.db()).await?;
    Ok(done(change, Reply::empty(), entry))
}

async fn answer(change: &mut Change, row: &str) -> Result<Reply, Stop> {
    let adjustment: Adjustment = sqlx::query_as(ONE_ADJUSTMENT).bind(row).fetch_one(change.db()).await?;
    Ok(Reply::json(&adjustment)?.created())
}

pub async fn propose(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    locale(&ctx)?;
    let id = ctx.id("survey_id")?.to_owned();
    let found: Option<(String, String, String, Option<String>, Option<bool>)> = sqlx::query_as(
        "SELECT project_id, stockpile_id, status, variance_t::text, variance_t = 0 \
           FROM oe_stockpile_survey WHERE id = $1 FOR UPDATE",
    )
    .bind(&id)
    .fetch_optional(change.db())
    .await?;
    let (project, pile, status, variance, nothing) =
        found.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Survey not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status == "booked" {
        let detail = "This survey is booked in the inventory and cannot change";
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let Some(variance) = variance else {
        let detail = "The stockpile has no book stock to compare with: enter it first";
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    };
    if nothing == Some(true) {
        let detail = "The survey matches the book stock: nothing to adjust";
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
    }
    let open: Option<(String, bool)> = sqlx::query_as(
        "SELECT id, delta_t = $2::text::numeric FROM oe_stockpile_adjustment \
          WHERE survey_id = $1 AND status = 'proposed' LIMIT 1 FOR UPDATE",
    )
    .bind(&id)
    .bind(&variance)
    .fetch_optional(change.db())
    .await?;
    if let Some((row, same)) = open {
        if !same {
            sqlx::query(
                "UPDATE oe_stockpile_adjustment SET delta_t = $2::text::numeric, updated_at = clock_timestamp() \
                  WHERE id = $1",
            )
            .bind(&row)
            .bind(&variance)
            .execute(change.db())
            .await?;
        }
        let reply = answer(&mut change, &row).await?;
        let history = History::Silent("a proposal that was open is not audited again");
        return Ok(change.done(reply, history, Events::Silent("stockpiles publishes no event for these")));
    }
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_stockpile_adjustment (id, created_at, updated_at, project_id, stockpile_id, survey_id, \
         delta_t, status, item_id, note, proposed_by, confirmed_by_name) \
         SELECT $1, t, t, $2, $3, $4, $5::text::numeric, 'proposed', p.site_inventory_item_id, '', $6, '' \
           FROM oe_stockpile p, clock_timestamp() t WHERE p.id = $3",
    )
    .bind(&row)
    .bind(&project)
    .bind(&pile)
    .bind(&id)
    .bind(&variance)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let details = Map::from_iter([("delta_t".to_owned(), Value::String(variance))]);
    let entry = audit(&mut change, &user, ("create", "stockpile_adjustment"), row.clone(), details).await?;
    let reply = answer(&mut change, &row).await?;
    Ok(done(change, reply, entry))
}

/// Takes a proposal back. The answer is the survey it was for.
pub async fn cancel(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let locale = locale(&ctx)?;
    let id = ctx.id("adjustment_id")?.to_owned();
    let (project, pile, survey, status): (String, String, String, String) = sqlx::query_as(
        "SELECT project_id, stockpile_id, survey_id, status FROM oe_stockpile_adjustment WHERE id = $1 FOR UPDATE",
    )
    .bind(&id)
    .fetch_optional(change.db())
    .await?
    .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Adjustment not found"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status != "proposed" {
        let detail = format!("The adjustment is already {status}");
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    sqlx::query(
        "UPDATE oe_stockpile_adjustment SET status = 'cancelled', updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&id)
    .execute(change.db())
    .await?;
    let details = Map::from_iter([("status".to_owned(), Value::String("cancelled".to_owned()))]);
    let entry = audit(&mut change, &user, "update", "stockpile_adjustment", id.clone(), details).await?;
    let adjustment: Adjustment = sqlx::query_as(ONE_ADJUSTMENT).bind(&id).fetch_one(change.db()).await?;
    let reply = Reply::json(&survey_out(&ctx, &pile, &survey, locale, adjustment).await?)?;
    Ok(done(change, reply, entry))
}
