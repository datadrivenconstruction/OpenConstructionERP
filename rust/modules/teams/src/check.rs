//! The rule set `teams` over one project, `validators.py` of the module. Its words are in the code of
//! Python, in English only.

use std::collections::{BTreeMap, BTreeSet, HashMap};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    text::{day, py_strip},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{ENFORCED, KINDS, roster::ROLES, roster::fold};

const SET: &str = "teams";
/// The first roles of the list are the ones in charge of a site.
const IN_CHARGE: usize = 4;

#[derive(FromRow)]
struct Team {
    id: String,
    name: String,
    is_default: bool,
    is_active: bool,
    sort_order: i32,
    #[sqlx(skip)]
    members: usize,
    #[sqlx(skip)]
    restrictions: usize,
}

#[derive(Default)]
struct Record {
    teams: Vec<String>,
    foreign: Vec<String>,
    viewers: usize,
}

#[derive(FromRow)]
struct Row {
    id: String,
    display_name: String,
    site_role: String,
    user_id: Option<String>,
    is_active: bool,
    certifications: Option<String>,
    window_ended: bool,
    today: String,
}

struct Person {
    id: String,
    name: String,
    role: String,
    window_ended: bool,
    expired: Vec<String>,
}

/// What the rules look at, `ProjectTeamsSnapshot`.
struct Snapshot {
    teams: Vec<Team>,
    records: BTreeMap<(String, String), Record>,
    roster_empty: bool,
    /// Those still on the roster.
    people: Vec<Person>,
    unrostered: Vec<String>,
}

#[derive(Serialize)]
struct Finding {
    rule_id: &'static str,
    key: String,
    severity: &'static str,
    message: String,
    element_ref: Option<String>,
    suggestion: Option<&'static str>,
    context: Map<String, Value>,
}

/// The tickets that have run out, by their kind.
fn expired(stored: Option<&str>, today: &str) -> Result<Vec<String>, Stop> {
    let odd = || Stop::Forward("a ticket Python reads in its own way");
    let Some(stored) = stored else { return Ok(Vec::new()) };
    let Value::Array(entries) = serde_json::from_str(stored).map_err(|_| odd())? else { return Ok(Vec::new()) };
    let today = day(today).ok_or_else(odd)?;
    let mut found = Vec::new();
    for entry in &entries {
        let Some(until) = entry.get("valid_until").and_then(Value::as_str).filter(|text| !text.is_empty()) else {
            continue;
        };
        let written: String = until.chars().take(10).collect();
        let Some(until) = day(&written) else {
            // Every date Python reads starts with a digit, and some have another form.
            if written.starts_with(|c: char| c.is_ascii_digit()) {
                return Err(odd());
            }
            continue;
        };
        if until < today {
            let kind = match entry.get("kind") {
                None | Some(Value::Null) => "",
                Some(Value::String(kind)) => py_strip(kind),
                Some(_) => return Err(odd()),
            };
            found.push(if kind.is_empty() { "certification" } else { kind }.to_owned());
        }
    }
    Ok(found)
}

/// `collect_project_snapshot`, with the statements of Python where it reads without an order.
async fn snapshot(ctx: &Ctx, project: &str) -> Result<Snapshot, Stop> {
    let mut teams: Vec<Team> = sqlx::query_as(
        "SELECT id::text, name, is_default, is_active, sort_order FROM oe_teams_team WHERE project_id = $1",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let seats: Vec<(String, String)> = sqlx::query_as(
        "SELECT m.team_id::text, m.user_id::text FROM oe_teams_membership m \
         JOIN oe_teams_team t ON t.id = m.team_id WHERE t.project_id = $1",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let mut members: HashMap<&str, BTreeSet<&str>> = HashMap::new();
    for (team, user) in &seats {
        members.entry(team).or_default().insert(user);
    }
    // A record counts when one of its rows names a team of the project. Its other rows may not.
    let rows: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT v.entity_type, v.entity_id, v.team_id::text FROM oe_teams_visibility v \
         WHERE (v.entity_type, v.entity_id) IN (SELECT o.entity_type, o.entity_id FROM oe_teams_visibility o \
         JOIN oe_teams_team t ON t.id = o.team_id WHERE t.project_id = $1)",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let mut records: BTreeMap<(String, String), Record> = BTreeMap::new();
    for (kind, entity, team) in rows {
        let record = records.entry((kind, entity)).or_default();
        match teams.iter_mut().find(|own| own.id == team) {
            Some(own) => {
                own.restrictions += 1;
                record.teams.push(team);
            }
            None => record.foreign.push(team),
        }
    }
    for record in records.values_mut() {
        let viewers = record.teams.iter().filter_map(|team| members.get(team.as_str())).flatten();
        record.viewers = viewers.collect::<BTreeSet<_>>().len();
        // Python names them in the order the database finds them, which nothing fixes.
        if record.teams.len() > 1 && record.viewers == 0 || record.foreign.len() > 1 {
            return Err(Stop::Forward("teams that Python names in the order of the database"));
        }
    }
    for team in &mut teams {
        team.members = members.get(team.id.as_str()).map_or(0, BTreeSet::len);
    }
    teams.sort_by(|a, b| (a.sort_order, &a.name).cmp(&(b.sort_order, &b.name)));
    let roster: Vec<Row> = sqlx::query_as(
        "SELECT id::text, display_name, site_role, user_id::text, is_active, certifications::text, \
         coalesce(ends_on < (now() AT TIME ZONE 'UTC')::date, false) AS window_ended, \
         (now() AT TIME ZONE 'UTC')::date::text AS today FROM oe_teams_roster_member WHERE project_id = $1",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let listed: BTreeSet<&str> = roster.iter().filter_map(|row| row.user_id.as_deref()).collect();
    let all: BTreeSet<&str> = seats.iter().map(|(_, user)| user.as_str()).collect();
    let unrostered = all.difference(&listed).map(|user| (*user).to_owned()).collect();
    let roster_empty = roster.is_empty();
    let mut people = Vec::new();
    for row in roster.into_iter().filter(|row| row.is_active) {
        people.push(Person {
            expired: expired(row.certifications.as_deref(), &row.today)?,
            id: row.id,
            name: row.display_name,
            role: row.site_role,
            window_ended: row.window_ended,
        });
    }
    Ok(Snapshot { teams, records, roster_empty, people, unrostered })
}

/// What the rules said so far.
#[derive(Default)]
struct Judged {
    findings: Vec<Finding>,
    passed: f64,
    total: f64,
    errors: u32,
    warnings: u32,
}

impl Judged {
    fn pass(&mut self, weight: f64) {
        self.passed += weight;
        self.total += weight;
    }

    fn fail(
        &mut self,
        (rule, error): (&'static str, bool),
        message: String,
        element: Option<String>,
        suggestion: &'static str,
        details: Value,
    ) {
        let mut context = match details {
            Value::Object(details) => details,
            _ => Map::new(),
        };
        if let Some(element) = element.as_ref().filter(|element| !element.is_empty()) {
            context.insert("ref".to_owned(), element.as_str().into());
        }
        context.insert("suggestion".to_owned(), suggestion.into());
        self.total += if error { ERROR } else { WARNING };
        *(if error { &mut self.errors } else { &mut self.warnings }) += 1;
        self.findings.push(Finding {
            rule_id: rule,
            key: format!("teams.validation.{}", rule.trim_start_matches("teams.")),
            severity: if error { "error" } else { "warning" },
            message,
            element_ref: element,
            suggestion: Some(suggestion),
            context,
        });
    }

    /// `compute_quality_score`, rounded as Python rounds. None when no rule had anything to look at.
    fn score(&self) -> Result<Option<f64>, Stop> {
        if self.total == 0.0 {
            return Ok(None);
        }
        let mut ratio = self.passed / self.total;
        if self.errors > 0 {
            ratio = ratio.min(0.5 / f64::from(1 + self.errors));
        }
        let score = format!("{ratio:.4}").parse().map_err(|_| Stop::Forward("a score that cannot be written"))?;
        Ok(Some(score))
    }

    const fn status(&self) -> &'static str {
        if self.total == 0.0 {
            "skipped"
        } else if self.errors > 0 {
            "errors"
        } else if self.warnings > 0 {
            "warnings"
        } else {
            "passed"
        }
    }
}

const ERROR: f64 = 3.0;
const WARNING: f64 = 1.5;

fn one_default(of: &Snapshot, judged: &mut Judged) {
    let rule = ("teams.default_team_present", true);
    let defaults: Vec<&Team> = of.teams.iter().filter(|team| team.is_default && team.is_active).collect();
    match defaults.as_slice() {
        _ if of.teams.is_empty() => {}
        [_] => judged.pass(ERROR),
        [] => judged.fail(
            rule,
            "This project has no active default team, so adding a member has no team to put them on.".to_owned(),
            None,
            "Mark one team as the default so project membership resolves to it.",
            json!({"default_count": 0, "team_count": of.teams.len()}),
        ),
        several => {
            let names: Vec<&str> =
                several.iter().map(|team| if team.name.is_empty() { &team.id } else { &team.name }.as_str()).collect();
            let shown = names[..names.len().min(8)].join(", ");
            let message = format!(
                "{} teams are marked as the project default ({shown}), so which one a new member lands on is arbitrary.",
                names.len()
            );
            let details = json!({"default_count": names.len(), "team_names": names});
            judged.fail(rule, message, None, "Leave exactly one team marked as the default.", details);
        }
    }
}

fn has_viewer(of: &Snapshot, judged: &mut Judged) {
    if !of.records.is_empty() && of.records.values().all(|record| record.viewers > 0) {
        return judged.pass(ERROR);
    }
    for ((kind, entity), record) in of.records.iter().filter(|(_, record)| record.viewers == 0) {
        let message = format!(
            "{kind} {entity} is restricted to teams that have no members, \
             so nobody but the project owner and system admins can open it."
        );
        judged.fail(
            ("teams.restriction_has_viewer", true),
            message,
            Some(format!("{kind}/{entity}")),
            "Add members to one of the named teams, or lift the restriction on this record.",
            json!({"entity_type": kind, "entity_id": entity, "team_ids": record.teams}),
        );
    }
}

fn in_scope(of: &Snapshot, judged: &mut Judged) {
    if !of.records.is_empty() && of.records.values().all(|record| record.foreign.is_empty()) {
        return judged.pass(ERROR);
    }
    for ((kind, entity), record) in of.records.iter().filter(|(_, record)| !record.foreign.is_empty()) {
        let message = format!(
            "{kind} {entity} carries {} restriction(s) naming a team outside this project; \
             those rows are ignored when this project's access is resolved.",
            record.foreign.len()
        );
        judged.fail(
            ("teams.restriction_scope", true),
            message,
            Some(format!("{kind}/{entity}")),
            "Remove the out-of-project rows and restrict the record to a team of this project.",
            json!({"entity_type": kind, "entity_id": entity, "foreign_team_ids": record.foreign}),
        );
    }
}

fn has_members(of: &Snapshot, judged: &mut Judged) {
    let active: Vec<&Team> = of.teams.iter().filter(|team| team.is_active).collect();
    if !active.is_empty() && active.iter().all(|team| team.members > 0) {
        return judged.pass(WARNING);
    }
    for team in active.into_iter().filter(|team| team.members == 0) {
        let rest = if team.restrictions > 0 {
            format!(" but is named by {} restriction(s), which hides those records.", team.restrictions)
        } else {
            ", so it grants nobody anything.".to_owned()
        };
        judged.fail(
            ("teams.empty_team", false),
            format!("Team '{}' has no members{rest}", team.name),
            Some(team.id.clone()),
            "Add the people this team represents, or deactivate the team.",
            json!({"team_id": team.id, "team_name": team.name, "restriction_count": team.restrictions}),
        );
    }
}

fn distinct_names(of: &Snapshot, judged: &mut Judged) -> Result<(), Stop> {
    let mut by_name: Vec<(String, Vec<&Team>)> = Vec::new();
    for team in of.teams.iter().filter(|team| team.is_active) {
        let name = fold(py_strip(&team.name))?;
        match by_name.iter_mut().find(|(known, _)| *known == name) {
            Some((_, teams)) => teams.push(team),
            None => by_name.push((name, vec![team])),
        }
    }
    if by_name.is_empty() {
        return Ok(());
    }
    by_name.retain(|(name, teams)| !name.is_empty() && teams.len() > 1);
    if by_name.is_empty() {
        judged.pass(WARNING);
    }
    for (_, teams) in by_name {
        let first = teams[0];
        let message = format!(
            "{} active teams are called '{}', so a restriction can be pointed at the wrong one and still look right.",
            teams.len(),
            first.name
        );
        let ids: Vec<&str> = teams.iter().map(|team| team.id.as_str()).collect();
        judged.fail(
            ("teams.duplicate_team_name", false),
            message,
            Some(first.id.clone()),
            "Rename one of them so the picker shows which is which.",
            json!({"name": first.name, "team_ids": ids}),
        );
    }
    Ok(())
}

fn enforced(of: &Snapshot, judged: &mut Judged) {
    let rule = ("teams.restriction_enforced", false);
    let (mut unknown, mut open): (BTreeMap<&str, usize>, BTreeMap<&str, usize>) = Default::default();
    for (kind, _) in of.records.keys() {
        if !KINDS.contains(&kind.as_str()) {
            *unknown.entry(kind).or_default() += 1;
        } else if kind != ENFORCED {
            *open.entry(kind).or_default() += 1;
        }
    }
    if !of.records.is_empty() && unknown.is_empty() && open.is_empty() {
        return judged.pass(WARNING);
    }
    for (kind, count) in unknown {
        let message = format!(
            "{count} restriction(s) name the record kind '{kind}', which this platform no longer publishes, \
             so they are dead configuration and hide nothing."
        );
        let advice = "Remove these restrictions, or re-create them against a current record kind.";
        let details = json!({"entity_type": kind, "count": count, "known": false});
        judged.fail(rule, message, Some(kind.to_owned()), advice, details);
    }
    for (kind, count) in open {
        let message = format!(
            "{count} {kind} record(s) are marked restricted, but no module filters that record kind on read yet, \
             so the restriction is recorded rather than enforced."
        );
        let advice = "Treat these as an intention on record until the owning module adopts the filter.";
        let details = json!({"entity_type": kind, "count": count, "known": true});
        judged.fail(rule, message, Some(kind.to_owned()), advice, details);
    }
}

fn tickets_valid(of: &Snapshot, judged: &mut Judged) {
    if !of.people.is_empty() && of.people.iter().all(|person| person.expired.is_empty()) {
        return judged.pass(WARNING);
    }
    for person in of.people.iter().filter(|person| !person.expired.is_empty()) {
        judged.fail(
            ("teams.roster_ticket_valid", false),
            format!("{} is on the roster with an expired {}", person.name, person.expired.join(", ")),
            Some(person.id.clone()),
            "Record the renewed ticket, or take the person off the roster until it is renewed.",
            json!({"roster_member_id": person.id, "display_name": person.name, "expired": person.expired}),
        );
    }
}

fn window_open(of: &Snapshot, judged: &mut Judged) {
    if !of.people.is_empty() && of.people.iter().all(|person| !person.window_ended) {
        return judged.pass(WARNING);
    }
    for person in of.people.iter().filter(|person| person.window_ended) {
        judged.fail(
            ("teams.roster_window", false),
            format!("{} is still on the roster although their last day has passed", person.name),
            Some(person.id.clone()),
            "Extend the end date if they are still here, otherwise mark the line as left.",
            json!({"roster_member_id": person.id, "display_name": person.name}),
        );
    }
}

fn somebody_in_charge(of: &Snapshot, judged: &mut Judged) {
    let leads = |person: &Person| ROLES[..IN_CHARGE].iter().any(|(role, _)| *role == person.role);
    if of.people.iter().any(leads) {
        judged.pass(WARNING);
    } else if !of.people.is_empty() {
        judged.fail(
            ("teams.roster_site_lead", false),
            "Nobody on this roster holds a supervisory site role".to_owned(),
            None,
            "Give the project manager, site manager, superintendent or foreman their role.",
            json!({"people": of.people.len()}),
        );
    }
}

fn covers_access(of: &Snapshot, judged: &mut Judged) {
    if of.roster_empty {
        return;
    }
    if of.unrostered.is_empty() {
        return judged.pass(WARNING);
    }
    let message = format!(
        "{} person(s) can open this project but are not on the roster, \
         so their name appears on records with no trade, firm or role behind it",
        of.unrostered.len()
    );
    let advice = "Add them to the roster, or take their project access away.";
    judged.fail(("teams.roster_covers_access", false), message, None, advice, json!({"user_ids": of.unrostered}));
}

fn judge(of: &Snapshot) -> Result<Judged, Stop> {
    let mut judged = Judged::default();
    one_default(of, &mut judged);
    has_viewer(of, &mut judged);
    in_scope(of, &mut judged);
    has_members(of, &mut judged);
    distinct_names(of, &mut judged)?;
    enforced(of, &mut judged);
    tickets_valid(of, &mut judged);
    window_open(of, &mut judged);
    somebody_in_charge(of, &mut judged);
    covers_access(of, &mut judged);
    Ok(judged)
}

pub(crate) async fn report(ctx: Ctx, _: Principal) -> Outcome {
    ctx.state.runs_as_shipped(SET)?;
    let project = ctx.project()?;
    let judged = judge(&snapshot(&ctx, project).await?)?;
    Reply::json(&json!({
        "project_id": project,
        "status": judged.status(),
        "score": judged.score()?,
        "error_count": judged.errors,
        "warning_count": judged.warnings,
        "findings": judged.findings,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn team(id: &str, name: &str, default: bool, members: usize) -> Team {
        let (id, name) = (id.to_owned(), name.to_owned());
        Team { id, name, is_default: default, is_active: true, sort_order: 0, members, restrictions: 0 }
    }

    fn of(teams: Vec<Team>) -> Snapshot {
        let (records, people, unrostered) = Default::default();
        Snapshot { teams, records, roster_empty: true, people, unrostered }
    }

    #[test]
    fn nothing_to_check_is_no_pass() {
        let judged = judge(&of(Vec::new())).unwrap();
        assert_eq!((judged.status(), judged.score().unwrap()), ("skipped", None));
    }

    #[test]
    fn an_error_caps_the_score() {
        let judged = judge(&of(vec![team("a", "Crew", false, 1), team("b", " crew ", false, 1)])).unwrap();
        assert_eq!((judged.status(), judged.errors, judged.warnings), ("errors", 1, 1));
        // One of 3 + 1.5 + 1.5 passed, and one error allows a quarter.
        assert_eq!(judged.score().unwrap(), Some(0.25));
        assert_eq!(judged.findings[1].context["team_ids"], json!(["a", "b"]));
        assert_eq!(judged.findings[1].key, "teams.validation.duplicate_team_name");
        let clean = judge(&of(vec![team("a", "Crew", true, 1)])).unwrap();
        assert_eq!((clean.status(), clean.score().unwrap()), ("passed", Some(1.0)));
    }

    #[test]
    fn a_ticket_runs_out_the_day_after_its_last() {
        let stored = r#"[{"kind": " Crane ", "valid_until": "2026-01-01T00:00"}, {"valid_until": "2026-01-01"},
            {"kind": "x", "valid_until": "2026-01-02"}, {"kind": "y", "valid_until": "soon"}, 4]"#;
        assert_eq!(expired(Some(stored), "2026-01-02").unwrap(), ["Crane", "certification"]);
        assert!(expired(Some(r#"[{"valid_until": "20260101"}]"#), "2026-01-02").is_err());
    }
}
