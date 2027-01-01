//! Soft locks on what somebody is editing. The sockets stay with Python, which tells them of
//! every change through the event.

mod held;

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, History, Module, Outcome, Principal, Refusal, Reply, State, Stop, Written,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::json;

#[must_use]
pub fn module() -> Module {
    Module::new("collaboration_locks")
        .get("list_my_locks", "/api/v1/collaboration-locks/my/", Access::SignedIn, State::On, mine)
        .get("get_entity_lock", "/api/v1/collaboration-locks/entity/", Access::SignedIn, State::On, held::of_entity)
        .write_body(
            "acquire_lock",
            Method::POST,
            "/api/v1/collaboration-locks/",
            Access::NoProject { permission: None, reason: "the handler checks the project of the entity" },
            State::On,
            held::acquire,
        )
        .write_body(
            "heartbeat_lock",
            Method::POST,
            "/api/v1/collaboration-locks/{lock_id}/heartbeat/",
            Access::NoProject { permission: None, reason: "the handler checks the project of the entity" },
            State::On,
            held::heartbeat,
        )
        .write(
            "release_lock",
            Method::DELETE,
            "/api/v1/collaboration-locks/{lock_id}/",
            Access::NoProject { permission: None, reason: "a lock is released by its holder alone" },
            State::On,
            release,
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

/// For a `WHERE` on `t`.
const LOCK: &str = concat!(
    "SELECT t.id, t.entity_type, t.entity_id, t.user_id, ",
    oe_core::moment!("t.locked_at"),
    " AS locked_at, ",
    oe_core::moment!("t.heartbeat_at"),
    " AS heartbeat_at, ",
    oe_core::moment!("t.expires_at"),
    " AS expires_at, floor(extract(epoch FROM t.expires_at - now()))::int8 AS remaining_seconds \
     FROM oe_collab_lock t"
);

/// The full name of a user, else the address, else the id.
async fn name_of(ctx: &Ctx, user: &str) -> Result<String, Stop> {
    let known: Option<(Option<String>, Option<String>)> =
        sqlx::query_as("SELECT full_name, email FROM oe_users_user WHERE id = $1")
            .bind(user)
            .fetch_optional(&ctx.pool)
            .await?;
    let (full, email) = known.unwrap_or_default();
    let full = full.as_deref().map(py_strip).filter(|name| !name.is_empty()).map(str::to_owned);
    Ok(full.or(email.filter(|email| !email.is_empty())).unwrap_or_else(|| user.to_owned()))
}

async fn mine(ctx: Ctx, user: Principal) -> Outcome {
    let sql = format!("{LOCK} WHERE t.user_id = $1 AND t.expires_at > now()");
    let mut locks: Vec<Lock> =
        sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(&user.id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let name = name_of(&ctx, &user.id).await?;
    for lock in &mut locks {
        lock.user_name.clone_from(&name);
    }
    Reply::json(&locks)
}

/// Releasing a lock that is gone is no error.
async fn release(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("lock_id")?;
    let lock: Option<(String, String, String)> = sqlx::query_as(
        "SELECT entity_type, entity_id::text, user_id::text FROM oe_collab_lock WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let history = History::Silent("locks keep no history");
    let Some((kind, entity, holder)) = lock else {
        return Ok(change.done(Reply::empty(), history, Events::Silent("nothing was released")));
    };
    if holder != user.id {
        return Err(Refusal::new(StatusCode::FORBIDDEN, "Only the holder may release a lock").into());
    }
    sqlx::query("DELETE FROM oe_collab_lock WHERE id = $1").bind(id).execute(change.db()).await?;
    let data = json!({
        "lock_id": id, "entity_type": kind, "entity_id": entity, "user_id": holder,
        "user_name": name_of(&ctx, &user.id).await?,
    });
    let released = Event {
        name: "collab.lock.released",
        source_module: "collaboration_locks",
        object: format!("collab_lock:{id}"),
        data,
    };
    Ok(change.done(Reply::empty(), history, Events::Send(vec![released])))
}
