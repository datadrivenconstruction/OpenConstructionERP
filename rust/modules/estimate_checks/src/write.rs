//! How a user wants the findings shown.

use oe_core::{Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written, body::one_of, new_id};
use serde_json::json;

pub struct Preference {
    mode: String,
}

impl Input for Preference {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mode = fields.get("display_mode", one_of(&["all", "issues", "badge", "off"]))?.or("badge".to_owned())?;
        Ok(Self { mode })
    }
}

pub async fn put_preference(_: Ctx, user: Principal, new: Preference, mut change: Change) -> Result<Written, Stop> {
    let old: Option<String> =
        sqlx::query_scalar("SELECT display_mode FROM oe_estchk_user_pref WHERE user_id = $1 FOR UPDATE")
            .bind(&user.id)
            .fetch_optional(change.db())
            .await?;
    match old {
        None => {
            let added = sqlx::query(
                "INSERT INTO oe_estchk_user_pref (id, created_at, updated_at, user_id, display_mode) \
                 SELECT $1, now, now, $2, $3 FROM clock_timestamp() now ON CONFLICT DO NOTHING",
            )
            .bind(new_id())
            .bind(&user.id)
            .bind(&new.mode)
            .execute(change.db())
            .await?;
            if added.rows_affected() == 0 {
                return Err(Stop::Forward("written by another request"));
            }
        }
        Some(old) if old != new.mode => {
            sqlx::query(
                "UPDATE oe_estchk_user_pref SET display_mode = $2, updated_at = clock_timestamp() \
                 WHERE user_id = $1",
            )
            .bind(&user.id)
            .bind(&new.mode)
            .execute(change.db())
            .await?;
        }
        Some(_) => {}
    }
    let reply = Reply::json(&json!({ "display_mode": new.mode }))?;
    Ok(change.done(reply, History::Silent("Python keeps none"), Events::Silent("and publishes no event")))
}
