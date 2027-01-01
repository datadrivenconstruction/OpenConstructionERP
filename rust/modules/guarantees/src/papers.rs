//! A document of the project that is linked to a guarantee.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Stop, Written,
    body::{id, one_of, text},
    json, new_id,
    stored::failed,
};
use serde::Serialize;
use serde_json::json;

use crate::write::{locked, missing};

const KINDS: [&str; 7] = ["original", "amendment", "extension", "reduction", "release", "call", "other"];

pub(crate) struct NewPaper {
    document: String,
    kind: String,
    title: String,
}

impl Input for NewPaper {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            document: fields.get("document_id", id)?.required()?,
            kind: fields.get("kind", one_of(&KINDS))?.or("original".to_owned())?,
            title: fields.get("title", text(0, 255))?.or(String::new())?,
        })
    }
}

#[derive(Serialize)]
struct Paper {
    id: String,
    document_id: String,
    kind: String,
    title: String,
    created_at: String,
}

/// Without a title it takes the name of the document. The register notes who linked it.
pub(crate) async fn link(ctx: Ctx, user: Principal, new: NewPaper, mut change: Change) -> Result<Written, Stop> {
    let guarantee = ctx.id("guarantee_id")?;
    locked(&ctx, &mut change).await?;
    let name: Option<String> =
        sqlx::query_scalar("SELECT name FROM oe_documents_document WHERE id = $1 AND project_id = $2")
            .bind(&new.document)
            .bind(ctx.project()?)
            .fetch_optional(change.db())
            .await?;
    let name = name.ok_or_else(|| missing("Document not found in this project"))?;
    let linked: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_guarantees_document WHERE guarantee_id = $1 AND document_id = $2)",
    )
    .bind(guarantee)
    .bind(&new.document)
    .fetch_one(change.db())
    .await?;
    if linked {
        return Err(Refusal::new(StatusCode::CONFLICT, "Document already linked").into());
    }
    let changes = json::dumps(&json!({"document_id": new.document, "kind": new.kind}));
    let paper = Paper {
        id: new_id(),
        document_id: new.document,
        kind: new.kind,
        title: if new.title.is_empty() { name } else { new.title },
        created_at: change.now().await?,
    };
    sqlx::query(
        "INSERT INTO oe_guarantees_document (id, created_at, updated_at, guarantee_id, document_id, kind, title) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6)",
    )
    .bind(&paper.id)
    .bind(&paper.created_at)
    .bind(guarantee)
    .bind(&paper.document_id)
    .bind(&paper.kind)
    .bind(&paper.title)
    .execute(change.db())
    .await
    .map_err(failed)?;
    sqlx::query(
        "INSERT INTO oe_guarantees_event (id, created_at, updated_at, guarantee_id, action, changes, actor_id) \
         SELECT $1, t, t, $2, 'document_linked', $3::text::json, $4 FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(guarantee)
    .bind(changes)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&paper)?.created();
    let history = History::Silent("Python logs no activity for guarantees");
    Ok(change.done(reply, history, Events::Silent("and publishes no event for a link")))
}
