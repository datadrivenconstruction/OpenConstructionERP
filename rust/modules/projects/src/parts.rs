//! What belongs to one project: status changes, work breakdown, milestones, folder rights and
//! match settings.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, moment,
    stored::{Id, Record, Stored, failed, plain},
    text::py_strip,
};
use serde::Serialize;
use sqlx::PgConnection;
use time::{Date, Month, PrimitiveDateTime, Time};

#[derive(Serialize, sqlx::FromRow)]
struct StatusChange {
    id: Id,
    project_id: Id,
    from_status: Option<String>,
    to_status: String,
    changed_by: Option<Id>,
    note: Option<String>,
    created_at: String,
}

const STATUS_HISTORY: &str = concat!(
    "SELECT h.id, h.project_id, h.from_status, h.to_status, h.changed_by, h.note, ",
    moment!("h.created_at"),
    " AS created_at FROM oe_project_status_history h WHERE h.project_id = $1 ORDER BY h.created_at DESC, h.id DESC"
);

pub async fn status_history(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<StatusChange> =
        sqlx::query_as(STATUS_HISTORY).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

#[derive(Serialize, sqlx::FromRow)]
struct WbsNode {
    id: Id,
    project_id: Id,
    parent_id: Option<Id>,
    code: String,
    name: String,
    name_translations: Option<Stored<Option<Record>>>,
    level: i32,
    sort_order: i32,
    wbs_type: String,
    planned_cost: Option<String>,
    planned_hours: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

/// `SELECT` of work breakdown nodes from `w`, with what follows it.
macro_rules! nodes {
    ($tail:literal) => {
        concat!(
            "SELECT w.id, w.project_id, w.parent_id, w.code, w.name, w.name_translations::text AS name_translations, ",
            "w.level, w.sort_order, w.wbs_type, w.planned_cost, w.planned_hours, w.metadata::text AS metadata, ",
            moment!("w.created_at"),
            " AS created_at, ",
            moment!("w.updated_at"),
            " AS updated_at FROM oe_projects_wbs w ",
            $tail
        )
    };
}

const WBS: &str = nodes!("WHERE w.project_id = $1 ORDER BY w.sort_order");

pub async fn wbs(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<WbsNode> = sqlx::query_as(WBS).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    named(&rows)?;
    Reply::json(&rows)
}

/// One node, as a change answers it.
pub async fn node(db: &mut PgConnection, id: &str) -> Result<Reply, Stop> {
    let row: WbsNode = sqlx::query_as(nodes!("WHERE w.id = $1")).bind(id).fetch_one(db).await.map_err(failed)?;
    named(std::slice::from_ref(&row))?;
    Reply::json(&row)
}

/// Python refuses to answer a translated name that is no text.
fn named(rows: &[WbsNode]) -> Result<(), Stop> {
    let translations = rows.iter().filter_map(|row| row.name_translations.as_ref()?.0.as_ref());
    if translations.flat_map(Record::values).any(|name| !name.is_string()) {
        return Err(Stop::Forward("a translated name that is no text"));
    }
    Ok(())
}

#[derive(Serialize, sqlx::FromRow)]
struct Milestone {
    id: Id,
    project_id: Id,
    name: String,
    milestone_type: String,
    planned_date: Option<String>,
    actual_date: Option<String>,
    status: String,
    linked_payment_pct: Option<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
    #[serde(skip)]
    created_us: i64,
}

/// `SELECT` of milestones from `m`, with what follows it.
macro_rules! milestones {
    ($tail:literal) => {
        concat!(
            "SELECT m.id, m.project_id, m.name, m.milestone_type, m.planned_date, m.actual_date, m.status, ",
            "m.linked_payment_pct, m.metadata::text AS metadata, ",
            moment!("m.created_at"),
            " AS created_at, ",
            moment!("m.updated_at"),
            " AS updated_at, (extract(epoch FROM m.created_at) * 1000000)::int8 AS created_us ",
            "FROM oe_projects_milestone m ",
            $tail
        )
    };
}

const MILESTONES: &str = milestones!("WHERE m.project_id = $1");

/// One milestone, as a change answers it.
pub async fn milestone(db: &mut PgConnection, id: &str) -> Result<Reply, Stop> {
    let row: Milestone = sqlx::query_as(milestones!("WHERE m.id = $1")).bind(id).fetch_one(db).await.map_err(failed)?;
    Reply::json(&row)
}

/// `parse_flexible_date`, for dates written with all their digits. `Ok(None)` is no date at all.
pub fn day(stored: Option<&str>) -> Result<Option<PrimitiveDateTime>, Stop> {
    let text = py_strip(stored.unwrap_or_default());
    if !text.contains(|c: char| c.is_numeric()) {
        return Ok(None);
    }
    let shape: String = text.chars().map(|c| if c.is_ascii_digit() { '0' } else { c }).collect();
    let part = |at: usize, length: usize| text[at..at + length].parse::<u16>().unwrap_or_default();
    let small = |at: usize| u8::try_from(part(at, 2)).unwrap_or_default();
    let (year, month, day, time) = match shape.as_str() {
        "0000-00-00" => (part(0, 4), small(5), small(8), (0, 0, 0)),
        "0000-00-00T00:00:00" => (part(0, 4), small(5), small(8), (small(11), small(14), small(17))),
        "00.00.0000" => (part(6, 4), small(3), small(0), (0, 0, 0)),
        "00/00/0000" => (part(6, 4), small(0), small(3), (0, 0, 0)),
        _ => return Err(Stop::Forward("a date in another form")),
    };
    // Python knows no year 0.
    let date = Month::try_from(month).ok().and_then(|month| Date::from_calendar_date(year.into(), month, day).ok());
    let time = Time::from_hms(time.0, time.1, time.2).ok();
    Ok(date.filter(|_| year > 0).zip(time).map(|(date, time)| PrimitiveDateTime::new(date, time)))
}

pub async fn milestones(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Milestone> =
        sqlx::query_as(MILESTONES).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut keyed = Vec::with_capacity(rows.len());
    for row in rows {
        let day = day(row.planned_date.as_deref())?;
        keyed.push(((day.is_none(), day, row.created_us), row));
    }
    keyed.sort_by_key(|(key, _)| *key);
    Reply::json(&keyed.into_iter().map(|(_, row)| row).collect::<Vec<_>>())
}

#[derive(Serialize, sqlx::FromRow)]
struct FolderRight {
    id: Id,
    project_id: Id,
    user_id: Id,
    scope_kind: String,
    scope_path: Option<String>,
    role: String,
    granted_by: Id,
    granted_at: Option<String>,
    revoked: bool,
    created_at: String,
    updated_at: String,
    user_email: Option<String>,
    user_full_name: Option<String>,
}

/// These timestamps are written by `isoformat()`, with an offset in place of the `Z`.
macro_rules! iso {
    ($column:literal) => {
        concat!("replace(", moment!($column), ", 'Z', '+00:00')")
    };
}

const FOLDER_RIGHTS: &str = concat!(
    "SELECT f.id, f.project_id, f.user_id, f.scope_kind, f.scope_path, f.role, f.granted_by, ",
    iso!("f.granted_at"),
    " AS granted_at, f.revoked, ",
    iso!("f.created_at"),
    " AS created_at, ",
    iso!("f.updated_at"),
    " AS updated_at, (SELECT u.email FROM oe_users_user u WHERE u.id = f.user_id) AS user_email, ",
    "(SELECT NULLIF(u.full_name, '') FROM oe_users_user u WHERE u.id = f.user_id) AS user_full_name ",
    "FROM oe_documents_folder_permission f WHERE f.project_id = $1 AND f.revoked IS FALSE ",
    "AND ($2::text IS NULL OR (f.scope_kind = $2 AND f.scope_path IS NOT DISTINCT FROM $3)) ",
    "ORDER BY f.granted_at DESC NULLS LAST"
);

pub async fn folder_permissions(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<FolderRight> = sqlx::query_as(FOLDER_RIGHTS)
        .bind(ctx.project()?)
        .bind(ctx.query("scope_kind"))
        .bind(ctx.query("scope_path").filter(|path| !path.is_empty()))
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct MatchSettings {
    pub(crate) id: Id,
    pub(crate) project_id: Id,
    pub(crate) target_language: String,
    pub(crate) classifier: String,
    pub(crate) auto_link_threshold: f64,
    pub(crate) auto_link_enabled: bool,
    pub(crate) mode: String,
    pub(crate) sources_enabled: Stored<Vec<String>>,
    pub(crate) cost_database_id: Option<String>,
    pub(crate) created_at: String,
    pub(crate) updated_at: String,
}

pub(crate) const MATCH_SETTINGS: &str = concat!(
    "SELECT s.id, s.project_id, s.target_language, s.classifier, s.auto_link_threshold, s.auto_link_enabled, ",
    "s.mode, s.sources_enabled::text AS sources_enabled, s.cost_database_id, ",
    moment!("s.created_at"),
    " AS created_at, ",
    moment!("s.updated_at"),
    " AS updated_at FROM oe_projects_match_settings s WHERE s.project_id = $1"
);

pub async fn match_settings(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<MatchSettings> =
        sqlx::query_as(MATCH_SETTINGS).bind(ctx.project()?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("the first read stores the default settings"))?;
    if !plain(row.auto_link_threshold) {
        return Err(Stop::Forward("a threshold Python writes with an exponent"));
    }
    Reply::json(&row)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dates_in_order() {
        let read = |text: &str| day(Some(text)).unwrap();
        let sorted = ["2026-03-15", "2026-03-15T08:30:00", "16.03.2026", "03/17/2026", " 2026-04-01 "].map(read);
        assert!(sorted.iter().all(Option::is_some));
        assert!(sorted.is_sorted(), "{sorted:?}");
        assert_eq!(read("15.03.2026"), read("03/15/2026"));
    }

    #[test]
    fn no_dates() {
        assert_eq!(day(None).unwrap(), None);
        for text in ["", "  ", "soon", "2026-02-30", "31.04.2026", "13/01/2026", "0000-01-01", "2026-01-01T24:00:00"] {
            assert_eq!(day(Some(text)).unwrap(), None, "{text}");
        }
    }

    #[test]
    fn dates_left_to_python() {
        for text in ["2026-3-5", "2026-03-15T08:30:00Z", "Q3 2026", "1.4.2026", "2026-03-15 08:30", "٢٠٢٦-٠٣-١٥"]
        {
            assert!(day(Some(text)).is_err(), "{text}");
        }
    }
}
