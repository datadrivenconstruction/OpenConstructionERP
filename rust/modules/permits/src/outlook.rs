//! Every requirement of a roadmap with its newest attempt, and when its permit is needed, to be filed
//! and to be expected: `state_snapshot` and `timeline`.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask, catalogues::Named, stored::failed, text::day, workdays::Workdays,
};
use serde::Serialize;
use sqlx::{FromRow, PgConnection};
use time::{Date, Duration, OffsetDateTime};

use crate::{
    applications::{Edge, Needed, edges},
    clock::{Filed, NO_CLOCK, Reading, Spec, Tick, day_or_null, ticks},
    types::{Types, types},
};

pub(crate) const NAMED: Named = Named { module: "permits", prefix: "permits.errors" };

pub(crate) fn today(ctx: &Ctx) -> Result<Date, Stop> {
    Ok(ask::day(ctx, "today")?.unwrap_or_else(|| OffsetDateTime::now_utc().date()))
}

/// A requirement, its newest attempt and the decision that now stands on it.
#[derive(FromRow)]
pub(crate) struct Line {
    #[sqlx(flatten)]
    pub need: Needed,
    pub permit_type_code: String,
    pub title: String,
    pub applicant_role: String,
    pub responsible: bool,
    pub clock_variant: String,
    pub needed_by_date: Option<Date>,
    pub planned_submit_date: Option<Date>,
    pub expected_decision_date: Option<Date>,
    pub conflict_accepted: bool,
    pub needed_by_activity_id: Option<String>,
    late_start: Option<String>,
    early_start: Option<String>,
    constraint_date: Option<String>,
    application: Option<String>,
    kind: Option<String>,
    received_at: Option<Date>,
    validated_at: Option<Date>,
    decision_date: Option<Date>,
    /// The decision says that its conditions follow.
    pub pending: bool,
}

impl Line {
    pub(crate) fn name(&self) -> &str {
        if self.title.is_empty() { &self.permit_type_code } else { &self.title }
    }

    /// Filed and not yet decided.
    pub(crate) fn with_authority(&self) -> bool {
        matches!(self.need.status.as_deref(), Some("submitted" | "validated" | "under_review" | "info_requested"))
    }

    /// Its clock has been looked at by the authority and nothing is decided.
    fn clocked(&self) -> bool {
        self.with_authority() || (self.need.status.as_deref() == Some("decided") && self.need.outcome.is_none())
    }

    /// `needed_by`: the schedule before the fixed day.
    fn needed_by(&self) -> Result<(Option<Date>, Option<&'static str>), Stop> {
        let planned = [
            ("late_start", &self.late_start),
            ("early_start", &self.early_start),
            ("constraint_date", &self.constraint_date),
        ];
        for (basis, text) in planned {
            if let Some(found) = text.as_deref().map(scheduled).transpose()?.flatten() {
                return Ok((Some(found), Some(basis)));
            }
        }
        Ok((self.needed_by_date, self.needed_by_date.map(|_| "fixed_date")))
    }
}

/// A day of the schedule, which holds them as text.
fn scheduled(text: &str) -> Result<Option<Date>, Stop> {
    let head: String = text.chars().take(10).collect();
    match day(&head) {
        // Python reads other ISO forms too, which all start with a year.
        None if head.chars().take(4).filter(char::is_ascii_digit).count() == 4 => {
            Err(Stop::Forward("a planned day in another form"))
        }
        found => Ok(found),
    }
}

pub(crate) struct Snapshot {
    pub lines: Vec<Line>,
    pub edges: Vec<Edge>,
    pub states: HashMap<String, &'static str>,
}

pub(crate) async fn snapshot(db: &mut PgConnection, project: &str) -> Result<Snapshot, Stop> {
    let lines: Vec<Line> = sqlx::query_as(
        "SELECT r.id, r.applicable, a.status, d.outcome, \
                a.kind IS NOT DISTINCT FROM 'discharge_of_conditions' OR EXISTS ( \
                    SELECT 1 FROM oe_permits_permit p WHERE p.project_id = r.project_id \
                       AND p.requirement_id = r.id AND p.status = 'in_force') AS live, \
                r.permit_type_code, r.title, coalesce(r.applicant_role, '') AS applicant_role, \
                r.responsible_user_id IS NOT NULL AS responsible, coalesce(r.clock_variant, '') AS clock_variant, \
                r.needed_by_date, r.planned_submit_date, r.expected_decision_date, r.conflict_accepted, \
                r.needed_by_activity_id::text AS needed_by_activity_id, \
                s.late_start, s.early_start, s.constraint_date, \
                a.id::text AS application, a.kind, a.received_at, a.validated_at, d.decision_date, \
                coalesce(d.conditions_pending, false) AS pending \
           FROM oe_permits_requirement r \
           LEFT JOIN LATERAL ( \
                SELECT t.id, t.kind, t.status, t.received_at, t.validated_at FROM oe_permits_application t \
                 WHERE t.project_id = r.project_id AND t.requirement_id = r.id \
                   AND t.kind IN ('new', 'early_start', 'discharge_of_conditions') \
                 ORDER BY t.kind = 'discharge_of_conditions', t.attempt DESC, t.created_at LIMIT 1) a ON true \
           LEFT JOIN LATERAL ( \
                SELECT o.outcome, o.decision_date, o.conditions_pending FROM oe_permits_decision o \
                 WHERE o.project_id = r.project_id AND o.application_id = a.id \
                 ORDER BY o.revision DESC, o.created_at LIMIT 1) d ON true \
           LEFT JOIN (SELECT v.id, v.late_start, v.early_start, v.constraint_date \
                        FROM oe_schedule_activity v JOIN oe_schedule_schedule w ON w.id = v.schedule_id \
                       WHERE w.project_id = $1) s ON s.id = r.needed_by_activity_id \
          WHERE r.project_id = $1 ORDER BY r.sort_order, r.created_at",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let edges = edges(db, project).await?;
    let needs: HashMap<&str, &Needed> = lines.iter().map(|line| (line.need.id.as_str(), &line.need)).collect();
    let state = |line: &Line| {
        let mut waits = edges.iter().filter(|edge| edge.requirement == line.need.id);
        line.need.state(waits.all(|edge| needs.get(edge.other.as_str()).is_some_and(|need| need.satisfies(&edge.on))))
    };
    let states = lines.iter().map(|line| (line.need.id.clone(), state(line))).collect();
    drop(needs);
    Ok(Snapshot { lines, edges, states })
}

impl Snapshot {
    pub(crate) fn state(&self, requirement: &str) -> &'static str {
        self.states.get(requirement).copied().unwrap_or("not_started")
    }
}

// ── the timeline ───────────────────────────────────────────────────────

/// A requirement before the chain of what waits for what is looked at.
#[derive(Default)]
struct Plan {
    id: String,
    needed_by: Option<Date>,
    basis: Option<&'static str>,
    lasts: Option<Duration>,
    forecast: Option<Date>,
    reason: Option<String>,
    planned_submit: Option<Date>,
    conflict_accepted: bool,
    /// Granted: the day is a fact and no conflict is left.
    settled: bool,
}

#[derive(Serialize)]
pub(crate) struct Row {
    pub requirement_id: String,
    #[serde(serialize_with = "day_or_null")]
    pub needed_by: Option<Date>,
    date_basis: Option<&'static str>,
    #[serde(serialize_with = "day_or_null")]
    pub latest_decision: Option<Date>,
    #[serde(serialize_with = "day_or_null")]
    latest_submit: Option<Date>,
    #[serde(serialize_with = "day_or_null")]
    pub forecast_decision: Option<Date>,
    forecast_reason: Option<String>,
    pub schedule_conflict: bool,
    pub conflict_days: i64,
    pub conflict_accepted: bool,
    derived_from: Vec<String>,
    state: &'static str,
    estimate: bool,
    clock: Option<Reading>,
}

/// `rm.timeline`: a requirement inherits the tightest day that anything waiting for it imposes.
struct Chain<'a> {
    plans: &'a [Plan],
    /// What waits for a requirement, and whether for its grant.
    waiting: HashMap<usize, Vec<(usize, bool)>>,
    buffer: Duration,
    rows: Vec<Row>,
    done: HashSet<usize>,
}

impl Chain<'_> {
    fn resolve(&mut self, at: usize) {
        if !self.done.insert(at) {
            return;
        }
        for (child, on_grant) in self.waiting.get(&at).cloned().unwrap_or_default() {
            self.resolve(child);
            let Some(bound) = self.rows[child].latest_submit else { continue };
            let from = vec![self.rows[child].requirement_id.clone()];
            let row = &mut self.rows[at];
            if on_grant {
                if row.needed_by.is_none_or(|needed| bound < needed) {
                    (row.needed_by, row.date_basis, row.derived_from) = (Some(bound), Some("dependency"), from);
                }
            } else if row.latest_submit.is_none_or(|latest| bound < latest) {
                (row.latest_submit, row.derived_from) = (Some(bound), from);
            }
        }
        let (plan, row) = (&self.plans[at], &mut self.rows[at]);
        if let Some(needed) = row.needed_by {
            let latest = needed - self.buffer;
            row.latest_decision = Some(latest);
            if let Some(lasts) = plan.lasts {
                let own = latest - lasts;
                row.latest_submit = Some(row.latest_submit.map_or(own, |submit| submit.min(own)));
            }
        }
        if let (None, Some(submit), Some(lasts)) = (row.forecast_decision, plan.planned_submit, plan.lasts) {
            row.forecast_decision = Some(submit + lasts);
            row.forecast_reason.get_or_insert_with(|| "planned_submit".to_owned());
        }
        if let (Some(forecast), Some(latest)) = (row.forecast_decision, row.latest_decision)
            && forecast > latest
            && !plan.settled
        {
            row.schedule_conflict = true;
            row.conflict_days = (forecast - latest).whole_days();
        }
    }
}

fn chained(plans: &[Plan], edges: &[Edge], buffer: i32) -> Vec<Row> {
    let at: HashMap<&str, usize> = plans.iter().enumerate().map(|(at, plan)| (plan.id.as_str(), at)).collect();
    let mut waiting: HashMap<usize, Vec<(usize, bool)>> = HashMap::new();
    for edge in edges {
        if let (Some(child), Some(other)) = (at.get(edge.requirement.as_str()), at.get(edge.other.as_str())) {
            waiting.entry(*other).or_default().push((*child, edge.on == "granted"));
        }
    }
    let row = |plan: &Plan| Row {
        requirement_id: plan.id.clone(),
        needed_by: plan.needed_by,
        date_basis: plan.basis,
        latest_decision: None,
        latest_submit: None,
        forecast_decision: plan.forecast,
        forecast_reason: plan.reason.clone(),
        schedule_conflict: false,
        conflict_days: 0,
        conflict_accepted: plan.conflict_accepted,
        derived_from: Vec::new(),
        state: "not_started",
        estimate: false,
        clock: None,
    };
    let rows = plans.iter().map(row).collect();
    let mut chain = Chain {
        plans,
        waiting,
        buffer: Duration::days(buffer.into()),
        rows,
        done: HashSet::with_capacity(plans.len()),
    };
    for at in 0..plans.len() {
        chain.resolve(at);
    }
    chain.rows
}

/// The events of the clocks that run, by application.
async fn running(db: &mut PgConnection, project: &str, lines: &[Line]) -> Result<HashMap<String, Vec<Tick>>, Stop> {
    let mut found = HashMap::new();
    for line in lines {
        let application = if line.clocked() { line.application.as_ref() } else { None };
        if let Some(application) = application {
            found.insert(application.clone(), ticks(db, project, application).await?);
        }
    }
    Ok(found)
}

/// The timeline of a project with this buffer on its roadmap.
pub(crate) async fn timeline(
    db: &mut PgConnection,
    project: &str,
    (types, days): (&Types, &Workdays),
    snapshot: &Snapshot,
    today: Date,
) -> Result<Vec<Row>, Stop> {
    let buffer: i32 = sqlx::query_scalar("SELECT buffer_days FROM oe_permits_roadmap WHERE project_id = $1")
        .bind(project)
        .fetch_one(&mut *db)
        .await?;
    let running = running(db, project, &snapshot.lines).await?;
    let mut plans = Vec::with_capacity(snapshot.lines.len());
    let mut clocks: Vec<Option<Reading>> = Vec::with_capacity(snapshot.lines.len());
    for line in &snapshot.lines {
        let kind = types.get(&line.permit_type_code);
        let spec = kind.map_or(Ok(NO_CLOCK), |kind| Spec::of(kind, &line.clock_variant))?;
        let (needed_by, basis) = line.needed_by()?;
        let mut plan = Plan {
            id: line.need.id.clone(),
            needed_by,
            basis,
            lasts: spec.lasts(today, days)?,
            planned_submit: line.planned_submit_date,
            conflict_accepted: line.conflict_accepted,
            ..Plan::default()
        };
        let mut clock = None;
        let (status, filing) = (line.need.status.as_deref(), line.kind.as_deref());
        match (status, &line.need.outcome, kind, filing) {
            (Some("decided"), Some(outcome), ..) => {
                plan.settled = matches!(snapshot.state(&plan.id), "granted" | "partially_granted");
                plan.forecast = line.decision_date.filter(|_| plan.settled);
                plan.reason = Some(if plan.settled { "decided".to_owned() } else { outcome.clone() });
            }
            (Some("withdrawn"), ..) => plan.reason = Some("withdrawn".to_owned()),
            (Some(state), _, Some(kind), Some(filing)) if line.clocked() => {
                let events = line.application.as_ref().and_then(|application| running.get(application));
                let filed = Filed { kind: filing, state, received: line.received_at, validated: line.validated_at };
                let reading = Spec::for_filing(kind, &line.clock_variant, filed.kind)?.read(
                    filed,
                    events.map(Vec::as_slice).unwrap_or_default(),
                    today,
                    days,
                    line.expected_decision_date,
                )?;
                plan.forecast = reading.forecast;
                plan.reason = reading.reason.map(str::to_owned);
                clock = Some(reading);
            }
            _ if !spec.runs() => {
                plan.forecast = line.expected_decision_date;
                plan.reason = Some("no_statutory_period".to_owned());
            }
            _ => {}
        }
        plans.push(plan);
        clocks.push(clock);
    }
    let mut rows = chained(&plans, &snapshot.edges, buffer);
    for (row, clock) in rows.iter_mut().zip(clocks) {
        row.state = snapshot.state(&row.requirement_id);
        let guessed = row.forecast_reason.as_deref() == Some("no_statutory_period") && row.forecast_decision.is_some();
        row.estimate = guessed || clock.as_ref().is_some_and(|clock| clock.estimate);
        row.clock = clock;
    }
    Ok(rows)
}

#[derive(Serialize)]
struct Link {
    requirement: String,
    depends_on: String,
    on: String,
}

#[derive(Serialize)]
struct Listed {
    items: Vec<Row>,
    total: usize,
    offset: usize,
    limit: usize,
    edges: Vec<Link>,
}

pub(crate) async fn show(ctx: Ctx, _: Principal) -> Outcome {
    let (project, today) = (ctx.project()?, today(&ctx)?);
    let types = types(&ctx).await?.ok_or_else(|| NAMED.not_found(&ctx, "roadmap_missing"))?;
    let days = Workdays::of_project(&ctx).await?;
    let mut db = ctx.pool.acquire().await?;
    let snapshot = snapshot(&mut db, project).await?;
    let items = timeline(&mut db, project, (&types, &days), &snapshot, today).await?;
    let link = |edge: Edge| Link { requirement: edge.requirement, depends_on: edge.other, on: edge.on };
    let edges = snapshot.edges.into_iter().map(link).collect();
    Reply::json(&Listed { total: items.len(), offset: 0, limit: items.len(), items, edges })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn on(text: &str) -> Date {
        day(text).expect("a day")
    }

    fn plan(id: &str, needed_by: Option<&str>, lasts: Option<i64>) -> Plan {
        Plan {
            id: id.to_owned(),
            needed_by: needed_by.map(on),
            basis: needed_by.map(|_| "fixed_date"),
            lasts: lasts.map(Duration::days),
            ..Plan::default()
        }
    }

    fn edge(requirement: &str, other: &str, on: &str) -> Edge {
        Edge { requirement: requirement.to_owned(), other: other.to_owned(), on: on.to_owned() }
    }

    #[test]
    fn what_waits_sets_the_latest_day() {
        let mut first = plan("a", None, Some(30));
        first.planned_submit = Some(on("2026-05-01"));
        let plans = [first, plan("b", Some("2026-07-31"), Some(20)), plan("c", None, None)];
        let rows = chained(&plans, &[edge("b", "a", "granted"), edge("b", "c", "submitted")], 10);
        // b has to be decided on 21 July and filed on 1 July.
        assert_eq!(rows[1].latest_decision, Some(on("2026-07-21")));
        assert_eq!(rows[1].latest_submit, Some(on("2026-07-01")));
        assert_eq!((rows[0].needed_by, rows[0].date_basis), (Some(on("2026-07-01")), Some("dependency")));
        assert_eq!(rows[0].latest_submit, Some(on("2026-05-22")));
        assert_eq!(rows[0].forecast_decision, Some(on("2026-05-31")));
        assert_eq!(rows[0].forecast_reason.as_deref(), Some("planned_submit"));
        assert!(!rows[0].schedule_conflict);
        assert_eq!((rows[2].latest_submit, rows[2].latest_decision), (Some(on("2026-07-01")), None));
        assert_eq!(rows[2].derived_from, ["b"]);
    }

    #[test]
    fn a_late_decision_is_a_conflict_until_it_is_there() {
        let mut late = plan("a", Some("2026-06-01"), None);
        late.forecast = Some(on("2026-06-11"));
        let conflict = |plan: Plan| {
            let rows = chained(&[plan], &[], 0);
            (rows[0].schedule_conflict, rows[0].conflict_days)
        };
        let settled = Plan { settled: true, forecast: late.forecast, ..plan("a", Some("2026-06-01"), None) };
        assert_eq!(conflict(late), (true, 10));
        assert_eq!(conflict(settled), (false, 0));
    }

    #[test]
    fn days_of_the_schedule() {
        assert_eq!(scheduled("2026-05-01T08:00:00").ok(), Some(Some(on("2026-05-01"))));
        assert_eq!(scheduled("").ok(), Some(None));
        assert_eq!(scheduled("soon").ok(), Some(None));
        assert!(scheduled("20260501").is_err());
    }
}
