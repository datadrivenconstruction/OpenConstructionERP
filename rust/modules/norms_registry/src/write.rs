//! Changes of the registry: editing and removing a document, linking a clause and choosing what
//! applies to a project.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop,
    Update, Written,
    body::{day, id, list, one_of, text},
    json, new_id, projects,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::PgConnection;

use crate::{Document, Found, ONE_CLAUSE, ONE_DOCUMENT, clause, find};

const SOURCE: &str = "norms_registry";
const UNSURE: Stop = Stop::Forward("Python judges this request");
const HISTORY: &str = "Python writes no history for the registry";

pub fn declare(module: Module) -> Module {
    let link = Access::NoProject {
        permission: Some("norms_registry.link"),
        reason: "the handler checks the project the link names",
    };
    let of_project = Access::Project { permission: Some("norms_registry.update"), rule: Rule::Shared };
    module
        .write(
            "delete_document",
            Method::DELETE,
            "/api/v1/norms-registry/documents/{document_id}",
            Access::NoProject { permission: Some("norms_registry.delete"), reason: "norms belong to no project" },
            State::On,
            delete_document,
        )
        .write_body(
            "update_document",
            Method::PATCH,
            "/api/v1/norms-registry/documents/{document_id}",
            Access::NoProject { permission: Some("norms_registry.update"), reason: "norms belong to no project" },
            State::On,
            update_document,
        )
        .write_body("create_link", Method::POST, "/api/v1/norms-registry/links", link, State::On, create_link)
        .write_body(
            "set_applicability",
            Method::PUT,
            "/api/v1/norms-registry/projects/{project_id}/applicability",
            of_project,
            State::On,
            set_applicability,
        )
}

/// The clauses, their links and the selections go with the document, by the foreign keys.
async fn delete_document(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("document_id")?;
    // A token that names a tenant never gets here, so only what belongs to none is visible.
    let found: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_norms_registry_document WHERE id = $1 AND tenant_id IS NULL FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    if found.is_none() {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "document_not_found").into());
    }
    sqlx::query("DELETE FROM oe_norms_registry_document WHERE id = $1")
        .bind(id)
        .execute(change.db())
        .await
        .map_err(failed)?;
    let history = History::Silent(HISTORY);
    Ok(change.done(Reply::nothing(), history, Events::Silent("nor does it publish an event here")))
}

/// Outer `None`: not sent. A `null` for a column that cannot be empty is Python's.
fn kept<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(UNSURE),
        other => Ok(other.flatten()),
    }
}

struct Edit {
    texts: [(&'static str, Option<String>); 9],
    effective_from: Option<Option<String>>,
    effective_to: Option<Option<String>>,
    superseded_by_id: Option<Option<String>>,
    disciplines: Option<Vec<String>>,
}

impl Input for Edit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let given =
            |name: &'static str, most: usize| kept(fields.get(name, text(0, most))?.sent()).map(|value| (name, value));
        let choice = |name: &'static str, among: &'static [&'static str]| {
            kept(fields.get(name, one_of(among))?.sent()).map(|value| (name, value))
        };
        let date = |name: &str| {
            let read = |value| day(value).map(|day| day.to_string());
            fields.get(name, read).map(|field| field.sent())
        };
        let each = |value: &Value| value.as_str().map(str::to_owned);
        Ok(Self {
            texts: [
                given("jurisdiction", 120)?,
                given("issuing_body", 255)?,
                given("title", 1000)?,
                given("edition", 60)?,
                choice("status", &["current", "superseded", "withdrawn"])?,
                choice("licence_mode", &["full_text", "summary", "reference"])?,
                given("licence_note", 4000)?,
                given("source_url", 1000)?,
                given("verification", 20)?,
            ],
            effective_from: date("effective_from")?,
            effective_to: date("effective_to")?,
            superseded_by_id: fields.get("superseded_by_id", id)?.sent(),
            disciplines: kept(fields.get("disciplines", list(0, usize::MAX, each))?.sent())?,
        })
    }
}

async fn read_document(db: &mut PgConnection, id: &str) -> Result<Option<Document>, Stop> {
    sqlx::query_as(ONE_DOCUMENT).bind(id).fetch_optional(db).await.map_err(failed)
}

async fn update_document(ctx: Ctx, user: Principal, sent: Edit, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("document_id")?;
    sqlx::query("SELECT id FROM oe_norms_registry_document WHERE id = $1 FOR UPDATE")
        .bind(id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let old = read_document(change.db(), id).await?.ok_or(UNSURE)?;
    let successor = sent.superseded_by_id.as_ref().map(Option::as_deref);
    if let Some(Some(successor)) = successor
        && (successor == id || read_document(change.db(), successor).await?.is_none())
    {
        return Err(UNSURE);
    }
    let mut update = Update::new("oe_norms_registry_document");
    let (mut status, mut licence) = (None, None);
    for (column, new) in sent.texts {
        let Some(new) = new else { continue };
        let was = match column {
            "jurisdiction" => &old.jurisdiction,
            "issuing_body" => &old.issuing_body,
            "title" => &old.title,
            "edition" => &old.edition,
            "status" => &old.status,
            "licence_mode" => &old.licence_mode,
            "licence_note" => &old.licence_note,
            "source_url" => &old.source_url,
            _ => &old.verification,
        };
        if column == "licence_mode" {
            licence = Some(new.clone());
        }
        if new != *was {
            if column == "status" {
                status = Some(new.clone());
            }
            update.put(column, new, "");
        }
    }
    for (column, was, new) in [
        ("effective_from", &old.effective_from, &sent.effective_from),
        ("effective_to", &old.effective_to, &sent.effective_to),
    ] {
        if let Some(new) = new
            && new != was
        {
            update.put(column, new.clone(), "::text::date");
        }
    }
    let previous = old.superseded_by_id.as_ref().map(|id| id.0.as_str());
    if let Some(new) = successor
        && new != previous
    {
        update.put("superseded_by_id", new.map(str::to_owned), "");
    }
    if let Some(new) = sent.disciplines
        && new != old.disciplines.0
    {
        update.put("disciplines", json::dumps(&json!(new)), "::text::json");
    }
    update.run(id, change.db()).await?;
    if let Some(licence) = licence.filter(|licence| licence != "full_text") {
        sqlx::query(
            "UPDATE oe_norms_registry_clause SET body = NULL, \
             summary = CASE WHEN $2 THEN NULL ELSE summary END, updated_at = clock_timestamp() \
             WHERE document_id = $1 AND (body IS NOT NULL OR $2 AND summary IS NOT NULL)",
        )
        .bind(id)
        .bind(licence == "reference")
        .execute(change.db())
        .await
        .map_err(failed)?;
    }
    let new = read_document(change.db(), id).await?.ok_or(UNSURE)?;
    let events = match status {
        Some(status) => Events::Send(vec![Event {
            name: match status.as_str() {
                "current" => "norms_registry.document.current",
                "superseded" => "norms_registry.document.superseded",
                _ => "norms_registry.document.withdrawn",
            },
            source_module: SOURCE,
            object: format!("norm_document:{id}"),
            data: json!({
                "document_id": id,
                "code": new.code,
                "previous_status": old.status,
                "superseded_by_id": new.superseded_by_id.as_ref().map(|id| &id.0),
                "changed_by": user.id,
            }),
        }]),
        None => Events::Silent("only a change of status is told"),
    };
    let reply = Reply::json(&new)?;
    Ok(change.done(reply, History::Silent(HISTORY), events))
}

struct NewLink {
    clause_id: String,
    target_kind: String,
    target_id: String,
    project_id: Option<String>,
    relation: String,
    note: String,
}

impl Input for NewLink {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let kind = |value| {
            let kind = text(1, 64)(value)?;
            let fits = |c: char| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_' || c == '.';
            (kind.starts_with(|c: char| c.is_ascii_lowercase()) && kind.chars().all(fits)).then_some(kind)
        };
        Ok(Self {
            clause_id: fields.get("clause_id", id)?.required()?,
            target_kind: fields.get("target_kind", kind)?.required()?,
            target_id: fields.get("target_id", id)?.required()?,
            project_id: fields.get("project_id", id)?.optional(),
            relation: fields.get("relation", text(0, 30))?.or("cites".to_owned())?,
            note: fields.get("note", text(0, 4000))?.or(String::new())?,
        })
    }
}

#[derive(sqlx::FromRow)]
struct LinkRow {
    id: Id,
    project_id: Option<Id>,
    target_kind: String,
    relation: String,
    note: String,
}

#[derive(Serialize)]
struct Link<'a, C: Serialize> {
    id: &'a Id,
    clause_id: &'a str,
    target_kind: &'a str,
    target_id: &'a str,
    project_id: &'a Option<Id>,
    relation: &'a str,
    note: &'a str,
    clause: C,
}

const LINK: &str = "SELECT id, project_id, target_kind, relation, note FROM oe_norms_registry_clause_link \
     WHERE clause_id = $1 AND target_kind = $2 AND target_id = $3";

async fn create_link(ctx: Ctx, user: Principal, new: NewLink, mut change: Change) -> Result<Written, Stop> {
    if let Some(project) = &new.project_id {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let found: Option<Found> =
        sqlx::query_as(ONE_CLAUSE).bind(&new.clause_id).fetch_optional(change.db()).await.map_err(failed)?;
    let found = found.ok_or(UNSURE)?;
    let status = found.document_status.clone();
    let cited = clause(found)?;
    let existing: Option<LinkRow> = sqlx::query_as(LINK)
        .bind(&new.clause_id)
        .bind(&new.target_kind)
        .bind(&new.target_id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let (row, events) = match existing {
        Some(row) => (row, Events::Silent("the link is already there")),
        None => {
            let row = LinkRow {
                id: Id(new_id()),
                project_id: new.project_id.clone().map(Id),
                target_kind: new.target_kind.clone(),
                relation: new.relation,
                note: new.note,
            };
            sqlx::query(
                "INSERT INTO oe_norms_registry_clause_link (id, created_at, updated_at, clause_id, project_id, \
                 target_kind, target_id, relation, note, created_by) \
                 SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8 FROM clock_timestamp() t",
            )
            .bind(&row.id.0)
            .bind(&new.clause_id)
            .bind(&new.project_id)
            .bind(&row.target_kind)
            .bind(&new.target_id)
            .bind(&row.relation)
            .bind(&row.note)
            .bind(&user.id)
            .execute(change.db())
            .await
            .map_err(failed)?;
            let told = Event {
                name: "norms_registry.clause_link.created",
                source_module: SOURCE,
                object: format!("norm_clause_link:{}", row.id.0),
                data: json!({
                    "link_id": row.id.0,
                    "clause_id": new.clause_id,
                    "citation": cited.citation,
                    "target_kind": row.target_kind,
                    "target_id": new.target_id,
                    "project_id": new.project_id,
                    "document_status": status,
                }),
            };
            (row, Events::Send(vec![told]))
        }
    };
    let reply = Reply::json(&Link {
        id: &row.id,
        clause_id: &new.clause_id,
        target_kind: &row.target_kind,
        target_id: &new.target_id,
        project_id: &row.project_id,
        relation: &row.relation,
        note: &row.note,
        clause: cited,
    })?
    .created();
    Ok(change.done(reply, History::Silent(HISTORY), events))
}

struct Choice {
    kind: String,
    country: String,
    jurisdiction: String,
    document_id: Option<String>,
    mode: String,
}

fn choice(value: &Value) -> Option<Choice> {
    let sent = value.as_object()?;
    let given = |name: &str, most: usize, default: &str| match sent.get(name) {
        None => Some(default.to_owned()),
        Some(value) => text(0, most)(value),
    };
    let kind = one_of(&["country", "document"])(sent.get("kind")?)?;
    let country = given("country", 8, "")?;
    let document_id = match sent.get("document_id") {
        None | Some(Value::Null) => None,
        Some(value) => Some(id(value)?),
    };
    let mode = match sent.get("mode") {
        None => "include".to_owned(),
        Some(value) => one_of(&["include", "exclude"])(value)?,
    };
    country.is_ascii().then_some(Choice {
        kind,
        country: country.to_ascii_uppercase(),
        jurisdiction: given("jurisdiction", 120, "")?,
        document_id,
        mode,
    })
}

struct Choices(Vec<Choice>);

impl Input for Choices {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let sent = kept(fields.get("selections", list(0, usize::MAX, choice))?.sent())?;
        Ok(Self(sent.unwrap_or_default()))
    }
}

async fn set_applicability(ctx: Ctx, user: Principal, sent: Choices, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    for one in &sent.0 {
        let fits = if one.kind == "document" {
            match &one.document_id {
                Some(document) => read_document(change.db(), document).await?.is_some(),
                None => false,
            }
        } else {
            !one.country.is_empty()
        };
        if !fits {
            return Err(UNSURE);
        }
    }
    sqlx::query("DELETE FROM oe_norms_registry_project_selection WHERE project_id = $1")
        .bind(project)
        .execute(change.db())
        .await
        .map_err(failed)?;
    let count = sent.0.len();
    for one in sent.0 {
        let mode = if one.kind == "document" { one.mode } else { "include".to_owned() };
        sqlx::query(
            "INSERT INTO oe_norms_registry_project_selection (id, created_at, updated_at, project_id, kind, country, \
             jurisdiction, document_id, mode, created_by) \
             SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8 FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(project)
        .bind(one.kind)
        .bind(one.country)
        .bind(one.jurisdiction)
        .bind(one.document_id)
        .bind(mode)
        .bind(&user.id)
        .execute(change.db())
        .await
        .map_err(failed)?;
    }
    let reply = Reply::json(&find::applicability_of(change.db(), project).await?)?;
    let told = Event {
        name: "norms_registry.applicability.updated",
        source_module: SOURCE,
        object: format!("project:{project}"),
        data: json!({ "project_id": project, "selections": count }),
    };
    Ok(change.done(reply, History::Silent(HISTORY), Events::Send(vec![told])))
}
