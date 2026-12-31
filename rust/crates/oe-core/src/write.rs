//! The one way to change the database.
//!
//! A write handler gets a [`Change`], which only [`run`] can make, and has to give it back as a
//! [`Written`], which only [`Change::done`] can make and which states the history rows and the
//! events. The handler cannot commit, so a change without them does not exist. Every other
//! connection a handler can reach is read-only in PostgreSQL.

use std::{future::Future, pin::Pin, sync::Arc};

use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{Encode, PgConnection, PgPool, Postgres, QueryBuilder, Transaction, Type};

use crate::{Body, Ctx, Principal, Refusal, Reply, Stop};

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
    origin: Origin,
}

/// One call of `audit_log` in Python (`app/core/audit.py`).
#[derive(Debug, Clone, Default)]
pub struct Audit {
    pub action: &'static str,
    pub entity_type: &'static str,
    pub entity_id: Option<String>,
    pub user_id: Option<String>,
    /// Only what the caller passes to `audit_log`. The history row falls back to the request's.
    pub ip_address: Option<String>,
    pub details: Map<String, Value>,
}

impl Change {
    /// Write one audit entry here and now, as `audit_log` does: its row in `oe_core_audit_log`,
    /// then the copy in `oe_activity_log`. Call it where Python does, after the rows written before
    /// that call. The details have to be written by Python as they are here.
    pub async fn audit(&mut self, entry: &Audit) -> Result<(), Stop> {
        let details = Value::Object(entry.details.clone());
        if !crate::stored::alike(&details) {
            return Err(Stop::Forward("a number Python writes another way"));
        }
        let details = crate::json::dumps(&details);
        sqlx::query(
            "INSERT INTO oe_core_audit_log \
             (id, created_at, updated_at, action, entity_type, entity_id, user_id, ip_address, details) \
             SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::json FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(entry.action)
        .bind(entry.entity_type)
        .bind(&entry.entity_id)
        .bind(&entry.user_id)
        .bind(&entry.ip_address)
        .bind(&details)
        .execute(&mut *self.tx)
        .await?;
        // The copy has the request's address and agent, and no states, reason or parent.
        sqlx::query(
            "INSERT INTO oe_activity_log (id, created_at, updated_at, actor_id, entity_type, entity_id, action, \
             metadata, ip_address, user_agent, request_id, module, before_state, after_state) \
             SELECT $1, t, t, $2, $3, $4, $5, $6::text::json, $7, $8, $9, 'audit_legacy_shim', 'null'::json, \
             'null'::json FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(&entry.user_id)
        .bind(entry.entity_type)
        .bind(&entry.entity_id)
        .bind(entry.action)
        .bind(&details)
        .bind(entry.ip_address.as_ref().or(self.origin.ip_address.as_ref()))
        .bind(&self.origin.user_agent)
        .bind(&self.origin.request_id)
        .execute(&mut *self.tx)
        .await?;
        Ok(())
    }

    /// The connection of the transaction.
    pub fn db(&mut self) -> &mut PgConnection {
        &mut self.tx
    }

    /// The time of the database, as the API writes it. Goes into a column with `::text::timestamptz`.
    pub async fn now(&mut self) -> Result<String, Stop> {
        const NOW: &str = concat!("SELECT ", crate::moment!("clock_timestamp()"));
        Ok(sqlx::query_scalar(NOW).fetch_one(self.db()).await?)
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
    /// One row of a change of state: `log_activity` with `from_status` and `to_status`.
    Moved {
        row: Activity,
        from: String,
        to: String,
    },
    /// Rows that also name the record they are filed under: `parent_entity_type` and `parent_entity_id`.
    Under {
        kind: &'static str,
        id: String,
        history: Box<History>,
    },
    /// Rows that keep what the user gave as the cause: the `reason` of `log_activity`.
    Because {
        reason: String,
        history: Box<History>,
    },
    /// Rows that keep what changed: the `before_state` and `after_state` of `log_activity`.
    Between {
        before: Option<Value>,
        after: Option<Value>,
        history: Box<History>,
    },
    /// Python writes none for this change either. The text says so.
    Silent(&'static str),
}

type Rows = Vec<(Activity, Option<(String, String)>)>;

impl History {
    /// The same rows, filed under a parent record.
    #[must_use]
    pub fn under(self, kind: &'static str, id: impl Into<String>) -> Self {
        Self::Under { kind, id: id.into(), history: Box::new(self) }
    }

    /// The same rows, each with this reason.
    #[must_use]
    pub fn because(self, reason: impl Into<String>) -> Self {
        Self::Because { reason: reason.into(), history: Box::new(self) }
    }

    /// The same rows, each with the values before and after. `None` is a state Python leaves out.
    #[must_use]
    pub fn between(self, before: Option<Value>, after: Option<Value>) -> Self {
        Self::Between { before, after, history: Box::new(self) }
    }

    /// Both states as the column takes them: a missing one is the JSON value `null`.
    fn states(&self) -> (String, String) {
        let spelled = |state: &Option<Value>| state.as_ref().map_or_else(|| "null".to_owned(), crate::json::dumps);
        match self {
            Self::Between { before, after, .. } => (spelled(before), spelled(after)),
            Self::Under { history, .. } | Self::Because { history, .. } => history.states(),
            _ => ("null".to_owned(), "null".to_owned()),
        }
    }

    fn reason(&self) -> Option<&str> {
        match self {
            Self::Because { reason, .. } => Some(reason),
            Self::Under { history, .. } | Self::Between { history, .. } => history.reason(),
            _ => None,
        }
    }

    /// The parent of the rows, when they name one, and the rows.
    fn filed(self) -> (Option<(&'static str, String)>, Rows) {
        match self {
            Self::Under { kind, id, history } => (Some((kind, id)), history.rows()),
            Self::Because { history, .. } | Self::Between { history, .. } => history.filed(),
            other => (None, other.rows()),
        }
    }

    /// The rows to add, each with the states it moved between.
    fn rows(self) -> Rows {
        match self {
            Self::Rows(rows) => rows.into_iter().map(|row| (row, None)).collect(),
            Self::Moved { row, from, to } => vec![(row, Some((from, to)))],
            Self::Under { history, .. } | Self::Because { history, .. } | Self::Between { history, .. } => {
                history.rows()
            }
            Self::Silent(_) => Vec::new(),
        }
    }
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

/// A handler that has what it needs from the body.
pub type Ready =
    Box<dyn FnOnce(Ctx, Principal, Change) -> Pin<Box<dyn Future<Output = Result<Written, Stop>> + Send>> + Send>;

/// Reads the body, before anything is changed.
pub type WriteHandler = Arc<dyn Fn(&Ctx, &Body) -> Result<Ready, Stop> + Send + Sync + 'static>;

/// A setting of the transaction, gone as soon as the transaction is.
const OPEN: &str = "SELECT set_config('oe.change', 'open', true)";
const STILL_OPEN: &str = "SELECT current_setting('oe.change', true) IS NOT DISTINCT FROM 'open'";

/// Run a write: open the transaction, call the handler, add history and events, commit.
///
/// `after` runs once the change is committed, or may have been, and is told whether there are
/// events. Every `Stop::Forward` from here means that nothing was changed.
pub async fn run(
    pool: &WritePool,
    handler: Ready,
    ctx: Ctx,
    user: Principal,
    origin: Origin,
    after: impl FnOnce(bool) + Send + 'static,
) -> Result<Reply, Stop> {
    // In a task of its own: a caller that hangs up neither undoes the change, which Python would
    // carry through, nor separates the commit from what follows.
    let change = tokio::spawn(carry(pool.0.clone(), handler, ctx, user, origin, after));
    match change.await {
        Ok(outcome) => outcome,
        // Before the commit: the panic goes on to the caller, which hands the request to Python.
        Err(error) if error.is_panic() => std::panic::resume_unwind(error.into_panic()),
        Err(_) => Err(outcome_unknown()),
    }
}

async fn carry(
    pool: PgPool,
    handler: Ready,
    ctx: Ctx,
    user: Principal,
    origin: Origin,
    after: impl FnOnce(bool) + Send + 'static,
) -> Result<Reply, Stop> {
    let actor = user.id.clone();
    let mut tx = pool.begin().await?;
    sqlx::query(OPEN).execute(&mut *tx).await?;
    let written = handler(ctx, user, Change { tx, origin: origin.clone() }).await?;
    // A task inside the task, to tell a panic of the commit from one of the handler.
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
    let reason = history.reason().map(str::to_owned);
    let changed = history.states();
    let (parent, rows) = history.filed();
    let shared = Shared { parent, reason, changed };
    for (row, states) in rows {
        add_activity(&mut tx, &row, states, &shared, actor, origin).await?;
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

/// An `UPDATE` of one row that names the changed columns only. Without one there is no statement and
/// `updated_at` stays, as with a record that SQLAlchemy finds unchanged.
pub struct Update {
    sql: QueryBuilder<Postgres>,
    changed: bool,
}

impl Update {
    #[must_use]
    pub fn new(table: &'static str) -> Self {
        let mut sql = QueryBuilder::new("UPDATE ");
        sql.push(table).push(" SET ");
        Self { sql, changed: false }
    }

    /// Set a column when the value is another one. Python compares `Decimal` by value: 2.0 is 2.00.
    pub fn set<'t, T>(&mut self, column: &'static str, old: &T, new: T)
    where
        T: PartialEq + Encode<'t, Postgres> + Type<Postgres>,
    {
        if *old != new {
            self.put(column, new, "");
        }
    }

    /// Set a column in any case. `cast` follows the value: `::text::numeric`, `::text::json` or nothing.
    pub fn put<'t, T>(&mut self, column: &'static str, new: T, cast: &'static str)
    where
        T: Encode<'t, Postgres> + Type<Postgres>,
    {
        self.sql.push(column).push(" = ").push_bind(new).push(cast).push(", ");
        self.changed = true;
    }

    #[must_use]
    pub const fn changes(&self) -> bool {
        self.changed
    }

    /// Run it for the row with this id, which the handler has locked with `FOR UPDATE`. Returns the
    /// new `updated_at` as the API writes it, if there is one.
    pub async fn run(mut self, id: &str, db: &mut PgConnection) -> Result<Option<String>, Stop> {
        if !self.changed {
            return Ok(None);
        }
        self.sql.push("updated_at = clock_timestamp() WHERE id = ").push_bind(id);
        self.sql.push(concat!(" RETURNING ", crate::moment!("updated_at")));
        Ok(Some(self.sql.build_query_scalar().fetch_one(db).await?))
    }
}

/// The id of a new row.
#[must_use]
pub fn new_id() -> String {
    uuid::Uuid::new_v4().to_string()
}

/// What all history rows of one change have in common.
struct Shared {
    parent: Option<(&'static str, String)>,
    reason: Option<String>,
    changed: (String, String),
}

async fn add_activity(
    tx: &mut PgConnection,
    row: &Activity,
    states: Option<(String, String)>,
    shared: &Shared,
    actor: &str,
    origin: &Origin,
) -> Result<(), sqlx::Error> {
    let (from, to) = states.unzip();
    // Python stores a missing state as the JSON value null, not as NULL.
    sqlx::query(
        "INSERT INTO oe_activity_log (id, created_at, updated_at, actor_id, entity_type, entity_id, action, \
         metadata, ip_address, user_agent, request_id, module, from_status, to_status, parent_entity_type, parent_entity_id, reason, before_state, after_state) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::json, $7, $8, $9, $10, $11, $12, $13, NULLIF($14, ''), $15, $16::text::json, $17::text::json \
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
    .bind(from)
    .bind(to)
    .bind(shared.parent.as_ref().map(|(kind, _)| *kind))
    .bind(shared.parent.as_ref().map(|(_, id)| id.as_str()))
    .bind(shared.reason.as_deref())
    .bind(&shared.changed.0)
    .bind(&shared.changed.1)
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

#[cfg(test)]
mod tests {
    use super::{Activity, History};
    use serde_json::Map;

    fn row() -> Activity {
        Activity {
            entity_type: "kind",
            entity_id: "1".into(),
            action: "status_changed",
            module: None,
            metadata: Map::new(),
        }
    }

    #[test]
    fn only_a_move_carries_states() {
        let moved = History::Moved { row: row(), from: "open".into(), to: "cancelled".into() }.rows();
        assert_eq!(moved.len(), 1);
        assert_eq!(moved[0].1, Some(("open".into(), "cancelled".into())));
        assert!(History::Rows(vec![row()]).rows()[0].1.is_none());
        assert!(History::Silent("none").rows().is_empty());
    }

    #[test]
    fn states_are_kept_with_the_rows() {
        let noted = History::Rows(vec![row()]).between(None, Some(serde_json::json!({"a": 1}))).because("sold");
        assert_eq!(noted.states(), ("null".to_owned(), "{\"a\": 1}".to_owned()));
        assert_eq!(noted.reason(), Some("sold"));
        assert_eq!(noted.filed().1.len(), 1);
    }

    #[test]
    fn a_reason_is_kept_with_the_rows() {
        let noted = History::Rows(vec![row()]).under("project", "p").because("sold");
        assert_eq!(noted.reason(), Some("sold"));
        let (parent, rows) = noted.filed();
        assert_eq!((parent, rows.len()), (Some(("project", "p".to_string())), 1));
        assert!(History::Rows(vec![row()]).reason().is_none());
    }

    #[test]
    fn a_parent_is_kept_with_the_rows() {
        let (parent, rows) = History::Rows(vec![row()]).under("project", "p").filed();
        assert_eq!(parent, Some(("project", "p".to_string())));
        assert_eq!(rows.len(), 1);
        assert!(History::Rows(vec![row()]).filed().0.is_none());
    }
}
