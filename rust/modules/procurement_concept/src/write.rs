//! A candidate's references, the market sounding log and the confirmed profile values. Every
//! refusal here but the project's is translated by Python, so it is left to Python. No history, no
//! event.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Written,
    body::{amount, flag, stripped, whole},
    new_id,
    num::Num,
    stored::failed,
};
use serde::Serialize;

const SILENT: (History, Events) =
    (History::Silent("neither Python nor this writes a history row"), Events::Silent("and no event is published"));
const REFUSED: Stop = Stop::Forward("Python translates this refusal");

pub fn declare(module: Module) -> Module {
    let of_project = Access::Project { permission: Some("procurement_concept.edit"), rule: Rule::Shared };
    let own_tenant = Access::NoProject {
        permission: Some("procurement_concept.profiles.confirm"),
        reason: "a confirmation belongs to the tenant that made it",
    };
    module
        .write_body(
            "add_reference",
            Method::POST,
            "/api/v1/procurement-concept/projects/{project_id}/candidates/{candidate_id}/references",
            of_project,
            State::On,
            add_reference,
        )
        .write(
            "delete_reference",
            Method::DELETE,
            "/api/v1/procurement-concept/projects/{project_id}/candidates/{candidate_id}/references/{reference_id}",
            of_project,
            State::On,
            delete_reference,
        )
        .write(
            "delete_sounding",
            Method::DELETE,
            "/api/v1/procurement-concept/projects/{project_id}/market-soundings/{sounding_id}",
            of_project,
            State::On,
            delete_sounding,
        )
        .write(
            "revoke_profile_value",
            Method::DELETE,
            "/api/v1/procurement-concept/profiles/confirmations/{confirmation_id}",
            own_tenant,
            State::On,
            revoke_profile_value,
        )
}

pub struct Reference {
    name: String,
    client: String,
    value: Option<Num>,
    currency: String,
    year: Option<i32>,
    role: String,
    contact: String,
    verified: bool,
}

impl Input for Reference {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["project_name", "client", "value", "currency", "year", "role", "contact", "verified"])?;
        // Money as `_money` takes it without doubt: not negative, two decimals, within the column.
        let money = |value: &serde_json::Value| {
            let limit = Num::new(10u128.pow(16), 0);
            // Python takes no float for money, so that none is rounded unseen.
            amount(Some(value).filter(|sent| !sent.is_f64())?)
                .filter(|sum| !sum.is_negative() && sum.places() <= 2)
                .filter(|sum| sum.compare(limit).is_ok_and(std::cmp::Ordering::is_lt))
        };
        let text =
            |name: &str, most| -> Result<String, Stop> { fields.get(name, stripped(0, most))?.or(String::new()) };
        let year = fields.get("year", whole(1900, 2100))?.optional();
        Ok(Self {
            name: fields.get("project_name", stripped(1, 255))?.required()?,
            client: text("client", 255)?,
            value: fields.get("value", money)?.optional(),
            currency: text("currency", 3)?,
            year: year.map(i32::try_from).transpose().map_err(|_| Stop::Forward("a year out of reach"))?,
            role: text("role", 120)?,
            contact: text("contact", 255)?,
            verified: fields.get("verified", flag)?.or(false)?,
        })
    }
}

/// The candidate of the path, locked, if it is one of this project.
async fn candidate(ctx: &Ctx, change: &mut Change) -> Result<(), Stop> {
    let found: Option<i32> = sqlx::query_scalar(
        "SELECT 1 FROM oe_procurement_concept_candidate WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(ctx.id("candidate_id")?)
    .bind(ctx.project()?)
    .fetch_optional(change.db())
    .await?;
    found.map(drop).ok_or(REFUSED)
}

#[derive(Serialize)]
struct Added {
    id: String,
    verified: bool,
}

async fn add_reference(ctx: Ctx, user: Principal, new: Reference, mut change: Change) -> Result<Written, Stop> {
    candidate(&ctx, &mut change).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_procurement_concept_reference (id, created_at, updated_at, candidate_id, project_name, \
         client, value, currency, year, role, contact, verified_by, verified_at) \
         SELECT $1, now, now, $2, $3, $4, $5::text::numeric, $6, $7, $8, $9, $10, CASE WHEN $11 THEN now END \
         FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(ctx.id("candidate_id")?)
    .bind(&new.name)
    .bind(&new.client)
    .bind(new.value.map(|value| value.to_string()))
    .bind(&new.currency)
    .bind(new.year)
    .bind(&new.role)
    .bind(&new.contact)
    .bind(new.verified.then_some(&user.id))
    .bind(new.verified)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&Added { id, verified: new.verified })?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

/// A `Response(status_code=204)` once the one row is gone.
fn gone(rows: u64, change: Change) -> Result<Written, Stop> {
    if rows == 0 {
        return Err(REFUSED);
    }
    Ok(change.done(Reply::empty(), SILENT.0, SILENT.1))
}

async fn delete_reference(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    candidate(&ctx, &mut change).await?;
    let done = sqlx::query("DELETE FROM oe_procurement_concept_reference WHERE id = $1 AND candidate_id = $2")
        .bind(ctx.id("reference_id")?)
        .bind(ctx.id("candidate_id")?)
        .execute(change.db())
        .await?;
    gone(done.rows_affected(), change)
}

async fn delete_sounding(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let done = sqlx::query("DELETE FROM oe_procurement_concept_sounding WHERE id = $1 AND project_id = $2")
        .bind(ctx.id("sounding_id")?)
        .bind(ctx.project()?)
        .execute(change.db())
        .await?;
    gone(done.rows_affected(), change)
}

async fn revoke_profile_value(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    // A token with a tenant of its own never gets here: the tenant is the user.
    let done = sqlx::query("DELETE FROM oe_procurement_concept_profile_confirmation WHERE id = $1 AND tenant_id = $2")
        .bind(ctx.id("confirmation_id")?)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    gone(done.rows_affected(), change)
}
