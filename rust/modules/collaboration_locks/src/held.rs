//! Who holds an entity, taking it and keeping it. Whoever may not open the project of the entity
//! learns nothing about its lock.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Outcome, Principal, Refusal, Reply, Rule, Stop, Written, ask,
    body, new_id, projects,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::json;

use crate::{LOCK, Lock, name_of};

/// Sorted, as the refusal lists them. Each with the query for its project.
const KINDS: &[(&str, &[&str])] = &[
    (
        "bim_element",
        &["SELECT m.project_id FROM oe_bim_model m JOIN oe_bim_element e ON e.model_id = m.id WHERE e.id = $1"],
    ),
    ("bim_model", &["SELECT project_id FROM oe_bim_model WHERE id = $1"]),
    ("boq", &["SELECT project_id FROM oe_boq_boq WHERE id = $1"]),
    ("boq_position", &[OF_POSITION]),
    ("boq_section", &[OF_POSITION]),
    ("change_order", &["SELECT project_id FROM oe_changeorders_order WHERE id = $1"]),
    ("document", &[OF_DOCUMENT, OF_DRAWING]),
    ("inspection", &["SELECT project_id FROM oe_inspections_inspection WHERE id = $1"]),
    ("meeting", &["SELECT project_id FROM oe_meetings_meeting WHERE id = $1"]),
    ("ncr", &["SELECT project_id FROM oe_ncr_ncr WHERE id = $1"]),
    ("project", &[]),
    ("punchlist_item", &["SELECT project_id FROM oe_punchlist_item WHERE id = $1"]),
    (
        "requirement",
        &["SELECT s.project_id FROM oe_requirements_set s JOIN oe_requirements_item i ON i.requirement_set_id = s.id \
           WHERE i.id = $1"],
    ),
    ("rfi", &["SELECT project_id FROM oe_rfi_rfi WHERE id = $1"]),
    ("risk", &["SELECT project_id FROM oe_risk_register WHERE id = $1"]),
    ("schedule", &["SELECT project_id FROM oe_schedule_schedule WHERE id = $1"]),
    (
        "schedule_activity",
        &["SELECT s.project_id FROM oe_schedule_schedule s JOIN oe_schedule_activity a ON a.schedule_id = s.id \
           WHERE a.id = $1"],
    ),
    ("submittal", &["SELECT project_id FROM oe_submittals_submittal WHERE id = $1"]),
    ("takeoff_document", &[OF_DRAWING, OF_DOCUMENT]),
    ("task", &["SELECT project_id FROM oe_tasks_task WHERE id = $1"]),
    ("tender_package", &["SELECT project_id FROM oe_tendering_package WHERE id = $1"]),
    ("transmittal", &["SELECT project_id FROM oe_transmittals_transmittal WHERE id = $1"]),
];
const OF_POSITION: &str =
    "SELECT b.project_id FROM oe_boq_boq b JOIN oe_boq_position p ON p.boq_id = b.id WHERE p.id = $1";
const OF_DOCUMENT: &str = "SELECT project_id FROM oe_documents_document WHERE id = $1";
const OF_DRAWING: &str = "SELECT project_id FROM oe_takeoff_document WHERE id = $1";

/// The queries for the project of this kind of entity.
fn lockable(kind: &str) -> Result<&'static [&'static str], Stop> {
    if let Some((_, queries)) = KINDS.iter().find(|(name, _)| *name == kind) {
        return Ok(queries);
    }
    let all: Vec<String> = KINDS.iter().map(|(name, _)| format!("'{name}'")).collect();
    let detail = format!("Unsupported entity_type '{kind}'. Allowed: [{}]", all.join(", "));
    Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into())
}

/// Refuse who may not open the project of the entity.
async fn reachable(ctx: &Ctx, user: &Principal, queries: &[&'static str], entity: &str) -> Result<(), Stop> {
    let mut project = queries.is_empty().then(|| entity.to_owned());
    for query in queries {
        let found: Option<Option<String>> = sqlx::query_scalar(*query).bind(entity).fetch_optional(&ctx.pool).await?;
        project = found.flatten();
        if project.is_some() {
            break;
        }
    }
    let project = project.ok_or_else(|| Stop::from(Refusal::new(StatusCode::NOT_FOUND, "Entity not found")))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await
}

/// The live lock of an entity, or `null`.
pub(crate) async fn of_entity(ctx: Ctx, user: Principal) -> Outcome {
    let kind = ask::required(ask::text(&ctx, "entity_type", 1, 64)?)?;
    let entity = ask::required(ask::id(&ctx, "entity_id")?)?;
    reachable(&ctx, &user, lockable(kind)?, entity).await?;
    let sql = format!("{LOCK} WHERE t.entity_type = $1 AND t.entity_id = $2 AND t.expires_at > now()");
    let mut lock: Option<Lock> = sqlx::query_as(sqlx::AssertSqlSafe(sql))
        .bind(kind)
        .bind(entity)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    if let Some(lock) = &mut lock {
        lock.user_name = name_of(&ctx, &lock.user_id.0).await?;
    }
    Reply::json(&lock)
}

pub(crate) struct Wanted {
    kind: String,
    entity: String,
    seconds: i64,
}

impl Input for Wanted {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            kind: fields.get("entity_type", body::text(1, 64))?.required()?,
            entity: fields.get("entity_id", body::id)?.required()?,
            seconds: fields.get("ttl_seconds", body::whole(10, 600))?.or(60)?,
        })
    }
}

pub(crate) struct Longer(i64);

impl Input for Longer {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("extend_seconds", body::whole(5, 600))?.or(30)?))
    }
}

/// Somebody else has the entity.
#[derive(Serialize)]
struct Taken {
    detail: String,
    current_holder_user_id: Id,
    current_holder_name: String,
    locked_at: String,
    expires_at: String,
    remaining_seconds: i64,
}

impl Taken {
    fn reply(&self) -> Outcome {
        Ok(Reply { status: StatusCode::CONFLICT, ..Reply::json(self)? })
    }
}

/// How often an entity that changes hands meanwhile is looked at again.
const ATTEMPTS: usize = 5;
const QUIET: History = History::Silent("locks keep no history");

fn told(name: &'static str, lock: &Lock) -> Events {
    let data = json!({
        "lock_id": lock.id.0, "entity_type": lock.entity_type, "entity_id": lock.entity_id.0,
        "user_id": lock.user_id.0, "user_name": lock.user_name, "expires_at": lock.expires_at.replace('Z', "+00:00"),
    });
    let object = format!("collab_lock:{}", lock.id.0);
    Events::Send(vec![Event { name, source_module: "collaboration_locks", object, data }])
}

/// A lock as it is in the table, with the seconds that are left at `$1`.
macro_rules! returning {
    ($change:literal) => {
        concat!(
            $change,
            " RETURNING t.id, t.entity_type, t.entity_id, t.user_id, ",
            oe_core::moment!("t.locked_at"),
            " AS locked_at, ",
            oe_core::moment!("t.heartbeat_at"),
            " AS heartbeat_at, ",
            oe_core::moment!("t.expires_at"),
            " AS expires_at, floor(extract(epoch FROM t.expires_at - $1::text::timestamptz))::int8 AS remaining_seconds"
        )
    };
}

const RENEWED: &str = returning!(
    "UPDATE oe_collab_lock t SET locked_at = $1::text::timestamptz, heartbeat_at = $1::text::timestamptz, \
     expires_at = $1::text::timestamptz + make_interval(secs => $2::int8), updated_at = clock_timestamp() \
     WHERE t.id = $3"
);
const EXTENDED: &str = returning!(
    "UPDATE oe_collab_lock t SET heartbeat_at = $1::text::timestamptz, \
     expires_at = $1::text::timestamptz + make_interval(secs => $2::int8), updated_at = clock_timestamp() \
     WHERE t.id = $3 AND t.user_id = $4 AND t.expires_at > $1::text::timestamptz"
);
const ADDED: &str = returning!(
    "INSERT INTO oe_collab_lock AS t (id, created_at, updated_at, org_id, entity_type, entity_id, user_id, \
     locked_at, heartbeat_at, expires_at, metadata) \
     SELECT $3, n, n, NULL, $4, $5, $6, $1::text::timestamptz, $1::text::timestamptz, \
     $1::text::timestamptz + make_interval(secs => $2::int8), '{}'::json FROM clock_timestamp() n \
     ON CONFLICT (entity_type, entity_id) DO NOTHING"
);

/// The row that stands in the way, as it is now: its holder, and whether it has ended at `$3`.
const STANDING: &str = concat!(
    "SELECT t.id, t.user_id, t.expires_at <= $3::text::timestamptz AS ended, ",
    oe_core::moment!("t.locked_at"),
    " AS locked_at, ",
    oe_core::moment!("t.expires_at"),
    " AS expires_at, \
     greatest(floor(extract(epoch FROM t.expires_at - $3::text::timestamptz)), 0)::int8 AS remaining_seconds \
     FROM oe_collab_lock t WHERE t.entity_type = $1 AND t.entity_id = $2 FOR UPDATE"
);

#[derive(sqlx::FromRow)]
struct Standing {
    id: Id,
    user_id: Id,
    ended: bool,
    locked_at: String,
    expires_at: String,
    remaining_seconds: i64,
}

/// Take an entity. Who holds it already keeps the lock with a new end; an ended one changes hands.
pub(crate) async fn acquire(ctx: Ctx, user: Principal, wanted: Wanted, mut change: Change) -> Result<Written, Stop> {
    reachable(&ctx, &user, lockable(&wanted.kind)?, &wanted.entity).await?;
    let now = change.now().await?;
    for _ in 0..ATTEMPTS {
        let standing: Option<Standing> = sqlx::query_as(STANDING)
            .bind(&wanted.kind)
            .bind(&wanted.entity)
            .bind(&now)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
        let lock: Option<Lock> = match standing {
            Some(row) if row.user_id.0 == user.id => {
                sqlx::query_as(RENEWED)
                    .bind(&now)
                    .bind(wanted.seconds)
                    .bind(&row.id.0)
                    .fetch_optional(change.db())
                    .await
            }
            Some(row) if !row.ended => {
                let name = name_of(&ctx, &row.user_id.0).await?;
                let taken = Taken {
                    detail: format!("Entity is locked by {name}"),
                    current_holder_user_id: row.user_id,
                    current_holder_name: name,
                    locked_at: row.locked_at,
                    expires_at: row.expires_at,
                    remaining_seconds: row.remaining_seconds,
                };
                return Ok(change.done(taken.reply()?, QUIET, Events::Silent("nothing was taken")));
            }
            ended => {
                if let Some(row) = ended {
                    sqlx::query("DELETE FROM oe_collab_lock WHERE id = $1")
                        .bind(&row.id.0)
                        .execute(change.db())
                        .await?;
                }
                sqlx::query_as(ADDED)
                    .bind(&now)
                    .bind(wanted.seconds)
                    .bind(new_id())
                    .bind(&wanted.kind)
                    .bind(&wanted.entity)
                    .bind(&user.id)
                    .fetch_optional(change.db())
                    .await
            }
        }
        .map_err(failed)?;
        if let Some(mut lock) = lock {
            lock.user_name = name_of(&ctx, &user.id).await?;
            let events = told("collab.lock.acquired", &lock);
            return Ok(change.done(Reply::json(&lock)?.created(), QUIET, events));
        }
    }
    Err(Stop::Forward("the entity keeps changing hands"))
}

/// Keep a lock for longer.
pub(crate) async fn heartbeat(ctx: Ctx, user: Principal, longer: Longer, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("lock_id")?.to_owned();
    let held: Option<(String, Id)> = sqlx::query_as("SELECT entity_type, entity_id FROM oe_collab_lock WHERE id = $1")
        .bind(&id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    if let Some((kind, entity)) = held {
        let queries = KINDS.iter().find(|(name, _)| *name == kind).map(|(_, queries)| *queries);
        let queries = queries.ok_or(Stop::Forward("a lock on a kind of entity that cannot be locked"))?;
        reachable(&ctx, &user, queries, &entity.0).await?;
    }
    let now = change.now().await?;
    let lock: Option<Lock> = sqlx::query_as(EXTENDED)
        .bind(&now)
        .bind(longer.0)
        .bind(&id)
        .bind(&user.id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let Some(mut lock) = lock else {
        let detail = "Lock missing, expired, or not held by current user";
        return Err(Refusal::new(StatusCode::NOT_FOUND, detail).into());
    };
    lock.user_name = name_of(&ctx, &user.id).await?;
    let events = told("collab.lock.heartbeat", &lock);
    Ok(change.done(Reply::json(&lock)?, QUIET, events))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_kinds_are_in_the_order_of_the_refusal() {
        assert!(KINDS.is_sorted_by_key(|(name, _)| *name));
        let Err(Stop::Refuse(refusal)) = lockable("site") else { panic!("a site cannot be locked") };
        let detail = refusal.detail.as_str().unwrap();
        assert!(detail.starts_with("Unsupported entity_type 'site'. Allowed: ['bim_element', 'bim_model', 'boq', "));
        assert!(detail.ends_with("'tender_package', 'transmittal']"));
        assert_eq!(KINDS.len(), 22);
    }
}
