//! Levelling against finite capacity, `levelling.py`: one task after the other goes to the first
//! working day on which all its bookings fit. Days are counted from the first one of the plan.

use std::collections::{BTreeMap, BTreeSet, HashMap};

use oe_core::Stop;
use time::Date;

use crate::days::{Calendars, Working};

pub(crate) struct Booking {
    pub id: String,
    pub resource: String,
    pub first: Date,
    pub last: Date,
    pub percent: i64,
}

/// What moves as a whole. Both ends belong to it.
pub(crate) struct Task {
    pub id: String,
    pub first: Date,
    pub last: Date,
    pub bookings: Vec<Booking>,
    pub priority: i64,
    pub total_float: Option<i64>,
    pub movable: bool,
    pub project: Option<String>,
}

/// A dependency between two tasks, by their place in the list.
pub(crate) struct Link {
    pub before: usize,
    pub after: usize,
    pub kind: String,
    pub lag: i64,
}

pub(crate) struct Span {
    pub first: Date,
    pub last: Date,
    pub kind: String,
}

/// What shapes the capacity of one resource.
#[derive(Default)]
pub(crate) struct Capacity {
    pub percent: Option<i64>,
    pub country: Option<String>,
    pub absences: Vec<Span>,
    /// Where there are any, the resource is only there inside one of them.
    pub there: Vec<Span>,
}

impl Capacity {
    fn absent(&self, day: Date) -> bool {
        let covers = |spans: &[Span]| spans.iter().any(|span| span.first <= day && day <= span.last);
        covers(&self.absences) || !self.there.is_empty() && !covers(&self.there)
    }
}

pub(crate) struct Moved {
    pub task: usize,
    pub first: i64,
    pub last: i64,
    pub delay: i64,
    pub reason: Option<&'static str>,
    /// The new days of its bookings, in their order.
    pub bookings: Vec<(i64, i64)>,
}

#[derive(Debug, PartialEq)]
pub(crate) struct Unresolved {
    pub task: usize,
    pub reason: &'static str,
    pub resource: Option<String>,
    pub day: Option<i64>,
}

/// The load of one resource by day.
pub(crate) struct Load {
    pub known: bool,
    pub capacity: Vec<i64>,
    pub working: Vec<bool>,
    pub before: Vec<i64>,
    pub after: Vec<i64>,
}

impl Load {
    pub(crate) fn over(&self, load: &[i64]) -> usize {
        let over = |at: &usize| self.working[*at] && load[*at] > self.capacity[*at];
        if self.known { (0..load.len()).filter(over).count() } else { 0 }
    }
}

pub(crate) struct Levelled {
    pub origin: Date,
    pub moved: Vec<Moved>,
    pub unresolved: Vec<Unresolved>,
    /// In the order of the ids.
    pub loads: Vec<(String, Load)>,
    pub cycles: usize,
}

const FAR: Stop = Stop::Forward("a plan that reaches too far");
/// How far the days grow while no place is found.
const GRID: usize = 366 * 20;
/// More days than this are left to Python.
const MOST: usize = 366 * 60;

fn place(at: i64) -> Result<usize, Stop> {
    usize::try_from(at).map_err(|_| FAR)
}

#[allow(clippy::cast_possible_wrap)]
const fn count(at: usize) -> i64 {
    at as i64
}

/// Groups of tasks that depend on each other in a circle, each and all in the order of the ids.
pub(crate) fn cycles(tasks: &[Task], links: &[Link]) -> Vec<Vec<usize>> {
    const NEW: usize = usize::MAX;
    let mut next: Vec<Vec<usize>> = tasks.iter().map(|_| Vec::new()).collect();
    let mut own = BTreeSet::new();
    for link in links {
        if link.before == link.after {
            own.insert(link.before);
        } else {
            next[link.before].push(link.after);
        }
    }
    let (mut index, mut low) = (vec![NEW; tasks.len()], vec![NEW; tasks.len()]);
    let mut stacked = vec![false; tasks.len()];
    let (mut stack, mut found, mut counter) = (Vec::new(), Vec::new(), 0);
    for root in 0..tasks.len() {
        if index[root] != NEW {
            continue;
        }
        let mut work = vec![(root, 0)];
        while let Some((node, child)) = work.pop() {
            if child == 0 {
                index[node] = counter;
                low[node] = counter;
                counter += 1;
                stack.push(node);
                stacked[node] = true;
            }
            if let Some(&to) = next[node].get(child) {
                work.push((node, child + 1));
                if index[to] == NEW {
                    work.push((to, 0));
                } else if stacked[to] {
                    low[node] = low[node].min(index[to]);
                }
                continue;
            }
            if low[node] == index[node] {
                let mut group = Vec::new();
                while let Some(one) = stack.pop() {
                    stacked[one] = false;
                    group.push(one);
                    if one == node {
                        break;
                    }
                }
                if group.len() > 1 || own.contains(&node) {
                    group.sort_by(|a, b| tasks[*a].id.cmp(&tasks[*b].id));
                    found.push(group);
                }
            }
            if let Some((parent, _)) = work.last() {
                low[*parent] = low[*parent].min(low[node]);
            }
        }
    }
    found.sort_by(|a, b| tasks[a[0]].id.cmp(&tasks[b[0]].id));
    found
}

/// The working days of one calendar.
struct Days<'a> {
    calendar: Working<'a>,
    flags: Vec<bool>,
    /// The working days before each day.
    before: Vec<i64>,
    working: Vec<i64>,
}

impl Days<'_> {
    fn extend(&mut self, origin: Date, size: usize) -> Result<(), Stop> {
        for at in self.flags.len()..size {
            let works = self.calendar.works(day(origin, count(at))?)?;
            self.flags.push(works);
            self.before.push(self.before[at] + i64::from(works));
            if works {
                self.working.push(count(at));
            }
        }
        Ok(())
    }
}

/// The date of a day of the plan.
pub(crate) fn day(origin: Date, at: i64) -> Result<Date, Stop> {
    origin.checked_add(time::Duration::days(at)).ok_or(FAR)
}

struct Row<'a> {
    capacity: &'a Capacity,
    days: usize,
    free: Vec<i64>,
    before: Vec<i64>,
    after: Vec<i64>,
}

struct Grid<'a> {
    origin: Date,
    size: usize,
    calendars: &'a Calendars,
    days: Vec<Days<'a>>,
    countries: HashMap<Option<&'a str>, usize>,
    rows: BTreeMap<&'a str, Row<'a>>,
}

impl<'a> Grid<'a> {
    fn days_for(&mut self, country: Option<&'a str>) -> Result<usize, Stop> {
        if let Some(at) = self.countries.get(&country) {
            return Ok(*at);
        }
        let mut days =
            Days { calendar: self.calendars.of(country), flags: Vec::new(), before: vec![0], working: Vec::new() };
        days.extend(self.origin, self.size)?;
        self.days.push(days);
        self.countries.insert(country, self.days.len() - 1);
        Ok(self.days.len() - 1)
    }

    fn ensure(&mut self, size: i64) -> Result<(), Stop> {
        let size = place(size)?;
        if size <= self.size {
            return Ok(());
        }
        let size = size.max(self.size * 2).min(size.max(GRID));
        if size > MOST {
            return Err(FAR);
        }
        for days in &mut self.days {
            days.extend(self.origin, size)?;
        }
        for row in self.rows.values_mut() {
            let full = row.capacity.percent.unwrap_or(0).max(0);
            for at in self.size..size {
                let on = row.capacity.percent.is_some()
                    && self.days[row.days].flags[at]
                    && !row.capacity.absent(day(self.origin, count(at))?);
                row.free.push(if on { full } else { 0 });
            }
            row.before.resize(size, 0);
            row.after.resize(size, 0);
        }
        self.size = size;
        Ok(())
    }

    /// The working day number `nth`, if there is one within the days Python looks at.
    fn working(&mut self, days: usize, nth: i64) -> Result<Option<i64>, Stop> {
        let nth = place(nth)?;
        while nth >= self.days[days].working.len() {
            if self.size >= GRID {
                return Ok(None);
            }
            self.ensure(count(self.size) * 2)?;
        }
        Ok(Some(self.days[days].working[nth]))
    }

    fn add(&mut self, booking: &Booking, (first, last): (i64, i64), before: bool) -> Result<(), Stop> {
        self.ensure(last + 1)?;
        let row = self.rows.get_mut(booking.resource.as_str()).ok_or(FAR)?;
        let load = if before { &mut row.before } else { &mut row.after };
        let (first, last) = (place(first)?, place(last)?);
        let days = self.days[row.days].flags.iter().zip(load.iter_mut());
        for (_, load) in days.skip(first).take((last + 1).saturating_sub(first)).filter(|(works, _)| **works) {
            *load += booking.percent;
        }
        Ok(())
    }

    /// The last day on which the booking would exceed what is left.
    fn clash(&mut self, booking: &Booking, (first, last): (i64, i64)) -> Result<Option<i64>, Stop> {
        self.ensure(last + 1)?;
        let row = self.rows.get(booking.resource.as_str()).ok_or(FAR)?;
        if row.capacity.percent.is_none() {
            return Ok(None);
        }
        let flags = &self.days[row.days].flags;
        let full = |at: &usize| flags[*at] && row.after[*at] + booking.percent > row.free[*at];
        Ok((place(first)?..=place(last)?).rev().find(full).map(count))
    }
}

/// A booking in working days: how many after the start of the task it begins and how many it has.
struct Part {
    offset: i64,
    length: i64,
    first: i64,
    last: i64,
}

/// A task in working days, so that it can begin on any of them.
struct Shape {
    days: usize,
    first: i64,
    last: i64,
    length: i64,
    parts: Vec<Part>,
}

type Laid = (i64, Vec<(i64, i64)>);

impl Shape {
    fn new<'a>(task: &'a Task, grid: &mut Grid<'a>) -> Result<Self, Stop> {
        let of_first = task.bookings.first().and_then(|booking| grid.rows.get(booking.resource.as_str()));
        let country = of_first.and_then(|row| row.capacity.country.as_deref());
        let days = grid.days_for(country)?;
        let at = |day: Date| (day - grid.origin).whole_days();
        let (first, last) = (at(task.first), at(task.last));
        let spans: Vec<(i64, i64)> =
            task.bookings.iter().map(|booking| (at(booking.first), at(booking.last))).collect();
        grid.ensure(spans.iter().map(|span| span.1).fold(last, i64::max) + 2)?;
        let before = &grid.days[days].before;
        let worked = |at: i64| Ok::<_, Stop>(before[place(at)?]);
        let parts = spans.into_iter().map(|(from, to)| -> Result<Part, Stop> {
            Ok(Part {
                offset: worked(from)? - worked(first)?,
                length: worked(to + 1)? - worked(from)?,
                first: from,
                last: to,
            })
        });
        let parts = parts.collect::<Result<_, Stop>>()?;
        Ok(Self { days, first, last, length: worked(last + 1)? - worked(first)?, parts })
    }

    /// The end of the task and the days of its bookings when it begins on `start`.
    fn lay(&self, grid: &mut Grid<'_>, start: i64) -> Result<Option<Laid>, Stop> {
        if start == self.first {
            return Ok(Some((self.last, self.parts.iter().map(|part| (part.first, part.last)).collect())));
        }
        let base = grid.days[self.days].before[place(start)?];
        let last = if self.length > 0 {
            let Some(last) = grid.working(self.days, base + self.length - 1)? else { return Ok(None) };
            last
        } else {
            start + self.last - self.first
        };
        let mut spans = Vec::new();
        for part in &self.parts {
            if part.length <= 0 {
                let first = start + part.first - self.first;
                spans.push((first, first + part.last - part.first));
                continue;
            }
            let first = grid.working(self.days, base + part.offset)?;
            let last = grid.working(self.days, base + part.offset + part.length - 1)?;
            let (Some(first), Some(last)) = (first, last) else { return Ok(None) };
            spans.push((first, last));
        }
        Ok(Some((last, spans)))
    }
}

/// The first day the links allow. `placed` has the first and last day of what stands already.
fn bound(length: i64, links: &[&Link], placed: &[Option<(i64, i64)>]) -> Option<i64> {
    let of = |link: &&Link| {
        let (first, last) = placed[link.before]?;
        Some(match link.kind.as_str() {
            "SS" => first + link.lag,
            "FF" => last + link.lag - length,
            "SF" => first + link.lag - length,
            _ => last + 1 + link.lag,
        })
    };
    links.iter().filter_map(of).max()
}

fn put<'a>(
    at: usize,
    task: &'a Task,
    bound: Option<i64>,
    grid: &mut Grid<'a>,
    most: i64,
    unresolved: &mut Vec<Unresolved>,
) -> Result<Moved, Stop> {
    let shape = Shape::new(task, grid)?;
    let mut first = shape.first;
    if let Some(bound) = bound.filter(|bound| *bound > shape.first) {
        grid.ensure(bound + 2)?;
        let nth = grid.days[shape.days].before[place(bound)?];
        first = grid.working(shape.days, nth)?.filter(|day| *day != 0).unwrap_or(bound);
    }
    let failure = |reason, resource: Option<&str>, day| {
        Some(Unresolved { task: at, reason, resource: resource.map(str::to_owned), day })
    };
    let too_much = |booking: &&Booking| {
        let row = grid.rows.get(booking.resource.as_str());
        row.and_then(|row| row.capacity.percent).is_some_and(|percent| booking.percent > percent.max(0))
    };
    let mut failed = task
        .bookings
        .iter()
        .find(too_much)
        .and_then(|booking| failure("exceeds_capacity", Some(&booking.resource), None));
    let mut start = first;
    let mut laid = None;
    while failed.is_none() {
        laid = shape.lay(grid, start)?;
        let Some((_, spans)) = &laid else {
            failed = failure("no_slot_in_horizon", None, None);
            break;
        };
        let mut clash = None;
        for ((booking, part), span) in task.bookings.iter().zip(&shape.parts).zip(spans) {
            if let Some(day) = grid.clash(booking, *span)? {
                clash = Some((day, if part.length > 0 { part.offset } else { 0 }, booking.resource.as_str()));
                break;
            }
        }
        let Some((day, offset, resource)) = clash else { break };
        // Every start that still lays this booking over that day clashes again.
        let passed = grid.days[shape.days].before[place(day + 1)?];
        let mut next = grid.working(shape.days, (passed - offset).max(0))?;
        if next.is_some_and(|next| next <= start) {
            let nth = grid.days[shape.days].before[place(start + 1)?];
            next = grid.working(shape.days, nth)?;
        }
        match next.filter(|next| *next <= first + most) {
            Some(next) => start = next,
            None => failed = failure("no_slot_in_horizon", Some(resource), Some(day)),
        }
    }
    if let Some(failed) = failed {
        unresolved.push(failed);
        start = first;
        laid = shape.lay(grid, start)?;
    }
    if laid.is_none() {
        start = shape.first;
        laid = shape.lay(grid, start)?;
    }
    let (last, spans) = laid.ok_or(FAR)?;
    for (booking, span) in task.bookings.iter().zip(&spans) {
        grid.add(booking, *span, false)?;
    }
    let moved = start != shape.first;
    let reason = if start > first { "capacity" } else { "predecessor" };
    Ok(Moved {
        task: at,
        first: start,
        last,
        delay: start - shape.first,
        reason: moved.then_some(reason),
        bookings: if moved { spans } else { Vec::new() },
    })
}

/// `level`. `ranks` are the projects that were ranked, the first one at 0.
pub(crate) fn level(
    tasks: &[Task],
    links: &[Link],
    capacities: &BTreeMap<String, Capacity>,
    calendars: &Calendars,
    most_delay: i64,
    ranks: &HashMap<&str, usize>,
) -> Result<Levelled, Stop> {
    let firsts = tasks.iter().flat_map(|task| task.bookings.iter().map(|one| one.first).chain([task.first]));
    let lasts = tasks.iter().flat_map(|task| task.bookings.iter().map(|one| one.last).chain([task.last]));
    let (Some(origin), Some(end)) = (firsts.min(), lasts.max()) else {
        return Ok(Levelled {
            origin: Date::MIN,
            moved: Vec::new(),
            unresolved: Vec::new(),
            loads: Vec::new(),
            cycles: 0,
        });
    };
    let at = |day: Date| (day - origin).whole_days();
    let circles = cycles(tasks, links);
    let mut circled = vec![false; tasks.len()];
    circles.iter().flatten().for_each(|task| circled[*task] = true);

    let mut grid =
        Grid { origin, size: 0, calendars, days: Vec::new(), countries: HashMap::new(), rows: BTreeMap::new() };
    for booking in tasks.iter().flat_map(|task| &task.bookings) {
        if !grid.rows.contains_key(booking.resource.as_str()) {
            let (id, capacity) = capacities.get_key_value(&booking.resource).ok_or(FAR)?;
            let days = grid.days_for(capacity.country.as_deref())?;
            let row = Row { capacity, days, free: Vec::new(), before: Vec::new(), after: Vec::new() };
            grid.rows.insert(id.as_str(), row);
        }
    }
    grid.ensure(at(end) + most_delay + 16)?;
    for booking in tasks.iter().flat_map(|task| &task.bookings) {
        grid.add(booking, (at(booking.first), at(booking.last)), true)?;
    }

    let mut by_id: Vec<usize> = (0..tasks.len()).collect();
    by_id.sort_by(|a, b| tasks[*a].id.cmp(&tasks[*b].id));
    let fixed = |task: usize| !tasks[task].movable || circled[task];
    let mut placed: Vec<Option<(i64, i64)>> = vec![None; tasks.len()];
    for &task in by_id.iter().filter(|task| fixed(**task)) {
        placed[task] = Some((at(tasks[task].first), at(tasks[task].last)));
        for booking in &tasks[task].bookings {
            grid.add(booking, (at(booking.first), at(booking.last)), false)?;
        }
    }
    let in_circle = circles.iter().flatten();
    let mut unresolved: Vec<Unresolved> =
        in_circle.map(|task| Unresolved { task: *task, reason: "cycle", resource: None, day: None }).collect();

    let mut before: Vec<Vec<&Link>> = tasks.iter().map(|_| Vec::new()).collect();
    let mut after: Vec<Vec<usize>> = tasks.iter().map(|_| Vec::new()).collect();
    for link in links.iter().filter(|link| !circled[link.before] || !circled[link.after]) {
        before[link.after].push(link);
        after[link.before].push(link.after);
    }
    let mut waits: Vec<usize> = before.iter().map(Vec::len).collect();
    let unranked = ranks.values().max().map_or(0, |last| last + 1);
    let key = |at: usize| {
        let task = &tasks[at];
        let rank = task.project.as_deref().and_then(|project| ranks.get(project)).copied().unwrap_or(unranked);
        (rank, task.priority, task.total_float.unwrap_or(1_000_000_000), task.first, task.id.as_str(), at)
    };
    let mut ready: BTreeSet<_> = (0..tasks.len()).filter(|task| waits[*task] == 0).map(key).collect();
    let mut moved = Vec::new();
    while let Some((.., task)) = ready.pop_first() {
        if !fixed(task) {
            let length = (tasks[task].last - tasks[task].first).whole_days();
            let bound = bound(length, &before[task], &placed);
            let found = put(task, &tasks[task], bound, &mut grid, most_delay, &mut unresolved)?;
            placed[task] = Some((found.first, found.last));
            if found.delay != 0 || found.last != at(tasks[task].last) {
                moved.push(found);
            }
        }
        for &next in &after[task] {
            waits[next] -= 1;
            if waits[next] == 0 {
                ready.insert(key(next));
            }
        }
    }

    let mut flagged: BTreeSet<(usize, String)> =
        unresolved.iter().filter_map(|one| Some((one.task, one.resource.clone()?))).collect();
    for &task in by_id.iter().filter(|task| fixed(**task) && !circled[**task]) {
        for booking in &tasks[task].bookings {
            let row = grid.rows.get(booking.resource.as_str()).ok_or(FAR)?;
            if row.capacity.percent.is_none() || flagged.contains(&(task, booking.resource.clone())) {
                continue;
            }
            let flags = &grid.days[row.days].flags;
            let over = |at: &usize| flags[*at] && row.after[*at] > row.free[*at];
            if let Some(day) = (place(at(booking.first))?..=place(at(booking.last))?).find(over) {
                let resource = Some(booking.resource.clone());
                unresolved.push(Unresolved { task, reason: "fixed_task_overload", resource, day: Some(count(day)) });
                flagged.insert((task, booking.resource.clone()));
            }
        }
    }
    unresolved.sort_by(|a, b| {
        let key = |one: &Unresolved| (tasks[one.task].id.clone(), one.reason, one.resource.clone());
        key(a).cmp(&key(b))
    });
    let Grid { days, rows, .. } = grid;
    let loads = rows.into_iter().map(|(id, row)| {
        let working = days[row.days].flags.clone();
        let known = row.capacity.percent.is_some();
        (id.to_owned(), Load { known, capacity: row.free, working, before: row.before, after: row.after })
    });
    Ok(Levelled { origin, moved, unresolved, loads: loads.collect(), cycles: circles.len() })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::days::tests::{calendars, day as date};

    fn task(id: &str, first: &str, last: &str, load: Option<(&str, i64)>, priority: i64) -> Task {
        let (first, last) = (date(first), date(last));
        let bookings = load
            .map(|(resource, percent)| Booking {
                id: format!("b-{id}"),
                resource: resource.into(),
                first,
                last,
                percent,
            })
            .into_iter()
            .collect();
        Task { id: id.into(), first, last, bookings, priority, total_float: None, movable: true, project: None }
    }

    fn link(before: usize, after: usize, kind: &str, lag: i64) -> Link {
        Link { before, after, kind: kind.into(), lag }
    }

    /// The numbers are those of `levelling.level` for the same plan.
    #[test]
    fn what_python_levels() {
        let tasks = [
            task("a", "2026-05-04", "2026-05-06", Some(("r", 80)), 1),
            task("b", "2026-05-04", "2026-05-05", Some(("r", 50)), 3),
            task("c", "2026-05-05", "2026-05-05", Some(("s", 120)), 3),
            task("d", "2026-05-06", "2026-05-07", None, 3),
            task("e", "2026-05-04", "2026-05-04", None, 3),
            task("f", "2026-05-04", "2026-05-04", None, 3),
        ];
        let links = [link(1, 3, "FS", 0), link(4, 5, "FS", 0), link(5, 4, "SS", 1)];
        let away = Span { first: date("2026-05-08"), last: date("2026-05-08"), kind: "leave".into() };
        let capacities = BTreeMap::from([
            ("r".to_owned(), Capacity { percent: Some(100), absences: vec![away], ..Capacity::default() }),
            ("s".to_owned(), Capacity { percent: Some(100), ..Capacity::default() }),
        ]);
        let found = level(&tasks, &links, &capacities, &calendars(), 30, &HashMap::new()).ok().unwrap();
        let on = |at: i64| day(found.origin, at).ok().unwrap();
        let moved: Vec<_> =
            found.moved.iter().map(|one| (one.task, on(one.first), on(one.last), one.delay, one.reason)).collect();
        assert_eq!(
            moved,
            [
                (1, date("2026-05-11"), date("2026-05-12"), 7, Some("capacity")),
                (3, date("2026-05-13"), date("2026-05-14"), 7, Some("predecessor")),
            ]
        );
        let unresolved: Vec<_> =
            found.unresolved.iter().map(|one| (one.task, one.reason, one.resource.as_deref())).collect();
        assert_eq!(unresolved, [(2, "exceeds_capacity", Some("s")), (4, "cycle", None), (5, "cycle", None)]);
        assert_eq!(found.cycles, 1);
        let load = &found.loads[0].1;
        assert_eq!((load.over(&load.before), load.over(&load.after)), (2, 0));
    }

    #[test]
    fn what_stays_is_only_reported() {
        let mut tasks = [
            task("a", "2026-05-04", "2026-05-05", Some(("r", 80)), 1),
            task("b", "2026-05-05", "2026-05-06", Some(("r", 50)), 3),
        ];
        for task in &mut tasks {
            task.movable = false;
        }
        let capacities = BTreeMap::from([("r".to_owned(), Capacity { percent: Some(100), ..Capacity::default() })]);
        let found = level(&tasks, &[], &capacities, &calendars(), 30, &HashMap::new()).ok().unwrap();
        assert!(found.moved.is_empty());
        let days: Vec<_> = found.unresolved.iter().map(|one| (one.reason, one.day)).collect();
        assert!(!days.is_empty() && days.iter().all(|(reason, _)| *reason == "fixed_task_overload"));
    }
}
