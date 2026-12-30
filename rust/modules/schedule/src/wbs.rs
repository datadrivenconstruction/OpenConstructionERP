//! The next WBS code of a section, `schedule/wbs_numbering.py`.

use std::{
    cmp::Reverse,
    collections::{HashMap, HashSet},
};

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, ask, stored::failed, text::py_strip};
use serde::Serialize;
use sqlx::FromRow;

use crate::opened;

#[derive(FromRow)]
struct Row {
    id: String,
    parent_id: Option<String>,
    sort_order: i32,
    wbs_code: String,
}

/// A run of digits by its value, before any other text.
#[derive(PartialEq, Eq, PartialOrd, Ord)]
enum Chunk {
    Number(usize, String),
    Text(String),
}

fn natural(code: &str) -> Vec<Chunk> {
    let mut chunks = Vec::new();
    let mut rest = code;
    while let Some(first) = rest.chars().next() {
        let digits = first.is_ascii_digit();
        let end = rest.find(|c: char| c.is_ascii_digit() != digits).unwrap_or(rest.len());
        let (chunk, after) = rest.split_at(end);
        chunks.push(if digits {
            let value = chunk.trim_start_matches('0');
            Chunk::Number(value.len(), value.to_owned())
        } else {
            Chunk::Text(chunk.to_owned())
        });
        rest = after;
    }
    chunks
}

/// The code with its last number raised by one, in the width it had.
fn bump(code: &str) -> Option<String> {
    let head = code.trim_end_matches(|c: char| c.is_ascii_digit());
    let mut digits = code[head.len()..].as_bytes().to_vec();
    if digits.is_empty() || head.contains('\n') {
        return None;
    }
    let nines = digits.iter().rev().take_while(|digit| **digit == b'9').count();
    let kept = digits.len() - nines;
    digits[kept..].fill(b'0');
    if kept == 0 {
        digits.insert(0, b'1');
    } else {
        digits[kept - 1] += 1;
    }
    Some(format!("{head}{}", String::from_utf8(digits).ok()?))
}

/// The rows depth first, siblings in the order the lists show them. A cycle comes last.
fn tree_order(rows: &[Row], parents: &[Option<usize>]) -> Vec<usize> {
    let mut children: HashMap<Option<usize>, Vec<usize>> = HashMap::new();
    for (at, parent) in parents.iter().enumerate() {
        children.entry(*parent).or_default().push(at);
    }
    for siblings in children.values_mut() {
        siblings.sort_by_cached_key(|at| {
            let row = &rows[*at];
            (row.sort_order, natural(py_strip(&row.wbs_code)), row.id.clone())
        });
    }
    let mut roots = children.get(&None).cloned().unwrap_or_default();
    let mut all: Vec<usize> = (0..rows.len()).collect();
    all.sort_by_key(|at| (rows[*at].sort_order, &rows[*at].id));
    roots.extend(all);
    let (mut order, mut seen) = (Vec::with_capacity(rows.len()), HashSet::new());
    let mut stack: Vec<usize> = roots.into_iter().rev().collect();
    while let Some(at) = stack.pop() {
        if seen.insert(at) {
            order.push(at);
            stack.extend(children.get(&Some(at)).into_iter().flatten().rev());
        }
    }
    order
}

/// Every row's own code, or its place in the tree when it has none.
fn codes(rows: &[Row]) -> Vec<String> {
    let index: HashMap<&str, usize> = rows.iter().enumerate().map(|(at, row)| (row.id.as_str(), at)).collect();
    let parents: Vec<Option<usize>> = rows
        .iter()
        .enumerate()
        .map(|(at, row)| row.parent_id.as_deref().and_then(|id| index.get(id).copied()).filter(|parent| *parent != at))
        .collect();
    let mut codes: Vec<String> = vec![String::new(); rows.len()];
    let mut places: HashMap<Option<usize>, usize> = HashMap::new();
    for at in tree_order(rows, &parents) {
        let place = places.entry(parents[at]).or_default();
        *place += 1;
        let own = py_strip(&rows[at].wbs_code);
        let head = parents[at].map(|parent| codes[parent].clone()).unwrap_or_default();
        codes[at] = match (own, head.as_str()) {
            ("", "") => place.to_string(),
            ("", head) => format!("{head}.{place}"),
            _ => own.to_owned(),
        };
    }
    codes
}

fn suggest(parent: Option<&str>, rows: &[Row]) -> Result<String, Stop> {
    let codes = codes(rows);
    let prefix = parent.and_then(|id| rows.iter().position(|row| row.id == id)).map(|at| codes[at].as_str());
    if prefix == Some("") {
        return Ok(String::new());
    }
    let used: HashSet<&str> = rows.iter().map(|row| py_strip(&row.wbs_code)).collect();
    let mut numbered: Vec<&str> = rows
        .iter()
        .zip(&codes)
        .filter(|(row, code)| row.parent_id.as_deref() == parent && bump(code).is_some())
        .map(|(_, code)| code.as_str())
        .collect();
    if let Some(prefix) = prefix {
        let follows = |code: &&str| {
            code.strip_prefix(prefix)
                .is_some_and(|rest| !rest.is_empty() && !rest.starts_with(|c: char| c.is_ascii_digit()))
        };
        if numbered.iter().any(|code| follows(code)) {
            numbered.retain(|code| follows(code));
        }
    }
    // Of equal numbers Python takes the first, here "smallest reversed" does.
    let last = numbered.into_iter().min_by_key(|code| Reverse(natural(code)));
    let mut candidate = match (last, prefix) {
        (Some(last), _) => bump(last).unwrap_or_default(),
        (None, Some(prefix)) => format!("{prefix}.1"),
        (None, None) => "1".to_owned(),
    };
    for _ in 0..100_000 {
        if !used.contains(candidate.as_str()) {
            return Ok(candidate);
        }
        candidate = bump(&candidate).ok_or(Stop::Forward("a code without a number"))?;
    }
    Ok(String::new())
}

#[derive(Serialize)]
struct Suggestion {
    wbs_code: String,
}

pub async fn next_code(ctx: Ctx, user: Principal) -> Outcome {
    let schedule = ctx.id("schedule_id")?;
    let parent = ask::id(&ctx, "parent_id")?;
    opened(&ctx, &user, schedule).await?;
    let rows: Vec<Row> =
        sqlx::query_as("SELECT id, parent_id, sort_order, wbs_code FROM oe_schedule_activity WHERE schedule_id = $1")
            .bind(schedule)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    if parent.is_some_and(|parent| rows.iter().all(|row| row.id != parent)) {
        return Err(Stop::Forward("no such parent, which Python says"));
    }
    if rows.iter().any(|row| row.wbs_code.chars().any(|c| !c.is_ascii() && c.is_numeric())) {
        return Err(Stop::Forward("digits of another script"));
    }
    Reply::json(&Suggestion { wbs_code: suggest(parent, &rows)? })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rows(all: &[(&str, Option<&str>, &str)]) -> Vec<Row> {
        all.iter()
            .map(|(id, parent, code)| Row {
                id: (*id).into(),
                parent_id: parent.map(Into::into),
                sort_order: 0,
                wbs_code: (*code).into(),
            })
            .collect()
    }

    #[test]
    fn numbers_keep_their_width() {
        for (code, next) in [("1.9", "1.10"), ("01.009", "01.010"), ("A99", "A100"), ("7", "8")] {
            assert_eq!(bump(code).as_deref(), Some(next));
        }
        assert_eq!(bump("A"), None);
        assert!(natural("2.10") > natural("2.9") && natural("2") < natural("A"));
    }

    #[test]
    fn a_section_carries_on_its_numbers() {
        let all = rows(&[("a", None, "2"), ("b", Some("a"), "2.9"), ("c", Some("a"), "2.10"), ("d", None, "")]);
        assert_eq!(suggest(Some("a"), &all).unwrap(), "2.11");
        assert_eq!(suggest(Some("b"), &all).unwrap(), "2.9.1");
        // Without a code of its own the last row counts as the first, for it sorts before "2".
        assert_eq!(suggest(Some("d"), &all).unwrap(), "1.1");
        assert_eq!(suggest(None, &all).unwrap(), "3");
        assert_eq!(suggest(None, &[]).unwrap(), "1");
    }

    #[test]
    fn a_cycle_is_not_lost() {
        let all = rows(&[("a", Some("b"), ""), ("b", Some("a"), "")]);
        assert_eq!(codes(&all).len(), 2);
    }
}
