//! Payment runs: drawing one up, changing, approving and cancelling it, and reading them. An open run
//! is checked each time; where an invoice names an order or a pay application, the release rules
//! of procurement and subcontractors have a say and Python answers. Paying a run records one payment
//! per invoice and marks the settled ones paid, all or none.

use std::collections::{HashMap, HashSet};

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Reply, State, Stop,
    Written, ask,
    body::{self, id},
    new_id,
    num::{Num, Plain},
    registry::Currencies,
    stored::{Id, failed},
    text::day,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{
    MISSING,
    aged::{self, Wanted},
    budget_sync,
    reads::contact_names,
    settle,
};

const STATUSES: [&str; 4] = ["draft", "approved", "executed", "cancelled"];

pub(crate) fn routes(module: Module) -> Module {
    let read = Access::NoProject {
        permission: Some("finance.read"),
        reason: "the handler keeps to the runs whose every project the caller can open",
    };
    let record = Access::NoProject {
        permission: Some("finance.record_payment"),
        reason: "the handler keeps to the invoices and runs of projects the caller can open",
    };
    let approve = Access::NoProject {
        permission: Some("finance.approve"),
        reason: "the handler keeps to the runs whose every project the caller can open",
    };
    let runs_path = "/api/v1/finance/payment-runs/";
    let item = "/api/v1/finance/payment-runs/{run_id}/items/{item_id}";
    let approved = "/api/v1/finance/payment-runs/{run_id}/approve/";
    let cancelled = "/api/v1/finance/payment-runs/{run_id}/cancel/";
    let executed = "/api/v1/finance/payment-runs/{run_id}/execute/";
    module
        .get("list_payment_runs", runs_path, read, State::On, runs)
        .get("get_payment_run", "/api/v1/finance/payment-runs/{run_id}", read, State::On, run)
        .write_body("create_payment_run", Method::POST, runs_path, record, State::On, create)
        .write_body("update_payment_run_item", Method::PATCH, item, record, State::On, change_item)
        .write("remove_payment_run_item", Method::DELETE, item, record, State::On, remove_item)
        .write("approve_payment_run", Method::POST, approved, approve, State::On, approval)
        .write("cancel_payment_run", Method::POST, cancelled, approve, State::On, cancel)
        .write("execute_payment_run", Method::POST, executed, record, State::On, execute)
}

#[derive(Serialize, FromRow)]
struct Item {
    #[serde(skip)]
    run_id: String,
    id: Id,
    invoice_id: Id,
    invoice_number: String,
    project_id: Id,
    project_name: Option<String>,
    contact_id: Option<String>,
    #[sqlx(skip)]
    counterparty_name: Option<String>,
    due_date: Option<String>,
    amount: String,
    open_at_proposal: String,
    payment_id: Option<Id>,
}

#[derive(Serialize, FromRow)]
struct Run {
    id: Id,
    run_number: String,
    legal_entity_id: Option<Id>,
    legal_entity_name: Option<String>,
    currency_code: String,
    payment_date: String,
    due_by: String,
    status: String,
    note: Option<String>,
    created_by: Option<String>,
    approved_by: Option<String>,
    approved_at: Option<String>,
    executed_by: Option<String>,
    executed_at: Option<String>,
    created_at: Option<String>,
    total: String,
    #[sqlx(skip)]
    item_count: usize,
    #[sqlx(skip)]
    items: Vec<Item>,
    #[sqlx(skip)]
    issues: Vec<Value>,
}

/// `_visible`: `$1` the caller, `$2` whether an administrator. A run without items is its author's.
macro_rules! select_runs {
    ($from:literal, $rest:literal) => {
        concat!(
            "SELECT r.id, r.run_number, r.legal_entity_id, e.code || ' - ' || e.name AS legal_entity_name, ",
            "r.currency_code, r.payment_date, r.due_by, r.status, r.note, r.created_by, r.approved_by, ",
            "r.approved_at, r.executed_by, r.executed_at, ",
            "replace(to_char(r.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US'), '.000000', '') ",
            "|| '+00:00' AS created_at, ",
            "(SELECT COALESCE(sum(t.amount), 0)::numeric(30, 2)::text FROM oe_finance_payment_run_item t ",
            "WHERE t.run_id = r.id) AS total FROM ",
            $from,
            " r LEFT JOIN oe_legal_entities_entity e ON e.id = r.legal_entity_id ",
            "WHERE ($2 OR CASE WHEN EXISTS (SELECT 1 FROM oe_finance_payment_run_item t WHERE t.run_id = r.id) ",
            "THEN NOT EXISTS (SELECT 1 FROM oe_finance_payment_run_item t WHERE t.run_id = r.id ",
            "AND t.project_id NOT IN (SELECT j.id FROM oe_projects_project j WHERE j.owner_id = $1 ",
            "OR j.id IN (SELECT m.project_id FROM oe_teams_membership s JOIN oe_teams_team m ON m.id = s.team_id ",
            "WHERE s.user_id = $1) ",
            "OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) ",
            "IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $1))) ",
            "ELSE r.created_by = $1 END) ",
            $rest
        )
    };
}

/// The filters apply to the newest 500, of which a hundred are answered. `$3` status, `$4` entity.
const LIST: &str = select_runs!(
    "(SELECT * FROM oe_finance_payment_run WHERE ($3::text IS NULL OR status = $3) \
     AND ($4::text IS NULL OR legal_entity_id = $4) ORDER BY created_at DESC, id LIMIT 500)",
    "ORDER BY r.created_at DESC, r.id LIMIT 100"
);

const ONE: &str = select_runs!("oe_finance_payment_run", "AND r.id = $3");

const ITEMS: &str = "SELECT t.run_id, t.id, t.invoice_id, COALESCE(i.invoice_number, '') AS invoice_number, \
    t.project_id, j.name AS project_name, t.contact_id, i.due_date, t.amount::text AS amount, \
    t.open_at_proposal::text AS open_at_proposal, t.payment_id \
    FROM oe_finance_payment_run_item t LEFT JOIN oe_finance_invoice i ON i.id = t.invoice_id \
    LEFT JOIN oe_projects_project j ON j.id = t.project_id WHERE t.run_id = ANY($1) ORDER BY t.created_at, t.id";

/// `_to_responses`, with the items and names of all the runs read at once.
async fn complete(ctx: &Ctx, db: &mut PgConnection, runs: &mut [Run]) -> Result<(), Stop> {
    let ids: Vec<&str> = runs.iter().map(|run| run.id.0.as_str()).collect();
    let items: Vec<Item> = sqlx::query_as(ITEMS).bind(&ids).fetch_all(db).await?;
    let contacts: Vec<String> = items.iter().filter_map(|item| item.contact_id.clone()).collect();
    let names = contact_names(ctx, &contacts).await?;
    let mut by_run: HashMap<String, Vec<Item>> = HashMap::new();
    for mut item in items {
        item.counterparty_name = item.contact_id.as_ref().and_then(|contact| names.get(contact).cloned());
        by_run.entry(item.run_id.clone()).or_default().push(item);
    }
    for run in runs {
        run.items = by_run.remove(&run.id.0).unwrap_or_default();
        run.item_count = run.items.len();
    }
    Ok(())
}

async fn runs(ctx: Ctx, user: Principal) -> Outcome {
    let status = ask::one_of(&ctx, "status", &STATUSES)?;
    let entity = ask::id(&ctx, "legal_entity_id")?;
    let mut items: Vec<Run> = sqlx::query_as(LIST)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(status)
        .bind(entity)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    complete(&ctx, &mut db, &mut items).await?;
    let total = items.len();
    Reply::json(&json!({ "items": items, "total": total }))
}

/// One run the caller can see; Python words the refusal of any other.
async fn visible(db: &mut PgConnection, user: &str, every: bool, run: &str) -> Result<Run, Stop> {
    sqlx::query_as(ONE).bind(user).bind(every).bind(run).fetch_optional(db).await?.ok_or(MISSING)
}

/// The run as it is now, with its items.
async fn answer(ctx: &Ctx, db: &mut PgConnection, user: &str, every: bool, run: &str) -> Result<Run, Stop> {
    let mut found = [visible(db, user, every, run).await?];
    complete(ctx, db, &mut found).await?;
    let [found] = found;
    Ok(found)
}

async fn run(ctx: Ctx, user: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    let mut found = answer(&ctx, &mut db, &user.id, user.is_admin(), ctx.id("run_id")?).await?;
    if matches!(found.status.as_str(), "draft" | "approved") {
        found.issues = check(&ctx, &mut db, &found, None).await?.into_iter().map(Issue::json).collect();
    }
    Reply::json(&found)
}

struct Issue {
    severity: &'static str,
    code: &'static str,
    message: String,
    item: Option<String>,
    invoice: Option<String>,
}

impl Issue {
    fn json(self) -> Value {
        json!({
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "item_id": self.item,
            "invoice_id": self.invoice,
        })
    }
}

/// The invoices of the other runs that are not yet paid.
const TAKEN: &str = "SELECT t.invoice_id FROM oe_finance_payment_run_item t \
    JOIN oe_finance_payment_run r ON r.id = t.run_id WHERE r.status IN ('draft', 'approved') AND r.id <> $1";

const RELEASE_RULED: &str = "SELECT EXISTS (SELECT 1 FROM oe_finance_payment_run_item t \
    JOIN oe_finance_invoice i ON i.id = t.invoice_id WHERE t.run_id = $1 AND i.invoice_direction = 'payable' \
    AND (i.purchase_order_id IS NOT NULL OR COALESCE(i.metadata->>'po_id', '') <> '' \
    OR (i.metadata->>'source' = 'subcontract_payment_application' \
    AND COALESCE(i.metadata->>'payment_application_id', '') <> '')))";

/// `check_run`, for a run no release rule speaks about.
async fn check(ctx: &Ctx, db: &mut PgConnection, run: &Run, approver: Option<&str>) -> Result<Vec<Issue>, Stop> {
    let ruled: bool = sqlx::query_scalar(RELEASE_RULED).bind(&run.id.0).fetch_one(&mut *db).await?;
    if ruled {
        return Err(Stop::Forward("the release rules check an order or a pay application"));
    }
    let ids: Vec<&str> = run.items.iter().map(|item| item.invoice_id.0.as_str()).collect();
    let found = aged::load(ctx, Wanted { invoices: Some(&ids), ..Wanted::default() }).await?;
    let invoices: HashMap<&str, &aged::Invoice> = found.iter().map(|i| (i.row.id.as_str(), i)).collect();
    let elsewhere: HashSet<String> =
        sqlx::query_scalar(TAKEN).bind(&run.id.0).fetch_all(db).await?.into_iter().collect();
    let paid_on = day(&run.payment_date).ok_or(Stop::Forward("a payment day Python reads"))?;
    let mut issues = Vec::new();
    if run.items.is_empty() {
        issues.push(Issue {
            severity: "error",
            code: "empty_run",
            message: "The run has no invoices to pay.".to_owned(),
            item: None,
            invoice: None,
        });
    }
    for item in &run.items {
        let invoice = invoices.get(item.invoice_id.0.as_str()).copied();
        let number = invoice.map(|invoice| invoice.row.invoice_number.as_str()).filter(|number| !number.is_empty());
        let reference = number.unwrap_or(&item.invoice_id.0);
        let mut issue = |code: &'static str, message: String| {
            issues.push(Issue {
                severity: "error",
                code,
                message,
                item: Some(item.id.0.clone()),
                invoice: Some(item.invoice_id.0.clone()),
            });
        };
        let amount = Num::read(&item.amount)?.ok_or(MISSING)?;
        if !amount.is_positive() {
            issue("amount_not_positive", format!("Invoice {reference}: the amount to pay must be more than zero."));
        }
        let Some(invoice) = invoice else {
            issue("invoice_missing", format!("Invoice {reference} no longer exists."));
            continue;
        };
        if elsewhere.contains(&item.invoice_id.0) {
            issue(
                "in_another_run",
                format!("Invoice {reference} is also in another payment run that is not yet paid."),
            );
        }
        let row = &invoice.row;
        if row.direction != "payable" {
            issue("not_a_supplier_invoice", format!("Invoice {reference} is not a supplier invoice."));
            continue;
        }
        if !matches!(row.status.as_str(), "pending" | "approved" | "sent") {
            let status = &row.status;
            issue("invoice_not_payable", format!("Invoice {reference} is {status}, so it cannot be paid in a run."));
            continue;
        }
        if row.currency_code != run.currency_code {
            let own = if row.currency_code.is_empty() { "no currency" } else { &row.currency_code };
            let wanted = &run.currency_code;
            issue("currency_mismatch", format!("Invoice {reference} is in {own}, the run pays in {wanted}."));
            continue;
        }
        let due = aged::open(invoice, paid_on)?.due;
        if amount.compare(due)?.is_gt() {
            let (amount, due) = (&item.amount, Plain(due));
            let message = format!("Invoice {reference}: {amount} is more than the {due} still open on it.");
            issue("amount_over_open", message);
        }
    }
    let author = run.created_by.as_deref().filter(|author| !author.is_empty());
    if author.is_some() && author == approver {
        issues.push(Issue {
            severity: "warning",
            code: "same_person",
            message: "The person approving this run also drew it up.".to_owned(),
            item: None,
            invoice: None,
        });
    }
    Ok(issues)
}

/// The reply and history every change of a run ends with.
fn finish(
    change: Change,
    mut run: Run,
    issues: Vec<Issue>,
    action: &'static str,
    more: Value,
) -> Result<Written, Stop> {
    run.issues = issues.into_iter().map(Issue::json).collect();
    let mut metadata = Map::new();
    metadata.insert("run_number".to_owned(), json!(run.run_number));
    metadata.extend(more.as_object().cloned().unwrap_or_default());
    let reply = Reply::json(&run)?;
    let reply = if action == "created" { reply.created() } else { reply };
    let history = History::Rows(vec![Activity {
        entity_type: "payment_run",
        entity_id: run.id.0.clone(),
        action,
        module: None,
        metadata,
    }])
    .because(format!("Payment run {} {action}", run.run_number));
    Ok(change.done(reply, history, Events::Silent("payment runs publish none")))
}

struct NewRun {
    entity: Option<String>,
    currency: String,
    payment_date: String,
    due_by: String,
    note: Option<String>,
}

impl Input for NewRun {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let real = |value: &Value| body::stripped(10, 10)(value).filter(|text| day(text).is_some());
        let currency: String = fields.get("currency_code", body::stripped(3, 3))?.required()?;
        if !currency.bytes().all(|b| b.is_ascii_alphabetic()) {
            return Err(Stop::Forward("Python words the wrong currency"));
        }
        let payment_date: String = fields.get("payment_date", real)?.required()?;
        Ok(Self {
            entity: fields.get("legal_entity_id", id)?.optional(),
            currency: currency.to_ascii_uppercase(),
            due_by: fields.get("due_by", real)?.optional().unwrap_or_else(|| payment_date.clone()),
            payment_date,
            note: fields.get("note", body::stripped(0, 2000))?.optional(),
        })
    }
}

async fn create(ctx: Ctx, user: Principal, new: NewRun, mut change: Change) -> Result<Written, Stop> {
    let statuses = ["pending", "approved", "sent"];
    let wanted = Wanted {
        statuses: Some(&statuses),
        scope: Some(&user),
        entity: new.entity.as_deref(),
        direction: Some("payable"),
        currency: Some(&new.currency),
        unassigned: new.entity.is_none(),
        ..Wanted::default()
    };
    let invoices = aged::load(&ctx, wanted).await?;
    let taken: HashSet<String> = sqlx::query_scalar(TAKEN).bind("").fetch_all(change.db()).await?.into_iter().collect();
    let paid_on = day(&new.payment_date).ok_or(MISSING)?;
    let mut picked = Vec::new();
    for invoice in invoices.iter().filter(|invoice| !taken.contains(&invoice.row.id)) {
        let balance = aged::open(invoice, paid_on)?;
        if !balance.due.is_positive() {
            continue;
        }
        let scheduled = invoice.row.scheduled.clone().filter(|day| !day.is_empty());
        let pay_on = scheduled.or(balance.due_date);
        if pay_on.as_ref().is_some_and(|pay_on| *pay_on > new.due_by) {
            continue;
        }
        picked.push((pay_on.unwrap_or_default(), &invoice.row, balance.due));
    }
    if picked.is_empty() {
        return Err(Stop::Forward("Python words that nothing falls due"));
    }
    picked.sort_by(|a, b| (&a.0, &a.1.id).cmp(&(&b.0, &b.1.id)));
    let mut count: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_finance_payment_run").fetch_one(change.db()).await?;
    let number = loop {
        count += 1;
        let number = format!("PAY-{count:04}");
        let used: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_finance_payment_run WHERE run_number = $1)")
                .bind(&number)
                .fetch_one(change.db())
                .await?;
        if !used {
            break number;
        }
    };
    let run = new_id();
    sqlx::query(
        "INSERT INTO oe_finance_payment_run (id, run_number, legal_entity_id, currency_code, payment_date, \
         due_by, status, note, created_by) VALUES ($1, $2, $3, $4, $5, $6, 'draft', $7, $8)",
    )
    .bind(&run)
    .bind(&number)
    .bind(new.entity.as_deref())
    .bind(&new.currency)
    .bind(&new.payment_date)
    .bind(&new.due_by)
    .bind(new.note.as_deref())
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let mut order = Vec::new();
    for (_, row, due) in &picked {
        sqlx::query(
            "INSERT INTO oe_finance_payment_run_item (id, run_id, invoice_id, project_id, contact_id, amount, \
             open_at_proposal) VALUES ($1, $2, $3, $4, $5, $6::numeric, $6::numeric)",
        )
        .bind(new_id())
        .bind(&run)
        .bind(&row.id)
        .bind(&row.project_id)
        .bind(row.contact_id.as_deref())
        .bind(Plain(*due).to_string())
        .execute(change.db())
        .await?;
        order.push(row.id.clone());
    }
    let mut found = answer(&ctx, change.db(), &user.id, user.is_admin(), &run).await?;
    found.items.sort_by_key(|item| order.iter().position(|id| *id == item.invoice_id.0));
    let issues = check(&ctx, change.db(), &found, None).await?;
    let items = found.items.len();
    finish(change, found, issues, "created", json!({ "items": items }))
}

/// Lock the run, then check that the caller sees it and that it is in one of the states.
async fn locked(ctx: &Ctx, user: &Principal, change: &mut Change, states: &[&str]) -> Result<Run, Stop> {
    let run = ctx.id("run_id")?;
    sqlx::query("SELECT id FROM oe_finance_payment_run WHERE id = $1 FOR NO KEY UPDATE")
        .bind(run)
        .execute(change.db())
        .await?;
    let found = answer(ctx, change.db(), &user.id, user.is_admin(), run).await?;
    if !states.contains(&found.status.as_str()) {
        return Err(Stop::Forward("Python words the wrong state"));
    }
    Ok(found)
}

struct Amount(Num);

impl Input for Amount {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let text: String = fields.get("amount", body::text(0, 50))?.required()?;
        let amount = Num::read(&text)?.filter(|amount| amount.is_positive());
        Ok(Self(amount.ok_or(Stop::Forward("Python words the wrong amount"))?.round_even(2)?))
    }
}

async fn change_item(ctx: Ctx, user: Principal, new: Amount, mut change: Change) -> Result<Written, Stop> {
    let found = locked(&ctx, &user, &mut change, &["draft"]).await?;
    let item = ctx.id("item_id")?;
    let invoice = found.items.iter().find(|i| i.id.0 == item).ok_or(MISSING)?.invoice_id.0.clone();
    let ids = [invoice.as_str()];
    let loaded = aged::load(&ctx, Wanted { invoices: Some(&ids), ..Wanted::default() }).await?;
    let paid_on = day(&found.payment_date).ok_or(MISSING)?;
    let due = aged::open(loaded.first().ok_or(MISSING)?, paid_on)?.due;
    if new.0.compare(due)?.is_gt() {
        return Err(Stop::Forward("Python words the amount over what is open"));
    }
    let amount = Plain(new.0).to_string();
    sqlx::query(
        "UPDATE oe_finance_payment_run_item SET amount = $1::numeric, updated_at = clock_timestamp() WHERE id = $2",
    )
    .bind(&amount)
    .bind(item)
    .execute(change.db())
    .await?;
    let found = answer(&ctx, change.db(), &user.id, user.is_admin(), &found.id.0).await?;
    let issues = check(&ctx, change.db(), &found, None).await?;
    finish(change, found, issues, "item_changed", json!({ "invoice_id": invoice, "amount": amount }))
}

async fn remove_item(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let found = locked(&ctx, &user, &mut change, &["draft"]).await?;
    let item = ctx.id("item_id")?;
    let invoice = found.items.iter().find(|i| i.id.0 == item).ok_or(MISSING)?.invoice_id.0.clone();
    sqlx::query("DELETE FROM oe_finance_payment_run_item WHERE id = $1").bind(item).execute(change.db()).await?;
    // Python checks what the caller sees before the removal only.
    let found = answer(&ctx, change.db(), &user.id, true, &found.id.0).await?;
    let issues = check(&ctx, change.db(), &found, None).await?;
    finish(change, found, issues, "item_removed", json!({ "invoice_id": invoice }))
}

async fn approval(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let found = locked(&ctx, &user, &mut change, &["draft"]).await?;
    let issues = check(&ctx, change.db(), &found, Some(&user.id)).await?;
    if issues.iter().any(|issue| issue.severity == "error") {
        return Err(Stop::Forward("Python words why the run cannot be approved"));
    }
    sqlx::query(
        "UPDATE oe_finance_payment_run SET status = 'approved', approved_by = $1, \
         approved_at = to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS') || '+00:00', \
         updated_at = clock_timestamp() WHERE id = $2",
    )
    .bind(&user.id)
    .bind(&found.id.0)
    .execute(change.db())
    .await?;
    let warnings: Vec<&str> = issues.iter().map(|issue| issue.code).collect();
    let more = json!({ "warnings": warnings });
    let found = answer(&ctx, change.db(), &user.id, user.is_admin(), &found.id.0).await?;
    finish(change, found, issues, "approved", more)
}

async fn cancel(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let found = locked(&ctx, &user, &mut change, &["draft", "approved"]).await?;
    sqlx::query("UPDATE oe_finance_payment_run SET status = 'cancelled', updated_at = clock_timestamp() WHERE id = $1")
        .bind(&found.id.0)
        .execute(change.db())
        .await?;
    let found = answer(&ctx, change.db(), &user.id, user.is_admin(), &found.id.0).await?;
    finish(change, found, Vec::new(), "cancelled", json!({}))
}

/// The invoices of a run, locked so that no second payment is weighed against the same balance.
const LOCKED: &str = "SELECT i.id FROM oe_finance_invoice i WHERE i.id IN \
    (SELECT t.invoice_id FROM oe_finance_payment_run_item t WHERE t.run_id = $1) ORDER BY i.id FOR NO KEY UPDATE";

async fn execute(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    // The run stays locked to the end: a second execution finds it executed.
    let found = locked(&ctx, &user, &mut change, &["approved"]).await?;
    sqlx::query(LOCKED).bind(&found.id.0).execute(change.db()).await?;
    let issues = check(&ctx, change.db(), &found, None).await?;
    if issues.iter().any(|issue| issue.severity == "error") {
        return Err(Stop::Forward("Python words why the run cannot be paid"));
    }
    let mut history = Vec::new();
    for item in &found.items {
        let key = format!("payment-run:{}", item.id.0);
        let replayed: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_finance_payment WHERE idempotency_key = $1)")
                .bind(&key)
                .fetch_one(change.db())
                .await?;
        if replayed {
            return Err(Stop::Forward("a payment of this item is already recorded"));
        }
        let (project, currency): (String, Option<String>) =
            sqlx::query_as("SELECT project_id, currency_code FROM oe_finance_invoice WHERE id = $1")
                .bind(&item.invoice_id.0)
                .fetch_one(change.db())
                .await?;
        if currency.is_some_and(|currency| !currency.is_empty() && currency != found.currency_code) {
            return Err(Stop::Forward("another currency without a rate"));
        }
        let payment = new_id();
        let note = json!({ "payment_run_id": found.id.0, "payment_run_number": found.run_number });
        sqlx::query(
            "INSERT INTO oe_finance_payment (id, invoice_id, payment_date, amount, currency_code, \
             exchange_rate_snapshot, reference, idempotency_key, is_refund, withholding_amount, source_claim_id, \
             metadata) SELECT $1, $2, $3, $4::numeric, $5, 1, $6, $7, false, 0, source_claim_id, \
             $8::text::json FROM oe_finance_invoice WHERE id = $2",
        )
        .bind(&payment)
        .bind(&item.invoice_id.0)
        .bind(&found.payment_date)
        .bind(&item.amount)
        .bind(&found.currency_code)
        .bind(&found.run_number)
        .bind(&key)
        .bind(note.to_string())
        .execute(change.db())
        .await?;
        sqlx::query(
            "UPDATE oe_finance_payment_run_item SET payment_id = $1, updated_at = clock_timestamp() \
                     WHERE id = $2",
        )
        .bind(&payment)
        .bind(&item.id.0)
        .execute(change.db())
        .await?;
        budget_sync::sync(change.db(), &project).await?;
        let metadata = json!({
            "invoice_id": item.invoice_id.0,
            "amount": item.amount,
            "currency_code": found.currency_code,
            "payment_date": found.payment_date,
            "reference": found.run_number,
        });
        history.push(
            History::Rows(vec![Activity {
                entity_type: "payment",
                entity_id: payment,
                action: "created",
                module: None,
                metadata: metadata.as_object().cloned().unwrap_or_default(),
            }])
            .because("Payment recorded via create_payment()"),
        );
    }
    let ids: Vec<&str> = found.items.iter().map(|item| item.invoice_id.0.as_str()).collect();
    let invoices = aged::load_on(change.db(), Wanted { invoices: Some(&ids), ..Wanted::default() }).await?;
    let paid_on = day(&found.payment_date).ok_or(Stop::Forward("a payment day Python reads"))?;
    let currencies = ctx.registry::<Currencies>(Currencies::FILE)?;
    let reason = format!("Paid in payment run {}", found.run_number);
    let mut events = Vec::new();
    for invoice in &invoices {
        let row = &invoice.row;
        if matches!(row.status.as_str(), "approved" | "sent") && !aged::open(invoice, paid_on)?.is_open() {
            let paid = settle::pay_invoice(change.db(), &currencies, &row.id, &reason).await?;
            history.push(paid.history);
            events.extend(paid.events);
        }
    }
    sqlx::query(
        "UPDATE oe_finance_payment_run SET status = 'executed', executed_by = $1, \
         executed_at = to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS') || '+00:00', \
         updated_at = clock_timestamp() WHERE id = $2",
    )
    .bind(&user.id)
    .bind(&found.id.0)
    .execute(change.db())
    .await?;
    let found = answer(&ctx, change.db(), &user.id, user.is_admin(), &found.id.0).await?;
    let metadata = json!({ "run_number": found.run_number, "payments": found.items.len() });
    history.push(
        History::Rows(vec![Activity {
            entity_type: "payment_run",
            entity_id: found.id.0.clone(),
            action: "executed",
            module: None,
            metadata: metadata.as_object().cloned().unwrap_or_default(),
        }])
        .because(format!("Payment run {} executed", found.run_number)),
    );
    let events = if events.is_empty() { Events::Silent("no invoice was settled") } else { Events::Send(events) };
    Ok(change.done(Reply::json(&found)?, History::Several(history), events))
}
