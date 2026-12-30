//! Where the work of a subcontract sits in the schedule of values of the client contract.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Refusal, Reply, State, Stop, Update, Written,
    body::{amount, decimal, id, one_of, stripped},
    num::Num,
    stored::failed,
};
use serde_json::json;

use crate::{
    of_agreement, of_payment,
    records::{Line, WorkPackage, line, work_package},
    write::{done, filled, missing, money},
};

const UPDATE: &str = "subcontractors.update";

pub(crate) fn routes(module: Module) -> Module {
    let of = || Access::NoProject { permission: Some(UPDATE), reason: "the handler checks the subcontract" };
    module
        .write_body(
            "update_work_package",
            Method::PATCH,
            "/api/v1/subcontractors/work-packages/{wp_id}",
            of(),
            State::On,
            update_work_package,
        )
        .write_body(
            "update_payment_application_line",
            Method::PATCH,
            "/api/v1/subcontractors/payment-application-lines/{line_id}",
            of(),
            State::On,
            update_line,
        )
}

/// The refusal of a claim that can no longer change.
fn locked(status: &str, detail: String) -> Stop {
    let detail = json!({"code": "claim_not_editable", "message": detail, "claim_status": status});
    Refusal::new(StatusCode::CONFLICT, detail).into()
}

fn unprocessable(code: &str, message: &str) -> Stop {
    Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, json!({"code": code, "message": message})).into()
}

/// The line has to exist and sit on the client contract of the agreement's project.
async fn assert_contract_line(change: &mut Change, line: &str, agreement: &str) -> Result<(), Stop> {
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_subcontractors_agreement WHERE id = $1")
            .bind(agreement)
            .fetch_optional(change.db())
            .await?;
    let Some(project) = project else { return Ok(()) };
    let contract: Option<String> =
        sqlx::query_scalar("SELECT contract_id FROM oe_contracts_contract_line WHERE id = $1")
            .bind(line)
            .fetch_optional(change.db())
            .await?;
    let Some(contract) = contract else {
        return Err(unprocessable("contract_line_not_found", "The schedule-of-values line does not exist."));
    };
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, counterparty_type FROM oe_contracts_contract WHERE id = $1")
            .bind(&contract)
            .fetch_optional(change.db())
            .await?;
    let Some((_, party)) = found.filter(|(of, _)| *of == project) else {
        return Err(unprocessable(
            "prime_contract_not_on_project",
            "The prime contract must be a contract on the same project as the agreement.",
        ));
    };
    if party != "client" {
        return Err(unprocessable(
            "prime_contract_not_client",
            "The prime contract must be the contract with the client, not another subcontract.",
        ));
    }
    Ok(())
}

pub struct PackageSets {
    name: Option<String>,
    scope: Option<Option<String>>,
    value: Option<Num>,
    completion: Option<Num>,
    status: Option<String>,
    contract_line: Option<Option<String>>,
}

/// From 0 to 100, both as sent and as rounded. The rest is Python's.
fn percent(value: &serde_json::Value) -> Option<Num> {
    let within = |number: &Num| {
        !number.is_negative() && number.compare(Num::HUNDRED).is_ok_and(std::cmp::Ordering::is_le)
    };
    amount(value).filter(within).and_then(|_| decimal(5, 2)(value)).filter(within)
}

impl Input for PackageSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: filled(fields.get("name", stripped(1, 500))?.sent())?,
            scope: fields.get("scope", stripped(0, usize::MAX))?.sent(),
            value: filled(fields.get("planned_value", money)?.sent())?,
            completion: filled(fields.get("completion_percent", percent)?.sent())?,
            status: filled(fields.get("status", one_of(&["planned", "in_progress", "completed"]))?.sent())?,
            contract_line: fields.get("contract_line_id", id)?.sent(),
        })
    }
}

async fn update_work_package(
    ctx: Ctx,
    user: Principal,
    new: PackageSets,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("wp_id")?;
    let agreement: Option<String> =
        sqlx::query_scalar("SELECT agreement_id FROM oe_subcontractors_work_package WHERE id = $1")
            .bind(id)
            .fetch_optional(&ctx.pool)
            .await?;
    if let Some(agreement) = &agreement {
        of_agreement(&ctx, &user, agreement).await?;
    }
    let held: Option<(String, Option<String>)> = sqlx::query_as(
        "SELECT agreement_id, contract_line_id FROM oe_subcontractors_work_package WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let Some((agreement, mapped)) = held else { return Err(missing("Work package not found")) };
    if new.contract_line.as_ref().is_some_and(|sent| *sent != mapped) {
        // Only the lines that follow the package's mapping are moved by it.
        let billed: Option<String> = sqlx::query_scalar(
            "SELECT c.status FROM oe_subcontractors_payment_application_line l \
             JOIN oe_subcontractors_payment_application p ON p.id = l.payment_application_id \
             JOIN oe_contracts_progress_claim c ON c.id = p.progress_claim_id \
             WHERE l.work_package_id = $1 AND l.contract_line_id IS NULL AND c.status NOT IN ('draft', 'submitted') \
             ORDER BY c.id::text LIMIT 1",
        )
        .bind(id)
        .fetch_optional(change.db())
        .await?;
        if let Some(status) = billed {
            let detail = format!(
                "The work package is billed on a claim that is '{status}', \
                 so its schedule-of-values line can no longer change."
            );
            return Err(locked(&status, detail));
        }
    }
    if let Some(Some(line)) = &new.contract_line {
        assert_contract_line(&mut change, line, &agreement).await?;
    }
    let mut update = Update::new("oe_subcontractors_work_package");
    if let Some(value) = new.name {
        update.put("name", value, "");
    }
    if let Some(value) = new.scope {
        update.put("scope", value, "");
    }
    if let Some(value) = new.value {
        update.put("planned_value", value.to_string(), "::text::numeric");
    }
    if let Some(value) = new.completion {
        update.put("completion_percent", value.to_string(), "::text::numeric");
    }
    if let Some(value) = new.status {
        update.put("status", value, "");
    }
    if let Some(value) = new.contract_line {
        update.put("contract_line_id", value, "");
    }
    update.run(id, change.db()).await?;
    let row: WorkPackage =
        sqlx::query_as(concat!("SELECT ", work_package!(), "FROM oe_subcontractors_work_package t WHERE t.id = $1"))
            .bind(id)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    let reply = Reply::json(&row)?;
    done(change, reply)
}

pub struct LineSets {
    contract_line: Option<Option<String>>,
}

impl Input for LineSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { contract_line: fields.get("contract_line_id", id)?.sent() })
    }
}

async fn update_line(ctx: Ctx, user: Principal, new: LineSets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("line_id")?;
    let payment: Option<String> = sqlx::query_scalar(
        "SELECT payment_application_id FROM oe_subcontractors_payment_application_line WHERE id = $1",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await?;
    let Some(payment) = payment else { return Err(missing("Payment application line not found")) };
    let agreement = of_payment(&ctx, &user, &payment).await?;
    sqlx::query("SELECT id FROM oe_subcontractors_payment_application_line WHERE id = $1 FOR UPDATE")
        .bind(id)
        .execute(change.db())
        .await?;
    let claim: Option<String> = sqlx::query_scalar(
        "SELECT c.status FROM oe_subcontractors_payment_application p \
         JOIN oe_contracts_progress_claim c ON c.id = p.progress_claim_id WHERE p.id = $1",
    )
    .bind(&payment)
    .fetch_optional(change.db())
    .await?;
    if let Some(status) = claim.filter(|status| !matches!(status.as_str(), "draft" | "submitted")) {
        let detail = format!("The line is billed on a claim that is '{status}' and can no longer change.");
        return Err(locked(&status, detail));
    }
    if let (Some(Some(line)), Some(agreement)) = (&new.contract_line, &agreement) {
        assert_contract_line(&mut change, line, agreement).await?;
    }
    let mut update = Update::new("oe_subcontractors_payment_application_line");
    if let Some(value) = new.contract_line {
        update.put("contract_line_id", value, "");
    }
    update.run(id, change.db()).await?;
    let row: Line = sqlx::query_as(concat!(
        "SELECT ",
        line!(),
        "FROM oe_subcontractors_payment_application_line t WHERE t.id = $1"
    ))
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&row)?;
    done(change, reply)
}
