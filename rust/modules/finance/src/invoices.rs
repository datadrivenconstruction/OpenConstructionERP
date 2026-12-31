//! `POST /finance/` and `PATCH /finance/{id}`: a draft or submitted invoice with its lines, and a
//! change of an invoice's header. Whatever needs the posting rules, an order, an agreement,
//! documents, several taxes, a country tax rate, a position or new lines is Python's.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Field, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Written,
    body::{self, id, stripped},
    new_id,
    num::Num,
    projects,
    stored::Record,
};
use serde_json::{Map, Value};
use sqlx::PgConnection;

use oe_core::finance::budget_sync;

use crate::{MISSING, reads};

pub(crate) fn routes(module: Module) -> Module {
    let change = Access::NoProject {
        permission: Some("finance.update"),
        reason: "the handler checks the project of the invoice",
    };
    let module = module.write_body(
        "update_invoice",
        Method::PATCH,
        "/api/v1/finance/{invoice_id}",
        change,
        State::On,
        update_invoice,
    );
    module.write_body(
        "create_invoice",
        Method::POST,
        "/api/v1/finance/",
        Access::ProjectInBody { permission: Some("finance.create"), rule: Rule::Shared },
        State::On,
        create_invoice,
    )
}

/// A plain non-negative decimal of at most `places`, which the answer repeats as it was sent.
fn plain(places: usize) -> impl Fn(&Value) -> Option<String> {
    move |value| {
        let text = value.as_str()?.trim();
        let (whole, part) = text.split_once('.').unwrap_or((text, ""));
        let digits = |part: &str| part.bytes().all(|b| b.is_ascii_digit());
        (!whole.is_empty()
            && whole.len() <= 12
            && (whole == "0" || !whole.starts_with('0'))
            && part.len() <= places
            && !text.ends_with('.')
            && digits(whole)
            && digits(part))
        .then(|| text.to_owned())
    }
}

/// `^(\d{4}-\d{2}-\d{2})?$`
fn dated(value: &Value) -> Option<String> {
    let text = value.as_str()?.trim();
    let shaped = text.len() == 10
        && text.bytes().enumerate().all(|(at, b)| if at == 4 || at == 7 { b == b'-' } else { b.is_ascii_digit() });
    (text.is_empty() || shaped).then(|| text.to_owned())
}

struct NewLine {
    description: String,
    quantity: String,
    unit: Option<String>,
    unit_rate: String,
    amount: String,
    wbs_id: Option<String>,
    cost_category: Option<String>,
    sort_order: i32,
    vat_rate: Option<String>,
}

/// One entry of `line_items`. `None` for anything that needs a lookup or a validator of Python's.
fn line(value: &Value) -> Option<NewLine> {
    let fields = value.as_object()?;
    let sent = |name: &str| fields.get(name).filter(|value| !value.is_null());
    let looked_up =
        ["cost_line_id", "boq_position_id", "contract_line_id", "po_line_id", "ledger_account_code", "cost_type"];
    if looked_up.iter().any(|name| sent(name).is_some()) || sent("vat_category").is_some() {
        return None;
    }
    let number = |name: &str, default: &str, places: usize| {
        fields.get(name).map_or_else(|| Some(default.to_owned()), plain(places))
    };
    let text = |name: &str, most: usize| sent(name).map_or(Some(None), |value| stripped(0, most)(value).map(Some));
    let sort_order = match fields.get("sort_order") {
        None => 0,
        Some(value) => i32::try_from(value.as_u64()?).ok()?,
    };
    Some(NewLine {
        description: stripped(1, 500)(fields.get("description")?)?,
        quantity: number("quantity", "1", 4)?,
        unit: text("unit", 20)?,
        unit_rate: number("unit_rate", "0", 4)?,
        amount: number("amount", "0", 2)?,
        wbs_id: text("wbs_id", 36)?,
        cost_category: text("cost_category", 100)?,
        sort_order,
        vat_rate: sent("vat_rate").map_or(Some(None), |value| plain(2)(value).map(Some))?,
    })
}

struct NewInvoice {
    project: String,
    contact: Option<String>,
    direction: String,
    number: Option<String>,
    date: String,
    due: Option<String>,
    scheduled: Option<String>,
    currency: String,
    subtotal: String,
    tax: Option<String>,
    retention: String,
    total: Option<String>,
    tax_config: Option<String>,
    status: String,
    terms: Option<String>,
    notes: Option<String>,
    category: Option<String>,
    lines: Vec<NewLine>,
    metadata: Record,
}

/// A `str` with a default: `None` when it was not sent.
fn sent_text(field: Field<String>) -> Result<Option<String>, Stop> {
    match field {
        Field::Absent => Ok(None),
        field => field.required().map(Some),
    }
}

impl Input for NewInvoice {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        for name in ["purchase_order_id", "subcontract_agreement_id"] {
            if fields.get(name, |value| Some(value.clone()))?.optional().is_some() {
                return Err(Stop::Forward("an order or agreement link is checked by Python"));
            }
        }
        for name in ["tax_components", "document_ids"] {
            let sent = fields.get(name, |value| value.as_array().map(Vec::is_empty))?.or(true)?;
            if !sent {
                return Err(Stop::Forward("several taxes and documents are checked by Python"));
            }
        }
        let status = fields.get("status", stripped(0, 50))?.or("draft".to_owned())?;
        if status != "draft" && status != "pending" {
            return Err(Stop::Forward("the posting rules and other statuses are Python's"));
        }
        let mut metadata = fields.get("metadata", body::record)?.or(Map::new())?;
        if metadata.contains_key("einvoice") {
            return Err(Stop::Forward("the e-invoice block has its own validator"));
        }
        metadata.shift_remove("commitment_override");
        let direction = fields.get("invoice_direction", stripped(0, 20))?.required()?;
        if direction != "payable" && direction != "receivable" {
            return Err(Stop::Forward("no such direction"));
        }
        let category = fields.get("category", stripped(0, 30))?.optional();
        if category.as_deref().is_some_and(|c| !["material", "equipment", "subcontractor", "other"].contains(&c)) {
            return Err(Stop::Forward("no such category"));
        }
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            contact: fields.get("contact_id", stripped(0, 36))?.optional(),
            direction,
            number: fields.get("invoice_number", stripped(0, 50))?.optional(),
            date: fields.get("invoice_date", dated)?.or(String::new())?,
            due: fields.get("due_date", dated)?.optional(),
            scheduled: fields.get("scheduled_payment_date", dated)?.optional(),
            currency: fields.get("currency_code", stripped(0, 10))?.or(String::new())?,
            subtotal: fields.get("amount_subtotal", plain(2))?.or("0".to_owned())?,
            tax: sent_text(fields.get("tax_amount", plain(2))?)?,
            retention: fields.get("retention_amount", plain(2))?.or("0".to_owned())?,
            total: sent_text(fields.get("amount_total", plain(2))?)?,
            tax_config: fields.get("tax_config_id", stripped(0, 36))?.optional(),
            status,
            terms: fields.get("payment_terms_days", stripped(0, 10))?.optional(),
            notes: fields.get("notes", stripped(0, 5000))?.optional(),
            category,
            lines: fields.get("line_items", body::list(0, 1000, line))?.or(Vec::new())?,
            metadata,
        })
    }
}

fn value(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("an amount that is no number"))
}

/// `max(INVOICE_AMOUNT_TOLERANCE, 0.01 * lines)`
fn tolerance(lines: usize) -> Result<Num, Stop> {
    let by_line = value("0.01")?.times(value(&lines.to_string())?)?;
    let least = value("0.02")?;
    Ok(if by_line.compare(least)?.is_gt() { by_line } else { least })
}

/// `next_invoice_number`
async fn next_number(db: &mut PgConnection, project: &str, direction: &str) -> Result<String, Stop> {
    let mut prefix = (if direction == "payable" { "INV-P" } else { "INV-R" }).to_owned();
    let code: Option<String> = sqlx::query_scalar(
        "SELECT e.code FROM oe_projects_project p JOIN oe_legal_entities_entity e ON e.id = p.legal_entity_id \
         WHERE p.id = $1",
    )
    .bind(project)
    .fetch_optional(&mut *db)
    .await?
    .flatten();
    if let Some(code) = code.filter(|code| !code.is_empty()) {
        if code.contains(['%', '_', '\\']) {
            return Err(Stop::Forward("an entity code the pattern of Python reads another way"));
        }
        prefix = format!("{code}-{prefix}");
    }
    let last: Option<String> = sqlx::query_scalar(
        "SELECT max(invoice_number) FROM oe_finance_invoice \
         WHERE project_id = $1 AND invoice_direction = $2 AND invoice_number LIKE $3",
    )
    .bind(project)
    .bind(direction)
    .bind(format!("{prefix}-%"))
    .fetch_one(db)
    .await?;
    let next = match last {
        None => 1,
        Some(last) => {
            let suffix = last.rsplit('-').next().unwrap_or_default();
            if suffix.len() > 15 || suffix.is_empty() || !suffix.bytes().all(|b| b.is_ascii_digit()) {
                return Err(Stop::Forward("a number whose end Python reads its own way"));
            }
            suffix.parse::<u64>().map_err(|_| Stop::Forward("a number too long"))? + 1
        }
    };
    Ok(format!("{prefix}-{next:03}"))
}

/// The country rate unrated lines take, when the project states one of its own.
async fn default_vat(db: &mut PgConnection, sent: &NewInvoice) -> Result<Option<String>, Stop> {
    if sent.lines.iter().all(|line| line.vat_rate.is_some()) {
        return Ok(None);
    }
    let (rate, country): (Option<String>, Option<String>) = sqlx::query_as(
        "SELECT p.default_vat_rate::text, COALESCE(NULLIF(btrim(p.country_code), ''), \
         (SELECT e.country_code FROM oe_legal_entities_entity e WHERE e.id = p.legal_entity_id \
         OR (p.legal_entity_id IS NULL AND e.is_default) LIMIT 1)) \
         FROM oe_projects_project p WHERE p.id = $1",
    )
    .bind(&sent.project)
    .fetch_one(db)
    .await?;
    let rate = rate.unwrap_or_default().trim().to_owned();
    if !rate.is_empty() {
        let own = plain(4)(&Value::String(rate)).ok_or(Stop::Forward("a project tax rate spelled another way"))?;
        if !value(&own)?.compare(Num::HUNDRED)?.is_gt() {
            // Dropped when it would contradict a stated tax.
            let Some(tax) = &sent.tax else { return Ok(Some(own)) };
            let mut carried = Num::ZERO;
            for line in &sent.lines {
                let rate = value(line.vat_rate.as_deref().unwrap_or(&own))?;
                carried = carried.plus(value(&line.amount)?.times(rate)?.over(Num::HUNDRED)?.round(2)?)?;
            }
            let apart = carried.minus(value(tax)?)?.abs();
            return Ok((!apart.compare(tolerance(sent.lines.len())?)?.is_gt()).then_some(own));
        }
    }
    if country.is_some_and(|country| !country.trim().is_empty()) {
        return Err(Stop::Forward("the country tax rate is resolved by Python"));
    }
    Ok(None)
}

async fn create_invoice(ctx: Ctx, user: Principal, sent: NewInvoice, mut change: Change) -> Result<Written, Stop> {
    let number = match sent.number.as_deref().filter(|number| !number.is_empty()) {
        Some(number) => {
            let taken: bool = sqlx::query_scalar(
                "SELECT EXISTS (SELECT 1 FROM oe_finance_invoice WHERE project_id = $1 AND invoice_direction = $2 \
                 AND invoice_number = $3 AND ($2 <> 'payable' OR status <> 'cancelled'))",
            )
            .bind(&sent.project)
            .bind(&sent.direction)
            .bind(number)
            .fetch_one(change.db())
            .await?;
            if taken {
                return Err(Stop::Forward("the invoice number is used"));
            }
            number.to_owned()
        }
        None => next_number(change.db(), &sent.project, &sent.direction).await?,
    };
    let subtotal = value(&sent.subtotal)?;
    let tax_text = sent.tax.as_deref().unwrap_or("0");
    let gross = subtotal.plus(value(tax_text)?)?;
    if let Some(total) = &sent.total
        && value(total)?.minus(gross)?.abs().compare(value("0.02")?)?.is_gt()
    {
        return Err(Stop::Forward("the total does not add up"));
    }
    if !sent.lines.is_empty() {
        let mut booked = Num::ZERO;
        for line in &sent.lines {
            booked = booked.plus(value(&line.amount)?)?;
        }
        if booked.minus(subtotal)?.abs().compare(tolerance(sent.lines.len())?)?.is_gt() {
            return Err(Stop::Forward("the lines do not add up"));
        }
    }
    let total = sent.total.clone().unwrap_or_else(|| gross.to_string());
    let pending = sent.status == "pending";
    let invoice = new_id();
    sqlx::query(
        "INSERT INTO oe_finance_invoice (id, project_id, contact_id, invoice_direction, invoice_number, \
         invoice_date, due_date, scheduled_payment_date, submitted_by, submitted_at, currency_code, \
         amount_subtotal, tax_amount, tax_components, retention_amount, amount_total, tax_config_id, status, \
         payment_terms_days, notes, category, document_ids, created_by, metadata) \
         VALUES ($1, $2, $3, $4, $5, $6, $7, NULLIF($8, ''), CASE WHEN $9 THEN $10 END, \
         CASE WHEN $9 THEN to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"') END, \
         $11, $12::numeric, $13::numeric, '[]'::json, $14::numeric, $15::numeric, $16, $17, $18, $19, $20, \
         '[]'::json, $10, $21::text::json)",
    )
    .bind(&invoice)
    .bind(&sent.project)
    .bind(&sent.contact)
    .bind(&sent.direction)
    .bind(&number)
    .bind(&sent.date)
    .bind(&sent.due)
    .bind(&sent.scheduled)
    .bind(pending)
    .bind(&user.id)
    .bind(&sent.currency)
    .bind(&sent.subtotal)
    .bind(tax_text)
    .bind(&sent.retention)
    .bind(&total)
    .bind(&sent.tax_config)
    .bind(&sent.status)
    .bind(&sent.terms)
    .bind(&sent.notes)
    .bind(&sent.category)
    .bind(Value::Object(sent.metadata.clone()).to_string())
    .execute(change.db())
    .await?;
    let default_vat = default_vat(change.db(), &sent).await?;
    let mut ids = Vec::new();
    for (at, line) in sent.lines.iter().enumerate() {
        let sort = if line.sort_order != 0 { line.sort_order } else { i32::try_from(at).unwrap_or(i32::MAX) };
        let item = new_id();
        sqlx::query(
            "INSERT INTO oe_finance_invoice_item (id, invoice_id, description, quantity, unit, unit_rate, amount, \
             wbs_id, cost_category, sort_order, vat_rate) \
             VALUES ($1, $2, $3, $4::numeric, $5, $6::numeric, $7::numeric, $8, $9, $10, $11::numeric)",
        )
        .bind(&item)
        .bind(&invoice)
        .bind(&line.description)
        .bind(&line.quantity)
        .bind(&line.unit)
        .bind(&line.unit_rate)
        .bind(&line.amount)
        .bind(&line.wbs_id)
        .bind(&line.cost_category)
        .bind(sort)
        .bind(line.vat_rate.as_ref().or(default_vat.as_ref()))
        .execute(change.db())
        .await?;
        ids.push(item);
    }
    if sent.direction == "payable" {
        budget_sync::sync(change.db(), &sent.project).await?;
    }

    // Python answers with the objects it built: the figures as they were sent, the lines as added.
    let mut rows: Vec<reads::Invoice> = sqlx::query_as(reads::INVOICE).bind(&invoice).fetch_all(change.db()).await?;
    reads::complete(&ctx, &mut rows).await?;
    let mut answer = rows.pop().ok_or(MISSING)?;
    let mut stored: Vec<reads::Line> = sqlx::query_as(reads::ITEMS).bind(vec![invoice]).fetch_all(change.db()).await?;
    for (item, line) in ids.iter().zip(&sent.lines) {
        let at = stored.iter().position(|row| row.id.0 == *item).ok_or(MISSING)?;
        let mut row = stored.remove(at);
        row.quantity.clone_from(&line.quantity);
        row.unit_rate.clone_from(&line.unit_rate);
        row.amount.clone_from(&line.amount);
        row.vat_rate = line.vat_rate.clone().or_else(|| default_vat.clone());
        answer.line_items.push(row);
    }
    answer.amount_subtotal = sent.subtotal.clone();
    answer.tax_amount = tax_text.to_owned();
    answer.retention_amount = sent.retention.clone();
    answer.amount_total = total;
    answer.metadata = Stored::sent(Value::Object(sent.metadata.clone()))?;
    Ok(change.done(
        Reply::json(&answer)?.ordered_as(&sent.metadata)?.created(),
        History::Silent("Python writes none for a new invoice"),
        Events::Silent("Python publishes none for a new invoice"),
    ))
}

struct InvoiceChange {
    status: Option<String>,
    date: Option<String>,
    due: Option<Option<String>>,
    scheduled: Option<Option<String>>,
    currency: Option<String>,
    subtotal: Option<String>,
    tax: Option<String>,
    retention: Option<String>,
    total: Option<String>,
    tax_config: Option<String>,
    terms: Option<String>,
    notes: Option<Option<String>>,
    category: Option<Option<String>>,
}

impl Input for InvoiceChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let by_python = [
            "contact_id",
            "invoice_direction",
            "tax_components",
            "document_ids",
            "purchase_order_id",
            "subcontract_agreement_id",
            "line_items",
            "metadata",
        ];
        for name in by_python {
            if !matches!(fields.get(name, |value| Some(value.clone()))?, Field::Absent) {
                return Err(Stop::Forward("links, taxes, documents, lines and metadata are changed by Python"));
            }
        }
        let category = fields.get("category", stripped(0, 30))?.sent();
        if let Some(Some(category)) = &category
            && !["material", "equipment", "subcontractor", "other"].contains(&category.as_str())
        {
            return Err(Stop::Forward("no such category"));
        }
        let due = fields.get("due_date", dated)?.sent();
        if due.as_ref().and_then(Option::as_deref) == Some("") {
            return Err(Stop::Forward("an empty due date is refused"));
        }
        Ok(Self {
            status: sent_text(fields.get("status", stripped(0, 50))?)?,
            date: sent_text(fields.get("invoice_date", stripped(0, 20))?)?,
            due,
            scheduled: fields.get("scheduled_payment_date", dated)?.sent(),
            currency: sent_text(fields.get("currency_code", stripped(0, 10))?)?,
            subtotal: sent_text(fields.get("amount_subtotal", plain(2))?)?,
            tax: sent_text(fields.get("tax_amount", plain(2))?)?,
            retention: sent_text(fields.get("retention_amount", plain(2))?)?,
            total: sent_text(fields.get("amount_total", plain(2))?)?,
            tax_config: sent_text(fields.get("tax_config_id", stripped(0, 36))?)?,
            terms: sent_text(fields.get("payment_terms_days", stripped(0, 10))?)?,
            notes: fields.get("notes", stripped(0, 5000))?.sent(),
            category,
        })
    }
}

/// `_INVOICE_STATUS_TRANSITIONS`, to the statuses that run neither the posting nor the release rules.
fn may_move(from: &str, to: &str) -> bool {
    matches!(
        (from, to),
        ("draft", "pending" | "cancelled")
            | ("pending", "draft" | "cancelled")
            | ("approved" | "sent", "cancelled")
            | ("cancelled", "draft")
    )
}

async fn update_invoice(ctx: Ctx, user: Principal, sent: InvoiceChange, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("invoice_id")?;
    let found: Option<(String, String, String, String, bool)> = sqlx::query_as(
        "SELECT project_id, status, amount_subtotal::text, tax_amount::text, \
         COALESCE(tax_components::text NOT IN ('[]', 'null'), false) FROM oe_finance_invoice WHERE id = $1",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let (project, status, stored_subtotal, stored_tax, several) = found.ok_or(MISSING)?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let moved = sent.status.as_deref().filter(|next| *next != status);
    if moved.is_some_and(|next| !may_move(&status, next)) {
        return Err(Stop::Forward("a move Python refuses or checks"));
    }
    let resulting = sent.status.as_deref().filter(|next| !next.is_empty()).unwrap_or(&status);
    let editable = |status: &str| status == "draft" || status == "pending";
    let money = sent.subtotal.is_some() || sent.tax.is_some() || sent.total.is_some() || sent.currency.is_some();
    let kept = money || sent.retention.is_some() || sent.tax_config.is_some();
    if !editable(&status) && !editable(resulting) && kept {
        return Err(Stop::Forward("an issued invoice keeps its figures"));
    }
    if several && money {
        return Err(Stop::Forward("several named taxes are computed by Python"));
    }
    let subtotal = sent.subtotal.clone().unwrap_or(stored_subtotal);
    let tax = sent.tax.clone().unwrap_or(stored_tax);
    let gross = value(&subtotal)?.plus(value(&tax)?)?;
    if let Some(total) = &sent.total
        && value(total)?.minus(gross)?.abs().compare(value("0.02")?)?.is_gt()
    {
        return Err(Stop::Forward("the total does not add up"));
    }
    let total =
        sent.total.clone().or_else(|| (sent.subtotal.is_some() || sent.tax.is_some()).then(|| gross.to_string()));
    let submitted = moved == Some("pending");
    let changed = moved.is_some()
        || kept
        || total.is_some()
        || sent.status.is_some()
        || sent.date.is_some()
        || sent.due.is_some()
        || sent.scheduled.is_some()
        || sent.terms.is_some()
        || sent.notes.is_some()
        || sent.category.is_some();
    if changed {
        sqlx::query(
            "UPDATE oe_finance_invoice SET status = COALESCE($2, status), invoice_date = COALESCE($3, invoice_date), \
             due_date = CASE WHEN $4 THEN $5 ELSE due_date END, \
             scheduled_payment_date = CASE WHEN $6 THEN $7 ELSE scheduled_payment_date END, \
             currency_code = COALESCE($8, currency_code), \
             amount_subtotal = COALESCE($9::numeric, amount_subtotal), \
             tax_amount = COALESCE($10::numeric, tax_amount), \
             retention_amount = COALESCE($11::numeric, retention_amount), \
             amount_total = COALESCE($12::numeric, amount_total), tax_config_id = COALESCE($13, tax_config_id), \
             payment_terms_days = COALESCE($14, payment_terms_days), notes = CASE WHEN $15 THEN $16 ELSE notes END, \
             category = CASE WHEN $17 THEN $18 ELSE category END, \
             submitted_by = CASE WHEN $19 THEN $20 ELSE submitted_by END, \
             submitted_at = CASE WHEN $19 THEN to_char(clock_timestamp() AT TIME ZONE 'UTC', \
             'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"') ELSE submitted_at END, \
             updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(id)
        .bind(&sent.status)
        .bind(&sent.date)
        .bind(sent.due.is_some())
        .bind(sent.due.clone().flatten())
        .bind(sent.scheduled.is_some())
        .bind(sent.scheduled.clone().flatten())
        .bind(&sent.currency)
        .bind(&sent.subtotal)
        .bind(&sent.tax)
        .bind(&sent.retention)
        .bind(&total)
        .bind(&sent.tax_config)
        .bind(&sent.terms)
        .bind(sent.notes.is_some())
        .bind(sent.notes.clone().flatten())
        .bind(sent.category.is_some())
        .bind(sent.category.clone().flatten())
        .bind(submitted)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    }
    budget_sync::sync(change.db(), &project).await?;

    let mut rows: Vec<reads::Invoice> = sqlx::query_as(reads::INVOICE).bind(id).fetch_all(change.db()).await?;
    reads::complete(&ctx, &mut rows).await?;
    let mut answer = rows.pop().ok_or(MISSING)?;
    // The fields Python set keep the text they were sent in.
    if let Some(subtotal) = sent.subtotal {
        answer.amount_subtotal = subtotal;
    }
    if let Some(tax) = sent.tax {
        answer.tax_amount = tax;
    }
    if let Some(retention) = sent.retention {
        answer.retention_amount = retention;
    }
    if let Some(total) = total {
        answer.amount_total = total;
    }
    Ok(change.done(
        Reply::json(&answer)?,
        History::Silent("Python writes none for a header change"),
        Events::Silent("Python publishes none for a header change"),
    ))
}
