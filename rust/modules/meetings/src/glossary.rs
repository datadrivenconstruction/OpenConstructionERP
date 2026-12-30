//! The glossary of a project's meetings: a term is added, changed and removed. No history and no events.

use std::collections::HashSet;

use http::StatusCode;
use oe_core::{
    body::{list, one_of, stripped, text},
    json, moment, new_id, projects,
    stored::{failed, Id, Stored},
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
};
use serde::Serialize;

const KINDS: [&str; 6] = ["person", "company", "abbreviation", "term", "boq", "place"];
const TABLE: &str = "oe_meetings_glossary_term";
const UNUSABLE: &str = "The term is not usable";
const TAKEN: &str = "This term is already in the glossary";

#[derive(Serialize, sqlx::FromRow)]
struct Term {
    id: Id,
    project_id: Id,
    term: String,
    kind: String,
    expansion: Option<String>,
    aliases: Stored<Vec<String>>,
    source: String,
    contact_id: Option<String>,
    created_at: String,
}

/// Letters that fold as Python folds them. Of any other text Python makes the key itself.
fn known(text: &str) -> Result<(), Stop> {
    let plain = |c| matches!(c, ' '..='~' | '\t' | '\n' | '\r' | 'À'..='ÿ' | 'Ё' | 'ё' | 'А'..='я');
    if text.chars().all(plain) {
        Ok(())
    } else {
        Err(Stop::Forward("letters that Python folds"))
    }
}

fn key(term: &str) -> String {
    let folded = term.to_lowercase().replace('ß', "ss");
    folded.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(200).collect()
}

/// The term as it is kept, or nothing when it cannot be an entry.
fn clean(term: &str) -> String {
    let text = term.split_whitespace().collect::<Vec<_>>().join(" ");
    let number = |text: &str| {
        let mut rest = text.chars().filter(|c| !matches!(c, '.' | ' ')).peekable();
        rest.peek().is_some() && rest.all(|c| c.is_ascii_digit())
    };
    if (2..=120).contains(&text.chars().count()) && !number(&text) {
        text
    } else {
        String::new()
    }
}

fn aliases(sent: &[String], term: &str) -> Vec<String> {
    let own = key(term);
    let mut seen = HashSet::new();
    let cleaned = sent.iter().map(|item| clean(item)).filter(|text| !text.is_empty());
    cleaned.filter(|text| key(text) != own && seen.insert(key(text))).take(20).collect()
}

/// What is sent of a term. A `null` changes nothing, as a field that is missing.
pub struct Sent {
    term: Option<String>,
    kind: Option<String>,
    expansion: Option<String>,
    aliases: Option<Vec<String>>,
}

impl Input for Sent {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let sent = Self {
            term: fields.get("term", stripped(2, 120))?.optional(),
            kind: fields.get("kind", one_of(&KINDS))?.optional(),
            expansion: fields.get("expansion", stripped(0, 500))?.optional(),
            aliases: fields.get("aliases", list(0, 20, text(0, usize::MAX)))?.optional(),
        };
        for text in sent.term.iter().chain(sent.aliases.iter().flatten()) {
            known(text)?;
        }
        Ok(sent)
    }
}

pub struct New(Sent);

impl Input for New {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.get("term", stripped(2, 120))?.required()?;
        // Only a field that is left out has a default. A `null` is refused.
        fields.get("kind", one_of(&KINDS))?.or(String::new())?;
        fields.get("aliases", list(0, 20, text(0, usize::MAX)))?.or(Vec::new())?;
        Sent::read(ctx, fields).map(Self)
    }
}

fn refused(status: StatusCode, detail: &str) -> Stop {
    Refusal::new(status, detail).into()
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python writes none for the glossary");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

/// The id of the term of the project that has this key.
async fn holder(change: &mut Change, project: &str, key: &str) -> Result<Option<String>, Stop> {
    let sql = "SELECT id FROM oe_meetings_glossary_term WHERE project_id = $1 AND term_key = $2";
    Ok(sqlx::query_scalar(sql).bind(project).bind(key).fetch_optional(change.db()).await?)
}

pub async fn create(ctx: Ctx, user: Principal, New(sent): New, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let term = clean(sent.term.as_deref().unwrap_or_default());
    if term.is_empty() {
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, UNUSABLE));
    }
    let folded = key(&term);
    if holder(&mut change, &project, &folded).await?.is_some() {
        return Err(refused(StatusCode::CONFLICT, TAKEN));
    }
    let entry = Term {
        id: Id(new_id()),
        project_id: Id(project),
        aliases: Stored(aliases(sent.aliases.as_deref().unwrap_or_default(), &term)),
        term,
        kind: sent.kind.unwrap_or_else(|| "term".into()),
        expansion: sent.expansion.filter(|text| !text.is_empty()),
        source: "manual".into(),
        contact_id: None,
        created_at: String::new(),
    };
    let sql = concat!(
        "INSERT INTO oe_meetings_glossary_term (id, created_at, updated_at, project_id, term, term_key, kind, ",
        "expansion, aliases, source, created_by) SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::json, $8, $9 ",
        "FROM clock_timestamp() t RETURNING ",
        moment!("created_at")
    );
    let created_at = sqlx::query_scalar(sql)
        .bind(&entry.id.0)
        .bind(&entry.project_id.0)
        .bind(&entry.term)
        .bind(&folded)
        .bind(&entry.kind)
        .bind(&entry.expansion)
        .bind(json::dumps(&serde_json::json!(entry.aliases.0)))
        .bind(&entry.source)
        .bind(&user.id)
        .fetch_one(change.db())
        .await?;
    let reply = Reply::json(&Term { created_at, ..entry })?.created();
    Ok(done(change, reply))
}

/// The term in the path, if the user may open its project. It stays locked until the change is done.
async fn locked(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Term, Stop> {
    let sql = concat!(
        "SELECT id, project_id, term, kind, expansion, aliases::text AS aliases, source, contact_id, ",
        moment!("created_at"),
        " AS created_at FROM oe_meetings_glossary_term WHERE id = $1 FOR UPDATE"
    );
    let entry: Term = sqlx::query_as(sql)
        .bind(ctx.id("term_id")?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(|| refused(StatusCode::NOT_FOUND, "Glossary term not found"))?;
    projects::check(&ctx.pool, &entry.project_id.0, user, Rule::Shared).await?;
    Ok(entry)
}

pub async fn update(ctx: Ctx, user: Principal, sent: Sent, mut change: Change) -> Result<Written, Stop> {
    let mut entry = locked(&ctx, &user, &mut change).await?;
    let mut update = Update::new(TABLE);
    if let Some(term) = sent.term {
        let term = clean(&term);
        if term.is_empty() {
            return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, UNUSABLE));
        }
        let folded = key(&term);
        if holder(&mut change, &entry.project_id.0, &folded).await?.is_some_and(|other| other != entry.id.0) {
            return Err(refused(StatusCode::CONFLICT, TAKEN));
        }
        // The key follows the term; a row whose key differs from its term is Python's to mend.
        if term != entry.term {
            update.put("term", term.clone(), "");
            update.put("term_key", folded, "");
            entry.term = term;
        }
    }
    if let Some(kind) = sent.kind {
        update.set("kind", &entry.kind, kind.clone());
        entry.kind = kind;
    }
    if let Some(expansion) = sent.expansion {
        let expansion = Some(expansion).filter(|text| !text.is_empty());
        update.set("expansion", &entry.expansion, expansion.clone());
        entry.expansion = expansion;
    }
    if let Some(new) = sent.aliases {
        let new = aliases(&new, &entry.term);
        if new != entry.aliases.0 {
            update.put("aliases", json::dumps(&serde_json::json!(new)), "::text::json");
            entry.aliases = Stored(new);
        }
    }
    update.run(&entry.id.0, change.db()).await?;
    let reply = Reply::json(&entry)?;
    Ok(done(change, reply))
}

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let entry = locked(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_meetings_glossary_term WHERE id = $1").bind(&entry.id.0).execute(change.db()).await?;
    Ok(done(change, Reply::empty()))
}
