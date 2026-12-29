//! Notifications: the unread counter of the bell.

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, State};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    Module::new("notifications").get(
        "unread_count",
        "/api/v1/notifications/unread-count/",
        Access::SignedIn,
        State::On,
        unread_count,
    )
}

#[derive(Serialize)]
struct UnreadCount {
    count: i64,
}

async fn unread_count(ctx: Ctx, user: Principal) -> Outcome {
    let count = sqlx::query_scalar(
        "SELECT count(*) FROM oe_notifications_notification WHERE user_id = $1 AND is_read IS FALSE",
    )
    .bind(&user.id)
    .fetch_one(&ctx.pool)
    .await?;
    Reply::json(&UnreadCount { count })
}
