//! The next WBS code of a section, `schedule/wbs_numbering.py`.

use std::{
    cmp::Reverse,
    collections::{HashMap, HashSet},
};

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, ask, stored::failed, text::py_strip};
use serde::Serialize;
use sqlx::FromRow;

use crate::opened;

#[derive(Clone, FromRow)]
pub(crate) struct Row {
    id: String,
    parent_id: Option<String>,
    sort_order: i32,
    wbs_code: String,
}

pub(crate) const OUTLINE: &str =
    "SELECT id, parent_id, sort_order, wbs_code FROM oe_schedule_activity WHERE schedule_id = $1";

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

/// A code that ends in a number: what comes before it, and the number.
fn numbered(code: &str) -> Option<(&str, &str)> {
    let head = code.trim_end_matches(|c: char| c.is_ascii_digit());
    let digits = &code[head.len()..];
    (!digits.is_empty() && !head.contains('\n')).then_some((head, digits))
}

/// The code with its last number raised by one, in the width it had.
fn bump(code: &str) -> Option<String> {
    let (head, digits) = numbered(code)?;
    let mut digits = digits.as_bytes().to_vec();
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

/// Where the parent of every row is. One that is missing, or the row itself, counts as none.
fn parents(rows: &[Row]) -> Vec<Option<usize>> {
    let index: HashMap<&str, usize> = rows.iter().enumerate().map(|(at, row)| (row.id.as_str(), at)).collect();
    rows.iter()
        .enumerate()
        .map(|(at, row)| row.parent_id.as_deref().and_then(|id| index.get(id).copied()).filter(|parent| *parent != at))
        .collect()
}

/// Every row's own code, or its place in the tree when it has none.
fn codes(rows: &[Row]) -> Vec<String> {
    let parents = parents(rows);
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

pub(crate) fn suggest(parent: Option<&str>, rows: &[Row]) -> Result<String, Stop> {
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

/// A code with digits of another script, which Python counts as numbers.
pub(crate) fn foreign_digits(rows: &[Row]) -> bool {
    rows.iter().any(|row| row.wbs_code.chars().any(|c| !c.is_ascii() && c.is_numeric()))
}

/// `subtree_ids`: an activity and everything below it.
fn subtree(root: &str, rows: &[Row]) -> HashSet<String> {
    let mut children: HashMap<&str, Vec<&str>> = HashMap::new();
    for row in rows {
        if let Some(parent) = &row.parent_id {
            children.entry(parent).or_default().push(&row.id);
        }
    }
    let mut seen = HashSet::from([root.to_owned()]);
    let mut stack = vec![root];
    while let Some(at) = stack.pop() {
        for &child in children.get(at).into_iter().flatten() {
            if seen.insert(child.to_owned()) {
                stack.push(child);
            }
        }
    }
    seen
}

fn ordered(rows: &[Row]) -> Vec<String> {
    tree_order(rows, &parents(rows)).into_iter().map(|at| rows[at].id.clone()).collect()
}

/// Where an activity goes.
pub(crate) enum Place {
    Beside { target: String, after: bool },
    Under(String),
    Top,
}

/// What a move writes: the place in the order and the code, each where it changes.
pub(crate) struct Move {
    pub parent: Option<String>,
    pub orders: HashMap<String, i32>,
    pub codes: HashMap<String, String>,
}

/// `activity_move.plan_move`. Nothing when the activity stays where it is.
pub(crate) fn plan_move(activity: &str, rows: &[Row], place: &Place) -> Result<Option<Move>, Stop> {
    let find = |id: &str| rows.iter().find(|row| row.id == id);
    let moved = find(activity).ok_or(Stop::Forward("no such activity, which Python says"))?;
    let block = subtree(activity, rows);
    let parent = match place {
        Place::Beside { target, .. } => {
            let beside = find(target).ok_or(Stop::Forward("no such target, which Python says"))?;
            if block.contains(target) {
                return Err(Stop::Forward("a move beside itself, which Python refuses"));
            }
            beside.parent_id.clone().filter(|parent| parent != target && find(parent).is_some())
        }
        Place::Under(section) => {
            if find(section).is_none() || block.contains(section) {
                return Err(Stop::Forward("a section that cannot take the activity, which Python says"));
            }
            Some(section.clone())
        }
        Place::Top => None,
    };
    let mut planned = rows.to_vec();
    for row in &mut planned {
        if row.id == activity {
            row.parent_id.clone_from(&parent);
        }
    }
    let (inside, rest): (Vec<Row>, Vec<Row>) = planned.iter().cloned().partition(|row| block.contains(&row.id));
    let mut order = ordered(&rest);
    let mut piece = ordered(&inside);
    piece.sort_by_key(|id| id != activity);
    let behind = |section: &str, order: &[String]| {
        let section = subtree(section, &rest);
        order.iter().rposition(|id| section.contains(id)).map_or(order.len(), |last| last + 1)
    };
    let at = match (place, &parent) {
        (Place::Beside { target, after: false }, _) => {
            order.iter().position(|id| id == target).ok_or(Stop::Forward("a target out of the order"))?
        }
        (Place::Beside { target, after: true }, _) => behind(target, &order),
        (_, Some(section)) => behind(section, &order),
        (_, None) => order.len(),
    };
    order.splice(at..at, piece);
    if order == ordered(rows) && parent == moved.parent_id {
        return Ok(None);
    }
    let codes = moved_codes(moved, parent.as_deref(), &planned, &rest, &order)?;
    let current: HashMap<&str, i32> = rows.iter().map(|row| (row.id.as_str(), row.sort_order)).collect();
    let mut orders = HashMap::new();
    for (id, at) in order.into_iter().zip(0_i32..) {
        if current.get(id.as_str()) != Some(&at) {
            orders.insert(id, at);
        }
    }
    Ok(Some(Move { parent, orders, codes }))
}

/// Whether an activity of the outline has the id.
pub(crate) fn holds(rows: &[Row], id: &str) -> bool {
    rows.iter().any(|row| row.id == id)
}

/// Whether another activity already uses the code.
pub(crate) fn taken(rows: &[Row], code: &str) -> bool {
    let code = py_strip(code);
    !code.is_empty() && rows.iter().any(|row| py_strip(&row.wbs_code) == code)
}

/// The place of a new activity at the end of a section, and the rows that make room for it.
pub(crate) fn plan_new(section: &str, rows: &[Row]) -> (i32, HashMap<String, i32>) {
    let order = ordered(rows);
    let section = subtree(section, rows);
    let at = order.iter().rposition(|id| section.contains(id)).map_or(order.len(), |last| last + 1);
    let current: HashMap<&str, i32> = rows.iter().map(|row| (row.id.as_str(), row.sort_order)).collect();
    let places = order.iter().enumerate().map(|(place, id)| (id, place + usize::from(place >= at)));
    let changed = places.filter_map(|(id, place)| {
        let place = i32::try_from(place).ok()?;
        (current.get(id.as_str()) != Some(&place)).then(|| (id.clone(), place))
    });
    (i32::try_from(at).unwrap_or(i32::MAX), changed.collect())
}

/// Give the activity another code, and everything below it that starts with the old one.
fn retag(root: &str, new: &str, planned: &[Row], codes: &mut HashMap<String, String>) {
    let old = codes.get(root).cloned().unwrap_or_default();
    if old == new {
        return;
    }
    for id in subtree(root, planned) {
        let Some(code) = codes.get_mut(&id).filter(|_| id != root && !old.is_empty()) else { continue };
        if let Some(tail) = code.strip_prefix(old.as_str()).filter(|tail| tail.starts_with(['.', '-', '/'])) {
            *code = format!("{new}{tail}");
        }
    }
    codes.insert(root.to_owned(), new.to_owned());
}

/// `_plan_codes`: the codes that change with the move.
fn moved_codes(
    moved: &Row,
    parent: Option<&str>,
    planned: &[Row],
    rest: &[Row],
    order: &[String],
) -> Result<HashMap<String, String>, Stop> {
    let original: HashMap<String, String> =
        planned.iter().map(|row| (row.id.clone(), py_strip(&row.wbs_code).to_owned())).collect();
    let mut codes = original.clone();
    if parent != moved.parent_id.as_deref() {
        let fresh = suggest(parent, rest)?;
        if !fresh.is_empty() {
            retag(&moved.id, &fresh, planned, &mut codes);
        }
    }
    let within: HashSet<&str> =
        planned.iter().filter(|row| row.parent_id.as_deref() == parent).map(|row| row.id.as_str()).collect();
    let siblings: Vec<&String> = order.iter().filter(|id| within.contains(id.as_str())).collect();
    for (id, new) in renumbered(&siblings, &codes) {
        retag(&id, &new, planned, &mut codes);
    }
    codes.retain(|id, code| original.get(id) != Some(code));
    Ok(codes)
}

/// `_renumber_siblings`: their own codes in the new order, if all share what comes before the number.
fn renumbered(siblings: &[&String], codes: &HashMap<String, String>) -> Vec<(String, String)> {
    let own: Vec<&str> = siblings.iter().filter_map(|id| codes.get(*id)).map(String::as_str).collect();
    let stems: Option<HashSet<&str>> = own.iter().map(|code| numbered(code).map(|(stem, _)| stem)).collect();
    let distinct = own.iter().collect::<HashSet<_>>().len() == own.len();
    if own.len() < 2 || !distinct || stems.is_none_or(|stems| stems.len() != 1) {
        return Vec::new();
    }
    let mut ascending = own.clone();
    ascending.sort_by_cached_key(|code| natural(code));
    let pairs = siblings.iter().zip(own).zip(ascending);
    pairs.filter(|((_, old), new)| old != new).map(|((id, _), new)| ((*id).clone(), new.to_owned())).collect()
}

#[derive(Serialize)]
struct Suggestion {
    wbs_code: String,
}

pub async fn next_code(ctx: Ctx, user: Principal) -> Outcome {
    let schedule = ctx.id("schedule_id")?;
    let parent = ask::id(&ctx, "parent_id")?;
    opened(&ctx, &user, schedule).await?;
    let rows: Vec<Row> = sqlx::query_as(OUTLINE).bind(schedule).fetch_all(&ctx.pool).await.map_err(failed)?;
    if parent.is_some_and(|parent| rows.iter().all(|row| row.id != parent)) {
        return Err(Stop::Forward("no such parent, which Python says"));
    }
    if foreign_digits(&rows) {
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

    /// `id>place` and `id=code` for all that a move writes.
    fn written(all: &[Row], activity: &str, place: &Place) -> Option<(Option<String>, String, String)> {
        let plan = plan_move(activity, all, place).unwrap()?;
        let mut orders: Vec<_> = plan.orders.iter().map(|(id, at)| format!("{id}>{at}")).collect();
        let mut codes: Vec<_> = plan.codes.iter().map(|(id, code)| format!("{id}={code}")).collect();
        orders.sort();
        codes.sort();
        Some((plan.parent, orders.join(" "), codes.join(" ")))
    }

    /// The values are those of `plan_move` in Python.
    #[test]
    fn a_move_takes_order_and_codes_along() {
        let mut all = rows(&[
            ("a", None, "1"),
            ("b", Some("a"), "1.1"),
            ("c", Some("a"), "1.2"),
            ("d", Some("c"), "1.2.1"),
            ("e", None, "2"),
            ("f", Some("e"), "2.1"),
        ]);
        for (row, at) in all.iter_mut().zip(0..) {
            row.sort_order = at;
        }
        let beside = |target: &str, after| Place::Beside { target: target.into(), after };
        let moved = |parent: Option<&str>, orders: &str, codes: &str| {
            Some((parent.map(str::to_owned), orders.to_owned(), codes.to_owned()))
        };
        let swapped = moved(Some("a"), "b>3 c>1 d>2", "b=1.2 c=1.1 d=1.1.1");
        assert_eq!(written(&all, "c", &beside("b", false)), swapped);
        assert_eq!(written(&all, "b", &beside("c", true)), swapped);
        assert_eq!(written(&all, "b", &beside("c", false)), None);
        assert_eq!(written(&all, "c", &Place::Under("e".into())), moved(Some("e"), "c>4 d>5 e>2 f>3", "c=2.2 d=2.2.1"));
        assert_eq!(written(&all, "c", &Place::Top), moved(None, "c>4 d>5 e>2 f>3", "c=3 d=3.1"));
        assert_eq!(
            written(&all, "e", &beside("a", false)),
            moved(None, "a>2 b>3 c>4 d>5 e>0 f>1", "a=2 b=2.1 c=2.2 d=2.2.1 e=1 f=1.1")
        );
        assert!(plan_move("a", &all, &Place::Under("d".into())).is_err());
        assert!(plan_move("a", &all, &beside("b", true)).is_err());
    }

    /// As `order_with_block_under` and `sort_order_changes` give it.
    #[test]
    fn a_new_activity_ends_its_section() {
        let mut all = rows(&[("a", None, "1"), ("b", Some("a"), "1.1"), ("c", Some("b"), "1.1.1"), ("d", None, "2")]);
        for (row, at) in all.iter_mut().zip(0..) {
            row.sort_order = at;
        }
        assert_eq!(plan_new("a", &all), (3, HashMap::from([("d".to_owned(), 4)])));
        assert_eq!(plan_new("d", &all), (4, HashMap::new()));
        assert!(taken(&all, " 1.1 ") && !taken(&all, " ") && holds(&all, "d"));
    }
}
