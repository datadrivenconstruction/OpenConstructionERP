//! The activity log of a project and of one record in it, newest first.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop,
    ask::{id, text, whole},
    moment,
    stored::{Id, Record, Stored, failed},
    text::day,
};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: None, rule: Rule::Shared };
    Module::new("timeline")
        .get("project", "/api/v1/timeline/projects/{project_id}", of_project, State::On, project)
        .reading(|ctx| Filter::read(ctx).map(drop))
        .get(
            "entity",
            "/api/v1/timeline/projects/{project_id}/entities/{entity_type}/{entity_id}",
            of_project,
            State::On,
            entity,
        )
        .reading(|ctx| page(ctx).map(drop))
}

#[derive(sqlx::FromRow, Serialize)]
struct Entry {
    id: Id,
    entity_type: String,
    entity_id: Option<String>,
    action: String,
    module: Option<String>,
    from_status: Option<String>,
    to_status: Option<String>,
    parent_entity_type: Option<String>,
    parent_entity_id: Option<String>,
    actor_id: Option<Id>,
    reason: Option<String>,
    metadata: Stored<Record>,
    #[sqlx(rename = "created")]
    created_at: String,
}

#[derive(Serialize)]
struct Timeline {
    entries: Vec<Entry>,
    total: i64,
    limit: i64,
    offset: i64,
}

macro_rules! entries {
    ($of:expr, $limits:literal) => {
        concat!(
            "SELECT id, entity_type, entity_id, action, module, from_status, to_status, parent_entity_type, ",
            "parent_entity_id, actor_id, reason, COALESCE(NULLIF(metadata::text, 'null'), '{}') AS metadata, ",
            moment!("created_at"),
            " AS created FROM oe_activity_log WHERE ",
            $of,
            " ORDER BY created_at DESC, id DESC ",
            $limits
        )
    };
}

macro_rules! of_project {
    () => {
        "(parent_entity_id = $1 OR entity_id = $1) AND ($2::text[] IS NULL OR module = ANY($2)) \
         AND ($3::text[] IS NULL OR action = ANY($3)) AND ($4::text IS NULL OR entity_type = $4) \
         AND ($5::text IS NULL OR actor_id = $5) AND ($6::text IS NULL OR created_at >= $6::text::timestamptz) \
         AND ($7::text IS NULL OR created_at <= $7::text::timestamptz)"
    };
}

macro_rules! of_entity {
    () => {
        "entity_type = $1 AND entity_id = $2 AND parent_entity_id = $3"
    };
}

const PROJECT: &str = entries!(of_project!(), "LIMIT $8 OFFSET $9");
const PROJECT_TOTAL: &str = concat!("SELECT count(*) FROM oe_activity_log WHERE ", of_project!());
const ENTITY: &str = entries!(of_entity!(), "LIMIT $4 OFFSET $5");
const ENTITY_TOTAL: &str = concat!("SELECT count(*) FROM oe_activity_log WHERE ", of_entity!());

fn page(ctx: &Ctx) -> Result<(i64, i64), Stop> {
    Ok((whole(ctx, "limit", 1, 500)?.unwrap_or(100), whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0)))
}

struct Filter<'a> {
    modules: Option<Vec<&'a str>>,
    actions: Option<Vec<&'a str>>,
    entity_type: Option<&'a str>,
    actor: Option<&'a str>,
    since: Option<&'a str>,
    until: Option<&'a str>,
    limit: i64,
    offset: i64,
}

impl<'a> Filter<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let (limit, offset) = page(ctx)?;
        Ok(Self {
            modules: several(ctx, "module")?,
            actions: several(ctx, "action")?,
            entity_type: text(ctx, "entity_type", 0, 1000)?,
            actor: id(ctx, "actor")?,
            since: bound(ctx, "since")?,
            until: bound(ctx, "until")?,
            limit,
            offset,
        })
    }
}

fn several<'a>(ctx: &'a Ctx, name: &str) -> Result<Option<Vec<&'a str>>, Stop> {
    let values = ctx.queries(name);
    if values.iter().any(|value| value.contains('\0')) {
        return Err(Stop::Forward("a filter the database may refuse"));
    }
    Ok((!values.is_empty()).then_some(values))
}

/// A moment in UTC. One without an offset would be read in the zone of the Python server.
fn bound<'a>(ctx: &'a Ctx, name: &str) -> Result<Option<&'a str>, Stop> {
    match ctx.query(name) {
        None => Ok(None),
        Some(value) if is_utc(value) => Ok(Some(value)),
        Some(_) => Err(Stop::Forward("a moment written in another way")),
    }
}

/// `YYYY-MM-DDTHH:MM:SSZ`, with up to six decimals.
fn is_utc(value: &str) -> bool {
    let Some((date, clock)) = value.strip_suffix('Z').and_then(|rest| rest.split_once('T')) else { return false };
    let (clock, decimals) = clock.split_once('.').map_or((clock, "0"), |(clock, decimals)| (clock, decimals));
    let digits = |part: &str| part.bytes().all(|b| b.is_ascii_digit());
    let mut parts = clock.split(':');
    let mut below = |limit: u8| {
        parts.next().is_some_and(|part| part.len() == 2 && digits(part) && part.parse::<u8>().is_ok_and(|n| n < limit))
    };
    let in_range = below(24) && below(60) && below(60);
    in_range && parts.next().is_none() && day(date).is_some() && (1..=6).contains(&decimals.len()) && digits(decimals)
}

async fn project(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let asked = Filter::read(&ctx)?;
    let entries: Vec<Entry> = sqlx::query_as(PROJECT)
        .bind(project)
        .bind(&asked.modules)
        .bind(&asked.actions)
        .bind(asked.entity_type)
        .bind(asked.actor)
        .bind(asked.since)
        .bind(asked.until)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let total: i64 = sqlx::query_scalar(PROJECT_TOTAL)
        .bind(project)
        .bind(&asked.modules)
        .bind(&asked.actions)
        .bind(asked.entity_type)
        .bind(asked.actor)
        .bind(asked.since)
        .bind(asked.until)
        .fetch_one(&ctx.pool)
        .await?;
    Reply::json(&Timeline { entries, total, limit: asked.limit, offset: asked.offset })
}

async fn entity(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let (kind, record) = (ctx.word("entity_type")?, ctx.word("entity_id")?);
    let (limit, offset) = page(&ctx)?;
    let entries: Vec<Entry> = sqlx::query_as(ENTITY)
        .bind(kind)
        .bind(record)
        .bind(project)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let total: i64 =
        sqlx::query_scalar(ENTITY_TOTAL).bind(kind).bind(record).bind(project).fetch_one(&ctx.pool).await?;
    Reply::json(&Timeline { entries, total, limit, offset })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn moments_in_utc() {
        for good in ["2026-03-01T00:00:00Z", "2026-03-01T23:59:59.5Z", "2024-02-29T10:00:00.123456Z"] {
            assert!(is_utc(good), "{good}");
        }
        for other in [
            "2026-03-01",
            "2026-03-01T00:00:00",
            "2026-03-01T24:00:00Z",
            "2026-02-29T00:00:00Z",
            "2026-03-01T00:00Z",
            "2026-03-01T00:00:00.Z",
            "2026-03-01T00:00:00.1234567Z",
            "2026-03-01T00:00:00 00:00",
        ] {
            assert!(!is_utc(other), "{other}");
        }
    }
}
