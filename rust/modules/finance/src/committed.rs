//! What an invoice may bill: the purchase orders and subcontract agreements of a project with what is
//! still open on each (`commitment.py`), and the billing of an order's lines.

use std::collections::{HashMap, HashSet};

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, num::Num, projects, stored::failed};
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::{MISSING, named};

const CREDIT_CODES: [&str; 11] = ["381", "81", "83", "261", "262", "296", "308", "396", "420", "458", "532"];
const INVOICED: [&str; 4] = ["pending", "approved", "sent", "paid"];

pub(crate) fn routes(module: Module) -> Module {
    let read = Access::NoProject {
        permission: Some("finance.read"),
        reason: "the handler checks the project of the query or of the order",
    };
    module.get("list_invoice_commitments", "/api/v1/finance/commitments/", read, State::On, commitments).get(
        "purchase_order_line_billing",
        "/api/v1/finance/purchase-orders/{po_id}/line-billing/",
        read,
        State::On,
        line_billing,
    )
}

pub(crate) fn dec(text: Option<&str>) -> Result<Num, Stop> {
    Ok(match text.filter(|text| !text.is_empty()) {
        Some(text) => Num::read(text)?.unwrap_or(Num::ZERO),
        None => Num::ZERO,
    })
}

/// The id a stored value names. A spelling `uuid.UUID` also reads is left to Python.
pub(crate) fn id_of(value: Option<&str>) -> Result<Option<String>, Stop> {
    let Some(value) = value.filter(|value| !value.is_empty()) else { return Ok(None) };
    let canonical = value.len() == 36
        && value.bytes().enumerate().all(|(at, b)| match at {
            8 | 13 | 18 | 23 => b == b'-',
            _ => matches!(b, b'0'..=b'9' | b'a'..=b'f'),
        });
    if canonical {
        return Ok(Some(value.to_owned()));
    }
    let bare = value.replace("urn:", "").replace("uuid:", "").replace(['{', '}', '-'], "");
    if bare.len() == 32 && bare.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(Stop::Forward("an id in another spelling"));
    }
    Ok(None)
}

pub(crate) fn json_of(text: Option<&str>) -> Result<Value, Stop> {
    match text {
        Some(text) => serde_json::from_str(text).map_err(|_| Stop::Forward("a stored value Python reads")),
        None => Ok(Value::Null),
    }
}

pub(crate) fn is_credit_note(metadata: &Value) -> Result<bool, Stop> {
    let block = &metadata["einvoice"];
    let code = match &block["type_code"] {
        Value::String(code) => code.trim().to_owned(),
        Value::Number(code) if code.is_i64() => code.to_string(),
        Value::Number(_) => return Err(Stop::Forward("a document type that is no whole number")),
        _ => String::new(),
    };
    Ok(CREDIT_CODES.contains(&code.as_str())
        || [block, metadata]
            .into_iter()
            .any(|source| source["credit_note"] == Value::Bool(true) || source["is_credit_note"] == Value::Bool(true)))
}

#[derive(FromRow)]
struct PayableRow {
    id: String,
    status: String,
    currency_code: String,
    net: Option<String>,
    gross: Option<String>,
    purchase_order_id: Option<String>,
    agreement_id: Option<String>,
    metadata: Option<String>,
    paid: String,
}

/// One payable invoice that counts, with what it links to.
pub(crate) struct Payable {
    pub(crate) id: String,
    order: Option<String>,
    agreement: Option<String>,
    currency: String,
    net: Num,
    gross: Num,
    credit_note: bool,
    paid: Num,
}

pub(crate) async fn payables(ctx: &Ctx, project: &str) -> Result<Vec<Payable>, Stop> {
    let rows: Vec<PayableRow> = sqlx::query_as(
        "SELECT i.id, i.status, i.currency_code, i.amount_subtotal::text AS net, i.amount_total::text AS gross, \
         i.purchase_order_id, i.subcontract_agreement_id AS agreement_id, \
         i.metadata::text AS metadata, \
         COALESCE(sum(CASE WHEN p.is_refund THEN -p.amount::numeric ELSE p.amount::numeric END), 0)::text AS paid \
         FROM oe_finance_invoice i LEFT JOIN oe_finance_payment p ON p.invoice_id = i.id \
         WHERE i.project_id = $1 AND i.invoice_direction = 'payable' GROUP BY i.id ORDER BY i.id",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut found = Vec::new();
    for row in rows {
        if !INVOICED.contains(&row.status.as_str()) {
            continue;
        }
        let metadata = json_of(row.metadata.as_deref())?;
        let order = match id_of(row.purchase_order_id.as_deref())? {
            Some(order) => Some(order),
            None => id_of(metadata["po_id"].as_str())?,
        };
        let agreement = match id_of(row.agreement_id.as_deref())? {
            Some(agreement) => Some(agreement),
            None => id_of(metadata["agreement_id"].as_str())?,
        };
        found.push(Payable {
            order,
            agreement,
            currency: row.currency_code.trim().to_uppercase(),
            net: dec(row.net.as_deref())?,
            gross: dec(row.gross.as_deref())?,
            credit_note: is_credit_note(&metadata)?,
            paid: dec(Some(&row.paid))?,
            id: row.id,
        });
    }
    Ok(found)
}

pub(crate) struct Commitment {
    pub(crate) kind: &'static str,
    pub(crate) id: String,
    pub(crate) reference: String,
    pub(crate) status: String,
    pub(crate) currency: String,
    pub(crate) original: Num,
    pub(crate) changes: Num,
    pub(crate) retention_percent: Num,
    pub(crate) shared: i64,
    pub(crate) invoiced: Num,
    pub(crate) retained: Num,
    paid: Num,
    other_currency: i64,
    /// The invoices counted, each with the share of it that is paid.
    invoices: HashMap<String, Num>,
}

impl Commitment {
    pub(crate) fn bill(&mut self, payables: &[Payable]) -> Result<(), Stop> {
        for invoice in payables {
            let link = if self.kind == "purchase_order" { &invoice.order } else { &invoice.agreement };
            if link.as_deref() != Some(self.id.as_str()) {
                continue;
            }
            if !self.currency.is_empty() && !invoice.currency.is_empty() && invoice.currency != self.currency {
                self.other_currency += 1;
                continue;
            }
            let net = if invoice.credit_note { Num::ZERO.minus(invoice.net.abs())? } else { invoice.net };
            self.invoiced = self.invoiced.plus(net)?;
            if invoice.credit_note {
                continue;
            }
            self.retained = self.retained.plus(invoice.retention)?;
            self.paid = self.paid.plus(invoice.paid)?;
            let mut share = Num::ZERO;
            if invoice.gross.is_positive() {
                share = invoice.paid.over(invoice.gross)?;
                if share.is_negative() {
                    share = Num::ZERO;
                } else if share.compare(Num::ONE)?.is_gt() {
                    share = Num::ONE;
                }
            }
            self.invoices.insert(invoice.id.clone(), share);
        }
        Ok(())
    }

    pub(crate) fn answer(&self) -> Result<Value, Stop> {
        let revised = self.original.plus(self.changes)?;
        Ok(json!({
            "kind": self.kind,
            "id": self.id,
            "ref": self.reference,
            "status": self.status,
            "currency_code": self.currency,
            "original": self.original.to_string(),
            "approved_changes": self.changes.to_string(),
            "revised": revised.to_string(),
            "invoiced": self.invoiced.to_string(),
            "remaining": revised.minus(self.invoiced)?.to_string(),
            "paid": self.paid.to_string(),
            "retention_percent": self.retention_percent.to_string(),
            "invoices_in_other_currency": self.other_currency,
            "shared_change_orders": self.shared,
        }))
    }
}

#[derive(FromRow)]
struct ChangeRow {
    currency: Option<String>,
    cost_impact: Option<String>,
    approved_amount: Option<String>,
    linked: Option<String>,
    allocations: Option<String>,
}

pub(crate) struct Change {
    currency: String,
    amount: Num,
    linked: HashSet<String>,
    /// Kind, commitment and share.
    allocations: Vec<(&'static str, String, Num)>,
}

/// The approved change orders of a project.
pub(crate) async fn changes(ctx: &Ctx, project: &str) -> Result<Vec<Change>, Stop> {
    let rows: Vec<ChangeRow> = sqlx::query_as(
        "SELECT currency, cost_impact::text AS cost_impact, approved_amount::text AS approved_amount, \
         linked_po_ids::text AS linked, commitment_allocations::text AS allocations FROM oe_changeorders_order \
         WHERE project_id = $1 AND status IN ('approved', 'executed') ORDER BY id",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut found = Vec::new();
    for row in rows {
        let linked = match json_of(row.linked.as_deref())? {
            Value::Array(ids) => {
                ids.iter().map(|id| id_of(id.as_str())).collect::<Result<Vec<_>, _>>()?.into_iter().flatten().collect()
            }
            Value::Null => HashSet::new(),
            _ => return Err(Stop::Forward("linked orders that are no list")),
        };
        let mut allocations = Vec::new();
        if let Value::Array(shares) = json_of(row.allocations.as_deref())? {
            for share in shares {
                let kind = match share["kind"].as_str() {
                    Some("purchase_order") => "purchase_order",
                    Some("subcontract") => "subcontract",
                    _ => continue,
                };
                let amount = match &share["amount"] {
                    Value::String(amount) if !amount.is_empty() => Num::read(amount)?,
                    Value::Number(amount) if amount.is_i64() => Num::read(&amount.to_string())?,
                    Value::Number(_) | Value::Bool(_) => return Err(Stop::Forward("a share Python reads")),
                    _ => None,
                };
                let (Some(target), Some(amount)) = (id_of(share["id"].as_str())?, amount) else { continue };
                allocations.push((kind, target, amount));
            }
        }
        let amount = row.approved_amount.as_deref().or(row.cost_impact.as_deref());
        found.push(Change {
            currency: row.currency.unwrap_or_default().trim().to_uppercase(),
            amount: dec(amount)?,
            linked,
            allocations,
        });
    }
    Ok(found)
}

/// What the change orders allocate to one commitment, or `None` when they name it with no share.
fn allocated(change: &Change, kind: &str, id: &str) -> Result<Option<Num>, Stop> {
    let mut sum = None;
    for (of, target, amount) in &change.allocations {
        if *of == kind && target == id {
            sum = Some(sum.unwrap_or(Num::ZERO).plus(*amount)?);
        }
    }
    Ok(sum)
}

#[derive(FromRow)]
struct OrderRow {
    id: String,
    reference: Option<String>,
    status: Option<String>,
    currency: Option<String>,
    original: Option<String>,
    retention_percent: Option<String>,
}

/// The orders of `$1` that `$2` supplies, or the one order `$3`.
const ORDERS: &str = "SELECT id, po_number AS reference, status, currency_code AS currency, \
    amount_subtotal::text AS original, retention_percent::text AS retention_percent FROM oe_procurement_po \
    WHERE ($3::text IS NOT NULL AND id = $3) OR ($3 IS NULL AND project_id = $1 \
    AND status NOT IN ('draft', 'cancelled') AND ($2::text IS NULL OR vendor_contact_id = $2)) ORDER BY po_number, id";

pub(crate) async fn orders(
    ctx: &Ctx,
    project: &str,
    contact: Option<&str>,
    one: Option<&str>,
    changes: &[Change],
) -> Result<Vec<Commitment>, Stop> {
    let rows: Vec<OrderRow> =
        sqlx::query_as(ORDERS).bind(project).bind(contact).bind(one).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut found = Vec::new();
    for row in rows {
        let currency = row.currency.unwrap_or_default().trim().to_uppercase();
        let (mut sum, mut shared) = (Num::ZERO, 0);
        for change in changes {
            if !change.currency.is_empty() && !currency.is_empty() && change.currency != currency {
                continue;
            }
            if let Some(share) = allocated(change, "purchase_order", &row.id)? {
                sum = sum.plus(share)?;
                continue;
            }
            if !change.linked.contains(&row.id) || !change.allocations.is_empty() {
                continue;
            }
            if change.linked.len() > 1 {
                shared += 1;
                continue;
            }
            sum = sum.plus(change.amount)?;
        }
        found.push(Commitment {
            kind: "purchase_order",
            id: row.id,
            reference: row.reference.unwrap_or_default(),
            status: row.status.unwrap_or_default(),
            currency,
            original: dec(row.original.as_deref())?,
            changes: sum,
            retention_percent: dec(row.retention_percent.as_deref())?,
            shared,
            invoiced: Num::ZERO,
            paid: Num::ZERO,
            retained: Num::ZERO,
            other_currency: 0,
            invoices: HashMap::new(),
        });
    }
    Ok(found)
}

#[derive(FromRow)]
struct AgreementRow {
    id: String,
    reference: Option<String>,
    status: Option<String>,
    currency: Option<String>,
    total_value: Option<String>,
    retention_percent: Option<String>,
    applied: String,
}

pub(crate) async fn agreements(
    ctx: &Ctx,
    project: &str,
    contact: Option<&str>,
    changes: &[Change],
) -> Result<Vec<Commitment>, Stop> {
    let rows: Vec<AgreementRow> = sqlx::query_as(
        "SELECT a.id, a.title AS reference, a.status, a.currency, a.total_value::text AS total_value, \
         a.retention_percent::text AS retention_percent, \
         COALESCE((SELECT sum(c.applied_amount) FROM oe_subcontractors_change c WHERE c.agreement_id = a.id \
         AND c.status = 'approved'), 0)::text AS applied \
         FROM oe_subcontractors_agreement a JOIN oe_subcontractors_subcontractor s ON s.id = a.subcontractor_id \
         WHERE a.project_id = $1 AND a.status <> 'draft' AND ($2::text IS NULL OR s.contact_id = $2) \
         ORDER BY a.title, a.id",
    )
    .bind(project)
    .bind(contact)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut found = Vec::new();
    for row in rows {
        let currency = row.currency.unwrap_or_default().trim().to_uppercase();
        let applied = dec(Some(&row.applied))?;
        // Python sums from `Decimal("0")`: no change leaves a bare zero.
        let applied = if applied.is_zero() { Num::ZERO } else { applied };
        let mut shares = Num::ZERO;
        for change in changes {
            if !currency.is_empty() && !change.currency.is_empty() && change.currency != currency {
                continue;
            }
            shares = shares.plus(allocated(change, "subcontract", &row.id)?.unwrap_or(Num::ZERO))?;
        }
        found.push(Commitment {
            kind: "subcontract",
            id: row.id,
            reference: row.reference.unwrap_or_default(),
            status: row.status.unwrap_or_default(),
            currency,
            original: dec(row.total_value.as_deref())?.minus(applied)?,
            changes: applied.plus(shares)?,
            retention_percent: dec(row.retention_percent.as_deref())?,
            shared: 0,
            invoiced: Num::ZERO,
            paid: Num::ZERO,
            retained: Num::ZERO,
            other_currency: 0,
            invoices: HashMap::new(),
        });
    }
    Ok(found)
}

async fn commitments(ctx: Ctx, user: Principal) -> Outcome {
    let project = named(&ctx, &user).await?.ok_or(MISSING)?;
    let contact = ctx.query("contact_id").filter(|contact| !contact.is_empty());
    if contact.is_some() && id_of(contact)?.is_none() {
        return Err(Stop::Forward("a contact that is no id"));
    }
    let changes = changes(&ctx, project).await?;
    let billed = payables(&ctx, project).await?;
    let mut found = orders(&ctx, project, contact, None, &changes).await?;
    found.extend(agreements(&ctx, project, contact, &changes).await?);
    let mut items = Vec::new();
    for commitment in &mut found {
        commitment.bill(&billed)?;
        items.push(commitment.answer()?);
    }
    let total = items.len();
    Reply::json(&json!({"items": items, "total": total, "offset": 0, "limit": total}))
}

#[derive(FromRow)]
struct LineRow {
    id: String,
    description: String,
    scheduled: Option<String>,
}

#[derive(FromRow)]
struct BilledRow {
    po_line_id: String,
    amount: Option<String>,
    invoice_id: String,
}

async fn line_billing(ctx: Ctx, user: Principal) -> Outcome {
    let po = ctx.id("po_id")?.to_owned();
    let project: String = sqlx::query_scalar("SELECT project_id FROM oe_procurement_po WHERE id = $1")
        .bind(&po)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?
        .ok_or(MISSING)?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let changes = changes(&ctx, &project).await?;
    let billed = payables(&ctx, &project).await?;
    let mut order = orders(&ctx, &project, None, Some(&po), &changes).await?.pop().ok_or(MISSING)?;
    order.bill(&billed)?;
    let answer = statement(&ctx, &order, &HashMap::new()).await?;
    Reply::json(&json!({"po_id": po, "lines": answer}))
}

/// `po_line_statement`: the lines of an order with what was billed, and `current` laid over them.
pub(crate) async fn statement(
    ctx: &Ctx,
    order: &Commitment,
    current: &HashMap<String, Num>,
) -> Result<Vec<Value>, Stop> {
    let items: Vec<LineRow> = sqlx::query_as(
        "SELECT id, description, amount::text AS scheduled FROM oe_procurement_po_item \
         WHERE po_id = $1 ORDER BY sort_order, id",
    )
    .bind(&order.id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let ids: Vec<&str> = order.invoices.keys().map(String::as_str).collect();
    let lines: Vec<BilledRow> = sqlx::query_as(
        "SELECT po_line_id, amount::text AS amount, invoice_id FROM oe_finance_invoice_item \
         WHERE invoice_id = ANY($1) AND po_line_id IS NOT NULL ORDER BY id",
    )
    .bind(&ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut previous: HashMap<&str, (Num, Num)> = HashMap::new();
    for line in &lines {
        let value = dec(line.amount.as_deref())?;
        let share = order.invoices.get(&line.invoice_id).copied().unwrap_or(Num::ZERO);
        let sums = previous.entry(line.po_line_id.as_str()).or_insert((Num::ZERO, Num::ZERO));
        sums.0 = sums.0.plus(value)?;
        sums.1 = sums.1.plus(value.times(share)?.round_even(2)?)?;
    }
    let mut answer = Vec::new();
    for item in &items {
        let scheduled = dec(item.scheduled.as_deref())?;
        let (before, paid) = previous.get(item.id.as_str()).copied().unwrap_or((Num::ZERO, Num::ZERO));
        let now = current.get(&item.id).copied().unwrap_or(Num::ZERO);
        let total = before.plus(now)?;
        let complete = if scheduled.is_positive() {
            Some(total.times(Num::HUNDRED)?.over(scheduled)?.round_even(1)?.to_string())
        } else {
            None
        };
        answer.push(json!({
            "po_line_id": item.id,
            "description": item.description,
            "scheduled": scheduled.to_string(),
            "previously_invoiced": before.to_string(),
            "previously_paid": paid.to_string(),
            "this_invoice": now.to_string(),
            "total": total.to_string(),
            "percent_complete": complete,
            "balance_to_complete": scheduled.minus(total)?.to_string(),
        }));
    }
    Ok(answer)
}
