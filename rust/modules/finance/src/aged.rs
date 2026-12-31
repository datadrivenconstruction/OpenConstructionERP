//! Ageing and the statement of account: what is open on each invoice as of a day, and the movements
//! with one counterparty. The arithmetic is `ageing.py` and `account_statement.py`.

use std::{cmp::Ordering, collections::HashMap};

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask,
    num::{Num, Plain},
    stored::failed,
    text::day,
};
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};
use time::{Date, Duration};

use crate::{
    MISSING,
    books::{cents, number},
    named,
    reads::contact_names,
};

const CAP: usize = 50_000;
const BUCKETS: [&str; 5] = ["current", "1_30", "31_60", "61_90", "over_90"];
const DIRECTIONS: [&str; 2] = ["payable", "receivable"];

pub(crate) fn routes(module: Module) -> Module {
    let read = Access::NoProject {
        permission: Some("finance.read"),
        reason: "the handler checks a named project and keeps to those the caller can open",
    };
    module.get("get_ageing", "/api/v1/finance/ageing/", read, State::On, ageing).get(
        "get_account_statement",
        "/api/v1/finance/statement-of-account/",
        read,
        State::On,
        statement,
    )
}

#[derive(FromRow)]
pub(crate) struct Row {
    pub(crate) id: String,
    pub(crate) invoice_number: String,
    pub(crate) project_id: String,
    entity: Option<String>,
    pub(crate) contact_id: Option<String>,
    pub(crate) direction: String,
    pub(crate) status: String,
    pub(crate) currency_code: String,
    invoice_date: Option<String>,
    due_date: Option<String>,
    total: String,
    retention: String,
    terms: Option<String>,
    pub(crate) scheduled: Option<String>,
    paid: Option<String>,
    paid_on: Option<String>,
    withheld: Option<String>,
    release_date: Option<String>,
    is_refund: Option<bool>,
}

/// `load_ageing_invoices`: `$1` statuses, `$2` project, `$3` caller, `$4` administrator, `$5` entity,
/// `$6` direction, `$7` contact, `$8` currency, `$9` invoices, `$10` only projects naming no entity.
const ROWS: &str = "SELECT i.id, i.invoice_number, i.project_id, \
    COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) AS entity, \
    i.contact_id, i.invoice_direction AS direction, i.status, i.currency_code, i.invoice_date, i.due_date, \
    i.amount_total::text AS total, i.retention_amount::text AS retention, i.payment_terms_days AS terms, i.scheduled_payment_date AS scheduled, \
    p.amount::text AS paid, p.payment_date AS paid_on, p.withholding_amount::text AS withheld, \
    p.withholding_release_date AS release_date, p.is_refund \
    FROM oe_finance_invoice i JOIN oe_projects_project j ON j.id = i.project_id \
    LEFT JOIN oe_finance_payment p ON p.invoice_id = i.id \
    WHERE ($1::text[] IS NULL OR i.status = ANY($1)) AND CASE WHEN $2::text IS NOT NULL THEN i.project_id = $2 ELSE $4 \
    OR j.owner_id = $3 OR j.id IN (SELECT t.project_id FROM oe_teams_membership m \
    JOIN oe_teams_team t ON t.id = m.team_id WHERE m.user_id = $3) \
    OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
    IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $3) END \
    AND ($5::text IS NULL OR COALESCE(j.legal_entity_id, \
    (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) = $5) \
    AND ($6::text IS NULL OR i.invoice_direction = $6) AND ($7::text IS NULL OR i.contact_id = $7) \
    AND ($8::text IS NULL OR i.currency_code = $8) AND ($9::text[] IS NULL OR i.id = ANY($9)) \
    AND (NOT $10 OR (j.legal_entity_id IS NULL AND NOT EXISTS \
    (SELECT 1 FROM oe_legal_entities_entity WHERE is_default))) ORDER BY i.id, p.id LIMIT 50001";

struct Payment {
    amount: Num,
    on: Option<Date>,
    withheld: Num,
    release: Option<Date>,
    refund: bool,
}

pub(crate) struct Invoice {
    pub(crate) row: Row,
    payments: Vec<Payment>,
}

/// `_iso`: the day a stored text starts with; a spelling only Python reads is forwarded.
fn iso(value: Option<&str>) -> Result<Option<Date>, Stop> {
    let Some(value) = value.filter(|value| !value.is_empty()) else { return Ok(None) };
    let found = value.get(..10).and_then(day);
    found.map(Some).ok_or(Stop::Forward("a day in another spelling"))
}

/// What to read; an absent filter leaves everything in.
#[derive(Default)]
pub(crate) struct Wanted<'a> {
    pub(crate) statuses: Option<&'a [&'a str]>,
    pub(crate) project: Option<&'a str>,
    /// Keep to the projects this person can open.
    pub(crate) scope: Option<&'a Principal>,
    pub(crate) entity: Option<&'a str>,
    pub(crate) direction: Option<&'a str>,
    pub(crate) contact: Option<&'a str>,
    pub(crate) currency: Option<&'a str>,
    pub(crate) invoices: Option<&'a [&'a str]>,
    pub(crate) unassigned: bool,
}

pub(crate) async fn load(ctx: &Ctx, wanted: Wanted<'_>) -> Result<Vec<Invoice>, Stop> {
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    load_on(&mut db, wanted).await
}

/// The same, seeing what the transaction has written.
pub(crate) async fn load_on(db: &mut PgConnection, wanted: Wanted<'_>) -> Result<Vec<Invoice>, Stop> {
    let rows: Vec<Row> = sqlx::query_as(ROWS)
        .bind(wanted.statuses)
        .bind(wanted.project)
        .bind(wanted.scope.map(|user| user.id.as_str()))
        .bind(wanted.scope.is_none_or(Principal::is_admin))
        .bind(wanted.entity)
        .bind(wanted.direction)
        .bind(wanted.contact)
        .bind(wanted.currency)
        .bind(wanted.invoices)
        .bind(wanted.unassigned)
        .fetch_all(db)
        .await
        .map_err(failed)?;
    if rows.len() > CAP {
        return Err(Stop::Forward("more rows than Python reads"));
    }
    let mut invoices: Vec<Invoice> = Vec::new();
    for mut row in rows {
        let payment = match row.paid.take() {
            Some(amount) => Some(Payment {
                amount: number(&amount)?,
                on: iso(row.paid_on.as_deref())?,
                withheld: number(row.withheld.as_deref().unwrap_or("0"))?,
                release: iso(row.release_date.as_deref())?,
                refund: row.is_refund == Some(true),
            }),
            None => None,
        };
        match invoices.last_mut().filter(|last| last.row.id == row.id) {
            Some(last) => last.payments.extend(payment),
            None => invoices.push(Invoice { row, payments: payment.into_iter().collect() }),
        }
    }
    Ok(invoices)
}

/// `effective_due_date`: the due day, else the invoice day plus its terms.
fn due_on(row: &Row) -> Result<Option<Date>, Stop> {
    if let Some(due) = iso(row.due_date.as_deref())? {
        return Ok(Some(due));
    }
    let Some(issued) = iso(row.invoice_date.as_deref())? else { return Ok(None) };
    let terms = row.terms.as_deref().unwrap_or_default().trim();
    let digits = terms.strip_prefix('-').unwrap_or(terms);
    let days = if !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit()) {
        let days: i64 = digits.parse().map_err(|_| Stop::Forward("terms too long"))?;
        if terms.starts_with('-') { 0 } else { days }
    } else if terms.chars().any(char::is_numeric) {
        return Err(Stop::Forward("terms in another spelling"));
    } else {
        0
    };
    let due = (days < 1_000_000).then(|| issued.checked_add(Duration::days(days))).flatten();
    due.filter(|due| due.year() <= 9999).map(Some).ok_or(Stop::Forward("a day after the year 9999"))
}

/// One invoice's open position, `open_balance`.
pub(crate) struct Open {
    invoice_id: String,
    invoice_number: String,
    project_id: String,
    invoice_date: Option<String>,
    pub(crate) due_date: Option<String>,
    days: i64,
    bucket: usize,
    total: Num,
    paid: Num,
    pub(crate) due: Num,
    credit: Num,
    held: Num,
    released: Num,
}

impl Open {
    /// `is_open`: whether anything is still owed, held or to be recovered on it.
    pub(crate) fn is_open(&self) -> bool {
        [self.due, self.credit, self.held, self.released].iter().any(|amount| !amount.is_zero())
    }
}

pub(crate) fn open(invoice: &Invoice, cutoff: Date) -> Result<Open, Stop> {
    let row = &invoice.row;
    let (mut cash, mut withheld, mut released) = (Num::ZERO, Num::ZERO, Num::ZERO);
    for pay in &invoice.payments {
        if pay.on.is_some_and(|on| on > cutoff) {
            continue;
        }
        if pay.refund {
            cash = cash.minus(pay.amount)?;
            continue;
        }
        cash = cash.plus(pay.amount)?;
        withheld = withheld.plus(pay.withheld)?;
        if pay.release.is_some_and(|release| release <= cutoff) {
            released = released.plus(pay.withheld)?;
        }
    }
    let (total, scheduled) = (number(&row.total)?, number(&row.retention)?);
    let retention = if withheld.compare(scheduled)?.is_gt() { withheld } else { scheduled };
    let remainder = total.minus(retention)?.minus(cash)?;
    let due = if remainder.is_positive() { remainder } else { Num::ZERO };
    let credit = if remainder.is_negative() { Num::ZERO.minus(remainder)? } else { Num::ZERO };
    let due_day = due_on(row)?;
    let days = due_day.map_or(0, |due| (cutoff - due).whole_days());
    let bucket = match days {
        ..=0 => 0,
        1..=30 => 1,
        31..=60 => 2,
        61..=90 => 3,
        _ => 4,
    };
    Ok(Open {
        invoice_id: row.id.clone(),
        invoice_number: row.invoice_number.clone(),
        project_id: row.project_id.clone(),
        invoice_date: row.invoice_date.clone(),
        due_date: due_day.map(|due| due.to_string()),
        days: days.max(0),
        bucket,
        total: cents(total)?,
        paid: cents(cash)?,
        due: cents(due)?,
        credit: cents(credit)?,
        held: cents(retention.minus(released)?)?,
        released: cents(released)?,
    })
}

/// Legal entity, currency, direction.
type Scope = (Option<String>, String, String);

struct Rollup {
    scope: Scope,
    contact: Option<String>,
    /// A bucket nothing was added to is written `0`, the others with two places.
    buckets: [Option<Num>; 5],
    total_due: Num,
    credit: Num,
    held: Num,
    released: Num,
    count: i64,
    oldest: i64,
    invoices: Vec<Open>,
}

impl Rollup {
    fn new(scope: Scope, contact: Option<String>) -> Self {
        Self {
            scope,
            contact,
            buckets: [None; 5],
            total_due: Num::ZERO,
            credit: Num::ZERO,
            held: Num::ZERO,
            released: Num::ZERO,
            count: 0,
            oldest: 0,
            invoices: Vec::new(),
        }
    }

    fn add(&mut self, open: &Open) -> Result<(), Stop> {
        let bucket = &mut self.buckets[open.bucket];
        *bucket = Some(cents(bucket.unwrap_or(Num::ZERO).plus(open.due)?)?);
        self.total_due = cents(self.total_due.plus(open.due)?)?;
        self.credit = cents(self.credit.plus(open.credit)?)?;
        self.held = cents(self.held.plus(open.held)?)?;
        self.released = cents(self.released.plus(open.released)?)?;
        self.count += 1;
        if !open.due.is_zero() {
            self.oldest = self.oldest.max(open.days);
        }
        Ok(())
    }

    fn overdue(&self) -> Result<Num, Stop> {
        self.total_due.minus(self.buckets[0].unwrap_or(Num::ZERO))
    }

    fn answer(&self, names: &HashMap<String, String>, entities: &HashMap<String, String>) -> Value {
        let (entity, currency, direction) = &self.scope;
        let buckets: Map<String, Value> = BUCKETS
            .iter()
            .zip(self.buckets)
            .map(|(name, sum)| ((*name).to_owned(), json!(sum.map_or_else(|| "0".to_owned(), |s| s.to_string()))))
            .collect();
        let invoices: Vec<Value> = self
            .invoices
            .iter()
            .map(|line| {
                json!({
                    "invoice_id": line.invoice_id,
                    "invoice_number": line.invoice_number,
                    "project_id": line.project_id,
                    "invoice_date": line.invoice_date,
                    "due_date": line.due_date,
                    "days_past_due": line.days,
                    "bucket": BUCKETS[line.bucket],
                    "total": Plain(line.total).to_string(),
                    "paid": Plain(line.paid).to_string(),
                    "due": Plain(line.due).to_string(),
                    "credit": Plain(line.credit).to_string(),
                    "retention_held": Plain(line.held).to_string(),
                    "retention_released": Plain(line.released).to_string(),
                })
            })
            .collect();
        json!({
            "legal_entity_id": entity,
            "legal_entity_name": entity.as_ref().and_then(|id| entities.get(id)),
            "currency_code": currency,
            "direction": direction,
            "contact_id": self.contact,
            "counterparty_name": self.contact.as_ref().and_then(|id| names.get(id)),
            "buckets": buckets,
            "total_due": Plain(self.total_due).to_string(),
            "credit": Plain(self.credit).to_string(),
            "retention_held": Plain(self.held).to_string(),
            "retention_released": Plain(self.released).to_string(),
            "invoice_count": self.count,
            "oldest_days_past_due": self.oldest,
            "invoices": invoices,
        })
    }
}

/// `_order`: by scope, the most overdue first.
fn ordered(rollups: Vec<Rollup>) -> Result<Vec<Rollup>, Stop> {
    let mut keyed = Vec::with_capacity(rollups.len());
    for rollup in rollups {
        keyed.push((rollup.overdue()?, rollup));
    }
    let scope = |r: &Rollup| (r.scope.0.clone().unwrap_or_default(), r.scope.1.clone(), r.scope.2.clone());
    keyed.sort_by(|(overdue, a), (other, b)| {
        let larger = |x: &Num, y: Num| y.compare(*x).unwrap_or(Ordering::Equal);
        scope(a).cmp(&scope(b)).then_with(|| larger(overdue, *other)).then_with(|| larger(&a.total_due, b.total_due))
    });
    Ok(keyed.into_iter().map(|(_, rollup)| rollup).collect())
}

/// `build_ageing`: the lines per counterparty, the totals and the number of drafts.
fn build<'a>(
    invoices: impl Iterator<Item = &'a Invoice>,
    cutoff: Date,
) -> Result<(Vec<Rollup>, Vec<Rollup>, i64), Stop> {
    let (mut groups, mut totals): (Vec<Rollup>, Vec<Rollup>) = (Vec::new(), Vec::new());
    let mut group_at: HashMap<(Scope, Option<String>), usize> = HashMap::new();
    let mut total_at: HashMap<Scope, usize> = HashMap::new();
    let mut drafts = 0;
    for invoice in invoices {
        let row = &invoice.row;
        match row.status.as_str() {
            "draft" => {
                drafts += 1;
                continue;
            }
            "pending" | "approved" | "sent" => {}
            _ => continue,
        }
        let balance = open(invoice, cutoff)?;
        if [balance.due, balance.credit, balance.held, balance.released].into_iter().all(Num::is_zero) {
            continue;
        }
        let scope: Scope = (row.entity.clone(), row.currency_code.clone(), row.direction.clone());
        let total = *total_at.entry(scope.clone()).or_insert_with(|| {
            totals.push(Rollup::new(scope.clone(), None));
            totals.len() - 1
        });
        totals[total].add(&balance)?;
        let line = *group_at.entry((scope.clone(), row.contact_id.clone())).or_insert_with(|| {
            groups.push(Rollup::new(scope, row.contact_id.clone()));
            groups.len() - 1
        });
        groups[line].add(&balance)?;
        groups[line].invoices.push(balance);
    }
    for line in &mut groups {
        line.invoices.sort_by(|a, b| (&a.due_date, &a.invoice_number).cmp(&(&b.due_date, &b.invoice_number)));
    }
    Ok((ordered(groups)?, ordered(totals)?, drafts))
}

/// `_fetch_legal_entity_names`
async fn entity_names(ctx: &Ctx, ids: &[String]) -> Result<HashMap<String, String>, Stop> {
    let rows: Vec<(String, String)> =
        sqlx::query_as("SELECT id, code || ' - ' || name FROM oe_legal_entities_entity WHERE id = ANY($1)")
            .bind(ids)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    Ok(rows.into_iter().collect())
}

/// The day asked for, else today in UTC.
async fn cutoff(ctx: &Ctx, name: &str) -> Result<Date, Stop> {
    if let Some(asked) = ask::day(ctx, name)? {
        return Ok(asked);
    }
    let today: String = sqlx::query_scalar("SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD')")
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    day(&today).ok_or(MISSING)
}

async fn ageing(ctx: Ctx, user: Principal) -> Outcome {
    let as_of = cutoff(&ctx, "as_of").await?;
    let direction = ask::one_of(&ctx, "direction", &DIRECTIONS)?;
    let entity = ask::id(&ctx, "legal_entity_id")?;
    let project = named(&ctx, &user).await?;
    let statuses = ["pending", "approved", "sent", "draft"];
    let wanted =
        Wanted { statuses: Some(&statuses), project, scope: Some(&user), entity, direction, ..Wanted::default() };
    let invoices = load(&ctx, wanted).await?;
    let (groups, totals, drafts) = build(invoices.iter(), as_of)?;
    let contacts: Vec<String> = groups.iter().filter_map(|group| group.contact.clone()).collect();
    let names = contact_names(&ctx, &contacts).await?;
    let ids: Vec<String> = totals.iter().filter_map(|total| total.scope.0.clone()).collect();
    let entities = entity_names(&ctx, &ids).await?;
    // A total lists no invoices.
    let lines: Vec<Value> = groups.iter().map(|group| group.answer(&names, &entities)).collect();
    let sums: Vec<Value> = totals.iter().map(|total| total.answer(&names, &entities)).collect();
    Reply::json(&json!({
        "as_of": as_of.to_string(),
        "buckets": BUCKETS,
        "groups": lines,
        "totals": sums,
        "drafts_excluded": drafts,
    }))
}

struct Movement {
    on: Date,
    order: u8,
    kind: &'static str,
    invoice_number: String,
    invoice_id: String,
    project_id: String,
    charge: Option<Num>,
    credit: Option<Num>,
}

async fn statement(ctx: Ctx, user: Principal) -> Outcome {
    const WORDS: Stop = Stop::Forward("Python words this refusal");
    let contact = ask::text(&ctx, "contact_id", 1, 36)?.ok_or(WORDS)?;
    let currency = ask::text(&ctx, "currency", 3, 3)?.ok_or(WORDS)?;
    if !currency.bytes().all(|b| b.is_ascii_alphabetic()) {
        return Err(WORDS);
    }
    let currency = currency.to_ascii_uppercase();
    let direction = ask::one_of(&ctx, "direction", &DIRECTIONS)?.unwrap_or("receivable");
    let entity = ask::id(&ctx, "legal_entity_id")?;
    if ctx.query("format").is_some_and(|format| format != "json") {
        return Err(Stop::Forward("the sheet is Python's"));
    }
    let start = ask::day(&ctx, "date_from")?;
    let end = cutoff(&ctx, "date_to").await?;
    let statuses = ["pending", "approved", "sent", "paid"];
    let wanted = Wanted {
        statuses: Some(&statuses),
        scope: Some(&user),
        entity,
        direction: Some(direction),
        contact: Some(contact),
        currency: Some(&currency),
        ..Wanted::default()
    };
    let invoices = load(&ctx, wanted).await?;
    let mut movements = Vec::new();
    for invoice in &invoices {
        let row = &invoice.row;
        let movement = |on, order, kind, charge, credit| Movement {
            on,
            order,
            kind,
            invoice_number: row.invoice_number.clone(),
            invoice_id: row.id.clone(),
            project_id: row.project_id.clone(),
            charge,
            credit,
        };
        if let Some(issued) = iso(row.invoice_date.as_deref())?.filter(|issued| *issued <= end) {
            movements.push(movement(issued, 0, "invoice", Some(cents(number(&row.total)?)?), None));
        }
        for pay in &invoice.payments {
            let Some(on) = pay.on.filter(|on| *on <= end) else { continue };
            let amount = Some(cents(pay.amount)?);
            movements.push(if pay.refund {
                movement(on, 1, "refund", amount, None)
            } else {
                movement(on, 1, "payment", None, amount)
            });
        }
    }
    movements.sort_by(|a, b| (a.on, a.order, &a.invoice_number).cmp(&(b.on, b.order, &b.invoice_number)));
    let (mut opening, mut charged, mut credited) = (None, None, None);
    let mut balance = Num::ZERO;
    let mut lines = Vec::new();
    let written = |sum: Option<Num>| sum.map_or_else(|| "0".to_owned(), |sum| Plain(sum).to_string());
    let added = |sum: Option<Num>, more: Option<Num>| -> Result<Option<Num>, Stop> {
        Ok(Some(cents(sum.unwrap_or(Num::ZERO).plus(more.unwrap_or(Num::ZERO))?)?))
    };
    for movement in movements {
        let delta = movement.charge.unwrap_or(Num::ZERO).minus(movement.credit.unwrap_or(Num::ZERO))?;
        if start.is_some_and(|start| movement.on < start) {
            let brought = cents(opening.unwrap_or(Num::ZERO).plus(delta)?)?;
            opening = Some(brought);
            balance = brought;
            continue;
        }
        balance = cents(balance.plus(delta)?)?;
        charged = added(charged, movement.charge)?;
        credited = added(credited, movement.credit)?;
        lines.push(json!({
            "entry_date": movement.on.to_string(),
            "kind": movement.kind,
            "reference": movement.invoice_number,
            "invoice_id": movement.invoice_id,
            "project_id": movement.project_id,
            "charge": written(movement.charge),
            "credit": written(movement.credit),
            "balance": Plain(balance).to_string(),
        }));
    }
    let (_, totals, _) = build(invoices.iter(), end)?;
    let names = contact_names(&ctx, &[contact.to_owned()]).await?;
    let mut ids: Vec<String> = totals.iter().filter_map(|total| total.scope.0.clone()).collect();
    ids.extend(entity.map(str::to_owned));
    let entities = entity_names(&ctx, &ids).await?;
    let ageing: Vec<Value> = totals.iter().map(|total| total.answer(&names, &entities)).collect();
    Reply::json(&json!({
        "contact_id": contact,
        "counterparty_name": names.get(contact),
        "direction": direction,
        "currency_code": currency,
        "legal_entity_id": entity,
        "legal_entity_name": entity.and_then(|id| entities.get(id)),
        "date_from": start.map(|start| start.to_string()),
        "date_to": end.to_string(),
        "opening_balance": written(opening),
        "closing_balance": Plain(cents(balance)?).to_string(),
        "total_charged": written(charged),
        "total_credited": written(credited),
        "lines": lines,
        "ageing": ageing,
    }))
}
