//! Requirement specifications: the source profiles, sources, articles and verification records
//! as stored. What is computed across them stays in Python.

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, json, moment,
    stored::{Id, alike, failed},
};
mod reads;
mod write;

use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;

mod write_more;

#[must_use]
pub fn module() -> Module {
    let read = Access::Project { permission: Some("requirement_spec.read"), rule: Rule::Shared };
    let edit = Access::Project { permission: Some("requirement_spec.edit"), rule: Rule::Shared };
    reads::routes(write_more::routes(Module::new("requirement_spec")))
        .write_body(
            "set_profile_active",
            Method::PATCH,
            "/api/v1/requirement-spec/projects/{project_id}/profiles/{profile_id}",
            edit,
            State::On,
            write::set_profile_active,
        )
        .write_body(
            "check_source",
            Method::POST,
            "/api/v1/requirement-spec/projects/{project_id}/sources/check",
            edit,
            State::On,
            write::check_source,
        )
        .write(
            "review_source",
            Method::POST,
            "/api/v1/requirement-spec/projects/{project_id}/sources/{source_id}/review",
            edit,
            State::On,
            write::review_source,
        )
        .write(
            "confirm_target",
            Method::POST,
            "/api/v1/requirement-spec/projects/{project_id}/targets/{target_id}/confirm",
            edit,
            State::On,
            write::confirm_target,
        )
        .write(
            "remove_target",
            Method::DELETE,
            "/api/v1/requirement-spec/projects/{project_id}/targets/{target_id}",
            edit,
            State::On,
            write::remove_target,
        )
        .get("list_profiles", "/api/v1/requirement-spec/projects/{project_id}/profiles", read, State::On, profiles)
        .get("list_sources", "/api/v1/requirement-spec/projects/{project_id}/sources", read, State::On, sources)
        .get("list_articles", "/api/v1/requirement-spec/projects/{project_id}/articles", read, State::On, articles)
        .get(
            "get_release",
            "/api/v1/requirement-spec/projects/{project_id}/releases/{release_id}",
            read,
            State::On,
            release,
        )
        .get(
            "list_verifications",
            "/api/v1/requirement-spec/projects/{project_id}/articles/{article_id}/verifications",
            read,
            State::On,
            verifications,
        )
}

#[derive(Serialize)]
struct Items<T> {
    items: Vec<T>,
}

#[derive(FromRow)]
struct ProfileRow {
    id: Id,
    code: String,
    name: String,
    source_kind: String,
    element_scheme: String,
    mapping: String,
    is_active: bool,
}

#[derive(Serialize)]
struct Profile {
    id: Id,
    code: String,
    name: String,
    source_kind: String,
    element_scheme: String,
    mapping: Map<String, Value>,
    is_active: bool,
}

/// The mapping is a stored value, which may be one Python writes differently.
fn profile(row: ProfileRow) -> Result<Profile, Stop> {
    Ok(Profile {
        id: row.id,
        code: row.code,
        name: row.name,
        source_kind: row.source_kind,
        element_scheme: row.element_scheme,
        mapping: json::record(&row.mapping)?,
        is_active: row.is_active,
    })
}

async fn profiles(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<ProfileRow> = sqlx::query_as(
        "SELECT id, code, name, source_kind, element_scheme, mapping::text AS mapping, is_active \
         FROM oe_reqspec_profile WHERE project_id = $1 ORDER BY code",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let items = rows.into_iter().map(profile).collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&Items { items })
}

#[derive(Serialize)]
struct Finding {
    code: &'static str,
    severity: &'static str,
    r#ref: String,
}

impl Finding {
    /// The sources whose extraction cannot be relied on, as Python lists them.
    fn of(source: &Source) -> Option<Self> {
        let (code, severity) = match source.status.as_str() {
            "stale" => ("source_stale", "warning"),
            "failed" => ("source_failed", "error"),
            "extracted" => ("source_unreviewed", "warning"),
            _ => return None,
        };
        Some(Self { code, severity, r#ref: source.source_ref.clone() })
    }
}

#[derive(Serialize)]
struct Sources {
    items: Vec<Source>,
    findings: Vec<Finding>,
}

#[derive(FromRow, Serialize)]
struct Source {
    id: Id,
    profile_id: Id,
    source_ref: String,
    source_hash: String,
    status: String,
    requirement_set_id: Option<Id>,
    requirement_count: i32,
    extracted_at: Option<String>,
    reviewed_at: Option<String>,
    note: String,
}

/// Python writes these times with its own isoformat, "+00:00" rather than "Z".
macro_rules! source_select {
    () => {
        concat!(
            "SELECT s.id, s.profile_id, s.source_ref, s.source_hash, s.status, s.requirement_set_id, ",
            "s.requirement_count, replace(",
            oe_core::moment!("s.extracted_at"),
            ", 'Z', '+00:00') AS extracted_at, replace(",
            oe_core::moment!("s.reviewed_at"),
            ", 'Z', '+00:00') AS reviewed_at, s.note FROM oe_reqspec_source s "
        )
    };
}

pub(crate) use source_select;

async fn sources(ctx: Ctx, _: Principal) -> Outcome {
    let sql = concat!(source_select!(), "WHERE s.project_id = $1 ORDER BY s.source_ref");
    let items: Vec<Source> = sqlx::query_as(sql).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    let findings = items.iter().filter_map(Finding::of).collect();
    Reply::json(&Sources { items, findings })
}

#[derive(FromRow, Serialize)]
struct Article {
    id: Id,
    code: String,
    title: String,
    article_kind: String,
    status: String,
    released_version: i32,
}

#[derive(Serialize)]
struct Articles {
    items: Vec<Article>,
    total: usize,
}

async fn articles(ctx: Ctx, _: Principal) -> Outcome {
    let items: Vec<Article> = sqlx::query_as(
        "SELECT id, code, title, article_kind, status, released_version \
         FROM oe_reqspec_article WHERE project_id = $1 ORDER BY code",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total = items.len();
    Reply::json(&Articles { items, total })
}

#[derive(FromRow, Serialize)]
struct Verification {
    id: Id,
    article_id: Id,
    release_id: Option<Id>,
    requirement_id: Id,
    method: String,
    outcome: String,
    actual_value: String,
    evidence_ref: String,
    note: String,
    verified_at: String,
}

async fn verifications(ctx: Ctx, _: Principal) -> Outcome {
    let article = ctx.id("article_id")?;
    let found: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_reqspec_article WHERE id = $1 AND project_id = $2")
        .bind(article)
        .bind(ctx.project()?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    if found.is_none() {
        return Err(Stop::Forward("Python translates this refusal"));
    }
    let sql = concat!(
        "SELECT id, article_id, release_id, requirement_id, method, outcome, actual_value, evidence_ref, note, \
         replace(",
        moment!("verified_at"),
        ", 'Z', '+00:00') AS verified_at FROM oe_reqspec_verification v WHERE article_id = $1 ORDER BY v.verified_at"
    );
    let items: Vec<Verification> = sqlx::query_as(sql).bind(article).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Items { items })
}

#[derive(FromRow)]
struct ReleaseRow {
    id: Id,
    article_id: Id,
    version_no: i32,
    status: String,
    snapshot_hash: String,
    line_count: i32,
    brief_issue_id: Option<Id>,
    released_at: String,
    note: String,
    snapshot: String,
}

#[derive(Serialize)]
struct Release {
    id: Id,
    article_id: Id,
    version_no: i32,
    status: String,
    snapshot_hash: String,
    line_count: i32,
    brief_issue_id: Option<Id>,
    released_at: String,
    note: String,
    snapshot: Value,
}

async fn release(ctx: Ctx, _: Principal) -> Outcome {
    let sql = concat!(
        "SELECT id, article_id, version_no, status, snapshot_hash, line_count, brief_issue_id, replace(",
        moment!("released_at"),
        ", 'Z', '+00:00') AS released_at, note, snapshot::text AS snapshot \
         FROM oe_reqspec_release r WHERE id = $1 AND project_id = $2"
    );
    let row: Option<ReleaseRow> = sqlx::query_as(sql)
        .bind(ctx.id("release_id")?)
        .bind(ctx.project()?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python translates this refusal"))?;
    let snapshot: Value =
        serde_json::from_str(&row.snapshot).map_err(|_| Stop::Forward("a stored snapshot of another shape"))?;
    if !alike(&snapshot) {
        return Err(Stop::Forward("a stored snapshot Python writes otherwise"));
    }
    Reply::json(&Release {
        id: row.id,
        article_id: row.article_id,
        version_no: row.version_no,
        status: row.status,
        snapshot_hash: row.snapshot_hash,
        line_count: row.line_count,
        brief_issue_id: row.brief_issue_id,
        released_at: row.released_at,
        note: row.note,
        snapshot,
    })
}
