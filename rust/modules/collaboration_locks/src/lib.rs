//! Soft locks on what somebody is editing. The locks themselves and the sockets stay with Python.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    Module::new("collaboration_locks").get(
        "list_my_locks",
        "/api/v1/collaboration-locks/my/",
        Access::SignedIn,
        State::On,
        mine,
    )
}

#[derive(Serialize, sqlx::FromRow)]
struct Lock {
    id: Id,
    entity_type: String,
    entity_id: Id,
    user_id: Id,
    #[sqlx(skip)]
    user_name: String,
    locked_at: String,
    heartbeat_at: String,
    expires_at: String,
    remaining_seconds: i64,
}

const MINE: &str = concat!(
    "SELECT t.id, t.entity_type, t.entity_id, t.user_id, ",
    oe_core::moment!("t.locked_at"),
    " AS locked_at, ",
    oe_core::moment!("t.heartbeat_at"),
    " AS heartbeat_at, ",
    oe_core::moment!("t.expires_at"),
    " AS expires_at, floor(extract(epoch FROM t.expires_at - now()))::int8 AS remaining_seconds \
     FROM oe_collab_lock t WHERE t.user_id = $1 AND t.expires_at > now()"
);

/// The full name of a user, else the address, else the id.
async fn name(ctx: &Ctx, user: &Principal) -> Result<String, oe_core::Stop> {
    let known: Option<(Option<String>, Option<String>)> =
        sqlx::query_as("SELECT full_name, email FROM oe_users_user WHERE id = $1")
            .bind(&user.id)
            .fetch_optional(&ctx.pool)
            .await?;
    let (full, email) = known.unwrap_or_default();
    let full = full.as_deref().map(py_strip).filter(|name| !name.is_empty()).map(str::to_owned);
    Ok(full.or(email.filter(|email| !email.is_empty())).unwrap_or_else(|| user.id.clone()))
}

async fn mine(ctx: Ctx, user: Principal) -> Outcome {
    let mut locks: Vec<Lock> = sqlx::query_as(MINE).bind(&user.id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let name = name(&ctx, &user).await?;
    for lock in &mut locks {
        lock.user_name.clone_from(&name);
    }
    Reply::json(&locks)
}
