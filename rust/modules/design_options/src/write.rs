//! Sets and options that are created, compared against and removed. Python keeps no history of these
//! changes and publishes no event.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{id, stripped},
    new_id, projects,
    stored::{Id, failed},
};
use serde_json::Value;

use crate::{DesignOption, OPTION, SET, Set, fill};

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python logs no activity for design options");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

fn missing(text: &'static str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, text).into()
}

/// The set in the path and its project, locked until the change is done, if the user may open it.
async fn locked_set(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, String), Stop> {
    let set = ctx.id("set_id")?.to_owned();
    let project: Option<Id> =
        sqlx::query_scalar("SELECT project_id FROM oe_design_options_set WHERE id = $1 FOR UPDATE")
            .bind(&set)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let project = project.ok_or_else(|| missing("Design-option set not found"))?.0;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok((set, project))
}

/// A currency that Python writes in capitals. Beyond ASCII these may take more room.
fn currency(value: &Value) -> Option<String> {
    stripped(0, 10)(value).filter(|text| text.is_ascii()).map(|text| text.to_ascii_uppercase())
}

pub(crate) struct NewSet {
    project: String,
    name: String,
    currency: String,
}

impl Input for NewSet {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            currency: fields.get("comparison_currency", currency)?.or(String::new())?,
        })
    }
}

pub(crate) async fn create_set(_: Ctx, user: Principal, new: NewSet, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_design_options_set (id, created_at, updated_at, project_id, name, status, \
         baseline_option_id, comparison_currency, decision_criteria, metadata, created_by) \
         SELECT $1, t, t, $2, $3, 'draft', NULL, $4, '{}'::json, '{}'::json, $5 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.name)
    .bind(&new.currency)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let row: Set = sqlx::query_as(SET).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

pub(crate) struct NewOption {
    name: String,
}

impl Input for NewOption {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { name: fields.get("name", stripped(1, 255))?.required()? })
    }
}

/// The new option comes last in its set.
pub(crate) async fn create_option(
    ctx: Ctx,
    user: Principal,
    new: NewOption,
    mut change: Change,
) -> Result<Written, Stop> {
    let (set, project) = locked_set(&ctx, &user, &mut change).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_design_options_option (id, created_at, updated_at, set_id, project_id, name, sort_order, \
         boq_source, status, error, direct_cost, markups_total, grand_total, cost_per_m2, gfa, gfa_unit, currency, \
         duration_days, finish_date, embodied_carbon_kg, carbon_per_m2, element_count, position_count, breakdown, \
         validation_status, metadata) \
         SELECT $1, t, t, $2, $3, $4, \
         (SELECT COALESCE(max(sort_order) + 1, 0) FROM oe_design_options_option WHERE set_id = $2), \
         '', 'draft', '', '0', '0', '0', '0', '0', 'm2', '', '0', '', '0', '0', 0, 0, '[]'::json, 'pending', \
         '{}'::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&set)
    .bind(&project)
    .bind(&new.name)
    .execute(change.db())
    .await?;
    let row: DesignOption = sqlx::query_as(OPTION).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

pub(crate) struct Baseline {
    option: String,
}

impl Input for Baseline {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { option: fields.get("option_id", id)?.required()? })
    }
}

/// Python writes the baseline even when it is the same.
pub(crate) async fn set_baseline(
    ctx: Ctx,
    user: Principal,
    sent: Baseline,
    mut change: Change,
) -> Result<Written, Stop> {
    let (set, _) = locked_set(&ctx, &user, &mut change).await?;
    let here: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_design_options_option WHERE id = $1 AND set_id = $2)")
            .bind(&sent.option)
            .bind(&set)
            .fetch_one(change.db())
            .await?;
    if !here {
        return Err(missing("Option not found in this set"));
    }
    let mut update = Update::new("oe_design_options_set");
    update.put("baseline_option_id", sent.option, "");
    update.run(&set, change.db()).await?;
    let row: Set = sqlx::query_as(SET).bind(&set).fetch_one(change.db()).await.map_err(failed)?;
    let mut rows = [row];
    fill(&ctx, &mut rows).await?;
    let reply = Reply::json(&rows[0])?;
    Ok(done(change, reply))
}

/// The options of the set go with it, by their foreign key.
pub(crate) async fn delete_set(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (set, _) = locked_set(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_design_options_set WHERE id = $1").bind(set).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

/// A set compared against this option has no baseline afterwards.
pub(crate) async fn delete_option(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let option = ctx.id("option_id")?;
    let found: Option<(Id, Id)> =
        sqlx::query_as("SELECT project_id, set_id FROM oe_design_options_option WHERE id = $1 FOR UPDATE")
            .bind(option)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let (project, set) = found.ok_or_else(|| missing("Design option not found"))?;
    projects::check(&ctx.pool, &project.0, &user, Rule::Shared).await?;
    sqlx::query("DELETE FROM oe_design_options_option WHERE id = $1").bind(option).execute(change.db()).await?;
    sqlx::query(
        "UPDATE oe_design_options_set SET baseline_option_id = NULL, updated_at = clock_timestamp() \
         WHERE id = $1 AND baseline_option_id = $2",
    )
    .bind(&set.0)
    .bind(option)
    .execute(change.db())
    .await?;
    Ok(done(change, Reply::nothing()))
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn a_currency_is_written_in_capitals() {
        assert_eq!(currency(&json!(" chf ")).as_deref(), Some("CHF"));
        assert!(currency(&json!("franken ß")).is_none() && currency(&json!("eleven char")).is_none());
    }
}
