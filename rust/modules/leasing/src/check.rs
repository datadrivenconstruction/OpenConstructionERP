//! The rules a lease is held against, in the order Python registers them.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    stored::{Record, failed},
    text::is_id,
};
use serde::Serialize;
use serde_json::json;
use sqlx::{FromRow, PgConnection};

use crate::{Lease, one};

/// Where the country data asks for more of a lease: Python answers there. A unit test compares the
/// list with the data.
const STRICTER: [&str; 1] = ["SA"];

#[derive(Serialize)]
struct Issue {
    rule_id: &'static str,
    severity: &'static str,
    message: String,
    element_ref: String,
    details: Record,
}

#[derive(Serialize)]
pub(crate) struct Checked {
    status: &'static str,
    checked: usize,
    results: Vec<Issue>,
}

#[derive(FromRow)]
struct Around {
    country: Option<String>,
    entity_currency: Option<String>,
    complete: bool,
}

/// The country is that of the landlord, or else of the project.
const AROUND: &str = "SELECT CASE WHEN e.id IS NULL THEN p.country_code ELSE e.country_code END AS country, \
     e.functional_currency AS entity_currency, \
     (s.landlord_legal_entity_id IS NULL OR e.id IS NOT NULL) AND EXISTS (SELECT 1 FROM oe_contacts_contact c \
     WHERE c.id = s.tenant_contact_id) AS complete \
     FROM oe_leasing_lease s JOIN oe_projects_project p ON p.id = s.project_id \
     LEFT JOIN oe_legal_entities_entity e ON e.id = s.landlord_legal_entity_id WHERE s.id = $1";

const OVERLAPS: &str = "SELECT o.code FROM oe_leasing_lease s JOIN oe_leasing_lease o ON o.unit_kind = s.unit_kind \
     AND o.unit_ref = s.unit_ref AND o.status IN ('active', 'notice') AND o.start_date <= s.end_date \
     AND o.end_date >= s.start_date AND o.id <> s.id WHERE s.id = $1";

impl Checked {
    pub(crate) fn passed(&self) -> bool {
        self.results.is_empty()
    }
}

pub(crate) async fn validate(ctx: Ctx, user: Principal) -> Outcome {
    ctx.state.runs_as_shipped("leasing")?;
    let lease = one(&ctx, &user).await?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    Reply::json(&judge(&mut db, &lease).await?)
}

/// What the rules say of the lease as the tables hold it now.
pub(crate) async fn judge(db: &mut PgConnection, lease: &Lease) -> Result<Checked, Stop> {
    let around: Around = sqlx::query_as(AROUND).bind(&lease.id.0).fetch_one(&mut *db).await.map_err(failed)?;
    if !around.complete || !is_id(&lease.tenant_contact_id) {
        return Err(Stop::Forward("a lease without its landlord or its tenant"));
    }
    if around.country.is_some_and(|country| STRICTER.contains(&country.to_uppercase().as_str())) {
        return Err(Stop::Forward("a country with lease rules of its own"));
    }
    let overlaps: Vec<String> = sqlx::query_scalar(OVERLAPS).bind(&lease.id.0).fetch_all(&mut *db).await?;
    if overlaps.len() > 1 {
        return Err(Stop::Forward("several leases, in an order only the database knows"));
    }
    let mut results = Vec::new();
    let mut fail = |rule_id, message: String, details: serde_json::Value| {
        let serde_json::Value::Object(details) = details else { return };
        results.push(Issue { rule_id, severity: "error", message, element_ref: lease.id.0.clone(), details });
    };
    let mut checked = 3;
    // Dates of four-digit years, so their texts sort as they do.
    if lease.end_date <= lease.start_date {
        let details = json!({"start": lease.start_date, "end": lease.end_date});
        fail("leasing.end_after_start", "The lease must end after it starts.".into(), details);
    }
    if !overlaps.is_empty() {
        let message = format!("Another lease already holds this unit in this period: {}", overlaps.join(", "));
        fail("leasing.no_overlap", message, json!({"overlaps": overlaps}));
    }
    if lease.deposit.starts_with('-') {
        let details = json!({"deposit": lease.deposit});
        fail("leasing.deposit_non_negative", "The deposit cannot be negative.".into(), details);
    }
    if let Some(kept) = around.entity_currency.filter(|currency| !currency.is_empty()) {
        checked += 1;
        if lease.currency != kept {
            let message = format!("The lease is in {} and the landlord keeps its books in {kept}.", lease.currency);
            let details = json!({"currency": lease.currency, "entity_currency": kept});
            fail("leasing.currency_matches_entity", message, details);
        }
    }
    Ok(Checked { status: if results.is_empty() { "passed" } else { "errors" }, checked, results })
}
