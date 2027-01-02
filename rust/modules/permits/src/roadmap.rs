//! The roadmap of a project: pinned to a catalogue, and filled from the permit route of the project.

use std::collections::HashMap;

use oe_core::{
    Activity, Change, Ctx, Fields, History, Input, Principal, Reply, Stop, Update, Written,
    body::{flag, id, list, one_of, stripped, whole},
    catalogues::{self, Pin},
    new_id,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{
    KIND, Page,
    outlook::NAMED,
    register,
    register::Roadmap,
    requirement::{self, Requirement},
    requirements::{QUIET, edge, row, unframed},
    types::{self, Needs, Type, Types},
};

const REFUSED: Stop = Stop::Forward("a change of a roadmap Python refuses");

/// ISO 3166-1 alpha-2, or a subdivision of ISO 3166-2.
fn place(value: &Value) -> Option<String> {
    let text = stripped(2, 6)(value)?;
    let (country, part) = text.split_once('-').map_or((text.as_str(), None), |(country, part)| (country, Some(part)));
    let named = country.len() == 2 && country.bytes().all(|b| b.is_ascii_alphabetic());
    let parted =
        part.is_none_or(|part| (1..=3).contains(&part.len()) && part.bytes().all(|b| b.is_ascii_alphanumeric()));
    (named && parted).then(|| text.to_ascii_uppercase())
}

pub(crate) struct Settings {
    source: Option<String>,
    catalogue: Option<String>,
    version: Option<i64>,
    jurisdiction: Option<String>,
    links: Vec<(&'static str, Option<String>)>,
    review: Option<bool>,
    days: Vec<(&'static str, i32)>,
    areas: Vec<(&'static str, String)>,
}

impl Input for Settings {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "catalogue_source",
            "catalogue_id",
            "catalogue_version",
            "jurisdiction",
            "route_assessment_id",
            "delivery_model_id",
            "approval_route_id",
            "internal_review",
            "escalation_days",
            "buffer_days",
            "roadmap_area_code",
            "conditions_area_code",
        ])?;
        if fields.get("delivery_model_id", id)?.optional().is_some() {
            return Err(Stop::Forward("no module registers delivery models, so Python refuses one"));
        }
        let mut links = Vec::new();
        for name in ["route_assessment_id", "approval_route_id", "delivery_model_id"] {
            links.extend(fields.get(name, id)?.sent().map(|link| (name, link)));
        }
        let mut days = Vec::new();
        for name in ["escalation_days", "buffer_days"] {
            if let Some(count) = fields.get(name, whole(0, 365))?.sent() {
                days.push((name, i32::try_from(count.ok_or(REFUSED)?).map_err(|_| REFUSED)?));
            }
        }
        let mut areas = Vec::new();
        for name in ["roadmap_area_code", "conditions_area_code"] {
            areas.extend(fields.get(name, stripped(0, 64))?.sent().map(|code| (name, code.unwrap_or_default())));
        }
        let review = fields.get("internal_review", flag)?.sent();
        Ok(Self {
            source: fields.get("catalogue_source", one_of(&["shipped", "tenant"]))?.optional(),
            catalogue: fields.get("catalogue_id", stripped(0, 64))?.optional().filter(|id| !id.is_empty()),
            version: fields.get("catalogue_version", whole(1, i32::MAX.into()))?.optional(),
            jurisdiction: fields.get("jurisdiction", place)?.optional(),
            links,
            review: review.map(|review| review.ok_or(REFUSED)).transpose()?,
            days,
            areas,
        })
    }
}

impl Settings {
    /// The catalogue the roadmap reads from now on: what is asked for over what it has, and for a
    /// new one the default of the country.
    fn pin(&self, ctx: &Ctx, held: Option<&Roadmap>, country: Option<&str>, place: &str) -> Result<Pin, Stop> {
        let asked = (self.source.clone(), self.catalogue.clone(), self.version);
        let (source, id, version) = match (held, asked) {
            (Some(row), (None, None, None)) => {
                return Ok(Pin {
                    catalogue_source: row.catalogue_source.clone(),
                    catalogue_id: row.catalogue_id.clone(),
                    catalogue_version: row.catalogue_version,
                });
            }
            (Some(row), (source, id, version)) => (
                source.unwrap_or_else(|| row.catalogue_source.clone()),
                id.unwrap_or_else(|| row.catalogue_id.clone()),
                version,
            ),
            (None, (source, Some(id), version)) => (source.unwrap_or_else(|| "shipped".to_owned()), id, version),
            (None, (Some(_), None, _)) => return Err(Stop::Forward("a source without a catalogue")),
            (None, (None, None, version)) => {
                let pin = catalogues::starts_with(ctx, KIND, country)?;
                let id = nearest(ctx, country, place)?.unwrap_or(pin.catalogue_id);
                (pin.catalogue_source, id, version)
            }
        };
        if source != "shipped" {
            return Err(Stop::Forward("a catalogue that does not come with the code"));
        }
        let body = catalogues::body(ctx, KIND, &id, version)?.ok_or(REFUSED)?;
        let version = body.get("version").and_then(Value::as_i64).and_then(|version| i32::try_from(version).ok());
        Ok(Pin { catalogue_source: source, catalogue_id: id, catalogue_version: version.ok_or(REFUSED)? })
    }
}

/// `default_catalogue_id`: of several catalogues of a country the one of this part of it, or of the whole.
fn nearest(ctx: &Ctx, country: Option<&str>, place: &str) -> Result<Option<String>, Stop> {
    let country = country.map(|country| py_strip(country).to_uppercase()).unwrap_or_default();
    let mut held: Vec<(String, String)> = Vec::new();
    for id in catalogues::rivals(ctx, KIND, Some(&country))? {
        let body = catalogues::body(ctx, KIND, &id, None)?.ok_or(REFUSED)?;
        let of = body.get("jurisdiction").and_then(Value::as_str).unwrap_or_default();
        held.push((of.to_owned(), id));
    }
    let only = |place: &str| {
        let mut of = held.iter().filter(|(of, _)| of == place);
        of.next().filter(|_| of.next().is_none()).map(|(_, id)| id.clone())
    };
    let within = place.strip_prefix(country.as_str()).is_some_and(|rest| rest.starts_with('-'));
    Ok(only(place).filter(|_| within).or_else(|| only(&country)))
}

/// `_project_jurisdiction`
fn jurisdiction(country: Option<&str>, subdivision: Option<&str>) -> String {
    let code = |code: Option<&str>| code.map(|code| py_strip(code).to_uppercase()).unwrap_or_default();
    let (country, subdivision) = (code(country), code(subdivision));
    let own = subdivision.strip_prefix(country.as_str()).is_some_and(|rest| rest.starts_with('-'));
    if !country.is_empty() && own { subdivision } else { country }
}

fn words(source: &str, id: &str, version: i32) -> Value {
    json!({"catalogue": format!("{source}:{id}@{version}")})
}

/// A row that does not exist yet cannot be locked: of two first calls the unique key lets one through.
async fn begin(db: &mut PgConnection, project: &str, pin: &Pin, place: &str, user: &str) -> Result<bool, Stop> {
    let made: Option<String> = sqlx::query_scalar(
        "INSERT INTO oe_permits_roadmap (id, created_at, updated_at, project_id, catalogue_source, catalogue_id, \
         catalogue_version, jurisdiction, status, roadmap_area_code, conditions_area_code, internal_review, \
         escalation_days, buffer_days, consumed_change_request_ids, created_by) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, 'draft', '', '', false, 7, 14, '[]'::json, $7 \
           FROM clock_timestamp() t ON CONFLICT (project_id) DO NOTHING RETURNING id::text",
    )
    .bind(new_id())
    .bind(project)
    .bind(&pin.catalogue_source)
    .bind(&pin.catalogue_id)
    .bind(pin.catalogue_version)
    .bind(place)
    .bind(user)
    .fetch_optional(db)
    .await?;
    Ok(made.is_some())
}

/// A link the roadmap may hold: an assessment of the project, an approval route it can use.
async fn usable(db: &mut PgConnection, project: &str, name: &str, link: &str) -> Result<(), Stop> {
    let sql = if name == "route_assessment_id" {
        "SELECT EXISTS (SELECT FROM oe_project_route_assessment WHERE id = $1 AND project_id = $2)"
    } else {
        "SELECT EXISTS (SELECT FROM oe_approval_routes_route WHERE id = $1 AND project_id = $2 \
                           AND target_kind = 'permit_application' AND is_active)"
    };
    let found: bool = sqlx::query_scalar(sql).bind(link).bind(project).fetch_one(db).await?;
    if found { Ok(()) } else { Err(REFUSED) }
}

/// `_assert_catalogue_covers`
async fn covers(db: &mut PgConnection, project: &str, types: &Types) -> Result<(), Stop> {
    let used: Vec<(String, String)> = sqlx::query_as(
        "SELECT permit_type_code, clock_variant FROM oe_permits_requirement WHERE project_id = $1 \
          UNION SELECT permit_type_code, '' FROM oe_permits_permit WHERE project_id = $1",
    )
    .bind(project)
    .fetch_all(db)
    .await?;
    let has = |code: &str, variant: &str| types.get(code).is_some_and(|kind| kind.clock.has(variant));
    if used.iter().all(|(code, variant)| has(code, variant)) { Ok(()) } else { Err(REFUSED) }
}

/// `set_roadmap`
pub(crate) async fn set(ctx: Ctx, user: Principal, asked: Settings, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let (country, subdivision): (Option<String>, Option<String>) =
        sqlx::query_as("SELECT country_code, subdivision_code FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_one(change.db())
            .await?;
    let held = register::locked(change.db(), project).await?;
    let kept = held.as_ref().map(|row| row.jurisdiction.to_uppercase()).filter(|place| !place.is_empty());
    let here = || jurisdiction(country.as_deref(), subdivision.as_deref());
    let place = asked.jurisdiction.clone().or(kept).unwrap_or_else(here);
    let pin = asked.pin(&ctx, held.as_ref(), country.as_deref(), &place)?;
    let before = held.as_ref().map(|row| words(&row.catalogue_source, &row.catalogue_id, row.catalogue_version));
    let after = words(&pin.catalogue_source, &pin.catalogue_id, pin.catalogue_version);
    let row = if let Some(row) = held {
        row
    } else {
        if !begin(change.db(), project, &pin, &place, &user.id).await? {
            return Err(NAMED.conflict(&ctx, "concurrent_roadmap"));
        }
        register::locked(change.db(), project).await?.ok_or(REFUSED)?
    };
    let mut update = Update::new("oe_permits_roadmap");
    update.set("catalogue_source", &row.catalogue_source, pin.catalogue_source.clone());
    update.set("catalogue_id", &row.catalogue_id, pin.catalogue_id.clone());
    update.set("catalogue_version", &row.catalogue_version, pin.catalogue_version);
    update.set("jurisdiction", &row.jurisdiction, place);
    for (name, link) in asked.links {
        if let Some(link) = &link {
            usable(change.db(), project, name, link).await?;
        }
        let old = match name {
            "route_assessment_id" => &row.route_assessment_id,
            "approval_route_id" => &row.approval_route_id,
            _ => &row.delivery_model_id,
        };
        update.set(name, &old.as_ref().map(|id| id.0.clone()), link);
    }
    if let Some(review) = asked.review {
        update.set("internal_review", &row.internal_review, review);
    }
    for (name, days) in asked.days {
        update.set(name, if name == "buffer_days" { &row.buffer_days } else { &row.escalation_days }, days);
    }
    for (name, code) in asked.areas {
        let old = if name == "roadmap_area_code" { &row.roadmap_area_code } else { &row.conditions_area_code };
        update.set(name, old, code);
    }
    let types = types::pinned(&ctx, pin)?;
    covers(change.db(), project, &types).await?;
    update.run(&row.id.0, change.db()).await?;
    let reply = Reply::json(&register::locked(change.db(), project).await?.ok_or(REFUSED)?)?;
    let history = History::Rows(vec![Activity {
        entity_type: "permit_roadmap",
        entity_id: row.id.0,
        action: if before.is_some() { "roadmap_updated" } else { "roadmap_created" },
        module: Some("permits"),
        metadata: if let Value::Object(after) = after { after } else { Map::new() },
    }]);
    let history = if before.is_some() { history.between(before, None) } else { history };
    Ok(change.done(reply, history, QUIET))
}

#[derive(FromRow)]
struct Assessment {
    id: Id,
    status: String,
    determined_route: String,
}

#[derive(Serialize)]
struct Proposal<'a> {
    permit_type_code: &'a str,
    name_key: &'a str,
    category: &'a str,
    applicant_role: &'a str,
    applicant_source: &'static str,
    already_present: bool,
    requires: &'a [Needs],
}

#[derive(Serialize)]
struct Offer<'a> {
    route: String,
    route_assessment_id: Id,
    proposals: Vec<Proposal<'a>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    reason: Option<&'static str>,
}

/// The types a route asks for, each with the types it cannot do without.
fn implied<'a>(types: &'a Types, route: &str) -> Vec<&'a Type> {
    let mut wanted = types.all();
    wanted.retain(|kind| kind.triggered_by_route.iter().any(|trigger| trigger == route));
    let mut at = 0;
    while let Some(kind) = wanted.get(at).copied() {
        for need in &kind.requires {
            if wanted.iter().all(|held| held.code != need.code)
                && let Some(more) = types.get(&need.code)
            {
                wanted.push(more);
            }
        }
        at += 1;
    }
    wanted
}

/// The requirements of a project by the code of their type: of two with one code the later.
async fn present(db: &mut PgConnection, project: &str) -> Result<HashMap<String, String>, Stop> {
    let rows: Vec<(String, String)> = sqlx::query_as(
        "SELECT permit_type_code, id::text FROM oe_permits_requirement WHERE project_id = $1 \
          ORDER BY sort_order, created_at",
    )
    .bind(project)
    .fetch_all(db)
    .await?;
    Ok(rows.into_iter().collect())
}

/// `propose`
async fn offer<'a>(
    db: &mut PgConnection,
    project: &str,
    types: &'a Types,
    assessment: Option<&str>,
    present: &HashMap<String, String>,
) -> Result<Offer<'a>, Stop> {
    let found: Option<Assessment> = sqlx::query_as(
        "SELECT id, status, determined_route FROM oe_project_route_assessment \
          WHERE project_id = $1 AND CASE WHEN $2::text IS NULL THEN status = 'confirmed' ELSE id::text = $2::text END \
          ORDER BY created_at DESC LIMIT 1",
    )
    .bind(project)
    .bind(assessment)
    .fetch_optional(db)
    .await
    .map_err(failed)?;
    let found = found.filter(|found| found.status == "confirmed").ok_or(REFUSED)?;
    let route = found.determined_route;
    let open = match route.as_str() {
        "exempt" => Some("route_exempt"),
        "undetermined" => Some("route_undetermined"),
        _ => None,
    };
    let wanted = if open.is_some() { Vec::new() } else { implied(types, &route) };
    let reason = open.or_else(|| wanted.is_empty().then_some("no_types_for_route"));
    let proposals = wanted.into_iter().map(|kind| Proposal {
        permit_type_code: &kind.code,
        name_key: &kind.name_key,
        category: &kind.category,
        applicant_role: &kind.default_applicant_role,
        applicant_source: "catalogue",
        already_present: present.contains_key(&kind.code),
        requires: &kind.requires,
    });
    Ok(Offer { route, route_assessment_id: found.id, proposals: proposals.collect(), reason })
}

pub(crate) struct Asked(Option<String>);

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["route_assessment_id"])?;
        Ok(Self(fields.get("route_assessment_id", id)?.optional()))
    }
}

pub(crate) async fn propose(ctx: Ctx, _: Principal, asked: Asked, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let types = types::types(&ctx).await?.ok_or(REFUSED)?;
    let present = present(change.db(), project).await?;
    let reply = Reply::json(&offer(change.db(), project, &types, asked.0.as_deref(), &present).await?)?;
    Ok(change.done(reply, History::Silent("a proposal changes nothing"), QUIET))
}

pub(crate) struct Accepted {
    codes: Vec<String>,
    assessment: Option<String>,
}

impl Input for Accepted {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["permit_type_codes", "route_assessment_id", "change_request_id"])?;
        // Only a roadmap that is bound looks at it.
        fields.get("change_request_id", id)?;
        Ok(Self {
            codes: fields.get("permit_type_codes", list(1, usize::MAX, stripped(0, usize::MAX)))?.required()?,
            assessment: fields.get("route_assessment_id", id)?.optional(),
        })
    }
}

/// `accept_proposals`
pub(crate) async fn accept(ctx: Ctx, _: Principal, asked: Accepted, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let roadmap = register::locked(change.db(), project).await?.ok_or(REFUSED)?;
    unframed(&ctx, &mut change, &roadmap.state).await?;
    let types = types::types(&ctx).await?.ok_or(REFUSED)?;
    let mut present = present(change.db(), project).await?;
    let offer = offer(change.db(), project, &types, asked.assessment.as_deref(), &present).await?;
    let mut made: Vec<Requirement> = Vec::new();
    for code in asked.codes {
        let offered = offer.proposals.iter().find(|offered| offered.permit_type_code == code).ok_or(REFUSED)?;
        if present.contains_key(&code) {
            continue;
        }
        let new = requirement::Entered {
            code: code.clone(),
            applicable: true,
            role: offered.applicant_role.to_owned(),
            source: offered.applicant_source,
            route: offer.route.clone(),
            ..requirement::Entered::default()
        };
        let added = requirement::insert(change.db(), project, &new, present.len() + made.len()).await?;
        present.insert(code, added.id.0.clone());
        made.push(added);
    }
    for added in &made {
        for need in &types.get(&added.permit_type_code).ok_or(REFUSED)?.requires {
            if let Some(target) = present.get(&need.code) {
                edge(change.db(), project, &added.id.0, target, &need.on).await?;
            }
        }
    }
    let mut update = Update::new("oe_permits_roadmap");
    let linked = roadmap.route_assessment_id.map(|id| id.0);
    update.set("route_assessment_id", &linked, Some(offer.route_assessment_id.0));
    update.run(&roadmap.id.0, change.db()).await?;
    let history = if made.is_empty() {
        History::Silent("every one was there already")
    } else {
        let told = |added: &Requirement| {
            row(&added.id.0, "requirement_accepted_from_route", json!({"change_request_id": null}))
        };
        History::Rows(made.iter().map(told).collect())
    };
    let count = made.len();
    let reply = Reply::json(&Page { items: made, total: count, offset: 0, limit: count })?.created();
    Ok(change.done(reply, history, QUIET))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn where_a_project_is() {
        assert_eq!(jurisdiction(Some(" de"), Some("de-nw ")), "DE-NW");
        assert_eq!(jurisdiction(Some("DE"), Some("AT-9")), "DE");
        assert_eq!(jurisdiction(None, Some("-9")), "");
        for (text, read) in
            [("de-nw", Some("DE-NW")), ("AT", Some("AT")), ("D", None), ("DE-", None), ("DE-1234", None)]
        {
            assert_eq!(place(&json!(text)).as_deref(), read, "{text}");
        }
    }
}
