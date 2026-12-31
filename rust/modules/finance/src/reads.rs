//! Budget lines, one invoice, connectors and their history, the trail of a captured invoice and the
//! booking export batches.

use std::collections::HashMap;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Field, Fields, History, Input, Module, Outcome, Principal, Reply, Rule, State, Stop,
    Update, Written, ask,
    body::{id, stripped},
    json::truthy,
    moment, new_id,
    num::{Num, Plain, sure},
    projects,
    stored::{Id, Record, Stored, failed},
    text::is_id,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

use oe_core::finance::budget_sync;

use crate::{Config, MISSING, SyncLog, guard, named};

const READ: &str = "finance.read";

pub(crate) fn routes(module: Module) -> Module {
    let by = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record or of the query",
    };
    let connector = by("finance.connector.read");
    module
        .get("list_budgets", "/api/v1/finance/budgets/", by(READ), State::On, budgets)
        .write_body(
            "update_budget",
            Method::PATCH,
            "/api/v1/finance/budgets/{budget_id}",
            by("finance.update"),
            State::On,
            update_budget,
        )
        .write_body(
            "create_budget",
            Method::POST,
            "/api/v1/finance/budgets/",
            Access::ProjectInBody { permission: Some("finance.create"), rule: Rule::Shared },
            State::On,
            create_budget,
        )
        .get("get_invoice", "/api/v1/finance/{invoice_id}", by(READ), State::On, invoice)
        .get(
            "get_receivable_for_claim",
            "/api/v1/finance/claims/{claim_id}/receivable-invoice/",
            by(READ),
            State::On,
            receivable,
        )
        .get("list_connectors", "/api/v1/finance/connectors/", connector, State::On, connectors)
        .get("list_connector_logs", "/api/v1/finance/connectors/{config_id}/logs/", connector, State::On, logs)
        .get("capture_audit", "/api/v1/finance/inbox/{capture_id}/audit", by("finance.capture.read"), State::On, audit)
        .get("list_batches", "/api/v1/finance/booking-exports/", connector, State::On, batches)
}

#[derive(Serialize, FromRow)]
struct Budget {
    id: Id,
    project_id: Id,
    wbs_id: Option<String>,
    #[sqlx(default)]
    wbs_label: Option<String>,
    category: Option<String>,
    currency_code: String,
    original_budget: String,
    revised_budget: String,
    committed: String,
    actual: String,
    forecast_final: String,
    #[sqlx(skip)]
    variance: String,
    #[sqlx(skip)]
    consumed_pct: f64,
    #[sqlx(skip)]
    warning_level: &'static str,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

macro_rules! select_budgets {
    ($rest:literal) => {
        concat!(
            "SELECT b.id, b.project_id, b.wbs_id, b.category, b.currency_code, ",
            "b.original_budget::text AS original_budget, b.revised_budget::text AS revised_budget, ",
            "b.committed::text AS committed, b.actual::text AS actual, b.forecast_final::text AS forecast_final, ",
            "COALESCE(NULLIF(b.metadata::text, 'null'), '{}') AS metadata, ",
            moment!("b.created_at"),
            " AS created_at, ",
            moment!("b.updated_at"),
            " AS updated_at FROM oe_finance_budget b ",
            $rest
        )
    };
}

/// `$1` the named project; without one `$2` the caller and `$3` whether an administrator.
const BUDGETS: &str = select_budgets!(
    "WHERE CASE WHEN $1::text IS NOT NULL THEN b.project_id = $1 ELSE $3 OR b.project_id IN \
     (SELECT j.id FROM oe_projects_project j WHERE j.owner_id = $2 \
     OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
     WHERE m.user_id = $2) \
     OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
     IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $2)) END \
     AND ($4::text IS NULL OR b.category = $4) ORDER BY b.created_at DESC, b.id"
);

const BUDGET: &str = select_budgets!("WHERE b.id = $1");

fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored amount that is no number"))
}

/// `BudgetResponse.model_post_init`.
fn derive(line: &mut Budget) -> Result<(), Stop> {
    let revised = number(&line.revised_budget)?;
    let actual = number(&line.actual)?;
    let forecast = number(&line.forecast_final)?;
    let outturn = if forecast.is_positive() { forecast } else { number(&line.committed)?.plus(actual)? };
    line.variance = Plain(revised.minus(outturn)?).to_string();
    let revised = revised.float()?;
    let (consumed, committed) = if revised > 0.0 {
        let consumed = format!("{:.1}", actual.float()? / revised * 100.0);
        let consumed = consumed.parse().map_err(|_| Stop::Forward("a share that is no number"))?;
        (consumed, outturn.float()? / revised * 100.0)
    } else {
        (0.0, 0.0)
    };
    line.consumed_pct = sure(consumed)?;
    line.warning_level = if committed >= 95.0 {
        "critical"
    } else if committed >= 80.0 {
        "caution"
    } else {
        "normal"
    };
    Ok(())
}

async fn budgets(ctx: Ctx, user: Principal) -> Outcome {
    let project = named(&ctx, &user).await?;
    let mut items: Vec<Budget> = sqlx::query_as(BUDGETS)
        .bind(project)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(ctx.query("category"))
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut nodes = Vec::new();
    for line in &items {
        let text = line.wbs_id.as_deref().unwrap_or_default().trim();
        if is_id(text) {
            nodes.push(text.to_owned());
        } else {
            let bare: String = text.replace("urn:", "").replace("uuid:", "").replace(['{', '}', '-'], "");
            if bare.len() == 32 && bare.bytes().all(|b| b.is_ascii_hexdigit()) {
                return Err(Stop::Forward("a WBS id in another spelling"));
            }
        }
    }
    let mut labels: Vec<(String, String)> = Vec::new();
    if !nodes.is_empty() {
        labels = sqlx::query_as("SELECT id, code || E'\\x1f' || name FROM oe_projects_wbs WHERE id = ANY($1)")
            .bind(&nodes)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
        for label in &mut labels {
            label.1 = joined(&label.1);
        }
        let positions: Vec<(String, String)> = sqlx::query_as(
            "SELECT id, ordinal || E'\\x1f' || description FROM oe_boq_position \
             WHERE id = ANY($1) AND id NOT IN (SELECT id FROM oe_projects_wbs)",
        )
        .bind(&nodes)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
        labels.extend(positions.into_iter().map(|(id, parts)| (id, joined(&parts).chars().take(120).collect())));
    }
    for line in &mut items {
        derive(line)?;
        let node = line.wbs_id.as_deref().unwrap_or_default().trim();
        line.wbs_label = labels.iter().find(|(id, _)| id == node).map(|(_, label)| label.clone());
    }
    let total = items.len();
    Reply::json(&json!({ "items": items, "total": total }))
}

/// The two parts stripped, the empty one left out.
fn joined(parts: &str) -> String {
    parts.split('\u{1f}').map(str::trim).filter(|part| !part.is_empty()).collect::<Vec<_>>().join(" ")
}

const AMOUNTS: [&str; 5] = ["original_budget", "revised_budget", "committed", "actual", "forecast_final"];

struct BudgetChange {
    wbs_id: Field<String>,
    category: Field<String>,
    currency_code: Field<String>,
    amounts: [Field<String>; 5],
}

/// A plain amount of at most two places, which the column keeps as it was sent.
pub(crate) fn money(value: &Value) -> Option<String> {
    let text = value.as_str()?.trim();
    let (whole, part) = text.split_once('.').unwrap_or((text, ""));
    let digits = |part: &str| part.bytes().all(|b| b.is_ascii_digit());
    (text.len() <= 50 && !whole.is_empty() && whole.len() <= 16 && part.len() <= 2 && digits(whole) && digits(part))
        .then(|| text.to_owned())
}

impl Input for BudgetChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The metadata is merged with the drawdowns the risk register keeps in it.
        if fields.get("metadata", |value| Some(value.clone()))?.sent().is_some() {
            return Err(Stop::Forward("metadata is merged by Python"));
        }
        let mut amounts = [const { Field::Absent }; 5];
        for (slot, name) in amounts.iter_mut().zip(AMOUNTS) {
            *slot = fields.get(name, money)?;
        }
        Ok(Self {
            wbs_id: fields.get("wbs_id", stripped(0, 36))?,
            category: fields.get("category", stripped(0, 100))?,
            currency_code: fields.get("currency_code", stripped(0, 3))?,
            amounts,
        })
    }
}

struct NewBudget {
    project: String,
    wbs_id: Option<String>,
    category: Option<String>,
    currency_code: String,
    amounts: [String; 5],
}

impl Input for NewBudget {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // A sent map loses the drawdown keys, which Python does.
        if fields.get("metadata", |value| Some(value.clone()))?.sent().is_some() {
            return Err(Stop::Forward("metadata is cleaned by Python"));
        }
        let mut amounts = [const { String::new() }; 5];
        for (slot, name) in amounts.iter_mut().zip(AMOUNTS) {
            *slot = fields.get(name, money)?.or("0".to_owned())?;
        }
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            wbs_id: fields.get("wbs_id", stripped(0, 36))?.optional(),
            category: fields.get("category", stripped(0, 100))?.optional(),
            currency_code: fields.get("currency_code", stripped(0, 3))?.or(String::new())?,
            amounts,
        })
    }
}

async fn create_budget(_: Ctx, _: Principal, sent: NewBudget, mut change: Change) -> Result<Written, Stop> {
    let [original, mut revised, committed, actual, forecast] = sent.amounts;
    if number(&revised)?.is_zero() && !number(&original)?.is_zero() {
        revised.clone_from(&original);
    }
    let budget = new_id();
    let written = sqlx::query(
        "INSERT INTO oe_finance_budget (id, project_id, wbs_id, category, currency_code, original_budget, \
         revised_budget, committed, actual, forecast_final, metadata) \
         VALUES ($1, $2, $3, $4, COALESCE(NULLIF($5, ''), \
         (SELECT currency FROM oe_projects_project WHERE id = $2), ''), $6::numeric, $7::numeric, $8::numeric, \
         $9::numeric, $10::numeric, '{\"budget_sync\": \"1\"}'::json) ON CONFLICT DO NOTHING",
    )
    .bind(&budget)
    .bind(&sent.project)
    .bind(&sent.wbs_id)
    .bind(&sent.category)
    .bind(&sent.currency_code)
    .bind(&original)
    .bind(&revised)
    .bind(&committed)
    .bind(&actual)
    .bind(&forecast)
    .execute(change.db())
    .await?;
    if written.rows_affected() == 0 {
        return Err(Stop::Forward("a budget line of this place exists"));
    }
    budget_sync::sync(change.db(), &sent.project).await?;
    let mut line: Budget = sqlx::query_as(BUDGET).bind(&budget).fetch_one(change.db()).await?;
    derive(&mut line)?;
    Ok(change.done(
        Reply::json(&line)?.created(),
        History::Silent("Python keeps none for a new budget line"),
        Events::Silent("Python publishes none"),
    ))
}

async fn update_budget(ctx: Ctx, user: Principal, sent: BudgetChange, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("budget_id")?;
    let found: Option<(String, bool)> = sqlx::query_as(
        "SELECT project_id, COALESCE(metadata::text LIKE '%contingency_drawdown%', false) \
         FROM oe_finance_budget WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let (project, drawn) = found.ok_or(MISSING)?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if drawn {
        return Err(Stop::Forward("a line with drawdowns is kept by Python"));
    }
    let mut update = Update::new("oe_finance_budget");
    for (column, field) in [("wbs_id", &sent.wbs_id), ("category", &sent.category)] {
        match field {
            Field::Absent => {}
            Field::Null => update.put(column, None::<String>, ""),
            Field::Is(text) => update.put(column, Some(text.clone()), ""),
        }
    }
    match &sent.currency_code {
        Field::Absent => {}
        Field::Null => return Err(Stop::Forward("a column that takes no null")),
        Field::Is(text) => update.put("currency_code", text.clone(), ""),
    }
    for (column, field) in AMOUNTS.into_iter().zip(&sent.amounts) {
        match field {
            Field::Absent => {}
            Field::Null => return Err(Stop::Forward("a column that takes no null")),
            Field::Is(text) => update.put(column, text.clone(), "::text::numeric"),
        }
    }
    if !update.changes() {
        return Err(Stop::Forward("nothing to change"));
    }
    let named = |field: &Field<String>| !matches!(field, Field::Absent);
    if named(&sent.wbs_id) || named(&sent.category) {
        // Another line of the same node and category is a conflict, which Python words.
        let taken: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_finance_budget o JOIN oe_finance_budget b ON b.id = $1 \
             WHERE o.id <> b.id AND o.project_id = b.project_id \
             AND o.wbs_id = CASE WHEN $2 THEN $3 ELSE b.wbs_id END \
             AND o.category = CASE WHEN $4 THEN $5 ELSE b.category END)",
        )
        .bind(id)
        .bind(named(&sent.wbs_id))
        .bind(match &sent.wbs_id {
            Field::Is(text) => Some(text.as_str()),
            _ => None,
        })
        .bind(named(&sent.category))
        .bind(match &sent.category {
            Field::Is(text) => Some(text.as_str()),
            _ => None,
        })
        .fetch_one(change.db())
        .await?;
        if taken {
            return Err(Stop::Forward("Python words the conflict"));
        }
    }
    update.run(id, change.db()).await?;
    let mut line: Budget = sqlx::query_as(BUDGET).bind(id).fetch_one(change.db()).await?;
    derive(&mut line)?;
    let reply = Reply::json(&line)?;
    let history = History::Silent("finance keeps no history of a budget line");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

#[derive(Serialize, FromRow)]
pub(crate) struct Line {
    pub(crate) id: Id,
    invoice_id: Id,
    description: String,
    pub(crate) quantity: String,
    unit: Option<String>,
    pub(crate) unit_rate: String,
    pub(crate) amount: String,
    wbs_id: Option<String>,
    cost_category: Option<String>,
    cost_line_id: Option<Id>,
    contract_line_id: Option<Id>,
    po_line_id: Option<Id>,
    ledger_account_code: Option<String>,
    cost_type: Option<String>,
    sort_order: i32,
    pub(crate) vat_rate: Option<String>,
    vat_category: Option<String>,
    created_at: String,
    updated_at: String,
}

pub(crate) const ITEMS: &str = concat!(
    "SELECT l.id, l.invoice_id, l.description, l.quantity::text AS quantity, l.unit, ",
    "l.unit_rate::text AS unit_rate, l.amount::text AS amount, l.wbs_id, l.cost_category, l.cost_line_id, ",
    "l.contract_line_id, l.po_line_id, l.ledger_account_code, l.cost_type, l.sort_order, ",
    "l.vat_rate::text AS vat_rate, l.vat_category, ",
    moment!("l.created_at"),
    " AS created_at, ",
    moment!("l.updated_at"),
    " AS updated_at FROM oe_finance_invoice_item l WHERE l.invoice_id = ANY($1) ",
    "ORDER BY l.sort_order, l.created_at, l.id"
);

#[derive(Serialize, FromRow)]
pub(crate) struct Invoice {
    pub(crate) id: Id,
    project_id: Id,
    contact_id: Option<String>,
    #[sqlx(skip)]
    counterparty_name: Option<String>,
    source_claim_id: Option<Id>,
    purchase_order_id: Option<Id>,
    subcontract_agreement_id: Option<Id>,
    invoice_direction: String,
    invoice_number: String,
    invoice_date: String,
    due_date: Option<String>,
    scheduled_payment_date: Option<String>,
    submitted_by: Option<Id>,
    submitted_at: Option<String>,
    approved_by: Option<Id>,
    approved_at: Option<String>,
    #[sqlx(skip)]
    submitted_by_name: Option<String>,
    #[sqlx(skip)]
    approved_by_name: Option<String>,
    released_at: Option<String>,
    released_by: Option<Id>,
    released_export_id: Option<Id>,
    #[sqlx(skip)]
    release_overdue: bool,
    currency_code: String,
    pub(crate) amount_subtotal: String,
    pub(crate) tax_amount: String,
    tax_components: Stored<Vec<Record>>,
    pub(crate) retention_amount: String,
    pub(crate) amount_total: String,
    tax_config_id: Option<String>,
    status: String,
    payment_terms_days: Option<String>,
    notes: Option<String>,
    category: Option<String>,
    document_ids: Stored<Vec<String>>,
    created_by: Option<Id>,
    pub(crate) metadata: Stored<Record>,
    #[sqlx(skip)]
    pub(crate) line_items: Vec<Line>,
    created_at: String,
    updated_at: String,
    /// Whether the day of the server decides `release_overdue`.
    #[serde(skip)]
    due: bool,
}

macro_rules! select_invoices {
    ($($rest:expr),+) => {
        concat!(
            "SELECT i.id, i.project_id, i.contact_id, i.source_claim_id, i.purchase_order_id, i.subcontract_agreement_id, ",
            "i.invoice_direction, i.invoice_number, i.invoice_date, i.due_date, i.scheduled_payment_date, i.submitted_by, ",
            "i.submitted_at, i.approved_by, i.approved_at, i.released_at, i.released_by, i.released_export_id, ",
            "i.currency_code, i.amount_subtotal::text AS amount_subtotal, i.tax_amount::text AS tax_amount, ",
            "COALESCE(NULLIF(i.tax_components::text, 'null'), '[]') AS tax_components, ",
            "i.retention_amount::text AS retention_amount, i.amount_total::text AS amount_total, i.tax_config_id, ",
            "i.status, i.payment_terms_days, i.notes, i.category, ",
            "COALESCE(NULLIF(i.document_ids::text, 'null'), '[]') AS document_ids, i.created_by, ",
            "COALESCE(NULLIF(i.metadata::text, 'null'), '{}') AS metadata, ",
            moment!("i.created_at"),
            " AS created_at, ",
            moment!("i.updated_at"),
            " AS updated_at, ",
            "(COALESCE(i.scheduled_payment_date, '') <> '' AND COALESCE(i.released_at, '') = '' ",
            "AND left(i.scheduled_payment_date, 10) <= to_char(now() + interval '1 day', 'YYYY-MM-DD')) AS due ",
            "FROM oe_finance_invoice i ",
            $($rest),+
        )
    };
}
pub(crate) use select_invoices;

pub(crate) const INVOICE: &str = select_invoices!("WHERE i.id = $1");

/// `invoice_po_link` and `invoice_agreement_link`: the column, or the older stamp in the metadata.
fn stamped(column: Option<Id>, metadata: &Record, key: &str) -> Result<Option<Id>, Stop> {
    match (column, metadata.get(key)) {
        (Some(id), _) => Ok(Some(id)),
        (None, Some(Value::String(text))) if is_id(text) => Ok(Some(Id(text.clone()))),
        (None, Some(value)) if truthy(value) => Err(Stop::Forward("an older link in another spelling")),
        _ => Ok(None),
    }
}

async fn answer(ctx: &Ctx, user: &Principal, id: &str) -> Outcome {
    let row: Invoice =
        sqlx::query_as(INVOICE).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?.ok_or(MISSING)?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    let mut rows = vec![row];
    complete(ctx, &mut rows).await?;
    Reply::json(rows.first().ok_or(MISSING)?)
}

/// What `_invoice_to_response` adds to the stored rows, read for all of them at once.
pub(crate) async fn complete(ctx: &Ctx, rows: &mut [Invoice]) -> Result<(), Stop> {
    let (mut ids, mut contacts, mut people) = (Vec::new(), Vec::new(), Vec::new());
    for row in rows.iter_mut() {
        if row.due {
            return Err(Stop::Forward("whether the release is overdue hangs on the server's day"));
        }
        if !row.document_ids.0.iter().all(|id| is_id(id)) {
            return Err(Stop::Forward("a document id in another spelling"));
        }
        row.purchase_order_id = stamped(row.purchase_order_id.take(), &row.metadata.0, "po_id")?;
        row.subcontract_agreement_id = stamped(row.subcontract_agreement_id.take(), &row.metadata.0, "agreement_id")?;
        ids.push(row.id.0.clone());
        contacts.extend(row.contact_id.clone().filter(|contact| !contact.is_empty()));
        people.extend(row.submitted_by.iter().chain(row.approved_by.iter()).map(|id| id.0.clone()));
    }
    let contacts = contact_names(ctx, &contacts).await?;
    let people: Vec<(String, Option<String>)> =
        sqlx::query_as("SELECT id, COALESCE(NULLIF(full_name, ''), email) FROM oe_users_user WHERE id = ANY($1)")
            .bind(&people)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    let lines: Vec<Line> = sqlx::query_as(ITEMS).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut by_invoice: HashMap<String, Vec<Line>> = HashMap::new();
    for line in lines {
        by_invoice.entry(line.invoice_id.0.clone()).or_default().push(line);
    }
    let person = |id: Option<&Id>| {
        let found = id.and_then(|id| people.iter().find(|(known, _)| *known == id.0));
        found.and_then(|(_, name)| name.clone())
    };
    for row in rows {
        row.counterparty_name = row.contact_id.as_ref().and_then(|contact| contacts.get(contact).cloned());
        row.submitted_by_name = person(row.submitted_by.as_ref());
        row.approved_by_name = person(row.approved_by.as_ref());
        row.line_items = by_invoice.remove(&row.id.0).unwrap_or_default();
    }
    Ok(())
}

/// A column that may be empty.
type Text = Option<String>;

/// `_fetch_counterparty_names`: the company, else the person, else the legal name, else the address.
pub(crate) async fn contact_names(ctx: &Ctx, ids: &[String]) -> Result<HashMap<String, String>, Stop> {
    let rows: Vec<(String, Text, Text, Text, Text, Text)> = sqlx::query_as(
        "SELECT id, company_name, legal_name, first_name, last_name, primary_email \
             FROM oe_contacts_contact WHERE id = ANY($1)",
    )
    .bind(ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let named = rows.into_iter().map(|(id, company, legal, first, last, email)| {
        let text = |part: &Option<String>| part.as_deref().unwrap_or_default().trim().to_owned();
        let person = [text(&first), text(&last)].into_iter().filter(|p| !p.is_empty()).collect::<Vec<_>>();
        let label = [text(&company), person.join(" "), text(&legal), text(&email)]
            .into_iter()
            .find(|label| !label.is_empty())
            .unwrap_or_default();
        (id, label)
    });
    Ok(named.collect())
}

async fn invoice(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("invoice_id")?;
    answer(&ctx, &user, id).await
}

async fn receivable(ctx: Ctx, user: Principal) -> Outcome {
    let found: Vec<String> = sqlx::query_scalar("SELECT id FROM oe_finance_invoice WHERE source_claim_id = $1 LIMIT 2")
        .bind(ctx.id("claim_id")?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    // Python takes whichever comes first.
    match found.as_slice() {
        [id] => answer(&ctx, &user, id).await,
        _ => Err(MISSING),
    }
}

async fn connectors(ctx: Ctx, user: Principal) -> Outcome {
    let project = named(&ctx, &user).await?;
    // The connectors of every project at once are left to Python for all but the administrator.
    if project.is_none() && !user.is_admin() {
        return Err(MISSING);
    }
    let items: Vec<Config> = sqlx::query_as(concat!(
        "SELECT c.id, c.project_id, c.name, c.connector_type, c.direction, c.is_active, c.auto_push, ",
        "COALESCE(NULLIF(c.auto_push_events::text, 'null'), '[]') AS auto_push_events, ",
        "COALESCE(NULLIF(c.settings::text, 'null'), '{}') AS settings, ",
        "COALESCE(c.credentials <> '', false) AS has_credentials, c.last_sync_at, c.last_sync_status, ",
        moment!("c.created_at"),
        " AS created_at, ",
        moment!("c.updated_at"),
        " AS updated_at FROM oe_finance_connector_config c ",
        "WHERE $1::text IS NULL OR c.project_id = $1 OR c.project_id IS NULL ORDER BY c.created_at DESC, c.id"
    ))
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total = items.len();
    Reply::json(&json!({ "items": items, "total": total }))
}

async fn logs(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("config_id")?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 200)?.unwrap_or(50);
    let project: Option<Option<Id>> =
        sqlx::query_scalar("SELECT project_id FROM oe_finance_connector_config WHERE id = $1")
            .bind(id)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    guard(&ctx, project.ok_or(MISSING)?.as_ref(), &user).await?;
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_finance_sync_log WHERE connector_config_id = $1")
        .bind(id)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let items: Vec<SyncLog> = sqlx::query_as(concat!(
        "SELECT l.id, l.connector_config_id, l.project_id, l.direction, l.trigger, l.triggered_by_event, l.status, ",
        "l.is_dry_run, l.records_in, l.records_out, ",
        "COALESCE(NULLIF(l.file_keys::text, 'null'), '[]') AS file_keys, ",
        "COALESCE(NULLIF(l.warnings::text, 'null'), '[]') AS warnings, ",
        "COALESCE(NULLIF(l.errors::text, 'null'), '[]') AS errors, ",
        "COALESCE(NULLIF(l.details::text, 'null'), '{}') AS details, l.job_run_id, l.started_at, l.finished_at, ",
        moment!("l.created_at"),
        " AS created_at, ",
        moment!("l.updated_at"),
        " AS updated_at FROM oe_finance_sync_log l WHERE l.connector_config_id = $1 ",
        "ORDER BY l.started_at DESC, l.id LIMIT $2 OFFSET $3"
    ))
    .bind(id)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&json!({ "items": items, "total": total }))
}

#[derive(Serialize, FromRow)]
struct Entry {
    action: String,
    from_status: Option<String>,
    to_status: Option<String>,
    reason: Option<String>,
    actor_id: Option<Id>,
    created_at: String,
    metadata: Stored<Record>,
}

const TRAIL: &str = concat!(
    "SELECT a.action, a.from_status, a.to_status, a.reason, a.actor_id, ",
    moment!("a.created_at"),
    " AS created_at, COALESCE(NULLIF(a.metadata::text, 'null'), '{}') AS metadata FROM oe_activity_log a ",
    "WHERE a.entity_type = 'finance_captured_invoice' AND a.entity_id = $1 ORDER BY a.created_at, a.id LIMIT 100"
);

async fn audit(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("capture_id")?;
    let project: Option<Option<Id>> =
        sqlx::query_scalar("SELECT project_id FROM oe_finance_captured_invoice WHERE id = $1")
            .bind(id)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    guard(&ctx, project.ok_or(MISSING)?.as_ref(), &user).await?;
    let items: Vec<Entry> = sqlx::query_as(TRAIL).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let total = items.len();
    Reply::json(&json!({ "items": items, "total": total }))
}

#[derive(Serialize, FromRow)]
struct Batch {
    id: Id,
    number: i32,
    connector_type: String,
    period_from: String,
    period_to: String,
    reexport: bool,
    invoice_count: i32,
    row_count: i32,
    total_amount: String,
    filename: String,
    sha256: String,
    created_at: String,
}

/// `$1` whether an administrator, `$2` the caller. A batch with an invoice of a project the caller
/// cannot open is not listed.
macro_rules! seen {
    () => {
        " FROM oe_finance_booking_batch b WHERE $1 OR NOT EXISTS (SELECT 1 FROM oe_finance_booking_batch_item i \
         JOIN oe_finance_captured_invoice c ON c.id = i.invoice_id WHERE i.batch_id = b.id AND c.project_id NOT IN \
         (SELECT j.id FROM oe_projects_project j WHERE j.owner_id = $2 \
         OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
         WHERE m.user_id = $2) \
         OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
         IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $2)))"
    };
}

async fn batches(ctx: Ctx, user: Principal) -> Outcome {
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(50);
    let total: i64 = sqlx::query_scalar(concat!("SELECT count(*)", seen!()))
        .bind(user.is_admin())
        .bind(&user.id)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let items: Vec<Batch> = sqlx::query_as(concat!(
        "SELECT b.id, b.number, b.connector_type, b.period_from::text AS period_from, b.period_to::text AS period_to, ",
        "b.reexport, b.invoice_count, b.row_count, b.total_amount::text AS total_amount, b.filename, b.sha256, ",
        moment!("b.created_at"),
        " AS created_at",
        seen!(),
        " ORDER BY b.number DESC, b.id LIMIT $3 OFFSET $4"
    ))
    .bind(user.is_admin())
    .bind(&user.id)
    .bind(limit)
    .bind(offset)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&json!({ "items": items, "total": total, "offset": offset, "limit": limit }))
}
