//! What a project has in its diary, its photos by day, and what the merges of offline devices changed.

use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, moment, projects,
    stored::{Id, Record, Stored, failed},
    text,
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;

use crate::{ENTRY, Entry, Page, diary_for, one};

pub(crate) fn add(module: Module) -> Module {
    let permission = Some("daily_diary.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project the record belongs to" };
    module
        .get("dashboard", "/api/v1/daily-diary/dashboard", of_project, State::On, dashboard)
        .get("photo_timeline", "/api/v1/daily-diary/photos/timeline", of_project, State::On, timeline)
        .reading(whole_time)
        .get("diary_merge_audit", "/api/v1/daily-diary/diaries/{diary_id}/merge-audit/", by_id, State::On, diary_merges)
        .reading(|ctx| page(ctx).map(drop))
        .get(
            "entry_merge_audit",
            "/api/v1/daily-diary/diary-entries/{entry_id}/merge-audit/",
            by_id,
            State::On,
            entry_merges,
        )
        .reading(|ctx| page(ctx).map(drop))
}

#[derive(Serialize)]
struct Dashboard {
    total_diaries: i64,
    open_count: i64,
    closed_count: i64,
    signed_count: i64,
    archived_count: i64,
    photos_total: i64,
    drone_surveys_total: i64,
    reality_captures_total: i64,
    /// The latest day first.
    diaries_by_date: Map<String, Value>,
}

/// Python looks at the latest 10,000 days for the groups, and at all for the total.
const DAYS: &str = "\
    SELECT diary_date, status, count(*) FROM ( \
        SELECT diary_date, status FROM oe_daily_diary_diary WHERE project_id = $1 \
         ORDER BY diary_date DESC LIMIT 10000) d \
     GROUP BY diary_date, status ORDER BY diary_date DESC";
const TOTALS: &str = "\
    SELECT (SELECT count(*) FROM oe_daily_diary_diary WHERE project_id = $1), \
           (SELECT count(*) FROM oe_daily_diary_photo WHERE project_id = $1), \
           (SELECT count(*) FROM oe_daily_diary_drone_survey WHERE project_id = $1), \
           (SELECT count(*) FROM oe_daily_diary_reality_capture WHERE project_id = $1)";

async fn dashboard(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let days: Vec<(String, String, i64)> = sqlx::query_as(DAYS).bind(project).fetch_all(&ctx.pool).await?;
    let (total_diaries, photos_total, drone_surveys_total, reality_captures_total): (i64, i64, i64, i64) =
        sqlx::query_as(TOTALS).bind(project).fetch_one(&ctx.pool).await?;
    let of = |status: &str| days.iter().filter(|(_, own, _)| own == status).map(|(_, _, count)| count).sum::<i64>();
    let mut diaries_by_date = Map::new();
    for (day, _, count) in &days {
        let before = diaries_by_date.get(day).and_then(Value::as_i64).unwrap_or_default();
        diaries_by_date.insert(day.clone(), (before + count).into());
    }
    Reply::json(&Dashboard {
        total_diaries,
        open_count: of("open"),
        closed_count: of("closed"),
        signed_count: of("signed"),
        archived_count: of("archived"),
        photos_total,
        drone_surveys_total,
        reality_captures_total,
        diaries_by_date,
    })
}

/// Python fails on a day without a time, and reads the other forms of a moment in its own way.
fn whole_time(ctx: &Ctx) -> Result<(), Stop> {
    if ["date_from", "date_to"].iter().any(|name| ctx.query(name).is_some()) {
        return Err(Stop::Forward("Python reads the times of this filter"));
    }
    Ok(())
}

#[derive(Serialize)]
struct Timeline<'a> {
    project_id: &'a str,
    buckets: Vec<Bucket>,
}

#[derive(Serialize)]
struct Bucket {
    date: String,
    photo_count: i64,
    photo_ids: Vec<String>,
}

const PHOTO_DAYS: &str = "\
    SELECT to_char(p.taken_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS day, count(*), \
           array_agg(p.id ORDER BY p.taken_at DESC) \
      FROM (SELECT id, taken_at FROM oe_daily_diary_photo WHERE project_id = $1 \
             ORDER BY taken_at DESC LIMIT 10000) p \
     GROUP BY day ORDER BY day";

async fn timeline(ctx: Ctx, _: Principal) -> Outcome {
    whole_time(&ctx)?;
    let project_id = ctx.project()?;
    let days: Vec<(String, i64, Vec<String>)> =
        sqlx::query_as(PHOTO_DAYS).bind(project_id).fetch_all(&ctx.pool).await?;
    let bucket = |(date, photo_count, ids): (String, i64, Vec<String>)| {
        let photo_ids = ids.into_iter().map(text::id).collect::<Result<_, Stop>>()?;
        Ok(Bucket { date, photo_count, photo_ids })
    };
    let buckets = days.into_iter().map(bucket).collect::<Result<_, Stop>>()?;
    Reply::json(&Timeline { project_id, buckets })
}

fn page(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 1000, 1000)
}

#[derive(FromRow)]
struct Merge {
    id: Id,
    created_at: String,
    actor_id: Option<Id>,
    metadata: Stored<Option<Record>>,
    before_state: Option<Stored<Option<Record>>>,
    after_state: Option<Stored<Option<Record>>>,
}

#[derive(Serialize)]
struct Shown {
    id: Id,
    created_at: String,
    field: Option<String>,
    side: Option<String>,
    old_value: Value,
    new_value: Value,
    actor_id: Option<Id>,
    device_id: Option<String>,
    base_version: Option<i64>,
    version: Option<i64>,
}

const OTHER: Stop = Stop::Forward("a merge noted in another form");

fn word(noted: &Record, name: &str) -> Result<Option<String>, Stop> {
    match noted.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(word)) => Ok(Some(word.clone())),
        Some(_) => Err(OTHER),
    }
}

fn number(noted: &Record, name: &str) -> Result<Option<i64>, Stop> {
    match noted.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(number) => number.as_i64().map(Some).ok_or(OTHER),
    }
}

fn shown(merge: Merge) -> Result<Shown, Stop> {
    let noted = merge.metadata.0.unwrap_or_default();
    let field = word(&noted, "field")?;
    let of = |state: Option<Stored<Option<Record>>>| {
        let mut state = state.and_then(|state| state.0).unwrap_or_default();
        field.as_ref().and_then(|field| state.remove(field)).unwrap_or_default()
    };
    Ok(Shown {
        id: merge.id,
        created_at: merge.created_at.replace('Z', "+00:00"),
        old_value: of(merge.before_state),
        new_value: of(merge.after_state),
        side: word(&noted, "side")?,
        actor_id: merge.actor_id,
        device_id: word(&noted, "device_id")?,
        base_version: number(&noted, "base_version")?,
        version: number(&noted, "version")?,
        field,
    })
}

const MERGE_COUNT: &str = "\
    SELECT count(*) FROM oe_activity_log WHERE entity_type = $1 AND entity_id = $2 AND action = 'offline_merge'";
const MERGES: &str = concat!(
    "SELECT a.id, ",
    moment!("a.created_at"),
    " AS created_at, a.actor_id, a.metadata::text AS metadata, a.before_state::text AS before_state, \
      a.after_state::text AS after_state FROM oe_activity_log a \
      WHERE a.entity_type = $1 AND a.entity_id = $2 AND a.action = 'offline_merge' \
      ORDER BY a.created_at LIMIT $3 OFFSET $4"
);

async fn merges(ctx: &Ctx, kind: &str, record: &str) -> Outcome {
    let PageQuery { limit, offset } = page(ctx)?;
    let total: i64 = sqlx::query_scalar(MERGE_COUNT).bind(kind).bind(record).fetch_one(&ctx.pool).await?;
    let rows: Vec<Merge> = sqlx::query_as(MERGES)
        .bind(kind)
        .bind(record)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let items = rows.into_iter().map(shown).collect::<Result<Vec<_>, _>>()?;
    Reply::json(&Page { items, total, offset, limit })
}

async fn diary_merges(ctx: Ctx, user: Principal) -> Outcome {
    let diary = diary_for(&ctx, &user).await?;
    merges(&ctx, "daily_diary", &diary.id.0).await
}

async fn entry_merges(ctx: Ctx, user: Principal) -> Outcome {
    let entry: Entry = one(&ctx, ENTRY, "entry_id", "Diary entry not found").await?;
    let project: String = sqlx::query_scalar("SELECT project_id FROM oe_daily_diary_diary WHERE id = $1")
        .bind(&entry.diary_id.0)
        .fetch_one(&ctx.pool)
        .await?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    merges(&ctx, "daily_diary_entry", &entry.id.0).await
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn what_a_merge_noted() {
        let record = |value: Value| Stored(value.as_object().cloned());
        let merge = |noted: Value| Merge {
            id: Id("a".into()),
            created_at: "2026-05-06T07:08:09Z".into(),
            actor_id: None,
            metadata: record(noted),
            before_state: Some(record(json!({"notes": "a", "other": 1}))),
            after_state: None,
        };
        let told = shown(merge(json!({"field": "notes", "side": "device", "version": 3}))).unwrap();
        assert_eq!((told.old_value, told.new_value), (json!("a"), Value::Null));
        assert_eq!((told.created_at.as_str(), told.version), ("2026-05-06T07:08:09+00:00", Some(3)));
        assert_eq!(shown(merge(json!({}))).unwrap().old_value, Value::Null);
        assert!(shown(merge(json!({"version": 1.5}))).is_err());
    }
}
