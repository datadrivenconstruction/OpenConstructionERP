//! The budget ledger: transfers between cost lines and owner-approved budget modifications.
//! A write that breaks a rule of the set `budget_ledger` is Python's to word.

use std::collections::{BTreeMap, HashMap, HashSet};

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Outcome, Principal, Refusal, Reply, Stop, Written,
    body::{amount, id, list, text},
    moment, new_id,
    num::{Num, Plain},
    stored::failed,
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::{FromRow, PgConnection};

use crate::making::{fx, in_base};

const ZERO: Num = Num::new(0, 0);

fn refused(status: StatusCode, code: &str, message: &str) -> Stop {
    let detail = json!({ "code": format!("budget_ledger_{code}"), "message": message, "params": {} });
    Refusal::new(status, detail).into()
}

fn broken() -> Stop {
    Stop::Forward("a budget change that a rule refuses")
}

fn add(sums: &mut HashMap<String, Num>, key: &str, value: Num) -> Result<(), Stop> {
    let sum = sums.entry(key.to_owned()).or_insert(ZERO);
    *sum = sum.plus(value)?;
    Ok(())
}

fn of(sums: &HashMap<String, Num>, key: &str) -> Num {
    sums.get(key).copied().unwrap_or(ZERO)
}

fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("an amount that is no number"))
}

// ── The money of the cost lines ─────────────────────────────────────────

struct Money {
    base: String,
    planned: HashMap<String, Num>,
    committed: HashMap<String, Num>,
}

#[derive(FromRow)]
struct Bound {
    line: String,
    amount: Option<String>,
    currency: Option<String>,
    split: bool,
    awarded: bool,
    ended: bool,
}

const AWARDED: &str = "COALESCE(NULLIF(trim(h.metadata::jsonb->>'tender_package_id'), ''), \
    NULLIF(trim(h.metadata::jsonb->>'bid_package_id'), '')) IS NOT NULL";

/// `committed_by_cost_line`. A split row, a terminated contract and one award seen in an order and
/// in a contract are Python's.
async fn committed(
    db: &mut PgConnection,
    project: &str,
    base: &str,
    rates: &HashMap<String, String>,
) -> Result<HashMap<String, Num>, Stop> {
    let orders = format!(
        "SELECT i.cost_line_id::text AS line, i.amount::text AS amount, h.currency_code AS currency, \
         EXISTS (SELECT 1 FROM oe_costmodel_line_allocation a WHERE a.source_type = 'po_item' \
         AND a.source_id::text = i.id::text) AS split, {AWARDED} AS awarded, false AS ended \
         FROM oe_procurement_po_item i JOIN oe_procurement_po h ON h.id = i.po_id WHERE h.project_id = $1 \
         AND h.status IN ('issued', 'partially_received', 'completed') AND i.cost_line_id IS NOT NULL"
    );
    let contracts = format!(
        "SELECT i.cost_line_id::text AS line, i.total_value::text AS amount, h.currency AS currency, \
         EXISTS (SELECT 1 FROM oe_costmodel_line_allocation a WHERE a.source_type = 'contract_line' \
         AND a.source_id::text = i.id::text) AS split, {AWARDED} AS awarded, \
         lower(trim(h.status)) = 'terminated' AS ended FROM oe_contracts_contract_line i \
         JOIN oe_contracts_contract h ON h.id = i.contract_id WHERE h.project_id = $1 \
         AND h.counterparty_type = 'subcontractor' AND i.cost_line_id IS NOT NULL \
         AND h.status NOT IN ('draft', 'cancelled', 'void')"
    );
    let mut sums = HashMap::new();
    let mut awarded = HashSet::new();
    for (sql, contract) in [(orders, false), (contracts, true)] {
        let rows: Vec<Bound> =
            sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(project).fetch_all(&mut *db).await.map_err(failed)?;
        for row in rows {
            if row.split || row.ended || contract && row.awarded && awarded.contains(&row.line) {
                return Err(Stop::Forward("a commitment Python counts its own way"));
            }
            if !contract && row.awarded {
                awarded.insert(row.line.clone());
            }
            let currency = py_strip(row.currency.as_deref().unwrap_or("")).to_uppercase();
            let value = in_base(row.amount.as_deref().unwrap_or("0"), &currency, base, rates)?;
            add(&mut sums, &row.line, value)?;
        }
    }
    Ok(sums)
}

/// The planned budget of each cost line in the base currency, and what is committed on it.
async fn money(db: &mut PgConnection, project: &str) -> Result<Money, Stop> {
    let (base, rates) = fx(db, project).await?;
    let rows: Vec<(String, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT cost_line_id::text, planned_amount::text, currency FROM oe_costmodel_budget_line \
         WHERE project_id = $1 AND cost_line_id IS NOT NULL",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let mut planned = HashMap::new();
    for (line, raw, currency) in rows {
        let currency = py_strip(currency.as_deref().unwrap_or("")).to_uppercase();
        add(&mut planned, &line, in_base(raw.as_deref().unwrap_or(""), &currency, &base, &rates)?)?;
    }
    let committed = committed(db, project, &base, &rates).await?;
    Ok(Money { base, planned, committed })
}

async fn codes(db: &mut PgConnection, project: &str) -> Result<HashMap<String, String>, Stop> {
    let rows: Vec<(String, String)> =
        sqlx::query_as("SELECT id::text, code FROM oe_costmodel_cost_line WHERE project_id = $1")
            .bind(project)
            .fetch_all(db)
            .await
            .map_err(failed)?;
    Ok(rows.into_iter().collect())
}

/// `approved_budget_delta`.
async fn approved(db: &mut PgConnection, project: &str, sums: &mut HashMap<String, Num>) -> Result<(), Stop> {
    let rows: Vec<(String, String)> = sqlx::query_as(
        "SELECT g.cost_line_id::text, g.amount::text FROM oe_costmodel_budget_transfer_leg g \
         JOIN oe_costmodel_budget_transfer t ON t.id = g.transfer_id WHERE t.project_id = $1 \
         AND t.status = 'approved' UNION ALL SELECT cost_line_id::text, amount::text \
         FROM oe_costmodel_budget_modification WHERE project_id = $1 AND status = 'approved'",
    )
    .bind(project)
    .fetch_all(db)
    .await
    .map_err(failed)?;
    for (line, value) in rows {
        add(sums, &line, number(&value)?)?;
    }
    Ok(())
}

/// The rules over the legs of a change: every line is of the project, a transfer nets to zero and
/// no reduction leaves a line below what is committed on it.
async fn judged(change: &mut Change, project: &str, legs: &[(String, Num)], transfer: bool) -> Result<(), Stop> {
    let mut money = money(change.db(), project).await?;
    approved(change.db(), project, &mut money.planned).await?;
    let codes = codes(change.db(), project).await?;
    if legs.iter().any(|(line, _)| !codes.contains_key(line)) {
        return Err(refused(StatusCode::NOT_FOUND, "cost_line_not_found", "Cost line not found in this project"));
    }
    if transfer {
        let mut total = ZERO;
        let mut lines = HashSet::new();
        for (line, value) in legs {
            total = total.plus(*value)?;
            if value.is_zero() || !lines.insert(line) {
                return Err(broken());
            }
        }
        if legs.len() < 2 || !total.is_zero() {
            return Err(broken());
        }
    }
    for (line, value) in legs {
        let after = of(&money.planned, line).plus(*value)?;
        if value.is_negative() && after.compare(of(&money.committed, line))?.is_lt() {
            return Err(broken());
        }
    }
    Ok(())
}

// ── Rows as the answers show them ───────────────────────────────────────

const TRANSFER: &str = concat!(
    "SELECT id::text AS id, project_id::text AS project, code, status, reason, requested_by::text AS requested_by, ",
    moment!("submitted_at"),
    " AS submitted_at, decided_by::text AS decided_by, ",
    moment!("decided_at"),
    " AS decided_at, decision_note, ",
    moment!("created_at"),
    " AS created_at, NULL::text AS line, NULL::text AS amount, '' AS approval_ref ",
    "FROM oe_costmodel_budget_transfer"
);

const MODIFICATION: &str = concat!(
    "SELECT id::text AS id, project_id::text AS project, code, status, reason, requested_by::text AS requested_by, ",
    moment!("submitted_at"),
    " AS submitted_at, decided_by::text AS decided_by, ",
    moment!("decided_at"),
    " AS decided_at, decision_note, ",
    moment!("created_at"),
    " AS created_at, cost_line_id::text AS line, amount::text AS amount, approval_ref ",
    "FROM oe_costmodel_budget_modification"
);

#[derive(FromRow)]
struct Entry {
    id: String,
    project: String,
    code: String,
    status: String,
    reason: String,
    requested_by: Option<String>,
    submitted_at: Option<String>,
    decided_by: Option<String>,
    decided_at: Option<String>,
    decision_note: String,
    created_at: Option<String>,
    line: Option<String>,
    amount: Option<String>,
    approval_ref: String,
}

#[derive(Serialize, Clone)]
struct Leg {
    cost_line_id: String,
    code: String,
    amount: Plain,
}

#[derive(Serialize)]
struct Transfer {
    id: String,
    code: String,
    status: String,
    reason: String,
    legs: Vec<Leg>,
    moved: Plain,
    requested_by: Option<String>,
    submitted_at: Option<String>,
    decided_by: Option<String>,
    decided_at: Option<String>,
    decision_note: String,
    created_at: Option<String>,
}

#[derive(Serialize)]
struct Modification {
    id: String,
    code: String,
    status: String,
    cost_line_id: String,
    line_code: String,
    amount: Plain,
    reason: String,
    approval_ref: String,
    requested_by: Option<String>,
    submitted_at: Option<String>,
    decided_by: Option<String>,
    decided_at: Option<String>,
    decision_note: String,
    created_at: Option<String>,
}

fn transfer_view(row: Entry, legs: Vec<Leg>) -> Result<Transfer, Stop> {
    let mut moved = ZERO;
    for leg in &legs {
        if leg.amount.0.is_positive() {
            moved = moved.plus(leg.amount.0)?;
        }
    }
    Ok(Transfer {
        id: row.id,
        code: row.code,
        status: row.status,
        reason: row.reason,
        legs,
        moved: Plain(moved),
        requested_by: row.requested_by,
        submitted_at: row.submitted_at,
        decided_by: row.decided_by,
        decided_at: row.decided_at,
        decision_note: row.decision_note,
        created_at: row.created_at,
    })
}

fn modification_view(row: Entry, codes: &HashMap<String, String>) -> Result<Modification, Stop> {
    let line = row.line.unwrap_or_default();
    Ok(Modification {
        id: row.id,
        code: row.code,
        status: row.status,
        line_code: codes.get(&line).cloned().unwrap_or_default(),
        cost_line_id: line,
        amount: Plain(number(row.amount.as_deref().unwrap_or(""))?),
        reason: row.reason,
        approval_ref: row.approval_ref,
        requested_by: row.requested_by,
        submitted_at: row.submitted_at,
        decided_by: row.decided_by,
        decided_at: row.decided_at,
        decision_note: row.decision_note,
        created_at: row.created_at,
    })
}

/// The legs of each transfer, in the order Python reads them.
async fn legs(
    db: &mut PgConnection,
    transfers: &[String],
    codes: &HashMap<String, String>,
) -> Result<HashMap<String, Vec<Leg>>, Stop> {
    let rows: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT transfer_id::text, cost_line_id::text, amount::text FROM oe_costmodel_budget_transfer_leg \
         WHERE transfer_id::text = ANY($1) ORDER BY created_at, amount",
    )
    .bind(transfers)
    .fetch_all(db)
    .await
    .map_err(failed)?;
    let mut found: HashMap<String, Vec<Leg>> = HashMap::new();
    for (transfer, line, value) in rows {
        let code = codes.get(&line).cloned().unwrap_or_default();
        found.entry(transfer).or_default().push(Leg { cost_line_id: line, code, amount: Plain(number(&value)?) });
    }
    Ok(found)
}

// ── Reading ─────────────────────────────────────────────────────────────

#[derive(Serialize)]
struct Effect {
    cost_line_id: String,
    code: String,
    original: Plain,
    transfers: Plain,
    modifications: Plain,
    revised: Plain,
    committed: Plain,
}

#[derive(FromRow, Serialize)]
struct Audit {
    entity_kind: String,
    entity_id: String,
    action: String,
    from_status: String,
    to_status: String,
    actor: Option<String>,
    note: String,
    created_at: Option<String>,
}

#[derive(Serialize)]
struct Ledger {
    project_id: String,
    currency: String,
    transfers: Vec<Transfer>,
    modifications: Vec<Modification>,
    lines: Vec<Effect>,
    pending_transfers: usize,
    pending_modifications: usize,
    audit: Vec<Audit>,
}

async fn entries(db: &mut PgConnection, select: &str, project: &str) -> Result<Vec<Entry>, Stop> {
    let sql = format!("{select} t WHERE t.project_id = $1 ORDER BY t.created_at DESC");
    sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(project).fetch_all(db).await.map_err(failed)
}

pub(crate) async fn read(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?.to_owned();
    let mut db = ctx.pool.acquire().await?;
    let money = money(&mut db, &project).await?;
    let codes = codes(&mut db, &project).await?;
    let transfers = entries(&mut db, TRANSFER, &project).await?;
    let mods = entries(&mut db, MODIFICATION, &project).await?;
    let ids: Vec<String> = transfers.iter().map(|row| row.id.clone()).collect();
    let mut legs = legs(&mut db, &ids, &codes).await?;
    let (mut moved, mut modified) = (HashMap::new(), HashMap::new());
    for row in transfers.iter().filter(|row| row.status == "approved") {
        for leg in legs.get(&row.id).into_iter().flatten() {
            add(&mut moved, &leg.cost_line_id, leg.amount.0)?;
        }
    }
    for row in mods.iter().filter(|row| row.status == "approved") {
        add(&mut modified, row.line.as_deref().unwrap_or(""), number(row.amount.as_deref().unwrap_or(""))?)?;
    }
    let mut touched = BTreeMap::new();
    for key in moved.keys().chain(modified.keys()) {
        touched.insert((codes.get(key).unwrap_or(key).clone(), key.clone()), ());
    }
    let mut lines = Vec::new();
    for ((_, key), ()) in touched {
        let (original, by_transfer, by_change) = (of(&money.planned, &key), of(&moved, &key), of(&modified, &key));
        lines.push(Effect {
            code: codes.get(&key).cloned().unwrap_or_default(),
            original: Plain(original),
            transfers: Plain(by_transfer),
            modifications: Plain(by_change),
            revised: Plain(original.plus(by_transfer)?.plus(by_change)?),
            committed: Plain(of(&money.committed, &key)),
            cost_line_id: key,
        });
    }
    let audit: Vec<Audit> = sqlx::query_as(concat!(
        "SELECT entity_kind, entity_id::text AS entity_id, action, from_status, to_status, actor::text AS actor, ",
        "note, ",
        moment!("a.created_at"),
        " AS created_at FROM oe_costmodel_budget_ledger_audit a WHERE a.project_id = $1 ",
        "ORDER BY a.created_at DESC LIMIT 200"
    ))
    .bind(&project)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let pending_transfers = transfers.iter().filter(|row| row.status == "submitted").count();
    let pending_modifications = mods.iter().filter(|row| row.status == "submitted").count();
    let transfers = transfers
        .into_iter()
        .map(|row| {
            let own = legs.remove(&row.id).unwrap_or_default();
            transfer_view(row, own)
        })
        .collect::<Result<_, _>>()?;
    let modifications = mods.into_iter().map(|row| modification_view(row, &codes)).collect::<Result<_, _>>()?;
    Reply::json(&Ledger {
        project_id: project,
        currency: money.base,
        transfers,
        modifications,
        lines,
        pending_transfers,
        pending_modifications,
        audit,
    })
}

// ── Writing ─────────────────────────────────────────────────────────────

pub(crate) struct NewTransfer {
    reason: String,
    legs: Vec<(String, Num)>,
}

fn leg(value: &Value) -> Option<(String, Num)> {
    let fields = Fields::of(value)?;
    let line = fields.get("cost_line_id", id).ok()?.required().ok()?;
    let value = fields.get("amount", amount).ok()?.required().ok()?;
    Some((line.to_ascii_lowercase(), value.round_even(2).ok()?))
}

impl Input for NewTransfer {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            reason: py_strip(&fields.get("reason", text(1, 2000))?.required()?).to_owned(),
            legs: fields.get("legs", list(2, 50, leg))?.required()?,
        })
    }
}

pub(crate) struct NewModification {
    line: String,
    amount: Num,
    reason: String,
    approval: String,
}

impl Input for NewModification {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            line: fields.get("cost_line_id", id)?.required()?.to_ascii_lowercase(),
            amount: fields.get("amount", amount)?.required()?,
            reason: py_strip(&fields.get("reason", text(1, 2000))?.required()?).to_owned(),
            approval: py_strip(&fields.get("approval_ref", text(0, 200))?.or(String::new())?).to_owned(),
        })
    }
}

pub(crate) struct Decision {
    note: String,
}

impl Input for Decision {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { note: fields.get("note", text(0, 2000))?.or(String::new())? })
    }
}

#[derive(Clone, Copy)]
enum Kind {
    Transfer,
    Modification,
}

impl Kind {
    const fn name(self) -> &'static str {
        match self {
            Self::Transfer => "transfer",
            Self::Modification => "modification",
        }
    }

    const fn table(self) -> &'static str {
        match self {
            Self::Transfer => "oe_costmodel_budget_transfer",
            Self::Modification => "oe_costmodel_budget_modification",
        }
    }

    const fn select(self) -> &'static str {
        match self {
            Self::Transfer => TRANSFER,
            Self::Modification => MODIFICATION,
        }
    }
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("the ledger keeps its own audit trail");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

/// The entry of the project, locked until the change is done.
async fn entry(change: &mut Change, kind: Kind, project: &str, id: &str) -> Result<Entry, Stop> {
    let sql = format!("{} t WHERE t.id = $1 FOR UPDATE", kind.select());
    let found: Option<Entry> =
        sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(id).fetch_optional(change.db()).await.map_err(failed)?;
    found
        .filter(|row| row.project == project)
        .ok_or_else(|| refused(StatusCode::NOT_FOUND, "entry_not_found", "Entry not found"))
}

/// Only a draft changes. A decided entry is refused by a rule, which Python words.
fn draft(row: &Entry) -> Result<(), Stop> {
    match row.status.as_str() {
        "draft" => Ok(()),
        "approved" | "rejected" => Err(broken()),
        _ => Err(refused(StatusCode::CONFLICT, "draft_only", "Only a draft can be changed")),
    }
}

#[allow(clippy::too_many_arguments)]
async fn audit(
    change: &mut Change,
    project: &str,
    kind: Kind,
    entity: &str,
    action: &str,
    (from, to): (&str, &str),
    actor: &str,
    note: &str,
) -> Result<(), Stop> {
    sqlx::query(
        "INSERT INTO oe_costmodel_budget_ledger_audit (id, created_at, updated_at, project_id, entity_kind, \
         entity_id, action, from_status, to_status, actor, note) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7, $8, $9 FROM clock_timestamp() now",
    )
    .bind(new_id())
    .bind(project)
    .bind(kind.name())
    .bind(entity)
    .bind(action)
    .bind(from)
    .bind(to)
    .bind(actor)
    .bind(note)
    .execute(change.db())
    .await
    .map_err(failed)?;
    Ok(())
}

/// The next free number of the project's entries of one kind.
async fn next_code(change: &mut Change, kind: Kind, project: &str) -> Result<String, Stop> {
    let sql = format!("SELECT code FROM {} WHERE project_id = $1", kind.table());
    let taken: Vec<String> =
        sqlx::query_scalar(sqlx::AssertSqlSafe(sql)).bind(project).fetch_all(change.db()).await.map_err(failed)?;
    let mut most: u64 = 0;
    for code in &taken {
        let tail = code.rsplit('-').next().unwrap_or("");
        if !tail.is_empty() && tail.bytes().all(|byte| byte.is_ascii_digit()) {
            most = most.max(tail.parse().map_err(|_| Stop::Forward("an entry number too large"))?);
        }
    }
    let prefix = match kind {
        Kind::Transfer => "BT",
        Kind::Modification => "BM",
    };
    Ok(format!("{prefix}-{:03}", most + 1))
}

async fn add_legs(change: &mut Change, transfer: &str, legs: &[(String, Num)]) -> Result<(), Stop> {
    for (line, value) in legs {
        sqlx::query(
            "INSERT INTO oe_costmodel_budget_transfer_leg (id, created_at, updated_at, transfer_id, cost_line_id, \
             amount) SELECT $1, now, now, $2, $3, $4::text::numeric FROM clock_timestamp() now",
        )
        .bind(new_id())
        .bind(transfer)
        .bind(line)
        .bind(Plain(*value).to_string())
        .execute(change.db())
        .await
        .map_err(failed)?;
    }
    Ok(())
}

async fn transfer_reply(change: &mut Change, project: &str, id: &str) -> Result<Reply, Stop> {
    let row = entry(change, Kind::Transfer, project, id).await?;
    let codes = codes(change.db(), project).await?;
    let mut legs = legs(change.db(), &[id.to_owned()], &codes).await?;
    let view = transfer_view(row, legs.remove(id).unwrap_or_default())?;
    Reply::json(&view)
}

async fn modification_reply(change: &mut Change, project: &str, id: &str) -> Result<Reply, Stop> {
    let row = entry(change, Kind::Modification, project, id).await?;
    let codes = codes(change.db(), project).await?;
    Reply::json(&modification_view(row, &codes)?)
}

pub(crate) async fn create_transfer(
    ctx: Ctx,
    user: Principal,
    new: NewTransfer,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    judged(&mut change, &project, &new.legs, true).await?;
    let code = next_code(&mut change, Kind::Transfer, &project).await?;
    let made = new_id();
    let added = sqlx::query(
        "INSERT INTO oe_costmodel_budget_transfer (id, created_at, updated_at, project_id, code, status, reason, \
         requested_by, decision_note) SELECT $1, now, now, $2, $3, 'draft', $4, $5, '' FROM clock_timestamp() now \
         ON CONFLICT (project_id, code) DO NOTHING",
    )
    .bind(&made)
    .bind(&project)
    .bind(&code)
    .bind(&new.reason)
    .bind(&user.id)
    .execute(change.db())
    .await
    .map_err(failed)?;
    if added.rows_affected() == 0 {
        return Err(Stop::Forward("an entry number taken at the same time"));
    }
    add_legs(&mut change, &made, &new.legs).await?;
    audit(&mut change, &project, Kind::Transfer, &made, "create", ("", "draft"), &user.id, "").await?;
    let reply = transfer_reply(&mut change, &project, &made).await?.created();
    Ok(done(change, reply))
}

pub(crate) async fn update_transfer(
    ctx: Ctx,
    user: Principal,
    new: NewTransfer,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let id = ctx.id("entry_id")?.to_owned();
    let row = entry(&mut change, Kind::Transfer, &project, &id).await?;
    draft(&row)?;
    judged(&mut change, &project, &new.legs, true).await?;
    sqlx::query("DELETE FROM oe_costmodel_budget_transfer_leg WHERE transfer_id = $1")
        .bind(&id)
        .execute(change.db())
        .await
        .map_err(failed)?;
    add_legs(&mut change, &id, &new.legs).await?;
    if row.reason != new.reason {
        sqlx::query(
            "UPDATE oe_costmodel_budget_transfer SET reason = $2, updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(&id)
        .bind(&new.reason)
        .execute(change.db())
        .await
        .map_err(failed)?;
    }
    audit(&mut change, &project, Kind::Transfer, &id, "edit", ("draft", "draft"), &user.id, "").await?;
    let reply = transfer_reply(&mut change, &project, &id).await?;
    Ok(done(change, reply))
}

async fn delete(ctx: Ctx, user: Principal, mut change: Change, kind: Kind) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let id = ctx.id("entry_id")?.to_owned();
    let row = entry(&mut change, kind, &project, &id).await?;
    draft(&row)?;
    audit(&mut change, &project, kind, &id, "delete", ("draft", ""), &user.id, "").await?;
    let sql = format!("DELETE FROM {} WHERE id = $1", kind.table());
    sqlx::query(sqlx::AssertSqlSafe(sql)).bind(&id).execute(change.db()).await.map_err(failed)?;
    Ok(done(change, Reply::nothing()))
}

pub(crate) async fn delete_transfer(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    delete(ctx, user, change, Kind::Transfer).await
}

pub(crate) async fn delete_modification(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    delete(ctx, user, change, Kind::Modification).await
}

/// One step of an entry: draft to submitted to approved or rejected.
async fn step(
    ctx: Ctx,
    user: Principal,
    mut change: Change,
    kind: Kind,
    action: &str,
    note: &str,
) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let id = ctx.id("entry_id")?.to_owned();
    let row = entry(&mut change, kind, &project, &id).await?;
    let (from, to) = match action {
        "submit" => ("draft", "submitted"),
        "approve" => ("submitted", "approved"),
        "reject" => ("submitted", "rejected"),
        _ => return Err(Stop::Forward("a step Python refuses")),
    };
    if row.status == "approved" || row.status == "rejected" {
        return Err(broken());
    }
    if row.status != from {
        let message = "This entry cannot be moved to that step from its current status";
        return Err(refused(StatusCode::CONFLICT, "step_not_allowed", message));
    }
    let note = py_strip(note);
    if action == "reject" && note.is_empty() {
        let message = "A rejection needs a reason";
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "reject_reason_required", message));
    }
    if action != "reject" {
        let legs: Vec<(String, String)> = match kind {
            Kind::Transfer => sqlx::query_as(
                "SELECT cost_line_id::text, amount::text FROM oe_costmodel_budget_transfer_leg \
                 WHERE transfer_id = $1 ORDER BY created_at, amount",
            ),
            Kind::Modification => sqlx::query_as(
                "SELECT cost_line_id::text, amount::text FROM oe_costmodel_budget_modification WHERE id = $1",
            ),
        }
        .bind(&id)
        .fetch_all(change.db())
        .await
        .map_err(failed)?;
        let legs =
            legs.into_iter().map(|(line, value)| Ok((line, number(&value)?))).collect::<Result<Vec<_>, Stop>>()?;
        if action == "approve" {
            // Approvals on the same lines wait for each other, so two reductions cannot both pass.
            let lines: Vec<String> = legs.iter().map(|(line, _)| line.clone()).collect();
            sqlx::query("SELECT id FROM oe_costmodel_cost_line WHERE id::text = ANY($1) ORDER BY id FOR UPDATE")
                .bind(&lines)
                .execute(change.db())
                .await
                .map_err(failed)?;
        }
        judged(&mut change, &project, &legs, matches!(kind, Kind::Transfer)).await?;
    }
    let sql = if action == "submit" {
        format!(
            "UPDATE {} SET status = $2, submitted_at = clock_timestamp(), updated_at = clock_timestamp() \
             WHERE id = $1",
            kind.table()
        )
    } else {
        format!(
            "UPDATE {} SET status = $2, decided_by = $3, decided_at = clock_timestamp(), decision_note = $4, \
             updated_at = clock_timestamp() WHERE id = $1",
            kind.table()
        )
    };
    let mut query = sqlx::query(sqlx::AssertSqlSafe(sql)).bind(&id).bind(to);
    if action != "submit" {
        query = query.bind(&user.id).bind(note);
    }
    query.execute(change.db()).await.map_err(failed)?;
    audit(&mut change, &project, kind, &id, action, (from, to), &user.id, note).await?;
    let reply = match kind {
        Kind::Transfer => transfer_reply(&mut change, &project, &id).await?,
        Kind::Modification => modification_reply(&mut change, &project, &id).await?,
    };
    Ok(done(change, reply))
}

pub(crate) async fn submit_transfer(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    step(ctx, user, change, Kind::Transfer, "submit", "").await
}

pub(crate) async fn submit_modification(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    step(ctx, user, change, Kind::Modification, "submit", "").await
}

pub(crate) async fn decide_transfer(
    ctx: Ctx,
    user: Principal,
    decision: Decision,
    change: Change,
) -> Result<Written, Stop> {
    let action = ctx.word("decision")?.to_owned();
    if action != "approve" && action != "reject" {
        return Err(Stop::Forward("a step Python refuses"));
    }
    step(ctx, user, change, Kind::Transfer, &action, &decision.note).await
}

pub(crate) async fn decide_modification(
    ctx: Ctx,
    user: Principal,
    decision: Decision,
    change: Change,
) -> Result<Written, Stop> {
    let action = ctx.word("decision")?.to_owned();
    if action != "approve" && action != "reject" {
        return Err(Stop::Forward("a step Python refuses"));
    }
    step(ctx, user, change, Kind::Modification, &action, &decision.note).await
}

fn positive(value: Num) -> Result<Num, Stop> {
    let value = value.round_even(2)?;
    if value.is_zero() {
        let message = "The amount must not be zero";
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "amount_zero", message));
    }
    Ok(value)
}

pub(crate) async fn create_modification(
    ctx: Ctx,
    user: Principal,
    new: NewModification,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let value = positive(new.amount)?;
    judged(&mut change, &project, &[(new.line.clone(), value)], false).await?;
    let code = next_code(&mut change, Kind::Modification, &project).await?;
    let made = new_id();
    let added = sqlx::query(
        "INSERT INTO oe_costmodel_budget_modification (id, created_at, updated_at, project_id, code, status, \
         cost_line_id, amount, reason, approval_ref, requested_by, decision_note) \
         SELECT $1, now, now, $2, $3, 'draft', $4, $5::text::numeric, $6, $7, $8, '' FROM clock_timestamp() now \
         ON CONFLICT (project_id, code) DO NOTHING",
    )
    .bind(&made)
    .bind(&project)
    .bind(&code)
    .bind(&new.line)
    .bind(Plain(value).to_string())
    .bind(&new.reason)
    .bind(&new.approval)
    .bind(&user.id)
    .execute(change.db())
    .await
    .map_err(failed)?;
    if added.rows_affected() == 0 {
        return Err(Stop::Forward("an entry number taken at the same time"));
    }
    audit(&mut change, &project, Kind::Modification, &made, "create", ("", "draft"), &user.id, "").await?;
    let reply = modification_reply(&mut change, &project, &made).await?.created();
    Ok(done(change, reply))
}

pub(crate) async fn update_modification(
    ctx: Ctx,
    user: Principal,
    new: NewModification,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let id = ctx.id("entry_id")?.to_owned();
    let row = entry(&mut change, Kind::Modification, &project, &id).await?;
    draft(&row)?;
    let value = positive(new.amount)?;
    judged(&mut change, &project, &[(new.line.clone(), value)], false).await?;
    sqlx::query(
        "UPDATE oe_costmodel_budget_modification SET cost_line_id = $2, amount = $3::text::numeric, reason = $4, \
         approval_ref = $5, updated_at = clock_timestamp() WHERE id = $1 AND (cost_line_id::text <> $2::text \
         OR amount <> $3::text::numeric OR reason <> $4 OR approval_ref <> $5)",
    )
    .bind(&id)
    .bind(&new.line)
    .bind(Plain(value).to_string())
    .bind(&new.reason)
    .bind(&new.approval)
    .execute(change.db())
    .await
    .map_err(failed)?;
    audit(&mut change, &project, Kind::Modification, &id, "edit", ("draft", "draft"), &user.id, "").await?;
    let reply = modification_reply(&mut change, &project, &id).await?;
    Ok(done(change, reply))
}
