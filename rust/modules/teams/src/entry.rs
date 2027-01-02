//! Putting people on the roster of a project, together with the access some of them get.

use std::collections::HashSet;

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop,
    Written,
    body::{day, flag, id, list, whole},
    json::dumps,
    new_id,
    text::py_strip,
};
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::{
    roster::{LINES, Line, ROLES, TRADES, member, person},
    unmasked,
    write::{self, clean, join, may_change, refuse},
};

pub fn routes(module: Module) -> Module {
    let of_project = Access::Project { permission: None, rule: Rule::Shared };
    let path = "/api/v1/teams/project/{project_id}/roster";
    let slash = "/api/v1/teams/project/{project_id}/roster/";
    module.write_body("add_roster_members", Method::POST, path, of_project, State::On, add).write_body(
        "add_roster_members_slash",
        Method::POST,
        slash,
        of_project,
        State::On,
        add,
    )
}

struct Entrant {
    team: Option<String>,
    user: Option<String>,
    contact: Option<String>,
    resource: Option<String>,
    name: String,
    firm: String,
    trade: String,
    role: String,
    email: String,
    phone: String,
    starts: Option<String>,
    ends: Option<String>,
    share: Option<i32>,
    tickets: Value,
    notes: String,
    /// The role in the team, for somebody who gets access to the project as well.
    access: Option<String>,
}

/// One of the terms, or nothing.
pub(crate) fn term(terms: &'static [(&'static str, &'static str)]) -> impl Fn(&Value) -> Option<String> {
    move |value| clean(0, 64)(value).filter(|text| text.is_empty() || terms.iter().any(|(key, _)| key == text))
}

pub(crate) fn date(value: &Value) -> Option<String> {
    day(value)?;
    value.as_str().map(str::to_owned)
}

/// A ticket as Python stores it, with all four fields.
pub(crate) fn ticket(value: &Value) -> Option<Value> {
    let fields = Fields::of(value)?;
    let text = |name, most| fields.get(name, clean(0, most)).ok()?.or(String::new()).ok();
    Some(json!({
        "kind": fields.get("kind", clean(1, 120)).ok()?.required().ok()?,
        "number": text("number", 120)?,
        "issued_by": text("issued_by", 255)?,
        "valid_until": fields.get("valid_until", date).ok()?.optional(),
    }))
}

fn entrant(fields: Fields) -> Result<Entrant, Stop> {
    let text = |name, most| fields.get(name, clean(0, most))?.or(String::new());
    let (starts, ends) = (fields.get("starts_on", day)?.optional(), fields.get("ends_on", day)?.optional());
    if let (Some(starts), Some(ends)) = (starts, ends)
        && !(0..=25 * 366).contains(&(ends - starts).whole_days())
    {
        return Err(Stop::Forward("a stay Python refuses"));
    }
    let share = |value: &Value| whole(0, 100)(value).and_then(|share| i32::try_from(share).ok());
    let grant = fields.get("grant_project_access", flag)?.or(false)?;
    let access = fields.get("access_role", clean(0, 50))?.or("member".to_owned())?;
    let read = Entrant {
        team: fields.get("team_id", id)?.optional(),
        user: fields.get("user_id", id)?.optional(),
        contact: fields.get("contact_id", id)?.optional(),
        resource: fields.get("resource_id", id)?.optional(),
        name: text("display_name", 255)?,
        firm: text("company_name", 255)?,
        trade: fields.get("trade", term(&TRADES))?.or(String::new())?,
        role: fields.get("site_role", term(&ROLES))?.or(String::new())?,
        email: text("email", 255)?,
        phone: text("phone", 50)?,
        starts: fields.get("starts_on", date)?.optional(),
        ends: fields.get("ends_on", date)?.optional(),
        share: fields.get("allocation_percent", share)?.optional(),
        tickets: Value::Array(fields.get("certifications", list(0, 40, ticket))?.or(Vec::new())?),
        notes: text("notes", 2000)?,
        access: grant.then_some(access),
    };
    if read.user.is_some() && read.contact.is_some()
        || read.user.is_none() && read.contact.is_none() && read.name.is_empty()
    {
        return Err(Stop::Forward("a line that names two people or none"));
    }
    Ok(read)
}

struct Entrants(Vec<Entrant>);

impl Input for Entrants {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let lines = fields.get("members", list(1, 100, |line| Fields::of(line).map(entrant)))?.required()?;
        Ok(Self(lines.into_iter().collect::<Result<_, _>>()?))
    }
}

/// The first characters that fit the column.
fn cut(text: &str, most: usize) -> String {
    text.chars().take(most).collect()
}

/// `_build_member`: what the line leaves empty comes from the user or the contact it names.
async fn filled(db: &mut PgConnection, line: &mut Entrant) -> Result<(), Stop> {
    let or = |text: &mut String, other: Option<String>| {
        if text.is_empty() {
            *text = other.unwrap_or_default();
        }
    };
    if let Some(user) = &line.user {
        let row: Option<(Option<String>, String)> =
            sqlx::query_as("SELECT full_name, email FROM oe_users_user WHERE id = $1")
                .bind(user)
                .fetch_optional(db)
                .await?;
        let (name, email) = row.ok_or_else(|| refuse(StatusCode::NOT_FOUND, "User not found"))?;
        let name = name.map(|name| py_strip(&name).to_owned()).filter(|name| !name.is_empty());
        or(&mut line.name, name.or_else(|| Some(email.clone())));
        or(&mut line.email, Some(email));
    } else if let Some(contact) = &line.contact {
        type Contact = (Option<String>, Option<String>, Option<String>, Option<String>, Option<String>);
        let row: Option<Contact> = sqlx::query_as(
            "SELECT first_name, last_name, company_name, primary_email, primary_phone \
             FROM oe_contacts_contact WHERE id = $1",
        )
        .bind(contact)
        .fetch_optional(db)
        .await?;
        let (first, last, firm, email, phone) =
            row.ok_or_else(|| refuse(StatusCode::NOT_FOUND, "Contact not found"))?;
        or(&mut line.name, Some(person(first.as_deref(), last.as_deref(), firm.as_deref())));
        or(&mut line.firm, firm);
        or(&mut line.email, email);
        or(&mut line.phone, phone);
    }
    if line.name.is_empty() { Err(Stop::Forward("nobody has a name for this line")) } else { Ok(()) }
}

async fn insert(db: &mut PgConnection, project: &str, line: &Entrant) -> Result<String, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_teams_roster_member (id, created_at, updated_at, project_id, team_id, user_id, contact_id, \
         display_name, company_name, trade, site_role, email, phone, starts_on, ends_on, allocation_percent, \
         certifications, resource_id, notes, is_active, metadata) SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, \
         $10, $11, $12::text::date, $13::text::date, $14, $15::text::json, $16, $17, true, '{}'::json \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(&line.team)
    .bind(&line.user)
    .bind(&line.contact)
    .bind(cut(&line.name, 255))
    .bind(cut(&line.firm, 255))
    .bind(&line.trade)
    .bind(&line.role)
    .bind(cut(&line.email, 255))
    .bind(cut(&line.phone, 50))
    .bind(&line.starts)
    .bind(&line.ends)
    .bind(line.share)
    .bind(dumps(&line.tickets))
    .bind(&line.resource)
    .bind(&line.notes)
    .execute(db)
    .await?;
    Ok(id)
}

/// The team that access is given through: the default one, or else the first.
async fn way_in(db: &mut PgConnection, project: &str) -> Result<String, Stop> {
    let team: Option<String> = sqlx::query_scalar(
        "SELECT id::text FROM oe_teams_team WHERE project_id = $1 AND is_active \
         ORDER BY is_default DESC, sort_order, name LIMIT 1",
    )
    .bind(project)
    .fetch_optional(db)
    .await?;
    team.ok_or_else(|| refuse(StatusCode::CONFLICT, "This project has no default team to grant access through"))
}

async fn add(ctx: Ctx, user: Principal, sent: Entrants, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    unmasked()?;
    let linked: Vec<(Option<String>, Option<String>)> =
        sqlx::query_as("SELECT user_id::text, contact_id::text FROM oe_teams_roster_member WHERE project_id = $1")
            .bind(project)
            .fetch_all(change.db())
            .await?;
    let mut known: HashSet<String> = HashSet::new();
    for (user, contact) in linked {
        known.extend(user);
        known.extend(contact);
    }
    let teams: Vec<String> = sqlx::query_scalar("SELECT id::text FROM oe_teams_team WHERE project_id = $1")
        .bind(project)
        .fetch_all(change.db())
        .await?;
    let mut lines = Vec::new();
    for mut line in sent.0 {
        let link = line.user.as_ref().or(line.contact.as_ref()).cloned();
        if link.as_ref().is_some_and(|link| known.contains(link)) {
            continue;
        }
        if line.team.as_ref().is_some_and(|team| !teams.contains(team)) {
            return Err(refuse(StatusCode::NOT_FOUND, "Team not found"));
        }
        filled(change.db(), &mut line).await?;
        known.extend(link);
        lines.push(line);
    }
    let (mut history, mut events): (Vec<Activity>, Vec<Event>) = (Vec::new(), Vec::new());
    for line in &lines {
        let (Some(person), Some(role)) = (&line.user, &line.access) else { continue };
        let team = way_in(change.db(), project).await?;
        if !write::ROLES.contains(&role.as_str()) {
            return Err(Stop::Forward("a role Python does not know"));
        }
        may_change(change.db(), &user, project).await?;
        let (_, noted, told) = join(change.db(), &user, (&team, project), (person, role)).await?;
        history.push(noted);
        events.push(told);
    }
    let mut added = Vec::new();
    for line in &lines {
        let id = insert(change.db(), project, line).await?;
        let mut metadata = Map::new();
        metadata.insert("project_id".to_owned(), project.into());
        metadata.insert("site_role".to_owned(), line.role.as_str().into());
        metadata.insert("trade".to_owned(), line.trade.as_str().into());
        history.push(Activity {
            entity_type: "team_roster_member",
            entity_id: id.clone(),
            action: "roster_member_added",
            module: None,
            metadata,
        });
        added.push(id);
    }
    if added.is_empty() {
        let nobody = "everybody is on the roster already";
        return Ok(change.done(Reply::json(&added)?.created(), History::Silent(nobody), Events::Silent(nobody)));
    }
    let data = json!({"project_id": project, "member_ids": added, "actor_id": user.id});
    events.push(Event {
        name: "teams.roster.added",
        source_module: "oe_teams",
        object: format!("roster:{project}"),
        data,
    });
    let mut rows: Vec<Line> = sqlx::query_as(LINES).bind(project).bind(true).fetch_all(change.db()).await?;
    rows.retain(|row| added.contains(&row.id));
    rows.sort_by_key(|row| added.iter().position(|id| *id == row.id));
    let answer = rows.into_iter().map(|row| member(row, project)).collect::<Result<Vec<_>, Stop>>()?;
    Ok(change.done(Reply::json(&answer)?.created(), History::Rows(history), Events::Send(events)))
}
