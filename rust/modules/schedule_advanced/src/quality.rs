//! The schedule quality report of a stored schedule: `cpm_report.py` over one pass of
//! [`oe_core::cpm`].

use std::cmp::Reverse;
use std::collections::{HashMap, HashSet};

use http::StatusCode;
use oe_core::{Change, Ctx, Principal, Refusal, Reply, Stop, Written, cpm, stored::failed, text};
use serde::Serialize;

use crate::{
    critical::SCHEDULE_OF,
    leveling::needs,
    write::{done, opened},
};

const LARGE_LAG: i64 = 10;
const MOST_PATHS: usize = 10;
const HIGH: u8 = 3;
const MEDIUM: u8 = 2;
const LOW: u8 = 1;

/// `(predecessor, type, lag)`
type Edge = (usize, &'static str, i64);

#[derive(Serialize)]
struct Path<'a> {
    index: usize,
    activity_ids: Vec<&'a str>,
    length_days: i64,
    relative_float: i64,
}

#[derive(Serialize)]
struct Found<'a> {
    code: &'static str,
    severity: u8,
    activity_id: &'a str,
    message: String,
}

#[derive(Serialize)]
struct Explained<'a> {
    activity_id: &'a str,
    why_critical: String,
    float_explanation: String,
}

#[derive(Serialize)]
struct Report<'a> {
    schedule_id: &'a str,
    project_finish_workday: i64,
    num_activities: usize,
    num_critical: usize,
    longest_path: Vec<&'a str>,
    longest_path_length_days: i64,
    critical_activity_ids: Vec<&'a str>,
    float_paths: Vec<Path<'a>>,
    qa_log: Vec<Found<'a>>,
    explanations: Vec<Explained<'a>>,
}

/// One computed network, by the position of the activity.
struct Pass {
    timings: Vec<cpm::Timing>,
    durations: Vec<i64>,
    ranks: Vec<usize>,
    before: Vec<Vec<Edge>>,
}

impl Pass {
    /// `driving_predecessor`: the link that sets the early start, the earliest in the order.
    fn driver(&self, at: usize) -> Option<Edge> {
        let target = self.timings[at].early_start;
        let duration = self.durations[at];
        self.before[at]
            .iter()
            .filter(|&&(from, kind, lag)| {
                let from = &self.timings[from];
                let bound = match kind {
                    "SS" => from.early_start + lag,
                    "FF" => from.early_finish + lag - duration,
                    "SF" => from.early_start + lag - duration,
                    _ => from.early_finish + lag,
                };
                bound == target
            })
            .min_by_key(|edge| self.ranks[edge.0])
            .copied()
    }

    /// `driving_chain`, from the first activity to `start`.
    fn chain(&self, start: usize, open: Option<&[bool]>) -> Vec<usize> {
        let mut chain = vec![start];
        let mut seen = HashSet::from([start]);
        let mut current = start;
        while let Some((from, ..)) = self.driver(current) {
            if open.is_some_and(|open| !open[from]) || !seen.insert(from) {
                break;
            }
            chain.push(from);
            current = from;
        }
        chain.reverse();
        chain
    }

    fn length(&self, chain: &[usize]) -> i64 {
        chain.iter().map(|&at| self.durations[at]).sum()
    }

    /// `longest_path`
    fn longest(&self) -> Vec<usize> {
        let finish = self.timings.iter().map(|one| one.early_finish).max();
        let seed = (0..self.timings.len())
            .filter(|&at| Some(self.timings[at].early_finish) == finish)
            .min_by_key(|&at| self.ranks[at]);
        seed.map(|seed| self.chain(seed, None)).unwrap_or_default()
    }

    /// `multiple_float_paths`
    fn paths(&self, longest: &[usize]) -> Vec<(Vec<usize>, i64)> {
        let mut paths = Vec::new();
        let mut open = vec![true; self.timings.len()];
        if !longest.is_empty() {
            paths.push((longest.to_vec(), 0));
            for &at in longest {
                open[at] = false;
            }
        }
        while paths.len() < MOST_PATHS {
            let mut remaining: Vec<usize> = (0..self.timings.len()).filter(|&at| open[at]).collect();
            remaining.sort_by_key(|&at| (Reverse(self.timings[at].early_finish), self.ranks[at]));
            // Longest, then most activities, then the earliest head; the first of equals stays.
            let best = remaining
                .iter()
                .map(|&seed| self.chain(seed, Some(&open)))
                .min_by_key(|chain| (Reverse(self.length(chain)), Reverse(chain.len()), self.ranks[chain[0]]));
            let Some(best) = best else { break };
            for &at in &best {
                open[at] = false;
            }
            let float = best.iter().map(|&at| self.timings[at].total_float).min().unwrap_or(0);
            paths.push((best, float));
        }
        paths
    }
}

pub async fn report(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let schedule = ctx.id("schedule_id")?;
    opened(&ctx, &user, &mut change, SCHEDULE_OF, schedule, "Schedule not found").await?;
    let rows: Vec<(String, i32, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT id, duration_days, resources::text, constraint_type FROM oe_schedule_activity WHERE schedule_id = $1",
    )
    .bind(schedule)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let links: Vec<(String, String, Option<String>, Option<i32>)> = sqlx::query_as(
        "SELECT predecessor_id, successor_id, relationship_type, lag_days FROM oe_schedule_relationship \
         WHERE schedule_id = $1",
    )
    .bind(schedule)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    if rows.iter().any(|row| !text::is_id(&row.0)) {
        return Err(Stop::Forward("an activity id in another spelling"));
    }
    let places: HashMap<&str, usize> = rows.iter().enumerate().map(|(at, row)| (row.0.as_str(), at)).collect();
    let mut before: Vec<Vec<Edge>> = vec![Vec::new(); rows.len()];
    let mut leads = vec![false; rows.len()];
    let mut activities = Vec::with_capacity(rows.len());
    for (from, to, code, lag) in &links {
        let kind = match code.as_deref() {
            None | Some("" | "FS") => "FS",
            Some("SS") => "SS",
            Some("FF") => "FF",
            Some("SF") => "SF",
            Some(_) => return Err(Stop::Forward("a link type that is not one of the four")),
        };
        let (Some(&from), Some(&to)) = (places.get(from.as_str()), places.get(to.as_str())) else { continue };
        if from == to {
            continue;
        }
        before[to].push((from, kind, i64::from(lag.unwrap_or(0))));
        leads[from] = true;
    }
    for (at, (id, duration, resources, _)) in rows.iter().enumerate() {
        // Python reads the crews while it builds the network, and fails on an odd count.
        needs(resources.as_deref())?;
        let after =
            before[at].iter().map(|&(from, kind, lag)| (rows[from].0.clone(), cpm::Link::read(kind), lag)).collect();
        activities.push(cpm::Activity { id: id.clone(), duration: i64::from(*duration), after });
    }
    let network = cpm::Network::new(&activities).ok_or(Stop::Forward("a lag too large to add up"))?;
    let computed = network
        .compute()
        .map_err(|cycle| Stop::from(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, network.cycle_message(&cycle))))?;
    let mut ranks = vec![0; rows.len()];
    let mut timings = vec![cpm::Timing::default(); rows.len()];
    for (rank, timing) in computed.iter().enumerate() {
        ranks[timing.at] = rank;
        timings[timing.at] = *timing;
    }
    let durations = rows.iter().map(|row| i64::from(row.1).max(0)).collect();
    let pass = Pass { timings, durations, ranks, before };

    let id = |at: usize| rows[at].0.as_str();
    let mut found = Vec::new();
    for (at, row) in rows.iter().enumerate() {
        let activity = id(at);
        let mut add = |code: &'static str, severity: u8, message: String| {
            found.push(Found { code, severity, activity_id: activity, message })
        };
        if pass.before[at].is_empty() {
            let message = format!("Activity {activity} has no predecessors and is not a start milestone (open start).");
            add("OPEN_START", MEDIUM, message);
        }
        if !leads[at] {
            let message = format!("Activity {activity} has no successors and is not a finish milestone (open finish).");
            add("OPEN_FINISH", MEDIUM, message);
        }
        if matches!(row.3.as_deref(), Some("must_start_on" | "must_finish_on")) {
            let message = format!("Activity {activity} carries a hard date constraint that overrides network logic.");
            add("HARD_CONSTRAINT", LOW, message);
        }
        for &(from, kind, lag) in &pass.before[at] {
            let from = id(from);
            if lag < 0 {
                let message = format!("Link {from} -> {activity} ({kind}) has a negative lag of {lag} days (lead).");
                add("NEGATIVE_LAG", MEDIUM, message);
            } else if lag > LARGE_LAG {
                let message = format!(
                    "Link {from} -> {activity} ({kind}) has a large lag of {lag} days (threshold {LARGE_LAG})."
                );
                add("LARGE_LAG", LOW, message);
            }
        }
    }
    found.sort_by_key(|one| (Reverse(one.severity), one.activity_id, one.code));

    let longest = pass.longest();
    let explanations = longest
        .iter()
        .map(|&at| {
            let activity = id(at);
            let one = &pass.timings[at];
            let (es, ef, total) = (one.early_start, one.early_finish, one.total_float);
            let why = if !one.critical {
                format!(
                    "Activity {activity} is not critical: it has {total} day(s) of total float (early start day {es}, \
                     late start day {}).",
                    one.late_start
                )
            } else if let Some((from, kind, lag)) = pass.driver(at) {
                let delayed = if lag == 0 { String::new() } else { format!(" with a {lag}-day lag") };
                format!(
                    "Activity {activity} is critical (total float {total}): its early start (day {es}) is driven by \
                     {} through a {kind} link{delayed}.",
                    id(from)
                )
            } else {
                format!(
                    "Activity {activity} is critical (total float {total}): it is driven from project start with no \
                     float, finishing on day {ef}."
                )
            };
            let room = if total <= 0 {
                format!(
                    "Activity {activity} has no total float: any slip from its early start (day {es}) delays the \
                     project finish."
                )
            } else {
                format!(
                    "Activity {activity} can slip up to {total} day(s) in total (free float {} day(s)) from its early \
                     start (day {es}) before affecting the project finish; late finish is day {}.",
                    one.free_float, one.late_finish
                )
            };
            Explained { activity_id: activity, why_critical: why, float_explanation: room }
        })
        .collect();

    let mut critical: Vec<&str> = pass.timings.iter().filter(|t| t.total_float <= 0).map(|t| id(t.at)).collect();
    critical.sort_unstable();
    let paths = pass.paths(&longest);
    let reply = Reply::json(&Report {
        schedule_id: schedule,
        project_finish_workday: pass.timings.iter().map(|t| t.early_finish).max().unwrap_or(0),
        num_activities: rows.len(),
        num_critical: critical.len(),
        longest_path: longest.iter().map(|&at| id(at)).collect(),
        longest_path_length_days: pass.length(&longest),
        critical_activity_ids: critical,
        float_paths: paths
            .into_iter()
            .enumerate()
            .map(|(index, (chain, relative_float))| Path {
                index,
                length_days: pass.length(&chain),
                relative_float,
                activity_ids: chain.into_iter().map(id).collect(),
            })
            .collect(),
        qa_log: found,
        explanations,
    })?;
    Ok(done(change, reply))
}
