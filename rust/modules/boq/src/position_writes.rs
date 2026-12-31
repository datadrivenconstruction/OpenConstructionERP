//! One line is removed. A line with sub-lines, a linked occurrence, a bill that holds a group of
//! one, and a line that a budget or an activity follows are left to Python, which changes them too.

use oe_core::{Change, Ctx, Events, History, Principal, Reply, Stop, Written, new_id};
use serde_json::json;

use crate::{access, bill_writes::event, guard};

/// Whether removing the line also changes other rows, which Python does.
const TIED: &str = "SELECT x.link_group_id IS NOT NULL \
     OR EXISTS (SELECT 1 FROM oe_boq_position c WHERE c.parent_id = x.id) \
     OR EXISTS (SELECT 1 FROM oe_boq_position g WHERE g.boq_id = x.boq_id AND g.link_role = 'peer' \
                 GROUP BY g.link_group_id HAVING count(*) = 1) \
     OR EXISTS (SELECT 1 FROM oe_costmodel_budget_line l WHERE l.boq_position_id = x.id) \
     OR EXISTS (SELECT 1 FROM oe_schedule_activity a JOIN oe_schedule_schedule s ON s.id = a.schedule_id \
                 WHERE s.project_id = $2 AND strpos(a.boq_position_ids::text, x.id) > 0) \
     FROM oe_boq_position x WHERE x.id = $1";

pub(crate) async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let cascade = match ctx.query("cascade") {
        None | Some("false") => "False",
        Some("true") => "True",
        Some(_) => return Err(Stop::Forward("a flag Python reads")),
    };
    let (position, project) = access::position(&ctx, &user).await?;
    let bill: Option<String> = sqlx::query_scalar("SELECT boq_id::text FROM oe_boq_position WHERE id = $1 FOR UPDATE")
        .bind(position)
        .fetch_optional(change.db())
        .await?;
    let bill = bill.ok_or(Stop::Forward("the line is gone"))?;
    guard::writable(&mut change, &bill).await?;
    let tied: bool = sqlx::query_scalar(TIED).bind(position).bind(&project).fetch_one(change.db()).await?;
    if tied {
        return Err(Stop::Forward("other rows that follow the line"));
    }
    // The router records this in no project and in no bill.
    sqlx::query(
        "INSERT INTO oe_boq_activity_log (id, created_at, updated_at, user_id, action, target_type, target_id, \
         description, changes, metadata) \
         SELECT $1, t, t, $2, 'position_deleted', 'position', $3, $4, '{}'::json, '{}'::json \
         FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(&user.id)
    .bind(position)
    .bind(format!("Deleted position {position} (cascade={cascade})"))
    .execute(change.db())
    .await?;
    sqlx::query("DELETE FROM oe_boq_position WHERE id = $1").bind(position).execute(change.db()).await?;
    let gone = event("boq.position.deleted", &bill, json!({"position_id": position, "boq_id": bill}));
    let history = History::Silent("Python writes no row of the platform history for this change");
    Ok(change.done(Reply::nothing(), history, Events::Send(vec![gone])))
}
