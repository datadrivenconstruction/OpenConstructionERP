//! Saving, checking and removing the overrides of letters. What Python refuses is left to Python, which words the refusal.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    ask, body, new_id, projects,
};
use serde::Deserialize;

use super::{Issue, LETTERS, Letter, Resolved, SCOPE, Text, check, language_of};

const REFUSED: Stop = Stop::Forward("Python words this refusal");

pub(crate) fn routes(module: Module) -> Module {
    let of = Access::NoProject {
        permission: Some("letter_templates.edit"),
        reason: "a letter belongs to no project, and the handler checks the one that is asked for",
    };
    let checked = Access::NoProject { permission: Some("letter_templates.read"), reason: "nothing is read or kept" };
    module
        .write("reset_template", Method::DELETE, "/api/v1/letter-templates/{key}", of, State::On, delete)
        .write_body("save_template", Method::PUT, "/api/v1/letter-templates/{key}", of, State::On, save)
        .write_body(
            "validate_template",
            Method::POST,
            "/api/v1/letter-templates/{key}/validate",
            checked,
            State::On,
            validate,
        )
}

/// `LetterTextIn`
fn text_of(fields: &Fields) -> Result<Text, Stop> {
    let read = |name, most| fields.get(name, body::text(0, most))?.or(String::new());
    Ok(Text {
        subject: read("subject", 500)?,
        heading: read("heading", 500)?,
        body: read("body", 20_000)?,
        closing: read("closing", 500)?,
    })
}

struct Checked(Text);

impl Input for Checked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        text_of(fields).map(Self)
    }
}

struct Sent {
    text: Text,
    language: String,
    project: Option<String>,
}

impl Input for Sent {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            text: text_of(fields)?,
            language: fields.get("language", body::text(2, 10))?.required()?,
            project: fields.get("project_id", body::id)?.optional(),
        })
    }
}

fn letter_of(ctx: &Ctx) -> Result<&'static Letter, Stop> {
    let key = ctx.word("key")?;
    LETTERS.iter().find(|letter| letter.key == key).ok_or(REFUSED)
}

async fn validate(ctx: Ctx, _: Principal, sent: Checked, change: Change) -> Result<Written, Stop> {
    let issues: Vec<Issue> = check(letter_of(&ctx)?, &sent.0);
    let history = History::Silent("a check keeps nothing");
    Ok(change.done(Reply::json(&issues)?, history, Events::Silent("and publishes nothing")))
}

#[derive(sqlx::FromRow)]
struct Stored {
    id: String,
    #[sqlx(flatten)]
    text: Text,
    updated_by: Option<String>,
}

async fn save(ctx: Ctx, user: Principal, sent: Sent, mut change: Change) -> Result<Written, Stop> {
    let project = sent.project.as_deref();
    if let Some(project) = project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let letter = letter_of(&ctx)?;
    let language = language_of(letter, Some(&sent.language));
    let asked = sent.language.trim().to_lowercase();
    if language != asked.split('-').next().unwrap_or_default() {
        return Err(REFUSED);
    }
    if check(letter, &sent.text).iter().any(|issue| issue.severity == "error") {
        return Err(REFUSED);
    }
    // A published document template is the company's wording and comes before a company override.
    let (_, is_published): (Option<String>, bool) =
        sqlx::query_as(SCOPE).bind(&letter.key).bind(project).fetch_one(&ctx.pool).await?;
    if is_published && project.is_none() {
        return Err(Stop::Forward("a published document template"));
    }
    let row: Option<Stored> = sqlx::query_as(
        "SELECT id::text AS id, subject, heading, body, closing, updated_by FROM oe_letter_templates_override \
         WHERE template_key = $1 AND language = $2 AND project_id IS NOT DISTINCT FROM $3 \
         ORDER BY updated_at DESC LIMIT 1 FOR UPDATE",
    )
    .bind(&letter.key)
    .bind(&language)
    .bind(project)
    .fetch_optional(change.db())
    .await?;
    let text = sent.text.clone();
    match row {
        Some(row) => {
            let mut update = Update::new("oe_letter_templates_override");
            update.set("subject", &row.text.subject, text.subject);
            update.set("heading", &row.text.heading, text.heading);
            update.set("body", &row.text.body, text.body);
            update.set("closing", &row.text.closing, text.closing);
            update.set("updated_by", &row.updated_by, Some(user.id.as_str().to_owned()));
            update.run(&row.id, change.db()).await?;
        }
        None => {
            sqlx::query(
                "INSERT INTO oe_letter_templates_override (id, created_at, updated_at, template_key, language, \
                 project_id, subject, heading, body, closing, updated_by) \
                 VALUES ($1, clock_timestamp(), clock_timestamp(), $2, $3, $4, $5, $6, $7, $8, $9)",
            )
            .bind(new_id())
            .bind(&letter.key)
            .bind(&language)
            .bind(project)
            .bind(text.subject)
            .bind(text.heading)
            .bind(text.body)
            .bind(text.closing)
            .bind(user.id.as_str())
            .execute(change.db())
            .await?;
        }
    }
    let default = Text::deserialize(&letter.defaults[&language]).map_err(|_| Stop::Forward("no shipped text"))?;
    let reply = Reply::json(&Resolved {
        key: &letter.key,
        module: &letter.module,
        kind: &letter.kind,
        issues: check(letter, &sent.text),
        language,
        source: if project.is_some() { "project" } else { "company" },
        text: sent.text,
        default,
        placeholders: &letter.placeholders,
    })?;
    let history = History::Silent("Python keeps no history of this");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let language = ask::required(ctx.query("language"))?;
    let project = ask::id(&ctx, "project_id")?;
    if let Some(project) = project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let removed = sqlx::query(
        "DELETE FROM oe_letter_templates_override WHERE template_key = $1 AND language = $2 \
         AND project_id IS NOT DISTINCT FROM $3",
    )
    .bind(ctx.word("key")?)
    .bind(language)
    .bind(project)
    .execute(change.db())
    .await?;
    // With nothing stored under these very words, Python decides what the key and the language mean.
    if removed.rows_affected() == 0 {
        return Err(REFUSED);
    }
    let history = History::Silent("Python keeps no history of this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("nor does it publish an event")))
}
