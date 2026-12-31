//! One critical path over every live schedule below a node.
//!
//! The schedules share a timeline that begins with the earliest of them; a later one is held back by
//! a source as long as its distance. Links between two of the schedules count like any other, links
//! to a schedule outside are only counted. The order of the answer is the one of Python's kernel.

use std::collections::{HashMap, HashSet};

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, stored::failed, text};
use serde::Serialize;

use crate::PROJECTS;

const BELOW: &str = "WITH RECURSIVE below AS (SELECT id FROM oe_portfolio_node WHERE id = $1 \
     UNION SELECT n.id FROM oe_portfolio_node n JOIN below ON n.parent_id = below.id) SELECT id FROM below";

#[derive(sqlx::FromRow)]
struct Schedule {
    id: String,
    name: String,
    start_date: Option<String>,
}

#[derive(sqlx::FromRow)]
struct Activity {
    id: String,
    schedule_id: String,
    name: String,
    duration_days: i32,
}

#[derive(sqlx::FromRow)]
struct Link {
    before_schedule: String,
    before: String,
    after_schedule: String,
    after: String,
    kind: Option<String>,
    lag: Option<i32>,
}

#[derive(Clone, Copy)]
enum Kind {
    FinishStart,
    StartStart,
    FinishFinish,
    StartFinish,
}

impl Kind {
    fn read(text: Option<&str>) -> Self {
        match text {
            Some("SS") => Self::StartStart,
            Some("FF") => Self::FinishFinish,
            Some("SF") => Self::StartFinish,
            _ => Self::FinishStart,
        }
    }
}

/// A link to the task at `other`, seen from either end.
#[derive(Clone, Copy)]
struct Edge {
    other: usize,
    kind: Kind,
    lag: i64,
}

#[derive(Default)]
struct Task {
    duration: i64,
    before: Vec<Edge>,
    after: Vec<Edge>,
}

#[derive(Clone, Copy, Default)]
struct Span {
    es: i64,
    ef: i64,
    ls: i64,
    lf: i64,
}

impl Span {
    fn critical(self) -> bool {
        self.ls <= self.es
    }
}

/// Which island each task belongs to, by its first task.
fn islands(tasks: &[Task]) -> Vec<usize> {
    let mut island = vec![usize::MAX; tasks.len()];
    for first in 0..tasks.len() {
        let mut open = vec![first];
        while let Some(at) = open.pop() {
            if island[at] == usize::MAX {
                island[at] = first;
                open.extend(tasks[at].before.iter().chain(&tasks[at].after).map(|edge| edge.other));
            }
        }
    }
    island
}

struct Network {
    tasks: Vec<Task>,
}

impl Network {
    /// Tasks with their durations and their links, each as (before, after, kind, lag) in the order
    /// of the tasks they lead to.
    fn new(durations: &[i64], links: &[(usize, usize, Kind, i64)]) -> Self {
        let mut tasks: Vec<Task> = durations.iter().map(|days| Task { duration: *days, ..Task::default() }).collect();
        for &(before, after, kind, lag) in links {
            tasks[after].before.push(Edge { other: before, kind, lag });
            tasks[before].after.push(Edge { other: after, kind, lag });
        }
        Self { tasks }
    }

    /// Every task after those it waits for, or nothing when they wait for each other.
    fn order(&self) -> Option<Vec<usize>> {
        let mut waits: Vec<usize> = self.tasks.iter().map(|task| task.before.len()).collect();
        let mut order: Vec<usize> = (0..self.tasks.len()).filter(|at| waits[*at] == 0).collect();
        let mut next = 0;
        while let Some(&at) = order.get(next) {
            next += 1;
            for edge in &self.tasks[at].after {
                waits[edge.other] -= 1;
                if waits[edge.other] == 0 {
                    order.push(edge.other);
                }
            }
        }
        (order.len() == self.tasks.len()).then_some(order)
    }

    fn spans(&self, order: &[usize]) -> Result<Vec<Span>, Stop> {
        let mut spans = vec![Span::default(); self.tasks.len()];
        for &at in order {
            let task = &self.tasks[at];
            let bound = |edge: &Edge| {
                let other = spans[edge.other];
                match edge.kind {
                    Kind::FinishStart => other.ef + edge.lag,
                    Kind::StartStart => other.es + edge.lag,
                    Kind::FinishFinish => other.ef + edge.lag - task.duration,
                    Kind::StartFinish => other.es + edge.lag - task.duration,
                }
            };
            let es = task.before.iter().map(bound).max().unwrap_or(0);
            spans[at].es = es;
            spans[at].ef = es + task.duration;
        }
        let island = islands(&self.tasks);
        let mut finish: HashMap<usize, i64> = HashMap::new();
        for (at, span) in spans.iter().enumerate() {
            let latest = finish.entry(island[at]).or_insert(span.ef);
            *latest = span.ef.max(*latest);
        }
        if finish.values().any(|latest| *latest < 0) {
            return Err(Stop::Forward("a schedule that ends before it begins"));
        }
        for &at in order.iter().rev() {
            let task = &self.tasks[at];
            let bound = |edge: &Edge| {
                let other = spans[edge.other];
                match edge.kind {
                    Kind::FinishStart => other.ls - edge.lag,
                    Kind::StartStart => other.ls - edge.lag + task.duration,
                    Kind::FinishFinish => other.lf - edge.lag,
                    Kind::StartFinish => other.lf - edge.lag + task.duration,
                }
            };
            let lf = task.after.iter().map(bound).min().unwrap_or(finish[&island[at]]);
            spans[at].lf = lf;
            spans[at].ls = lf - task.duration;
        }
        Ok(spans)
    }

    /// From each critical task on to the first critical one after it.
    fn path(&self, order: &[usize], spans: &[Span]) -> Vec<usize> {
        let mut seen = vec![false; self.tasks.len()];
        let mut path = Vec::new();
        for &first in order {
            let mut at = Some(first).filter(|at| spans[*at].critical() && !seen[*at]);
            while let Some(task) = at {
                path.push(task);
                seen[task] = true;
                at = self.tasks[task]
                    .after
                    .iter()
                    .map(|edge| edge.other)
                    .find(|next| spans[*next].critical() && !seen[*next]);
            }
        }
        path
    }
}

#[derive(Clone, Serialize)]
struct Line<'a> {
    schedule_id: &'a str,
    activity_id: &'a str,
    schedule_name: &'a str,
    activity_name: &'a str,
    es: i64,
    ef: i64,
    ls: i64,
    lf: i64,
    total_float: i64,
    is_critical: bool,
}

#[derive(Default, Serialize)]
struct Answer<'a> {
    node_id: &'a str,
    schedule_count: usize,
    activity_count: usize,
    project_finish_workday: i64,
    cross_links_applied: usize,
    cross_links_omitted: usize,
    critical_path: Vec<Line<'a>>,
    activities: Vec<Line<'a>>,
}

/// The days from the earliest start to that of each schedule; one without a start begins with it.
fn offsets(schedules: &[Schedule]) -> Result<Vec<i64>, Stop> {
    let mut starts = Vec::with_capacity(schedules.len());
    for schedule in schedules {
        let written: Option<String> = schedule.start_date.as_ref().map(|text| text.chars().take(10).collect());
        starts.push(match written.filter(|text| !text.is_empty()) {
            None => None,
            Some(text) => Some(text::day(&text).ok_or(Stop::Forward("a start written in another way"))?),
        });
    }
    let earliest = starts.iter().flatten().min().copied();
    Ok(starts
        .iter()
        .map(|start| start.zip(earliest).map_or(0, |(start, first)| (start - first).whole_days()))
        .collect())
}

fn answer<'a>(
    node_id: &'a str,
    schedules: &'a [Schedule],
    activities: &'a [Activity],
    relations: &[Link],
    links: &[Link],
) -> Result<Answer<'a>, Stop> {
    let offsets = offsets(schedules)?;
    // The activities by schedule, each with the days it is held back.
    let mut real: Vec<(&Schedule, &Activity, i64)> = Vec::with_capacity(activities.len());
    for (schedule, offset) in schedules.iter().zip(offsets) {
        let own = activities.iter().filter(|activity| activity.schedule_id == schedule.id);
        real.extend(own.map(|activity| (schedule, activity, offset)));
    }
    let mut within: HashMap<&str, Vec<&Link>> = HashMap::new();
    for relation in relations {
        within.entry(&relation.after).or_default().push(relation);
    }
    let (applied, omitted): (Vec<&Link>, Vec<&Link>) = {
        let known: HashSet<&str> = schedules.iter().map(|schedule| schedule.id.as_str()).collect();
        links.iter().partition(|link| {
            known.contains(link.before_schedule.as_str()) && known.contains(link.after_schedule.as_str())
        })
    };
    let mut across: HashMap<(&str, &str), Vec<&Link>> = HashMap::new();
    for link in &applied {
        across.entry((link.after_schedule.as_str(), link.after.as_str())).or_default().push(link);
    }
    // The sources that hold a schedule back stand before all activities.
    let held: Vec<bool> =
        real.iter().map(|(_, activity, offset)| *offset > 0 && !within.contains_key(activity.id.as_str())).collect();
    let sources = held.iter().filter(|held| **held).count();
    let mut durations: Vec<i64> =
        real.iter().zip(&held).filter(|(_, held)| **held).map(|((_, _, offset), _)| *offset).collect();
    durations.extend(real.iter().map(|(_, activity, _)| i64::from(activity.duration_days).max(0)));
    let places: HashMap<(&str, &str), usize> = real
        .iter()
        .enumerate()
        .map(|(at, (schedule, activity, _))| ((schedule.id.as_str(), activity.id.as_str()), sources + at))
        .collect();
    let mut edges = Vec::new();
    let mut source = 0;
    for (at, (schedule, activity, _)) in real.iter().enumerate() {
        let after = sources + at;
        let mut add = |before_schedule: &str, link: &Link| {
            // A link to what is not there, or to the activity itself, holds nothing.
            if let Some(&before) = places.get(&(before_schedule, link.before.as_str())).filter(|at| **at != after) {
                let lag = i64::from(link.lag.unwrap_or_default());
                edges.push((before, after, Kind::read(link.kind.as_deref()), lag));
            }
        };
        for link in within.get(activity.id.as_str()).into_iter().flatten() {
            add(&schedule.id, link);
        }
        for link in across.get(&(schedule.id.as_str(), activity.id.as_str())).into_iter().flatten() {
            add(&link.before_schedule, link);
        }
        if held[at] {
            edges.push((source, after, Kind::FinishStart, 0));
            source += 1;
        }
    }
    let network = Network::new(&durations, &edges);
    let order = network.order().ok_or(Stop::Forward("schedules that wait for each other"))?;
    let spans = network.spans(&order)?;
    let line = |at: usize| {
        let (schedule, activity, _) = *real.get(at.checked_sub(sources)?)?;
        let Span { es, ef, ls, lf } = spans[at];
        Some(Line {
            schedule_id: &schedule.id,
            activity_id: &activity.id,
            schedule_name: &schedule.name,
            activity_name: &activity.name,
            es,
            ef,
            ls,
            lf,
            total_float: (ls - es).max(0),
            is_critical: spans[at].critical(),
        })
    };
    let lines: Vec<Line> = order.iter().filter_map(|at| line(*at)).collect();
    Ok(Answer {
        node_id,
        schedule_count: schedules.len(),
        activity_count: lines.len(),
        project_finish_workday: lines.iter().map(|line| line.ef).max().unwrap_or(0),
        cross_links_applied: applied.len(),
        cross_links_omitted: omitted.len(),
        critical_path: network.path(&order, &spans).into_iter().filter_map(line).collect(),
        activities: lines,
    })
}

pub(crate) async fn read(ctx: Ctx, user: Principal) -> Outcome {
    let node = ctx.id("node_id")?;
    let below: Vec<String> = sqlx::query_scalar(BELOW).bind(node).fetch_all(&ctx.pool).await.map_err(failed)?;
    if below.is_empty() {
        return Err(Stop::Forward("no such node"));
    }
    let filed: Vec<(String, String)> =
        sqlx::query_as(PROJECTS).bind(&user.id).bind(user.is_admin()).fetch_all(&ctx.pool).await.map_err(failed)?;
    let projects: Vec<String> =
        filed.into_iter().filter(|(node, _)| below.contains(node)).map(|(_, project)| project).collect();
    let schedules: Vec<Schedule> = sqlx::query_as(
        "SELECT t.id, t.name, t.start_date FROM oe_schedule_schedule t WHERE t.project_id = ANY($1) ORDER BY t.ctid",
    )
    .bind(&projects)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    if schedules.is_empty() {
        return Reply::json(&Answer { node_id: node, ..Answer::default() });
    }
    let ids: Vec<&str> = schedules.iter().map(|schedule| schedule.id.as_str()).collect();
    let activities: Vec<Activity> = sqlx::query_as(
        "SELECT t.id, t.schedule_id, t.name, t.duration_days FROM oe_schedule_activity t \
         WHERE t.schedule_id = ANY($1) ORDER BY t.ctid",
    )
    .bind(&ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let relations: Vec<Link> = sqlx::query_as(
        "SELECT t.schedule_id AS before_schedule, t.predecessor_id AS before, t.schedule_id AS after_schedule, \
         t.successor_id AS after, t.relationship_type AS kind, t.lag_days AS lag FROM oe_schedule_relationship t \
         WHERE t.schedule_id = ANY($1) ORDER BY t.ctid",
    )
    .bind(&ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let links: Vec<Link> = sqlx::query_as(
        "SELECT t.predecessor_schedule_id AS before_schedule, t.predecessor_activity_id AS before, \
         t.successor_schedule_id AS after_schedule, t.successor_activity_id AS after, t.dep_type AS kind, \
         t.lag_days AS lag FROM oe_portfolio_cross_link t \
         WHERE t.predecessor_schedule_id = ANY($1) OR t.successor_schedule_id = ANY($1) ORDER BY t.ctid",
    )
    .bind(&ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&answer(node, &schedules, &activities, &relations, &links)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_later_schedule_is_held_back_and_a_link_moves_it() {
        // 0 holds back 2; 1 -> 2 finish to start with two days, 3 stands alone.
        let links = [(1, 2, Kind::FinishStart, 2), (0, 2, Kind::FinishStart, 0)];
        let network = Network::new(&[4, 5, 3, 1], &links);
        let order = network.order().expect("no cycle");
        assert_eq!(order, [0, 1, 3, 2]);
        let spans = network.spans(&order).ok().expect("spans");
        assert_eq!((spans[2].es, spans[2].ef, spans[0].ls), (7, 10, 3));
        assert_eq!((spans[3].lf, spans[3].critical()), (1, true));
        assert_eq!(network.path(&order, &spans), [1, 2, 3]);
    }

    #[test]
    fn tasks_that_wait_for_each_other_have_no_order() {
        let links = [(0, 1, Kind::StartStart, 0), (1, 0, Kind::FinishFinish, 0)];
        assert!(Network::new(&[1, 1], &links).order().is_none());
    }
}
