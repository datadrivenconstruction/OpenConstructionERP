//! Units that sign invoices for the Saudi platform: what the module knows, a list and one unit.
//! No key and no secret is read, only whether there is a key.

use std::sync::LazyLock;

use http::StatusCode;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Refusal, Reply, State, Stop, ask, moment,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;

const READ: &str = "einvoice_zatca.read";

#[must_use]
pub fn module() -> Module {
    let of_unit = Access::NoProject { permission: Some(READ), reason: "a unit belongs to no project" };
    Module::new("einvoice_zatca")
        .get("get_meta", "/api/v1/einvoice-zatca/meta", Access::Permission(READ), State::On, get_meta)
        .get("list_units", "/api/v1/einvoice-zatca/units/", Access::Permission(READ), State::On, list_units)
        .get("get_unit", "/api/v1/einvoice-zatca/units/{unit_id}", of_unit, State::On, get_unit)
}

/// What the Python module states. The comparison holds the answer equal.
static META: LazyLock<Value> =
    LazyLock::new(|| serde_json::from_str(include_str!("meta.json")).expect("meta.json is checked by a test"));

async fn get_meta(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&*META)
}

#[derive(Serialize, sqlx::FromRow)]
struct Unit {
    id: Id,
    profile_id: Id,
    unit_key: String,
    #[sqlx(rename = "fields")]
    csr_fields: Stored<Option<Record>>,
    state: String,
    environment: String,
    signer_kind: String,
    #[sqlx(rename = "signer")]
    signer_config: Stored<Option<Record>>,
    has_private_key: bool,
    csr_pem: String,
    compliance_request_id: String,
    production_request_id: String,
    #[sqlx(rename = "not_after")]
    certificate_not_after: Option<String>,
    #[sqlx(rename = "results")]
    compliance_results: Stored<Option<Record>>,
    last_icv: i32,
    last_hash: String,
    last_error: String,
}

macro_rules! units {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.profile_id, t.unit_key, coalesce(t.csr_fields::text, 'null') AS fields, t.state, \
             t.environment, t.signer_kind, coalesce(t.signer_config::text, 'null') AS signer, \
             coalesce(t.private_key_encrypted <> '', false) AS has_private_key, t.csr_pem, t.compliance_request_id, \
             t.production_request_id, replace(",
            moment!("t.certificate_not_after"),
            ", 'Z', '+00:00') AS not_after, coalesce(t.compliance_results::text, 'null') AS results, t.last_icv, \
             t.last_hash, t.last_error FROM oe_einvoice_zatca_egs_unit t WHERE ",
            $rest
        )
    };
}

const LIST: &str = units!("t.profile_id = $1 ORDER BY t.created_at, t.ctid LIMIT $2 OFFSET $3");
const ONE: &str = units!("t.id = $1");
const COUNT: &str = "SELECT count(*) FROM oe_einvoice_zatca_egs_unit WHERE profile_id = $1";

#[derive(Serialize)]
struct Page {
    items: Vec<Unit>,
    total: i64,
    offset: i64,
    limit: i64,
}

/// Without the headers a remote signer is called with.
fn shown(mut unit: Unit) -> Unit {
    unit.signer_config.0.get_or_insert_default().shift_remove("headers");
    unit.csr_fields.0.get_or_insert_default();
    unit.compliance_results.0.get_or_insert_default();
    unit
}

async fn list_units(ctx: Ctx, _: Principal) -> Outcome {
    let profile = ask::required(ask::id(&ctx, "profile_id")?)?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 200)?.unwrap_or(50);
    let total = sqlx::query_scalar(COUNT).bind(profile).fetch_one(&ctx.pool).await?;
    let rows: Vec<Unit> =
        sqlx::query_as(LIST).bind(profile).bind(limit).bind(offset).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Page { items: rows.into_iter().map(shown).collect(), total, offset, limit })
}

async fn get_unit(ctx: Ctx, _: Principal) -> Outcome {
    let unit: Option<Unit> =
        sqlx::query_as(ONE).bind(ctx.id("unit_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let unit = unit.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Unit not found"))?;
    Reply::json(&shown(unit))
}

#[cfg(test)]
mod tests {
    #[test]
    fn the_facts_are_read() {
        assert!(super::META["states"].is_array());
    }
}
