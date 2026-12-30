//! What the import cleaner would repair in a schedule, `schedule/schedule_clean.py`.

use std::collections::{HashMap, HashSet};

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, num, room, stored::failed, text::py_strip};
use serde::Serialize;
use sqlx::FromRow;

use crate::{WBS_ORDER, opened};

const HARD: [&str; 6] =
    ["must_start_on", "must_finish_on", "start_no_later", "finish_no_later", "mandatory_start", "mandatory_finish"];

#[derive(FromRow)]
struct Task {
    id: String,
    parent_id: Option<String>,
    duration_days: i32,
    progress_pct: String,
    constraint_type: Option<String>,
}

#[derive(FromRow)]
struct Link {
    predecessor_id: String,
    successor_id: String,
    relationship_type: String,
    lag_days: i32,
}

#[derive(Serialize)]
struct Action {
    code: &'static str,
    target: String,
    detail: String,
}

#[derive(Default, Serialize)]
struct Stats {
    activities: usize,
    relationships: usize,
    lead_count: usize,
    hard_constraint_count: usize,
    activities_missing_predecessor: usize,
    activities_missing_successor: usize,
    duplicate_refs_fixed: usize,
    duration_clamped: usize,
    progress_clamped: usize,
    parents_cleared: usize,
    parent_cycles_broken: usize,
    relationship_types_coerced: usize,
    relationships_dropped_self: usize,
    relationships_dropped_dangling: usize,
    relationships_deduped: usize,
}

#[derive(Serialize)]
struct Preview<'a> {
    schedule_id: &'a str,
    actions: Vec<Action>,
    stats: Stats,
}

/// `repr(text)` for letters, digits and ASCII signs.
fn quoted(text: &str) -> Result<String, Stop> {
    if text.chars().any(|c| if c.is_ascii() { c.is_ascii_control() || c == '\\' } else { !c.is_alphabetic() }) {
        return Err(Stop::Forward("a text that Python writes with escapes"));
    }
    match (text.contains('\''), text.contains('"')) {
        (false, _) => Ok(format!("'{text}'")),
        (true, false) => Ok(format!("\"{text}\"")),
        (true, true) => Err(Stop::Forward("a text with both kinds of quotes")),
    }
}

/// The percentage within 0 to 100 as Python writes it.
fn within(text: &str) -> Result<String, Stop> {
    let bare = py_strip(text).to_ascii_lowercase();
    let value = match bare.strip_prefix(['+', '-']).unwrap_or(&bare) {
        "inf" | "infinity" if !bare.starts_with('-') => 100.0,
        "inf" | "infinity" | "nan" => 0.0,
        _ => num::float_of(text)?.unwrap_or(0.0).clamp(0.0, 100.0) + 0.0,
    };
    if value.fract() == 0.0 { Ok(format!("{value:.0}")) } else { Ok(format!("{:?}", num::sure(value)?)) }
}

fn checked(tasks: &mut [Task], links: Vec<Link>) -> Result<(Vec<Action>, Stats), Stop> {
    let mut actions = Vec::new();
    let mut stats = Stats { activities: tasks.len(), ..Stats::default() };
    for task in &mut *tasks {
        if task.duration_days < 0 {
            let detail = format!("{} -> 0", task.duration_days);
            actions.push(Action { code: "clamp_duration", target: task.id.clone(), detail });
            stats.duration_clamped += 1;
        }
        let share = within(&task.progress_pct)?;
        if share != task.progress_pct {
            let detail = format!("{} -> '{share}'", quoted(&task.progress_pct)?);
            actions.push(Action { code: "clamp_progress", target: task.id.clone(), detail });
            stats.progress_clamped += 1;
        }
    }
    let known: HashMap<String, usize> = tasks.iter().enumerate().map(|(at, task)| (task.id.clone(), at)).collect();
    for task in &mut *tasks {
        if let Some(parent) = task.parent_id.take_if(|parent| !known.contains_key(parent)) {
            let detail = format!("parent_ref '{parent}' not found");
            actions.push(Action { code: "clear_dangling_parent", target: task.id.clone(), detail });
            stats.parents_cleared += 1;
        }
    }
    for start in 0..tasks.len() {
        let mut seen = HashSet::new();
        let mut current = Some(start);
        while let Some(at) = current {
            if !seen.insert(at) {
                let detail =
                    format!("parent chain from '{}' cycles at '{}'; parent cleared", tasks[start].id, tasks[at].id);
                actions.push(Action { code: "break_parent_cycle", target: tasks[at].id.clone(), detail });
                tasks[at].parent_id = None;
                stats.parent_cycles_broken += 1;
                break;
            }
            current = tasks[at].parent_id.as_ref().and_then(|parent| known.get(parent).copied());
        }
    }
    let (mut before, mut after, mut pairs) = (HashSet::new(), HashSet::new(), HashSet::new());
    for (at, link) in links.into_iter().enumerate() {
        let (from, to) = (link.predecessor_id, link.successor_id);
        if from == to {
            let detail = format!("relationship[{at}] is self-referential");
            actions.push(Action { code: "drop_self_relationship", target: from, detail });
            stats.relationships_dropped_self += 1;
            continue;
        }
        let target = format!("{from}->{to}");
        if let Some(missing) = [&from, &to].into_iter().find(|end| !known.contains_key(*end)) {
            let detail = format!("endpoint '{missing}' not found");
            actions.push(Action { code: "drop_dangling_relationship", target, detail });
            stats.relationships_dropped_dangling += 1;
            continue;
        }
        let kind = if link.relationship_type.is_empty() { "FS" } else { &link.relationship_type };
        if !["FS", "SS", "FF", "SF"].contains(&kind.to_uppercase().as_str()) {
            let detail = format!("{} -> FS", quoted(kind)?);
            actions.push(Action { code: "coerce_relationship_type", target: target.clone(), detail });
            stats.relationship_types_coerced += 1;
        }
        if !pairs.insert((from.clone(), to.clone())) {
            let detail = "duplicate predecessor/successor pair".to_owned();
            actions.push(Action { code: "dedupe_relationship", target, detail });
            stats.relationships_deduped += 1;
            continue;
        }
        stats.relationships += 1;
        stats.lead_count += usize::from(link.lag_days < 0);
        after.insert(from);
        before.insert(to);
    }
    let hard = |task: &&Task| task.constraint_type.as_deref().is_some_and(|kind| HARD.contains(&kind));
    stats.hard_constraint_count = tasks.iter().filter(hard).count();
    stats.activities_missing_predecessor = tasks.iter().filter(|task| !before.contains(&task.id)).count();
    stats.activities_missing_successor = tasks.iter().filter(|task| !after.contains(&task.id)).count();
    Ok((actions, stats))
}

pub async fn preview(ctx: Ctx, user: Principal) -> Outcome {
    let schedule_id = ctx.id("schedule_id")?;
    opened(&ctx, &user, schedule_id).await?;
    room::big().await?;
    let sql = format!(
        "SELECT t.id, t.parent_id, t.duration_days, t.progress_pct, t.constraint_type \
         FROM oe_schedule_activity t WHERE t.schedule_id = $1{WBS_ORDER}"
    );
    let mut tasks: Vec<Task> =
        sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(schedule_id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let links: Vec<Link> = sqlx::query_as(
        "SELECT predecessor_id, successor_id, relationship_type, lag_days FROM oe_schedule_relationship \
         WHERE schedule_id = $1",
    )
    .bind(schedule_id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let (actions, stats) = checked(&mut tasks, links)?;
    Reply::json(&Preview { schedule_id, actions, stats })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn percentages() {
        for (text, share) in
            [("0", "0"), ("33.3", "33.3"), ("50.50", "50.5"), (" 7 ", "7"), ("-1", "0"), ("abc", "0"), ("nan", "0")]
        {
            assert_eq!(within(text).unwrap(), share);
        }
        assert_eq!(within("Infinity").unwrap(), "100");
        assert_eq!(within("-inf").unwrap(), "0");
    }

    #[test]
    fn a_text_in_quotes() {
        assert_eq!(quoted("a'b").unwrap(), "\"a'b\"");
        assert_eq!(quoted("Tür").unwrap(), "'Tür'");
        assert!(quoted("a\n").is_err());
    }

    #[test]
    fn a_ring_of_parents_opens_once() {
        let task = |id: &str, parent: &str| Task {
            id: id.into(),
            parent_id: Some(parent.into()),
            duration_days: 1,
            progress_pct: "0".into(),
            constraint_type: None,
        };
        let (actions, stats) = checked(&mut [task("a", "b"), task("b", "a"), task("c", "x")], vec![]).unwrap();
        assert_eq!((stats.parent_cycles_broken, stats.parents_cleared, actions.len()), (1, 1, 2));
    }
}
