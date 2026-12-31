//! The statements derived from the ledger, the retention ledger of a project and what a legal
//! entity paid its payees. The arithmetic is `gaap.py`, `retention_ledger.py` and `payee_totals.py`.

use std::collections::{BTreeMap, BTreeSet};

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask,
    num::{Num, Plain},
    stored::failed,
    text::day,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{MISSING, named, reads::contact_names};

const CAP: usize = 50_000;

pub(crate) fn routes(module: Module) -> Module {
    let ledger =
        Access::NoProject { permission: Some("finance.gl.read"), reason: "the handler checks a named project" };
    let of_project = Access::Project { permission: Some("finance.read"), rule: Rule::Shared };
    let paid = Access::NoProject {
        permission: Some("finance.read"),
        reason: "the handler keeps to the projects the caller can open",
    };
    module
        .get("get_trial_balance", "/api/v1/finance/gaap/trial-balance", ledger, State::On, trial_balance)
        .get("get_income_statement", "/api/v1/finance/gaap/statements/income", ledger, State::On, income)
        .get("get_balance_sheet", "/api/v1/finance/gaap/statements/balance-sheet", ledger, State::On, balance_sheet)
        .get("get_cash_flow", "/api/v1/finance/gaap/statements/cash-flow", ledger, State::On, cash_flow)
        .get("get_retention_ledger", "/api/v1/finance/retention-ledger/", of_project, State::On, retention)
        .get("get_payee_totals", "/api/v1/finance/payee-totals/", paid, State::On, payees)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Kind {
    Asset,
    Liability,
    Equity,
    Revenue,
    Expense,
}

impl Kind {
    fn read(text: &str) -> Result<Self, Stop> {
        match text {
            "asset" => Ok(Self::Asset),
            "liability" => Ok(Self::Liability),
            "equity" => Ok(Self::Equity),
            "revenue" => Ok(Self::Revenue),
            "expense" => Ok(Self::Expense),
            _ => Err(Stop::Forward("an account of a type Python does not know")),
        }
    }

    const fn name(self) -> &'static str {
        match self {
            Self::Asset => "asset",
            Self::Liability => "liability",
            Self::Equity => "equity",
            Self::Revenue => "revenue",
            Self::Expense => "expense",
        }
    }

    const fn debit(self) -> bool {
        matches!(self, Self::Asset | Self::Expense)
    }
}

struct Account {
    name: String,
    kind: Kind,
    section: Option<String>,
    cash: bool,
}

/// `gaap._DEFAULT_ACCOUNTS`: code, name, kind, statement section. The first two are cash.
const DEFAULTS: [(&str, &str, Kind, &str); 37] = [
    ("1000", "Cash and Cash Equivalents", Kind::Asset, "current_asset"),
    ("1010", "Operating Bank Account", Kind::Asset, "current_asset"),
    ("1100", "Accounts Receivable", Kind::Asset, "current_asset"),
    ("1110", "Retention Receivable", Kind::Asset, "current_asset"),
    ("1200", "Costs and Estimated Earnings in Excess of Billings", Kind::Asset, "current_asset"),
    ("1300", "Work in Progress (Contract Costs)", Kind::Asset, "current_asset"),
    ("1400", "Materials Inventory", Kind::Asset, "current_asset"),
    ("1500", "Prepaid Expenses", Kind::Asset, "current_asset"),
    ("1700", "Property, Plant and Equipment", Kind::Asset, "investing"),
    ("1710", "Construction Equipment", Kind::Asset, "investing"),
    ("1790", "Accumulated Depreciation", Kind::Asset, "investing"),
    ("2000", "Accounts Payable", Kind::Liability, "current_liability"),
    ("2010", "Retention Payable", Kind::Liability, "current_liability"),
    ("2100", "Accrued Liabilities", Kind::Liability, "current_liability"),
    ("2200", "Billings in Excess of Costs and Estimated Earnings", Kind::Liability, "current_liability"),
    ("2300", "Taxes Payable", Kind::Liability, "current_liability"),
    ("2400", "Deferred Revenue", Kind::Liability, "current_liability"),
    ("2700", "Long-Term Debt", Kind::Liability, "financing"),
    ("2710", "Notes Payable", Kind::Liability, "financing"),
    ("3000", "Owner's Capital / Common Stock", Kind::Equity, "financing"),
    ("3100", "Additional Paid-In Capital", Kind::Equity, "financing"),
    ("3200", "Retained Earnings", Kind::Equity, "retained_earnings"),
    ("3300", "Distributions / Dividends", Kind::Equity, "financing"),
    ("4000", "Contract Revenue", Kind::Revenue, "revenue"),
    ("4100", "Change Order Revenue", Kind::Revenue, "revenue"),
    ("4200", "Service Revenue", Kind::Revenue, "revenue"),
    ("4900", "Other Income", Kind::Revenue, "other_income"),
    ("5000", "Cost of Construction (COGS)", Kind::Expense, "cogs"),
    ("5010", "Direct Labor", Kind::Expense, "cogs"),
    ("5020", "Direct Materials", Kind::Expense, "cogs"),
    ("5030", "Subcontractor Costs", Kind::Expense, "cogs"),
    ("5040", "Equipment Costs", Kind::Expense, "cogs"),
    ("5100", "General and Administrative", Kind::Expense, "operating_expense"),
    ("5110", "Salaries and Wages (Overhead)", Kind::Expense, "operating_expense"),
    ("5200", "Depreciation Expense", Kind::Expense, "operating_expense"),
    ("5300", "Interest Expense", Kind::Expense, "operating_expense"),
    ("5900", "Other Expense", Kind::Expense, "operating_expense"),
];

type Chart = BTreeMap<String, Account>;

/// The seeded chart with the stored accounts over it, those of a project last.
async fn chart(ctx: &Ctx, project: Option<&str>) -> Result<Chart, Stop> {
    let mut chart: Chart = DEFAULTS
        .iter()
        .map(|&(code, name, kind, section)| {
            let cash = code == "1000" || code == "1010";
            (code.to_owned(), Account { name: name.to_owned(), kind, section: Some(section.to_owned()), cash })
        })
        .collect();
    let rows: Vec<(String, String, String, Option<String>, bool, bool)> = sqlx::query_as(
        "SELECT account_code, name, account_type, statement_section, is_cash, project_id IS NOT NULL \
         FROM oe_finance_ledger_account WHERE $1::text IS NULL OR project_id = $1 OR project_id IS NULL \
         ORDER BY project_id IS NOT NULL, account_code",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut of_projects = BTreeSet::new();
    for (code, name, kind, section, cash, of_project) in rows {
        // Across all projects two may keep the same code, and which wins is not fixed.
        if of_project && !of_projects.insert(code.clone()) {
            return Err(Stop::Forward("two accounts of one code"));
        }
        chart.insert(code, Account { name, kind: Kind::read(&kind)?, section, cash });
    }
    Ok(chart)
}

#[derive(FromRow)]
struct Entry {
    transaction_ref: String,
    account_code: String,
    debit: String,
    credit: String,
    currency_code: String,
    posted_at: String,
}

/// `$1` project, `$2` currency, `$3` first day, `$4` upper bound.
const ENTRIES: &str = "SELECT transaction_ref, account_code, debit_amount::text AS debit, \
    credit_amount::text AS credit, currency_code, posted_at FROM oe_finance_ledger \
    WHERE ($1::text IS NULL OR project_id = $1) AND ($2::text IS NULL OR currency_code = $2) \
    AND ($3::text IS NULL OR posted_at >= $3) AND ($4::text IS NULL OR posted_at <= $4) \
    ORDER BY posted_at, id";

async fn entries(
    ctx: &Ctx,
    project: Option<&str>,
    currency: Option<&str>,
    from: Option<&str>,
    to: Option<&str>,
) -> Result<Vec<Entry>, Stop> {
    let upper = to
        .filter(|to| !to.is_empty())
        .map(|to| if to.contains('T') { to.to_owned() } else { format!("{to}T23:59:59.999999") });
    sqlx::query_as(ENTRIES)
        .bind(project)
        .bind(currency)
        .bind(from.filter(|from| !from.is_empty()))
        .bind(upper)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)
}

/// The project named in the query. Without one, the statements of everything are the administrator's.
async fn scope<'a>(ctx: &'a Ctx, user: &Principal) -> Result<Option<&'a str>, Stop> {
    let project = named(ctx, user).await?;
    if project.is_none() && !user.is_admin() {
        return Err(MISSING);
    }
    Ok(project)
}

pub(crate) fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored amount that is no number"))
}

pub(crate) fn cents(value: Num) -> Result<Num, Stop> {
    value.round(2)
}

fn text(value: Num) -> Result<String, Stop> {
    Ok(Plain(cents(value)?).to_string())
}

struct Balance {
    code: String,
    debit: Num,
    credit: Num,
}

struct Trial {
    currency: String,
    rows: Vec<Balance>,
    debits: Num,
    credits: Num,
}

impl Balance {
    fn signed(&self, kind: Kind) -> Result<Num, Stop> {
        if kind.debit() { self.debit.minus(self.credit) } else { self.credit.minus(self.debit) }
    }
}

/// `gaap.trial_balance` over the entries of the query.
async fn trial(
    ctx: &Ctx,
    project: Option<&str>,
    chart: &Chart,
    from: Option<&str>,
    to: Option<&str>,
) -> Result<Trial, Stop> {
    let lines = entries(ctx, project, ctx.query("currency_code"), from, to).await?;
    let currencies: BTreeSet<String> =
        lines.iter().map(|line| line.currency_code.trim().to_uppercase()).filter(|code| !code.is_empty()).collect();
    // Python refuses to add up two currencies.
    if currencies.len() > 1 {
        return Err(Stop::Forward("a statement across currencies"));
    }
    let mut sums: BTreeMap<String, (Num, Num)> = BTreeMap::new();
    let (mut debits, mut credits) = (Num::ZERO, Num::ZERO);
    for line in lines {
        if !chart.contains_key(&line.account_code) {
            return Err(Stop::Forward("an entry on an account that is not in the chart"));
        }
        let (debit, credit) = (number(&line.debit)?, number(&line.credit)?);
        let sum = sums.entry(line.account_code).or_insert((Num::ZERO, Num::ZERO));
        *sum = (sum.0.plus(debit)?, sum.1.plus(credit)?);
        debits = debits.plus(debit)?;
        credits = credits.plus(credit)?;
    }
    let rows = sums
        .into_iter()
        .map(|(code, (debit, credit))| Ok(Balance { code, debit: cents(debit)?, credit: cents(credit)? }))
        .collect::<Result<_, Stop>>()?;
    Ok(Trial {
        currency: currencies.into_iter().next().unwrap_or_default(),
        rows,
        debits: cents(debits)?,
        credits: cents(credits)?,
    })
}

async fn trial_balance(ctx: Ctx, user: Principal) -> Outcome {
    let project = scope(&ctx, &user).await?;
    let (from, to) = (ctx.query("date_from"), ctx.query("date_to"));
    let chart = chart(&ctx, project).await?;
    let trial = trial(&ctx, project, &chart, from, to).await?;
    let mut rows = Vec::with_capacity(trial.rows.len());
    for row in &trial.rows {
        let account = &chart[&row.code];
        rows.push(json!({
            "account_code": row.code,
            "name": account.name,
            "account_type": account.kind.name(),
            "normal_balance": if account.kind.debit() { "debit" } else { "credit" },
            "debit_total": Plain(row.debit).to_string(),
            "credit_total": Plain(row.credit).to_string(),
            "balance": Plain(row.signed(account.kind)?).to_string(),
        }));
    }
    let out = cents(trial.debits.minus(trial.credits)?)?;
    Reply::json(&json!({
        "currency": trial.currency,
        "as_of": to,
        "date_from": from,
        "rows": rows,
        "total_debits": Plain(trial.debits).to_string(),
        "total_credits": Plain(trial.credits).to_string(),
        "is_balanced": trial.debits.compare(trial.credits)?.is_eq(),
        "out_of_balance": Plain(out).to_string(),
    }))
}

#[derive(Serialize)]
struct StatementLine {
    code: String,
    name: String,
    amount: String,
    account_type: &'static str,
    section: String,
}

fn line(row: &Balance, account: &Account, amount: Num, fallback: &str) -> Result<StatementLine, Stop> {
    let section = account.section.as_deref().filter(|s| !s.is_empty()).unwrap_or(fallback);
    Ok(StatementLine {
        code: row.code.clone(),
        name: account.name.clone(),
        amount: text(amount)?,
        account_type: account.kind.name(),
        section: section.to_owned(),
    })
}

async fn income(ctx: Ctx, user: Principal) -> Outcome {
    let project = scope(&ctx, &user).await?;
    let (from, to) = (ctx.query("date_from"), ctx.query("date_to"));
    let chart = chart(&ctx, project).await?;
    let trial = trial(&ctx, project, &chart, from, to).await?;
    let (mut revenue, mut expense) = (Vec::new(), Vec::new());
    let (mut earned, mut spent) = (Num::ZERO, Num::ZERO);
    for row in &trial.rows {
        let account = &chart[&row.code];
        let amount = row.signed(account.kind)?;
        match account.kind {
            Kind::Revenue => {
                earned = earned.plus(amount)?;
                revenue.push(line(row, account, amount, "revenue")?);
            }
            Kind::Expense => {
                spent = spent.plus(amount)?;
                expense.push(line(row, account, amount, "expense")?);
            }
            _ => {}
        }
    }
    let (earned, spent) = (cents(earned)?, cents(spent)?);
    Reply::json(&json!({
        "currency": trial.currency,
        "date_from": from,
        "date_to": to,
        "revenue_lines": revenue,
        "expense_lines": expense,
        "total_revenue": Plain(earned).to_string(),
        "total_expenses": Plain(spent).to_string(),
        "net_income": text(earned.minus(spent)?)?,
    }))
}

async fn balance_sheet(ctx: Ctx, user: Principal) -> Outcome {
    let project = scope(&ctx, &user).await?;
    let as_of = ctx.query("as_of");
    let chart = chart(&ctx, project).await?;
    let trial = trial(&ctx, project, &chart, None, as_of).await?;
    let (mut assets, mut liabilities, mut equity) = (Vec::new(), Vec::new(), Vec::new());
    let mut totals = [Num::ZERO; 3];
    let (mut earned, mut spent) = (Num::ZERO, Num::ZERO);
    for row in &trial.rows {
        let account = &chart[&row.code];
        let amount = row.signed(account.kind)?;
        match account.kind {
            Kind::Asset => {
                totals[0] = totals[0].plus(amount)?;
                assets.push(line(row, account, amount, "asset")?);
            }
            Kind::Liability => {
                totals[1] = totals[1].plus(amount)?;
                liabilities.push(line(row, account, amount, "liability")?);
            }
            Kind::Equity => {
                totals[2] = totals[2].plus(amount)?;
                equity.push(line(row, account, amount, "equity")?);
            }
            Kind::Revenue => earned = earned.plus(amount)?,
            Kind::Expense => spent = spent.plus(amount)?,
        }
    }
    // The result of the period, not yet closed into retained earnings.
    let net = earned.minus(spent)?;
    if !net.is_zero() || !equity.is_empty() {
        totals[2] = totals[2].plus(net)?;
        equity.push(StatementLine {
            code: "3900".to_owned(),
            name: "Retained Earnings (current period)".to_owned(),
            amount: text(net)?,
            account_type: "equity",
            section: "retained_earnings".to_owned(),
        });
    }
    let [assets_total, liabilities_total, equity_total] = [cents(totals[0])?, cents(totals[1])?, cents(totals[2])?];
    let both = cents(liabilities_total.plus(equity_total)?)?;
    Reply::json(&json!({
        "currency": trial.currency,
        "as_of": as_of,
        "asset_lines": assets,
        "liability_lines": liabilities,
        "equity_lines": equity,
        "total_assets": Plain(assets_total).to_string(),
        "total_liabilities": Plain(liabilities_total).to_string(),
        "total_equity": Plain(equity_total).to_string(),
        "liabilities_plus_equity": Plain(both).to_string(),
        "is_balanced": assets_total.compare(both)?.is_eq(),
        "out_of_balance": text(assets_total.minus(both)?)?,
    }))
}

/// Operating, investing or financing, by the section or else the type of the other side.
fn bucket(account: Option<&Account>) -> usize {
    let section = account.and_then(|a| a.section.as_deref()).unwrap_or_default().trim().to_lowercase();
    match section.as_str() {
        "operating" => 0,
        "investing" => 1,
        "financing" => 2,
        _ if account.is_some_and(|a| a.kind == Kind::Equity) => 2,
        _ => 0,
    }
}

async fn cash_flow(ctx: Ctx, user: Principal) -> Outcome {
    let project = scope(&ctx, &user).await?;
    let (from, to) = (ctx.query("date_from"), ctx.query("date_to"));
    let wanted = ctx.query("currency_code");
    let chart = chart(&ctx, project).await?;
    let cash = |code: &str| chart.get(code).is_some_and(|account| account.cash);
    let mut opening = Num::ZERO;
    let (mut currencies, mut earlier) = (BTreeSet::new(), BTreeSet::new());
    if let Some(from) = from.filter(|from| !from.is_empty()) {
        for entry in entries(&ctx, project, wanted, None, None).await? {
            if cash(&entry.account_code) && !entry.posted_at.is_empty() && entry.posted_at.as_str() < from {
                earlier.insert(entry.currency_code.clone());
                opening = opening.plus(number(&entry.debit)?.minus(number(&entry.credit)?)?)?;
            }
        }
    }
    let mut by_ref: BTreeMap<String, Vec<(String, Num, String)>> = BTreeMap::new();
    for entry in entries(&ctx, project, wanted, from, to).await? {
        let amount = number(&entry.debit)?.minus(number(&entry.credit)?)?;
        by_ref.entry(entry.transaction_ref).or_default().push((entry.account_code, amount, entry.currency_code));
    }
    let mut buckets = [Num::ZERO; 3];
    for legs in by_ref.values() {
        let mut moved = Vec::new();
        for (_, amount, currency) in legs.iter().filter(|leg| cash(&leg.0)) {
            if !amount.is_zero() {
                currencies.insert(currency.clone());
                moved.push(*amount);
            }
        }
        if moved.is_empty() {
            continue;
        }
        // The largest leg on the other side says what the money was for.
        let mut largest = Num::ZERO;
        let mut into = None;
        for (code, amount, _) in legs.iter().filter(|leg| !cash(&leg.0)) {
            let found = bucket(chart.get(code));
            match into {
                Some(known) if amount.abs().compare(largest)?.is_eq() && known != found => {
                    return Err(Stop::Forward("two sides of one size, and their order is not fixed"));
                }
                Some(_) if !amount.abs().compare(largest)?.is_gt() => {}
                _ => {
                    largest = amount.abs();
                    into = Some(found);
                }
            }
        }
        let into = into.unwrap_or(0);
        for amount in moved {
            buckets[into] = buckets[into].plus(amount)?;
        }
    }
    // Python adds currencies up here and names the one it met first, which is not fixed.
    if currencies.union(&earlier).count() > 1 {
        return Err(Stop::Forward("cash in several currencies"));
    }
    let currency = match wanted.filter(|code| !code.is_empty()) {
        Some(code) => code.to_owned(),
        None => currencies.into_iter().next().unwrap_or_default(),
    };
    let net = buckets[0].plus(buckets[1])?.plus(buckets[2])?;
    let [operating, investing, financing] = [cents(buckets[0])?, cents(buckets[1])?, cents(buckets[2])?];
    let (opening, net) = (cents(opening)?, cents(net)?);
    let parts = cents(operating.plus(investing)?.plus(financing)?)?;
    Reply::json(&json!({
        "currency": currency,
        "date_from": from,
        "date_to": to,
        "method": "direct",
        "operating": Plain(operating).to_string(),
        "investing": Plain(investing).to_string(),
        "financing": Plain(financing).to_string(),
        "opening_cash": Plain(opening).to_string(),
        "net_change": Plain(net).to_string(),
        "closing_cash": text(opening.plus(net)?)?,
        "ties_out": parts.compare(net)?.is_eq(),
    }))
}

struct Held {
    scheduled: Num,
    held: Num,
    released: Num,
    payments: i64,
    earliest: Option<String>,
    latest: Option<String>,
}

impl Default for Held {
    fn default() -> Self {
        Self { scheduled: Num::ZERO, held: Num::ZERO, released: Num::ZERO, payments: 0, earliest: None, latest: None }
    }
}

impl Held {
    fn pay(&mut self, amount: Num, released: bool, on: Option<&str>) -> Result<(), Stop> {
        self.held = self.held.plus(amount)?;
        if released {
            self.released = self.released.plus(amount)?;
        }
        self.payments += 1;
        if let Some(on) = on.filter(|on| !on.is_empty()) {
            if self.earliest.as_deref().is_none_or(|first| on < first) {
                self.earliest = Some(on.to_owned());
            }
            if self.latest.as_deref().is_none_or(|last| on > last) {
                self.latest = Some(on.to_owned());
            }
        }
        Ok(())
    }

    /// `summarize_retention`, as the answer writes it.
    fn summary(
        &self,
        currency: &str,
        direction: &str,
        contact: Option<&str>,
        name: Option<&str>,
    ) -> Result<Value, Stop> {
        let (scheduled, held, released) = (cents(self.scheduled)?, cents(self.held)?, cents(self.released)?);
        let left = held.minus(released)?;
        let outstanding = cents(if left.is_positive() { left } else { Num::ZERO })?;
        let share = |part: Num, whole: Num| -> Result<Option<String>, Stop> {
            if whole.is_zero() {
                return Ok(None);
            }
            Ok(Some(text(part.over(whole)?.times(Num::HUNDRED)?)?))
        };
        Ok(json!({
            "currency_code": currency,
            "direction": direction,
            "contact_id": contact,
            "counterparty_name": name,
            "scheduled": Plain(scheduled).to_string(),
            "held_to_date": Plain(held).to_string(),
            "released_to_date": Plain(released).to_string(),
            "outstanding": Plain(outstanding).to_string(),
            "payment_count": self.payments,
            "released_pct": share(released, held)?,
            "outstanding_pct": share(outstanding, held)?,
            "held_vs_scheduled_pct": share(held, scheduled)?,
            "earliest_release_date": self.earliest,
            "latest_release_date": self.latest,
        }))
    }
}

#[derive(FromRow)]
struct Withheld {
    id: String,
    contact_id: Option<String>,
    currency_code: String,
    direction: String,
    retention: String,
    withholding: Option<String>,
    release_date: Option<String>,
}

async fn retention(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let cutoff = match ctx.query("as_of") {
        Some(day) => day.to_owned(),
        None => sqlx::query_scalar("SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD')")
            .fetch_one(&ctx.pool)
            .await
            .map_err(failed)?,
    };
    let rows: Vec<Withheld> = sqlx::query_as(
        "SELECT i.id, i.contact_id, i.currency_code, i.invoice_direction AS direction, \
         i.retention_amount::text AS retention, p.withholding_amount::text AS withholding, \
         p.withholding_release_date AS release_date FROM oe_finance_invoice i \
         LEFT JOIN oe_finance_payment p ON p.invoice_id = i.id WHERE i.project_id = $1 ORDER BY i.id LIMIT 50001",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    if rows.len() > CAP {
        return Err(Stop::Forward("more rows than Python reads"));
    }
    // Keyed so that the order of the maps is the order of the answer: no contact comes last.
    let mut groups: BTreeMap<(String, String, bool, String), Held> = BTreeMap::new();
    let mut totals: BTreeMap<(String, String), Held> = BTreeMap::new();
    let mut seen = BTreeSet::new();
    for row in rows {
        let contact = row.contact_id.clone().unwrap_or_default();
        let group = groups
            .entry((row.currency_code.clone(), row.direction.clone(), row.contact_id.is_none(), contact))
            .or_default();
        let total = totals.entry((row.currency_code.clone(), row.direction.clone())).or_default();
        if seen.insert(row.id) {
            let scheduled = number(&row.retention)?;
            group.scheduled = group.scheduled.plus(scheduled)?;
            total.scheduled = total.scheduled.plus(scheduled)?;
        }
        let Some(withholding) = row.withholding else { continue };
        let amount = number(&withholding)?;
        if amount.is_zero() {
            continue;
        }
        let on = row.release_date.as_deref();
        let released = on.is_some_and(|on| !on.is_empty() && on <= cutoff.as_str());
        group.pay(amount, released, on)?;
        total.pay(amount, released, on)?;
    }
    let ids: Vec<String> = groups.keys().filter(|key| !key.2 && !key.3.is_empty()).map(|key| key.3.clone()).collect();
    let names = contact_names(&ctx, &ids).await?;
    let groups = groups
        .iter()
        .map(|((currency, direction, none, contact), held)| {
            let contact = (!none).then_some(contact.as_str());
            held.summary(currency, direction, contact, contact.and_then(|c| names.get(c)).map(String::as_str))
        })
        .collect::<Result<Vec<_>, _>>()?;
    let totals = totals
        .iter()
        .map(|((currency, direction), held)| held.summary(currency, direction, None, None))
        .collect::<Result<Vec<_>, _>>()?;
    Reply::json(&json!({ "project_id": project, "as_of": cutoff, "groups": groups, "totals": totals }))
}

/// `payee_totals.PAYEE_RETURNS`, which has one country: form, name, threshold, currency, reference,
/// months until due, note.
fn payee_return(
    country: &str,
) -> Option<(&'static str, &'static str, &'static str, &'static str, &'static str, i32, &'static str)> {
    (country.trim().to_uppercase() == "CA").then_some((
        "T5018",
        "Statement of Contract Payments",
        "500",
        "CAD",
        "Income Tax Regulations, C.R.C., c. 945, s. 238",
        6,
        "Filed by a business whose primary activity is construction, for payments to subcontractors for \
         construction services. The period is the calendar year or the fiscal year, as the business chose, \
         and the return is due six months after it ends. A payee is identified by business number or \
         social insurance number.",
    ))
}

#[derive(FromRow)]
struct Paid {
    invoice_id: String,
    project_id: String,
    contact_id: Option<String>,
    currency_code: String,
    amount: String,
    payment_date: String,
    is_refund: bool,
}

/// `$1` the entity, `$2` whether an administrator, `$3` the caller.
const PAID: &str = "SELECT i.id AS invoice_id, i.project_id, i.contact_id, i.currency_code, \
    p.amount::text AS amount, p.payment_date, p.is_refund FROM oe_finance_invoice i \
    JOIN oe_projects_project j ON j.id = i.project_id \
    LEFT JOIN oe_finance_payment p ON p.invoice_id = i.id \
    WHERE i.invoice_direction = 'payable' AND p.id IS NOT NULL \
    AND COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) = $1 \
    AND ($2 OR j.owner_id = $3 OR j.id IN (SELECT t.project_id FROM oe_teams_membership m \
    JOIN oe_teams_team t ON t.id = m.team_id WHERE m.user_id = $3) \
    OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
    IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $3)) LIMIT 50001";

struct Payee {
    contact: Option<String>,
    currency: String,
    paid: Num,
    refunded: Num,
    payments: i64,
    invoices: BTreeSet<String>,
    projects: BTreeSet<String>,
}

fn first_present(address: &Map<String, Value>, keys: &[&str]) -> Option<String> {
    keys.iter()
        .filter_map(|key| address.get(*key).and_then(Value::as_str))
        .map(str::trim)
        .find(|value| !value.is_empty())
        .map(str::to_owned)
}

fn filled(value: Option<String>) -> Option<String> {
    value.map(|v| v.trim().to_owned()).filter(|v| !v.is_empty())
}

async fn payees(ctx: Ctx, user: Principal) -> Outcome {
    const WORDS: Stop = Stop::Forward("Python words this refusal");
    let entity = ask::id(&ctx, "legal_entity_id")?.ok_or(WORDS)?;
    let (from, to) = (ctx.query("date_from").ok_or(WORDS)?, ctx.query("date_to").ok_or(WORDS)?);
    let dated = |text: &str| text.len() == 10 && day(text).is_some();
    if !dated(from) || !dated(to) || from > to {
        return Err(WORDS);
    }
    // The sheet is a file.
    if ctx.query("format").is_some_and(|format| format != "json") {
        return Err(Stop::Forward("the sheet is Python's"));
    }
    let (code, name, tax_id, country): (String, String, Option<String>, String) =
        sqlx::query_as("SELECT code, name, tax_id, country_code FROM oe_legal_entities_entity WHERE id = $1")
            .bind(entity)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?
            .ok_or(WORDS)?;
    let filing = payee_return(&country);
    let rows: Vec<Paid> = sqlx::query_as(PAID)
        .bind(entity)
        .bind(user.is_admin())
        .bind(&user.id)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    if rows.len() > CAP {
        return Err(Stop::Forward("more rows than Python reads"));
    }
    let mut totals: BTreeMap<(String, bool, String), Payee> = BTreeMap::new();
    for row in rows {
        if row.payment_date.is_empty() {
            continue;
        }
        let paid_on = row.payment_date.get(..10).filter(|text| dated(text));
        let paid_on = paid_on.ok_or(Stop::Forward("a payment day in another spelling"))?;
        if paid_on < from || paid_on > to {
            continue;
        }
        let key = (row.currency_code.clone(), row.contact_id.is_some(), row.contact_id.clone().unwrap_or_default());
        let payee = totals.entry(key).or_insert_with(|| Payee {
            contact: row.contact_id,
            currency: row.currency_code,
            paid: Num::ZERO,
            refunded: Num::ZERO,
            payments: 0,
            invoices: BTreeSet::new(),
            projects: BTreeSet::new(),
        });
        let amount = number(&row.amount)?;
        if row.is_refund {
            payee.refunded = payee.refunded.plus(amount)?;
        } else {
            payee.paid = payee.paid.plus(amount)?;
        }
        payee.payments += 1;
        payee.invoices.insert(row.invoice_id);
        payee.projects.insert(row.project_id);
    }
    // By currency, the largest first, then the contact.
    let mut found: Vec<(Num, Payee)> = Vec::new();
    for payee in totals.into_values() {
        let total = cents(payee.paid.minus(payee.refunded)?)?;
        if total.is_zero() {
            continue;
        }
        let mut at = found.len();
        while at > 0 {
            let (other, before) = &found[at - 1];
            let later = before.currency > payee.currency
                || before.currency == payee.currency
                    && match other.compare(total)? {
                        std::cmp::Ordering::Less => true,
                        std::cmp::Ordering::Equal => {
                            before.contact.as_deref().unwrap_or_default() > payee.contact.as_deref().unwrap_or_default()
                        }
                        std::cmp::Ordering::Greater => false,
                    };
            if !later {
                break;
            }
            at -= 1;
        }
        found.insert(at, (total, payee));
    }
    let mut items = Vec::with_capacity(found.len());
    let (mut reportable, mut unnumbered) = (0_i64, 0_i64);
    for (total, payee) in found {
        let below = match filing {
            Some((_, _, threshold, currency, ..)) => {
                payee.currency.to_uppercase() == currency && total.compare(number(threshold)?)?.is_lt()
            }
            None => false,
        };
        let contact: Option<(Option<String>, Option<String>, String)> = match &payee.contact {
            Some(id) if !id.is_empty() => sqlx::query_as(
                "SELECT vat_number, country_code, COALESCE(address::text, 'null') FROM oe_contacts_contact \
                 WHERE id = $1",
            )
            .bind(id)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?,
            _ => None,
        };
        let (mut payee_name, mut vat, mut address, mut land) = (None, None, None, None);
        if let Some((number, country, stored)) = contact {
            let ids = [payee.contact.clone().unwrap_or_default()];
            payee_name = filled(contact_names(&ctx, &ids).await?.remove(&ids[0]));
            vat = filled(number);
            land = filled(country);
            if let Ok(Value::Object(stored)) = serde_json::from_str(&stored) {
                let parts = [
                    first_present(&stored, &["line1", "street", "text"]),
                    first_present(&stored, &["postcode", "postal_code", "zip"]),
                    first_present(&stored, &["city"]),
                ];
                address = filled(Some(parts.into_iter().flatten().collect::<Vec<_>>().join(", ")));
            }
        }
        if !below {
            reportable += 1;
            unnumbered += i64::from(vat.is_none());
        }
        items.push(json!({
            "contact_id": payee.contact,
            "payee_name": payee_name,
            "payee_tax_id": vat,
            "payee_address": address,
            "payee_country_code": land,
            "currency_code": payee.currency,
            "total": Plain(total).to_string(),
            "paid": text(payee.paid)?,
            "refunded": text(payee.refunded)?,
            "payment_count": payee.payments,
            "invoice_count": payee.invoices.len(),
            "project_count": payee.projects.len(),
            "below_threshold": below,
        }));
    }
    let filing = match filing {
        Some((form, name, threshold, currency, reference, months, note)) => {
            let due: String = sqlx::query_scalar("SELECT ($1::text::date + make_interval(months => $2))::date::text")
                .bind(to)
                .bind(months)
                .fetch_one(&ctx.pool)
                .await
                .map_err(failed)?;
            json!({
                "form": form,
                "name": name,
                "threshold": threshold,
                "currency": currency,
                "reference": reference,
                "due_on": due,
                "note": note,
            })
        }
        None => Value::Null,
    };
    Reply::json(&json!({
        "legal_entity_id": entity,
        "legal_entity_name": format!("{code} - {name}"),
        "legal_entity_tax_id": tax_id,
        "country_code": country,
        "date_from": from,
        "date_to": to,
        "payee_return": filing,
        "items": items,
        "reportable_count": reportable,
        "missing_tax_id": unnumbered,
    }))
}
