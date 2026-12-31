//! The reusable texts of an offer. Refusals in the reader's language and placeholders stay with Python.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    body::{flag, id, one_of, text},
    new_id, projects,
    stored::failed,
    text::py_strip,
};
use serde::Serialize;
use sqlx::FromRow;

const SILENT: (History, Events) =
    (History::Silent("offer texts have no history"), Events::Silent("and publish no event"));
const POSITIONS: [&str; 7] =
    ["intro", "payment_terms", "validity", "conditions", "warranty", "closing", "legal_notice"];
const KINDS: [&str; 8] =
    ["intro", "payment_terms", "validity", "conditions", "warranty", "closing", "legal_notice", "custom"];

pub fn declare(module: Module) -> Module {
    let own =
        Access::NoProject { permission: Some("boq.update"), reason: "the handler checks the project of the text" };
    module
        .write_body("create_text", Method::POST, "/api/v1/offers/texts", own, State::On, create_text)
        .write_body("update_text", Method::PATCH, "/api/v1/offers/texts/{block_id}", own, State::On, update_text)
        .write("delete_text", Method::DELETE, "/api/v1/offers/texts/{block_id}", own, State::On, delete_text)
}

/// The whole text as it is sent, for a new one and for a change alike.
struct Sent {
    kind: String,
    name: String,
    language: String,
    body: String,
    scope: String,
    project_id: Option<String>,
    is_default: bool,
    position: String,
}

impl Input for Sent {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let sent = Self {
            kind: fields.get("kind", one_of(&KINDS))?.required()?,
            name: fields.get("name", text(0, 120))?.or(String::new())?,
            language: fields.get("language", text(0, 10))?.or("en".to_owned())?,
            body: fields.get("body", text(0, 8000))?.or(String::new())?,
            scope: fields.get("scope", one_of(&["company", "project"]))?.or("company".to_owned())?,
            project_id: fields.get("project_id", id)?.optional().map(|id| id.to_lowercase()),
            is_default: fields.get("is_default", flag)?.or(false)?,
            position: fields.get("position", one_of(&POSITIONS))?.or("conditions".to_owned())?,
        };
        if sent.kind == "custom" && py_strip(&sent.name).is_empty() {
            return Err(Stop::Forward("a text of one's own without a title"));
        }
        Ok(sent)
    }
}

impl Sent {
    /// What the service refuses once the project has let the user pass.
    fn sound(&self) -> Result<(), Stop> {
        if self.scope == "project" && self.project_id.is_none() {
            return Err(Stop::Forward("a project text without a project"));
        }
        if self.body.contains('{') {
            return Err(Stop::Forward("Python knows the placeholders"));
        }
        Ok(())
    }
}

#[derive(Serialize, FromRow)]
struct Block {
    id: String,
    scope: String,
    project_id: Option<String>,
    kind: String,
    name: String,
    language: String,
    body: String,
    is_default: bool,
    pack_key: Option<String>,
    position: String,
}

const BLOCK: &str = "SELECT id, scope, project_id, kind, name, language, body, is_default, pack_key, position \
     FROM oe_offers_text_block WHERE id = $1 FOR UPDATE";

/// The text of the path, locked, once its project lets the user pass.
async fn block(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Block, Stop> {
    let found: Option<Block> =
        sqlx::query_as(BLOCK).bind(ctx.id("block_id")?).fetch_optional(change.db()).await.map_err(failed)?;
    let found = found.ok_or(Stop::Forward("Python words this refusal"))?;
    if let Some(project) = &found.project_id {
        projects::check(&ctx.pool, project, user, Rule::Shared).await?;
    }
    Ok(found)
}

/// A text of one's own never takes the place of another; every other default is the only one.
async fn only_default(change: &mut Change, block: &Block) -> Result<(), Stop> {
    if !block.is_default || block.kind == "custom" {
        return Ok(());
    }
    // As the repository narrows: without a project, the texts of every project are meant.
    sqlx::query(
        "UPDATE oe_offers_text_block SET is_default = false, updated_at = clock_timestamp() \
         WHERE scope = $1 AND kind = $2 AND ($3::text IS NULL OR project_id = $3) AND language = $4 \
         AND id <> $5 AND is_default",
    )
    .bind(&block.scope)
    .bind(&block.kind)
    .bind(&block.project_id)
    .bind(&block.language)
    .bind(&block.id)
    .execute(change.db())
    .await?;
    Ok(())
}

async fn create_text(ctx: Ctx, user: Principal, sent: Sent, mut change: Change) -> Result<Written, Stop> {
    if let Some(project) = &sent.project_id {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    sent.sound()?;
    let block = Block {
        id: new_id(),
        scope: sent.scope,
        project_id: sent.project_id,
        kind: sent.kind,
        name: sent.name,
        language: sent.language,
        body: sent.body,
        is_default: sent.is_default,
        pack_key: None,
        position: sent.position,
    };
    sqlx::query(
        "INSERT INTO oe_offers_text_block (id, scope, project_id, kind, name, language, body, is_default, position) \
         VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)",
    )
    .bind(&block.id)
    .bind(&block.scope)
    .bind(&block.project_id)
    .bind(&block.kind)
    .bind(&block.name)
    .bind(&block.language)
    .bind(&block.body)
    .bind(block.is_default)
    .bind(&block.position)
    .execute(change.db())
    .await?;
    only_default(&mut change, &block).await?;
    let reply = Reply::json(&block)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

async fn update_text(ctx: Ctx, user: Principal, sent: Sent, mut change: Change) -> Result<Written, Stop> {
    let mut block = block(&ctx, &user, &mut change).await?;
    if let Some(project) = &sent.project_id {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    sent.sound()?;
    // The scope and the project of a text stay what they are.
    let mut update = Update::new("oe_offers_text_block");
    update.set("name", &block.name, sent.name.clone());
    update.set("body", &block.body, sent.body.clone());
    update.set("language", &block.language, sent.language.clone());
    update.set("kind", &block.kind, sent.kind.clone());
    update.set("is_default", &block.is_default, sent.is_default);
    update.set("position", &block.position, sent.position.clone());
    update.run(&block.id, change.db()).await?;
    (block.name, block.body, block.language, block.kind) = (sent.name, sent.body, sent.language, sent.kind);
    (block.is_default, block.position) = (sent.is_default, sent.position);
    only_default(&mut change, &block).await?;
    let reply = Reply::json(&block)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

async fn delete_text(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let block = block(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_offers_text_block WHERE id = $1").bind(&block.id).execute(change.db()).await?;
    Ok(change.done(Reply::empty(), SILENT.0, SILENT.1))
}
