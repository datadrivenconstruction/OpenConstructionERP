//! The one way to change the database.
//!
//! A write handler gets a [`Change`], which only [`run`] can make, and has to give it back as a
//! [`Written`], which only [`Change::done`] can make and which states the history rows and the
//! events. The handler cannot commit, so a change without them does not exist. Every other
//! connection a handler can reach is read-only in PostgreSQL.

use std::{future::Future, pin::Pin, sync::Arc};

use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{PgConnection, PgPool, Postgres, Transaction};

use crate::{Ctx, Principal, Refusal, Reply, Stop};

/// The connections a change may use. Nobody but this module can take one.
#[derive(Clone)]
pub struct WritePool(PgPool);

impl WritePool {
    pub(crate) const fn new(pool: PgPool) -> Self {
        Self(pool)
    }
}

/// What the history and the subscribers learn about the request.
#[derive(Debug, Clone, Serialize)]
pub struct Origin {
    pub ip_address: Option<String>,
    pub user_agent: Option<String>,
    pub request_id: String,
    pub locale: &'static str,
}

/// An open transaction. Dropping it undoes everything.
pub struct Change {
    tx: Transaction<'static, Postgres>,
}

impl Change {
    /// The connection of the transaction.
    pub fn db(&mut self) -> &mut PgConnection {
        &mut self.tx
    }

    /// The change is complete. It is committed together with its history and its events.
    #[must_use]
    pub fn done(self, reply: Reply, history: History, events: Events) -> Written {
        Written { tx: self.tx, reply, history, events }
    }
}

/// A change that says what it leaves behind.
pub struct Written {
    tx: Transaction<'static, Postgres>,
    reply: Reply,
    history: History,
    events: Events,
}

/// One row of `oe_activity_log`, the same as a call of `log_activity` in Python.
#[derive(Debug, Clone)]
pub struct Activity {
    pub entity_type: &'static str,
    pub entity_id: String,
    pub action: &'static str,
    pub module: Option<&'static str>,
    pub metadata: Map<String, Value>,
}

/// What a change adds to the history.
pub enum History {
    Rows(Vec<Activity>),
    /// Python writes none for this change either. The text says so.
    Silent(&'static str),
}

/// One event for the bus of the Python server.
#[derive(Debug, Clone)]
pub struct Event {
    pub name: &'static str,
    pub source_module: &'static str,
    /// `<kind>:<id>` of what it is about. Events of one object are delivered in order.
    pub object: String,
    /// With the fields in Python's order.
    pub data: Value,
}

/// What a change tells the subscribers.
pub enum Events {
    Send(Vec<Event>),
    /// Python publishes none for this change either. The text says so.
    Silent(&'static str),
}

pub type WriteHandler = Arc<
    dyn Fn(Ctx, Principal, Change) -> Pin<Box<dyn Future<Output = Result<Written, Stop>> + Send>>
        + Send
        + Sync
        + 'static,
>;

/// A setting of the transaction, gone as soon as the transaction is.
const OPEN: &str = "SELECT set_config('oe.change', 'open', true)";
const STILL_OPEN: &str = "SELECT current_setting('oe.change', true) IS NOT DISTINCT FROM 'open'";

/// Run a write: open the transaction, call the handler, add history and events, commit.
///
/// `after` runs once the change is committed, or may have been, and is told whether there are
/// events. Every `Stop::Forward` from here means that nothing was changed.
pub async fn run(
    pool: &WritePool,
    handler: &WriteHandler,
    ctx: Ctx,
    user: Principal,
    origin: Origin,
    after: impl FnOnce(bool) + Send + 'static,
) -> Result<Reply, Stop> {
    let actor = user.id.clone();
    let mut tx = pool.0.begin().await?;
    sqlx::query(OPEN).execute(&mut *tx).await?;
    let written = handler(ctx, user, Change { tx }).await?;
    // In a task of its own: a caller that hangs up must not separate the commit from what follows.
    let finished = tokio::spawn(async move {
        let events = matches!(&written.events, Events::Send(list) if !list.is_empty());
        let finished = finish(written, &actor, &origin).await;
        if !matches!(finished, Err(Stop::Forward(_))) {
            after(events);
        }
        finished
    });
    finished.await.unwrap_or_else(|_| Err(outcome_unknown()))
}

/// Python must not repeat a change that may be in the database.
fn outcome_unknown() -> Stop {
    Refusal::new(http::StatusCode::INTERNAL_SERVER_ERROR, "Internal server error").into()
}

async fn finish(written: Written, actor: &str, origin: &Origin) -> Result<Reply, Stop> {
    let Written { mut tx, reply, history, events } = written;
    if !sqlx::query_scalar::<_, bool>(STILL_OPEN).fetch_one(&mut *tx).await? {
        tracing::error!("a write handler has ended its own transaction");
        return Err(outcome_unknown());
    }
    if let History::Rows(rows) = history {
        for row in rows {
            add_activity(&mut tx, &row, actor, origin).await?;
        }
    }
    if let Events::Send(events) = events {
        add_events(&mut tx, &events, origin).await?;
    }
    match tx.commit().await {
        Ok(()) => Ok(reply),
        // PostgreSQL itself refused the commit, so nothing was changed.
        Err(error @ sqlx::Error::Database(_)) => Err(error.into()),
        Err(error) => {
            tracing::error!(%error, "the connection broke during a commit");
            Err(outcome_unknown())
        }
    }
}

fn new_id() -> String {
    uuid::Uuid::new_v4().to_string()
}

async fn add_activity(tx: &mut PgConnection, row: &Activity, actor: &str, origin: &Origin) -> Result<(), sqlx::Error> {
    // Python stores a missing state as the JSON value null, not as NULL.
    sqlx::query(
        "INSERT INTO oe_activity_log (id, created_at, updated_at, actor_id, entity_type, entity_id, action, \
         metadata, ip_address, user_agent, request_id, module, before_state, after_state) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::json, $7, $8, $9, $10, 'null'::json, 'null'::json \
         FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(actor)
    .bind(row.entity_type)
    .bind(&row.entity_id)
    .bind(row.action)
    .bind(Value::Object(row.metadata.clone()).to_string())
    .bind(&origin.ip_address)
    .bind(&origin.user_agent)
    .bind(&origin.request_id)
    .bind(row.module)
    .execute(tx)
    .await?;
    Ok(())
}

async fn add_events(tx: &mut PgConnection, events: &[Event], origin: &Origin) -> Result<(), sqlx::Error> {
    // The lock makes the numbers of one object follow the order of the commits.
    let mut objects: Vec<&str> = events.iter().map(|event| event.object.as_str()).collect();
    objects.sort_unstable();
    objects.dedup();
    for object in objects {
        sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended('oe-outbox:' || $1, 0))")
            .bind(object)
            .execute(&mut *tx)
            .await?;
    }
    let context = json!(origin).to_string();
    for event in events {
        sqlx::query(
            "INSERT INTO oe_core_event_outbox \
             (id, created_at, updated_at, object_key, event_name, payload, source_module, context) \
             SELECT $1, t, t, $2, $3, $4, $5, $6 FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(&event.object)
        .bind(event.name)
        .bind(event.data.to_string())
        .bind(event.source_module)
        .bind(&context)
        .execute(&mut *tx)
        .await?;
    }
    Ok(())
}
