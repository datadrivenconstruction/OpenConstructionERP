//! Writes to a whole bill: its named variables and the numbering of its lines.

use std::collections::{HashMap, HashSet};

use http::StatusCode;
use oe_core::{
    Change, Ctx, Fields, Input, Principal, Refusal, Reply, Stop, Written,
    body::{flag, one_of, text, whole},
    json::dumps,
    num::{float_of, sure},
    stored,
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;

use crate::{access, guard::writable, money::shown, write::done};

const MAX_VARIABLES: usize = 50;

pub(crate) struct Variable {
    name: String,
    kind: String,
    value: Option<Value>,
    description: Option<String>,
}

/// An upper-case name of at most 32 characters that starts with a letter, with or without its `$`.
fn variable_name(raw: &str) -> Option<String> {
    let name = py_strip(raw.strip_prefix('$').unwrap_or(raw));
    let tail = |c: u8| c.is_ascii_uppercase() || c.is_ascii_digit() || c == b'_';
    let fits = name.len() <= 32 && name.bytes().next().is_some_and(|c| c.is_ascii_uppercase());
    (fits && name.bytes().all(tail)).then(|| name.to_owned())
}

impl Input for Variable {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let any = || text(0, usize::MAX);
        let scalar = |value: &Value| (value.is_string() || value.is_number()).then(|| value.clone());
        Ok(Self {
            name: fields
                .get("name", any())?
                .required()
                .map(|name| variable_name(&name))?
                .ok_or(Stop::Forward("a variable name Python refuses"))?,
            kind: fields.get("type", one_of(&["number", "text", "date"]))?.required()?,
            value: fields.get("value", scalar)?.optional(),
            description: fields.get("description", any())?.optional().filter(|text| !text.is_empty()),
        })
    }
}

/// The value as the declared type stores it.
fn coerced(kind: &str, value: Option<Value>) -> Result<Value, Stop> {
    const WORDED: Stop = Stop::Forward("a value Python judges");
    let Some(value) = value.filter(|value| value.as_str() != Some("")) else { return Ok(Value::Null) };
    if kind != "number" {
        return Ok(Value::from(shown(&value)?.into_owned()));
    }
    let number = match &value {
        Value::String(text) => float_of(text)?,
        value => value.as_f64(),
    };
    Ok(Value::from(sure(number.ok_or(WORDED)?)?))
}

#[derive(Serialize)]
struct Stored {
    name: String,
    r#type: String,
    value: Value,
    description: Option<String>,
}

fn refused(detail: String) -> Stop {
    Refusal::new(StatusCode::BAD_REQUEST, detail).into()
}

pub(crate) async fn replace_variables(
    ctx: Ctx,
    user: Principal,
    sent: Vec<Variable>,
    mut change: Change,
) -> Result<Written, Stop> {
    const ODD: Stop = Stop::Forward("stored facts of a bill that Python may read otherwise");
    let bill = access::bill(&ctx, &user).await?;
    writable(&mut change, bill).await?;
    if sent.len() > MAX_VARIABLES {
        return Err(refused(format!("Too many variables ({} > {MAX_VARIABLES})", sent.len())));
    }
    let mut seen = HashSet::new();
    let mut rows = Vec::new();
    for variable in sent {
        if !seen.insert(variable.name.clone()) {
            return Err(refused(format!("Duplicate variable name: ${}", variable.name)));
        }
        rows.push(Stored {
            value: coerced(&variable.kind, variable.value)?,
            name: variable.name,
            r#type: variable.kind,
            description: variable.description,
        });
    }
    let held: String = sqlx::query_scalar("SELECT COALESCE(metadata::text, '{}') FROM oe_boq_boq WHERE id = $1")
        .bind(bill)
        .fetch_one(change.db())
        .await?;
    let metadata = serde_json::from_str::<Value>(&held).ok().filter(stored::alike);
    let Some(Value::Object(mut metadata)) = metadata else { return Err(ODD) };
    metadata.insert("variables".to_owned(), serde_json::to_value(&rows).map_err(|_| ODD)?);
    sqlx::query("UPDATE oe_boq_boq SET metadata = $2::text::json, updated_at = clock_timestamp() WHERE id = $1")
        .bind(bill)
        .bind(dumps(&Value::Object(metadata)))
        .execute(change.db())
        .await?;
    done(change, Reply::json(&rows)?)
}

pub(crate) struct Numbering {
    scheme: String,
    pad: bool,
    start: i64,
    step: i64,
}

impl Input for Numbering {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const SCHEMES: [&str; 5] = ["gap10", "gap100", "sequential", "dotted", "custom"];
        let small = || whole(-1_000_000, 1_000_000);
        Ok(Self {
            scheme: fields.get("scheme", one_of(&SCHEMES))?.or("gap10".to_owned())?,
            pad: fields.get("pad", flag)?.or(true)?,
            start: fields.get("start", small())?.or(10)?,
            step: fields.get("step", small())?.or(10)?,
        })
    }
}

impl Numbering {
    /// The number of the `at`-th line under one parent, the first is 1.
    fn value(&self, at: i64) -> i64 {
        match self.scheme.as_str() {
            "custom" => self.start.max(0) + (at - 1) * self.step.max(1),
            "gap100" => at * 100,
            "gap10" => at * 10,
            _ => at,
        }
    }

    fn section(&self, at: i64) -> String {
        if self.pad { format!("{at:02}") } else { at.to_string() }
    }

    fn under(&self, parent: &str, value: i64) -> String {
        match self.scheme.as_str() {
            "dotted" | "custom" => format!("{parent}.{value}"),
            "gap100" => format!("{parent}.{value:03}"),
            _ => format!("{parent}.{value:02}"),
        }
    }

    fn top(&self, value: i64) -> String {
        match self.scheme.as_str() {
            "dotted" | "custom" => value.to_string(),
            "gap10" | "gap100" => format!("{value:04}"),
            _ => format!("{value:02}"),
        }
    }
}

#[derive(sqlx::FromRow)]
struct Numbered {
    id: String,
    parent_id: Option<String>,
    ordinal: String,
    unit: String,
    sort_order: i32,
}

type Tree = HashMap<Option<String>, Vec<Numbered>>;

/// Give every line under `parent` its number, depth first.
fn number(
    how: &Numbering,
    tree: &mut Tree,
    parent: Option<(&str, &str)>,
    sections: &mut i64,
    depth: usize,
    out: &mut Vec<(String, String)>,
) -> Result<(), Stop> {
    if depth > 100 {
        return Err(Stop::Forward("a bill nested deeper than is walked here"));
    }
    let mut leaves = 0;
    for child in tree.remove(&parent.map(|(id, _)| id.to_owned())).unwrap_or_default() {
        let unit = py_strip(&child.unit).to_lowercase();
        let ordinal = if (unit.is_empty() || unit == "section") && parent.is_none() {
            *sections += 1;
            how.section(*sections)
        } else {
            leaves += 1;
            let value = how.value(leaves);
            match parent {
                // A child of a line without a number is written as one at the top.
                Some((_, above)) if unit.is_empty() || unit == "section" || !above.is_empty() => {
                    how.under(above, value)
                }
                _ => how.top(value),
            }
        };
        out.push((child.id.clone(), ordinal.clone()));
        number(how, tree, Some((&child.id, &ordinal)), sections, depth + 1, out)?;
    }
    Ok(())
}

#[derive(Serialize)]
struct Renumbered {
    renumbered: usize,
    scheme: String,
}

pub(crate) async fn renumber(ctx: Ctx, user: Principal, how: Numbering, mut change: Change) -> Result<Written, Stop> {
    let bill = access::bill(&ctx, &user).await?;
    writable(&mut change, bill).await?;
    let indexed: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_boq_markup WHERE boq_id = $1 AND is_active \
         AND lower(markup_type) = 'escalation')",
    )
    .bind(bill)
    .fetch_one(change.db())
    .await?;
    if indexed {
        return Err(Stop::Forward("a markup line that follows a cost index"));
    }
    let mut lines: Vec<Numbered> = sqlx::query_as(
        "SELECT id, parent_id, ordinal, unit, sort_order FROM oe_boq_position WHERE boq_id = $1 \
         ORDER BY sort_order, ordinal",
    )
    .bind(bill)
    .fetch_all(change.db())
    .await?;
    // Python compares the numbers by code point, the database by its collation.
    lines.sort_by(|a, b| (a.sort_order, &a.ordinal).cmp(&(b.sort_order, &b.ordinal)));
    let mut tree = Tree::new();
    for line in lines {
        tree.entry(line.parent_id.clone()).or_default().push(line);
    }
    let mut out = Vec::new();
    number(&how, &mut tree, None, &mut 0, 0, &mut out)?;
    let (ids, ordinals): (Vec<String>, Vec<String>) = out.into_iter().unzip();
    sqlx::query(
        "UPDATE oe_boq_position p SET ordinal = n.ordinal, updated_at = clock_timestamp() \
         FROM UNNEST($1::text[], $2::text[]) AS n(id, ordinal) WHERE p.id = n.id",
    )
    .bind(&ids)
    .bind(&ordinals)
    .execute(change.db())
    .await?;
    done(change, Reply::json(&Renumbered { renumbered: ids.len(), scheme: how.scheme })?)
}
