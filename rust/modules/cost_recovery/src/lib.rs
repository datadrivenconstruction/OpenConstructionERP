//! Back-charges of a project and how one is shared out. The database does the decimal
//! arithmetic; its rounding of a `numeric` is half away from zero, as Python rounds here.

mod rules;
mod summaries;
mod write;

use http::Method;
use oe_core::{
    Access, Ctx, Finding, Module, Outcome, Principal, Reply, Rule, State, Stop,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

const READ: &str = "cost_recovery.read";

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let change = Access::Project { permission: Some("cost_recovery.write"), rule: Rule::Shared };
    Module::new("cost_recovery")
        .get(
            "list_back_charges",
            "/api/v1/cost-recovery/projects/{project_id}/back-charges",
            of_project,
            State::On,
            list_charges,
        )
        .get(
            "get_apportionment",
            "/api/v1/cost-recovery/projects/{project_id}/back-charges/{back_charge_id}/apportionment",
            of_project,
            State::On,
            apportionment,
        )
        .get(
            "recovery_ledger",
            "/api/v1/cost-recovery/projects/{project_id}/recovery-ledger",
            of_project,
            State::On,
            summaries::ledger,
        )
        .get(
            "recovery_performance",
            "/api/v1/cost-recovery/projects/{project_id}/recovery-performance",
            of_project,
            State::On,
            summaries::performance,
        )
        .get(
            "pending_backcharges",
            "/api/v1/cost-recovery/projects/{project_id}/pending-backcharges",
            of_project,
            State::On,
            summaries::pending,
        )
        .get(
            "portfolio_performance",
            "/api/v1/cost-recovery/recovery-performance",
            Access::Permission(READ),
            State::On,
            summaries::portfolio,
        )
        .write_body(
            "update_back_charge",
            Method::PATCH,
            "/api/v1/cost-recovery/projects/{project_id}/back-charges/{back_charge_id}",
            change,
            State::On,
            write::update_back_charge,
        )
        .write_body(
            "apportion_back_charge",
            Method::PUT,
            "/api/v1/cost-recovery/projects/{project_id}/back-charges/{back_charge_id}/apportionment",
            change,
            State::On,
            write::apportion_back_charge,
        )
}

#[derive(Serialize, FromRow)]
struct BackCharge {
    id: Id,
    project_id: Id,
    source_ref: String,
    responsible_party: String,
    description: String,
    basis: String,
    gross_amount: String,
    chargeable_pct: String,
    chargeable_amount: String,
    currency: String,
    status: String,
    recovered_amount: String,
    outstanding: String,
    is_open: bool,
    agreed_at: Option<String>,
    recovered_at: Option<String>,
    #[sqlx(skip)]
    traceability_band: String,
    subcontractor_id: Option<Id>,
    contact_id: Option<Id>,
    ncr_id: Option<Id>,
    punch_item_id: Option<Id>,
    #[sqlx(skip)]
    validation_warnings: Vec<Finding>,
    #[serde(skip_serializing)]
    metadata: Stored<Record>,
}

// The share of the gross amount, kept between nothing and all of it, then two places.
macro_rules! chargeable {
    () => {
        "round(s.gross_amount * LEAST(GREATEST(s.chargeable_pct, 0), 1), 2)"
    };
}

use chargeable;

macro_rules! back_charges {
    ($rest:literal) => {
        concat!(
            "SELECT s.id, s.project_id, s.source_ref, s.responsible_party, s.description, s.basis, ",
            "s.gross_amount::text AS gross_amount, s.chargeable_pct::text AS chargeable_pct, ",
            crate::chargeable!(),
            "::text AS chargeable_amount, s.currency, s.status, s.recovered_amount::text AS recovered_amount, ",
            "(CASE WHEN s.status IN ('recovered', 'waived') THEN 0.00 ELSE round(GREATEST(",
            crate::chargeable!(),
            " - s.recovered_amount, 0), 2) END)::text AS outstanding, ",
            "s.status NOT IN ('recovered', 'waived') AS is_open, s.agreed_at, s.recovered_at, s.subcontractor_id, ",
            "s.contact_id, s.ncr_id, s.punch_item_id, s.metadata::text AS metadata ",
            "FROM oe_cost_recovery_back_charge s WHERE s.project_id = $1 ",
            $rest
        )
    };
}
use back_charges;

impl BackCharge {
    /// How well the charge can be proven, which a linked change has left in its fields.
    fn read_band(&mut self) -> Result<(), Stop> {
        self.traceability_band = match self.metadata.0.get("traceability_band") {
            None | Some(Value::Null) => String::new(),
            Some(Value::String(band)) => band.clone(),
            Some(Value::Number(number)) if number.as_i64() == Some(0) => String::new(),
            Some(Value::Number(number)) if number.is_i64() => number.to_string(),
            Some(_) => return Err(Stop::Forward("a stored value Python writes its own way")),
        };
        Ok(())
    }
}

async fn list_charges(ctx: Ctx, _: Principal) -> Outcome {
    let mut rows: Vec<BackCharge> = sqlx::query_as(back_charges!("ORDER BY s.created_at"))
        .bind(ctx.project()?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    for row in &mut rows {
        row.read_band()?;
    }
    Reply::json(&rows)
}

#[derive(Serialize, FromRow)]
struct Share {
    id: Id,
    back_charge_id: Id,
    project_id: Id,
    party: String,
    basis: String,
    share_pct: String,
    share_amount: String,
    currency: String,
}

const SHARES: &str = "SELECT s.id, s.back_charge_id, s.project_id, s.party, s.basis, s.share_pct::text AS share_pct, \
    s.share_amount::text AS share_amount, s.currency FROM oe_cost_recovery_apportionment s \
    WHERE s.project_id = $1 AND s.back_charge_id = $2 ORDER BY s.created_at";

#[derive(Serialize, FromRow)]
struct Apportionment {
    back_charge_id: Id,
    project_id: Id,
    currency: String,
    chargeable_amount: String,
    share_total: String,
    #[sqlx(skip)]
    is_apportioned: bool,
    #[sqlx(skip)]
    shares: Vec<Share>,
}

const APPORTIONED: &str = concat!(
    "SELECT s.id AS back_charge_id, s.project_id, s.currency, ",
    chargeable!(),
    "::text AS chargeable_amount, (SELECT COALESCE(round(sum(a.share_amount), 2), 0.00)::text ",
    "FROM oe_cost_recovery_apportionment a WHERE a.project_id = s.project_id AND a.back_charge_id = s.id) ",
    "AS share_total FROM oe_cost_recovery_back_charge s WHERE s.project_id = $1 AND s.id = $2"
);

async fn apportionment(ctx: Ctx, _: Principal) -> Outcome {
    let (project, id) = (ctx.project()?, ctx.id("back_charge_id")?);
    let row: Option<Apportionment> =
        sqlx::query_as(APPORTIONED).bind(project).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let mut row = row.ok_or(Stop::Forward("Python words this refusal"))?;
    row.shares = sqlx::query_as(SHARES).bind(project).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    row.is_apportioned = !row.shares.is_empty();
    Reply::json(&row)
}
