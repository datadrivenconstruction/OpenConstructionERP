//! A company's own permit catalogues: one of them, a new draft and a change of a draft.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Outcome, Principal, Refusal, Reply, Stop, Written,
    body::{one_of, record, stripped, whole},
    catalogues::{self, Named},
    new_id,
    stored::{Id, Stored, failed},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{KIND, schema};

const NAMED: Named = Named { module: "permits", prefix: "permits.errors" };
/// Python words every error of a body, and refuses these writes in its own way.
const PYTHONS: Stop = Stop::Forward("a catalogue Python words or refuses");

#[derive(FromRow)]
struct Head {
    kind: String,
    code: String,
    name: String,
    based_on: String,
    state: String,
    draft_body: Stored<Value>,
}

macro_rules! head {
    ($tail:literal) => {
        concat!(
            "SELECT kind, code, name, based_on, state, draft_body::text AS draft_body ",
            "FROM oe_governance_catalogue WHERE id = $1 AND tenant_id = $2",
            $tail
        )
    };
}

#[derive(Serialize, FromRow)]
struct Version {
    version: i32,
    content_hash: String,
    published_by: Option<Id>,
    published_at: String,
}

const VERSIONS: &str = "\
    SELECT version, content_hash, published_by, \
           replace(to_char(published_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
                   '.000000+', '+') AS published_at \
      FROM oe_governance_catalogue_version WHERE catalogue_id = $1 ORDER BY version";

/// `_own_catalogue`: one of the caller's, of this kind.
fn found(ctx: &Ctx, head: Option<Head>) -> Result<Head, Stop> {
    let head = head.ok_or_else(|| NAMED.not_found(ctx, "unknown_catalogue"))?;
    if head.kind != KIND {
        return Err(Refusal::new(StatusCode::NOT_FOUND, json!({"code": "unknown_catalogue"})).into());
    }
    Ok(head)
}

/// `_catalogue_out` of a body without errors.
async fn shown(db: &mut PgConnection, id: &str, head: Head) -> Result<Reply, Stop> {
    if !schema::sound(&head.draft_body.0) {
        return Err(PYTHONS);
    }
    let versions: Vec<Version> = sqlx::query_as(VERSIONS).bind(id).fetch_all(db).await.map_err(failed)?;
    Reply::json(&json!({
        "id": id,
        "kind": head.kind,
        "code": head.code,
        "name": head.name,
        "based_on": head.based_on,
        "state": head.state,
        "draft_body": head.draft_body.0,
        "versions": versions,
        "validation_errors": [],
    }))
}

pub(crate) async fn get(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("catalogue_id")?;
    let head: Option<Head> =
        sqlx::query_as(head!("")).bind(id).bind(&user.id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let head = found(&ctx, head)?;
    let mut db = ctx.pool.acquire().await?;
    shown(&mut db, id, head).await
}

pub(crate) struct New {
    code: String,
    name: String,
    based_on_source: Option<String>,
    based_on_id: Option<String>,
    based_on_version: Option<i64>,
}

fn catalogue_code(value: &Value) -> Option<String> {
    let code = stripped(1, 64)(value)?;
    let first = |b: u8| b.is_ascii_lowercase() || b.is_ascii_digit();
    let fits = code.bytes().next().is_some_and(first) && code.bytes().all(|b| first(b) || b == b'_');
    fits.then_some(code)
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["code", "name", "based_on_source", "based_on_id", "based_on_version"])?;
        Ok(Self {
            code: fields.get("code", catalogue_code)?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            based_on_source: fields.get("based_on_source", one_of(&["shipped", "tenant"]))?.optional()?,
            based_on_id: fields.get("based_on_id", stripped(0, usize::MAX))?.optional()?,
            based_on_version: fields.get("based_on_version", whole(i64::MIN, i64::MAX))?.optional()?,
        })
    }
}

pub(crate) async fn create(ctx: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let labels = json!({"en": new.name});
    let (body, based_on) = match new.based_on_source.as_deref() {
        None => (json!({"id": new.code, "version": 1, "labels": labels}), String::new()),
        // A copy of an own catalogue is filled with the defaults of the schema first.
        Some("tenant") => return Err(PYTHONS),
        Some(_) => {
            let origin = new.based_on_id.as_deref().ok_or(PYTHONS)?;
            let source = catalogues::body(&ctx, KIND, origin, new.based_on_version)?.ok_or(PYTHONS)?;
            let version = source.get("version").and_then(Value::as_i64).ok_or(PYTHONS)?;
            let mut body = (*source).clone();
            body.insert("id".to_owned(), new.code.clone().into());
            body.insert("version".to_owned(), 1.into());
            body.insert("labels".to_owned(), labels);
            (Value::Object(body), format!("shipped:{origin}@{version}"))
        }
    };
    let id = new_id();
    // A code that is taken, by this request or one beside it, inserts nothing and Python says so.
    let added = sqlx::query(
        "INSERT INTO oe_governance_catalogue (id, created_at, updated_at, tenant_id, kind, code, name, based_on, \
         state, draft_body, created_by) VALUES ($1, now(), now(), $2, $3, $4, $5, $6, 'draft', $7::json, $2) \
         ON CONFLICT (tenant_id, kind, code) DO NOTHING",
    )
    .bind(&id)
    .bind(&user.id)
    .bind(KIND)
    .bind(&new.code)
    .bind(&new.name)
    .bind(&based_on)
    .bind(body.to_string())
    .execute(change.db())
    .await?
    .rows_affected();
    if added == 0 {
        return Err(PYTHONS);
    }
    let head = Head {
        kind: KIND.to_owned(),
        code: new.code,
        name: new.name,
        based_on,
        state: "draft".to_owned(),
        draft_body: Stored(body),
    };
    let reply = shown(change.db(), &id, head).await?.created();
    Ok(change.done(reply, History::Silent("Python writes no audit row for a catalogue"), Events::Silent("no event")))
}

pub(crate) struct Edit {
    name: Option<String>,
    body: Option<serde_json::Map<String, Value>>,
}

impl Input for Edit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["name", "body"])?;
        Ok(Self {
            name: fields.get("name", stripped(0, 255))?.optional()?,
            body: fields.get("body", record)?.optional()?,
        })
    }
}

pub(crate) async fn update(ctx: Ctx, user: Principal, edit: Edit, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("catalogue_id")?;
    let head: Option<Head> = sqlx::query_as(head!(" FOR UPDATE"))
        .bind(id)
        .bind(&user.id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let mut head = found(&ctx, head)?;
    if head.state == "retired" {
        return Err(PYTHONS);
    }
    let body = edit.body.map(|mut body| {
        body.insert("id".to_owned(), head.code.clone().into());
        Value::Object(body)
    });
    let new_body = body.as_ref().is_some_and(|body| *body != head.draft_body.0);
    let new_name = edit.name.as_ref().is_some_and(|name| *name != head.name);
    if let Some(body) = body.filter(|_| new_body) {
        head.draft_body = Stored(body);
    }
    if let Some(name) = edit.name {
        head.name = name;
    }
    if new_body || new_name {
        sqlx::query(
            "UPDATE oe_governance_catalogue SET name = $2, draft_body = $3::json, updated_at = now() WHERE id = $1",
        )
        .bind(id)
        .bind(&head.name)
        .bind(head.draft_body.0.to_string())
        .execute(change.db())
        .await?;
    }
    let reply = shown(change.db(), id, head).await?;
    Ok(change.done(reply, History::Silent("Python writes no audit row for a catalogue"), Events::Silent("no event")))
}
