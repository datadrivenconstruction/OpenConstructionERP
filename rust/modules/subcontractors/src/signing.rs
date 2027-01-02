//! A subcontract drawn up, changed and signed: `create_agreement` and `update_agreement`.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Refusal, Reply, State, Stop, Update, Written,
    body::{decimal, flag, id, one_of, stripped},
    finance::budget_sync,
    new_id,
    num::Num,
    stored::failed,
};
use serde_json::{Value, json};
use sqlx::PgConnection;

use crate::{
    Agreement, agreements, certified,
    changes::money_of,
    eligibility::may_bill,
    judge, of_agreement, of_project,
    write::{date, done, filled, money},
};

const SHARED: Access = Access::NoProject {
    permission: Some("subcontractors.update"),
    reason: "the handler checks the project of the subcontract",
};

pub(crate) fn routes(module: Module) -> Module {
    module
        .write_body(
            "create_agreement",
            Method::POST,
            "/api/v1/subcontractors/agreements/",
            Access::NoProject {
                permission: Some("subcontractors.create"),
                reason: "the handler checks the project the body names",
            },
            State::On,
            create,
        )
        .write_body(
            "update_agreement",
            Method::PATCH,
            "/api/v1/subcontractors/agreements/{agreement_id}",
            SHARED,
            State::On,
            update,
        )
}

/// `_validate_currency`: nothing, or three letters.
fn currency(value: &Value) -> Option<String> {
    let code = stripped(0, 3)(value)?;
    let plain = code.is_empty() || code.len() == 3 && code.bytes().all(|letter| letter.is_ascii_alphabetic());
    plain.then(|| code.to_ascii_uppercase())
}

fn retention(value: &Value) -> Option<Num> {
    let most = Num::new(100, 0);
    decimal(5, 2)(value).filter(|rate| !rate.is_negative() && rate.compare(most).is_ok_and(|order| order.is_le()))
}

/// Free text without the blanks around it.
fn notes(value: &Value) -> Option<String> {
    stripped(0, usize::MAX)(value)
}

fn refused(status: StatusCode, code: &str, message: &str) -> Stop {
    Refusal::new(status, json!({"code": code, "message": message})).into()
}

/// The records an agreement points at. Each has to be one of its own project.
struct Links<'a> {
    prime: Option<&'a str>,
    contract: Option<&'a str>,
    budget: Option<&'a str>,
}

impl Links<'_> {
    async fn check(&self, db: &mut PgConnection, project: &str) -> Result<(), Stop> {
        const WRONG: StatusCode = StatusCode::UNPROCESSABLE_ENTITY;
        if let Some(prime) = self.prime {
            match counterparty(db, prime, project).await?.as_deref() {
                Some("client") => {}
                Some(_) => {
                    let message = "The prime contract must be the contract with the client, not another subcontract.";
                    return Err(refused(WRONG, "prime_contract_not_client", message));
                }
                None => {
                    let message = "The prime contract must be a contract on the same project as the agreement.";
                    return Err(refused(WRONG, "prime_contract_not_on_project", message));
                }
            }
        }
        if let Some(contract) = self.contract {
            match counterparty(db, contract, project).await?.as_deref() {
                Some("subcontractor") => {}
                Some(_) => {
                    let message = "The linked contract must be a subcontract, not the contract with the client.";
                    return Err(refused(WRONG, "linked_contract_not_subcontract", message));
                }
                None => {
                    let message = "The linked contract must be a contract on the same project as the agreement.";
                    return Err(refused(WRONG, "subcontract_not_on_project", message));
                }
            }
            let taken: bool =
                sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_subcontractors_agreement WHERE contract_id = $1)")
                    .bind(contract)
                    .fetch_one(&mut *db)
                    .await?;
            if taken {
                let message = "That contract is already linked to another subcontract agreement.";
                return Err(refused(StatusCode::CONFLICT, "subcontract_already_linked", message));
            }
        }
        if let Some(line) = self.budget {
            let there: bool = sqlx::query_scalar(
                "SELECT EXISTS (SELECT 1 FROM oe_costmodel_budget_line WHERE id = $1 AND project_id = $2)",
            )
            .bind(line)
            .bind(project)
            .fetch_one(&mut *db)
            .await?;
            if !there {
                let message = "The budget line must be a budget line on the same project as the agreement.";
                return Err(refused(WRONG, "budget_line_not_on_project", message));
            }
        }
        Ok(())
    }
}

/// Whom a contract of the project is with. The row stays locked, so that two agreements cannot take it at once.
async fn counterparty(db: &mut PgConnection, contract: &str, project: &str) -> Result<Option<String>, Stop> {
    Ok(sqlx::query_scalar(
        "SELECT COALESCE(counterparty_type, '') FROM oe_contracts_contract WHERE id = $1 AND project_id = $2 \
         FOR NO KEY UPDATE",
    )
    .bind(contract)
    .bind(project)
    .fetch_optional(db)
    .await?)
}

async fn stored(change: &mut Change, id: &str) -> Result<Agreement, Stop> {
    let mut row: Agreement = sqlx::query_as(agreements!("WHERE a.id = $1 AND $2::text IS NULL"))
        .bind(id)
        .bind(None::<String>)
        .bind(None::<String>)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    row.hakedis_available = certified(&row)?;
    Ok(row)
}

pub struct NewAgreement {
    firm: String,
    project: String,
    title: String,
    total: Option<Num>,
    currency: String,
    start: Option<String>,
    end: Option<String>,
    retention: Num,
    release: Option<String>,
    waiver: bool,
    prime: Option<String>,
    contract: Option<String>,
    budget: Option<String>,
    notes: Option<String>,
}

impl Input for NewAgreement {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let retention = fields.get("retention_percent", retention)?.optional();
        Ok(Self {
            firm: fields.get("subcontractor_id", id)?.required()?,
            project: fields.get("project_id", id)?.required()?,
            title: fields.get("title", stripped(1, 500))?.required()?,
            total: filled(fields.get("total_value", money)?.sent())?,
            currency: fields.get("currency", currency)?.or(String::new())?,
            start: fields.get("start_date", date)?.optional(),
            end: fields.get("end_date", date)?.optional(),
            retention: retention.ok_or(Stop::Forward("the usual retention of the country, which Python keeps"))?,
            release: fields.get("retention_release_event", stripped(0, 120))?.optional(),
            waiver: fields.get("requires_lien_waiver", flag)?.or(false)?,
            prime: fields.get("prime_contract_id", id)?.optional(),
            contract: fields.get("contract_id", id)?.optional(),
            budget: fields.get("budget_line_id", id)?.optional(),
            notes: fields.get("notes", notes)?.optional(),
        })
    }
}

async fn create(ctx: Ctx, user: Principal, new: NewAgreement, mut change: Change) -> Result<Written, Stop> {
    of_project(&ctx, &user, &new.project).await?;
    let firm = sqlx::query("SELECT id FROM oe_subcontractors_subcontractor WHERE id = $1 FOR KEY SHARE")
        .bind(&new.firm)
        .fetch_optional(change.db())
        .await?;
    if firm.is_none() {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Subcontractor not found").into());
    }
    let (prime, contract, budget) = (new.prime.as_deref(), new.contract.as_deref(), new.budget.as_deref());
    Links { prime, contract, budget }.check(change.db(), &new.project).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_subcontractors_agreement (id, created_at, updated_at, subcontractor_id, project_id, title, \
         total_value, currency, start_date, end_date, retention_percent, retention_release_event, \
         requires_lien_waiver, prime_contract_id, contract_id, budget_line_id, status, notes, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6, $7::text::date, $8::text::date, $9::text::numeric, $10, \
         $11, $12, $13, $14, 'draft', $15, $16, '{}'::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.firm)
    .bind(&new.project)
    .bind(&new.title)
    .bind(new.total.unwrap_or(Num::ZERO).to_string())
    .bind(&new.currency)
    .bind(&new.start)
    .bind(&new.end)
    .bind(new.retention.to_string())
    .bind(&new.release)
    .bind(new.waiver)
    .bind(&new.prime)
    .bind(&new.contract)
    .bind(&new.budget)
    .bind(&new.notes)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let mut row = stored(&mut change, &id).await?;
    // The rate is answered as it was sent, not as the column holds it.
    row.retention_percent = money_of(&mut change, &new.retention.to_string()).await?;
    if new.total.is_none() {
        // Python answers with the default as it is written, not as the column holds it.
        row.total_value = money_of(&mut change, "0").await?;
    }
    let reply = Reply::json(&row)?.created();
    done(change, reply)
}

pub struct AgreementSets {
    title: Option<String>,
    total: Option<Num>,
    currency: Option<String>,
    start: Option<Option<String>>,
    end: Option<Option<String>>,
    retention: Option<Num>,
    release: Option<Option<String>>,
    waiver: Option<bool>,
    prime: Option<Option<String>>,
    contract: Option<Option<String>>,
    budget: Option<Option<String>>,
    status: Option<String>,
    notes: Option<Option<String>>,
}

impl Input for AgreementSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            title: filled(fields.get("title", stripped(1, 500))?.sent())?,
            total: filled(fields.get("total_value", money)?.sent())?,
            currency: filled(fields.get("currency", currency)?.sent())?,
            start: fields.get("start_date", date)?.sent(),
            end: fields.get("end_date", date)?.sent(),
            retention: filled(fields.get("retention_percent", retention)?.sent())?,
            release: fields.get("retention_release_event", stripped(0, 120))?.sent(),
            waiver: filled(fields.get("requires_lien_waiver", flag)?.sent())?,
            prime: fields.get("prime_contract_id", id)?.sent(),
            contract: fields.get("contract_id", id)?.sent(),
            budget: fields.get("budget_line_id", id)?.sent(),
            status: filled(fields.get("status", one_of(&["draft", "active", "completed", "terminated"]))?.sent())?,
            notes: fields.get("notes", notes)?.sent(),
        })
    }
}

async fn update(ctx: Ctx, user: Principal, new: AgreementSets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("agreement_id")?;
    of_agreement(&ctx, &user, id).await?;
    let held: Option<(String, String, String, Option<String>)> = sqlx::query_as(
        "SELECT project_id, subcontractor_id, status, contract_id FROM oe_subcontractors_agreement \
          WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let (project, firm, status, linked) = held.ok_or(Stop::Forward("Python translates this refusal"))?;
    let signing = new.status.as_deref() == Some("active");
    if let Some(to) = new.status.as_deref() {
        let open = matches!((status.as_str(), to), ("draft", "active") | ("draft" | "active", "terminated"))
            || (status.as_str(), to) == ("active", "completed");
        if !open {
            let detail = format!("Invalid agreement transition: {status} -> {to}");
            return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
        }
    }
    if signing {
        // A draft can be drawn up while the firm is still being vetted, but it cannot go live.
        may_bill(&ctx, &firm).await?;
        let asked = crate::asked(&ctx).await?;
        if asked.blocks {
            let held = judge::held(&ctx, id).await?;
            let gaps = judge::gaps(&asked, &held);
            if !gaps.is_empty() {
                let gaps: Vec<Value> = gaps.iter().map(|(role, state)| json!({"role": role, "state": state})).collect();
                let detail = json!({"code": "required_documents_missing", "operation": "activate", "gaps": gaps});
                return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
            }
        }
    }
    let contract = new.contract.as_ref().and_then(Option::as_deref);
    let contract = contract.filter(|contract| Some(*contract) != linked.as_deref());
    let prime = new.prime.as_ref().and_then(Option::as_deref);
    let budget = new.budget.as_ref().and_then(Option::as_deref);
    Links { prime, contract, budget }.check(change.db(), &project).await?;
    let linking = contract.is_some();
    sets(new).run(id, change.db()).await?;
    if signing || linking {
        // Signing agrees the spend, and a linked contract makes the pair one subcontract: both move the budget.
        budget_sync::sync(change.db(), &project).await?;
    }
    let reply = Reply::json(&stored(&mut change, id).await?)?;
    done(change, reply)
}

fn sets(new: AgreementSets) -> Update {
    let mut update = Update::new("oe_subcontractors_agreement");
    if let Some(value) = new.title {
        update.put("title", value, "");
    }
    if let Some(value) = new.total {
        update.put("total_value", value.to_string(), "::text::numeric");
    }
    if let Some(value) = new.currency {
        update.put("currency", value, "");
    }
    if let Some(value) = new.start {
        update.put("start_date", value, "::text::date");
    }
    if let Some(value) = new.end {
        update.put("end_date", value, "::text::date");
    }
    if let Some(value) = new.retention {
        update.put("retention_percent", value.to_string(), "::text::numeric");
    }
    if let Some(value) = new.waiver {
        update.put("requires_lien_waiver", value, "");
    }
    if let Some(value) = new.status {
        update.put("status", value, "");
    }
    for (column, value) in [
        ("retention_release_event", new.release),
        ("prime_contract_id", new.prime),
        ("contract_id", new.contract),
        ("budget_line_id", new.budget),
        ("notes", new.notes),
    ] {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    update
}
