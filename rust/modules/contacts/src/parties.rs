//! The contacts a picker offers, and the suggested links that wait for a person.

use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, ask, projects,
    stored::{Fraction, Id, failed, plain},
    text::py_strip,
};
use serde::Serialize;
use sqlx::{FromRow, Postgres, QueryBuilder};

use crate::{Asked, owner};

pub(crate) fn declare(module: Module, read: Access) -> Module {
    module
        .get("pickable", "/api/v1/contacts/pickable/", read, State::On, pickable)
        .reading(|ctx| Picker::read(ctx).map(drop))
        .get("reviews", "/api/v1/contacts/parties/review/", read, State::On, reviews)
        .reading(|ctx| ask::one_of(ctx, "status", &STATES).map(drop))
}

struct Picker<'a> {
    word: Option<&'a str>,
    project: Option<&'a str>,
    limit: i64,
}

impl<'a> Picker<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            word: ask::text(ctx, "q", 0, 200)?.map(py_strip).filter(|word| !word.is_empty()),
            project: ask::id(ctx, "project_id")?,
            limit: PageQuery::read(ctx.query("limit"), None, 200, 500)?.limit,
        })
    }
}

#[derive(Serialize, FromRow)]
struct Pick {
    id: Id,
    contact_type: String,
    first_name: Option<String>,
    last_name: Option<String>,
    company_name: Option<String>,
    primary_email: Option<String>,
}

#[derive(Serialize)]
struct Picks {
    team: Vec<Pick>,
    company: Vec<Pick>,
}

const PICKS: &str = "SELECT c.id, c.contact_type, c.first_name, c.last_name, c.company_name, c.primary_email \
     FROM oe_contacts_contact c";
const TEAM: &str = "SELECT DISTINCT contact_id FROM oe_teams_roster_member \
     WHERE project_id = $1 AND is_active AND contact_id IS NOT NULL";

/// Contacts on the roster of a project the caller may open; people who left it count too.
fn on_a_roster(sql: &mut QueryBuilder<Postgres>, owner: &str) {
    sql.push(
        " OR c.id IN (SELECT r.contact_id FROM oe_teams_roster_member r JOIN oe_projects_project j \
         ON j.id = r.project_id WHERE r.contact_id IS NOT NULL AND j.status <> 'archived' AND (j.owner_id = ",
    );
    sql.push_bind(owner.to_owned());
    sql.push(
        " OR EXISTS (SELECT 1 FROM oe_teams_membership m JOIN oe_teams_team x ON x.id = m.team_id \
         WHERE x.project_id = j.id AND m.user_id = ",
    );
    sql.push_bind(owner.to_owned());
    sql.push(
        ") OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
         IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = ",
    );
    sql.push_bind(owner.to_owned()).push(")))");
}

async fn pickable(ctx: Ctx, user: Principal) -> Outcome {
    let picker = Picker::read(&ctx)?;
    let mut on_team: Vec<String> = Vec::new();
    if let Some(project) = picker.project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
        on_team = sqlx::query_scalar(TEAM).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    }
    let asked = Asked { active: true, search: picker.word.map(|word| format!("%{word}%")), ..Asked::default() };
    let start = || {
        let mut sql = QueryBuilder::<Postgres>::new(PICKS);
        asked.narrow(&mut sql, None);
        sql
    };
    let finish = |sql: &mut QueryBuilder<Postgres>| {
        sql.push(" ORDER BY lower(coalesce(c.last_name, c.company_name, '')), c.id LIMIT ").push_bind(picker.limit);
    };
    let mut rest = start();
    if let Some(owner) = owner(&user) {
        rest.push(" AND (c.tenant_id = ").push_bind(owner.to_owned());
        rest.push(" OR c.created_by = ").push_bind(owner.to_owned());
        on_a_roster(&mut rest, owner);
        rest.push(")");
    }
    let mut team = Vec::new();
    if !on_team.is_empty() {
        rest.push(" AND c.id <> ALL(").push_bind(on_team.clone()).push(")");
        let mut sql = start();
        sql.push(" AND c.id = ANY(").push_bind(on_team).push(")");
        finish(&mut sql);
        team = sql.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    }
    finish(&mut rest);
    let company = rest.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Picks { team, company })
}

const STATES: [&str; 3] = ["pending", "confirmed", "rejected"];

#[derive(Serialize, FromRow)]
struct Review {
    id: Id,
    entity_type: String,
    entity_id: Id,
    entity_name: String,
    entity_email: String,
    contact_id: Id,
    contact_name: String,
    contact_email: String,
    method: String,
    confidence: Fraction,
    reason: String,
    status: String,
}

#[derive(Serialize)]
struct Reviews {
    items: Vec<Review>,
    total: usize,
}

/// The names are looked up per row, so that the order of equal rows stays the one Python's query gives.
const REVIEWS: &str = "SELECT r.id, r.entity_type, r.entity_id, \
     coalesce(CASE r.entity_type \
         WHEN 'tender_invitation' THEN (SELECT company_name FROM oe_tendering_bid_invitation WHERE id = r.entity_id) \
         WHEN 'tender_bid' THEN (SELECT company_name FROM oe_tendering_bid WHERE id = r.entity_id) \
         WHEN 'portal_user' THEN (SELECT full_name FROM oe_portal_user WHERE id = r.entity_id) END, '') \
     AS entity_name, \
     coalesce(CASE r.entity_type \
         WHEN 'tender_invitation' THEN (SELECT email FROM oe_tendering_bid_invitation WHERE id = r.entity_id) \
         WHEN 'tender_bid' THEN (SELECT contact_email FROM oe_tendering_bid WHERE id = r.entity_id) \
         WHEN 'portal_user' THEN (SELECT email FROM oe_portal_user WHERE id = r.entity_id) END, '') AS entity_email, \
     r.contact_id, \
     coalesce((SELECT coalesce(nullif(concat_ws(' ', nullif(c.first_name, ''), nullif(c.last_name, '')), ''), \
                               nullif(c.company_name, ''), c.primary_email) \
                 FROM oe_contacts_contact c WHERE c.id = r.contact_id), '') AS contact_name, \
     coalesce((SELECT c.primary_email FROM oe_contacts_contact c WHERE c.id = r.contact_id), '') AS contact_email, \
     r.method, r.confidence, r.reason, r.status FROM oe_contacts_party_review r WHERE r.status = ";

async fn reviews(ctx: Ctx, user: Principal) -> Outcome {
    let status = ask::one_of(&ctx, "status", &STATES)?.unwrap_or("pending");
    let mut sql = QueryBuilder::<Postgres>::new(REVIEWS);
    sql.push_bind(status);
    if let Some(owner) = owner(&user) {
        sql.push(" AND r.owner_id = ").push_bind(owner);
    }
    sql.push(" ORDER BY r.confidence DESC, r.created_at LIMIT 200");
    let items: Vec<Review> = sql.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    if items.iter().any(|item| !plain(item.confidence.0)) {
        return Err(Stop::Forward("a number that Python writes with an exponent"));
    }
    let total = items.len();
    Reply::json(&Reviews { items, total })
}
