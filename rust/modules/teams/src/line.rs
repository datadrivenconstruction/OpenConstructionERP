//! Changing one line of the roster, and taking somebody off it.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State,
    Stop, Update, Written,
    body::{day, flag, id, list, stripped, whole},
    json::dumps,
};
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::roster::{LINES, Line, ROLES, TRADES, member};

const ONE: &str = "/api/v1/teams/project/{project_id}/roster/{member_id}";
const ONE_SLASH: &str = "/api/v1/teams/project/{project_id}/roster/{member_id}/";

pub fn routes(module: Module) -> Module {
    let of_project = Access::Project { permission: None, rule: Rule::Shared };
    module
        .write_body("update_roster_member", Method::PATCH, ONE, of_project, State::On, change_line)
        .write_body("update_roster_member_slash", Method::PATCH, ONE_SLASH, of_project, State::On, change_line)
        .write("remove_roster_member", Method::DELETE, ONE, of_project, State::On, remove)
        .write("remove_roster_member_slash", Method::DELETE, ONE_SLASH, of_project, State::On, remove)
}

fn missing(text: &'static str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, text).into()
}

/// A text without the control characters the schemas refuse.
fn clean(least: usize, most: usize) -> impl Fn(&Value) -> Option<String> {
    move |value| {
        let plain = |text: &String| !text.chars().any(|c| c.is_ascii_control() && !matches!(c, '\t' | '\n' | '\r'));
        stripped(least, most)(value).filter(plain)
    }
}

/// One of the terms, or nothing.
fn term(terms: &'static [(&'static str, &'static str)]) -> impl Fn(&Value) -> Option<String> {
    move |value| clean(0, 64)(value).filter(|text| text.is_empty() || terms.iter().any(|(key, _)| key == text))
}

fn date(value: &Value) -> Option<String> {
    day(value)?;
    value.as_str().map(str::to_owned)
}

/// A ticket as Python stores it, with all four fields.
fn ticket(value: &Value) -> Option<Value> {
    let fields = Fields::of(value)?;
    let text = |name, most| fields.get(name, clean(0, most)).ok()?.or(String::new()).ok();
    Some(json!({
        "kind": fields.get("kind", clean(1, 120)).ok()?.required().ok()?,
        "number": text("number", 120)?,
        "issued_by": text("issued_by", 255)?,
        "valid_until": fields.get("valid_until", date).ok()?.optional(),
    }))
}

/// What was sent, by column. A field that was not sent is not written; an inner `None` empties it.
struct Patch {
    team: Option<Option<String>>,
    resource: Option<Option<String>>,
    starts: Option<Option<String>>,
    ends: Option<Option<String>>,
    share: Option<Option<i32>>,
    texts: Vec<(&'static str, String)>,
    tickets: Option<Value>,
    active: Option<bool>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fn given<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
            sent.map(|value| value.ok_or(Stop::Forward("a null where the column takes none"))).transpose()
        }
        let (starts, ends) = (fields.get("starts_on", day)?.optional(), fields.get("ends_on", day)?.optional());
        if let (Some(starts), Some(ends)) = (starts, ends)
            && !(0..=25 * 366).contains(&(ends - starts).whole_days())
        {
            return Err(Stop::Forward("a stay Python refuses"));
        }
        let mut texts = Vec::new();
        for (name, least, most) in [
            ("display_name", 1, 255),
            ("company_name", 0, 255),
            ("email", 0, 255),
            ("phone", 0, 50),
            ("notes", 0, 2000),
        ] {
            texts.extend(given(fields.get(name, clean(least, most))?.sent())?.map(|text| (name, text)));
        }
        texts.extend(given(fields.get("trade", term(&TRADES))?.sent())?.map(|text| ("trade", text)));
        texts.extend(given(fields.get("site_role", term(&ROLES))?.sent())?.map(|text| ("site_role", text)));
        let share = |value: &Value| whole(0, 100)(value).and_then(|share| i32::try_from(share).ok());
        Ok(Self {
            team: fields.get("team_id", id)?.sent(),
            resource: fields.get("resource_id", id)?.sent(),
            starts: fields.get("starts_on", date)?.sent(),
            ends: fields.get("ends_on", date)?.sent(),
            share: fields.get("allocation_percent", share)?.sent(),
            texts,
            tickets: given(fields.get("certifications", list(0, 40, ticket))?.sent())?.map(Value::Array),
            active: given(fields.get("is_active", flag)?.sent())?,
        })
    }
}

#[derive(FromRow)]
struct Stored {
    team_id: Option<String>,
    resource_id: Option<String>,
    starts_on: Option<String>,
    ends_on: Option<String>,
    allocation_percent: Option<i32>,
    display_name: String,
    company_name: String,
    email: String,
    phone: String,
    notes: String,
    trade: String,
    site_role: String,
    certifications: Option<String>,
    is_active: bool,
}

impl Stored {
    fn text(&self, column: &str) -> &String {
        match column {
            "display_name" => &self.display_name,
            "company_name" => &self.company_name,
            "email" => &self.email,
            "phone" => &self.phone,
            "notes" => &self.notes,
            "trade" => &self.trade,
            _ => &self.site_role,
        }
    }
}

async fn held(change: &mut Change, project: &str, line: &str) -> Result<Stored, Stop> {
    let stored: Option<Stored> = sqlx::query_as(
        "SELECT team_id::text, resource_id::text, starts_on::text, ends_on::text, allocation_percent, display_name, \
         company_name, email, phone, notes, trade, site_role, certifications::text, is_active \
         FROM oe_teams_roster_member WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(line)
    .bind(project)
    .fetch_optional(change.db())
    .await?;
    stored.ok_or_else(|| missing("Roster entry not found"))
}

fn audit(line: &str, action: &'static str, project: &str, name: &str, value: Value) -> History {
    let mut metadata = Map::new();
    metadata.insert("project_id".to_owned(), project.into());
    metadata.insert(name.to_owned(), value);
    let entity_id = line.to_owned();
    History::Rows(vec![Activity { entity_type: "team_roster_member", entity_id, action, module: None, metadata }])
}

const NO_EVENT: Events = Events::Silent("Python tells nobody of a changed line");

async fn change_line(ctx: Ctx, _: Principal, sent: Patch, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let line = ctx.id("member_id")?;
    let stored = held(&mut change, project, line).await?;
    if let Some(Some(team)) = &sent.team {
        let found: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_teams_team WHERE id = $1 AND project_id = $2)")
                .bind(team)
                .bind(project)
                .fetch_one(change.db())
                .await?;
        if !found {
            return Err(missing("Team not found"));
        }
    }
    let mut update = Update::new("oe_teams_roster_member");
    let mut fields: Vec<&str> = Vec::new();
    for (column, old, new) in
        [("team_id", &stored.team_id, sent.team), ("resource_id", &stored.resource_id, sent.resource)]
    {
        if let Some(new) = new {
            update.set(column, old, new);
            fields.push(column);
        }
    }
    for (column, old, new) in [("starts_on", &stored.starts_on, sent.starts), ("ends_on", &stored.ends_on, sent.ends)] {
        if let Some(new) = new {
            if *old != new {
                update.put(column, new, "::text::date");
            }
            fields.push(column);
        }
    }
    if let Some(share) = sent.share {
        update.set("allocation_percent", &stored.allocation_percent, share);
        fields.push("allocation_percent");
    }
    for (column, text) in sent.texts {
        update.set(column, stored.text(column), text);
        fields.push(column);
    }
    if let Some(tickets) = sent.tickets {
        let old = stored.certifications.as_deref().and_then(|text| serde_json::from_str::<Value>(text).ok());
        if old.as_ref() != Some(&tickets) {
            update.put("certifications", dumps(&tickets), "::text::json");
        }
        fields.push("certifications");
    }
    if let Some(active) = sent.active {
        update.set("is_active", &stored.is_active, active);
        fields.push("is_active");
    }
    update.run(line, change.db()).await?;
    let history = if fields.is_empty() {
        History::Silent("nothing was sent")
    } else {
        fields.sort_unstable();
        audit(line, "roster_member_updated", project, "fields", json!(fields))
    };
    let rows: Vec<Line> = sqlx::query_as(LINES).bind(project).bind(true).fetch_all(change.db()).await?;
    let row = rows.into_iter().find(|row| row.id == line).ok_or(Stop::Forward("the line is gone"))?;
    Ok(change.done(Reply::json(&member(row, project)?)?, history, NO_EVENT))
}

async fn remove(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let line = ctx.id("member_id")?;
    let stored = held(&mut change, project, line).await?;
    sqlx::query("DELETE FROM oe_teams_roster_member WHERE id = $1").bind(line).execute(change.db()).await?;
    let history = audit(line, "roster_member_removed", project, "display_name", stored.display_name.into());
    Ok(change.done(Reply::nothing(), history, NO_EVENT))
}
