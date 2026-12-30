//! HSE frame: the register of requirements, the responsibilities and the catalogue of a project.
//!
//! The frame, readiness and the validation run the rules of the catalogue, the linked records and
//! the summary read other modules through their services, and the export writes a file. All of those stay in Python, as does a register entry that carries a link.

use std::{collections::HashMap, sync::Arc};

use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, ask,
    catalogues::{self, Named},
    moment,
    stored::Record,
};
use serde_json::{Value, json};

mod candidates;

const KIND: &str = "hse_frame";
/// The one row of a project, which pins its catalogue.
const FRAME: &str = "oe_hsef_frame";
const NAMED: Named = Named { module: "hse_frame", prefix: "hse_frame.errors" };

#[must_use]
pub fn module() -> Module {
    let project = Access::Project { permission: Some("hse_frame.read"), rule: Rule::Shared };
    Module::new("hse_frame")
        .get("get_catalogue", "/api/v1/hse-frame/projects/{project_id}/catalogue", project, State::On, catalogue)
        .get(
            "list_catalogues",
            "/api/v1/hse-frame/projects/{project_id}/catalogues",
            project,
            State::On,
            list_catalogues,
        )
        .get("items", "/api/v1/hse-frame/projects/{project_id}/items", project, State::On, items)
        .reading(|ctx| Window::read(ctx).map(drop))
        .get("item", "/api/v1/hse-frame/projects/{project_id}/items/{item_id}", project, State::On, item)
        .get("roles", "/api/v1/hse-frame/projects/{project_id}/roles", project, State::On, roles)
        .reading(|ctx| ask::day(ctx, "today").map(drop))
        .get(
            "link_candidates",
            "/api/v1/hse-frame/projects/{project_id}/link-candidates",
            project,
            State::On,
            candidates::candidates,
        )
        .reading(|ctx| oe_core::ask::required(ctx.query("kind")).map(drop))
}

/// The catalogue of the project with those it extends merged in, before there is a frame that of its
/// country.
async fn catalogue(ctx: Ctx, _: Principal) -> Outcome {
    let pin = match catalogues::pin(&ctx, FRAME).await? {
        Some(pin) => pin,
        None => catalogues::default_pin(&ctx, KIND).await?,
    };
    catalogues::pinned(&ctx, KIND, &pin, NAMED)?;
    let merged: Arc<HashMap<String, Record>> = ctx.registry("tables/hse_frame_catalogues.json")?;
    catalogues::answer(merged.get(&pin.catalogue_id).ok_or(Stop::Forward("a catalogue that was not exported"))?)
}

/// What the project may pin, with what it has pinned and what its country starts with.
async fn list_catalogues(ctx: Ctx, user: Principal) -> Outcome {
    let frame = catalogues::pin(&ctx, FRAME).await?;
    let start = catalogues::default_pin(&ctx, KIND).await?;
    let mut items = Vec::new();
    for mut item in catalogues::available(&ctx, &user, KIND, None).await? {
        let named = |name| item.get(name).and_then(Value::as_str).unwrap_or_default();
        let is = |source: &str, id: &str| named("source") == source && named("id") == id;
        let starts = is(&start.catalogue_source, &start.catalogue_id);
        let pinned = frame.as_ref().is_some_and(|frame| is(&frame.catalogue_source, &frame.catalogue_id));
        item.shift_remove("phases");
        item.insert("default".to_owned(), starts.into());
        item.insert("pinned".to_owned(), pinned.into());
        items.push(Value::Object(item));
    }
    page(items, 0, None)
}

/// The slice of the register, without a limit when none is asked.
struct Window {
    offset: i64,
    limit: Option<i64>,
    today: Option<String>,
}

impl Window {
    fn read(ctx: &Ctx) -> Result<Self, Stop> {
        let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 1000, 1000)?;
        let limit = ctx.query("limit").map(|_| page.limit);
        Ok(Self { offset: page.offset, limit, today: today(ctx)? })
    }
}

fn today(ctx: &Ctx) -> Result<Option<String>, Stop> {
    Ok(ask::day(ctx, "today")?.map(|day| day.to_string()))
}

/// Entries with their link count, `$1` the project and `$2` the day asked about.
const ITEMS: &str = concat!(
    "SELECT json_build_object(",
    "'project_id', i.project_id, 'frame_id', i.frame_id, 'topic', i.topic, ",
    "'template_code', i.template_code, 'title', i.title, 'description', i.description, ",
    "'audience', i.audience, 'obligation', i.obligation, 'legal_basis', i.legal_basis, 'status', i.status, ",
    "'responsible_user_id', i.responsible_user_id, 'responsible_party', i.responsible_party, ",
    "'due_date', i.due_date, 'met_on', i.met_on, 'target_text', i.target_text, ",
    "'evidence_note', i.evidence_note, 'waive_reason', i.waive_reason, 'waived_by', i.waived_by, ",
    "'in_tender_documents', i.in_tender_documents, 'source', i.source, 'created_by', i.created_by, ",
    "'version', i.version, ",
    "'id', i.id, 'created_at', ",
    moment!("i.created_at"),
    ", 'updated_at', ",
    moment!("i.updated_at"),
    ", 'overdue', coalesce(i.due_date < coalesce($2::date, (now() AT TIME ZONE 'utc')::date) ",
    "AND i.status NOT IN ('met', 'waived', 'not_applicable'), false), 'links', '[]'::json)::text, ",
    "EXISTS (SELECT 1 FROM oe_hsef_link l WHERE l.project_id = i.project_id AND l.item_id = i.id) ",
    "FROM oe_hsef_item i WHERE i.project_id = $1 "
);

/// The links of an entry carry facts of other modules, which only Python reads.
fn unlinked((body, linked): (String, bool)) -> Result<Value, Stop> {
    if linked {
        return Err(Stop::Forward("a link carries facts of another module"));
    }
    serde_json::from_str(&body).map_err(|_| Stop::Forward("an entry Rust cannot write"))
}

pub(crate) fn page(items: Vec<Value>, offset: i64, limit: Option<i64>) -> Outcome {
    let total = items.len();
    let limit = limit.and_then(|limit| usize::try_from(limit).ok()).unwrap_or_else(|| total.max(1));
    let skip = usize::try_from(offset).unwrap_or(usize::MAX);
    let kept: Vec<Value> = items.into_iter().skip(skip).take(limit).collect();
    Reply::json(&json!({"items": kept, "total": total, "offset": offset, "limit": limit}))
}

async fn items(ctx: Ctx, _user: Principal) -> Outcome {
    let window = Window::read(&ctx)?;
    let text = format!(
        "{ITEMS}AND ($3::text IS NULL OR i.topic = $3) AND ($4::text IS NULL OR i.status = $4) \
         ORDER BY i.topic, i.created_at"
    );
    let given = |name| ctx.query(name).filter(|value: &&str| !value.is_empty());
    let rows: Vec<(String, bool)> = sqlx::query_as(sqlx::AssertSqlSafe(text))
        .bind(ctx.project()?)
        .bind(window.today.as_deref())
        .bind(given("topic"))
        .bind(given("status"))
        .fetch_all(&ctx.pool)
        .await?;
    let found = rows.into_iter().map(unlinked).collect::<Result<Vec<_>, _>>()?;
    page(found, window.offset, window.limit)
}

async fn item(ctx: Ctx, _user: Principal) -> Outcome {
    let row: Option<(String, bool)> = sqlx::query_as(sqlx::AssertSqlSafe(format!("{ITEMS}AND i.id = $3")))
        .bind(ctx.project()?)
        .bind(None::<&str>)
        .bind(ctx.id("item_id")?)
        .fetch_optional(&ctx.pool)
        .await?;
    // Python words the refusal of an unknown entry in the reader's language.
    let Some(row) = row else {
        return Err(Stop::Forward("no entry of this project has that id"));
    };
    Reply::json(&unlinked(row)?)
}

async fn roles(ctx: Ctx, _user: Principal) -> Outcome {
    let rows: Vec<String> = sqlx::query_scalar(concat!(
        "SELECT json_build_object(",
        "'project_id', r.project_id, 'frame_id', r.frame_id, 'role_code', r.role_code, ",
        "'person_user_id', r.person_user_id, 'contact_id', r.contact_id, 'person_name', r.person_name, ",
        "'organisation', r.organisation, 'status', r.status, 'appointed_on', r.appointed_on, ",
        "'ends_on', r.ends_on, 'qualification', r.qualification, ",
        "'qualification_valid_until', r.qualification_valid_until, ",
        "'appointment_document_id', r.appointment_document_id, 'note', r.note, 'created_by', r.created_by, ",
        "'id', r.id, 'created_at', ",
        moment!("r.created_at"),
        ", 'updated_at', ",
        moment!("r.updated_at"),
        ", ",
        "'in_force', r.status = 'appointed' AND coalesce(r.appointed_on <= d.day, true) ",
        "AND coalesce(r.ends_on >= d.day, true))::text FROM oe_hsef_role r ",
        "CROSS JOIN (SELECT coalesce($2::date, (now() AT TIME ZONE 'utc')::date) AS day) d ",
        "WHERE r.project_id = $1 ORDER BY r.role_code, r.created_at"
    ))
    .bind(ctx.project()?)
    .bind(today(&ctx)?)
    .fetch_all(&ctx.pool)
    .await?;
    let found = rows.iter().map(|text| serde_json::from_str(text)).collect::<Result<Vec<Value>, _>>();
    page(found.map_err(|_| Stop::Forward("a role Rust cannot write"))?, 0, None)
}
