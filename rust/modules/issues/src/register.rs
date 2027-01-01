//! The issues of a project in one list: filtered, sorted, counted and checked.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    json::one_decimal,
    party,
    stored::failed,
    text::{is_id, py_strip},
};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use time::{Date, Duration, OffsetDateTime};

use crate::sources::{Came, Issue, collect};

const LONGEST: i64 = 500;
const BUCKETS: [&str; 4] = ["open", "in_progress", "resolved", "closed"];
/// The most urgent first.
const RANKS: [&str; 5] = ["critical", "high", "medium", "low", "none"];

/// What a list asks for. A word nobody knows is left out, and nothing left means all.
#[derive(Default)]
struct Filters<'a> {
    sources: Vec<&'a str>,
    statuses: Vec<&'a str>,
    priorities: Vec<&'a str>,
    assignee: Option<&'a str>,
    company: Option<&'a str>,
    assigned_to_me: bool,
    issued_by_me: bool,
    my_team: bool,
    overdue: bool,
    due_this_week: bool,
    due_from: Option<Date>,
    due_to: Option<Date>,
    document: Option<&'a str>,
    version: Option<&'a str>,
    location: Option<&'a str>,
    search: Option<&'a str>,
    stale_only: bool,
}

impl<'a> Filters<'a> {
    fn asked(ctx: &'a Ctx) -> Result<Self, Stop> {
        let known = |name: &str, allowed: &[&str]| -> Vec<&'a str> {
            ctx.queries(name).into_iter().filter(|word| allowed.contains(word)).collect()
        };
        let text = |name: &str, longest: usize| {
            ask::text(ctx, name, 0, longest).map(|text| text.filter(|text| !text.is_empty()))
        };
        let flag = |name: &str| ask::flag(ctx, name).map(|flag| flag.unwrap_or(false));
        let sources: Vec<&str> = crate::sources::SOURCES.iter().map(|source| source.key).collect();
        let document = text("document_id", 64)?;
        if document.is_some_and(|id| !is_id(id) && canonical(id) != id) {
            return Err(Stop::Forward("a document id in another form"));
        }
        Ok(Self {
            sources: known("source", &sources),
            statuses: known("status", &BUCKETS),
            priorities: known("priority", &RANKS),
            assignee: text("assignee", 255)?,
            company: text("company", 255)?,
            assigned_to_me: flag("assigned_to_me")?,
            issued_by_me: flag("issued_by_me")?,
            my_team: flag("my_team")?,
            overdue: flag("overdue")?,
            due_this_week: flag("due_this_week")?,
            due_from: ask::day(ctx, "due_from")?,
            due_to: ask::day(ctx, "due_to")?,
            document,
            version: text("file_version_id", 64)?,
            location: text("location", 200)?,
            search: text("q", 200)?,
            stale_only: flag("stale_only")?,
        })
    }
}

/// An id in its one spelling, and any other text as it is.
fn canonical(text: &str) -> String {
    if is_id(text) {
        return text.to_owned();
    }
    let bare = text.replace("urn:", "").replace("uuid:", "");
    let digits = bare.trim_matches(['{', '}']).replace('-', "").to_lowercase();
    if digits.len() != 32 || !digits.bytes().all(|b| b.is_ascii_hexdigit()) {
        return text.to_owned();
    }
    [&digits[..8], &digits[8..12], &digits[12..16], &digits[16..20], &digits[20..]].join("-")
}

/// Who belongs with whom on the project.
#[derive(Default)]
struct Directory {
    me: HashSet<String>,
    team: HashSet<String>,
    company_of: HashMap<String, String>,
}

#[derive(sqlx::FromRow)]
struct Member {
    user_id: Option<String>,
    contact_id: Option<String>,
    company_name: Option<String>,
    team_id: Option<String>,
}

impl Member {
    fn ids(&self) -> impl Iterator<Item = &String> {
        self.user_id.iter().chain(&self.contact_id)
    }

    fn company(&self) -> &str {
        py_strip(self.company_name.as_deref().unwrap_or_default())
    }
}

impl Directory {
    fn of(me: &str, roster: &[Member], teams: &[(String, String)]) -> Self {
        let mut known = Self::default();
        known.me.insert(me.to_owned());
        let (mut my_teams, mut my_companies) = (HashSet::new(), HashSet::new());
        for member in roster {
            let company = member.company();
            if !company.is_empty() {
                for id in member.ids() {
                    known.company_of.entry(id.clone()).or_insert_with(|| company.to_owned());
                }
            }
            if member.user_id.as_deref() == Some(me) {
                known.me.extend(member.contact_id.clone());
                my_teams.extend(member.team_id.as_deref());
                if !company.is_empty() {
                    my_companies.insert(company.to_lowercase());
                }
            }
        }
        my_teams.extend(teams.iter().filter(|(user, _)| user == me).map(|(_, team)| team.as_str()));
        known.team.clone_from(&known.me);
        for member in roster {
            let same_team = member.team_id.as_deref().is_some_and(|team| my_teams.contains(team));
            if same_team || my_companies.contains(&member.company().to_lowercase()) {
                known.team.extend(member.ids().cloned());
            }
        }
        known
            .team
            .extend(teams.iter().filter(|(_, team)| my_teams.contains(team.as_str())).map(|(user, _)| user.clone()));
        known
    }

    async fn read(ctx: &Ctx, project: &str, me: &str, issues: &[Issue]) -> Result<Self, Stop> {
        let roster: Vec<Member> = sqlx::query_as(
            "SELECT r.user_id, r.contact_id, r.company_name, r.team_id FROM oe_teams_roster_member r \
             WHERE r.project_id = $1",
        )
        .bind(project)
        .fetch_all(&ctx.pool)
        .await?;
        let teams: Vec<(String, String)> = sqlx::query_as(
            "SELECT m.user_id, m.team_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
             WHERE t.project_id = $1",
        )
        .bind(project)
        .fetch_all(&ctx.pool)
        .await?;
        let mut known = Self::of(me, &roster, &teams);
        // The company of a contact that is not on the roster.
        let mut wanted: Vec<String> =
            issues.iter().filter_map(|issue| issue.assignee.as_deref()).map(canonical).collect();
        wanted.retain(|id| is_id(id) && !known.company_of.contains_key(id));
        wanted.sort_unstable();
        wanted.dedup();
        if !wanted.is_empty() {
            let companies: Vec<(String, String)> = sqlx::query_as(
                "SELECT c.id, c.company_name FROM oe_contacts_contact c WHERE c.id = ANY($1) AND c.company_name <> ''",
            )
            .bind(wanted)
            .fetch_all(&ctx.pool)
            .await?;
            known.company_of.extend(companies);
        }
        Ok(known)
    }

    fn company(&self, issue: &Issue) -> Option<&str> {
        self.company_of.get(&canonical(issue.assignee.as_deref()?)).map(String::as_str)
    }

    fn is_me(&self, party: Option<&str>) -> bool {
        party.is_some_and(|party| self.me.contains(&canonical(party)))
    }
}

/// The days an answer counts with.
#[derive(Clone, Copy)]
struct Days {
    as_of: Date,
    week: (Date, Date),
}

impl Days {
    fn overdue(&self, issue: &Issue) -> bool {
        issue.status != "closed" && issue.due.is_some_and(|due| due < self.as_of)
    }

    fn this_week(&self, issue: &Issue) -> bool {
        issue.due.is_some_and(|due| (self.week.0..=self.week.1).contains(&due))
    }
}

fn rank(issue: &Issue) -> usize {
    RANKS.iter().position(|rank| *rank == issue.priority).unwrap_or(RANKS.len())
}

impl Filters<'_> {
    /// Every filter the sources did not apply themselves.
    fn takes(&self, issue: &Issue, known: &Directory, days: Days) -> bool {
        let lower = |text: Option<&str>| text.unwrap_or_default().to_lowercase();
        let assignee = issue.assignee.as_deref().map(canonical);
        let assigned = |wanted: &str| {
            let wanted = py_strip(wanted);
            if wanted == "__none__" {
                return assignee.is_none();
            }
            assignee.as_deref() == Some(canonical(wanted).as_str())
                || lower(issue.assignee.as_deref()) == wanted.to_lowercase()
        };
        let statuses = if self.statuses.is_empty() { &BUCKETS[..3] } else { &self.statuses[..] };
        statuses.contains(&issue.status)
            && (self.priorities.is_empty() || self.priorities.contains(&issue.priority))
            && self.assignee.is_none_or(assigned)
            && (!self.assigned_to_me || known.is_me(issue.assignee.as_deref()))
            && (!self.issued_by_me || known.is_me(issue.raised_by.as_deref()))
            && (!self.my_team || assignee.as_ref().is_some_and(|id| known.team.contains(id)))
            && self.company.is_none_or(|name| lower(known.company(issue)) == py_strip(name).to_lowercase())
            && (!self.overdue || days.overdue(issue))
            && (!self.due_this_week || days.this_week(issue))
            && self.due_from.is_none_or(|from| issue.due.is_some_and(|due| due >= from))
            && self.due_to.is_none_or(|to| issue.due.is_some_and(|due| due <= to))
            && self.version.is_none_or(|id| issue.file_version_id.as_deref() == Some(id))
            && self
                .location
                .is_none_or(|part| lower(issue.location.as_deref()).contains(&py_strip(part).to_lowercase()))
            && self.search.is_none_or(|part| {
                let (reference, location) = (issue.reference.as_deref(), issue.location.as_deref());
                let hay = format!("{} {} {}", issue.title, reference.unwrap_or_default(), location.unwrap_or_default());
                hay.to_lowercase().contains(&py_strip(part).to_lowercase())
            })
    }
}

fn sort(issues: &mut [Issue], by: &str) {
    let due = |issue: &Issue| issue.due.unwrap_or(Date::MAX);
    match by {
        "due" => issues.sort_by(|a, b| (due(a), rank(a), &a.id).cmp(&(due(b), rank(b), &b.id))),
        "created" => {
            let at = |issue: &Issue| issue.created.as_ref().map_or(i64::MIN, |at| at.micros);
            issues.sort_by(|a, b| (at(b), &b.id).cmp(&(at(a), &a.id)));
        }
        _ => issues.sort_by(|a, b| (rank(a), due(a), &a.id).cmp(&(rank(b), due(b), &b.id))),
    }
}

/// The revision an issue was raised on and the one that counts now.
#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
struct Staleness {
    raised_label: Option<String>,
    current_label: Option<String>,
    current_document_id: Option<String>,
    is_stale: bool,
}

#[derive(sqlx::FromRow, Default, Clone)]
struct Version {
    id: String,
    version_number: i32,
    is_current: bool,
    /// How many current versions the file has. With two of them nobody knows.
    heads: i64,
    head_id: Option<String>,
    head_number: Option<i32>,
}

#[derive(sqlx::FromRow, Default, Clone)]
struct Document {
    id: String,
    revision_code: Option<String>,
    version: Option<i32>,
    newer_id: Option<String>,
    newer_code: Option<String>,
    newer_version: Option<i32>,
}

/// The revision code of a document, or the number of its upload.
fn label(code: Option<&str>, version: Option<i32>) -> Option<String> {
    let code = py_strip(code.unwrap_or_default());
    if code.is_empty() {
        version.filter(|number| *number != 0).map(|number| format!("v{number}"))
    } else {
        Some(code.to_owned())
    }
}

fn compare(document_id: Option<&str>, document: Option<&Document>, version: Option<&Version>) -> Option<Staleness> {
    let mut found = Staleness {
        raised_label: None,
        current_label: None,
        current_document_id: document_id.map(str::to_owned),
        is_stale: false,
    };
    if let Some(version) = version {
        found.raised_label = Some(format!("v{}", version.version_number));
        if !version.is_current {
            if version.heads > 1 {
                return None;
            }
            if version.head_id.as_ref().is_some_and(|head| *head != version.id) {
                found.is_stale = true;
                found.current_label = version.head_number.map(|number| format!("v{number}"));
            }
        }
        if found.current_label.is_none() {
            found.current_label.clone_from(&found.raised_label);
        }
    }
    if let Some(document) = document {
        let own = label(document.revision_code.as_deref(), document.version);
        if !py_strip(document.revision_code.as_deref().unwrap_or_default()).is_empty() {
            found.raised_label.clone_from(&own);
            if !found.is_stale {
                found.current_label.clone_from(&own);
            }
        }
        if document.newer_id.is_some() {
            found.is_stale = true;
            found.current_label = label(document.newer_code.as_deref(), document.newer_version);
            found.current_document_id.clone_from(&document.newer_id);
        }
        found.raised_label = found.raised_label.or(own);
        found.current_label = found.current_label.or_else(|| found.raised_label.clone());
    }
    Some(found)
}

/// The files the issues hang on, as far as they are known.
#[derive(Default)]
struct Files {
    documents: HashMap<String, Document>,
    versions: HashMap<String, Version>,
}

fn file_id(text: Option<&str>) -> Option<String> {
    text.map(canonical).filter(|id| is_id(id))
}

impl Files {
    async fn read(ctx: &Ctx, issues: &[Issue]) -> Result<Self, Stop> {
        let ids = |of: fn(&Issue) -> Option<&str>| -> Vec<String> {
            let found: HashSet<String> = issues.iter().filter_map(|issue| file_id(of(issue))).collect();
            found.into_iter().collect()
        };
        let documents = ids(|issue| issue.document_id.as_deref());
        let versions = ids(|issue| issue.file_version_id.as_deref());
        let mut files = Self::default();
        if !documents.is_empty() {
            let rows: Vec<Document> = sqlx::query_as(
                "SELECT d.id, d.revision_code, d.version, n.id AS newer_id, n.revision_code AS newer_code, \
                 n.version AS newer_version FROM oe_documents_document d LEFT JOIN LATERAL ( \
                   SELECT m.id, m.revision_code, m.version FROM oe_documents_document m \
                    WHERE d.is_current_revision IS FALSE AND m.is_current_revision IS NOT FALSE \
                      AND (m.id = coalesce(d.parent_document_id, d.id) \
                        OR m.parent_document_id = coalesce(d.parent_document_id, d.id)) \
                    ORDER BY m.created_at DESC, m.id DESC LIMIT 1) n ON true \
                 WHERE d.id = ANY($1)",
            )
            .bind(documents)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
            files.documents = rows.into_iter().map(|row| (row.id.clone(), row)).collect();
        }
        if !versions.is_empty() {
            let rows: Vec<Version> = sqlx::query_as(
                "SELECT f.id, f.version_number, f.is_current, h.heads, h.head_id, h.head_number \
                 FROM oe_file_version f CROSS JOIN LATERAL ( \
                   SELECT count(*) AS heads, min(g.id) AS head_id, min(g.version_number) AS head_number \
                     FROM oe_file_version g WHERE g.project_id = f.project_id AND g.file_kind = f.file_kind \
                      AND g.canonical_name = f.canonical_name AND g.is_current) h \
                 WHERE f.id = ANY($1)",
            )
            .bind(versions)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
            files.versions = rows.into_iter().map(|row| (row.id.clone(), row)).collect();
        }
        Ok(files)
    }

    fn of(&self, issue: &Issue) -> Option<Staleness> {
        let document = file_id(issue.document_id.as_deref());
        let version = file_id(issue.file_version_id.as_deref());
        if document.is_none() && version.is_none() {
            return None;
        }
        compare(
            document.as_deref(),
            document.as_ref().and_then(|id| self.documents.get(id)),
            version.as_ref().and_then(|id| self.versions.get(id)),
        )
    }
}

/// The list before it is cut into pages.
struct Register {
    issues: Vec<Issue>,
    sources: Vec<Came>,
    known: Directory,
    days: Days,
}

/// The first weekday of every country, 1 is Monday.
#[derive(Deserialize)]
struct Presets {
    presets: HashMap<String, Preset>,
}

#[derive(Deserialize)]
struct Preset {
    week_start: u8,
}

async fn days(ctx: &Ctx, project: &str) -> Result<Days, Stop> {
    let as_of = ask::day(ctx, "as_of")?.unwrap_or_else(|| OffsetDateTime::now_utc().date());
    let country: Option<Option<String>> =
        sqlx::query_scalar("SELECT p.country_code FROM oe_projects_project p WHERE p.id = $1")
            .bind(project)
            .fetch_optional(&ctx.pool)
            .await?;
    let code = py_strip(country.flatten().unwrap_or_default().as_str()).to_uppercase();
    let code = if code == "UK" { "GB" } else { code.as_str() };
    let file = ctx.registry::<Presets>("core/country_data/issue_register.json")?;
    let preset = file.presets.get(code).or_else(|| file.presets.get("generic"));
    let first = preset.ok_or(Stop::Forward("no first day of the week"))?.week_start;
    week(as_of, first).map(|week| Days { as_of, week }).ok_or(Stop::Forward("a week at the end of the calendar"))
}

fn week(as_of: Date, first: u8) -> Option<(Date, Date)> {
    let passed = (i64::from(as_of.weekday().number_from_monday()) - i64::from(first)).rem_euclid(7);
    let start = as_of.checked_sub(Duration::days(passed))?;
    Some((start, start.checked_add(Duration::days(6))?))
}

async fn register(ctx: &Ctx, user: &Principal, filters: &Filters<'_>, by: &str) -> Result<Register, Stop> {
    let project = ctx.project()?;
    let days = days(ctx, project).await?;
    let closed_too = filters.statuses.contains(&"closed");
    let (mut issues, sources) = collect(ctx, user, project, &filters.sources, filters.document, closed_too).await?;
    let known = Directory::read(ctx, project, &user.id, &issues).await?;
    issues.retain(|issue| filters.takes(issue, &known, days));
    if filters.stale_only {
        let files = Files::read(ctx, &issues).await?;
        issues.retain(|issue| files.of(issue).is_some_and(|found| found.is_stale));
    }
    sort(&mut issues, by);
    Ok(Register { issues, sources, known, days })
}

#[derive(Serialize)]
struct Item<'a> {
    id: &'a str,
    raw_id: &'a str,
    source: &'a str,
    title: &'a str,
    reference: Option<&'a str>,
    status: &'a str,
    raw_status: &'a str,
    priority: &'a str,
    assignee: Option<&'a str>,
    assignee_name: Option<&'a str>,
    company: Option<&'a str>,
    raised_by: Option<&'a str>,
    raised_by_name: Option<&'a str>,
    due_date: Option<String>,
    created_at: Option<&'a str>,
    closed_at: Option<&'a str>,
    is_overdue: bool,
    document_id: Option<&'a str>,
    file_version_id: Option<&'a str>,
    location: Option<&'a str>,
    deep_link: &'a str,
    staleness: Option<Staleness>,
    guest_responses: i64,
}

#[derive(Serialize)]
struct Source {
    source: &'static str,
    status: &'static str,
    count: usize,
    truncated: bool,
}

#[derive(Serialize, Default)]
struct Counts {
    total: usize,
    by_source: Map<String, Value>,
    by_status: Map<String, Value>,
    by_priority: Map<String, Value>,
    overdue: usize,
    due_this_week: usize,
    assigned_to_me: usize,
    issued_by_me: usize,
    unassigned: usize,
    stale: usize,
}

#[derive(Serialize)]
struct List<'a> {
    items: Vec<Item<'a>>,
    total: usize,
    offset: i64,
    limit: i64,
    counts: Counts,
    sources: Vec<Source>,
    week_start: String,
    week_end: String,
    as_of: String,
}

/// How often each word comes, in the order the words come first.
fn tally<'a>(words: impl Iterator<Item = &'a str>) -> Map<String, Value> {
    let mut found = Map::new();
    for word in words {
        let so_far = found.get(word).and_then(Value::as_i64).unwrap_or(0);
        found.insert(word.to_owned(), json!(so_far + 1));
    }
    found
}

impl Register {
    fn counts(&self, stale: usize) -> Counts {
        let count = |test: &dyn Fn(&Issue) -> bool| self.issues.iter().filter(|issue| test(issue)).count();
        Counts {
            total: self.issues.len(),
            by_source: tally(self.issues.iter().map(|issue| issue.source)),
            by_status: tally(self.issues.iter().map(|issue| issue.status)),
            by_priority: tally(self.issues.iter().map(|issue| issue.priority)),
            overdue: count(&|issue| self.days.overdue(issue)),
            due_this_week: count(&|issue| self.days.this_week(issue) && issue.status != "closed"),
            assigned_to_me: count(&|issue| self.known.is_me(issue.assignee.as_deref())),
            issued_by_me: count(&|issue| self.known.is_me(issue.raised_by.as_deref())),
            unassigned: count(&|issue| issue.assignee.is_none()),
            stale,
        }
    }
}

/// How many answers of guests each of the issues has.
async fn answers(ctx: &Ctx, project: &str, page: &[Issue]) -> Result<HashMap<String, i64>, Stop> {
    let ids: Vec<&str> = page.iter().map(|issue| issue.raw_id.as_str()).collect();
    if ids.is_empty() {
        return Ok(HashMap::new());
    }
    let rows: Vec<(String, i64)> = sqlx::query_as(
        "SELECT g.source || ':' || g.source_id, count(*) FROM oe_issues_guest_response g \
         WHERE g.project_id::text = $1 AND g.source_id = ANY($2) GROUP BY g.source, g.source_id",
    )
    .bind(project)
    .bind(ids)
    .fetch_all(&ctx.pool)
    .await?;
    Ok(rows.into_iter().collect())
}

pub async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let filters = Filters::asked(&ctx)?;
    let by = ask::one_of(&ctx, "sort", &["priority", "due", "created"])?.unwrap_or("priority");
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, LONGEST)?.unwrap_or(50);
    let found = register(&ctx, &user, &filters, by).await?;
    let total = found.issues.len();
    let from = usize::try_from(offset).unwrap_or(total).min(total);
    let until = from.saturating_add(usize::try_from(limit).unwrap_or(0)).min(total);
    let page = &found.issues[from..until];
    let files = Files::read(&ctx, page).await?;
    // Collected, because a `flat_map` held over the wait is not `Send` for every lifetime.
    let parties: Vec<&str> =
        page.iter().flat_map(|issue| [issue.assignee.as_deref(), issue.raised_by.as_deref()]).flatten().collect();
    let names = party::names(&ctx.pool, parties.into_iter()).await?;
    let answers = answers(&ctx, ctx.project()?, page).await?;
    let name = |id: Option<&str>| names.get(id?).map(String::as_str);
    let items: Vec<Item> = page
        .iter()
        .map(|issue| Item {
            id: &issue.id,
            raw_id: &issue.raw_id,
            source: issue.source,
            title: &issue.title,
            reference: issue.reference.as_deref(),
            status: issue.status,
            raw_status: &issue.raw_status,
            priority: issue.priority,
            assignee: issue.assignee.as_deref(),
            assignee_name: name(issue.assignee.as_deref()),
            company: found.known.company(issue),
            raised_by: issue.raised_by.as_deref(),
            raised_by_name: name(issue.raised_by.as_deref()),
            due_date: issue.due.map(|due| due.to_string()),
            created_at: issue.created.as_ref().map(|at| at.text.as_str()),
            closed_at: issue.closed.as_ref().map(|at| at.text.as_str()),
            is_overdue: found.days.overdue(issue),
            document_id: issue.document_id.as_deref(),
            file_version_id: issue.file_version_id.as_deref(),
            location: issue.location.as_deref(),
            deep_link: &issue.link,
            staleness: files.of(issue),
            guest_responses: answers.get(&issue.id).copied().unwrap_or(0),
        })
        .collect();
    let stale = items.iter().filter(|item| item.staleness.as_ref().is_some_and(|found| found.is_stale)).count();
    let source = |(source, status, truncated): &Came| Source {
        source: *source,
        status: *status,
        count: found.issues.iter().filter(|issue| issue.source == *source).count(),
        truncated: *truncated,
    };
    Reply::json(&List {
        items,
        total,
        offset,
        limit,
        counts: found.counts(stale),
        sources: found.sources.iter().map(source).collect(),
        week_start: found.days.week.0.to_string(),
        week_end: found.days.week.1.to_string(),
        as_of: found.days.as_of.to_string(),
    })
}

#[derive(Serialize)]
struct Kpi {
    open: usize,
    overdue: usize,
    closed: usize,
    avg_days_to_close: Option<f64>,
}

#[derive(Serialize)]
struct Kpis {
    #[serde(flatten)]
    all: Kpi,
    by_source: Map<String, Value>,
    by_company: Map<String, Value>,
    as_of: String,
}

/// `sum()` of floats in Python 3.12 and later, which keeps what each addition loses.
fn py_sum(values: &[f64]) -> f64 {
    let (mut total, mut lost) = (0.0_f64, 0.0_f64);
    for &value in values {
        let next = total + value;
        lost += if total.abs() >= value.abs() { (total - next) + value } else { (value - next) + total };
        total = next;
    }
    if lost != 0.0 && lost.is_finite() { total + lost } else { total }
}

#[allow(clippy::cast_precision_loss)]
fn kpi(issues: &[&Issue], days: Days) -> Kpi {
    let closed: Vec<&&Issue> = issues.iter().filter(|issue| issue.status == "closed").collect();
    let lasted: Vec<f64> = closed
        .iter()
        .filter_map(|issue| Some(issue.closed.as_ref()?.micros - issue.created.as_ref()?.micros))
        .filter(|micros| *micros >= 0)
        .map(|micros| micros as f64 / 1e6 / 86400.0)
        .collect();
    Kpi {
        open: issues.len() - closed.len(),
        overdue: issues.iter().filter(|issue| days.overdue(issue)).count(),
        closed: closed.len(),
        avg_days_to_close: (!lasted.is_empty()).then(|| one_decimal(py_sum(&lasted) / lasted.len() as f64)),
    }
}

fn grouped<'a>(
    issues: &[&'a Issue],
    days: Days,
    key: impl Fn(&'a Issue) -> &'a str,
) -> Result<Map<String, Value>, Stop> {
    let mut groups: Vec<(&str, Vec<&Issue>)> = Vec::new();
    for &issue in issues {
        let name = key(issue);
        match groups.iter_mut().find(|(known, _)| *known == name) {
            Some((_, group)) => group.push(issue),
            None => groups.push((name, vec![issue])),
        }
    }
    let told = |(name, group): (&str, Vec<&Issue>)| -> Result<(String, Value), Stop> {
        let value = serde_json::to_value(kpi(&group, days)).map_err(|_| Stop::Forward("figures that are no JSON"))?;
        Ok((name.to_owned(), value))
    };
    groups.into_iter().map(told).collect()
}

pub async fn kpis(ctx: Ctx, user: Principal) -> Outcome {
    let filters = Filters { statuses: BUCKETS.to_vec(), ..Filters::default() };
    let found = register(&ctx, &user, &filters, "priority").await?;
    let issues: Vec<&Issue> = found.issues.iter().collect();
    Reply::json(&Kpis {
        all: kpi(&issues, found.days),
        by_source: grouped(&issues, found.days, |issue| issue.source)?,
        by_company: grouped(&issues, found.days, |issue| {
            let nobody = if issue.assignee.is_none() { "unassigned" } else { "unknown" };
            found.known.company(issue).unwrap_or(nobody)
        })?,
        as_of: found.days.as_of.to_string(),
    })
}

#[derive(Serialize)]
struct Failed<'a> {
    rule_id: &'static str,
    severity: &'static str,
    message: String,
    issue_id: &'a str,
}

#[derive(Serialize)]
struct Checks<'a> {
    checked: usize,
    failed: Vec<Failed<'a>>,
}

/// Four questions to the most urgent open issues, one after the other.
pub async fn checks(ctx: Ctx, user: Principal) -> Outcome {
    let mut found = register(&ctx, &user, &Filters::default(), "priority").await?;
    found.issues.truncate(LONGEST as usize);
    let issues = &found.issues;
    let files = Files::read(&ctx, issues).await?;
    let texts = ctx.texts("locales")?;
    let mut failed = Vec::new();
    let open = || issues.iter().filter(|issue| matches!(issue.status, "open" | "in_progress"));
    for issue in open().filter(|issue| found.days.overdue(issue)) {
        let due = issue.due.map(|due| due.to_string()).unwrap_or_default();
        let message =
            texts.say("issues_register.overdue", &[("title", issue.title.as_str()), ("due", due.as_str())])?;
        failed.push(Failed { rule_id: "issues.overdue_open", severity: "warning", message, issue_id: &issue.id });
    }
    for issue in open().filter(|issue| issue.assignee.is_none()) {
        let message = texts.say("issues_register.unassigned", &[("title", issue.title.as_str())])?;
        failed.push(Failed { rule_id: "issues.unassigned_open", severity: "info", message, issue_id: &issue.id });
    }
    for issue in open() {
        let Some(stale) = files.of(issue).filter(|stale| stale.is_stale) else { continue };
        let (raised, current) = (stale.raised_label.unwrap_or_default(), stale.current_label.unwrap_or_default());
        let values = [("title", issue.title.as_str()), ("raised", raised.as_str()), ("current", current.as_str())];
        let message = texts.say("issues_register.stale", &values)?;
        failed.push(Failed { rule_id: "issues.stale_revision", severity: "warning", message, issue_id: &issue.id });
    }
    for issue in open().filter(|issue| matches!(issue.priority, "critical" | "high") && issue.due.is_none()) {
        let message = texts.say("issues_register.urgent_no_due", &[("title", issue.title.as_str())])?;
        failed.push(Failed { rule_id: "issues.urgent_without_due", severity: "warning", message, issue_id: &issue.id });
    }
    Reply::json(&Checks { checked: issues.len(), failed })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ids_in_any_spelling() {
        let id = "0a000000-0000-4000-8000-000000000001";
        assert_eq!(canonical("{0A000000-0000-4000-8000-000000000001}"), id);
        assert_eq!(canonical("0a000000000040008000000000000001"), id);
        assert_eq!((canonical("Bau AG"), canonical("")), ("Bau AG".to_owned(), String::new()));
    }

    #[test]
    fn weeks() {
        let day = |text: &str| oe_core::text::day(text).unwrap();
        // 2026-05-06 is a Wednesday.
        assert_eq!(week(day("2026-05-06"), 1), Some((day("2026-05-04"), day("2026-05-10"))));
        assert_eq!(week(day("2026-05-06"), 7), Some((day("2026-05-03"), day("2026-05-09"))));
        assert_eq!(week(day("2026-05-06"), 6), Some((day("2026-05-02"), day("2026-05-08"))));
    }

    #[test]
    fn who_is_my_team() {
        let member = |user: &str, contact: Option<&str>, company: &str, team: Option<&str>| Member {
            user_id: Some(user.to_owned()),
            contact_id: contact.map(str::to_owned),
            company_name: Some(company.to_owned()),
            team_id: team.map(str::to_owned),
        };
        let roster = [
            member("me", Some("card"), " Bau AG ", Some("t1")),
            member("b", None, "bau ag", None),
            member("c", None, "", Some("t2")),
            member("d", None, "Other", None),
        ];
        let known = Directory::of("me", &roster, &[("me".into(), "t2".into()), ("e".into(), "t2".into())]);
        let mut team: Vec<&str> = known.team.iter().map(String::as_str).collect();
        team.sort_unstable();
        assert_eq!(team, ["b", "c", "card", "e", "me"]);
        assert!(known.me.contains("card") && known.company_of["card"] == "Bau AG");
    }

    #[test]
    fn revisions() {
        let version = Version {
            id: "a".into(),
            version_number: 1,
            heads: 1,
            head_id: Some("b".into()),
            head_number: Some(3),
            ..Version::default()
        };
        let found = compare(None, None, Some(&version)).unwrap();
        assert_eq!((found.raised_label.as_deref(), found.current_label.as_deref()), (Some("v1"), Some("v3")));
        assert!(found.is_stale);
        assert_eq!(compare(None, None, Some(&Version { heads: 2, ..version })), None);
        let document = Document {
            id: "d".into(),
            revision_code: Some(" P01 ".into()),
            version: Some(2),
            newer_id: Some("e".into()),
            newer_code: None,
            newer_version: Some(4),
        };
        let found = compare(Some("d"), Some(&document), None).unwrap();
        assert_eq!((found.raised_label.as_deref(), found.current_label.as_deref()), (Some("P01"), Some("v4")));
        assert_eq!(found.current_document_id.as_deref(), Some("e"));
        let gone = compare(Some("d"), None, None).unwrap();
        assert!(gone.raised_label.is_none() && !gone.is_stale);
    }
}
