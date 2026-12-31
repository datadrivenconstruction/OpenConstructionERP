use std::collections::HashSet;

use oe_core::{
    Ctx, Money, Outcome, Principal, Reply, Rule, Stop, ask, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;

use crate::findings::{CANDIDATES, Finding};

#[derive(Serialize)]
struct Listed<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

macro_rules! invoices {
    ($rest:literal) => {
        concat!(
            "SELECT id, project_id, haulier_name, invoice_number, invoice_date::text AS invoice_date, ",
            "period_from::text AS period_from, period_to::text AS period_to, currency, total, ",
            "lines::text AS lines, status, result::text AS result FROM oe_haul_tickets_invoice WHERE ",
            $rest
        )
    };
}

#[derive(Serialize, sqlx::FromRow)]
struct Invoice {
    id: Id,
    project_id: Id,
    haulier_name: String,
    invoice_number: String,
    invoice_date: Option<String>,
    period_from: Option<String>,
    period_to: Option<String>,
    currency: String,
    total: Money,
    lines: Stored<Vec<Record>>,
    status: String,
    result: Stored<Record>,
    #[sqlx(skip)]
    findings: Vec<Finding>,
}

pub(crate) async fn invoices(ctx: Ctx, _: Principal) -> Outcome {
    let page = crate::paged(&ctx, 100)?;
    let project = ctx.project()?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_haul_tickets_invoice WHERE project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let items: Vec<Invoice> =
        sqlx::query_as(invoices!("project_id = $1 ORDER BY created_at DESC, id LIMIT $2 OFFSET $3"))
            .bind(project)
            .bind(page.limit)
            .bind(page.offset)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    Reply::json(&Listed { items, total, offset: page.offset, limit: page.limit })
}

/// The one rule of an invoice: every line names a ticket.
fn unmatched(invoice: &Invoice) -> Result<Vec<Finding>, Stop> {
    const UNSURE: Stop = Stop::Forward("an invoice line Python words in its own way");
    let lines = match invoice.result.0.get("lines") {
        None => return Ok(Vec::new()),
        Some(lines) => lines.as_array().ok_or(UNSURE)?,
    };
    let mut out = Vec::new();
    for line in lines.iter().filter_map(serde_json::Value::as_object) {
        if line.get("status").and_then(serde_json::Value::as_str) != Some("missing_ticket") {
            continue;
        }
        let number = match line.get("ticket_number") {
            None => "?",
            Some(value) => Some(value.as_str().ok_or(UNSURE)?).filter(|text| !text.is_empty()).unwrap_or("?"),
        };
        let index = line.get("index").and_then(serde_json::Value::as_i64).ok_or(UNSURE)?;
        out.push(Finding {
            rule_id: "haul_invoice.line_has_ticket",
            severity: "error",
            message: format!("Invoice line {number} has no ticket."),
            element_ref: Some(index.to_string()),
        });
    }
    Ok(out)
}

pub(crate) async fn invoice(ctx: Ctx, user: Principal) -> Outcome {
    let mut invoice: Invoice = sqlx::query_as(invoices!("id = $1"))
        .bind(ctx.id("invoice_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?
        .ok_or(Stop::Forward("Python says what was not found"))?;
    projects::check(&ctx.pool, &invoice.project_id.0, &user, Rule::Shared).await?;
    ctx.state.runs_as_shipped("haul_invoice")?;
    invoice.findings = unmatched(&invoice)?;
    Reply::json(&invoice)
}

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Rate {
    pub(crate) haulier_name: String,
    pub(crate) material_code: String,
    pub(crate) rate_basis: String,
    pub(crate) rate: Money,
    pub(crate) currency: String,
    pub(crate) po_id: Option<Id>,
    pub(crate) id: Id,
}

pub(crate) async fn rates(ctx: Ctx, _: Principal) -> Outcome {
    let page = crate::paged(&ctx, 200)?;
    let project = ctx.project()?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_haul_tickets_rate WHERE project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let items: Vec<Rate> = sqlx::query_as(
        "SELECT haulier_name, material_code, rate_basis, rate, currency, po_id, id FROM oe_haul_tickets_rate \
          WHERE project_id = $1 ORDER BY haulier_name, id LIMIT $2 OFFSET $3",
    )
    .bind(project)
    .bind(page.limit)
    .bind(page.offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Listed { items, total, offset: page.offset, limit: page.limit })
}

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Material {
    pub(crate) code: String,
    pub(crate) name: String,
    pub(crate) unit: String,
    pub(crate) haul_type: String,
    pub(crate) density_t_m3: Option<Money>,
    pub(crate) waste_code: String,
    pub(crate) id: Option<Id>,
    pub(crate) builtin: bool,
}

/// Code, name, unit, haul type, density as digits and decimals.
type Builtin = (&'static str, &'static str, &'static str, &'static str, Option<i64>, u32);

const BUILTIN: [Builtin; 11] = [
    ("topsoil", "Topsoil", "m3", "earthworks", Some(14), 1),
    ("excavated_soil", "Excavated soil", "m3", "earthworks", Some(18), 1),
    ("fill_sand", "Fill sand", "t", "aggregates", Some(16), 1),
    ("gravel", "Gravel", "t", "aggregates", Some(17), 1),
    ("crushed_stone", "Crushed stone", "t", "aggregates", Some(16), 1),
    ("subbase", "Sub-base aggregate", "t", "aggregates", Some(21), 1),
    ("ready_mix", "Ready-mix concrete", "m3", "concrete", Some(24), 1),
    ("asphalt", "Asphalt mix", "t", "asphalt", Some(235), 2),
    ("spoil_inert", "Inert spoil", "t", "waste", Some(18), 1),
    ("mixed_cd_waste", "Mixed construction waste", "t", "waste", None, 0),
    ("hazardous_waste", "Hazardous waste", "t", "waste", None, 0),
];

/// Project materials first, then the built-in ones they do not override; paged as one list.
pub(crate) async fn materials(ctx: Ctx, _: Principal) -> Outcome {
    let page = crate::paged(&ctx, 200)?;
    let project = ctx.project()?;
    let codes: Vec<String> = sqlx::query_scalar("SELECT code FROM oe_haul_tickets_material WHERE project_id = $1")
        .bind(project)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut items: Vec<Material> = sqlx::query_as(
        "SELECT code, name, unit, haul_type, density_t_m3, waste_code, id, false AS builtin \
           FROM oe_haul_tickets_material WHERE project_id = $1 ORDER BY code, id LIMIT $2 OFFSET $3",
    )
    .bind(project)
    .bind(page.limit)
    .bind(page.offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let own: HashSet<&str> = codes.iter().map(String::as_str).collect();
    let rest: Vec<_> = BUILTIN.iter().filter(|material| !own.contains(material.0)).collect();
    let count = |length: usize| i64::try_from(length).map_err(|_| Stop::Forward("a list beyond counting"));
    let total = count(codes.len())?.saturating_add(count(rest.len())?);
    let start = usize::try_from(page.offset.saturating_sub(count(codes.len())?).max(0)).unwrap_or(usize::MAX);
    let room = usize::try_from(page.limit.saturating_sub(count(items.len())?).max(0)).unwrap_or(0);
    for &&(code, name, unit, haul_type, density, scale) in rest.iter().skip(start).take(room) {
        items.push(Material {
            code: code.to_owned(),
            name: name.to_owned(),
            unit: unit.to_owned(),
            haul_type: haul_type.to_owned(),
            density_t_m3: density.map(|digits| Money(rust_decimal::Decimal::new(digits, scale))),
            waste_code: String::new(),
            id: None,
            builtin: true,
        });
    }
    Reply::json(&Listed { items, total, offset: page.offset, limit: page.limit })
}

#[derive(Serialize)]
pub(crate) struct Catalogue {
    key: &'static str,
    label: &'static str,
}

pub(crate) const GENERIC: Catalogue = Catalogue { key: "generic", label: "Generic" };

#[derive(Serialize)]
struct Waste {
    code: &'static str,
    name: &'static str,
    hazardous: bool,
}

#[derive(Serialize)]
#[serde(untagged)]
enum Catalogues {
    All { items: [Catalogue; 1] },
    One { key: &'static str, label: &'static str, codes: [Waste; 3] },
}

pub(crate) async fn catalogues(ctx: Ctx, _: Principal) -> Outcome {
    let answer = match ask::text(&ctx, "catalogue", 0, 10_000)?.unwrap_or_default() {
        "" => Catalogues::All { items: [GENERIC] },
        "generic" => Catalogues::One {
            key: GENERIC.key,
            label: GENERIC.label,
            codes: [
                Waste { code: "INERT", name: "Inert waste", hazardous: false },
                Waste { code: "NON_HAZ", name: "Non-hazardous waste", hazardous: false },
                Waste { code: "HAZ", name: "Hazardous waste", hazardous: true },
            ],
        },
        _ => return Err(Stop::Forward("Python says which catalogue is not there")),
    };
    Reply::json(&answer)
}

#[derive(sqlx::FromRow)]
pub(crate) struct Kept {
    pub(crate) mandatory_fields: Stored<Option<Vec<String>>>,
    pub(crate) max_gross_t: Option<Money>,
    pub(crate) capacity_tolerance_pct: i32,
    pub(crate) price_tolerance_pct: i32,
    pub(crate) haul_variance_pct: Option<i32>,
    pub(crate) waste_catalogue: String,
    pub(crate) currency: String,
}

#[derive(Serialize)]
pub(crate) struct Settings {
    pub(crate) mandatory_fields: Vec<String>,
    pub(crate) max_gross_t: Option<Money>,
    pub(crate) capacity_tolerance_pct: i32,
    pub(crate) price_tolerance_pct: i32,
    pub(crate) haul_variance_pct: i32,
    pub(crate) waste_catalogue: String,
    pub(crate) currency: String,
    pub(crate) candidates: [&'static str; 15],
    pub(crate) waste_catalogues: [Catalogue; 1],
}

pub(crate) async fn settings(ctx: Ctx, _: Principal) -> Outcome {
    let kept: Option<Kept> = sqlx::query_as(
        "SELECT mandatory_fields::text AS mandatory_fields, max_gross_t, capacity_tolerance_pct, \
                price_tolerance_pct, haul_variance_pct, waste_catalogue, currency \
           FROM oe_haul_tickets_settings WHERE project_id = $1",
    )
    .bind(ctx.project()?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let kept = kept.unwrap_or(Kept {
        mandatory_fields: Stored(None),
        max_gross_t: None,
        capacity_tolerance_pct: 10,
        price_tolerance_pct: 1,
        haul_variance_pct: None,
        waste_catalogue: String::new(),
        currency: String::new(),
    });
    // Python validates the stored settings against the limits of the input again.
    let within = |value: i32, most: i32| (0..=most).contains(&value);
    let variance = kept.haul_variance_pct.unwrap_or(10);
    let mandatory = kept.mandatory_fields.0.unwrap_or_default();
    if !within(kept.capacity_tolerance_pct, 100)
        || !within(kept.price_tolerance_pct, 50)
        || !within(variance, 100)
        || mandatory.len() > 30
        || kept.max_gross_t.is_some_and(|most| most.0.is_sign_negative())
    {
        return Err(Stop::Forward("stored settings outside the limits"));
    }
    Reply::json(&Settings {
        mandatory_fields: mandatory,
        max_gross_t: kept.max_gross_t,
        capacity_tolerance_pct: kept.capacity_tolerance_pct,
        price_tolerance_pct: kept.price_tolerance_pct,
        haul_variance_pct: variance,
        waste_catalogue: kept.waste_catalogue,
        currency: kept.currency,
        candidates: CANDIDATES,
        waste_catalogues: [GENERIC],
    })
}
