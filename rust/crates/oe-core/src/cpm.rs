//! The critical path, as `modules/schedule_advanced` computes it.
//!
//! [`Network`] is `cpm.py`: the four link types with lags, total and free float, circular links and
//! one path. [`finish_to_start`] is `cpm_forward_backward_pass` of `service.py`, which knows one link
//! type and treats a circle in its own way. Neither knows calendars or date constraints: every value
//! is a count of working days.

use std::collections::{HashMap, HashSet, VecDeque};

/// No duration or lag beyond this is taken, so that no sum of them overflows.
const MOST: i64 = 1_000_000_000;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Link {
    FinishStart,
    StartStart,
    FinishFinish,
    StartFinish,
}

impl Link {
    /// The stored code. What is none of the other three is finish to start.
    #[must_use]
    pub fn read(code: &str) -> Self {
        match code {
            "SS" => Self::StartStart,
            "FF" => Self::FinishFinish,
            "SF" => Self::StartFinish,
            _ => Self::FinishStart,
        }
    }
}

/// An activity with the links that lead into it.
#[derive(Debug, Clone)]
pub struct Activity {
    pub id: String,
    pub duration: i64,
    pub after: Vec<(String, Link, i64)>,
}

/// The dates of one activity, as working days from the start.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Timing {
    /// The position of the activity in the network.
    pub at: usize,
    pub early_start: i64,
    pub early_finish: i64,
    pub late_start: i64,
    pub late_finish: i64,
    pub total_float: i64,
    pub free_float: i64,
    pub critical: bool,
}

/// `(the other end, type, lag)`
type Edge = (usize, Link, i64);

#[derive(Debug)]
pub struct Network {
    ids: Vec<String>,
    durations: Vec<i64>,
    before: Vec<Vec<Edge>>,
    after: Vec<Vec<Edge>>,
}

impl Network {
    /// The first activity of an id counts. A link to itself or to an unknown id is dropped.
    /// `None` for a duration or lag too large to add up.
    #[must_use]
    pub fn new(activities: &[Activity]) -> Option<Self> {
        let mut index: HashMap<&str, usize> = HashMap::new();
        let mut kept = Vec::new();
        for activity in activities {
            index.entry(&activity.id).or_insert_with(|| {
                kept.push(activity);
                kept.len() - 1
            });
        }
        let mut before = vec![Vec::new(); kept.len()];
        let mut after = vec![Vec::new(); kept.len()];
        for (at, activity) in kept.iter().enumerate() {
            for (from, link, lag) in &activity.after {
                let Some(&from) = index.get(from.as_str()) else { continue };
                if from == at {
                    continue;
                }
                if lag.unsigned_abs() > MOST.unsigned_abs() {
                    return None;
                }
                before[at].push((from, *link, *lag));
                after[from].push((at, *link, *lag));
            }
        }
        if kept.iter().any(|activity| activity.duration > MOST) {
            return None;
        }
        Some(Self {
            ids: kept.iter().map(|activity| activity.id.clone()).collect(),
            durations: kept.iter().map(|activity| activity.duration.max(0)).collect(),
            before,
            after,
        })
    }

    #[must_use]
    pub fn id(&self, at: usize) -> &str {
        &self.ids[at]
    }

    /// The activities of the first circle a depth first walk closes, the first one repeated at the end.
    #[must_use]
    pub fn cycle(&self) -> Option<Vec<usize>> {
        const WHITE: u8 = 0;
        const GREY: u8 = 1;
        const BLACK: u8 = 2;
        let mut colour = vec![WHITE; self.ids.len()];
        let mut parent: Vec<Option<usize>> = vec![None; self.ids.len()];
        for root in 0..self.ids.len() {
            if colour[root] != WHITE {
                continue;
            }
            // (node, how many of its successors have been looked at)
            let mut stack = vec![(root, 0)];
            colour[root] = GREY;
            while let Some(top) = stack.last_mut() {
                let node = top.0;
                let Some(&(child, ..)) = self.after[node].get(top.1) else {
                    colour[node] = BLACK;
                    stack.pop();
                    continue;
                };
                top.1 += 1;
                if colour[child] == WHITE {
                    parent[child] = Some(node);
                    colour[child] = GREY;
                    stack.push((child, 0));
                } else if colour[child] == GREY {
                    let mut cycle = vec![child];
                    let mut current = node;
                    while current != child {
                        cycle.push(current);
                        let Some(up) = parent[current] else { break };
                        current = up;
                    }
                    cycle.push(child);
                    cycle.reverse();
                    return Some(cycle);
                }
            }
        }
        None
    }

    /// The text of Python's `CycleError`.
    #[must_use]
    pub fn cycle_message(&self, cycle: &[usize]) -> String {
        let path: Vec<&str> = cycle.iter().map(|&at| self.id(at)).collect();
        format!("Cycle detected in activity network: {}", path.join(" \u{2192} "))
    }

    fn order(&self) -> Vec<usize> {
        let mut open: Vec<usize> = self.before.iter().map(Vec::len).collect();
        let mut queue: VecDeque<usize> = (0..self.ids.len()).filter(|&at| open[at] == 0).collect();
        let mut order = Vec::with_capacity(self.ids.len());
        while let Some(at) = queue.pop_front() {
            order.push(at);
            for &(next, ..) in &self.after[at] {
                open[next] -= 1;
                if open[next] == 0 {
                    queue.push_back(next);
                }
            }
        }
        order
    }

    /// Forward and backward pass. The dates come in topological order; `Err` holds a circle.
    pub fn compute(&self) -> Result<Vec<Timing>, Vec<usize>> {
        if let Some(cycle) = self.cycle() {
            return Err(cycle);
        }
        let order = self.order();
        let count = self.ids.len();
        let (mut es, mut ef) = (vec![0; count], vec![0; count]);
        for &at in &order {
            let duration = self.durations[at];
            es[at] = self.before[at]
                .iter()
                .map(|&(from, link, lag)| match link {
                    Link::StartStart => es[from] + lag,
                    Link::FinishFinish => ef[from] + lag - duration,
                    Link::StartFinish => es[from] + lag - duration,
                    Link::FinishStart => ef[from] + lag,
                })
                .max()
                .unwrap_or(0);
            ef[at] = es[at] + duration;
        }

        // Each island of linked activities ends at its own finish.
        fn root(parent: &mut [usize], mut at: usize) -> usize {
            while parent[at] != at {
                parent[at] = parent[parent[at]];
                at = parent[at];
            }
            at
        }
        let mut island: Vec<usize> = (0..count).collect();
        for &at in &order {
            for &(next, ..) in &self.after[at] {
                let (a, b) = (root(&mut island, at), root(&mut island, next));
                island[a] = b;
            }
        }
        let mut finish = vec![-1; count];
        for &at in &order {
            let of = root(&mut island, at);
            finish[of] = finish[of].max(ef[at]);
        }

        let (mut ls, mut lf) = (vec![0; count], vec![0; count]);
        for &at in order.iter().rev() {
            let duration = self.durations[at];
            let bound = self.after[at]
                .iter()
                .map(|&(next, link, lag)| match link {
                    Link::StartStart => ls[next] - lag + duration,
                    Link::FinishFinish => lf[next] - lag,
                    Link::StartFinish => lf[next] - lag + duration,
                    Link::FinishStart => ls[next] - lag,
                })
                .min();
            lf[at] = bound.unwrap_or_else(|| finish[root(&mut island, at)]);
            ls[at] = lf[at] - duration;
        }

        Ok(order
            .iter()
            .map(|&at| {
                let duration = self.durations[at];
                let total = ls[at] - es[at];
                let slack = self.after[at]
                    .iter()
                    .map(|&(next, link, lag)| {
                        let limit = match link {
                            Link::StartStart => es[next] - lag + duration,
                            Link::FinishFinish => ef[next] - lag,
                            Link::StartFinish => ef[next] - lag + duration,
                            Link::FinishStart => es[next] - lag,
                        };
                        limit - ef[at]
                    })
                    .min()
                    .unwrap_or_else(|| finish[root(&mut island, at)] - ef[at]);
                Timing {
                    at,
                    early_start: es[at],
                    early_finish: ef[at],
                    late_start: ls[at],
                    late_finish: lf[at],
                    total_float: total.max(0),
                    free_float: slack.max(0),
                    critical: total <= 0,
                }
            })
            .collect())
    }

    /// `critical_path` of `cpm.py`: each critical chain in turn, from the earliest in `timings`.
    #[must_use]
    pub fn critical_path(&self, timings: &[Timing]) -> Vec<usize> {
        let critical: HashSet<usize> = timings.iter().filter(|one| one.critical).map(|one| one.at).collect();
        let mut seen = HashSet::new();
        let mut path = Vec::new();
        for one in timings.iter().filter(|one| one.critical) {
            let mut current = Some(one.at);
            while let Some(at) = current.filter(|at| !seen.contains(at)) {
                path.push(at);
                seen.insert(at);
                current = self.after[at]
                    .iter()
                    .map(|&(next, ..)| next)
                    .find(|next| critical.contains(next) && !seen.contains(next));
            }
        }
        path
    }
}

/// An activity of the pass that knows finish to start only.
#[derive(Debug, Clone)]
pub struct Task {
    pub id: String,
    pub duration: i64,
    pub predecessors: Vec<String>,
}

/// What that pass says of one activity.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Float {
    pub id: String,
    pub es: i64,
    pub ef: i64,
    pub ls: i64,
    pub lf: i64,
    pub total_float: i64,
    pub free_float: i64,
    pub critical: bool,
    pub duration: i64,
}

/// `cpm_forward_backward_pass`: in topological order, without the activities on or behind a circle.
/// A list of links, `(predecessor, successor)`, replaces the predecessors of the tasks unless it is
/// empty. The last task of an id counts, at the place of the first. `None` for a duration too large.
#[must_use]
pub fn finish_to_start(tasks: &[Task], links: &[(String, String)]) -> Option<Vec<Float>> {
    if tasks.iter().any(|task| task.duration > MOST) {
        return None;
    }
    let mut index: HashMap<&str, usize> = HashMap::new();
    let mut kept: Vec<&Task> = Vec::new();
    for task in tasks {
        match index.get(task.id.as_str()) {
            Some(&at) => kept[at] = task,
            None => {
                index.insert(&task.id, kept.len());
                kept.push(task);
            }
        }
    }
    let count = kept.len();
    let mut before = vec![Vec::new(); count];
    let mut after = vec![Vec::new(); count];
    let mut join = |from: &str, to: &str| {
        if let (Some(&from), Some(&to)) = (index.get(from), index.get(to))
            && from != to
        {
            before[to].push(from);
            after[from].push(to);
        }
    };
    if links.is_empty() {
        for task in &kept {
            task.predecessors.iter().for_each(|from| join(from, &task.id));
        }
    } else {
        links.iter().for_each(|(from, to)| join(from, to));
    }

    let mut open: Vec<usize> = before.iter().map(Vec::len).collect();
    let mut queue: VecDeque<usize> = (0..count).filter(|&at| open[at] == 0).collect();
    let mut order = Vec::with_capacity(count);
    while let Some(at) = queue.pop_front() {
        order.push(at);
        for &next in &after[at] {
            open[next] -= 1;
            if open[next] == 0 {
                queue.push_back(next);
            }
        }
    }

    let duration = |at: usize| kept[at].duration.max(0);
    let (mut es, mut ef) = (vec![None; count], vec![None; count]);
    for &at in &order {
        let start = before[at].iter().filter_map(|&from| ef[from]).max().unwrap_or(0);
        es[at] = Some(start);
        ef[at] = Some(start + duration(at));
    }
    let finish = ef.iter().flatten().copied().max().unwrap_or(0);
    let (mut ls, mut lf): (Vec<Option<i64>>, Vec<i64>) = (vec![None; count], vec![0; count]);
    for &at in order.iter().rev() {
        lf[at] = after[at].iter().filter_map(|&next| ls[next]).min().unwrap_or(finish);
        ls[at] = Some(lf[at] - duration(at));
    }
    Some(
        order
            .iter()
            .map(|&at| {
                let (es_at, ef_at, ls_at) = (es[at].unwrap_or(0), ef[at].unwrap_or(0), ls[at].unwrap_or(0));
                let free = if after[at].is_empty() {
                    finish - ef_at
                } else {
                    after[at].iter().filter_map(|&next| es[next]).min().map_or(0, |start| start - ef_at)
                };
                Float {
                    id: kept[at].id.clone(),
                    es: es_at,
                    ef: ef_at,
                    ls: ls_at,
                    lf: lf[at],
                    total_float: ls_at - es_at,
                    free_float: free.max(0),
                    critical: ls_at - es_at <= 0,
                    duration: duration(at),
                }
            })
            .collect(),
    )
}

#[cfg(test)]
mod tests {
    //! Every expected value is what the Python function answers for the same network.

    use super::*;

    fn network(activities: &[(&str, i64, &[(&str, &str, i64)])]) -> Network {
        let of = |&(id, duration, after): &(&str, i64, &[(&str, &str, i64)])| Activity {
            id: id.into(),
            duration,
            after: after.iter().map(|&(from, code, lag)| (from.into(), Link::read(code), lag)).collect(),
        };
        Network::new(&activities.iter().map(of).collect::<Vec<_>>()).unwrap()
    }

    /// `(id, es, ef, ls, lf, total float, free float, critical)`
    type Row<'a> = (&'a str, i64, i64, i64, i64, i64, i64, bool);

    fn rows<'a>(network: &'a Network, timings: &[Timing]) -> Vec<Row<'a>> {
        let row = |t: &Timing| {
            let dates = (t.early_start, t.early_finish, t.late_start, t.late_finish);
            (network.id(t.at), dates.0, dates.1, dates.2, dates.3, t.total_float, t.free_float, t.critical)
        };
        timings.iter().map(row).collect()
    }

    fn path<'a>(network: &'a Network, timings: &[Timing]) -> Vec<&'a str> {
        network.critical_path(timings).iter().map(|&at| network.id(at)).collect()
    }

    #[test]
    fn all_four_link_types() {
        let net = network(&[
            ("A", 3, &[]),
            ("B", 5, &[("A", "FS", 0)]),
            ("C", 2, &[("A", "SS", 1)]),
            ("D", 4, &[("B", "FF", 2), ("C", "FS", 0)]),
            ("E", 1, &[("D", "SF", 6)]),
        ]);
        let timings = net.compute().unwrap();
        assert_eq!(
            rows(&net, &timings),
            [
                ("A", 0, 3, 0, 3, 0, 0, true),
                ("B", 3, 8, 3, 8, 0, 0, true),
                ("C", 1, 3, 4, 6, 3, 3, false),
                ("D", 6, 10, 6, 10, 0, 0, true),
                ("E", 11, 12, 11, 12, 0, 0, true),
            ]
        );
        assert_eq!(path(&net, &timings), ["A", "B", "D", "E"]);
    }

    #[test]
    fn leads_islands_and_a_milestone() {
        let net = network(&[
            ("A", 4, &[]),
            ("B", 2, &[("A", "FS", -2)]),
            ("C", 6, &[("A", "FF", -1)]),
            ("X", 2, &[]),
            ("Y", 3, &[("X", "SS", 2)]),
            ("Z", 0, &[]),
        ]);
        let timings = net.compute().unwrap();
        assert_eq!(
            rows(&net, &timings),
            [
                ("A", 0, 4, 0, 4, 0, 0, true),
                ("X", 0, 2, 0, 2, 0, 0, true),
                ("Z", 0, 0, 0, 0, 0, 0, true),
                ("B", 2, 4, 2, 4, 0, 0, true),
                ("C", -3, 3, -2, 4, 1, 1, false),
                ("Y", 2, 5, 2, 5, 0, 0, true),
            ]
        );
        assert_eq!(path(&net, &timings), ["A", "B", "X", "Y", "Z"]);
    }

    #[test]
    fn a_circle_is_named_from_where_the_walk_closed_it() {
        let ring = network(&[("A", 1, &[("C", "FS", 0)]), ("B", 1, &[("A", "FS", 0)]), ("C", 1, &[("B", "FS", 0)])]);
        let behind = network(&[
            ("S", 1, &[]),
            ("A", 1, &[("S", "FS", 0), ("C", "FS", 0)]),
            ("B", 1, &[("A", "FS", 0)]),
            ("C", 1, &[("B", "FS", 0)]),
        ]);
        for net in [ring, behind] {
            let cycle = net.compute().unwrap_err();
            assert_eq!(
                net.cycle_message(&cycle),
                "Cycle detected in activity network: A \u{2192} B \u{2192} C \u{2192} A"
            );
        }
    }

    fn tasks() -> Vec<Task> {
        let of = |(id, duration): (&str, i64)| Task { id: id.into(), duration, predecessors: Vec::new() };
        [("A", 3), ("B", 5), ("C", 2), ("D", 4), ("F", 1)].map(of).to_vec()
    }

    fn links(pairs: &[(&str, &str)]) -> Vec<(String, String)> {
        pairs.iter().map(|&(a, b)| (a.into(), b.into())).collect()
    }

    fn floats(found: &[Float]) -> Vec<Row<'_>> {
        found.iter().map(|f| (f.id.as_str(), f.es, f.ef, f.ls, f.lf, f.total_float, f.free_float, f.critical)).collect()
    }

    #[test]
    fn finish_to_start_only() {
        let found = finish_to_start(&tasks(), &links(&[("A", "B"), ("A", "C"), ("B", "D"), ("C", "D")])).unwrap();
        assert_eq!(
            floats(&found),
            [
                ("A", 0, 3, 0, 3, 0, 0, true),
                ("F", 0, 1, 11, 12, 11, 11, false),
                ("B", 3, 8, 3, 8, 0, 0, true),
                ("C", 3, 5, 6, 8, 3, 3, false),
                ("D", 8, 12, 8, 12, 0, 0, true),
            ]
        );
    }

    #[test]
    fn finish_to_start_leaves_a_circle_out() {
        let found = finish_to_start(&tasks(), &links(&[("A", "B"), ("B", "C"), ("C", "B"), ("A", "D")])).unwrap();
        assert_eq!(
            floats(&found),
            [("A", 0, 3, 0, 3, 0, 0, true), ("F", 0, 1, 6, 7, 6, 6, false), ("D", 3, 7, 3, 7, 0, 0, true)]
        );
    }
}
