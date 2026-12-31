//! The rules of a project as an agent reads them, as many as its budget has room for.

use std::{cmp::Reverse, collections::HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    json::truthy,
    stored::{Record, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;

const MOST: u64 = 1_500;
const HEADER: &str = "# Project rules (project skills)\n\
    These are the agreed rules of this project. Apply them, cite the rule key when you rely on one, and never \
    invent a rule that is not listed. Use the tool list_project_rules for the full text.";
const NOT_SHOWN: &str = "Not shown here (call list_project_rules with the key): ";
const ODD: Stop = Stop::Forward("an example or a tag in a shape only Python writes out");

#[derive(sqlx::FromRow)]
struct Skill {
    key: String,
    kind: String,
    title: String,
    rule: Stored<Option<Record>>,
    instructions: String,
    examples: Stored<Option<Vec<Value>>>,
    tags: Stored<Option<Vec<Value>>>,
    priority: i32,
    version: i32,
}

#[derive(Serialize)]
struct Context {
    budget_tokens: u64,
    estimated_tokens: u64,
    context: String,
}

pub struct Asked<'a> {
    question: &'a str,
    cap: u64,
}

impl<'a> Asked<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let question = ask::text(ctx, "q", 0, 2_000)?.unwrap_or_default();
        let cap = ask::whole(ctx, "max_total_tokens", 500, 200_000)?.unwrap_or(8_000);
        Ok(Self { question, cap: cap.unsigned_abs() })
    }
}

/// A high guess: four characters a token, two beyond ASCII.
fn tokens(text: &str) -> u64 {
    let quarters: u64 = text.chars().map(|char| if char.is_ascii() { 1 } else { 2 }).sum();
    quarters.div_ceil(4)
}

/// The words of more than two characters.
fn words(text: &str) -> Result<HashSet<String>, Stop> {
    if !text.is_ascii() {
        return Err(Stop::Forward("words beyond ASCII are taken apart in Python"));
    }
    let lower = text.to_ascii_lowercase();
    let found = lower.split(|char: char| !char.is_ascii_alphanumeric() && char != '_');
    Ok(found.filter(|word| word.len() > 2).map(str::to_owned).collect())
}

fn written(value: &Value) -> Result<String, Stop> {
    match value {
        Value::String(text) => Ok(text.clone()),
        Value::Number(number) if !number.is_f64() => Ok(number.to_string()),
        _ => Err(ODD),
    }
}

impl Skill {
    fn shared_words(&self, asked: &HashSet<String>) -> Result<usize, Stop> {
        if asked.is_empty() {
            return Ok(0);
        }
        let mut own = words(&[&*self.key, &*self.kind, &*self.title, &*self.instructions].join(" "))?;
        for tag in self.tags.0.iter().flatten() {
            own.extend(words(&written(tag)?)?);
        }
        Ok(asked.intersection(&own).count())
    }

    fn text(&self) -> Result<String, Stop> {
        let title = if self.title.is_empty() { &self.key } else { &self.title };
        let mut lines = vec![format!("## {title} [{} v{}]", self.key, self.version)];
        if !self.instructions.is_empty() {
            lines.push(py_strip(&self.instructions).to_owned());
        }
        if let Some(rule) = self.rule.0.as_ref().filter(|rule| !rule.is_empty()) {
            let rule = serde_json::to_string(rule).map_err(|_| ODD)?;
            lines.push(format!("Rule: {rule}"));
        }
        for example in self.examples.0.iter().flatten().take(4) {
            let Some(value) = example.get("value").filter(|value| truthy(value)) else { continue };
            let mark = if example.get("valid").is_none_or(truthy) { "valid" } else { "invalid" };
            let note = match example.get("note").filter(|note| truthy(note)) {
                Some(note) => format!(" ({})", written(note)?),
                None => String::new(),
            };
            lines.push(format!("Example, {mark}: {}{note}", written(value)?));
        }
        Ok(lines.join("\n"))
    }
}

/// The skills by the words they share with the question, then by priority. Those that find no room
/// are named by key, and the room for all keys is kept free first.
fn rendered(mut skills: Vec<Skill>, question: &str, budget: u64) -> Result<String, Stop> {
    if skills.is_empty() {
        return Ok(String::new());
    }
    let asked = words(question)?;
    let mut ranked = Vec::with_capacity(skills.len());
    for skill in skills.drain(..) {
        ranked.push((skill.shared_words(&asked)?, skill));
    }
    ranked.sort_by_key(|(shared, skill)| Reverse((*shared, skill.priority)));
    let keys: Vec<&str> = ranked.iter().map(|(_, skill)| skill.key.as_str()).collect();
    let mut used = tokens(HEADER) + tokens(&format!("{NOT_SHOWN}{}", keys.join(", "))) + 2;
    if used > budget {
        return Ok(String::new());
    }
    let mut blocks = vec![HEADER.to_owned()];
    let mut left_out: Vec<&str> = Vec::new();
    for (_, skill) in &ranked {
        let text = skill.text()?;
        let cost = tokens(&text) + 1;
        if used + cost <= budget {
            blocks.push(text);
            used += cost;
        } else {
            left_out.push(&skill.key);
        }
    }
    if !left_out.is_empty() {
        blocks.push(format!("{NOT_SHOWN}{}", left_out.join(", ")));
    }
    Ok(blocks.join("\n\n"))
}

pub async fn read(ctx: Ctx, _: Principal) -> Outcome {
    let asked = Asked::read(&ctx)?;
    let skills: Vec<Skill> = sqlx::query_as(
        "SELECT t.key, t.kind, t.title, t.rule::text AS rule, t.instructions, t.examples::text AS examples, \
         t.tags::text AS tags, t.priority, t.version FROM oe_project_skills_skill t \
         WHERE t.project_id = $1 AND t.is_active IS TRUE ORDER BY t.priority DESC, t.key",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let budget_tokens = MOST.min(asked.cap / 5);
    let context = rendered(skills, asked.question, budget_tokens)?;
    Reply::json(&Context { budget_tokens, estimated_tokens: tokens(&context), context })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn skill(key: &str, priority: i32, instructions: &str) -> Skill {
        Skill {
            key: key.into(),
            kind: "naming".into(),
            title: String::new(),
            rule: Stored(None),
            instructions: instructions.into(),
            examples: Stored(Some(vec![json!({"value": "A-1", "valid": false, "note": "short"}), json!("loose")])),
            tags: Stored(None),
            priority,
            version: 3,
        }
    }

    #[test]
    fn the_question_goes_before_the_priority() {
        let both = || vec![skill("sheets", 90, "Every sheet"), skill("files", 10, " Name of a drawing ")];
        let place = |question: &str, key: &str| {
            rendered(both(), question, MOST).ok().and_then(|text| text.find(&format!("[{key} v3]")))
        };
        assert!(place("", "sheets") < place("", "files"));
        assert!(place("which Drawing", "files") < place("which Drawing", "sheets"));
        assert!(rendered(both(), "größe", MOST).is_err());
    }

    #[test]
    fn a_skill_is_written_out() {
        let text = skill("files", 10, " Name ").text().unwrap_or_default();
        assert_eq!(text, "## files [files v3]\nName\nExample, invalid: A-1 (short)");
    }

    #[test]
    fn what_finds_no_room_is_named() {
        let long = "x".repeat(8_000);
        let text = rendered(vec![skill("long", 90, &long), skill("files", 10, "Name")], "", MOST).unwrap_or_default();
        assert!(text.ends_with("(call list_project_rules with the key): long"));
        assert_eq!(tokens("äb"), 1);
    }
}
