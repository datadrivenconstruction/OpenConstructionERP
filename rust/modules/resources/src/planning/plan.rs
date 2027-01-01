//! The plan of a window as levelling reads it, `levelling_service.py`: bookings, the activities they
//! belong to with their links, and what shapes the capacity of each resource.

use std::collections::{BTreeMap, HashMap, HashSet};

use oe_core::{Ctx, Fields, Stop, body, json::dumps, num::float_of, stored::Record, text};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use sqlx::{FromRow, PgConnection};
use time::{Date, Duration};

use super::{Bucket, Finding, Load, Move, Preview, Project, Unresolved, named};
use crate::{
    days::{Calendars, repeats},
    engine::{Booking, Capacity, Levelled, Link, Span, Task, cycles, day, level},
    workforce::said,
    write::isoformat,
    written,
};

const SHAPE: Stop = Stop::Forward("levelling parameters of another shape");
const FAR: Stop = Stop::Forward("a window outside the calendar");
/// The weeks the load of a resource is shown for.
const WEEKS: usize = 53;

fn later(day: Date, days: i64) -> Result<Date, Stop> {
    day.checked_add(Duration::days(days)).ok_or(FAR)
}

/// `LevellingParams`
pub(crate) struct Params {
    start: Date,
    end: Date,
    pub(crate) project: Option<String>,
    most_delay: i64,
    /// The projects that were ranked, the first one before the others.
    priority: Vec<String>,
}

impl Params {
    /// `LevellingRequest`
    pub(crate) fn sent(fields: &Fields) -> Result<Self, Stop> {
        let params = Self {
            start: fields.get("start", body::day)?.required()?,
            end: fields.get("end", body::day)?.required()?,
            project: fields.get("project_id", body::id)?.optional(),
            most_delay: fields.get("max_delay_days", body::whole(1, 365))?.or(90)?,
            priority: fields.get("project_priority", body::list(0, 200, body::id))?.or(Vec::new())?,
        };
        let days = (params.end - params.start).whole_days();
        let once: HashSet<&String> = params.priority.iter().collect();
        if !(1..=731).contains(&days) || once.len() != params.priority.len() {
            return Err(Stop::Forward("a window or an order of projects that Python refuses"));
        }
        Ok(params)
    }

    /// The parameters a scenario was saved with.
    fn stored(saved: &Record) -> Result<Self, Stop> {
        let on = |key: &str| saved.get(key).and_then(body::day).ok_or(SHAPE);
        let priority = match saved.get("project_priority") {
            None | Some(Value::Null) => Vec::new(),
            Some(Value::Array(ids)) => ids.iter().map(body::id).collect::<Option<_>>().ok_or(SHAPE)?,
            Some(_) => return Err(SHAPE),
        };
        let most_delay = match saved.get("max_delay_days") {
            None => 90,
            Some(days) => days.as_i64().filter(|days| (0..=3660).contains(days)).ok_or(SHAPE)?,
        };
        let project = named(saved.get("project_id"))?.map(str::to_owned);
        Ok(Self { start: on("start")?, end: on("end")?, project, most_delay, priority })
    }

    /// `as_json`
    fn told(&self) -> Map<String, Value> {
        let mut told = Map::new();
        told.insert("start".into(), written(self.start).into());
        told.insert("end".into(), written(self.end).into());
        told.insert("project_id".into(), json!(self.project));
        told.insert("max_delay_days".into(), self.most_delay.into());
        if !self.priority.is_empty() {
            told.insert("project_priority".into(), json!(self.priority));
        }
        told
    }

    fn ranks(&self) -> HashMap<&str, usize> {
        self.priority.iter().enumerate().map(|(rank, id)| (id.as_str(), rank)).collect()
    }
}

#[derive(Clone, FromRow)]
struct Booked {
    id: String,
    resource_id: String,
    project_id: Option<String>,
    activity_id: Option<String>,
    status: String,
    percent: i64,
    priority: i64,
    first: Date,
    last: Date,
    start_at: String,
    end_at: String,
}

impl Booked {
    fn load(&self) -> Booking {
        Booking {
            id: self.id.clone(),
            resource: self.resource_id.clone(),
            first: self.first,
            last: self.last,
            percent: self.percent,
        }
    }
}

/// The whole days of `start_at` and `end_at`, `booking_days`. The end does not belong to them.
macro_rules! whole_days {
    () => {
        "(start_at AT TIME ZONE 'UTC')::date AS first, (CASE WHEN end_at > start_at \
         THEN (end_at - interval '1 microsecond') AT TIME ZONE 'UTC' ELSE start_at AT TIME ZONE 'UTC' END)::date \
         AS last"
    };
}

/// The bookings that count, up to the condition.
macro_rules! bookings {
    ($condition:literal) => {
        concat!(
            "SELECT id, resource_id, project_id, activity_id, status, \
             COALESCE(allocation_percent, 0)::bigint AS percent, \
             COALESCE(NULLIF(priority, 0), 3)::bigint AS priority, ",
            whole_days!(),
            ", ",
            isoformat!("start_at"),
            " AS start_at, ",
            isoformat!("end_at"),
            " AS end_at FROM oe_resources_assignment \
             WHERE status IN ('proposed', 'confirmed', 'in_progress') AND ",
            $condition
        )
    };
}

const IN_WINDOW: &str = bookings!(
    "start_at < $2::date::timestamp AT TIME ZONE 'UTC' AND end_at > $1::date::timestamp AT TIME ZONE 'UTC' \
     AND ($3::text IS NULL OR project_id = $3) ORDER BY oe_resources_assignment.start_at"
);
const ELSEWHERE: &str = bookings!(
    "start_at < $2::date::timestamp AT TIME ZONE 'UTC' AND end_at > $1::date::timestamp AT TIME ZONE 'UTC' \
     AND project_id IS DISTINCT FROM $3 AND resource_id = ANY($4) ORDER BY oe_resources_assignment.start_at"
);
const OF_ACTIVITIES: &str = bookings!("activity_id = ANY($1)");

#[derive(FromRow)]
struct Activity {
    id: String,
    schedule_id: String,
    parent_id: Option<String>,
    activity_type: String,
    name: String,
    code: String,
    start_date: String,
    end_date: String,
    status: String,
    begun: bool,
    progress: String,
    total_float: Option<i64>,
}

#[derive(FromRow)]
struct Resource {
    id: String,
    name: String,
    code: String,
    capacity: Option<i64>,
    contact_id: Option<String>,
    home_project_id: Option<String>,
    metadata: String,
}

/// `_as_date` of the validators: the day of a date or a moment as text.
fn as_day(value: &str) -> Result<Option<Date>, Stop> {
    let value = text::py_strip(value);
    let head: String = value.chars().take(10).collect();
    let dashed = head.len() == 10 && head.as_bytes()[4] == b'-' && head.as_bytes()[7] == b'-';
    match text::day(&head) {
        None if !dashed && value.starts_with(|first: char| first.is_ascii_digit()) => {
            Err(Stop::Forward("an activity with a date in another form"))
        }
        found => Ok(found),
    }
}

/// What a task stands for.
struct About {
    kind: &'static str,
    label: String,
    project: Option<String>,
    /// Id, start and end of the activity as they are stored.
    activity: Option<(String, String, String)>,
    bookings: Vec<Booked>,
}

/// `LevellingInput`. `about` has an entry for each of the tasks, in their order.
pub(crate) struct Plan {
    params: Params,
    tasks: Vec<Task>,
    about: Vec<About>,
    links: Vec<Link>,
    capacities: BTreeMap<String, Capacity>,
    /// Name and code.
    resources: HashMap<String, (String, String)>,
    names: HashMap<String, String>,
    active: HashSet<String>,
    pub(crate) hash: String,
}

/// An activity or booking an applied levelling moved, with the dates as they are stored.
#[derive(Serialize)]
pub(crate) struct Shifted {
    pub(crate) id: String,
    project_id: Option<String>,
    old_start: String,
    old_end: String,
    pub(crate) new_start: String,
    pub(crate) new_end: String,
}

/// What belongs to both lists counts once, in the place it was first.
fn together(first: Vec<Booked>, second: Vec<Booked>) -> Vec<Booked> {
    let mut seen = HashSet::new();
    first.into_iter().chain(second).filter(|one| seen.insert(one.id.clone())).collect()
}

async fn activities(db: &mut PgConnection, bookings: &[Booked]) -> Result<(Vec<Activity>, Vec<Found>), Stop> {
    let ids: Vec<&str> = bookings.iter().filter_map(|one| one.activity_id.as_deref()).collect();
    if ids.is_empty() {
        return Ok((Vec::new(), Vec::new()));
    }
    let schedules: Vec<String> =
        sqlx::query_scalar("SELECT DISTINCT schedule_id FROM oe_schedule_activity WHERE id = ANY($1)")
            .bind(&ids)
            .fetch_all(&mut *db)
            .await?;
    let mut rows: Vec<Activity> = sqlx::query_as(
        "SELECT id, schedule_id, parent_id, activity_type, name, \
         COALESCE(NULLIF(activity_code, ''), wbs_code) AS code, start_date, end_date, status, \
         COALESCE(actual_start, '') <> '' AS begun, progress_pct AS progress, \
         COALESCE(total_float, CASE WHEN is_critical THEN 0 END)::bigint AS total_float \
         FROM oe_schedule_activity WHERE schedule_id = ANY($1)",
    )
    .bind(&schedules)
    .fetch_all(&mut *db)
    .await?;
    let parents: HashSet<String> = rows.iter().filter_map(|row| row.parent_id.clone()).collect();
    rows.retain(|row| !parents.contains(&row.id) && row.activity_type != "summary");
    let links: Vec<Found> = sqlx::query_as(
        "SELECT predecessor_id, successor_id, relationship_type, COALESCE(lag_days, 0)::bigint \
         FROM oe_schedule_relationship WHERE schedule_id = ANY($1)",
    )
    .bind(&schedules)
    .fetch_all(&mut *db)
    .await?;
    Ok((rows, links))
}

/// A link of two activities: both ids, its kind and its lag.
type Found = (String, String, String, i64);

/// `resource_calendars`
async fn capacities(
    db: &mut PgConnection,
    resources: &[Resource],
    countries: &HashMap<String, String>,
    from: Date,
    until: Date,
) -> Result<BTreeMap<String, Capacity>, Stop> {
    let mut found = BTreeMap::new();
    for resource in resources {
        let about = match serde_json::from_str(&resource.metadata) {
            Ok(Value::Object(fields)) => fields,
            Ok(Value::Null) => Map::new(),
            _ => return Err(Stop::Forward("metadata of a resource in another shape")),
        };
        let country = match said(about.get("country_code"))? {
            Some(country) => Some(country.to_owned()),
            None => resource.home_project_id.as_ref().and_then(|project| countries.get(project)).cloned(),
        };
        let capacity = Capacity { percent: resource.capacity, country, ..Capacity::default() };
        found.insert(resource.id.clone(), capacity);
    }
    let ids: Vec<&str> = resources.iter().map(|resource| resource.id.as_str()).collect();
    let windows: Vec<(String, String, Date, Date, String)> = sqlx::query_as(concat!(
        "SELECT resource_id, window_type, ",
        whole_days!(),
        ", COALESCE(recurrence_rule, '') FROM oe_resources_availability_window WHERE resource_id = ANY($1) \
         AND end_at >= $2::date::timestamp AT TIME ZONE 'UTC' AND start_at <= $3::date::timestamp AT TIME ZONE 'UTC' \
         ORDER BY start_at"
    ))
    .bind(&ids)
    .bind(from)
    .bind(until)
    .fetch_all(&mut *db)
    .await?;
    for (resource, kind, first, last, rule) in windows {
        let Some(capacity) = found.get_mut(&resource) else { continue };
        let length = (last - first).whole_days();
        let mut starts = if rule.is_empty() { Vec::new() } else { repeats(&rule, first, from, until)? };
        if starts.is_empty() {
            starts.push(first);
        }
        let away = matches!(kind.as_str(), "unavailable" | "holiday" | "sick");
        let spans = if away { &mut capacity.absences } else { &mut capacity.there };
        for first in starts {
            let last = later(first, length)?;
            if first <= until && last >= from {
                spans.push(Span { first, last, kind: kind.clone() });
            }
        }
    }
    let contacts: Vec<&str> = resources.iter().filter_map(|resource| resource.contact_id.as_deref()).collect();
    if contacts.is_empty() {
        return Ok(found);
    }
    let leave: Vec<(String, Date, Date)> = sqlx::query_as(
        "SELECT m.contact_id, l.from_date, GREATEST(l.from_date, l.to_date) FROM oe_teams_roster_member m \
         JOIN oe_staffing_file f ON f.roster_member_id = m.id \
         JOIN oe_staffing_leave l ON l.personnel_file_id = f.id \
         WHERE m.contact_id = ANY($1) AND l.status IN ('approved', 'taken') AND l.from_date < $3 AND l.to_date >= $2",
    )
    .bind(&contacts)
    .bind(from)
    .bind(until)
    .fetch_all(&mut *db)
    .await?;
    for (contact, first, last) in leave {
        for resource in resources.iter().filter(|resource| resource.contact_id.as_ref() == Some(&contact)) {
            if let Some(capacity) = found.get_mut(&resource.id) {
                capacity.absences.push(Span { first, last, kind: "leave".to_owned() });
            }
        }
    }
    Ok(found)
}

/// `_freeze_beyond_window`: what starts after the window stays, unless a link can push it.
fn freeze(tasks: &mut [Task], links: &[Link], end: Date) {
    let mut reached: Vec<bool> = tasks.iter().map(|task| task.movable && task.first < end).collect();
    let mut open: Vec<usize> = (0..tasks.len()).filter(|task| reached[*task]).collect();
    let mut next: Vec<Vec<usize>> = tasks.iter().map(|_| Vec::new()).collect();
    for link in links {
        next[link.before].push(link.after);
    }
    while let Some(task) = open.pop() {
        for &after in &next[task] {
            if !reached[after] {
                reached[after] = true;
                open.push(after);
            }
        }
    }
    for (task, reached) in tasks.iter_mut().zip(reached) {
        task.movable = task.movable && reached;
    }
}

/// `fingerprint`: the keys in order, as `sort_keys` writes them.
fn fingerprint(params: &Params, tasks: &[Task], links: &[Link], capacities: &BTreeMap<String, Capacity>) -> String {
    let calendars = capacities.iter().map(|(id, capacity)| {
        let mut absences: Vec<[String; 3]> =
            capacity.absences.iter().map(|span| [written(span.first), written(span.last), span.kind.clone()]).collect();
        absences.sort();
        let mut there: Vec<[String; 2]> =
            capacity.there.iter().map(|span| [written(span.first), written(span.last)]).collect();
        there.sort();
        (id.clone(), json!([capacity.percent, capacity.country, absences, there]))
    });
    let mut linked: Vec<(&str, &str, &str, i64)> = links
        .iter()
        .map(|link| (tasks[link.before].id.as_str(), tasks[link.after].id.as_str(), link.kind.as_str(), link.lag))
        .collect();
    linked.sort_unstable();
    let mut sorted: Vec<&Task> = tasks.iter().collect();
    sorted.sort_by(|a, b| a.id.cmp(&b.id));
    let tasks = sorted.into_iter().map(|task| {
        let bookings = task.bookings.iter().map(|one| {
            #[allow(clippy::cast_precision_loss)]
            let percent = one.percent as f64;
            json!([one.id, one.resource, written(one.first), written(one.last), percent])
        });
        let bookings: Vec<Value> = bookings.collect();
        let (first, last) = (written(task.first), written(task.last));
        json!([task.id, first, last, task.priority, task.total_float, task.movable, bookings])
    });
    let mut told: Vec<(String, Value)> = params.told().into_iter().collect();
    told.sort_by(|a, b| a.0.cmp(&b.0));
    let mut whole = Map::new();
    whole.insert("calendars".into(), Value::Object(calendars.collect()));
    whole.insert("links".into(), json!(linked));
    whole.insert("params".into(), Value::Object(told.into_iter().collect()));
    whole.insert("tasks".into(), Value::Array(tasks.collect()));
    let digest = Sha256::digest(dumps(&Value::Object(whole)).as_bytes());
    digest.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// The non-empty ones, joined.
fn joined(parts: [&str; 2], between: &str) -> String {
    parts.into_iter().filter(|part| !part.is_empty()).collect::<Vec<_>>().join(between)
}

impl Plan {
    /// `load_input`
    pub(crate) async fn load(db: &mut PgConnection, params: Params) -> Result<Self, Stop> {
        let horizon = later(params.end, params.most_delay + 31)?;
        let mut scoped: Vec<Booked> = sqlx::query_as(IN_WINDOW)
            .bind(params.start)
            .bind(horizon)
            .bind(&params.project)
            .fetch_all(&mut *db)
            .await?;
        let (activities, links) = activities(db, &scoped).await?;
        if !activities.is_empty() {
            let ids: Vec<&str> = activities.iter().map(|activity| activity.id.as_str()).collect();
            // Every booking of an activity moves with it, wherever it is in time.
            let more: Vec<Booked> = sqlx::query_as(OF_ACTIVITIES).bind(&ids).fetch_all(&mut *db).await?;
            scoped = together(scoped, more);
        }
        let in_scope: HashSet<String> = scoped.iter().map(|one| one.id.clone()).collect();
        let mut everything = scoped;
        if let Some(project) = params.project.as_ref().filter(|_| !everything.is_empty()) {
            let ids: Vec<&str> = everything.iter().map(|one| one.resource_id.as_str()).collect();
            let others: Vec<Booked> = sqlx::query_as(ELSEWHERE)
                .bind(params.start)
                .bind(horizon)
                .bind(project)
                .bind(&ids)
                .fetch_all(&mut *db)
                .await?;
            everything = together(everything, others);
        }
        let ids: Vec<&str> = everything.iter().map(|one| one.resource_id.as_str()).collect();
        let resources: Vec<Resource> = sqlx::query_as(
            "SELECT id, name, code, capacity_percent::bigint AS capacity, contact_id, home_project_id, \
             COALESCE(metadata::text, 'null') AS metadata FROM oe_resources_resource WHERE id = ANY($1)",
        )
        .bind(&ids)
        .fetch_all(&mut *db)
        .await?;
        let known: HashSet<&str> = resources.iter().map(|resource| resource.id.as_str()).collect();
        everything.retain(|one| known.contains(one.resource_id.as_str()));

        let schedules: Vec<&str> = activities.iter().map(|activity| activity.schedule_id.as_str()).collect();
        let schedules: HashMap<String, Option<String>> = sqlx::query_as::<_, (String, Option<String>)>(
            "SELECT id, project_id FROM oe_schedule_schedule WHERE id = ANY($1)",
        )
        .bind(&schedules)
        .fetch_all(&mut *db)
        .await?
        .into_iter()
        .collect();
        // Only these projects are named. That of a schedule alone is not.
        let booked = everything.iter().filter_map(|one| one.project_id.clone());
        let homes = resources.iter().filter_map(|resource| resource.home_project_id.clone());
        let told: HashSet<String> = booked.chain(homes).collect();
        let ids: Vec<&str> = told.iter().chain(schedules.values().flatten()).map(String::as_str).collect();
        let projects: Vec<(String, String, Option<String>, bool)> = sqlx::query_as(
            "SELECT id, name, country_code, status = 'active' FROM oe_projects_project WHERE id = ANY($1)",
        )
        .bind(&ids)
        .fetch_all(&mut *db)
        .await?;
        let (mut names, mut countries, mut active) = (HashMap::new(), HashMap::new(), HashSet::new());
        for (id, name, country, is_active) in projects {
            if is_active {
                active.insert(id.clone());
            }
            if told.contains(&id) {
                names.insert(id.clone(), name);
                if let Some(country) = country.filter(|country| !country.is_empty()) {
                    countries.insert(id, country);
                }
            }
        }
        let from = everything.iter().map(|one| one.first).fold(params.start, Date::min);
        let until = later(horizon, 366)?;
        let capacities = capacities(db, &resources, &countries, from, until).await?;
        let resources = resources.into_iter().map(|one| (one.id, (one.name, one.code))).collect();

        let mut plan = Self {
            params,
            tasks: Vec::new(),
            about: Vec::new(),
            links: Vec::new(),
            capacities,
            resources,
            names,
            active,
            hash: String::new(),
        };
        plan.fill(everything, activities, &in_scope, &schedules)?;
        plan.connect(links);
        freeze(&mut plan.tasks, &plan.links, plan.params.end);
        plan.hash = fingerprint(&plan.params, &plan.tasks, &plan.links, &plan.capacities);
        Ok(plan)
    }

    fn may_move(&self, project: Option<&String>) -> bool {
        project.is_none_or(|project| self.active.contains(project))
    }

    /// The bookings that stand alone, and the activities with theirs.
    fn fill(
        &mut self,
        bookings: Vec<Booked>,
        activities: Vec<Activity>,
        in_scope: &HashSet<String>,
        schedules: &HashMap<String, Option<String>>,
    ) -> Result<(), Stop> {
        let known: HashSet<String> = activities.iter().map(|activity| activity.id.clone()).collect();
        let mut of_activity: HashMap<String, Vec<Booked>> = HashMap::new();
        for one in bookings {
            let inside = in_scope.contains(&one.id);
            if let Some(activity) = one.activity_id.clone().filter(|id| inside && known.contains(id)) {
                of_activity.entry(activity).or_default().push(one);
                continue;
            }
            let project = one.project_id.as_ref();
            let movable =
                inside && one.status != "in_progress" && one.first >= self.params.start && self.may_move(project);
            self.tasks.push(Task {
                id: format!("asg:{}", one.id),
                first: one.first,
                last: one.last,
                bookings: vec![one.load()],
                priority: one.priority,
                total_float: None,
                movable,
                project: one.project_id.clone(),
            });
            let of = project.and_then(|project| self.names.get(project)).map_or("", String::as_str);
            let resource = self.resources.get(&one.resource_id).map_or("", |(name, _)| name.as_str());
            let label = joined([resource, of], " / ");
            self.about.push(About {
                kind: "assignment",
                label,
                project: one.project_id.clone(),
                activity: None,
                bookings: vec![one],
            });
        }
        for activity in activities {
            let (Some(first), Some(last)) = (as_day(&activity.start_date)?, as_day(&activity.end_date)?) else {
                continue;
            };
            let own = of_activity.remove(&activity.id).unwrap_or_default();
            let mut loads: Vec<Booking> = own.iter().map(Booked::load).collect();
            loads.sort_by(|a, b| a.id.cmp(&b.id));
            let project = schedules.get(&activity.schedule_id).cloned().flatten();
            let started = matches!(activity.status.as_str(), "in_progress" | "completed")
                || activity.begun
                || own.iter().any(|one| one.status == "in_progress")
                || float_of(&activity.progress)?.is_some_and(|done| done > 0.0);
            let foreign = self.params.project.is_some() && project != self.params.project;
            self.tasks.push(Task {
                id: format!("act:{}", activity.id),
                first,
                last: first.max(last),
                bookings: loads,
                priority: own.iter().map(|one| one.priority).min().unwrap_or(3),
                total_float: activity.total_float,
                movable: !started && !foreign && first >= self.params.start && self.may_move(project.as_ref()),
                project: project.clone(),
            });
            self.about.push(About {
                kind: "activity",
                label: joined([text::py_strip(&activity.code), &activity.name], " "),
                project,
                activity: Some((activity.id, activity.start_date, activity.end_date)),
                bookings: own,
            });
        }
        Ok(())
    }

    /// The links between activities that became tasks.
    fn connect(&mut self, found: Vec<Found>) {
        let places: HashMap<&str, usize> =
            self.tasks.iter().enumerate().filter_map(|(at, task)| Some((task.id.strip_prefix("act:")?, at))).collect();
        let links = found.into_iter().filter_map(|(before, after, kind, lag)| {
            let (before, after) = (*places.get(before.as_str())?, *places.get(after.as_str())?);
            let kind = if matches!(kind.as_str(), "SS" | "FF" | "SF") { kind } else { "FS".to_owned() };
            Some(Link { before, after, kind, lag })
        });
        let links = links.collect();
        self.links = links;
    }

    fn levelled(&self, ctx: &Ctx) -> Result<Levelled, Stop> {
        let calendars = ctx.registry::<Calendars>(Calendars::FILE)?;
        let ranks = self.params.ranks();
        level(&self.tasks, &self.links, &self.capacities, &calendars, self.params.most_delay, &ranks)
    }

    /// `_findings`
    fn findings(&self) -> Result<Vec<Finding>, Stop> {
        let finding = |rule: &str, severity: &str, message: String, element: &str| Finding {
            rule_id: format!("resources.levelling_{rule}"),
            severity: severity.to_owned(),
            message,
            element_ref: Some(element.to_owned()),
        };
        let mut found = Vec::new();
        for (id, percent) in self.capacities.iter().filter_map(|(id, one)| Some((id, one.percent?))) {
            if percent < 0 {
                let message = format!("Resource {id} declares {percent}% capacity; levelling uses 0%.");
                found.push(finding("negative_capacity", "error", message, id));
            }
        }
        for circle in cycles(&self.tasks, &self.links) {
            let message = format!("{} activities depend on each other in a loop.", circle.len());
            found.push(finding("dependency_cycle", "error", message, &self.tasks[circle[0]].id));
        }
        for one in self.tasks.iter().flat_map(|task| &task.bookings) {
            let percent = self.capacities.get(&one.resource).and_then(|capacity| capacity.percent);
            let Some(percent) = percent.filter(|percent| one.percent > (*percent).max(0)) else { continue };
            if one.percent >= 1_000_000 || percent <= -1_000_000 {
                return Err(Stop::Forward("a percentage Python writes its own way"));
            }
            let message = format!("Booking of {}% exceeds the {percent}% the resource has.", one.percent);
            found.push(finding("booking_exceeds_capacity", "warning", message, &one.id));
        }
        Ok(found)
    }

    /// `_payload` with its findings.
    pub(super) fn preview(&self, ctx: &Ctx) -> Result<Preview, Stop> {
        let levelled = self.levelled(ctx)?;
        let on = |at: i64| -> Result<String, Stop> { Ok(written(day(levelled.origin, at)?)) };
        let name = |project: &Option<String>| project.as_ref().and_then(|id| self.names.get(id)).cloned();
        let mut moves = Vec::new();
        for moved in &levelled.moved {
            let (task, about) = (&self.tasks[moved.task], &self.about[moved.task]);
            let mut assignment_ids: Vec<String> = about.bookings.iter().map(|one| one.id.clone()).collect();
            assignment_ids.sort();
            moves.push(Move {
                task_id: task.id.clone(),
                kind: about.kind.to_owned(),
                label: about.label.clone(),
                project_id: about.project.clone(),
                project_name: name(&about.project),
                assignment_ids,
                old_start: written(task.first),
                old_end: written(task.last),
                new_start: on(moved.first)?,
                new_end: on(moved.last)?,
                delay_days: moved.delay,
                reason: moved.reason.map(str::to_owned),
            });
        }
        moves.sort_by(|a, b| b.delay_days.cmp(&a.delay_days).then_with(|| a.task_id.cmp(&b.task_id)));
        let mut unresolved = Vec::new();
        for one in &levelled.unresolved {
            let about = &self.about[one.task];
            let resource = one.resource.as_ref().and_then(|id| self.resources.get(id));
            unresolved.push(Unresolved {
                task_id: self.tasks[one.task].id.clone(),
                label: about.label.clone(),
                project_id: about.project.clone(),
                project_name: name(&about.project),
                reason: one.reason.to_owned(),
                resource_id: one.resource.clone(),
                resource_name: resource.map(|(name, _)| name.clone()),
                day: one.day.map(on).transpose()?,
            });
        }
        let resources = self.loads(&levelled)?;
        let mut affected_project_ids: Vec<String> = moves.iter().filter_map(|row| row.project_id.clone()).collect();
        affected_project_ids.sort();
        affected_project_ids.dedup();

        let movable = self.tasks.iter().filter(|task| task.movable).count();
        let delays = || moves.iter().map(|row| row.delay_days);
        let mut summary = Map::new();
        let mut tell = |key: &str, value: Value| summary.insert(key.to_owned(), value);
        tell("tasks", self.tasks.len().into());
        tell("movable_tasks", movable.into());
        tell("moved_tasks", moves.len().into());
        tell("total_delay_days", delays().sum::<i64>().into());
        tell("max_delay_days", delays().max().unwrap_or(0).into());
        tell("unresolved", unresolved.len().into());
        tell("resources", resources.len().into());
        tell("overload_days_before", resources.iter().map(|load| load.overload_days_before).sum::<i64>().into());
        tell("overload_days_after", resources.iter().map(|load| load.overload_days_after).sum::<i64>().into());
        tell("cycles", levelled.cycles.into());
        tell("fixed_tasks", (self.tasks.len() - movable).into());
        Ok(Preview {
            base_hash: self.hash.clone(),
            params: self.params.told(),
            summary,
            moves,
            unresolved,
            resources,
            affected_project_ids,
            projects: self.competing(),
            findings: self.findings()?,
            can_apply: false,
        })
    }

    /// The resources with any load, by week.
    fn loads(&self, levelled: &Levelled) -> Result<Vec<Load>, Stop> {
        let weekday = self.params.start.weekday().number_days_from_monday();
        let monday = later(self.params.start, -i64::from(weekday))?;
        let mut loads = Vec::new();
        for (id, load) in &levelled.loads {
            let last = |of: &[i64]| of.iter().rposition(|percent| *percent > 0);
            let Some(last) = last(&load.before).max(last(&load.after)) else { continue };
            let end = day(levelled.origin, count(last))?;
            let mut buckets = Vec::new();
            let mut week = monday;
            while week <= end && buckets.len() < WEEKS {
                let first = (week - levelled.origin).whole_days();
                let days = || (first..first + 7).filter_map(|at| usize::try_from(at).ok());
                let most = |of: &[i64]| {
                    days().filter(|at| *at < of.len() && load.working[*at]).map(|at| of[at]).max().unwrap_or(0)
                };
                buckets.push(Bucket {
                    start: written(week),
                    before: float(most(&load.before)),
                    after: float(most(&load.after)),
                    capacity: load.known.then(|| float(most(&load.capacity))),
                });
                week = later(week, 7)?;
            }
            let peak = |of: &[i64]| float(of.iter().copied().max().unwrap_or(0));
            let (name, code) = self.resources.get(id).cloned().unwrap_or_else(|| (id.clone(), String::new()));
            loads.push(Load {
                resource_id: id.clone(),
                name,
                code,
                capacity_known: load.known,
                overload_days_before: count(load.over(&load.before)),
                overload_days_after: count(load.over(&load.after)),
                peak_before: peak(&load.before),
                peak_after: peak(&load.after),
                buckets,
            });
        }
        loads.sort_by(|a, b| {
            let over = |load: &Load| (load.overload_days_before, load.overload_days_after);
            over(b).cmp(&over(a)).then_with(|| a.name.cmp(&b.name))
        });
        Ok(loads)
    }

    /// The active projects with a task, the ranked ones first.
    fn competing(&self) -> Vec<Project> {
        let ranks = self.params.ranks();
        let ids: HashSet<&String> = self
            .about
            .iter()
            .filter_map(|about| about.project.as_ref())
            .filter(|id| self.active.contains(*id))
            .collect();
        let mut projects: Vec<Project> = ids
            .into_iter()
            .map(|id| Project {
                id: id.clone(),
                name: self.names.get(id).cloned().unwrap_or_default(),
                rank: ranks.get(id.as_str()).map(|rank| count(*rank)),
            })
            .collect();
        projects.sort_by(|a, b| {
            let key = |one: &Project| (one.rank.unwrap_or(i64::MAX), one.name.clone(), one.id.clone());
            key(a).cmp(&key(b))
        });
        projects
    }

    /// `_write`: the activities and the bookings with their old and new dates.
    pub(crate) fn shifted(&self, ctx: &Ctx) -> Result<(Vec<Shifted>, Vec<Shifted>), Stop> {
        let levelled = self.levelled(ctx)?;
        let (mut activities, mut bookings) = (Vec::new(), Vec::new());
        for moved in &levelled.moved {
            let (task, about) = (&self.tasks[moved.task], &self.about[moved.task]);
            if let Some((id, start, end)) = &about.activity {
                let on = |text: &str, at: i64| -> Result<String, Stop> { Ok(redated(text, day(levelled.origin, at)?)) };
                activities.push(Shifted {
                    id: id.clone(),
                    project_id: about.project.clone(),
                    old_start: start.clone(),
                    old_end: end.clone(),
                    new_start: on(start, moved.first)?,
                    new_end: on(end, moved.last)?,
                });
            }
            for one in &about.bookings {
                let place = task.bookings.iter().position(|load| load.id == one.id);
                let Some((first, last)) = place.and_then(|at| moved.bookings.get(at)) else { continue };
                let by = |text: &str, old: Date, at: i64| -> Result<String, Stop> {
                    let days = (day(levelled.origin, at)? - old).whole_days();
                    let now = text.get(..10).and_then(text::day).ok_or(FAR)?;
                    Ok(redated(text, later(now, days)?))
                };
                bookings.push(Shifted {
                    id: one.id.clone(),
                    project_id: one.project_id.clone().or_else(|| about.project.clone()),
                    old_start: one.start_at.clone(),
                    old_end: one.end_at.clone(),
                    new_start: by(&one.start_at, one.first, *first)?,
                    new_end: by(&one.end_at, one.last, *last)?,
                });
            }
        }
        Ok((activities, bookings))
    }
}

/// The plan a saved scenario is about, as it is now.
pub(crate) async fn now(db: &mut PgConnection, saved: &Record) -> Result<Plan, Stop> {
    Plan::load(db, Params::stored(saved)?).await
}

/// The text with another day. What follows the date stays.
fn redated(text: &str, day: Date) -> String {
    written(day) + &text.chars().skip(10).collect::<String>()
}

#[allow(clippy::cast_possible_wrap)]
const fn count(number: usize) -> i64 {
    number as i64
}

#[allow(clippy::cast_precision_loss)]
const fn float(percent: i64) -> f64 {
    percent as f64
}
