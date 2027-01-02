//! Whether the permits of a project let it pass a gate, as in `conditions.py`.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask, governance,
    stored::{Stored, failed},
    workdays::Workdays,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};
use time::Date;

use crate::{
    outlook::{Row, Snapshot, snapshot, timeline, today},
    types::{Types, types},
};

const GATES: [&str; 4] = ["start", "handover", "roadmap", "register"];
/// What a phase may enable, the check it calls for and what a permit type has to enable for it.
const ROLES: [(&str, &str, &[&str]); 3] = [
    ("construction_start", "start", &["site_start", "construction"]),
    ("handover", "handover", &["occupation"]),
    ("operation", "handover", &["operation"]),
];

struct Asked<'a> {
    gate: &'a str,
    phase: Option<&'a str>,
    today: Date,
}

impl<'a> Asked<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            gate: ask::one_of(ctx, "gate", &GATES)?.unwrap_or("start"),
            phase: ask::text(ctx, "phase", 0, 64)?.filter(|phase| !phase.is_empty()),
            today: today(ctx)?,
        })
    }
}

pub(crate) fn asked(ctx: &Ctx) -> Result<(), Stop> {
    Asked::read(ctx).map(|_| ())
}

#[derive(FromRow)]
struct Permit {
    id: String,
    requirement_id: String,
    permit_type_code: String,
    scope: String,
    live: bool,
    /// The activities that the decision names, if it still stands.
    activities: Option<Stored<Option<Vec<String>>>>,
}

#[derive(FromRow)]
struct Condition {
    id: String,
    number: String,
    permit_id: String,
    kind: String,
    trigger: String,
    open: bool,
    owned: bool,
    gated: bool,
}

#[derive(Serialize)]
struct Item {
    code: &'static str,
    state: &'static str,
    detail: String,
    #[serde(rename = "ref")]
    about: Option<String>,
    #[serde(flatten)]
    later: Option<Later>,
}

/// A permit that is only needed after the gate.
#[derive(Serialize)]
struct Later {
    title: String,
    needed_by: String,
}

struct Check {
    gate: &'static str,
    items: Vec<Item>,
}

impl Check {
    const fn new(gate: &'static str) -> Self {
        Self { gate, items: Vec::new() }
    }

    fn add(&mut self, code: &'static str, state: &'static str, detail: &str, about: &str) {
        let (detail, about) = (detail.to_owned(), Some(about.to_owned()));
        self.items.push(Item { code, state, detail, about, later: None });
    }

    fn status(&self) -> &'static str {
        let has = |state: &str| self.items.iter().any(|item| item.state == state);
        if has("not_met") {
            "not_ready"
        } else if has("at_risk") {
            "at_risk"
        } else {
            "ready"
        }
    }

    fn told(self) -> Map<String, Value> {
        let status = self.status();
        Map::from_iter([
            ("gate".to_owned(), json!(self.gate)),
            ("status".to_owned(), json!(status)),
            ("items".to_owned(), json!(self.items)),
        ])
    }
}

struct View<'a> {
    types: &'a Types,
    snapshot: &'a Snapshot,
    rows: &'a [Row],
    permits: &'a [Permit],
    conditions: &'a [Condition],
}

impl View<'_> {
    fn enables(&self, code: &str) -> &[String] {
        self.types.get(code).map(|kind| kind.enables.as_slice()).unwrap_or_default()
    }

    fn live(&self) -> HashSet<&str> {
        self.permits.iter().filter(|permit| permit.live).map(|permit| permit.id.as_str()).collect()
    }

    /// An early start that is in force runs ahead of the permits its type waits for.
    fn ahead(&self, code: &str) -> bool {
        self.permits.iter().filter(|permit| permit.live && permit.scope == "early_start").any(|permit| {
            self.types.get(&permit.permit_type_code).is_some_and(|kind| {
                kind.enables.iter().any(|what| what == "site_start")
                    && kind.requires.iter().any(|needs| needs.code == code)
            })
        })
    }

    /// `start_readiness`
    fn start(&self, needed_from: Option<Date>) -> Check {
        let mut out = Check::new("start");
        for line in self.snapshot.lines.iter().filter(|line| line.need.applicable) {
            let scope = self.types.get(&line.permit_type_code).map_or("full", |kind| kind.scope.as_str());
            let for_start = self.enables(&line.permit_type_code).iter().any(|what| what == "site_start");
            if !for_start || matches!(scope, "early_start" | "partial") {
                continue;
            }
            let (id, state) = (line.need.id.as_str(), self.snapshot.state(&line.need.id));
            let has_permit = self.permits.iter().any(|permit| permit.live && permit.requirement_id == id);
            let later = needed_from.and_then(|from| line.needed_by_date.filter(|needed| *needed > from));
            match (state, later) {
                ("granted", _) if has_permit => out.add("permit_granted", "met", line.name(), id),
                ("partially_granted", _) if has_permit => out.add("permit_partial", "at_risk", line.name(), id),
                (state, _) if state != "refused" && self.ahead(&line.permit_type_code) => {
                    out.add("start_at_risk_early_start", "at_risk", line.name(), id);
                }
                (_, Some(needed)) => {
                    out.add("permit_due_later", "warning", &format!("{} {needed}", line.name()), id);
                    let later = Later { title: line.name().to_owned(), needed_by: needed.to_string() };
                    if let Some(item) = out.items.last_mut() {
                        item.later = Some(later);
                    }
                }
                _ => out.add("permit_missing", "not_met", line.name(), id),
            }
        }
        let live = self.live();
        for held in self.conditions.iter().filter(|held| held.open && held.trigger == "before_start") {
            if !live.contains(held.permit_id.as_str()) {
                continue;
            }
            match (held.kind.as_str(), held.gated) {
                ("suspensive", _) => out.add("suspensive_condition_open", "not_met", &held.number, &held.id),
                ("obligation", false) => out.add("before_start_obligation_open", "not_met", &held.number, &held.id),
                ("obligation", true) => {
                    out.add("before_start_obligation_accepted_at_gate", "at_risk", &held.number, &held.id);
                }
                _ => {}
            }
        }
        out
    }

    /// `handover_readiness`
    fn handover(&self) -> Check {
        let mut out = Check::new("handover");
        for line in self.snapshot.lines.iter().filter(|line| line.need.applicable) {
            if self.types.get(&line.permit_type_code).is_some_and(|kind| kind.category == "occupancy") {
                let met = if self.snapshot.state(&line.need.id) == "granted" { "met" } else { "not_met" };
                out.add("occupancy_permit", met, line.name(), &line.need.id);
            }
        }
        let live = self.live();
        for held in self.conditions.iter().filter(|held| held.open && held.trigger == "before_occupation") {
            if live.contains(held.permit_id.as_str()) {
                out.add("before_occupation_condition_open", "not_met", &held.number, &held.id);
            }
        }
        out
    }

    /// `roadmap_readiness`
    fn roadmap(&self, wanted: &[&str]) -> Check {
        let mut out = Check::new("roadmap");
        for (line, row) in self.snapshot.lines.iter().zip(self.rows) {
            if !line.need.applicable {
                continue;
            }
            let id = line.need.id.as_str();
            if self.enables(&line.permit_type_code).iter().any(|what| wanted.contains(&what.as_str())) {
                let met = match self.snapshot.state(id) {
                    "granted" | "partially_granted" => true,
                    "in_progress" => line.with_authority(),
                    _ => false,
                };
                out.add("requirement_filed", if met { "met" } else { "not_met" }, line.name(), id);
            }
            if row.schedule_conflict && !line.conflict_accepted {
                out.add("schedule_conflict", "not_met", line.name(), id);
            }
        }
        out
    }

    /// `register_readiness`
    fn register(&self) -> Check {
        let mut out = Check::new("register");
        for line in self.snapshot.lines.iter().filter(|line| line.pending) {
            out.add("conditions_pending", "not_met", line.name(), &line.need.id);
        }
        for held in self.conditions.iter().filter(|held| held.open) {
            if !held.owned {
                out.add("condition_without_owner", "not_met", &held.number, &held.id);
            }
            if held.trigger.is_empty() {
                out.add("condition_without_trigger", "not_met", &held.number, &held.id);
            }
        }
        if out.items.is_empty() {
            let (code, state) = ("register_complete", "met");
            out.items.push(Item { code, state, detail: String::new(), about: None, later: None });
        }
        out
    }

    /// `blocked_activities`: what needs a permit that is not there, or not for it.
    fn activities(&self) -> Map<String, Value> {
        let mut needing: Map<String, Value> = Map::new();
        for line in &self.snapshot.lines {
            if let Some(activity) = &line.needed_by_activity_id {
                needing.insert(activity.clone(), json!(line.need.id));
            }
        }
        let mut scopes: HashMap<&str, &[String]> = HashMap::new();
        for permit in self.permits.iter().filter(|permit| permit.scope == "partial") {
            let activities = permit.activities.as_ref().and_then(|stored| stored.0.as_deref()).unwrap_or_default();
            scopes.insert(&permit.requirement_id, activities);
            for activity in activities {
                needing.entry(activity.clone()).or_insert_with(|| json!(permit.requirement_id));
            }
        }
        for (activity, needs) in &mut needing {
            let requirement = needs.as_str().unwrap_or_default();
            let covered = || scopes.get(requirement).is_some_and(|scope| scope.contains(activity));
            let permitted = match self.snapshot.states.get(requirement) {
                Some(&"granted") => true,
                Some(&"partially_granted") => covered(),
                _ => false,
            };
            *needs = json!(if permitted { "permitted" } else { "blocked_by_permit" });
        }
        needing
    }
}

async fn read(db: &mut PgConnection, project: &str) -> Result<(Vec<Permit>, Vec<Condition>), Stop> {
    let permits = sqlx::query_as(
        "SELECT p.id, p.requirement_id, p.permit_type_code, p.scope, p.status = 'in_force' AS live, \
                (SELECT d.scope_activity_ids::text FROM oe_permits_decision d \
                  WHERE d.id = p.decision_id AND d.project_id = p.project_id AND NOT EXISTS ( \
                        SELECT 1 FROM oe_permits_decision o WHERE o.project_id = d.project_id \
                           AND o.application_id = d.application_id AND o.revision > d.revision)) AS activities \
           FROM oe_permits_permit p WHERE p.project_id = $1 ORDER BY p.created_at",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let conditions = sqlx::query_as(
        "SELECT id, number, permit_id, kind, trigger, owner_user_id IS NOT NULL AS owned, \
                confirmed AND status IN ('open', 'evidence_submitted', 'discharge_applied', 'breach') AS open, \
                gate_condition_id IS NOT NULL AS gated \
           FROM oe_permits_condition WHERE project_id = $1 ORDER BY permit_id, number, created_at",
    )
    .bind(project)
    .fetch_all(db)
    .await
    .map_err(failed)?;
    Ok((permits, conditions))
}

/// `start_needed_from`: the day planned for the gate into the phase that starts construction.
async fn needed_from(ctx: &Ctx, today: Date) -> Result<Option<Date>, Stop> {
    let Some(model) = governance::catalogue(ctx).await? else { return Ok(None) };
    let mut phases = Vec::new();
    for phase in &model.phases {
        if phase.enables.iter().any(|what| what == "construction_start") {
            phases.push(phase.code.as_str());
        }
    }
    if phases.is_empty() {
        return Ok(None);
    }
    let mut gates = governance::gates(ctx, &model).await?;
    gates.retain(|gate| phases.contains(&gate.to_phase.as_str()));
    Ok(gates.iter().filter_map(|gate| gate.target_date).min().map(|day| day.max(today)))
}

/// What the gate into a phase calls for. Python refuses a phase that enables nothing here.
async fn phase_roles(ctx: &Ctx, phase: &str) -> Result<(Vec<&'static str>, Vec<&'static str>), Stop> {
    let model = governance::catalogue(ctx).await?;
    let phase = model.as_ref().and_then(|model| model.phases.iter().find(|held| held.code == phase));
    let has = |what: &str| phase.is_some_and(|phase| phase.enables.iter().any(|held| held == what));
    let roles: Vec<_> = ROLES.iter().filter(|(what, ..)| has(what)).collect();
    if roles.is_empty() {
        return Err(Stop::Forward("a phase that needs no permit"));
    }
    let checks = ["start", "handover"].into_iter().filter(|check| roles.iter().any(|(_, gate, _)| gate == check));
    Ok((checks.collect(), roles.iter().flat_map(|(.., enables)| enables.iter().copied()).collect()))
}

pub(crate) async fn readiness(ctx: Ctx, _: Principal) -> Outcome {
    let (project, asked) = (ctx.project()?, Asked::read(&ctx)?);
    let phase = match asked.phase.filter(|_| asked.gate == "roadmap") {
        Some(phase) => Some((phase, phase_roles(&ctx, phase).await?)),
        None => None,
    };
    let mut told = match types(&ctx).await? {
        None => Map::from_iter([
            ("gate".to_owned(), json!(asked.gate)),
            ("status".to_owned(), json!("no_roadmap")),
            ("items".to_owned(), json!([])),
        ]),
        Some(types) => {
            let days = Workdays::of_project(&ctx).await?;
            let mut db = ctx.pool.acquire().await?;
            let snapshot = snapshot(&mut db, project).await?;
            let rows = timeline(&mut db, project, (&types, &days), &snapshot, asked.today).await?;
            let (permits, conditions) = read(&mut db, project).await?;
            drop(db);
            let from = if asked.gate == "start" { needed_from(&ctx, asked.today).await? } else { None };
            let view =
                View { types: &types, snapshot: &snapshot, rows: &rows, permits: &permits, conditions: &conditions };
            match asked.gate {
                "start" => {
                    let mut told = view.start(from).told();
                    told.insert("needed_from".to_owned(), json!(from.map(|day| day.to_string())));
                    told.insert("activities".to_owned(), Value::Object(view.activities()));
                    told
                }
                "handover" => view.handover().told(),
                "register" => view.register().told(),
                _ => {
                    let wanted = phase.as_ref().map_or(ROLES[0].2, |(_, (_, wanted))| wanted.as_slice());
                    view.roadmap(wanted).told()
                }
            }
        }
    };
    if let Some((phase, (checks, _))) = phase {
        told.insert("phase".to_owned(), json!(phase));
        told.insert("checks".to_owned(), json!(checks));
    }
    Reply::json(&told)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_worst_item_counts_and_a_warning_does_not() {
        let mut check = Check::new("start");
        assert_eq!(check.status(), "ready");
        check.add("permit_due_later", "warning", "x", "a");
        assert_eq!(check.status(), "ready");
        check.add("permit_partial", "at_risk", "x", "a");
        assert_eq!(check.status(), "at_risk");
        check.add("permit_missing", "not_met", "x", "a");
        check.add("permit_partial", "at_risk", "x", "a");
        assert_eq!(check.status(), "not_ready");
    }

    #[test]
    fn a_later_permit_names_its_day() {
        let later = Later { title: "Building".to_owned(), needed_by: "2026-09-01".to_owned() };
        let item = |later| Item { code: "c", state: "warning", detail: "d".to_owned(), about: None, later };
        let told = |later| serde_json::to_string(&item(later)).expect("an item");
        assert_eq!(told(None), r#"{"code":"c","state":"warning","detail":"d","ref":null}"#);
        assert!(told(Some(later)).ends_with(r#""ref":null,"title":"Building","needed_by":"2026-09-01"}"#));
    }
}
