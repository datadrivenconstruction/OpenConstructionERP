//! The plain writes of the general ledger and of earned value: an account, the default chart of a
//! project, a journal entry, its reversal and a snapshot with the figures the caller gives.

use std::collections::BTreeSet;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Written,
    body::{flag, id, list, one_of, record, stripped},
    json, moment, new_id,
    num::{Num, Plain},
    projects,
    registry::Currencies,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{Account, MISSING, Snapshot, reads::money};

const TYPES: [&str; 5] = ["asset", "liability", "equity", "revenue", "expense"];

pub(crate) fn routes(module: Module) -> Module {
    let accounts = Access::NoProject {
        permission: Some("finance.gl.manage_accounts"),
        reason: "the handler checks the named project; the chart of the workspace is the administrator's",
    };
    let post = Some("finance.gl.post_journal");
    module
        .write_body(
            "create_ledger_account",
            Method::POST,
            "/api/v1/finance/gaap/accounts",
            accounts,
            State::On,
            create_account,
        )
        .write(
            "seed_default_chart",
            Method::POST,
            "/api/v1/finance/gaap/accounts/seed-defaults",
            accounts,
            State::On,
            seed,
        )
        .write_body(
            "post_journal_entry",
            Method::POST,
            "/api/v1/finance/gaap/journal-entries",
            Access::ProjectInBody { permission: post, rule: Rule::Shared },
            State::On,
            post_entry,
        )
        .write(
            "reverse_journal_entry",
            Method::POST,
            "/api/v1/finance/gaap/journal-entries/{transaction_ref}/reverse",
            Access::NoProject { permission: post, reason: "the handler checks the project the query names" },
            State::On,
            reverse,
        )
        .write_body(
            "create_evm_snapshot",
            Method::POST,
            "/api/v1/finance/evm/snapshot/",
            Access::ProjectInBody { permission: Some("finance.create"), rule: Rule::Shared },
            State::On,
            create_snapshot,
        )
}

struct NewAccount {
    project_id: Option<String>,
    account_code: String,
    name: String,
    account_type: String,
    normal_balance: Option<String>,
    parent_id: Option<String>,
    statement_section: Option<String>,
    is_cash: bool,
    is_active: bool,
    currency_code: String,
    metadata: Map<String, Value>,
}

impl Input for NewAccount {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project_id: fields.get("project_id", id)?.optional(),
            account_code: fields.get("account_code", stripped(1, 100))?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            account_type: fields.get("account_type", one_of(&TYPES))?.required()?,
            normal_balance: fields.get("normal_balance", one_of(&["debit", "credit"]))?.optional(),
            parent_id: fields.get("parent_id", id)?.optional(),
            statement_section: fields.get("statement_section", stripped(0, 50))?.optional(),
            is_cash: fields.get("is_cash", flag)?.or(false)?,
            is_active: fields.get("is_active", flag)?.or(true)?,
            currency_code: fields.get("currency_code", stripped(0, 10))?.or(String::new())?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

/// `_require_gl_consolidated_scope`: a named project is checked, the workspace is the administrator's.
async fn scope(ctx: &Ctx, user: &Principal, project: Option<&str>) -> Result<(), Stop> {
    match project {
        Some(project) => projects::check(&ctx.pool, project, user, Rule::Shared).await,
        None if user.is_admin() => Ok(()),
        None => Err(MISSING),
    }
}

/// `$1` the ids.
const ACCOUNTS: &str = concat!(
    "SELECT a.id, a.project_id, a.account_code, a.name, a.account_type, a.normal_balance, a.parent_id, ",
    "a.statement_section, a.is_cash, a.is_active, a.currency_code, ",
    moment!("a.created_at"),
    " AS created_at, ",
    moment!("a.updated_at"),
    " AS updated_at FROM oe_finance_ledger_account a WHERE a.id = ANY($1) ORDER BY a.account_code"
);

async fn create_account(ctx: Ctx, user: Principal, new: NewAccount, mut change: Change) -> Result<Written, Stop> {
    let project = new.project_id.as_deref();
    scope(&ctx, &user, project).await?;
    let normal = if matches!(new.account_type.as_str(), "asset" | "expense") { "debit" } else { "credit" };
    if new.normal_balance.as_deref().is_some_and(|sent| sent != normal) {
        return Err(Stop::Forward("Python words the wrong normal balance"));
    }
    let taken: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_finance_ledger_account \
         WHERE account_code = $1 AND project_id IS NOT DISTINCT FROM $2)",
    )
    .bind(&new.account_code)
    .bind(project)
    .fetch_one(change.db())
    .await?;
    if taken {
        return Err(Stop::Forward("Python words the conflict"));
    }
    let account = new_id();
    let written = sqlx::query(
        "INSERT INTO oe_finance_ledger_account (id, project_id, account_code, name, account_type, normal_balance, \
         parent_id, statement_section, is_cash, is_active, currency_code, metadata) \
         VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12::text::json) ON CONFLICT DO NOTHING",
    )
    .bind(&account)
    .bind(project)
    .bind(&new.account_code)
    .bind(&new.name)
    .bind(&new.account_type)
    .bind(normal)
    .bind(new.parent_id.as_deref())
    .bind(new.statement_section.as_deref())
    .bind(new.is_cash)
    .bind(new.is_active)
    .bind(&new.currency_code)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await?;
    if written.rows_affected() != 1 {
        return Err(Stop::Forward("another request took the code"));
    }
    let row: Account = sqlx::query_as(ACCOUNTS).bind(vec![account]).fetch_one(change.db()).await?;
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    let history = History::Silent("finance keeps no history of the chart");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

/// `gaap._DEFAULT_ACCOUNTS` in code order: code, name, type, parent, statement section, cash.
type Seed = (&'static str, &'static str, &'static str, Option<&'static str>, &'static str, bool);

#[rustfmt::skip]
const CHART: [Seed; 37] = [
    ("1000", "Cash and Cash Equivalents", "asset", None, "current_asset", true),
    ("1010", "Operating Bank Account", "asset", Some("1000"), "current_asset", true),
    ("1100", "Accounts Receivable", "asset", None, "current_asset", false),
    ("1110", "Retention Receivable", "asset", Some("1100"), "current_asset", false),
    ("1200", "Costs and Estimated Earnings in Excess of Billings", "asset", None, "current_asset", false),
    ("1300", "Work in Progress (Contract Costs)", "asset", None, "current_asset", false),
    ("1400", "Materials Inventory", "asset", None, "current_asset", false),
    ("1500", "Prepaid Expenses", "asset", None, "current_asset", false),
    ("1700", "Property, Plant and Equipment", "asset", None, "investing", false),
    ("1710", "Construction Equipment", "asset", Some("1700"), "investing", false),
    ("1790", "Accumulated Depreciation", "asset", Some("1700"), "investing", false),
    ("2000", "Accounts Payable", "liability", None, "current_liability", false),
    ("2010", "Retention Payable", "liability", Some("2000"), "current_liability", false),
    ("2100", "Accrued Liabilities", "liability", None, "current_liability", false),
    ("2200", "Billings in Excess of Costs and Estimated Earnings", "liability", None, "current_liability", false),
    ("2300", "Taxes Payable", "liability", None, "current_liability", false),
    ("2400", "Deferred Revenue", "liability", None, "current_liability", false),
    ("2700", "Long-Term Debt", "liability", None, "financing", false),
    ("2710", "Notes Payable", "liability", Some("2700"), "financing", false),
    ("3000", "Owner's Capital / Common Stock", "equity", None, "financing", false),
    ("3100", "Additional Paid-In Capital", "equity", None, "financing", false),
    ("3200", "Retained Earnings", "equity", None, "retained_earnings", false),
    ("3300", "Distributions / Dividends", "equity", None, "financing", false),
    ("4000", "Contract Revenue", "revenue", None, "revenue", false),
    ("4100", "Change Order Revenue", "revenue", None, "revenue", false),
    ("4200", "Service Revenue", "revenue", None, "revenue", false),
    ("4900", "Other Income", "revenue", None, "other_income", false),
    ("5000", "Cost of Construction (COGS)", "expense", None, "cogs", false),
    ("5010", "Direct Labor", "expense", Some("5000"), "cogs", false),
    ("5020", "Direct Materials", "expense", Some("5000"), "cogs", false),
    ("5030", "Subcontractor Costs", "expense", Some("5000"), "cogs", false),
    ("5040", "Equipment Costs", "expense", Some("5000"), "cogs", false),
    ("5100", "General and Administrative", "expense", None, "operating_expense", false),
    ("5110", "Salaries and Wages (Overhead)", "expense", Some("5100"), "operating_expense", false),
    ("5200", "Depreciation Expense", "expense", None, "operating_expense", false),
    ("5300", "Interest Expense", "expense", None, "operating_expense", false),
    ("5900", "Other Expense", "expense", None, "operating_expense", false),
];

async fn seed(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    // Without a project Python reads the accounts of every project instead of the workspace's.
    let project = ctx.project()?;
    scope(&ctx, &user, Some(project)).await?;
    let mut ids: Vec<String> = sqlx::query_scalar("SELECT id FROM oe_finance_ledger_account WHERE project_id = $1")
        .bind(project)
        .fetch_all(change.db())
        .await?;
    if ids.is_empty() {
        ids = CHART.iter().map(|_| new_id()).collect();
        let parents: Vec<Option<String>> = CHART
            .iter()
            .map(|account| {
                let parent = account.3?;
                CHART.iter().position(|other| other.0 == parent).map(|at| ids[at].clone())
            })
            .collect();
        let written = sqlx::query(
            "INSERT INTO oe_finance_ledger_account (id, project_id, account_code, name, account_type, \
             normal_balance, statement_section, is_cash, is_active, currency_code, metadata) \
             SELECT u.id, $1, u.code, u.name, u.kind, \
             CASE WHEN u.kind IN ('asset', 'expense') THEN 'debit' ELSE 'credit' END, \
             u.section, u.cash, true, '', '{}'::json \
             FROM unnest($2::text[], $3::text[], $4::text[], $5::text[], $6::text[], $7::bool[]) \
             AS u(id, code, name, kind, section, cash) ON CONFLICT DO NOTHING",
        )
        .bind(project)
        .bind(&ids)
        .bind(CHART.iter().map(|account| account.0).collect::<Vec<_>>())
        .bind(CHART.iter().map(|account| account.1).collect::<Vec<_>>())
        .bind(CHART.iter().map(|account| account.2).collect::<Vec<_>>())
        .bind(CHART.iter().map(|account| account.4).collect::<Vec<_>>())
        .bind(CHART.iter().map(|account| account.5).collect::<Vec<_>>())
        .execute(change.db())
        .await?;
        if written.rows_affected() != CHART.len() as u64 {
            return Err(Stop::Forward("another request is seeding the chart"));
        }
        // A second pass, as the platform writes the chart: whoever follows the rows sees both steps.
        sqlx::query(
            "UPDATE oe_finance_ledger_account a SET parent_id = u.parent, updated_at = now() \
             FROM unnest($1::text[], $2::text[]) AS u(id, parent) WHERE a.id = u.id AND u.parent IS NOT NULL",
        )
        .bind(&ids)
        .bind(parents)
        .execute(change.db())
        .await?;
    }
    let items: Vec<Account> = sqlx::query_as(ACCOUNTS).bind(&ids).fetch_all(change.db()).await?;
    let total = items.len();
    let reply = Reply::json(&json!({ "items": items, "total": total }))?;
    let history = History::Silent("finance keeps no history of the chart");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

struct JournalLine {
    account_code: String,
    debit: String,
    credit: String,
    description: Option<String>,
}

fn journal_line(value: &Value) -> Option<JournalLine> {
    let fields = value.as_object()?;
    let side = |name: &str| fields.get(name).map_or_else(|| Some("0".to_owned()), money);
    let description = match fields.get("description") {
        None | Some(Value::Null) => None,
        Some(value) => Some(stripped(0, 2000)(value)?),
    };
    Some(JournalLine {
        account_code: stripped(1, 100)(fields.get("account_code")?)?,
        debit: side("debit")?,
        credit: side("credit")?,
        description,
    })
}

struct Entry {
    project_id: String,
    transaction_ref: String,
    lines: Vec<JournalLine>,
    description: Option<String>,
    currency_code: String,
    posted_at: String,
    source_type: Option<String>,
    source_id: Option<String>,
    idempotency_key: Option<String>,
}

impl Input for Entry {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project_id: fields.get("project_id", id)?.required()?,
            transaction_ref: fields.get("transaction_ref", stripped(1, 100))?.required()?,
            lines: fields.get("lines", list(2, 1000, journal_line))?.required()?,
            description: fields.get("description", stripped(0, 2000))?.optional(),
            currency_code: fields.get("currency_code", stripped(0, 10))?.or(String::new())?,
            posted_at: fields.get("posted_at", stripped(0, 30))?.or(String::new())?,
            source_type: fields.get("source_type", stripped(0, 50))?.optional(),
            source_id: fields.get("source_id", stripped(0, 36))?.optional(),
            idempotency_key: fields.get("idempotency_key", stripped(0, 64))?.optional(),
        })
    }
}

/// A side of a line: what was sent, which the answer repeats, and its value.
fn side(text: &str) -> Result<Num, Stop> {
    let value = Num::read(text)?.ok_or(MISSING)?;
    // `Decimal("007")` is written back as `7`.
    if text.ends_with('.') || text.len() > 1 && text.starts_with('0') && !text.starts_with("0.") {
        return Err(Stop::Forward("an amount Python writes another way"));
    }
    Ok(value)
}

#[derive(Serialize, FromRow)]
struct Posted {
    id: Id,
    project_id: Id,
    transaction_ref: String,
    account_code: String,
    description: Option<String>,
    debit_amount: String,
    credit_amount: String,
    currency_code: String,
    posted_at: String,
    source_type: Option<String>,
    source_id: Option<String>,
    is_reversal: bool,
    reversal_of_id: Option<Id>,
    created_by: Option<String>,
    created_at: String,
    updated_at: String,
}

macro_rules! select_entries {
    ($rest:literal) => {
        concat!(
            "SELECT l.id, l.project_id, l.transaction_ref, l.account_code, l.description, ",
            "l.debit_amount::text AS debit_amount, l.credit_amount::text AS credit_amount, l.currency_code, ",
            "l.posted_at, l.source_type, l.source_id, l.is_reversal, l.reversal_of_id, l.created_by, ",
            moment!("l.created_at"),
            " AS created_at, ",
            moment!("l.updated_at"),
            " AS updated_at FROM oe_finance_ledger l ",
            $rest
        )
    };
}

async fn post_entry(ctx: Ctx, user: Principal, sent: Entry, mut change: Change) -> Result<Written, Stop> {
    projects::check(&ctx.pool, &sent.project_id, &user, Rule::Shared).await?;
    let mut codes = BTreeSet::new();
    let (mut debits, mut credits) = (Num::ZERO, Num::ZERO);
    for line in &sent.lines {
        let (debit, credit) = (side(&line.debit)?, side(&line.credit)?);
        if debit.is_positive() == credit.is_positive() {
            return Err(Stop::Forward("Python words the line with no side or two"));
        }
        // Two lines of one account meet the unique index under one key.
        if !codes.insert(line.account_code.clone()) {
            return Err(Stop::Forward("two lines on one account"));
        }
        debits = debits.plus(debit)?;
        credits = credits.plus(credit)?;
    }
    if !debits.compare(credits)?.is_eq() || !debits.is_positive() {
        return Err(Stop::Forward("Python words the unbalanced entry"));
    }
    let project = sent.project_id.as_str();
    // The key sent, else one derived from what identifies the posting; and the time sent, else now.
    let parts = format!(
        "{project}|{}|{}|{}",
        sent.transaction_ref,
        sent.source_type.as_deref().unwrap_or_default(),
        sent.source_id.as_deref().unwrap_or_default()
    );
    let (key, posted_at): (String, String) = sqlx::query_as(
        "SELECT COALESCE(NULLIF($1, ''), left('auto:' || encode(sha256(convert_to($2, 'UTF8')), 'hex'), 64)), \
         COALESCE(NULLIF($3, ''), to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'))",
    )
    .bind(sent.idempotency_key.as_deref())
    .bind(&parts)
    .bind(&sent.posted_at)
    .fetch_one(change.db())
    .await?;
    let codes: Vec<String> = codes.into_iter().collect();
    // The account of a code is the project's own, else the workspace's.
    let known: Vec<(String, bool)> = sqlx::query_as(
        "SELECT DISTINCT ON (account_code) account_code, is_active FROM oe_finance_ledger_account \
         WHERE account_code = ANY($1) AND (project_id = $2 OR project_id IS NULL) \
         ORDER BY account_code, project_id NULLS LAST",
    )
    .bind(&codes)
    .bind(project)
    .fetch_all(change.db())
    .await?;
    let replayed: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_finance_ledger WHERE idempotency_key = $1)")
            .bind(&key)
            .fetch_one(change.db())
            .await?;
    if replayed {
        return Err(Stop::Forward("the entry is posted already"));
    }
    for code in &codes {
        let active = known.iter().find(|(known, _)| known == code).map(|(_, active)| *active);
        if !active.unwrap_or_else(|| CHART.iter().any(|account| account.0 == code.as_str())) {
            return Err(Stop::Forward("Python words the unknown or inactive account"));
        }
    }
    let ids: Vec<String> = sent.lines.iter().map(|_| new_id()).collect();
    let texts: Vec<Option<String>> = sent
        .lines
        .iter()
        .map(|line| line.description.clone().filter(|text| !text.is_empty()).or_else(|| sent.description.clone()))
        .collect();
    let written = sqlx::query(
        "INSERT INTO oe_finance_ledger (id, project_id, transaction_ref, account_code, description, debit_amount, \
         credit_amount, currency_code, posted_at, source_type, source_id, is_reversal, idempotency_key) \
         SELECT u.id, $1, $2, u.code, u.words, u.debit::numeric, u.credit::numeric, $3, $4, $5, $6, false, $7 \
         FROM unnest($8::text[], $9::text[], $10::text[], $11::text[], $12::text[]) \
         AS u(id, code, words, debit, credit) ON CONFLICT DO NOTHING",
    )
    .bind(project)
    .bind(&sent.transaction_ref)
    .bind(&sent.currency_code)
    .bind(&posted_at)
    .bind(sent.source_type.as_deref())
    .bind(sent.source_id.as_deref())
    .bind(&key)
    .bind(&ids)
    .bind(sent.lines.iter().map(|line| line.account_code.clone()).collect::<Vec<_>>())
    .bind(&texts)
    .bind(sent.lines.iter().map(|line| line.debit.clone()).collect::<Vec<_>>())
    .bind(sent.lines.iter().map(|line| line.credit.clone()).collect::<Vec<_>>())
    .execute(change.db())
    .await?;
    if written.rows_affected() != ids.len() as u64 {
        return Err(Stop::Forward("another request posted the entry"));
    }
    let rows: Vec<Posted> =
        sqlx::query_as(select_entries!("WHERE l.id = ANY($1)")).bind(&ids).fetch_all(change.db()).await?;
    let mut answered = Vec::with_capacity(rows.len());
    let mut rows: Vec<Option<Posted>> = rows.into_iter().map(Some).collect();
    for (id, line) in ids.iter().zip(&sent.lines) {
        let found = rows.iter_mut().find(|row| row.as_ref().is_some_and(|row| &row.id.0 == id));
        let mut row = found.and_then(Option::take).ok_or(MISSING)?;
        // Python answers with the amounts as they were sent, not as the column holds them.
        row.debit_amount.clone_from(&line.debit);
        row.credit_amount.clone_from(&line.credit);
        answered.push(row);
    }
    let total = |sum: Num| sum.round(2).map(|sum| Plain(sum).to_string());
    let reply = Reply::json(&json!({
        "transaction_ref": sent.transaction_ref,
        "lines": answered,
        "total_debits": total(debits)?,
        "total_credits": total(credits)?,
    }))?
    .created();
    let history = History::Silent("the ledger is its own history");
    Ok(change.done(reply, history, Events::Silent("finance publishes none for a journal entry")))
}

async fn reverse(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    let original = ctx.word("transaction_ref")?;
    let description = ctx.query("description");
    if description.is_some_and(|text| text.chars().count() > 2000 || text.contains('\0')) {
        return Err(Stop::Forward("Python words the long description"));
    }
    let reversal = format!("{original}:rev");
    if reversal.chars().count() > 100 || original.contains('\0') {
        return Err(Stop::Forward("a reference the column does not take"));
    }
    // One row for each leg, its sides swapped; a second reversal, or two legs on one account, meet
    // the unique index.
    let legs: Vec<(String, String)> = sqlx::query_as(
        "SELECT id, account_code FROM oe_finance_ledger \
         WHERE transaction_ref = $1 AND NOT is_reversal AND project_id = $2 ORDER BY created_at, id",
    )
    .bind(original)
    .bind(project)
    .fetch_all(change.db())
    .await?;
    let accounts: BTreeSet<&str> = legs.iter().map(|(_, account)| account.as_str()).collect();
    if legs.is_empty() || accounts.len() != legs.len() {
        return Err(Stop::Forward("Python words what cannot be reversed"));
    }
    let reversed: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_finance_ledger \
         WHERE transaction_ref = $1 AND is_reversal AND project_id = $2)",
    )
    .bind(&reversal)
    .bind(project)
    .fetch_one(change.db())
    .await?;
    if reversed {
        return Err(Stop::Forward("reversed already"));
    }
    let words =
        description.filter(|text| !text.is_empty()).map_or_else(|| format!("Reversal of {original}"), str::to_owned);
    let ids: Vec<String> = legs.iter().map(|_| new_id()).collect();
    let of: Vec<&str> = legs.iter().map(|(id, _)| id.as_str()).collect();
    let written = sqlx::query(
        "INSERT INTO oe_finance_ledger (id, project_id, transaction_ref, account_code, description, debit_amount, \
         credit_amount, currency_code, posted_at, source_type, source_id, is_reversal, reversal_of_id, created_by, \
         idempotency_key) \
         SELECT u.id, $1, $2, l.account_code, $3, l.credit_amount, l.debit_amount, l.currency_code, \
         to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), l.source_type, l.source_id, \
         true, l.id, $4, left('rev:' || encode(sha256(convert_to($2, 'UTF8')), 'hex'), 64) \
         FROM unnest($5::text[], $6::text[]) AS u(id, of) JOIN oe_finance_ledger l ON l.id = u.of \
         ON CONFLICT DO NOTHING",
    )
    .bind(project)
    .bind(&reversal)
    .bind(&words)
    .bind(&user.id)
    .bind(&ids)
    .bind(&of)
    .execute(change.db())
    .await?;
    if written.rows_affected() != ids.len() as u64 {
        return Err(Stop::Forward("another request reversed the entry"));
    }
    let rows: Vec<Posted> = sqlx::query_as(select_entries!("WHERE l.id = ANY($1) ORDER BY l.created_at, l.id"))
        .bind(&ids)
        .fetch_all(change.db())
        .await?;
    let pick = |side: fn(&Posted) -> &str, fallback: Option<&Posted>| {
        let positive = rows.iter().filter(|row| Num::read(side(row)).ok().flatten().is_some_and(Num::is_positive));
        match positive.collect::<Vec<_>>().as_slice() {
            // With several such legs Python takes whichever comes first.
            [only] => Ok(json!(only)),
            [] => fallback.map(|row| json!(row)).ok_or(MISSING),
            _ => Err(Stop::Forward("several legs on one side")),
        }
    };
    let debit = pick(|row| &row.debit_amount, rows.first())?;
    let credit = pick(|row| &row.credit_amount, rows.last())?;
    let reply = Reply::json(&json!({ "debit": debit, "credit": credit }))?.created();
    let history = History::Silent("the ledger is its own history");
    Ok(change.done(reply, history, Events::Silent("finance publishes none for a reversal")))
}

struct NewSnapshot {
    project_id: String,
    snapshot_date: String,
    /// `bac`, `pv`, `ev`, `ac`.
    figures: [String; 4],
    metadata: Map<String, Value>,
}

/// A decimal that `str(Decimal(text))` gives back unchanged.
fn figure(value: &Value) -> Option<String> {
    let text = value.as_str()?.trim();
    let bare = text.strip_prefix('-').unwrap_or(text);
    let (whole, part) = bare.split_once('.').map_or((bare, None), |(whole, part)| (whole, Some(part)));
    let digits = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
    let plain = digits(whole) && (whole == "0" || !whole.starts_with('0')) && part.is_none_or(digits);
    (plain && whole.len() <= 16 && part.is_none_or(|part| part.len() <= 6)).then(|| text.to_owned())
}

fn day_text(value: &Value) -> Option<String> {
    let text = value.as_str()?.trim();
    let shaped = text.len() == 10
        && text.bytes().enumerate().all(|(at, b)| if at == 4 || at == 7 { b == b'-' } else { b.is_ascii_digit() });
    shaped.then(|| text.to_owned())
}

impl Input for NewSnapshot {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut figures = <[String; 4]>::default();
        for (slot, name) in figures.iter_mut().zip(["bac", "pv", "ev", "ac"]) {
            *slot = fields.get(name, |value| figure(value).filter(|text| !text.starts_with('-')))?.or("0".to_owned())?;
        }
        // Checked and then computed afresh.
        for name in ["sv", "cv", "spi", "cpi"] {
            fields.get(name, figure)?.or(String::new())?;
        }
        Ok(Self {
            project_id: fields.get("project_id", id)?.required()?,
            snapshot_date: fields.get("snapshot_date", day_text)?.required()?,
            figures,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

const SNAPSHOT: &str = concat!(
    "SELECT s.id, s.project_id, s.snapshot_date, s.bac, s.pv, s.ev, s.ac, s.sv, s.cv, s.spi, s.cpi, s.eac, ",
    "s.vac, s.etc, s.tcpi, s.metadata::text AS metadata, ",
    moment!("s.created_at"),
    " AS created_at, ",
    moment!("s.updated_at"),
    " AS updated_at FROM oe_finance_evm_snapshot s WHERE s.id = $1"
);

async fn create_snapshot(ctx: Ctx, user: Principal, sent: NewSnapshot, mut change: Change) -> Result<Written, Stop> {
    projects::check(&ctx.pool, &sent.project_id, &user, Rule::Shared).await?;
    let [bac, pv, ev, ac] = &sent.figures;
    let read = |text: &str| Num::read(text)?.ok_or(MISSING);
    let (bac_value, pv_value, ev_value, ac_value) = (read(bac)?, read(pv)?, read(ev)?, read(ac)?);
    if [bac_value, pv_value, ev_value, ac_value].into_iter().all(Num::is_zero) {
        return Err(Stop::Forward("figures taken from the budgets are converted by Python"));
    }
    let currency: Option<Option<String>> = sqlx::query_scalar("SELECT currency FROM oe_projects_project WHERE id = $1")
        .bind(&sent.project_id)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let places = ctx.registry::<Currencies>(Currencies::FILE)?.minor_units(&currency.flatten().unwrap_or_default());
    let ratio = |top: Num, bottom: Num| {
        if bottom.is_zero() { Ok(Num::ZERO) } else { top.over(bottom) }.and_then(|ratio| ratio.round_even(4))
    };
    let (sv, cv) = (ev_value.minus(pv_value)?, ev_value.minus(ac_value)?);
    let (spi, cpi) = (ratio(ev_value, pv_value)?, ratio(ev_value, ac_value)?);
    let left = bac_value.minus(ev_value)?;
    let eac =
        if cpi.is_zero() { ac_value.plus(left)? } else { ac_value.plus(left.times(ac_value)?.over(ev_value)?)? }
            .round_even(places)?;
    let vac = bac_value.minus(eac)?.round_even(places)?;
    let ahead = eac.minus(ac_value)?;
    let etc = if ahead.is_negative() { Num::ZERO } else { ahead }.round_even(places)?;
    let budget = bac_value.minus(ac_value)?;
    let tcpi = if !budget.is_zero() {
        left.over(budget)?.round_even(4)?.to_string()
    } else if left.is_positive() {
        "inf".to_owned()
    } else {
        "0".to_owned()
    };
    // One figure per project and day: a recorded one replaces the automatic one.
    if sent.metadata.get("source").and_then(Value::as_str) != Some("schedule_progress") {
        sqlx::query(
            "DELETE FROM oe_finance_evm_snapshot \
             WHERE project_id = $1 AND snapshot_date = $2 AND metadata->>'source' = 'schedule_progress'",
        )
        .bind(&sent.project_id)
        .bind(&sent.snapshot_date)
        .execute(change.db())
        .await?;
    }
    let snapshot = new_id();
    sqlx::query(
        "INSERT INTO oe_finance_evm_snapshot (id, project_id, snapshot_date, bac, pv, ev, ac, sv, cv, spi, cpi, \
         eac, vac, etc, tcpi, metadata) \
         VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16::text::json)",
    )
    .bind(&snapshot)
    .bind(&sent.project_id)
    .bind(&sent.snapshot_date)
    .bind(bac)
    .bind(pv)
    .bind(ev)
    .bind(ac)
    .bind(sv.to_string())
    .bind(cv.to_string())
    .bind(spi.to_string())
    .bind(cpi.to_string())
    .bind(eac.to_string())
    .bind(vac.to_string())
    .bind(etc.to_string())
    .bind(tcpi)
    .bind(json::dumps(&Value::Object(sent.metadata.clone())))
    .execute(change.db())
    .await?;
    let row: Snapshot = sqlx::query_as(SNAPSHOT).bind(&snapshot).fetch_one(change.db()).await?;
    let reply = Reply::json(&row)?.ordered_as(&sent.metadata)?.created();
    let history = History::Silent("finance keeps no history of a snapshot");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}
