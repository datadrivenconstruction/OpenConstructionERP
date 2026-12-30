//! The reads over every seal the caller can reach.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop, ask, moment,
    num::Num,
    projects,
    stored::{Id, failed},
    text,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::{Events, Row};

/// `$1` the caller, `$2` whether they administer, `$3` one project or nothing.
macro_rules! reachable {
    () => {
        "($2::bool OR s.project_id IN (SELECT j.id FROM oe_projects_project j WHERE j.owner_id = $1 \
         OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                      WHERE m.user_id = $1) \
         OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
            IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $1))) \
         AND ($3::text IS NULL OR s.project_id = $3)"
    };
}

/// The ISO form Python's `isoformat` writes, which is not the one of its API.
macro_rules! iso {
    ($column:literal) => {
        concat!(
            "replace(to_char(",
            $column,
            r#" AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"+00:00"'), '.000000+', '+')"#
        )
    };
}

const EVENTS: &str = concat!(
    "SELECT e.id, e.seal_id, e.opening_id, e.event_type, e.actor_id, e.actor_name, e.actor_organisation, ",
    "e.detail::text AS detail, ",
    moment!("e.created_at"),
    " AS created_at FROM oe_estimate_archive_event e JOIN oe_estimate_archive_seal s ON s.id = e.seal_id WHERE ",
    reachable!(),
    " AND ($4::text IS NULL OR e.event_type = $4) AND ($5::text IS NULL OR e.actor_id = $5) \
     ORDER BY e.created_at DESC LIMIT 500"
);

const SEALS: &str = concat!(
    "SELECT s.id, s.project_id, s.contract_id, s.source_boq_id, s.label, s.basis_kind, s.status, s.deposit_mode, ",
    "s.profile, ",
    moment!("s.sealed_at"),
    " AS sealed_at, s.sealed_by, COALESCE(NULLIF(u.full_name, ''), u.email, '') AS sealed_by_name, ",
    "s.award_total::text AS award_total, s.currency, s.content_hash, s.tsa_authority, s.payload::text AS payload, ",
    "s.supersedes_id, ",
    moment!("s.last_verified_at"),
    " AS last_verified_at, s.last_verified_ok, c.code AS contract_code, c.title AS contract_title, ",
    "(SELECT count(*) FROM oe_estimate_archive_opening o WHERE o.seal_id = s.id) AS openings, ",
    "ARRAY(SELECT r.status::text FROM oe_estimate_archive_receipt r WHERE r.seal_id = s.id) AS receipts ",
    "FROM oe_estimate_archive_seal s ",
    "LEFT JOIN oe_users_user u ON u.id = s.sealed_by ",
    "LEFT JOIN oe_contracts_contract c ON c.id = s.contract_id WHERE ",
    reachable!(),
    " AND ($4::text IS NULL OR s.contract_id = $4) AND ($5::text IS NULL OR s.status = $5) ORDER BY s.sealed_at DESC"
);

const SUCCESSORS: &str = concat!(
    "SELECT supersedes_id AS earlier, id, label, ",
    iso!("sealed_at"),
    " AS sealed_at, supersede_reason AS reason FROM oe_estimate_archive_seal WHERE supersedes_id = ANY($1)"
);

const OPENINGS: &str = "\
    SELECT count(*) FILTER (WHERE o.status IN ('requested', 'open')), \
           count(*) FILTER (WHERE extract(year FROM o.requested_at AT TIME ZONE 'UTC') \
                                  = extract(year FROM now() AT TIME ZONE 'UTC')) \
      FROM oe_estimate_archive_opening o WHERE o.seal_id = ANY($1)";

pub(crate) struct Logged<'a> {
    project: Option<&'a str>,
    kind: Option<&'a str>,
    actor: Option<&'a str>,
}

impl<'a> Logged<'a> {
    pub(crate) fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            project: ask::id(ctx, "project_id")?,
            kind: ask::text(ctx, "event_type", 0, 40)?.filter(|kind| !kind.is_empty()),
            actor: ask::id(ctx, "actor_id")?,
        })
    }
}

pub(crate) struct Wanted<'a> {
    project: Option<&'a str>,
    contract: Option<&'a str>,
    status: Option<&'a str>,
}

impl<'a> Wanted<'a> {
    pub(crate) fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            project: ask::id(ctx, "project_id")?,
            contract: ask::id(ctx, "contract_id")?,
            status: ask::text(ctx, "status", 0, 30)?.filter(|status| !status.is_empty()),
        })
    }
}

async fn open(ctx: &Ctx, user: &Principal, project: Option<&str>) -> Result<(), Stop> {
    match project {
        Some(project) => projects::check(&ctx.pool, project, user, Rule::Shared).await,
        None => Ok(()),
    }
}

pub(crate) async fn events(ctx: Ctx, user: Principal) -> Outcome {
    let wanted = Logged::read(&ctx)?;
    open(&ctx, &user, wanted.project).await?;
    let rows: Vec<Row> = sqlx::query_as(EVENTS)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(wanted.project)
        .bind(wanted.kind)
        .bind(wanted.actor)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&Events::of(rows))
}

#[derive(FromRow)]
struct Stored {
    id: Id,
    project_id: Id,
    contract_id: Option<Id>,
    source_boq_id: Option<Id>,
    label: String,
    basis_kind: String,
    status: String,
    deposit_mode: String,
    profile: String,
    sealed_at: String,
    sealed_by: Option<Id>,
    sealed_by_name: String,
    award_total: String,
    currency: String,
    content_hash: String,
    tsa_authority: Option<String>,
    payload: String,
    supersedes_id: Option<Id>,
    last_verified_at: Option<String>,
    last_verified_ok: Option<bool>,
    contract_code: Option<String>,
    contract_title: Option<String>,
    openings: i64,
    receipts: Vec<String>,
}

#[derive(FromRow)]
struct Successor {
    earlier: String,
    id: String,
    label: String,
    sealed_at: String,
    reason: String,
}

#[derive(Serialize)]
struct Seal {
    id: Id,
    project_id: Id,
    contract_id: Option<Id>,
    contract_label: String,
    source_boq_id: Option<Id>,
    label: String,
    basis_kind: String,
    status: String,
    deposit_mode: String,
    profile: String,
    sealed_at: String,
    sealed_by_name: String,
    award_total: String,
    currency: String,
    content_hash: String,
    tsa_authority: Option<String>,
    receipt_status: &'static str,
    openings: i64,
    positions: usize,
    with_breakdown: usize,
    supersedes_id: Option<Id>,
    superseded_by: Option<Value>,
    last_verified_at: Option<String>,
    last_verified_ok: Option<bool>,
}

fn unread() -> Stop {
    Stop::Forward("a sealed estimate Python reads itself")
}

fn truthy(value: Option<&Value>) -> bool {
    value.is_some_and(oe_core::json::truthy)
}

/// A line that carries a price: it has a unit of its own and a quantity that is not zero.
fn is_priced(position: &Value) -> Result<bool, Stop> {
    let position = position.as_object().ok_or_else(unread)?;
    let unit = match position.get("unit") {
        Some(Value::String(unit)) => unit.as_str(),
        unit if !truthy(unit) => "",
        _ => return Err(unread()),
    };
    if unit.is_empty() || unit == "section" {
        return Ok(false);
    }
    Ok(match position.get("quantity") {
        Some(Value::Number(number)) => number.as_f64().is_some_and(|number| number != 0.0),
        Some(Value::String(text)) => Num::read(text)?.is_some_and(|number| !number.is_zero()),
        None | Some(Value::Null | Value::Bool(_)) => false,
        Some(_) => return Err(unread()),
    })
}

/// How many priced lines a sealed estimate has, and how many of them show what they are made of.
fn breakdown(payload: &str) -> Result<(usize, usize), Stop> {
    let payload: Value = serde_json::from_str(payload).map_err(|_| unread())?;
    let payload = payload.as_object().ok_or_else(unread)?;
    let positions = match payload.get("positions") {
        Some(Value::Array(positions)) => positions.as_slice(),
        other if !truthy(other) => &[],
        _ => return Err(unread()),
    };
    let (mut priced, mut shown) = (0, 0);
    for position in positions {
        if is_priced(position)? {
            priced += 1;
            shown += usize::from(truthy(position.get("resources")));
        }
    }
    Ok((priced, shown))
}

fn receipt_status(receipts: &[String]) -> &'static str {
    let found: HashSet<&str> = receipts.iter().map(String::as_str).collect();
    ["signed", "external", "requested"].into_iter().find(|status| found.contains(status)).unwrap_or("none")
}

async fn listed(ctx: &Ctx, user: &Principal, wanted: &Wanted<'_>) -> Result<Vec<Stored>, Stop> {
    open(ctx, user, wanted.project).await?;
    sqlx::query_as(SEALS)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(wanted.project)
        .bind(wanted.contract)
        .bind(wanted.status)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)
}

#[derive(Serialize)]
struct Register {
    items: Vec<Seal>,
    total: usize,
}

pub(crate) async fn seals(ctx: Ctx, user: Principal) -> Outcome {
    let rows = listed(&ctx, &user, &Wanted::read(&ctx)?).await?;
    let replaced: Vec<&str> =
        rows.iter().filter(|row| row.status == "superseded").map(|row| row.id.0.as_str()).collect();
    let successors: Vec<Successor> =
        sqlx::query_as(SUCCESSORS).bind(&replaced).fetch_all(&ctx.pool).await.map_err(failed)?;
    let successors: HashMap<String, Value> = successors
        .into_iter()
        .map(|next| {
            let shown = json!({"id": next.id, "label": next.label, "sealed_at": next.sealed_at, "reason": next.reason});
            (next.earlier, shown)
        })
        .collect();
    let items = rows
        .into_iter()
        .map(|row| {
            let (positions, with_breakdown) = breakdown(&row.payload)?;
            let label = format!(
                "{} {}",
                row.contract_code.as_deref().unwrap_or(""),
                row.contract_title.as_deref().unwrap_or("")
            );
            Ok(Seal {
                superseded_by: successors.get(&row.id.0).cloned(),
                contract_label: text::py_strip(&label).to_owned(),
                sealed_by_name: if row.sealed_by.is_some() { row.sealed_by_name } else { String::new() },
                receipt_status: receipt_status(&row.receipts),
                positions,
                with_breakdown,
                id: row.id,
                project_id: row.project_id,
                contract_id: row.contract_id,
                source_boq_id: row.source_boq_id,
                label: row.label,
                basis_kind: row.basis_kind,
                status: row.status,
                deposit_mode: row.deposit_mode,
                profile: row.profile,
                sealed_at: row.sealed_at,
                award_total: row.award_total,
                currency: row.currency,
                content_hash: row.content_hash,
                tsa_authority: row.tsa_authority,
                openings: row.openings,
                supersedes_id: row.supersedes_id,
                last_verified_at: row.last_verified_at,
                last_verified_ok: row.last_verified_ok,
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&Register { total: items.len(), items })
}

#[derive(Serialize)]
struct Kpis {
    seals: usize,
    awaiting_receipt: usize,
    openings_in_progress: i64,
    openings_this_year: i64,
    positions_without_breakdown: usize,
}

pub(crate) async fn kpis(ctx: Ctx, user: Principal) -> Outcome {
    let wanted = Wanted { project: ask::id(&ctx, "project_id")?, contract: None, status: None };
    let rows = listed(&ctx, &user, &wanted).await?;
    let ids: Vec<&str> = rows.iter().map(|row| row.id.0.as_str()).collect();
    let (openings_in_progress, openings_this_year): (i64, i64) =
        sqlx::query_as(OPENINGS).bind(&ids).fetch_one(&ctx.pool).await.map_err(failed)?;
    let mut figures = Kpis {
        seals: 0,
        awaiting_receipt: 0,
        openings_in_progress,
        openings_this_year,
        positions_without_breakdown: 0,
    };
    for row in &rows {
        let (positions, with_breakdown) = breakdown(&row.payload)?;
        if row.status == "superseded" {
            continue;
        }
        figures.seals += 1;
        let receipt = receipt_status(&row.receipts);
        figures.awaiting_receipt += usize::from(receipt == "none" || receipt == "requested");
        figures.positions_without_breakdown += positions - with_breakdown;
    }
    Reply::json(&figures)
}

/// A column read as JSON.
type Column<T> = oe_core::stored::Stored<T>;

/// What a contract names its form in: metadata, terms, template.
type Named = (Option<Column<Value>>, Option<Column<Value>>, Option<String>);

const PROFILES: &str = include_str!("../../../../backend/app/core/country_data/estimate_archive.json");

/// The standard form a contract names: in its metadata, its terms or its template, in this order.
fn form(values: [Option<Column<Value>>; 2], template: Option<String>) -> Result<String, Stop> {
    for value in values.into_iter().flatten() {
        match value.0 {
            Value::String(name) if !name.is_empty() => return Ok(name.to_lowercase()),
            other if oe_core::json::truthy(&other) => return Err(Stop::Forward("a standard form that is no text")),
            _ => {}
        }
    }
    Ok(template.unwrap_or_default().to_lowercase())
}

/// The market profile the seals of a project follow. A form named on the contract with the
/// client wins over the country of the project.
pub(crate) async fn policy(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::id(&ctx, "project_id")?.ok_or(Stop::Forward("a project is required"))?;
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    let contract: Option<Named> = sqlx::query_as(
        "SELECT (metadata::jsonb -> 'standard_form')::text, (terms::jsonb -> 'standard_form')::text, \
         template_code::text FROM oe_contracts_contract WHERE project_id = $1 AND counterparty_type = 'client' \
         ORDER BY (status IN ('active', 'signed', 'executed', 'in_progress', 'awarded')) DESC, \
         created_at DESC, id LIMIT 1",
    )
    .bind(project)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let country: Option<String> =
        sqlx::query_scalar("SELECT country_code::text FROM oe_projects_project WHERE id = $1")
            .bind(project)
            .fetch_optional(&ctx.pool)
            .await?
            .flatten();
    let has_contract = contract.is_some();
    let form = match contract {
        Some((meta, terms, template)) => form([meta, terms], template)?,
        None => String::new(),
    };
    let data: Value = serde_json::from_str(PROFILES).map_err(|_| Stop::Forward("the profiles cannot be read"))?;
    let named = data["contract_forms"]
        .as_object()
        .and_then(|forms| forms.iter().find(|(needle, _)| form.contains(needle.as_str())))
        .map(|(_, profile)| profile);
    let by_country = || data["countries"].get(country.unwrap_or_default().to_uppercase());
    let wanted = named.or_else(by_country).and_then(Value::as_str).unwrap_or("neutral");
    let id = if data["profiles"].get(wanted).is_some() { wanted } else { "neutral" };
    let profile = &data["profiles"][id];
    let listed = |name: &str| profile.get(name).cloned().unwrap_or_else(|| json!([]));
    // Read where Python reads it, from the environment of the server.
    let authority = std::env::var("ESTIMATE_ARCHIVE_TSA_URL").unwrap_or_default();
    Reply::json(&json!({
        "profile": id,
        "enabled": profile["enabled"],
        "term": profile["term"],
        "methods": profile["methods"],
        "require_breakdown": profile["require_breakdown"],
        "require_receipt": profile["require_receipt"],
        "require_both_parties": profile["require_both_parties"],
        "internal_read": profile["internal_read"],
        "retention_years": profile["retention_years"],
        "on_account_percent": profile["on_account_percent"],
        "attachment_presets": listed("attachment_presets"),
        "citations": listed("citations"),
        "tsa_configured": !text::py_strip(&authority).is_empty(),
        "has_contract": has_contract,
    }))
}
