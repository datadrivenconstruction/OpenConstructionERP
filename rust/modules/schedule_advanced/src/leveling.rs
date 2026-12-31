//! Resource leveling of a stored schedule: `level_preview` of the resource engine, over the critical
//! path of [`oe_core::cpm`]. Nothing is stored.

use std::{
    cmp::Reverse,
    collections::{BinaryHeap, HashMap, HashSet},
};

use oe_core::{
    Change, Ctx, Fields, Input, Principal, Reply, Stop, Written,
    body::{id, list},
    cpm,
    stored::failed,
    text,
};
use serde::{Serialize, Serializer};
use serde_json::Value;

use crate::{
    critical::SCHEDULE_OF,
    write::{done, opened},
};

const EPS: f64 = 1e-9;
/// Days of work beyond which the placement is left to Python.
const LONGEST: i64 = 20_000;
const ORIGIN: &str = "__origin__";

type Units = Vec<(String, f64)>;
type Runs = Vec<(i64, i64)>;

fn limit_of(value: &Value, whole: bool) -> Option<f64> {
    let number = if whole { value.as_i64().map(|n| n as f64) } else { value.as_f64() };
    number.filter(|n| *n == 0.0 || (1e-4..1e15).contains(&n.abs()))
}

fn limits(fields: &Fields, whole: bool) -> Result<HashMap<String, f64>, Stop> {
    let read = |value: &Value| {
        value
            .as_object()?
            .iter()
            .map(|(name, most)| {
                (text::py_strip(name) == name).then(|| limit_of(most, whole))?.map(|n| (name.clone(), n))
            })
            .collect::<Option<HashMap<_, _>>>()
    };
    fields.get("resource_limits", read)?.or(HashMap::new())
}

/// `LevelResourcesRequest`: whole limits.
pub struct Whole(HashMap<String, f64>);

impl Input for Whole {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(limits(fields, true)?))
    }
}

/// `LevelPreviewRequest`
pub struct Asked {
    limits: HashMap<String, f64>,
    splittable: HashSet<String>,
}

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["resource_limits", "splittable"])?;
        let splittable = fields.get("splittable", list(0, usize::MAX, id))?.or(Vec::new())?;
        Ok(Self { limits: limits(fields, false)?, splittable: splittable.into_iter().collect() })
    }
}

/// `required_resources` of the stored `resources` of one activity; a later name replaces an earlier.
pub(crate) fn needs(stored: Option<&str>) -> Result<Units, Stop> {
    let odd = || Stop::Forward("resources of another shape");
    let value: Value = serde_json::from_str(stored.unwrap_or("null")).map_err(|_| odd())?;
    let rows = match value {
        Value::Null => return Ok(Vec::new()),
        Value::Array(rows) => rows,
        _ => return Err(odd()),
    };
    let mut found: Units = Vec::new();
    for row in &rows {
        let Some(row) = row.as_object() else { continue };
        let name = match row.get("name") {
            Some(Value::String(name)) if !name.is_empty() => name,
            None | Some(Value::Null | Value::Bool(false) | Value::String(_)) => continue,
            Some(_) => return Err(odd()),
        };
        let count = match row.get("count") {
            None | Some(Value::Null | Value::Bool(false)) => 1,
            Some(Value::String(text)) if text.is_empty() => 1,
            Some(count) => match count.as_i64().filter(|n| n.unsigned_abs() <= 1_000_000_000) {
                Some(0) => 1,
                Some(count) => count,
                None => return Err(odd()),
            },
        };
        match found.iter_mut().find(|(held, _)| held == name) {
            Some(held) => held.1 = count as f64,
            None => found.push((name.clone(), count as f64)),
        }
    }
    Ok(found)
}

struct Network {
    activities: Vec<cpm::Activity>,
    needs: Vec<Units>,
}

async fn load(change: &mut Change, schedule: &str) -> Result<Network, Stop> {
    let rows: Vec<(String, i32, Option<String>)> =
        sqlx::query_as("SELECT id, duration_days, resources::text FROM oe_schedule_activity WHERE schedule_id = $1")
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
    let mut leading: HashMap<&str, Vec<(String, cpm::Link, i64)>> = HashMap::new();
    for (from, to, code, lag) in &links {
        let link = cpm::Link::read(code.as_deref().unwrap_or("FS"));
        leading.entry(to).or_default().push((from.clone(), link, i64::from(lag.unwrap_or(0))));
    }
    let mut found = Network { activities: Vec::new(), needs: Vec::new() };
    for (key, duration, resources) in &rows {
        found.needs.push(needs(resources.as_deref())?);
        found.activities.push(cpm::Activity {
            id: key.clone(),
            duration: i64::from(*duration),
            after: leading.remove(key.as_str()).unwrap_or_default(),
        });
    }
    Ok(found)
}

/// The critical path, in the order the engine gives its results.
fn timed(activities: &[cpm::Activity]) -> Result<Vec<(String, cpm::Timing)>, Stop> {
    let network = cpm::Network::new(activities).ok_or(Stop::Forward("a lag too large to add up"))?;
    let timings = network.compute().map_err(|_| Stop::Forward("a circle of links, which Python reports"))?;
    Ok(timings.into_iter().map(|t| (network.id(t.at).to_owned(), t)).collect())
}

/// `_DemandTimeline`
#[derive(Default)]
struct Taken(HashMap<String, HashMap<i64, f64>>);

impl Taken {
    fn fits(&self, start: i64, finish: i64, units: &Units, limits: &HashMap<String, f64>) -> bool {
        units.iter().filter(|(_, wanted)| *wanted > 0.0).all(|(name, wanted)| {
            let Some(&limit) = limits.get(name) else { return true };
            match self.0.get(name) {
                None => *wanted <= limit,
                Some(days) => (start..finish).all(|day| days.get(&day).copied().unwrap_or(0.0) + wanted <= limit + EPS),
            }
        })
    }

    fn add(&mut self, start: i64, finish: i64, units: &Units) {
        for (name, wanted) in units.iter().filter(|(_, wanted)| *wanted > 0.0) {
            let days = self.0.entry(name.clone()).or_default();
            (start..finish).for_each(|day| *days.entry(day).or_insert(0.0) += wanted);
        }
    }
}

fn place_split(
    earliest: i64,
    duration: i64,
    units: &Units,
    limits: &HashMap<String, f64>,
    taken: &Taken,
    ceiling: i64,
) -> Option<Runs> {
    let (mut runs, mut placed, mut day, mut open) = (Vec::new(), 0, earliest, None);
    while placed < duration && day <= ceiling {
        if taken.fits(day, day + 1, units, limits) {
            open.get_or_insert(day);
            placed += 1;
        } else if let Some(from) = open.take() {
            runs.push((from, day));
        }
        day += 1;
    }
    if let Some(from) = open {
        runs.push((from, day));
    }
    (placed >= duration).then_some(runs)
}

/// The highest demand of each resource, in the order the resources are first met.
struct Peaks(Units);

impl Serialize for Peaks {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.collect_map(self.0.iter().map(|(name, most)| (name, most)))
    }
}

fn peaks<'a>(placed: impl Iterator<Item = (&'a Units, Runs)>) -> Peaks {
    let mut lanes: Vec<(&str, HashMap<i64, f64>)> = Vec::new();
    for (units, runs) in placed {
        for (from, to) in runs {
            for day in from..to {
                for (name, wanted) in units.iter().filter(|(_, wanted)| *wanted > 0.0) {
                    let at = lanes.iter().position(|(held, _)| held == name).unwrap_or_else(|| {
                        lanes.push((name, HashMap::new()));
                        lanes.len() - 1
                    });
                    *lanes[at].1.entry(day).or_insert(0.0) += wanted;
                }
            }
        }
    }
    let most = |days: &HashMap<i64, f64>| days.values().copied().fold(f64::MIN, f64::max);
    Peaks(lanes.iter().map(|(name, days)| ((*name).to_owned(), most(days))).collect())
}

#[derive(Serialize)]
struct Shift {
    activity_id: String,
    base_es: i64,
    new_es: i64,
    delta: i64,
}

#[derive(Serialize)]
struct Run {
    start: i64,
    finish: i64,
}

#[derive(Serialize)]
struct Segment {
    activity_id: String,
    runs: Vec<Run>,
}

#[derive(Serialize)]
struct Unresolvable {
    activity_id: String,
    resource: String,
    required: f64,
    limit: f64,
}

struct Preview {
    shifts: Vec<Shift>,
    segments: Vec<Segment>,
    finish_delta_days: i64,
    base_finish_workday: i64,
    leveled_finish_workday: i64,
    unresolvable: Vec<Unresolvable>,
    peak_before: Peaks,
    peak_after: Peaks,
}

fn level(network: Network, limits: &HashMap<String, f64>, splittable: &HashSet<String>) -> Result<Preview, Stop> {
    let Network { mut activities, needs } = network;
    let count = activities.len();
    let duration: Vec<i64> = activities.iter().map(|a| a.duration.max(0)).collect();
    let total: i64 = duration.iter().sum();
    if total > LONGEST {
        return Err(Stop::Forward("a schedule too long to level here"));
    }
    let base = timed(&activities)?;
    let index: HashMap<&str, usize> = activities.iter().enumerate().map(|(at, a)| (a.id.as_str(), at)).collect();
    let mut early = vec![(0, 0); count];
    for (key, t) in &base {
        if t.early_finish.abs() > 1_000_000 {
            return Err(Stop::Forward("a schedule too long to level here"));
        }
        early[index[key.as_str()]] = (t.early_start, t.early_finish);
    }
    let peak_before = peaks(base.iter().map(|(key, t)| {
        let at = index[key.as_str()];
        (&needs[at], vec![(t.early_start, t.early_finish)])
    }));

    let mut by_id: Vec<usize> = (0..count).collect();
    by_id.sort_by(|&a, &b| activities[a].id.cmp(&activities[b].id));
    let mut unresolvable = Vec::new();
    let mut overloaded = HashSet::new();
    for &at in &by_id {
        for (name, wanted) in needs[at].iter().filter(|(_, wanted)| *wanted > 0.0) {
            if let Some(&limit) = limits.get(name)
                && *wanted > limit + EPS
            {
                overloaded.insert(at);
                unresolvable.push(Unresolvable {
                    activity_id: activities[at].id.clone(),
                    resource: name.clone(),
                    required: *wanted,
                    limit,
                });
            }
        }
    }

    // The links Python keeps: both ends in the schedule, and not onto itself.
    let before: Vec<Vec<(usize, cpm::Link, i64)>> = activities
        .iter()
        .enumerate()
        .map(|(at, a)| {
            let kept = |(from, link, lag): &(String, cpm::Link, i64)| {
                index.get(from.as_str()).filter(|&&from| from != at).map(|&from| (from, *link, *lag))
            };
            a.after.iter().filter_map(kept).collect()
        })
        .collect();

    let mut placed: Vec<Option<(i64, i64)>> = vec![None; count];
    let mut order = Vec::with_capacity(count);
    let mut split: Vec<(usize, Runs)> = Vec::new();
    if !limits.is_empty() {
        let mut priority: Vec<&(String, cpm::Timing)> = base.iter().collect();
        priority.sort_by(|a, b| (a.1.late_start, a.1.total_float, &a.0).cmp(&(b.1.late_start, b.1.total_float, &b.0)));
        let priority: Vec<usize> = priority.iter().map(|(key, _)| index[key.as_str()]).collect();
        let mut rank = vec![0; count];
        priority.iter().enumerate().for_each(|(place, &at)| rank[at] = place);
        // An activity is handed out once all before it are; among those the priority decides.
        let mut waiting = vec![0_usize; count];
        let mut after = vec![Vec::new(); count];
        for &at in &priority {
            let blockers: HashSet<usize> = before[at].iter().map(|link| link.0).collect();
            waiting[at] = blockers.len();
            blockers.iter().for_each(|&from| after[from].push(at));
        }
        let mut ready: BinaryHeap<Reverse<usize>> =
            priority.iter().filter(|&&at| waiting[at] == 0).map(|&at| Reverse(rank[at])).collect();
        let mut taken = Taken::default();
        while let Some(Reverse(place)) = ready.pop() {
            let at = priority[place];
            for &next in &after[at] {
                waiting[next] -= 1;
                if waiting[next] == 0 {
                    ready.push(Reverse(rank[next]));
                }
            }
            let (long, units) = (duration[at], &needs[at]);
            let mut earliest = early[at].0;
            for &(from, link, lag) in &before[at] {
                let Some((start, finish)) = placed[from] else { continue };
                earliest = earliest.max(match link {
                    cpm::Link::StartStart => start + lag,
                    cpm::Link::FinishFinish => finish + lag - long,
                    cpm::Link::StartFinish => start + lag - long,
                    cpm::Link::FinishStart => finish + lag,
                });
            }
            if earliest > 1_000_000 {
                return Err(Stop::Forward("a schedule too long to level here"));
            }
            let ceiling = earliest + total + 1;
            order.push(at);
            let fixed = long == 0 || units.is_empty() || overloaded.contains(&at);
            if !fixed
                && splittable.contains(&activities[at].id)
                && let Some(runs) = place_split(earliest, long, units, limits, &taken, ceiling)
                && runs.len() > 1
            {
                placed[at] = Some((runs[0].0, runs[runs.len() - 1].1));
                runs.iter().for_each(|&(from, to)| taken.add(from, to, units));
                split.push((at, runs));
                continue;
            }
            let mut start = earliest;
            while !fixed && start <= ceiling && !taken.fits(start, start + long, units, limits) {
                start += 1;
            }
            placed[at] = Some((start, start + long));
            taken.add(start, start + long, units);
        }
    }

    let mut new_start: Vec<i64> = early.iter().map(|e| e.0).collect();
    order.iter().for_each(|&at| {
        if let Some((start, _)) = placed[at] {
            new_start[at] = start;
        }
    });
    let shifts = by_id
        .iter()
        .filter(|&&at| new_start[at] != early[at].0)
        .map(|&at| Shift {
            activity_id: activities[at].id.clone(),
            base_es: early[at].0,
            new_es: new_start[at],
            delta: new_start[at] - early[at].0,
        })
        .collect();
    let segments = split
        .iter()
        .map(|(at, runs)| Segment {
            activity_id: activities[*at].id.clone(),
            runs: runs.iter().map(|&(start, finish)| Run { start, finish }).collect(),
        })
        .collect();
    let peak_after = peaks(activities.iter().enumerate().map(|(at, _)| {
        let runs = split.iter().find(|(held, _)| *held == at).map(|(_, runs)| runs.clone());
        (&needs[at], runs.unwrap_or_else(|| vec![(new_start[at], new_start[at] + duration[at])]))
    }));

    // The honest finish: the pass again, with every start held from an origin at day nought.
    drop(index);
    for (at, activity) in activities.iter_mut().enumerate() {
        if new_start[at] > 0 {
            activity.after.push((ORIGIN.to_owned(), cpm::Link::FinishStart, new_start[at]));
        }
    }
    activities.insert(0, cpm::Activity { id: ORIGIN.to_owned(), duration: 0, after: Vec::new() });
    let leveled = timed(&activities)?;
    let base_finish = base.iter().map(|(_, t)| t.early_finish).max().unwrap_or(0);
    let leveled_finish =
        leveled.iter().filter(|(key, _)| key != ORIGIN).map(|(_, t)| t.early_finish).max().unwrap_or(0);
    Ok(Preview {
        shifts,
        segments,
        finish_delta_days: (leveled_finish - base_finish).max(0),
        base_finish_workday: base_finish,
        leveled_finish_workday: leveled_finish,
        unresolvable,
        peak_before,
        peak_after,
    })
}

async fn leveled(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    limits: &HashMap<String, f64>,
    splittable: &HashSet<String>,
) -> Result<Preview, Stop> {
    let schedule = ctx.id("schedule_id")?;
    opened(ctx, user, change, SCHEDULE_OF, schedule, "Schedule not found").await?;
    level(load(change, schedule).await?, limits, splittable)
}

#[derive(Serialize)]
struct Moved<'a> {
    activity_id: &'a str,
    original_es: i64,
    shifted_es: i64,
    delta_days: i64,
}

#[derive(Serialize)]
struct Leveled<'a> {
    schedule_id: &'a str,
    shifts: Vec<Moved<'a>>,
    num_shifted: usize,
    unresolvable: &'a [Unresolvable],
}

pub async fn resources(ctx: Ctx, user: Principal, asked: Whole, mut change: Change) -> Result<Written, Stop> {
    let found = leveled(&ctx, &user, &mut change, &asked.0, &HashSet::new()).await?;
    let moved = found.shifts.iter().map(|s| Moved {
        activity_id: &s.activity_id,
        original_es: s.base_es,
        shifted_es: s.new_es,
        delta_days: s.delta,
    });
    let reply = Reply::json(&Leveled {
        schedule_id: ctx.id("schedule_id")?,
        shifts: moved.collect(),
        num_shifted: found.shifts.len(),
        unresolvable: &found.unresolvable,
    })?;
    Ok(done(change, reply))
}

#[derive(Serialize)]
struct Previewed<'a> {
    schedule_id: &'a str,
    num_shifted: usize,
    finish_delta_days: i64,
    base_finish_workday: i64,
    leveled_finish_workday: i64,
    shifts: &'a [Shift],
    segments: &'a [Segment],
    unresolvable: &'a [Unresolvable],
    peak_before: &'a Peaks,
    peak_after: &'a Peaks,
}

pub async fn preview(ctx: Ctx, user: Principal, asked: Asked, mut change: Change) -> Result<Written, Stop> {
    let found = leveled(&ctx, &user, &mut change, &asked.limits, &asked.splittable).await?;
    let reply = Reply::json(&Previewed {
        schedule_id: ctx.id("schedule_id")?,
        num_shifted: found.shifts.len(),
        finish_delta_days: found.finish_delta_days,
        base_finish_workday: found.base_finish_workday,
        leveled_finish_workday: found.leveled_finish_workday,
        shifts: &found.shifts,
        segments: &found.segments,
        unresolvable: &found.unresolvable,
        peak_before: &found.peak_before,
        peak_after: &found.peak_after,
    })?;
    Ok(done(change, reply))
}
