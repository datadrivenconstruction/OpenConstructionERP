//! Where a contract and a claim for more time stand: suspended, resumed, ended, closed with its final
//! account, and copied into another contract. Every refusal is left to Python, and so is signing a
//! draft, which asks the compliance packs.

use std::collections::HashMap;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update,
    Written,
    body::{flag, id, list, stripped},
    json, new_id,
    num::Num,
    projects,
    stored::{Id, Record, Stored, failed},
};
use serde_json::{Value, json};

use crate::{
    CONTRACT, payment,
    records::{Contract, EXTENSION, Extension, FINAL_ACCOUNT, FinalAccount},
    release_event,
    settle::{ACCOUNT_STATUSES, AMOUNTS, may_move, settled},
    write::{MISSING, amounted, choice, dated, locked, may_change, money, put, stored},
};

const CONTRACTS: &str = "oe_contracts_contract";
const EXTENSIONS: &str = "oe_contracts_eot_claim";
const ACCOUNTS: &str = "oe_contracts_final_account";
const POSITION: &str = "boq_position_id";

pub(crate) fn add(module: Module) -> Module {
    let may = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the contract",
    };
    module
        .write(
            "submit_eot_claim",
            Method::POST,
            "/api/v1/contracts/contracts/eot-claims/{eot_id}/submit",
            may("contracts.submit_eot"),
            State::On,
            |ctx, user, change| move_extension(ctx, user, change, "submitted"),
        )
        .write(
            "review_eot_claim",
            Method::POST,
            "/api/v1/contracts/contracts/eot-claims/{eot_id}/review",
            may("contracts.decide_eot"),
            State::On,
            |ctx, user, change| move_extension(ctx, user, change, "under_review"),
        )
        .write(
            "withdraw_eot_claim",
            Method::POST,
            "/api/v1/contracts/contracts/eot-claims/{eot_id}/withdraw",
            may("contracts.submit_eot"),
            State::On,
            |ctx, user, change| move_extension(ctx, user, change, "withdrawn"),
        )
        .write(
            "suspend_contract",
            Method::POST,
            "/api/v1/contracts/contracts/{contract_id}/suspend",
            may("contracts.update"),
            State::On,
            |ctx, user, change| move_contract(ctx, user, change, "suspended"),
        )
        .write(
            "resume_contract",
            Method::POST,
            "/api/v1/contracts/contracts/{contract_id}/resume",
            may("contracts.update"),
            State::On,
            |ctx, user, change| move_contract(ctx, user, change, "active"),
        )
        .write(
            "terminate_contract",
            Method::POST,
            "/api/v1/contracts/contracts/{contract_id}/terminate",
            may("contracts.terminate"),
            State::On,
            |ctx, user, change| move_contract(ctx, user, change, "terminated"),
        )
        .write_body(
            "close_contract",
            Method::POST,
            "/api/v1/contracts/contracts/{contract_id}/close",
            may("contracts.close"),
            State::On,
            close_contract,
        )
        .write_body(
            "clone_contract",
            Method::POST,
            "/api/v1/contracts/contracts/{contract_id}/clone",
            may("contracts.clone"),
            State::On,
            clone_contract,
        )
        .write_body(
            "split_subcontract",
            Method::POST,
            "/api/v1/contracts/contracts/{contract_id}/split",
            may("contracts.split"),
            State::On,
            split_subcontract,
        )
}

fn finish(change: Change, reply: Reply, events: Events) -> Written {
    change.done(reply, History::Silent("Python logs no activity for these moves"), events)
}

fn told(name: &'static str, object: String, data: Value) -> Events {
    Events::Send(vec![Event { name, source_module: "contracts", object, data }])
}

fn extension_may_move(from: &str, to: &str) -> bool {
    matches!(
        (from, to),
        ("draft", "submitted" | "withdrawn")
            | ("submitted", "under_review" | "withdrawn")
            | ("under_review", "withdrawn")
    )
}

async fn move_extension(ctx: Ctx, user: Principal, mut change: Change, to: &'static str) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, EXTENSIONS, "eot_id").await?;
    let row: Extension = stored(&mut change, EXTENSION, &id).await?;
    if !extension_may_move(&row.status, to) {
        return Err(MISSING);
    }
    let mut update = Update::new(EXTENSIONS);
    put(&mut update, "status", Some(to), "");
    update.run(&id, change.db()).await?;
    let row: Extension = stored(&mut change, EXTENSION, &id).await?;
    let events = if to == "submitted" {
        let data = json!({
            "eot_id": id,
            "contract_id": row.contract_id.0,
            "eot_number": row.eot_number,
            "days_claimed": row.days_claimed,
            "actor": user.id,
        });
        told("contracts.eot.submitted", format!("eot_claim:{id}"), data)
    } else {
        Events::Silent("Python publishes an event for a claim that is submitted alone")
    };
    let reply = Reply::json(&row)?;
    Ok(finish(change, reply, events))
}

/// The contract in the path, locked, if the user may open its project. Gives its id and its status.
async fn held(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, String), Stop> {
    let id = ctx.id("contract_id")?.to_owned();
    may_change(ctx, user, change, &id).await?;
    let status: Option<String> =
        sqlx::query_scalar("SELECT status FROM oe_contracts_contract WHERE id = $1 FOR UPDATE")
            .bind(&id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    Ok((id, status.ok_or(MISSING)?))
}

async fn contract(change: &mut Change, id: &str) -> Result<Reply, Stop> {
    let mut row: Contract = stored(change, CONTRACT, id).await?;
    release_event(&mut row)?;
    Reply::json(&row)
}

fn contract_may_move(from: &str, to: &str) -> bool {
    matches!(
        (from, to),
        ("draft" | "suspended", "active" | "terminated") | ("active", "suspended" | "completed" | "terminated")
    )
}

async fn move_contract(ctx: Ctx, user: Principal, mut change: Change, to: &'static str) -> Result<Written, Stop> {
    let (id, from) = held(&ctx, &user, &mut change).await?;
    if !contract_may_move(&from, to) {
        return Err(MISSING);
    }
    if from == "draft" && to == "active" {
        return Err(Stop::Forward("the compliance packs decide on signing a draft"));
    }
    let mut update = Update::new(CONTRACTS);
    put(&mut update, "status", Some(to), "");
    update.run(&id, change.db()).await?;
    let reply = contract(&mut change, &id).await?;
    if to == "active" {
        payment::catch_up(&mut change, &id).await?;
    }
    Ok(finish(change, reply, Events::Silent("and publishes no event")))
}

// The final account.

pub struct Close {
    contract: String,
    /// In the order of `AMOUNTS`.
    amounts: [Option<Num>; 5],
    signed_on: Option<String>,
    signed_by: Option<String>,
    status: String,
    notes: Option<String>,
}

impl Input for Close {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut amounts = [None; 5];
        for (slot, name) in amounts.iter_mut().zip(AMOUNTS) {
            *slot = fields.get(name, money)?.optional();
        }
        Ok(Self {
            contract: fields.get("contract_id", id)?.required()?,
            amounts,
            signed_on: fields.get("sign_off_date", dated)?.optional(),
            signed_by: fields.get("sign_off_by", stripped(0, 36))?.optional(),
            status: fields.get("status", choice(&ACCOUNT_STATUSES))?.or("draft".into())?,
            notes: fields.get("notes", stripped(0, 1_000_000))?.optional(),
        })
    }
}

#[derive(sqlx::FromRow)]
struct Account {
    id: Id,
    status: String,
    final_contract_value: Num,
    total_paid: Num,
    retention_held: Num,
    retention_released: Num,
    final_balance: Num,
    sign_off_date: Option<String>,
    sign_off_by: Option<String>,
    notes: Option<String>,
}

impl Account {
    fn amounts(&self) -> [Num; 5] {
        [self.final_contract_value, self.total_paid, self.retention_held, self.retention_released, self.final_balance]
    }
}

/// What a new account holds when nobody said otherwise.
async fn ledger(change: &mut Change, contract: &str, sent: [Option<Num>; 5]) -> Result<[Num; 5], Stop> {
    let [value, paid, Some(retained), Some(released), balance] = sent else {
        return Err(Stop::Forward("the retention engine says what was held and released"));
    };
    let (worth, settled): (Num, Num) = sqlx::query_as(
        "SELECT total_value::text, (SELECT coalesce(sum(c.net_due), 0)::text FROM oe_contracts_progress_claim c \
         WHERE c.contract_id = t.id AND c.status = 'paid') FROM oe_contracts_contract t WHERE t.id = $1",
    )
    .bind(contract)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    // `total_value or 0`: a zero of any scale is written as "0".
    let worth = if worth.is_zero() { Num::ZERO } else { worth };
    let (value, paid) = (value.unwrap_or(worth), paid.unwrap_or(settled));
    let balance = match balance {
        Some(balance) => balance,
        None => value.minus(paid)?,
    };
    Ok([value, paid, retained, released, balance])
}

/// `final_account_figures` of an account that is there already.
fn figures(sent: [Option<Num>; 5], there: [Num; 5]) -> Result<[Num; 5], Stop> {
    let mut figures = there;
    for (figure, sent) in figures.iter_mut().zip(sent) {
        *figure = sent.unwrap_or(*figure);
    }
    if sent[4].is_none() && (sent[0].is_some() || sent[1].is_some()) {
        figures[4] = figures[0].minus(figures[1])?;
    }
    Ok(figures)
}

async fn close_contract(ctx: Ctx, user: Principal, sent: Close, mut change: Change) -> Result<Written, Stop> {
    if sent.contract != ctx.id("contract_id")? {
        return Err(MISSING);
    }
    let (id, from) = held(&ctx, &user, &mut change).await?;
    let there: Option<Account> = sqlx::query_as(
        "SELECT id, status, final_contract_value::text AS final_contract_value, total_paid::text AS total_paid, \
         retention_held::text AS retention_held, retention_released::text AS retention_released, \
         final_balance::text AS final_balance, sign_off_date, sign_off_by, notes FROM oe_contracts_final_account WHERE contract_id = $1 LIMIT 1 FOR UPDATE",
    )
    .bind(&id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let row = match there {
        None => open_account(&mut change, &user, &id, sent).await?,
        Some(there) => restate(&mut change, &user, there, sent).await?,
    };
    if contract_may_move(&from, "completed") {
        let mut update = Update::new(CONTRACTS);
        put(&mut update, "status", Some("completed"), "");
        update.run(&id, change.db()).await?;
    }
    let data = json!({
        "contract_id": id,
        "final_balance": row.final_balance.0.to_string(),
        "final_contract_value": row.final_contract_value.0.to_string(),
        "actor": user.id,
    });
    let reply = Reply::json(&row)?;
    let events = told("contracts.contract.closed", format!("contract:{id}"), data);
    Ok(finish(change, reply, events))
}

async fn open_account(
    change: &mut Change,
    user: &Principal,
    contract: &str,
    sent: Close,
) -> Result<FinalAccount, Stop> {
    if !may_move("draft", &sent.status) {
        return Err(MISSING);
    }
    let figures = ledger(change, contract, sent.amounts).await?;
    let id = new_id();
    let mut insert = sqlx::query(
        "INSERT INTO oe_contracts_final_account (id, created_at, updated_at, contract_id, sign_off_date, sign_off_by, \
         status, notes, final_contract_value, total_paid, retention_held, retention_released, final_balance) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::numeric, $8::text::numeric, $9::text::numeric, \
         $10::text::numeric, $11::text::numeric FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(contract)
    .bind(sent.signed_on)
    .bind(sent.signed_by.filter(|by| !by.is_empty()).unwrap_or_else(|| user.id.clone()))
    .bind(sent.status)
    .bind(sent.notes);
    for figure in figures {
        insert = insert.bind(figure.to_string());
    }
    insert.execute(change.db()).await?;
    let mut row: FinalAccount = stored(change, FINAL_ACCOUNT, &id).await?;
    // Python answers with the new object, whose amounts keep the places they were given.
    let [value, paid, retained, released, balance] = figures;
    row.final_contract_value = amounted(value)?;
    row.total_paid = amounted(paid)?;
    row.retention_held = amounted(retained)?;
    row.retention_released = amounted(released)?;
    row.final_balance = amounted(balance)?;
    Ok(row)
}

async fn restate(change: &mut Change, user: &Principal, there: Account, sent: Close) -> Result<FinalAccount, Stop> {
    let known = there.amounts();
    let status = if there.status == "closed" && sent.status == "agreed" { "closed".to_owned() } else { sent.status };
    if !may_move(&there.status, &status) {
        return Err(MISSING);
    }
    let agreed = settled(&there.status);
    if agreed {
        for (sent, known) in sent.amounts.iter().zip(known) {
            if sent.is_some_and(|sent| !sent.compare(known).is_ok_and(std::cmp::Ordering::is_eq)) {
                return Err(MISSING);
            }
        }
    }
    let given = |text: Option<String>| text.filter(|text| !text.is_empty());
    let (mut signed_on, mut signed_by, mut notes) = (sent.signed_on, given(sent.signed_by), sent.notes);
    if agreed {
        signed_on = signed_on.or(there.sign_off_date);
        signed_by = signed_by.or(given(there.sign_off_by));
        notes = notes.or(there.notes);
    }
    let mut update = Update::new(ACCOUNTS);
    for (column, figure) in AMOUNTS.into_iter().zip(figures(sent.amounts, known)?) {
        put(&mut update, column, Some(figure.to_string()), "::text::numeric");
    }
    update.put("sign_off_date", signed_on, "");
    update.put("sign_off_by", Some(signed_by.unwrap_or_else(|| user.id.clone())), "");
    update.put("status", Some(status), "");
    update.put("notes", notes, "");
    update.run(&there.id.0, change.db()).await?;
    stored(change, FINAL_ACCOUNT, &there.id.0).await
}

// One contract made from another.

#[derive(sqlx::FromRow)]
struct Source {
    title: String,
    counterparty_type: String,
    project_id: Id,
    terms: Stored<Value>,
    metadata: Stored<Record>,
}

async fn source(change: &mut Change, id: &str) -> Result<Source, Stop> {
    sqlx::query_as(
        "SELECT title, counterparty_type, project_id, coalesce(terms::text, 'null') AS terms, \
         metadata::text AS metadata FROM oe_contracts_contract WHERE id = $1",
    )
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)
}

async fn free(change: &mut Change, code: &str) -> Result<(), Stop> {
    let taken: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_contracts_contract WHERE code = $1)")
        .bind(code)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    if taken { Err(MISSING) } else { Ok(()) }
}

#[derive(sqlx::FromRow)]
struct Line {
    id: Id,
    parent_line_id: Option<Id>,
    accounted: bool,
}

async fn lines(change: &mut Change, contract: &str) -> Result<Vec<Line>, Stop> {
    sqlx::query_as(
        "SELECT id, parent_line_id, cost_line_id IS NOT NULL AS accounted FROM oe_contracts_contract_line \
         WHERE contract_id = $1 ORDER BY order_index, code",
    )
    .bind(contract)
    .fetch_all(change.db())
    .await
    .map_err(failed)
}

/// Copy the lines without their parents. Gives the new id of each by the old one.
async fn copy_lines(change: &mut Change, lines: &[Line], into: &str) -> Result<HashMap<String, String>, Stop> {
    let mut copied = HashMap::new();
    for line in lines {
        let id = new_id();
        sqlx::query(
            "INSERT INTO oe_contracts_contract_line (id, created_at, updated_at, contract_id, code, description, \
             scope_section, line_type, unit, quantity, unit_rate, total_value, order_index, origin, metadata) \
             SELECT $1, t, t, $2, l.code, l.description, l.scope_section, l.line_type, l.unit, l.quantity, \
             l.unit_rate, l.total_value, l.order_index, 'original', l.metadata \
             FROM oe_contracts_contract_line l, clock_timestamp() t WHERE l.id = $3",
        )
        .bind(&id)
        .bind(into)
        .bind(&line.id.0)
        .execute(change.db())
        .await?;
        copied.insert(line.id.0.clone(), id);
    }
    Ok(copied)
}

async fn link_parents(change: &mut Change, lines: &[Line], copied: &HashMap<String, String>) -> Result<(), Stop> {
    for line in lines {
        let parent = line.parent_line_id.as_ref().and_then(|parent| copied.get(&parent.0));
        if let (Some(id), Some(parent)) = (copied.get(&line.id.0), parent) {
            sqlx::query(
                "UPDATE oe_contracts_contract_line SET parent_line_id = $2, updated_at = clock_timestamp() \
                 WHERE id = $1",
            )
            .bind(id)
            .bind(parent)
            .execute(change.db())
            .await?;
        }
    }
    Ok(())
}

#[derive(sqlx::FromRow)]
struct Share {
    id: Id,
    contract_line_id: Id,
    boq_position_id: Id,
    whole: bool,
}

/// `copy_allocations`: the copied lines keep the bill positions they cover.
async fn copy_breakdown(
    change: &mut Change,
    from: &str,
    into: &str,
    copied: &HashMap<String, String>,
) -> Result<(), Stop> {
    let old: Vec<&String> = copied.keys().collect();
    // Shares that lose a part to a line left behind are scaled up by Python.
    let short: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM (SELECT source_total, sum(abs(amount)) OVER same AS worth, \
         sum(share_percent) OVER same AS share FROM oe_contracts_sov_allocation \
         WHERE contract_id = $1 AND contract_line_id = ANY($2) WINDOW same AS (PARTITION BY boq_position_id)) t \
         WHERE CASE WHEN source_total <> 0 THEN worth > 0 AND worth < abs(source_total) \
         ELSE share > 0 AND share < 100 END)",
    )
    .bind(from)
    .bind(&old)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    if short {
        return Err(Stop::Forward("a bill position shared with a line that is not copied"));
    }
    let shares: Vec<Share> = sqlx::query_as(
        "SELECT id, contract_line_id, boq_position_id, share_percent = 100 AS whole FROM oe_contracts_sov_allocation \
         WHERE contract_id = $1 AND contract_line_id = ANY($2) ORDER BY source_ordinal, boq_position_id",
    )
    .bind(from)
    .bind(&old)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let mut covers: HashMap<&str, Vec<&Share>> = HashMap::new();
    for share in &shares {
        let line = copied.get(&share.contract_line_id.0).ok_or(MISSING)?;
        sqlx::query(
            "INSERT INTO oe_contracts_sov_allocation (id, created_at, updated_at, contract_id, contract_line_id, \
             boq_position_id, basis, share_percent, amount, source_total, source_currency, source_quantity, \
             source_unit, source_ordinal, source_version, created_by) \
             SELECT $1, t, t, $2, $3, a.boq_position_id, a.basis, a.share_percent, a.amount, a.source_total, \
             a.source_currency, a.source_quantity, a.source_unit, a.source_ordinal, a.source_version, a.created_by \
             FROM oe_contracts_sov_allocation a, clock_timestamp() t WHERE a.id = $4",
        )
        .bind(new_id())
        .bind(into)
        .bind(line)
        .bind(&share.id.0)
        .execute(change.db())
        .await?;
        covers.entry(line.as_str()).or_default().push(share);
    }
    // A line that covers one whole position carries the plain link too.
    for (line, shares) in covers {
        let [share] = shares.as_slice() else { continue };
        if !share.whole {
            continue;
        }
        let Stored(mut metadata): Stored<Record> =
            sqlx::query_scalar("SELECT metadata::text FROM oe_contracts_contract_line WHERE id = $1")
                .bind(line)
                .fetch_one(change.db())
                .await
                .map_err(failed)?;
        let link = Value::String(share.boq_position_id.0.clone());
        if metadata.get(POSITION) != Some(&link) {
            metadata.insert(POSITION.into(), link);
            let mut update = Update::new("oe_contracts_contract_line");
            put(&mut update, "metadata", Some(json::dumps(&Value::Object(metadata))), "::text::json");
            update.run(line, change.db()).await?;
        }
    }
    Ok(())
}

pub struct Copy {
    project: Option<String>,
    code: String,
    title: Option<String>,
    lines: bool,
    more: bool,
}

/// `new_title or …`.
fn title(fields: &Fields) -> Result<Option<String>, Stop> {
    Ok(fields.get("new_title", stripped(0, 500))?.optional().filter(|title| !title.is_empty()))
}

impl Input for Copy {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("target_project_id", id)?.optional(),
            code: fields.get("new_code", stripped(1, 80))?.required()?,
            title: title(fields)?,
            lines: fields.get("include_lines", flag)?.or(true)?,
            more: fields.get("copy_subconfigs", flag)?.or(true)?,
        })
    }
}

/// The retention, the fee, the shared savings and the damages. A contract has one fee and one share.
const SETTINGS: [&str; 4] = [
    "INSERT INTO oe_contracts_retention_schedule (id, created_at, updated_at, contract_id, accrual_rule, \
     release_rule, notes) SELECT gen_random_uuid()::text, t, t, $1, s.accrual_rule, s.release_rule, s.notes \
     FROM oe_contracts_retention_schedule s, clock_timestamp() t WHERE s.contract_id = $2",
    "INSERT INTO oe_contracts_fee_structure (id, created_at, updated_at, contract_id, fee_type, fee_percent, \
     fee_fixed_amount, sliding_scale, max_fee) SELECT gen_random_uuid()::text, t, t, $1, s.fee_type, s.fee_percent, \
     s.fee_fixed_amount, s.sliding_scale, s.max_fee \
     FROM oe_contracts_fee_structure s, clock_timestamp() t WHERE s.contract_id = $2 LIMIT 1",
    "INSERT INTO oe_contracts_gainshare_configuration (id, created_at, updated_at, contract_id, target_cost, gmp_cap, \
     savings_split_owner_pct, savings_split_contractor_pct, overrun_responsibility) \
     SELECT gen_random_uuid()::text, t, t, $1, s.target_cost, s.gmp_cap, s.savings_split_owner_pct, \
     s.savings_split_contractor_pct, s.overrun_responsibility \
     FROM oe_contracts_gainshare_configuration s, clock_timestamp() t WHERE s.contract_id = $2 LIMIT 1",
    "INSERT INTO oe_contracts_ld_clause (id, created_at, updated_at, contract_id, per_day_amount, currency, \
     max_amount, milestone_id, enforcement_status) SELECT gen_random_uuid()::text, t, t, $1, s.per_day_amount, \
     s.currency, s.max_amount, s.milestone_id, s.enforcement_status \
     FROM oe_contracts_ld_clause s, clock_timestamp() t WHERE s.contract_id = $2",
];

async fn clone_contract(ctx: Ctx, user: Principal, sent: Copy, mut change: Change) -> Result<Written, Stop> {
    let (from, _) = held(&ctx, &user, &mut change).await?;
    let source = source(&mut change, &from).await?;
    let project = sent.project.unwrap_or_else(|| source.project_id.0.clone());
    let at_home = project == source.project_id.0;
    if !at_home {
        projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    }
    free(&mut change, &sent.code).await?;
    let terms = match source.terms.0 {
        Value::Object(terms) => terms,
        Value::Null => Record::new(),
        _ => return Err(Stop::Forward("terms that are no record")),
    };
    let mut metadata = source.metadata.0;
    for log in ["retention_releases", "lien_waivers"] {
        metadata.shift_remove(log);
    }
    metadata.insert("cloned_from_contract_id".into(), Value::String(from.clone()));
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_contracts_contract (id, created_at, updated_at, code, title, contract_type, \
         counterparty_type, counterparty_id, project_id, start_date, end_date, total_value, currency, \
         retention_percent, retention_release_event, pay_when_paid, status, terms, template_code, template_version, \
         cost_line_id, tax_components, created_by, metadata) \
         SELECT $1, t, t, $2, $3, s.contract_type, s.counterparty_type, s.counterparty_id, $4, s.start_date, \
         s.end_date, s.total_value, s.currency, s.retention_percent, s.retention_release_event, false, 'draft', \
         $9::text::json, s.template_code, s.template_version, CASE WHEN $5 THEN s.cost_line_id END, \
         s.tax_components, $6, $7::text::json FROM oe_contracts_contract s, clock_timestamp() t WHERE s.id = $8",
    )
    .bind(&id)
    .bind(&sent.code)
    .bind(sent.title.unwrap_or_else(|| format!("{} (clone)", source.title)))
    .bind(&project)
    .bind(at_home)
    .bind(&user.id)
    .bind(json::dumps(&Value::Object(metadata)))
    .bind(&from)
    .bind(json::dumps(&Value::Object(terms)))
    .execute(change.db())
    .await?;
    if sent.lines {
        let lines = lines(&mut change, &from).await?;
        if at_home && lines.iter().any(|line| line.accounted) {
            return Err(Stop::Forward("the cost line split of a line is written by the cost model"));
        }
        let copied = copy_lines(&mut change, &lines, &id).await?;
        if at_home {
            copy_breakdown(&mut change, &from, &id, &copied).await?;
        }
        link_parents(&mut change, &lines, &copied).await?;
    }
    if sent.more {
        for sql in SETTINGS {
            sqlx::query(sql).bind(&id).bind(&from).execute(change.db()).await?;
        }
    }
    let data = json!({
        "source_contract_id": from,
        "clone_contract_id": id,
        "source_project_id": source.project_id.0,
        "dest_project_id": project,
        "actor": user.id,
    });
    let reply = contract(&mut change, &id).await?.created();
    let events = told("contracts.contract.cloned", format!("contract:{id}"), data);
    Ok(finish(change, reply, events))
}

pub struct Part {
    code: String,
    title: Option<String>,
    counterparty: Option<String>,
    lines: Vec<String>,
}

impl Input for Part {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("new_code", stripped(1, 80))?.required()?,
            title: title(fields)?,
            counterparty: fields.get("counterparty_id", id)?.optional(),
            lines: fields.get("line_ids", list(1, 2000, id))?.required()?,
        })
    }
}

async fn split_subcontract(ctx: Ctx, user: Principal, sent: Part, mut change: Change) -> Result<Written, Stop> {
    let (from, status) = held(&ctx, &user, &mut change).await?;
    let source = source(&mut change, &from).await?;
    if source.counterparty_type != "client" || !["draft", "active", "suspended"].contains(&status.as_str()) {
        return Err(MISSING);
    }
    free(&mut change, &sent.code).await?;
    let mut there: HashMap<String, Line> =
        lines(&mut change, &from).await?.into_iter().map(|line| (line.id.0.clone(), line)).collect();
    // In the order asked for, each one once.
    let mut chosen: Vec<Line> = Vec::new();
    for wanted in sent.lines {
        match there.remove(&wanted) {
            Some(line) => chosen.push(line),
            None if chosen.iter().any(|line| line.id.0 == wanted) => {}
            None => return Err(MISSING),
        }
    }
    let ids: Vec<&String> = chosen.iter().map(|line| &line.id.0).collect();
    let id = new_id();
    let metadata = json!({"split_from_contract_id": from});
    sqlx::query(
        "INSERT INTO oe_contracts_contract (id, created_at, updated_at, code, title, contract_type, \
         counterparty_type, counterparty_id, project_id, parent_contract_id, start_date, end_date, total_value, \
         currency, retention_percent, retention_release_event, pay_when_paid, status, terms, created_by, metadata) \
         SELECT $1, t, t, $2, $3, 'lump_sum', 'subcontractor', $4, s.project_id, s.id, s.start_date, s.end_date, \
         (SELECT sum(l.total_value) FROM oe_contracts_contract_line l WHERE l.id = ANY($5)), s.currency, \
         s.retention_percent, s.retention_release_event, false, 'draft', '{}'::json, $6, $7::text::json \
         FROM oe_contracts_contract s, clock_timestamp() t WHERE s.id = $8",
    )
    .bind(&id)
    .bind(&sent.code)
    .bind(sent.title.unwrap_or_else(|| format!("{} (subcontract)", source.title)))
    .bind(&sent.counterparty)
    .bind(&ids)
    .bind(&user.id)
    .bind(json::dumps(&metadata))
    .bind(&from)
    .execute(change.db())
    .await?;
    let copied = copy_lines(&mut change, &chosen, &id).await?;
    copy_breakdown(&mut change, &from, &id, &copied).await?;
    link_parents(&mut change, &chosen, &copied).await?;
    let data = json!({
        "source_contract_id": from,
        "subcontract_id": id,
        "project_id": source.project_id.0,
        "actor": user.id,
    });
    let reply = contract(&mut change, &id).await?.created();
    let events = told("contracts.contract.split", format!("contract:{id}"), data);
    Ok(finish(change, reply, events))
}

#[cfg(test)]
mod tests {
    use oe_core::num::Num;

    use super::{contract_may_move, extension_may_move, figures};

    fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    #[test]
    fn moves() {
        assert!(contract_may_move("suspended", "active"));
        assert!(!contract_may_move("suspended", "completed"));
        assert!(!contract_may_move("terminated", "active"));
        assert!(extension_may_move("under_review", "withdrawn"));
        assert!(!extension_may_move("draft", "under_review"));
    }

    #[test]
    fn the_balance_follows_what_was_restated() {
        let there = ["100.0000", "40.0000", "5.0000", "1.0000", "7.0000"].map(num);
        let kept = figures([None; 5], there).unwrap();
        assert_eq!(kept[4].to_string(), "7.0000");
        let paid = figures([None, Some(num("30.5")), None, None, None], there).unwrap();
        assert_eq!(paid[4].to_string(), "69.5000");
        let stated = figures([Some(num("90")), None, None, None, Some(num("1"))], there).unwrap();
        assert_eq!(stated[4].to_string(), "1");
    }
}
