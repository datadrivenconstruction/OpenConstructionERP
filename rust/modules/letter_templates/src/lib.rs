//! The letters a company may word itself, and the text one of them uses now. Saving, checking
//! and previewing a text stay in Python, and so does a letter with a published document template.

use std::sync::LazyLock;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, projects, stored::failed, text::py_strip,
};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

/// A copy of what `letter_texts.py` registers, in the order Python lists it. A test compares it.
static LETTERS: LazyLock<Vec<Letter>> =
    LazyLock::new(|| serde_json::from_str(include_str!("../letters.json")).expect("valid letters"));

#[derive(Deserialize)]
struct Letter {
    key: String,
    module: String,
    kind: String,
    default_language: String,
    placeholders: Vec<Placeholder>,
    /// A text for each language, in Python's order.
    defaults: Map<String, Value>,
}

#[derive(Deserialize, Serialize)]
struct Placeholder {
    name: String,
    sample: String,
    required: bool,
}

#[derive(Debug, Default, Clone, PartialEq, Deserialize, Serialize, sqlx::FromRow)]
struct Text {
    subject: String,
    heading: String,
    body: String,
    closing: String,
}

impl Text {
    fn fields(&self) -> [(&'static str, &str); 4] {
        [("subject", &self.subject), ("heading", &self.heading), ("body", &self.body), ("closing", &self.closing)]
    }
}

mod write;

#[must_use]
pub fn module() -> Module {
    let permission = "letter_templates.read";
    let by_key = Access::NoProject {
        permission: Some(permission),
        reason: "a letter belongs to no project, and the handler checks the one that is asked for",
    };
    let module = Module::new("letter_templates")
        .get("list", "/api/v1/letter-templates/", Access::Permission(permission), State::On, list)
        .get("detail", "/api/v1/letter-templates/{key}", by_key, State::On, detail);
    write::routes(module)
}

#[derive(Serialize)]
struct Summary {
    key: &'static str,
    module: &'static str,
    kind: &'static str,
    languages: Vec<&'static str>,
    customised_languages: Vec<String>,
}

#[derive(Serialize)]
struct Page {
    items: Vec<Summary>,
    total: usize,
    offset: usize,
    limit: usize,
}

async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let changed: Vec<(String, String)> =
        sqlx::query_as("SELECT template_key, language FROM oe_letter_templates_override WHERE project_id IS NULL")
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    let items: Vec<Summary> = LETTERS
        .iter()
        .map(|letter| {
            let of_letter = changed.iter().filter(|(key, _)| *key == letter.key);
            let mut customised: Vec<String> = of_letter.map(|(_, language)| language.clone()).collect();
            customised.sort();
            Summary {
                key: &letter.key,
                module: &letter.module,
                kind: &letter.kind,
                languages: letter.defaults.keys().map(String::as_str).collect(),
                customised_languages: customised,
            }
        })
        .collect();
    Reply::json(&Page { total: items.len(), offset: 0, limit: items.len().max(1), items })
}

#[derive(Debug, PartialEq, Serialize)]
struct Issue {
    code: &'static str,
    severity: &'static str,
    field: &'static str,
    placeholder: String,
}

#[derive(Serialize)]
struct Resolved {
    key: &'static str,
    module: &'static str,
    kind: &'static str,
    language: String,
    source: &'static str,
    text: Text,
    default: Text,
    placeholders: &'static [Placeholder],
    issues: Vec<Issue>,
}

/// The language of the letter: `de` for `de-AT` or `DE`, its default for one it does not have.
fn language_of(letter: &Letter, asked: Option<&str>) -> String {
    let asked = py_strip(asked.unwrap_or_default()).to_lowercase();
    let primary = asked.split(['-', '_']).next().unwrap_or_default();
    if letter.defaults.contains_key(primary) { primary.to_owned() } else { letter.default_language.clone() }
}

/// The names in `{braces}`, in order and once each.
fn placeholders_in(text: &str) -> Vec<&str> {
    let is_name = |name: &str| {
        name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
            && name.bytes().next().is_some_and(|b| !b.is_ascii_digit())
    };
    let mut found: Vec<&str> = Vec::new();
    for part in text.split('{').skip(1) {
        if let Some((name, _)) = part.split_once('}')
            && is_name(name)
            && !found.contains(&name)
        {
            found.push(name);
        }
    }
    found
}

fn check(letter: &Letter, text: &Text) -> Vec<Issue> {
    let issue = |code, severity, field, name: &str| Issue { code, severity, field, placeholder: name.to_owned() };
    let mut issues = Vec::new();
    if py_strip(&text.body).is_empty() {
        issues.push(issue("empty_body", "error", "body", ""));
    }
    let mut used = Vec::new();
    for (field, value) in text.fields() {
        for name in placeholders_in(value) {
            if !letter.placeholders.iter().any(|known| known.name == name) {
                issues.push(issue("unknown_placeholder", "error", field, name));
            }
            used.push(name);
        }
    }
    let missing = letter.placeholders.iter().filter(|known| known.required && !used.contains(&known.name.as_str()));
    issues.extend(missing.map(|known| issue("missing_required", "warning", "body", &known.name)));
    issues
}

const SCOPE: &str = "SELECT (SELECT locale FROM oe_projects_project WHERE id = $2), \
    EXISTS (SELECT 1 FROM oe_doc_templates_template t JOIN oe_doc_templates_version v \
    ON v.id = t.published_version_id WHERE t.kind = $1)";

/// The project's own text before the company's, and the newest of each.
const CHANGED: &str = "SELECT project_id IS NOT NULL AS own, updated_at::text AS updated, \
    subject, heading, body, closing FROM oe_letter_templates_override \
    WHERE template_key = $1 AND language = $2 AND (project_id IS NULL OR project_id = $3) \
    ORDER BY own DESC, updated_at DESC LIMIT 2";

#[derive(sqlx::FromRow)]
struct Changed {
    own: bool,
    updated: Option<String>,
    #[sqlx(flatten)]
    text: Text,
}

async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let key = ctx.word("key")?;
    let asked = ask::text(&ctx, "language", 0, 10)?;
    let project = ask::id(&ctx, "project_id")?;
    if let Some(project) = project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let letter = LETTERS.iter().find(|letter| letter.key == key).ok_or(Stop::Forward("an unknown letter"))?;
    let (locale, is_published): (Option<String>, bool) =
        sqlx::query_as(SCOPE).bind(key).bind(project).fetch_one(&ctx.pool).await.map_err(failed)?;
    if is_published {
        return Err(Stop::Forward("a published document template"));
    }
    let language = language_of(letter, asked.or(locale.as_deref()));
    let changed: Vec<Changed> =
        sqlx::query_as(CHANGED).bind(key).bind(&language).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    if let [first, second] = changed.as_slice()
        && first.own == second.own
        && first.updated == second.updated
    {
        return Err(Stop::Forward("two texts of one moment"));
    }
    let default = Text::deserialize(&letter.defaults[&language]).map_err(|_| Stop::Forward("no shipped text"))?;
    let (source, text) = match changed.into_iter().next() {
        Some(row) => (if row.own { "project" } else { "company" }, row.text),
        None => ("default", default.clone()),
    };
    if text.body.chars().count() > 20_000 {
        return Err(Stop::Forward("a stored text that Python refuses"));
    }
    Reply::json(&Resolved {
        key: &letter.key,
        module: &letter.module,
        kind: &letter.kind,
        issues: check(letter, &text),
        language,
        source,
        text,
        default,
        placeholders: &letter.placeholders,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_shipped_text_is_sound() {
        for letter in LETTERS.iter() {
            assert!(letter.defaults.contains_key(&letter.default_language));
            for text in letter.defaults.values() {
                assert!(check(letter, &Text::deserialize(text).unwrap()).is_empty(), "{}", letter.key);
            }
        }
    }

    #[test]
    fn languages() {
        let letter = &LETTERS[0];
        for (asked, language) in
            [(None, "en"), (Some(""), "en"), (Some("de-AT"), "de"), (Some(" DE_at "), "de"), (Some("xx"), "en")]
        {
            assert_eq!(language_of(letter, asked), language, "{asked:?}");
        }
    }

    #[test]
    fn names_in_braces() {
        assert_eq!(placeholders_in("{a} {b_1}{a} {1c} {} { d} {{e}} {f"), ["a", "b_1", "e"]);
        assert_eq!(placeholders_in("{a{b}"), ["b"]);
    }
}
