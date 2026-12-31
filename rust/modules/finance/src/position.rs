//! The payable cost position of a set of projects, `cost_position.py`: what is committed, invoiced,
//! incurred and paid per currency, and the sources the budget rows are kept from.

use std::collections::{BTreeMap, HashMap, HashSet};

use oe_core::{Stop, num::Num};
use serde_json::Value;
use sqlx::PgConnection;

use crate::committed::{dec, id_of, json_of};

pub(crate) type Sums = BTreeMap<String, Num>;

#[derive(Default)]
pub(crate) struct Position {
    pub(crate) committed: Sums,
    pub(crate) actual: Sums,
    pub(crate) invoiced: Sums,
    pub(crate) paid: Sums,
    paid_net: Sums,
    pub(crate) over_commitment: Sums,
    pub(crate) sources: Vec<Source>,
}

/// What one order, agreement, claim or invoice line commits and has incurred.
pub(crate) struct Source {
    pub(crate) kind: &'static str,
    pub(crate) id: String,
    pub(crate) currency: String,
    pub(crate) wbs: Option<String>,
    pub(crate) category: Option<String>,
    pub(crate) committed: Num,
    pub(crate) actual: Num,
}

const SUBCONTRACT_CATEGORY: &str = "subcontractor";

impl Position {
    pub(crate) fn currencies(&self) -> impl Iterator<Item = &String> {
        [&self.committed, &self.actual, &self.invoiced, &self.paid, &self.paid_net]
            .into_iter()
            .flat_map(BTreeMap::keys)
            .filter(|currency| !currency.is_empty())
    }

    /// One source's share: committed what is not yet incurred.
    fn emit(&mut self, mut source: Source, full: Num) -> Result<(), Stop> {
        let act = source.actual;
        let open = full.minus(act)?;
        source.committed = if open.is_negative() { Num::ZERO } else { open }.round_even(2)?;
        source.actual = act.round_even(2)?;
        if source.committed.is_zero() && source.actual.is_zero() {
            return Ok(());
        }
        if act.compare(full)?.is_gt() {
            add(&mut self.over_commitment, &source.currency, act.minus(full)?.round_even(2)?)?;
        }
        add(&mut self.committed, &source.currency, source.committed)?;
        add(&mut self.actual, &source.currency, source.actual)?;
        self.sources.push(source);
        Ok(())
    }
}

impl Source {
    fn new(kind: &'static str, id: &str, currency: &str, actual: Num) -> Self {
        let (id, currency) = (id.to_owned(), currency.to_owned());
        Self { kind, id, currency, wbs: None, category: None, committed: Num::ZERO, actual }
    }
}

pub(crate) fn add(sums: &mut Sums, currency: &str, amount: Num) -> Result<(), Stop> {
    let sum = sums.entry(currency.to_owned()).or_insert(Num::ZERO);
    *sum = sum.plus(amount)?;
    Ok(())
}

fn bump(sums: &mut HashMap<String, Num>, key: &str, amount: Num) -> Result<(), Stop> {
    let sum = sums.entry(key.to_owned()).or_insert(Num::ZERO);
    *sum = sum.plus(amount)?;
    Ok(())
}

fn larger(a: Num, b: Num) -> Result<Num, Stop> {
    Ok(if b.compare(a)?.is_gt() { b } else { a })
}

fn get(sums: &HashMap<String, Num>, key: &str) -> Num {
    sums.get(key).copied().unwrap_or(Num::ZERO)
}

fn code(currency: Option<String>) -> String {
    currency.unwrap_or_default().trim().to_uppercase()
}

struct Invoice {
    id: String,
    status: String,
    currency: String,
    net: Num,
    gross: Num,
    order: Option<String>,
    agreement: Option<String>,
    pay_app: Option<String>,
}

struct Payment {
    invoice: String,
    currency: String,
    amount: Num,
    refund: bool,
    withheld: Num,
}

struct Order {
    id: String,
    currency: String,
    net: Num,
    awards: HashSet<String>,
}

struct Agreement {
    id: String,
    live: bool,
    currency: String,
    value: Num,
    awards: HashSet<String>,
}

struct PayApp {
    id: String,
    agreement: String,
    paid: bool,
    currency: String,
    gross: Num,
    cash: Num,
}

fn awards(metadata: &Value) -> Result<HashSet<String>, Stop> {
    let mut found = HashSet::new();
    for key in ["tender_package_id", "bid_package_id"] {
        let value = match &metadata[key] {
            Value::String(value) => value.trim().to_owned(),
            Value::Null | Value::Bool(false) => String::new(),
            _ => return Err(Stop::Forward("a package id that is no text")),
        };
        if !value.is_empty() {
            found.insert(format!("{key}:{value}"));
        }
    }
    Ok(found)
}

/// The first of the metadata keys that holds an id.
fn meta_id(metadata: &Value, keys: &[&str]) -> Result<Option<String>, Stop> {
    for key in keys {
        if let Some(found) = id_of(metadata[key].as_str())? {
            return Ok(Some(found));
        }
    }
    Ok(None)
}

type InvoiceRow =
    (String, Option<String>, Option<String>, Option<String>, Option<String>, Option<String>, Option<String>);

async fn invoices(db: &mut PgConnection, projects: &[String]) -> Result<Vec<Invoice>, Stop> {
    let rows: Vec<InvoiceRow> = sqlx::query_as(
        "SELECT id, status, currency_code, amount_subtotal::text, amount_total::text, purchase_order_id, \
         metadata::text FROM oe_finance_invoice WHERE invoice_direction = 'payable' AND project_id = ANY($1) \
         ORDER BY id",
    )
    .bind(projects)
    .fetch_all(&mut *db)
    .await?;
    let mut found = Vec::new();
    for (id, status, currency, net, gross, order, metadata) in rows {
        let metadata = json_of(metadata.as_deref())?;
        let order = match id_of(order.as_deref())? {
            Some(order) => Some(order),
            None => id_of(metadata["po_id"].as_str())?,
        };
        found.push(Invoice {
            id,
            status: status.unwrap_or_default(),
            currency: code(currency),
            net: dec(net.as_deref())?,
            gross: dec(gross.as_deref())?,
            order,
            agreement: meta_id(&metadata, &["agreement_id", "subcontract_agreement_id", "contract_id"])?,
            pay_app: meta_id(&metadata, &["pay_app_id", "payment_application_id"])?,
        });
    }
    Ok(found)
}

async fn payments(db: &mut PgConnection, projects: &[String]) -> Result<Vec<Payment>, Stop> {
    let rows: Vec<(String, Option<String>, Option<String>, Option<bool>, Option<String>)> = sqlx::query_as(
        "SELECT p.invoice_id, p.currency_code, p.amount::text, p.is_refund, p.withholding_amount::text \
         FROM oe_finance_payment p JOIN oe_finance_invoice i ON i.id = p.invoice_id \
         WHERE i.invoice_direction = 'payable' AND i.project_id = ANY($1) ORDER BY p.id",
    )
    .bind(projects)
    .fetch_all(&mut *db)
    .await?;
    rows.into_iter()
        .map(|(invoice, currency, amount, refund, withheld)| {
            Ok(Payment {
                invoice,
                currency: code(currency),
                amount: dec(amount.as_deref())?,
                refund: refund == Some(true),
                withheld: dec(withheld.as_deref())?,
            })
        })
        .collect()
}

struct Line {
    wbs: Option<String>,
    category: Option<String>,
    amount: Num,
}

fn filled(text: Option<String>) -> Option<String> {
    text.map(|text| text.trim().to_owned()).filter(|text| !text.is_empty())
}

/// The lines of each invoice, in their order.
async fn lines(db: &mut PgConnection, projects: &[String]) -> Result<HashMap<String, Vec<Line>>, Stop> {
    let rows: Vec<(String, Option<String>, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT l.invoice_id, l.wbs_id, l.cost_category, l.amount::text FROM oe_finance_invoice_item l \
         JOIN oe_finance_invoice i ON i.id = l.invoice_id \
         WHERE i.invoice_direction = 'payable' AND i.project_id = ANY($1) ORDER BY l.sort_order, l.id",
    )
    .bind(projects)
    .fetch_all(&mut *db)
    .await?;
    let mut found: HashMap<String, Vec<Line>> = HashMap::new();
    for (invoice, wbs, category, amount) in rows {
        let line = Line { wbs: filled(wbs), category: filled(category), amount: dec(amount.as_deref())? };
        found.entry(invoice).or_default().push(line);
    }
    Ok(found)
}

/// The first WBS element named on each order.
async fn order_wbs(db: &mut PgConnection, orders: &[&str]) -> Result<HashMap<String, String>, Stop> {
    let rows: Vec<(String, String)> = sqlx::query_as(
        "SELECT po_id, wbs_id FROM oe_procurement_po_item WHERE po_id = ANY($1) AND wbs_id IS NOT NULL \
         ORDER BY sort_order, id",
    )
    .bind(orders)
    .fetch_all(db)
    .await?;
    let mut found = HashMap::new();
    for (order, wbs) in rows {
        if let Some(wbs) = filled(Some(wbs)) {
            found.entry(order).or_insert(wbs);
        }
    }
    Ok(found)
}

async fn orders(db: &mut PgConnection, projects: &[String]) -> Result<Vec<Order>, Stop> {
    let rows: Vec<(String, Option<String>, Option<String>, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT id, status, currency_code, amount_subtotal::text, metadata::text FROM oe_procurement_po \
         WHERE project_id = ANY($1) AND status IN ('approved', 'issued', 'partially_received', 'completed') \
         ORDER BY id",
    )
    .bind(projects)
    .fetch_all(&mut *db)
    .await?;
    rows.into_iter()
        .map(|(id, _, currency, net, metadata)| {
            Ok(Order {
                id,
                currency: code(currency),
                net: dec(net.as_deref())?,
                awards: awards(&json_of(metadata.as_deref())?)?,
            })
        })
        .collect()
}

/// `received_net_by_po`: accepted quantity times the rate of the order line.
async fn received(db: &mut PgConnection, orders: &[&str]) -> Result<HashMap<String, Num>, Stop> {
    let rows: Vec<(String, Option<String>, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT r.po_id, l.quantity_received, l.quantity_rejected, o.unit_rate::text \
         FROM oe_procurement_goods_receipt r JOIN oe_procurement_gr_item l ON l.receipt_id = r.id \
         JOIN oe_procurement_po_item o ON o.id = l.po_item_id \
         WHERE r.po_id = ANY($1) AND r.status = 'confirmed' ORDER BY l.id",
    )
    .bind(orders)
    .fetch_all(&mut *db)
    .await?;
    let mut found = HashMap::new();
    for (order, arrived, rejected, rate) in rows {
        let accepted = dec(arrived.as_deref())?.minus(dec(rejected.as_deref())?)?;
        let accepted = if accepted.is_negative() { Num::ZERO } else { accepted };
        bump(&mut found, &order, accepted.times(dec(rate.as_deref())?)?)?;
    }
    Ok(found)
}

/// Subcontract agreements, then the contracts signed with subcontractors.
async fn agreements(
    db: &mut PgConnection,
    projects: &[String],
) -> Result<(Vec<Agreement>, Vec<(String, String)>), Stop> {
    let rows: Vec<(String, Option<String>, Option<String>, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT id, status, currency, total_value::text, contract_id FROM oe_subcontractors_agreement \
         WHERE project_id = ANY($1) ORDER BY id",
    )
    .bind(projects)
    .fetch_all(&mut *db)
    .await?;
    let mut found = Vec::new();
    let mut links = Vec::new();
    for (id, status, currency, value, contract) in rows {
        if let Some(contract) = contract {
            links.push((contract, id.clone()));
        }
        found.push(Agreement {
            id,
            live: matches!(status.as_deref(), Some("active" | "completed")),
            currency: code(currency),
            value: dec(value.as_deref())?,
            awards: HashSet::new(),
        });
    }
    let contracts: Vec<(String, Option<String>, Option<String>, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT id, status, currency, total_value::text, metadata::text FROM oe_contracts_contract \
         WHERE counterparty_type = 'subcontractor' AND project_id = ANY($1) ORDER BY id",
    )
    .bind(projects)
    .fetch_all(&mut *db)
    .await?;
    for (id, status, currency, value, metadata) in contracts {
        found.push(Agreement {
            id,
            live: matches!(status.as_deref(), Some("active" | "suspended" | "completed")),
            currency: code(currency),
            value: dec(value.as_deref())?,
            awards: awards(&json_of(metadata.as_deref())?)?,
        });
    }
    Ok((found, links))
}

async fn pay_apps(db: &mut PgConnection, projects: &[String]) -> Result<Vec<PayApp>, Stop> {
    let rows: Vec<(String, String, Option<String>, Option<String>, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT p.id, p.agreement_id, p.status, p.currency, \
             COALESCE(p.approved_gross_amount, p.gross_amount)::text, \
             COALESCE(p.approved_net_amount, p.net_amount)::text \
             FROM oe_subcontractors_payment_application p \
             JOIN oe_subcontractors_agreement a ON a.id = p.agreement_id \
             WHERE a.project_id = ANY($1) AND p.status IN ('finance_approved', 'paid') ORDER BY p.id",
    )
    .bind(projects)
    .fetch_all(&mut *db)
    .await?;
    rows.into_iter()
        .map(|(id, agreement, status, currency, gross, cash)| {
            Ok(PayApp {
                id,
                agreement,
                paid: status.as_deref() == Some("paid"),
                currency: code(currency),
                gross: dec(gross.as_deref())?,
                cash: dec(cash.as_deref())?,
            })
        })
        .collect()
}

/// `settled_net`: what of the invoice's net has been paid or withheld.
fn settled(invoice: &Invoice, gross_settled: &HashMap<String, Num>) -> Result<Num, Stop> {
    if invoice.status == "paid" {
        return Ok(invoice.net);
    }
    let settled = get(gross_settled, &invoice.id);
    if !settled.is_positive() {
        return Ok(Num::ZERO);
    }
    let share = if invoice.gross.is_positive() { settled.times(invoice.net)?.over(invoice.gross)? } else { settled };
    let share = if invoice.net.compare(share)?.is_lt() { invoice.net } else { share };
    share.round_even(2)
}

/// An invoice with no live order or agreement, spread over its lines.
fn unlinked(out: &mut Position, invoice: &Invoice, settled: Num, lines: &[Line]) -> Result<(), Stop> {
    let mut total = Num::ZERO;
    for line in lines {
        total = total.plus(line.amount)?;
    }
    if lines.is_empty() || !total.is_positive() {
        return out.emit(Source::new("invoice", &invoice.id, &invoice.currency, settled), invoice.net);
    }
    let (mut full_left, mut act_left) = (invoice.net, settled);
    for (at, line) in lines.iter().enumerate() {
        let (mut full, mut act) = (full_left, act_left);
        if at + 1 < lines.len() {
            full = invoice.net.times(line.amount)?.over(total)?.round_even(2)?;
            act = settled.times(line.amount)?.over(total)?.round_even(2)?;
            full_left = full_left.minus(full)?;
            act_left = act_left.minus(act)?;
        }
        let mut source = Source::new("invoice", &invoice.id, &invoice.currency, act);
        source.wbs.clone_from(&line.wbs);
        source.category.clone_from(&line.category);
        out.emit(source, full)?;
    }
    Ok(())
}

/// `load_cost_position` and `build_cost_position`.
pub(crate) async fn load(db: &mut PgConnection, projects: &[String]) -> Result<Position, Stop> {
    let invoices = invoices(db, projects).await?;
    let payments = payments(db, projects).await?;
    let invoice_lines = lines(db, projects).await?;
    let orders = orders(db, projects).await?;
    let order_ids: Vec<&str> = orders.iter().map(|order| order.id.as_str()).collect();
    let received = received(db, &order_ids).await?;
    let order_wbs = order_wbs(db, &order_ids).await?;
    let (rows, links) = agreements(db, projects).await?;
    let pay_apps = pay_apps(db, projects).await?;

    // An agreement and the contract that records it are one commitment: one stands for the other.
    let by_id: HashMap<&str, &Agreement> = rows.iter().map(|row| (row.id.as_str(), row)).collect();
    let mut stands_for: HashMap<&str, &str> = HashMap::new();
    for (contract, agreement) in &links {
        let live = |id: &str| by_id.get(id).is_some_and(|row| row.live);
        if live(contract) && !live(agreement) {
            stands_for.insert(agreement, contract);
        } else {
            stands_for.insert(contract, agreement);
        }
    }
    let billed = |id: &str| stands_for.get(id).map_or_else(|| id.to_owned(), |other| (*other).to_owned());
    let mut tokens: HashMap<String, HashSet<&str>> = HashMap::new();
    for row in &rows {
        tokens.entry(billed(&row.id)).or_default().extend(row.awards.iter().map(String::as_str));
    }
    let mut live: Vec<&Agreement> = rows.iter().filter(|row| !stands_for.contains_key(row.id.as_str())).collect();
    let mut into_order: HashMap<&str, &str> = HashMap::new();
    let mut floor: HashMap<String, Num> = HashMap::new();
    for order in &orders {
        let mut kept = Vec::new();
        for sub in live {
            let awarded = sub.currency == order.currency
                && tokens.get(&sub.id).is_some_and(|tokens| order.awards.iter().any(|a| tokens.contains(a.as_str())));
            if !awarded {
                kept.push(sub);
                continue;
            }
            into_order.insert(&sub.id, &order.id);
            if sub.live {
                let most = larger(get(&floor, &order.id), sub.value)?;
                floor.insert(order.id.clone(), most);
            }
        }
        live = kept;
    }

    let mut gross_settled: HashMap<String, Num> = HashMap::new();
    for pay in &payments {
        let paid = pay.amount.plus(pay.withheld)?;
        let paid = if pay.refund { Num::ZERO.minus(paid)? } else { paid };
        bump(&mut gross_settled, &pay.invoice, paid)?;
    }

    let mut out = Position::default();
    let order_of: HashMap<&str, &Order> = orders.iter().map(|order| (order.id.as_str(), order)).collect();
    let live_of: HashMap<&str, &Agreement> = live.iter().map(|row| (row.id.as_str(), *row)).collect();
    let (mut invoiced_on, mut settled_on) = (HashMap::new(), HashMap::new());
    let (mut approved_on, mut settled_under) = (HashMap::new(), HashMap::new());
    let counted = |invoice: &&Invoice| matches!(invoice.status.as_str(), "pending" | "approved" | "sent" | "paid");
    for invoice in invoices.iter().filter(counted) {
        add(&mut out.invoiced, &invoice.currency, invoice.net)?;
        let agreement = invoice.agreement.as_deref().map(billed);
        let order =
            invoice.order.as_deref().or_else(|| agreement.as_deref().and_then(|id| into_order.get(id).copied()));
        let order = order.and_then(|id| order_of.get(id)).filter(|order| order.currency == invoice.currency);
        let agreement = agreement.as_deref().and_then(|id| live_of.get(id)).filter(|a| a.currency == invoice.currency);
        let paid = settled(invoice, &gross_settled)?;
        if let Some(order) = order {
            bump(&mut invoiced_on, &order.id, invoice.net)?;
            bump(&mut settled_on, &order.id, paid)?;
        } else if let Some(agreement) = agreement {
            bump(&mut approved_on, &agreement.id, invoice.net)?;
            bump(&mut settled_under, &agreement.id, paid)?;
        } else {
            unlinked(&mut out, invoice, paid, invoice_lines.get(&invoice.id).map_or(&[][..], Vec::as_slice))?;
        }
    }

    let billed_apps: HashSet<&str> =
        invoices.iter().filter(counted).filter_map(|invoice| invoice.pay_app.as_deref()).collect();
    for app in pay_apps.iter().filter(|app| !billed_apps.contains(app.id.as_str())) {
        add(&mut out.invoiced, &app.currency, app.gross)?;
        if app.paid {
            add(&mut out.paid, &app.currency, app.cash)?;
            add(&mut out.paid_net, &app.currency, app.cash)?;
        }
        let agreement = billed(&app.agreement);
        let order = into_order.get(agreement.as_str()).and_then(|id| order_of.get(id));
        let order = order.filter(|order| order.currency == app.currency);
        let agreement = live_of.get(agreement.as_str()).filter(|a| a.currency == app.currency);
        if let Some(order) = order {
            bump(&mut invoiced_on, &order.id, app.gross)?;
            if app.paid {
                bump(&mut settled_on, &order.id, app.gross)?;
            }
        } else if let Some(agreement) = agreement {
            bump(&mut approved_on, &agreement.id, app.gross)?;
            if app.paid {
                bump(&mut settled_under, &agreement.id, app.gross)?;
            }
        } else {
            let paid = if app.paid { app.gross } else { Num::ZERO };
            let mut source = Source::new("pay_app", &app.id, &app.currency, paid);
            source.category = Some(SUBCONTRACT_CATEGORY.to_owned());
            out.emit(source, app.gross)?;
        }
    }

    for order in &orders {
        let full = larger(larger(order.net, get(&floor, &order.id))?, get(&invoiced_on, &order.id))?;
        let incurred = larger(get(&received, &order.id), get(&settled_on, &order.id))?;
        let mut source = Source::new("po", &order.id, &order.currency, incurred);
        source.wbs = order_wbs.get(&order.id).cloned();
        out.emit(source, full)?;
    }
    for agreement in &live {
        let approved = get(&approved_on, &agreement.id);
        let full = if agreement.live { larger(agreement.value, approved)? } else { approved };
        let paid = get(&settled_under, &agreement.id);
        let mut source = Source::new("subcontract", &agreement.id, &agreement.currency, paid);
        source.category = Some(SUBCONTRACT_CATEGORY.to_owned());
        out.emit(source, full)?;
    }

    let mut net_share = HashMap::new();
    for invoice in &invoices {
        let share = if invoice.gross.is_positive() { invoice.net.over(invoice.gross)? } else { Num::ONE };
        net_share.insert(invoice.id.as_str(), share);
    }
    let mut with_payments = HashSet::new();
    for pay in &payments {
        with_payments.insert(pay.invoice.as_str());
        let signed = if pay.refund { Num::ZERO.minus(pay.amount)? } else { pay.amount };
        add(&mut out.paid, &pay.currency, signed)?;
        let share = net_share.get(pay.invoice.as_str()).copied().unwrap_or(Num::ONE);
        add(&mut out.paid_net, &pay.currency, signed.times(share)?)?;
    }
    for invoice in invoices.iter().filter(|i| i.status == "paid" && !with_payments.contains(i.id.as_str())) {
        add(&mut out.paid, &invoice.currency, invoice.gross)?;
        add(&mut out.paid_net, &invoice.currency, invoice.net)?;
    }
    Ok(out)
}
