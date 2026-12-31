//! Roles, bodies and the mandate matrix of a project.

use std::collections::{BTreeSet, HashMap};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::{FromRow, PgConnection};
use time::{Date, OffsetDateTime};

use crate::{
    framework::{Context, Framework, context},
    mandates::{self, Body, Holder, Member, Party, Row},
    page,
};

/// `?today=`, or the day in UTC.
pub(crate) fn today(ctx: &Ctx) -> Result<Date, Stop> {
    Ok(ask::day(ctx, "today")?.unwrap_or_else(|| OffsetDateTime::now_utc().date()))
}

pub(crate) fn date(day: Option<Date>) -> Option<String> {
    day.map(|day| day.to_string())
}

#[derive(FromRow)]
struct Contact {
    id: Id,
    first_name: Option<String>,
    last_name: Option<String>,
    company_name: Option<String>,
    primary_email: Option<String>,
}

fn filled(text: Option<String>) -> Option<String> {
    text.filter(|text| !text.is_empty())
}

/// The names of contacts as `contact_display_name` writes them, which may be empty.
pub(crate) async fn contacts(ctx: &Ctx, ids: BTreeSet<String>) -> Result<HashMap<String, String>, Stop> {
    if ids.is_empty() {
        return Ok(HashMap::new());
    }
    let ids: Vec<String> = ids.into_iter().collect();
    let sql = "SELECT id, first_name, last_name, company_name, primary_email FROM oe_contacts_contact \
               WHERE id = ANY($1)";
    let rows: Vec<Contact> = sqlx::query_as(sql).bind(ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    let name = |row: Contact| {
        let person: Vec<String> = [row.first_name, row.last_name].into_iter().filter_map(filled).collect();
        let person = filled(Some(person.join(" ")));
        person.or_else(|| filled(row.company_name)).or_else(|| filled(row.primary_email)).unwrap_or_default()
    };
    Ok(rows.into_iter().map(|row| (row.id.0.clone(), name(row))).collect())
}

#[derive(FromRow)]
pub(crate) struct RoleRow {
    pub(crate) id: Id,
    pub(crate) role_code: String,
    pub(crate) custom_label: String,
    pub(crate) roster_member_id: Option<Id>,
    pub(crate) holder_contact_id: Option<Id>,
    pub(crate) deputy_roster_member_id: Option<Id>,
    pub(crate) valid_from: Option<Date>,
    pub(crate) valid_to: Option<Date>,
    pub(crate) conflict_rationale: String,
    pub(crate) user_id: Option<Id>,
    pub(crate) member_contact: Option<Id>,
    pub(crate) member_name: Option<String>,
}

const ROLES: &str = "\
    SELECT r.id, r.role_code, r.custom_label, r.roster_member_id, r.holder_contact_id, r.deputy_roster_member_id, \
           r.valid_from, r.valid_to, r.conflict_rationale, m.user_id, m.contact_id AS member_contact, \
           m.display_name AS member_name \
      FROM oe_stakeholders_role r LEFT JOIN oe_teams_roster_member m ON m.id = r.roster_member_id \
     WHERE r.project_id = $1 ORDER BY r.role_code, r.created_at";

async fn roles(ctx: &Ctx) -> Result<Vec<RoleRow>, Stop> {
    roles_in(&mut *ctx.pool.acquire().await?, ctx.project()?).await
}

pub(crate) async fn roles_in(db: &mut PgConnection, project: &str) -> Result<Vec<RoleRow>, Stop> {
    sqlx::query_as(ROLES).bind(project).fetch_all(db).await.map_err(failed)
}

fn holders(rows: &[RoleRow]) -> Vec<Holder> {
    let id = |id: &Option<Id>| id.as_ref().map(|id| id.0.clone());
    rows.iter()
        .map(|row| Holder {
            role_code: row.role_code.clone(),
            user_id: id(&row.user_id),
            contact_id: id(&row.holder_contact_id).or_else(|| id(&row.member_contact)),
            roster_member_id: id(&row.roster_member_id),
            from: row.valid_from,
            to: row.valid_to,
            rationale: row.conflict_rationale.clone(),
        })
        .collect()
}

#[derive(FromRow)]
struct BodyRow {
    id: Id,
    code: String,
    body_type: String,
    name: String,
    chair_role_code: Option<String>,
    quorum_kind: String,
    quorum_min: Option<i32>,
    decision_level: i32,
    meeting_series_ref: String,
    terms_container_id: Option<Id>,
}

#[derive(FromRow)]
struct MemberRow {
    id: Id,
    body_id: Id,
    role_code: Option<String>,
    user_id: Option<Id>,
    contact_id: Option<Id>,
    voting: bool,
    valid_from: Option<Date>,
    valid_to: Option<Date>,
}

const BODIES: &str = "SELECT id, code, body_type, name, chair_role_code, quorum_kind, quorum_min, decision_level, \
     meeting_series_ref, terms_container_id FROM oe_stakeholders_body WHERE project_id = $1 \
     ORDER BY decision_level, code";
const MEMBERS: &str = "SELECT id, body_id, role_code, user_id, contact_id, voting, valid_from, valid_to \
     FROM oe_stakeholders_body_member WHERE project_id = $1 ORDER BY created_at";

async fn body_rows(ctx: &Ctx) -> Result<(Vec<BodyRow>, Vec<MemberRow>), Stop> {
    body_rows_in(&mut *ctx.pool.acquire().await?, ctx.project()?).await
}

async fn body_rows_in(db: &mut PgConnection, project: &str) -> Result<(Vec<BodyRow>, Vec<MemberRow>), Stop> {
    let bodies = sqlx::query_as(BODIES).bind(project).fetch_all(&mut *db).await.map_err(failed)?;
    let members = sqlx::query_as(MEMBERS).bind(project).fetch_all(&mut *db).await.map_err(failed)?;
    Ok((bodies, members))
}

fn body(row: &BodyRow, members: &[MemberRow]) -> Body {
    let seat = |m: &MemberRow| Member {
        role_code: m.role_code.clone(),
        user_id: m.user_id.as_ref().map(|id| id.0.clone()),
        contact_id: m.contact_id.as_ref().map(|id| id.0.clone()),
        voting: m.voting,
        from: m.valid_from,
        to: m.valid_to,
    };
    Body {
        code: row.code.clone(),
        quorum_kind: row.quorum_kind.clone(),
        quorum_min: row.quorum_min,
        members: members.iter().filter(|m| m.body_id.0 == row.id.0).map(seat).collect(),
    }
}

#[derive(FromRow)]
struct MandateRow {
    id: Id,
    decision_type: String,
    scope: String,
    holder_kind: String,
    holder_code: String,
    letter: String,
    scope_note: String,
    limit_ref: Option<Stored<Option<Record>>>,
}

/// Equal letters of one decision come in the order the database finds them, for both sides.
const MANDATES: &str = "SELECT id, decision_type, scope, holder_kind, holder_code, letter, scope_note, \
     limit_ref::text AS limit_ref FROM oe_stakeholders_mandate WHERE project_id = $1 \
     ORDER BY decision_type, scope, letter";

async fn mandate_rows(ctx: &Ctx) -> Result<Vec<MandateRow>, Stop> {
    mandate_rows_in(&mut *ctx.pool.acquire().await?, ctx.project()?).await
}

async fn mandate_rows_in(db: &mut PgConnection, project: &str) -> Result<Vec<MandateRow>, Stop> {
    sqlx::query_as(MANDATES).bind(project).fetch_all(db).await.map_err(failed)
}

fn parsed(rows: &[MandateRow]) -> Vec<Row> {
    rows.iter()
        .map(|row| Row {
            decision_type: row.decision_type.clone(),
            scope: row.scope.clone(),
            holder_kind: row.holder_kind.clone(),
            holder_code: row.holder_code.clone(),
            letter: row.letter.clone(),
        })
        .collect()
}

/// Everything the mandate rules look at.
pub(crate) struct Organisation {
    pub holders: Vec<Holder>,
    pub bodies: Vec<Body>,
    pub rows: Vec<Row>,
}

pub(crate) async fn organisation(ctx: &Ctx) -> Result<Organisation, Stop> {
    organisation_in(&mut *ctx.pool.acquire().await?, ctx.project()?).await
}

/// The same as an open change sees it.
pub(crate) async fn organisation_in(db: &mut PgConnection, project: &str) -> Result<Organisation, Stop> {
    let holders = holders(&roles_in(db, project).await?);
    let (bodies, members) = body_rows_in(db, project).await?;
    let bodies = bodies.iter().map(|row| body(row, &members)).collect();
    Ok(Organisation { holders, bodies, rows: parsed(&mandate_rows_in(db, project).await?) })
}

#[derive(Serialize)]
struct Defined<'a> {
    code: &'a str,
    name_key: &'a str,
    holder_kind: &'a str,
    multi: bool,
    required: bool,
}

#[derive(Serialize)]
struct HolderOut {
    id: Id,
    role_code: String,
    custom_label: String,
    roster_member_id: Option<Id>,
    holder_contact_id: Option<Id>,
    deputy_roster_member_id: Option<Id>,
    holder_name: Option<String>,
    user_id: Option<String>,
    valid_from: Option<String>,
    valid_to: Option<String>,
    valid_today: bool,
    conflict_rationale: String,
}

#[derive(Serialize)]
pub(crate) struct RolesOut<'a> {
    roles: Vec<Defined<'a>>,
    holders: Vec<HolderOut>,
    vacant: Vec<&'a str>,
    vacant_required: Vec<&'a str>,
}

pub(crate) async fn list_roles(ctx: Ctx, _: Principal) -> Outcome {
    let day = today(&ctx)?;
    let Context { framework, .. } = context(&ctx).await?;
    let rows = roles(&ctx).await?;
    Reply::json(&roles_out(&ctx, &framework, rows, day).await?)
}

pub(crate) async fn roles_out<'a>(
    ctx: &Ctx,
    framework: &'a Framework,
    rows: Vec<RoleRow>,
    day: Date,
) -> Result<RolesOut<'a>, Stop> {
    let held = holders(&rows);
    let wanted = rows.iter().filter_map(|row| row.holder_contact_id.as_ref()).map(|id| id.0.clone()).collect();
    let names = contacts(ctx, wanted).await?;
    let out = rows
        .into_iter()
        .zip(&held)
        .map(|(row, holder)| HolderOut {
            holder_name: filled(row.member_name)
                .or_else(|| row.holder_contact_id.as_ref().and_then(|id| names.get(&id.0).cloned())),
            id: row.id,
            role_code: row.role_code,
            custom_label: row.custom_label,
            roster_member_id: row.roster_member_id,
            holder_contact_id: row.holder_contact_id,
            deputy_roster_member_id: row.deputy_roster_member_id,
            user_id: holder.user_id.clone(),
            valid_from: date(row.valid_from),
            valid_to: date(row.valid_to),
            valid_today: holder.holds(day),
            conflict_rationale: row.conflict_rationale,
        })
        .collect();
    let defined = framework.roles.iter().map(|role| Defined {
        code: &role.code,
        name_key: &role.name_key,
        holder_kind: &role.holder_kind,
        multi: role.multi,
        required: role.required,
    });
    Ok(RolesOut {
        roles: defined.collect(),
        holders: out,
        vacant: mandates::vacant(framework, &held, day, false),
        vacant_required: mandates::vacant(framework, &held, day, true),
    })
}

#[derive(Serialize)]
struct MemberOut {
    id: Id,
    role_code: Option<String>,
    user_id: Option<Id>,
    contact_id: Option<Id>,
    voting: bool,
    valid_from: Option<String>,
    valid_to: Option<String>,
    valid_today: bool,
}

#[derive(Serialize)]
pub(crate) struct BodyOut {
    pub(crate) id: Id,
    code: String,
    body_type: String,
    name: String,
    chair_role_code: Option<String>,
    quorum_kind: String,
    quorum_min: Option<i32>,
    decision_level: i32,
    meeting_series_ref: String,
    terms_container_id: Option<Id>,
    members: Vec<MemberOut>,
    quorum_needed: i64,
    quorum_present: i64,
    inquorate: bool,
}

/// The one list that does not ask for a framework.
pub(crate) async fn list_bodies(ctx: Ctx, _: Principal) -> Outcome {
    let day = today(&ctx)?;
    page(&bodies_out(&mut *ctx.pool.acquire().await?, ctx.project()?, day).await?)
}

pub(crate) async fn bodies_out(db: &mut PgConnection, project: &str, day: Date) -> Result<Vec<BodyOut>, Stop> {
    let (rows, members) = body_rows_in(db, project).await?;
    let held = holders(&roles_in(db, project).await?);
    let read: Vec<Body> = rows.iter().map(|row| body(row, &members)).collect();
    let mut seats: HashMap<String, Vec<MemberOut>> = HashMap::new();
    for m in members {
        let there = Member { from: m.valid_from, to: m.valid_to, ..Member::default() };
        seats.entry(m.body_id.0).or_default().push(MemberOut {
            id: m.id,
            role_code: m.role_code,
            user_id: m.user_id,
            contact_id: m.contact_id,
            voting: m.voting,
            valid_from: date(m.valid_from),
            valid_to: date(m.valid_to),
            valid_today: there.sits(day),
        });
    }
    let out = rows
        .into_iter()
        .zip(read)
        .map(|(row, body)| {
            let (needed, present) = (body.needed(day), body.present(&held, day));
            BodyOut {
                members: seats.remove(&row.id.0).unwrap_or_default(),
                id: row.id,
                code: row.code,
                body_type: row.body_type,
                name: row.name,
                chair_role_code: row.chair_role_code,
                quorum_kind: row.quorum_kind,
                quorum_min: row.quorum_min,
                decision_level: row.decision_level,
                meeting_series_ref: row.meeting_series_ref,
                terms_container_id: row.terms_container_id,
                quorum_needed: needed,
                quorum_present: present,
                inquorate: present < needed,
            }
        })
        .collect::<Vec<_>>();
    Ok(out)
}

#[derive(Serialize)]
pub(crate) struct MandateOut {
    id: Id,
    pub(crate) decision_type: String,
    scope: String,
    holder_kind: String,
    holder_code: String,
    letter: String,
    scope_note: String,
    pub(crate) limit_ref: Option<Record>,
}

#[derive(Serialize)]
pub(crate) struct Matrix<'a> {
    decision_types: Option<&'a Value>,
    roles: BTreeSet<String>,
    bodies: Vec<String>,
    pub(crate) rows: Vec<MandateOut>,
    missing: Vec<&'a str>,
    conflicts: Vec<mandates::Conflict>,
}

pub(crate) async fn list_mandates(ctx: Ctx, _: Principal) -> Outcome {
    let day = today(&ctx)?;
    let found = context(&ctx).await?;
    Reply::json(&matrix(&mut *ctx.pool.acquire().await?, ctx.project()?, &found, day).await?)
}

pub(crate) async fn matrix<'a>(
    db: &mut PgConnection,
    project: &str,
    found: &'a Context,
    day: Date,
) -> Result<Matrix<'a>, Stop> {
    let Context { framework, body: whole, .. } = found;
    let rows = mandate_rows_in(db, project).await?;
    let held = holders(&roles_in(db, project).await?);
    let (body_rows, members) = body_rows_in(db, project).await?;
    let bodies: Vec<Body> = body_rows.iter().map(|row| body(row, &members)).collect();
    let read = parsed(&rows);
    let named = framework.roles.iter().map(|role| role.code.as_str());
    Ok(Matrix {
        decision_types: whole.get("decision_types"),
        roles: named.map(str::to_owned).chain(held.iter().map(|holder| holder.role_code.clone())).collect(),
        bodies: bodies.iter().map(|body| body.code.clone()).collect(),
        missing: mandates::missing(framework, &read),
        conflicts: mandates::conflicts(framework, &read, &held, &bodies, day),
        rows: rows
            .into_iter()
            .map(|row| MandateOut {
                id: row.id,
                decision_type: row.decision_type,
                scope: row.scope,
                holder_kind: row.holder_kind,
                holder_code: row.holder_code,
                letter: row.letter,
                scope_note: row.scope_note,
                limit_ref: row.limit_ref.and_then(|limit| limit.0),
            })
            .collect(),
    })
}

pub(crate) async fn list_conflicts(ctx: Ctx, _: Principal) -> Outcome {
    let day = today(&ctx)?;
    let Context { framework, .. } = context(&ctx).await?;
    let all = organisation(&ctx).await?;
    page(&mandates::conflicts(&framework, &all.rows, &all.holders, &all.bodies, day))
}

/// `_party_names`: the name on the roster, of the contact, or of the account.
async fn names(ctx: &Ctx, parties: &[Party], roster: &HashMap<String, String>) -> Result<Vec<Option<String>>, Stop> {
    let known = contacts(ctx, parties.iter().filter_map(|p| p.contact_id.clone()).collect()).await?;
    let users: BTreeSet<&str> = parties.iter().filter_map(Party::user).collect();
    let mut accounts: HashMap<String, String> = HashMap::new();
    if !users.is_empty() {
        let users: Vec<&str> = users.into_iter().collect();
        let sql = "SELECT u.id, COALESCE(NULLIF(m.display_name, ''), NULLIF(u.full_name, '')) \
                   FROM oe_users_user u LEFT JOIN oe_teams_roster_member m ON m.user_id = u.id AND m.project_id = $2 \
                   WHERE u.id = ANY($1)";
        let rows: Vec<(String, Option<String>)> =
            sqlx::query_as(sql).bind(users).bind(ctx.project()?).fetch_all(&ctx.pool).await?;
        accounts.extend(rows.into_iter().filter_map(|(id, name)| Some((id, name?))));
    }
    let name = |party: &Party| {
        let on_roster = party.roster_member_id.as_ref().and_then(|id| roster.get(id).cloned());
        let contact = || party.contact_id.as_ref().and_then(|id| known.get(id).cloned());
        let account = || accounts.get(party.user()?).cloned();
        filled(on_roster).or_else(|| filled(contact())).or_else(account)
    };
    Ok(parties.iter().map(name).collect())
}

/// An amount both sides read and write alike.
fn amount(ctx: &Ctx) -> Result<Option<&str>, Stop> {
    let Some(value) = ctx.query("amount").filter(|value| !value.is_empty()) else { return Ok(None) };
    let (whole, part) = value.split_once('.').unwrap_or((value, "0"));
    let digits = |text: &str| !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit());
    let plain = digits(whole) && digits(part) && whole.len() <= 14 && part.len() <= 4;
    if plain { Ok(Some(value)) } else { Err(Stop::Forward("an amount Python may refuse")) }
}

/// No module evaluates an authority yet (`stakeholders/authority.py`), so an amount only raises a flag.
pub(crate) async fn who_decides(ctx: Ctx, _: Principal) -> Outcome {
    let day = today(&ctx)?;
    let kind = ask::required(ctx.query("decision_type"))?;
    let scope = ctx.query("scope").unwrap_or_default();
    ask::text(&ctx, "currency", 0, 3)?;
    let valued = amount(&ctx)?.is_some();
    let Context { framework, .. } = context(&ctx).await?;
    let decision = framework.decision(kind).ok_or(Stop::Forward("a decision the framework does not know"))?;
    let rows = roles(&ctx).await?;
    let held = holders(&rows);
    let (body_rows, members) = body_rows(&ctx).await?;
    let bodies: Vec<Body> = body_rows.iter().map(|row| body(row, &members)).collect();
    let mandates = parsed(&mandate_rows(&ctx).await?);
    let mut found = mandates::who_decides(&mandates, kind, scope, &held, &bodies, day);
    let roster = rows.into_iter().filter_map(|row| Some((row.roster_member_id?.0, row.member_name?))).collect();
    let names = names(&ctx, &found.parties, &roster).await?;
    if valued && decision.commitment_type.as_deref().is_some_and(|kind| !kind.is_empty()) {
        found.flags.push("authority_not_evaluated");
    }
    let parties: Vec<Value> = found
        .parties
        .iter()
        .zip(names)
        .map(|(party, name)| {
            json!({
                "user_id": party.user_id,
                "contact_id": party.contact_id,
                "roster_member_id": party.roster_member_id,
                "role_code": party.role,
                "voting": party.voting,
                "name": name,
            })
        })
        .collect();
    Reply::json(&json!({
        "decision_type": kind,
        "scope": scope,
        "holder_kind": found.holder_kind,
        "holder_code": found.holder_code,
        "user_ids": found.voting(),
        "parties": parties,
        "quorum_needed": found.needed,
        "quorum_present": found.present,
        "flags": found.flags,
        "approval_target_kind": decision.approval_target_kind,
        "commitment_type": decision.commitment_type,
        "authority": null,
    }))
}
