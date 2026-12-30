//! The forecast of the final cost of a project, and opening its latest month again.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::{amount, text},
    new_id,
    num::Num,
};
use serde_json::json;

const SILENT: (History, Events) = (History::Silent("Python keeps none"), Events::Silent("and publishes no event"));

pub struct Forecast {
    cost: Option<Num>,
    note: Option<String>,
}

impl Input for Forecast {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let cost = fields.get("estimated_cost", amount)?.optional();
        if let Some(cost) = cost
            && (cost.is_negative() || cost.places() > 4 || !cost.compare(Num::new(100_000_000_000_000, 0))?.is_lt())
        {
            return Err(Stop::Forward("a cost Python refuses or rounds"));
        }
        Ok(Self { cost, note: fields.get("note", text(0, 2000))?.optional() })
    }
}

pub async fn set_forecast(ctx: Ctx, user: Principal, new: Forecast, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let Some(cost) = new.cost else {
        sqlx::query("DELETE FROM oe_wip_report_forecast WHERE project_id = $1")
            .bind(project)
            .execute(change.db())
            .await?;
        let reply = Reply::json(&json!({ "estimated_cost": null, "note": null }))?;
        return Ok(change.done(reply, SILENT.0, SILENT.1));
    };
    let cost = cost.to_string();
    // A row that already says the same is left as it is, as Python leaves it.
    sqlx::query(
        "INSERT INTO oe_wip_report_forecast AS f \
         (id, created_at, updated_at, project_id, estimated_cost, note, updated_by) \
         SELECT $1, now, now, $2, $3::text::numeric, $4, $5 FROM clock_timestamp() now \
         ON CONFLICT (project_id) DO UPDATE SET estimated_cost = excluded.estimated_cost, note = excluded.note, \
          updated_by = excluded.updated_by, updated_at = excluded.updated_at \
         WHERE (f.estimated_cost, f.note, f.updated_by) IS DISTINCT FROM \
          (excluded.estimated_cost, excluded.note, excluded.updated_by)",
    )
    .bind(new_id())
    .bind(project)
    .bind(&cost)
    .bind(&new.note)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&json!({ "estimated_cost": cost, "note": new.note }))?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn reopen_period(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let latest: Option<(String, String)> = sqlx::query_as(
        "SELECT id, period FROM oe_wip_report_period WHERE project_id = $1 AND period < '9999-12' \
         ORDER BY period DESC LIMIT 1 FOR UPDATE",
    )
    .bind(ctx.project()?)
    .fetch_optional(change.db())
    .await?;
    let period = ctx.word("period")?;
    let (id, _) = latest.filter(|(_, latest)| latest == period).ok_or(Stop::Forward("not the latest month"))?;
    sqlx::query("DELETE FROM oe_wip_report_period WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::empty(), SILENT.0, SILENT.1))
}
