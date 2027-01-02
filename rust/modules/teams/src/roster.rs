//! The roster of a project: who is on the job, what it adds up to, and who can be added.

use std::collections::BTreeSet;

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, ask, text::day, text::py_strip};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::unmasked;

pub(crate) const TRADES: [(&str, &str); 23] = [
    ("earthworks", "Earthworks"),
    ("demolition", "Demolition"),
    ("concrete", "Concrete"),
    ("steel_erection", "Steel erection"),
    ("carpentry", "Carpentry"),
    ("masonry", "Masonry"),
    ("roofing", "Roofing"),
    ("waterproofing", "Waterproofing"),
    ("facade", "Facade"),
    ("drywall", "Drywall"),
    ("joinery", "Joinery"),
    ("tiling", "Tiling"),
    ("painting", "Painting"),
    ("plumbing", "Plumbing"),
    ("hvac", "HVAC"),
    ("electrical", "Electrical"),
    ("fire_protection", "Fire protection"),
    ("elevators", "Elevators"),
    ("scaffolding", "Scaffolding"),
    ("asphalt", "Asphalt and paving"),
    ("landscaping", "Landscaping"),
    ("commissioning", "Commissioning"),
    ("other", "Other trade"),
];

/// In the order the roster reads: people in charge first.
pub(crate) const ROLES: [(&str, &str); 22] = [
    ("project_manager", "Project manager"),
    ("site_manager", "Site manager"),
    ("superintendent", "Superintendent"),
    ("foreman", "Foreman"),
    ("section_engineer", "Site engineer"),
    ("quantity_surveyor", "Quantity surveyor"),
    ("cost_engineer", "Cost engineer"),
    ("planner", "Planner"),
    ("procurement", "Procurement"),
    ("safety_officer", "Health and safety officer"),
    ("quality_manager", "Quality manager"),
    ("environmental_officer", "Environmental officer"),
    ("design_manager", "Design manager"),
    ("architect", "Architect"),
    ("structural_engineer", "Structural engineer"),
    ("mep_engineer", "MEP engineer"),
    ("bim_coordinator", "BIM coordinator"),
    ("surveyor", "Setting-out surveyor"),
    ("operative", "Operative"),
    ("client_representative", "Client representative"),
    ("contract_administrator", "Contract administrator"),
    ("other", "Other role"),
];

fn label<'a>(terms: &[(&'a str, &'a str)], key: &'a str) -> &'a str {
    terms.iter().find(|(term, _)| *term == key).map_or(key, |(_, label)| label)
}

/// `str.casefold`, for the alphabets where it is the same as lowering.
pub(crate) fn fold(text: &str) -> Result<String, Stop> {
    let same = |c: char| {
        c.is_ascii() || ('\u{c0}'..='\u{ff}').contains(&c) && c != 'ß' || ('\u{400}'..='\u{45f}').contains(&c)
    };
    if text.chars().all(same) {
        Ok(text.to_lowercase())
    } else {
        Err(Stop::Forward("a name Python folds in its own way"))
    }
}

#[derive(Serialize)]
struct Certification {
    kind: String,
    number: String,
    issued_by: String,
    valid_until: Option<String>,
    expired: bool,
    days_remaining: Option<i64>,
}

/// The stored tickets of one line. An entry that is not exactly what the schema wrote is Python's.
fn certifications(stored: Option<&str>, today: &str) -> Result<Vec<Certification>, Stop> {
    let odd = || Stop::Forward("a ticket Python reads in its own way");
    let Some(stored) = stored else { return Ok(Vec::new()) };
    let value: Value = serde_json::from_str(stored).map_err(|_| odd())?;
    let Value::Array(entries) = value else { return Ok(Vec::new()) };
    let today = day(today).ok_or_else(odd)?;
    let mut read = Vec::new();
    for entry in entries {
        let Value::Object(entry) = entry else { continue };
        if entry.keys().any(|key| !["kind", "number", "issued_by", "valid_until"].contains(&key.as_str())) {
            return Err(odd());
        }
        let text = |name: &str, least: usize, most: usize| {
            let value = match entry.get(name) {
                None if least == 0 => "",
                found => found.and_then(Value::as_str).ok_or_else(odd)?,
            };
            let value = py_strip(value);
            let control = value.chars().any(|c| c.is_ascii_control() && !matches!(c, '\t' | '\n' | '\r'));
            let size = value.chars().count();
            if control || size < least || size > most { Err(odd()) } else { Ok(value.to_owned()) }
        };
        let (valid_until, days_remaining) = match entry.get("valid_until") {
            None | Some(Value::Null) => (None, None),
            Some(Value::String(written)) => {
                let until = day(written).ok_or_else(odd)?;
                (Some(written.clone()), Some((until - today).whole_days()))
            }
            Some(_) => return Err(odd()),
        };
        read.push(Certification {
            kind: text("kind", 1, 120)?,
            number: text("number", 0, 120)?,
            issued_by: text("issued_by", 0, 255)?,
            expired: days_remaining.is_some_and(|days| days < 0),
            valid_until,
            days_remaining,
        });
    }
    Ok(read)
}

#[derive(FromRow)]
pub(crate) struct Line {
    pub(crate) id: String,
    team_id: Option<String>,
    user_id: Option<String>,
    contact_id: Option<String>,
    resource_id: Option<String>,
    display_name: String,
    company_name: String,
    trade: String,
    site_role: String,
    email: String,
    phone: String,
    starts_on: Option<String>,
    ends_on: Option<String>,
    allocation_percent: Option<i32>,
    certifications: Option<String>,
    notes: String,
    is_active: bool,
    team_name: Option<String>,
    full_name: Option<String>,
    user_email: Option<String>,
    user_active: Option<bool>,
    first_name: Option<String>,
    last_name: Option<String>,
    firm: Option<String>,
    has_access: bool,
    off_window: bool,
    today: String,
}

/// Every line of the roster, in the database's order of names.
pub(crate) const LINES: &str = "SELECT m.id::text, m.team_id::text, m.user_id::text, m.contact_id::text, m.resource_id::text, \
    m.display_name, m.company_name, m.trade, m.site_role, m.email, m.phone, m.starts_on::text, m.ends_on::text, \
    m.allocation_percent, m.certifications::text, m.notes, m.is_active, t.name AS team_name, u.full_name, \
    u.email AS user_email, u.is_active AS user_active, c.first_name, c.last_name, c.company_name AS firm, \
    EXISTS (SELECT 1 FROM oe_teams_membership a JOIN oe_teams_team at ON at.id = a.team_id \
        WHERE at.project_id = m.project_id AND a.user_id = m.user_id) AS has_access, \
    coalesce(d.today < m.starts_on, false) OR coalesce(d.today > m.ends_on, false) AS off_window, \
    d.today::text AS today \
    FROM oe_teams_roster_member m \
    CROSS JOIN (SELECT (now() AT TIME ZONE 'UTC')::date AS today) d \
    LEFT JOIN oe_teams_team t ON t.id = m.team_id \
    LEFT JOIN oe_users_user u ON u.id = m.user_id \
    LEFT JOIN oe_contacts_contact c ON c.id = m.contact_id \
    WHERE m.project_id = $1 AND ($2 OR m.is_active) ORDER BY m.display_name";

#[derive(Serialize)]
pub(crate) struct Member {
    id: String,
    project_id: String,
    team_id: Option<String>,
    team_name: String,
    user_id: Option<String>,
    contact_id: Option<String>,
    resource_id: Option<String>,
    source: &'static str,
    display_name: String,
    company_name: String,
    trade: String,
    trade_label: String,
    site_role: String,
    site_role_label: String,
    email: String,
    phone: String,
    starts_on: Option<String>,
    ends_on: Option<String>,
    allocation_percent: Option<i32>,
    certifications: Vec<Certification>,
    notes: String,
    is_active: bool,
    has_project_access: bool,
    user_is_inactive: bool,
    off_window: bool,
    expired_certification_count: usize,
}

/// A contact's name, or the firm's where the contact is a company.
pub(crate) fn person(first: Option<&str>, last: Option<&str>, firm: Option<&str>) -> String {
    let parts: Vec<&str> = [first, last].into_iter().flatten().filter(|part| !part.is_empty()).collect();
    let name = py_strip(&parts.join(" ")).to_owned();
    if name.is_empty() { py_strip(firm.unwrap_or_default()).to_owned() } else { name }
}

pub(crate) fn member(line: Line, project: &str) -> Result<Member, Stop> {
    let mut name = line.display_name;
    if name.is_empty()
        && let Some(email) = &line.user_email
    {
        let full = py_strip(line.full_name.as_deref().unwrap_or_default());
        name = if full.is_empty() { email.clone() } else { full.to_owned() };
    }
    if name.is_empty() && line.contact_id.is_some() {
        name = person(line.first_name.as_deref(), line.last_name.as_deref(), line.firm.as_deref());
    }
    let tickets = certifications(line.certifications.as_deref(), &line.today)?;
    let source = match (&line.user_id, &line.contact_id) {
        (Some(_), _) => "user",
        (None, Some(_)) => "contact",
        _ => "manual",
    };
    Ok(Member {
        id: line.id,
        project_id: project.to_owned(),
        team_id: line.team_id,
        team_name: line.team_name.unwrap_or_default(),
        has_project_access: line.user_id.is_some() && line.has_access,
        user_id: line.user_id,
        contact_id: line.contact_id,
        resource_id: line.resource_id,
        source,
        display_name: name,
        company_name: line.company_name,
        trade_label: label(&TRADES, &line.trade).to_owned(),
        trade: line.trade,
        site_role_label: label(&ROLES, &line.site_role).to_owned(),
        site_role: line.site_role,
        email: if line.email.is_empty() { line.user_email.unwrap_or_default() } else { line.email },
        phone: line.phone,
        starts_on: line.starts_on,
        ends_on: line.ends_on,
        allocation_percent: line.allocation_percent,
        expired_certification_count: tickets.iter().filter(|ticket| ticket.expired).count(),
        certifications: tickets,
        notes: line.notes,
        is_active: line.is_active,
        user_is_inactive: line.user_active == Some(false),
        off_window: line.off_window,
    })
}

async fn lines(ctx: &Ctx, inactive: bool) -> Result<(String, Vec<Line>), Stop> {
    let project = ctx.project()?.to_string();
    let rows = sqlx::query_as(LINES).bind(&project).bind(inactive).fetch_all(&ctx.pool).await?;
    Ok((project, rows))
}

#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: usize,
    offset: usize,
    limit: usize,
}

pub(crate) async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let inactive = ask::flag(&ctx, "include_inactive")?.unwrap_or(true);
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(50);
    let (offset, limit) = (offset as usize, limit as usize);
    let (project, rows) = lines(&ctx, inactive).await?;
    let mut sorted = Vec::with_capacity(rows.len());
    for row in rows {
        let line = member(row, &project)?;
        let team = if line.team_name.is_empty() { "\u{ffff}".to_owned() } else { fold(&line.team_name)? };
        let rank = ROLES.iter().position(|(key, _)| *key == line.site_role).unwrap_or(ROLES.len() + 1);
        sorted.push(((!line.is_active, team, rank, fold(&line.display_name)?), line));
    }
    sorted.sort_by(|a, b| a.0.cmp(&b.0));
    let total = sorted.len();
    let items: Vec<Member> = sorted.into_iter().skip(offset).take(limit).map(|(_, line)| line).collect();
    Reply::json(&Page { items, total, offset, limit })
}

#[derive(Serialize)]
struct Count {
    key: &'static str,
    label: &'static str,
    count: usize,
}

fn counted(terms: &[(&'static str, &'static str)], held: &[String]) -> Vec<Count> {
    let count = |key: &str| held.iter().filter(|one| *one == key).count();
    let all = terms.iter().map(|&(key, label)| Count { key, label, count: count(key) });
    all.filter(|term| term.count > 0).collect()
}

#[derive(Serialize)]
struct Summary {
    project_id: String,
    headcount: usize,
    active_headcount: usize,
    company_count: usize,
    without_access_count: usize,
    unrostered_member_count: i64,
    expired_certification_count: usize,
    off_window_count: usize,
    by_trade: Vec<Count>,
    by_site_role: Vec<Count>,
}

/// People with access to the project who are on no line of its roster.
const UNROSTERED: &str = "SELECT count(DISTINCT a.user_id) FROM oe_teams_membership a \
    JOIN oe_teams_team t ON t.id = a.team_id WHERE t.project_id = $1 AND NOT EXISTS \
    (SELECT 1 FROM oe_teams_roster_member m WHERE m.project_id = $1 AND m.user_id = a.user_id)";

pub(crate) async fn summary(ctx: Ctx, _: Principal) -> Outcome {
    let (project, rows) = lines(&ctx, true).await?;
    let headcount = rows.len();
    let (mut trades, mut roles) = (Vec::new(), Vec::new());
    let mut companies = BTreeSet::new();
    let (mut active, mut without_access, mut expired, mut off_window) = (0, 0, 0, 0);
    for line in rows.into_iter().filter(|line| line.is_active) {
        active += 1;
        if !line.company_name.is_empty() {
            companies.insert(fold(&line.company_name)?);
        }
        without_access += usize::from(line.user_id.is_none() || !line.has_access);
        let tickets = certifications(line.certifications.as_deref(), &line.today)?;
        expired += tickets.iter().filter(|ticket| ticket.expired).count();
        off_window += usize::from(line.off_window);
        trades.push(line.trade);
        roles.push(line.site_role);
    }
    let unrostered = sqlx::query_scalar(UNROSTERED).bind(&project).fetch_one(&ctx.pool).await?;
    Reply::json(&Summary {
        project_id: project,
        headcount,
        active_headcount: active,
        company_count: companies.len(),
        without_access_count: without_access,
        unrostered_member_count: unrostered,
        expired_certification_count: expired,
        off_window_count: off_window,
        by_trade: counted(&TRADES, &trades),
        by_site_role: counted(&ROLES, &roles),
    })
}

#[derive(Serialize, FromRow)]
struct Candidate {
    id: String,
    source: &'static str,
    name: String,
    email: String,
    phone: String,
    company_name: String,
    on_roster: bool,
    has_project_access: bool,
}

#[derive(FromRow)]
struct User {
    id: String,
    full_name: Option<String>,
    email: String,
    on_roster: bool,
    has_access: bool,
}

#[derive(FromRow)]
struct Contact {
    id: String,
    first_name: Option<String>,
    last_name: Option<String>,
    company_name: Option<String>,
    primary_email: Option<String>,
    primary_phone: Option<String>,
    on_roster: bool,
}

const USERS: &str = "SELECT u.id::text, u.full_name, u.email, \
    EXISTS (SELECT 1 FROM oe_teams_roster_member m WHERE m.project_id = $1 AND m.user_id = u.id) AS on_roster, \
    EXISTS (SELECT 1 FROM oe_teams_membership a JOIN oe_teams_team t ON t.id = a.team_id \
        WHERE t.project_id = $1 AND a.user_id = u.id) AS has_access \
    FROM oe_users_user u WHERE u.is_active \
    AND ($2 = '' OR u.full_name ILIKE '%' || $2 || '%' OR u.email ILIKE '%' || $2 || '%') \
    ORDER BY u.full_name, u.email LIMIT $3";
const USER_COUNT: &str = "SELECT count(*) FROM oe_users_user u WHERE u.is_active \
    AND ($1 = '' OR u.full_name ILIKE '%' || $1 || '%' OR u.email ILIKE '%' || $1 || '%')";
const CONTACTS: &str = "SELECT c.id::text, c.first_name, c.last_name, c.company_name, c.primary_email, \
    c.primary_phone, \
    EXISTS (SELECT 1 FROM oe_teams_roster_member m WHERE m.project_id = $1 AND m.contact_id = c.id) AS on_roster \
    FROM oe_contacts_contact c WHERE c.is_active \
    AND ($2 = '' OR c.first_name ILIKE '%' || $2 || '%' OR c.last_name ILIKE '%' || $2 || '%' \
        OR c.company_name ILIKE '%' || $2 || '%' OR c.primary_email ILIKE '%' || $2 || '%') \
    ORDER BY c.company_name, c.last_name LIMIT $3";
const CONTACT_COUNT: &str = "SELECT count(*) FROM oe_contacts_contact c WHERE c.is_active \
    AND ($1 = '' OR c.first_name ILIKE '%' || $1 || '%' OR c.last_name ILIKE '%' || $1 || '%' \
        OR c.company_name ILIKE '%' || $1 || '%' OR c.primary_email ILIKE '%' || $1 || '%')";

pub(crate) async fn candidates(ctx: Ctx, _: Principal) -> Outcome {
    let query = ask::text(&ctx, "q", 0, 120)?.unwrap_or_default();
    let limit = ask::whole(&ctx, "limit", 1, 200)?.unwrap_or(50);
    unmasked()?;
    let project = ctx.project()?.to_string();
    let needle = py_strip(query).to_lowercase();
    let users: Vec<User> = sqlx::query_as(USERS).bind(&project).bind(&needle).bind(limit).fetch_all(&ctx.pool).await?;
    let contacts: Vec<Contact> =
        sqlx::query_as(CONTACTS).bind(&project).bind(&needle).bind(limit).fetch_all(&ctx.pool).await?;
    let total = sqlx::query_scalar::<_, i64>(USER_COUNT).bind(&needle).fetch_one(&ctx.pool).await?
        + sqlx::query_scalar::<_, i64>(CONTACT_COUNT).bind(&needle).fetch_one(&ctx.pool).await?;
    let mut found = Vec::new();
    for user in users {
        let full = py_strip(user.full_name.as_deref().unwrap_or_default());
        let name = if full.is_empty() { user.email.clone() } else { full.to_owned() };
        found.push(Candidate {
            id: user.id,
            source: "user",
            name,
            email: user.email,
            phone: String::new(),
            company_name: String::new(),
            on_roster: user.on_roster,
            has_project_access: user.has_access,
        });
    }
    for contact in contacts {
        let name = person(contact.first_name.as_deref(), contact.last_name.as_deref(), contact.company_name.as_deref());
        let email = contact.primary_email.unwrap_or_default();
        found.push(Candidate {
            id: contact.id,
            source: "contact",
            name: if name.is_empty() { email.clone() } else { name },
            email,
            phone: contact.primary_phone.unwrap_or_default(),
            company_name: contact.company_name.unwrap_or_default(),
            on_roster: contact.on_roster,
            has_project_access: false,
        });
    }
    let mut sorted = Vec::with_capacity(found.len());
    for one in found {
        sorted.push(((one.on_roster, fold(&one.name)?), one));
    }
    sorted.sort_by(|a, b| a.0.cmp(&b.0));
    let items: Vec<Candidate> = sorted.into_iter().take(limit as usize).map(|(_, one)| one).collect();
    Reply::json(&serde_json::json!({ "items": items, "total": total, "offset": 0, "limit": limit }))
}
