//! Changes of a notice, a request, an order, a daywork sheet and the two claims, and opening or
//! changing a final account. Every refusal is left to Python, as is what needs more than a right or
//! writes a history row: a hand-over of the ball and a new money figure of an order.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    body::{flag, id, list, record, stripped, whole},
    json, new_id,
    num::Num,
    stored::failed,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, postgres::PgRow};

use crate::{
    _DAYWORK_ONE, _DISRUPTION_ONE, _EXTENSION_ONE, ACCOUNT, CHECKED, Daywork, Disruption, Extension, FinalAccount,
    NOTICE, Notice, ORDER, Order, REQUEST, Request,
    write::{MISSING, choice, done, finite, locked, put, put_number, sent},
};

const NOTICE_STATUSES: [&str; 4] = ["issued", "acknowledged", "responded", "closed"];
const RECIPIENTS: [&str; 5] = ["owner", "contractor", "architect", "engineer", "consultant"];
const REQUEST_STATUSES: [&str; 6] = ["draft", "submitted", "under_review", "approved", "rejected", "converted_to_vo"];
const CLASSIFICATIONS: [&str; 6] = ["scope_change", "unforeseen", "owner_change", "design_dev", "regulatory", "other"];
const URGENCIES: [&str; 3] = ["low", "med", "high"];
const ORDER_STATUSES: [&str; 4] = ["issued", "in_progress", "completed", "voided"];
const SHEET_STATUSES: [&str; 4] = ["draft", "signed", "disputed", "billed"];
const DISRUPTION_STATUSES: [&str; 5] = ["draft", "submitted", "under_review", "agreed", "rejected"];
const EXTENSION_STATUSES: [&str; 5] = ["draft", "submitted", "under_review", "granted", "rejected"];
const CAUSES: [&str; 4] = ["employer_caused", "neutral", "contractor_caused", "concurrent"];
const ACCOUNT_STATUSES: [&str; 4] = ["draft", "agreed", "disputed", "closed"];

pub(crate) fn routes(module: Module) -> Module {
    let update = Access::NoProject { permission: Some("variations.update"), reason: CHECKED };
    let new = Access::ProjectInBody { permission: Some("variations.create"), rule: Rule::Shared };
    module
        .write_body(
            "update_notice",
            Method::PATCH,
            "/api/v1/variations/notices/{notice_id}",
            update,
            State::On,
            update_notice,
        )
        .write_body(
            "update_variation_request",
            Method::PATCH,
            "/api/v1/variations/variation-requests/{vr_id}",
            update,
            State::On,
            update_variation_request,
        )
        .write_body(
            "update_variation_order",
            Method::PATCH,
            "/api/v1/variations/variation-orders/{vo_id}",
            update,
            State::On,
            update_variation_order,
        )
        .write_body(
            "update_daywork_sheet",
            Method::PATCH,
            "/api/v1/variations/daywork-sheets/{sheet_id}",
            update,
            State::On,
            update_daywork_sheet,
        )
        .write_body(
            "update_disruption_claim",
            Method::PATCH,
            "/api/v1/variations/disruption-claims/{claim_id}",
            update,
            State::On,
            update_disruption_claim,
        )
        .write_body(
            "update_eot_claim",
            Method::PATCH,
            "/api/v1/variations/eot-claims/{claim_id}",
            update,
            State::On,
            update_eot_claim,
        )
        .write_body(
            "create_final_account",
            Method::POST,
            "/api/v1/variations/final-accounts/",
            new,
            State::On,
            create_final_account,
        )
        .write_body(
            "update_final_account",
            Method::PATCH,
            "/api/v1/variations/final-accounts/{fa_id}",
            update,
            State::On,
            update_final_account,
        )
}

/// The whole record, as the change has left it.
async fn answer<T>(change: &mut Change, sql: &'static str, id: &str) -> Result<Reply, Stop>
where
    T: Serialize + Send + Unpin + for<'r> FromRow<'r, PgRow>,
{
    let row: T = sqlx::query_as(sql).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&row)
}

/// `_pop_edited_status`: an unchanged status is dropped; an edit may only go back to draft or into
/// review, where the record's own table of moves allows it.
fn moved(wanted: Option<&str>, current: &str, moves: &[(&str, &[&str])]) -> Result<Option<String>, Stop> {
    let Some(wanted) = wanted.filter(|wanted| *wanted != current) else { return Ok(None) };
    let open = matches!(wanted, "draft" | "under_review");
    let allowed = moves.iter().any(|(from, to)| *from == current && to.contains(&wanted));
    if open && allowed { Ok(Some(wanted.to_owned())) } else { Err(MISSING) }
}

/// A stored text column of the record the change holds.
async fn stored(change: &mut Change, sql: &'static str, id: &str) -> Result<Option<String>, Stop> {
    Ok(sqlx::query_scalar(sql).bind(id).fetch_one(change.db()).await?)
}

fn text_of(value: &Value) -> Option<String> {
    stripped(0, usize::MAX)(value)
}

fn words(most: usize) -> impl Fn(&Value) -> Option<String> {
    stripped(0, most)
}

/// `FiniteDecimal` with a size below 1e15.
fn money(value: &Value) -> Option<Num> {
    let limit = Num::new(10_u128.pow(15), 0);
    finite(value).filter(|number| number.abs().compare(limit).is_ok_and(std::cmp::Ordering::is_lt))
}

fn span(least: i64, most: i64) -> impl Fn(&Value) -> Option<i32> {
    move |value| whole(least, most)(value).and_then(|number| i32::try_from(number).ok())
}

fn put_record(update: &mut Update, column: &'static str, value: Option<serde_json::Map<String, Value>>) {
    if let Some(value) = value {
        update.put(column, json::dumps(&Value::Object(value)), "::text::json");
    }
}

/// A new holder of the ball writes a hand-over row with both names: Python's.
async fn same_holder(
    change: &mut Change,
    sql: &'static str,
    id: &str,
    wanted: Option<&Option<String>>,
) -> Result<(), Stop> {
    let Some(wanted) = wanted else { return Ok(()) };
    if stored(change, sql, id).await? == *wanted { Ok(()) } else { Err(MISSING) }
}

// ── Notices ──────────────────────────────────────────────────────────────────

pub(crate) struct NoticeChange {
    title: Option<String>,
    description: Option<String>,
    recipient_type: Option<String>,
    recipient_name: Option<String>,
    target: Option<Option<String>>,
    received: Option<Option<String>>,
    summary: Option<String>,
    status: Option<String>,
    order: Option<Option<String>>,
    ball: Option<Option<String>>,
    due: Option<Option<String>>,
    metadata: Option<serde_json::Map<String, Value>>,
}

impl Input for NoticeChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            title: sent(fields.get("title", words(500))?)?,
            description: sent(fields.get("description", words(10_000))?)?,
            recipient_type: sent(fields.get("recipient_type", choice(&RECIPIENTS))?)?,
            recipient_name: sent(fields.get("recipient_name", words(255))?)?,
            target: fields.get("target_response_date", words(20))?.sent(),
            received: fields.get("response_received_at", words(40))?.sent(),
            summary: sent(fields.get("response_summary", words(10_000))?)?,
            status: fields.get("status", choice(&NOTICE_STATUSES))?.optional(),
            order: fields.get("reference_change_order_id", id)?.sent(),
            ball: fields.get("ball_in_court", words(36))?.sent(),
            due: fields.get("response_due_date", words(40))?.sent(),
            metadata: sent(fields.get("metadata", record)?)?,
        })
    }
}

async fn update_notice(ctx: Ctx, user: Principal, new: NoticeChange, mut change: Change) -> Result<Written, Stop> {
    const SELECT: &str = "SELECT project_id, status::text FROM oe_variations_notice WHERE id = $1 FOR UPDATE";
    let (id, status) = locked(&ctx, &user, &mut change, SELECT, "notice_id").await?;
    // Every move of a notice has its own action.
    let status = moved(new.status.as_deref(), status.as_deref().unwrap_or_default(), &[])?;
    same_holder(&mut change, "SELECT ball_in_court FROM oe_variations_notice WHERE id = $1", &id, new.ball.as_ref())
        .await?;
    let mut update = Update::new("oe_variations_notice");
    put(&mut update, "title", new.title);
    put(&mut update, "description", new.description);
    put(&mut update, "recipient_type", new.recipient_type);
    put(&mut update, "recipient_name", new.recipient_name);
    put(&mut update, "target_response_date", new.target);
    put(&mut update, "response_received_at", new.received);
    put(&mut update, "response_summary", new.summary);
    put(&mut update, "status", status);
    put(&mut update, "reference_change_order_id", new.order);
    put(&mut update, "ball_in_court", new.ball);
    put(&mut update, "response_due_date", new.due);
    put_record(&mut update, "metadata", new.metadata);
    update.run(&id, change.db()).await?;
    let reply = answer::<Notice>(&mut change, NOTICE, &id).await?;
    Ok(done(change, reply))
}

// ── Requests ─────────────────────────────────────────────────────────────────

pub(crate) struct RequestChange {
    title: Option<String>,
    description: Option<String>,
    classification: Option<String>,
    urgency: Option<String>,
    cost: Option<Num>,
    days: Option<i32>,
    currency: Option<String>,
    status: Option<String>,
    notes: Option<String>,
    ball: Option<Option<String>>,
    due: Option<Option<String>>,
    document: Option<Option<String>>,
    revision: Option<Option<String>>,
    page: Option<Option<i32>>,
    metadata: Option<serde_json::Map<String, Value>>,
}

impl Input for RequestChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            title: sent(fields.get("title", words(500))?)?,
            description: sent(fields.get("description", words(20_000))?)?,
            classification: sent(fields.get("classification", choice(&CLASSIFICATIONS))?)?,
            urgency: sent(fields.get("urgency", choice(&URGENCIES))?)?,
            cost: sent(fields.get("estimated_cost_impact", money)?)?,
            days: sent(fields.get("estimated_schedule_days", span(-3650, 3650))?)?,
            currency: sent(fields.get("currency", words(10))?)?,
            status: fields.get("status", choice(&REQUEST_STATUSES))?.optional(),
            notes: sent(fields.get("decision_notes", words(10_000))?)?,
            ball: fields.get("ball_in_court", words(36))?.sent(),
            due: fields.get("response_due_date", words(40))?.sent(),
            document: fields.get("source_document_id", id)?.sent(),
            revision: fields.get("source_revision", words(40))?.sent(),
            page: fields.get("source_page", span(1, i64::from(i32::MAX)))?.sent(),
            metadata: sent(fields.get("metadata", record)?)?,
        })
    }
}

async fn update_variation_request(
    ctx: Ctx,
    user: Principal,
    new: RequestChange,
    mut change: Change,
) -> Result<Written, Stop> {
    const SELECT: &str = "SELECT project_id, status::text FROM oe_variations_request WHERE id = $1 FOR UPDATE";
    let (id, status) = locked(&ctx, &user, &mut change, SELECT, "vr_id").await?;
    let current = status.unwrap_or_default();
    if matches!(current.as_str(), "approved" | "rejected" | "converted_to_vo") {
        return Err(MISSING);
    }
    let status = moved(new.status.as_deref(), &current, &[("submitted", &["under_review"])])?;
    same_holder(&mut change, "SELECT ball_in_court FROM oe_variations_request WHERE id = $1", &id, new.ball.as_ref())
        .await?;
    let mut update = Update::new("oe_variations_request");
    put(&mut update, "title", new.title);
    put(&mut update, "description", new.description);
    put(&mut update, "classification", new.classification);
    put(&mut update, "urgency", new.urgency);
    put_number(&mut update, "estimated_cost_impact", new.cost);
    put(&mut update, "estimated_schedule_days", new.days);
    put(&mut update, "currency", new.currency);
    put(&mut update, "status", status);
    put(&mut update, "decision_notes", new.notes);
    put(&mut update, "ball_in_court", new.ball);
    put(&mut update, "response_due_date", new.due);
    put(&mut update, "source_document_id", new.document);
    put(&mut update, "source_revision", new.revision);
    put(&mut update, "source_page", new.page);
    put_record(&mut update, "metadata", new.metadata);
    update.run(&id, change.db()).await?;
    let reply = answer::<Request>(&mut change, REQUEST, &id).await?;
    Ok(done(change, reply))
}

// ── Orders ───────────────────────────────────────────────────────────────────

pub(crate) struct OrderChange {
    title: Option<String>,
    days: Option<i32>,
    currency: Option<String>,
    agreed: Option<Option<String>>,
    signed_by: Option<Option<String>>,
    status: Option<String>,
    change_order: Option<Option<String>>,
    contract: Option<Option<String>>,
    started: Option<Option<String>>,
    completed: Option<Option<String>>,
    ball: Option<Option<String>>,
    due: Option<Option<String>>,
    metadata: Option<serde_json::Map<String, Value>>,
}

impl Input for OrderChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The committed money of an order is checked against a right and a threshold: Python's.
        if fields.get("final_cost_impact", |_| Some(()))?.sent().is_some() {
            return Err(Stop::Forward("a new cost of an order"));
        }
        Ok(Self {
            title: sent(fields.get("title", words(500))?)?,
            days: sent(fields.get("final_schedule_days", span(-3650, 3650))?)?,
            currency: sent(fields.get("currency", words(10))?)?,
            agreed: fields.get("agreed_at", words(40))?.sent(),
            signed_by: fields.get("signed_by", words(36))?.sent(),
            status: fields.get("status", choice(&ORDER_STATUSES))?.optional(),
            change_order: fields.get("reference_change_order_id", id)?.sent(),
            contract: fields.get("affected_contract_id", id)?.sent(),
            started: fields.get("implementation_started_at", words(40))?.sent(),
            completed: fields.get("implementation_completed_at", words(40))?.sent(),
            ball: fields.get("ball_in_court", words(36))?.sent(),
            due: fields.get("response_due_date", words(40))?.sent(),
            metadata: sent(fields.get("metadata", record)?)?,
        })
    }
}

async fn update_variation_order(
    ctx: Ctx,
    user: Principal,
    new: OrderChange,
    mut change: Change,
) -> Result<Written, Stop> {
    const SELECT: &str = "SELECT project_id, status::text FROM oe_variations_order WHERE id = $1 FOR UPDATE";
    let (id, status) = locked(&ctx, &user, &mut change, SELECT, "vo_id").await?;
    let current = status.unwrap_or_default();
    if matches!(current.as_str(), "completed" | "voided") || new.status.is_some_and(|wanted| wanted != current) {
        return Err(MISSING);
    }
    // A linked change order or contract belongs to the project of the order.
    for (linked, sql) in [
        (
            &new.change_order,
            "SELECT EXISTS (SELECT 1 FROM oe_variations_order o JOIN oe_changeorders_order l \
             ON l.project_id = o.project_id WHERE o.id = $1 AND l.id = $2)",
        ),
        (
            &new.contract,
            "SELECT EXISTS (SELECT 1 FROM oe_variations_order o JOIN oe_contracts_contract l \
             ON l.project_id = o.project_id WHERE o.id = $1 AND l.id = $2)",
        ),
    ] {
        if let Some(Some(linked)) = linked {
            let own: bool = sqlx::query_scalar(sql).bind(&id).bind(linked).fetch_one(change.db()).await?;
            if !own {
                return Err(MISSING);
            }
        }
    }
    same_holder(&mut change, "SELECT ball_in_court FROM oe_variations_order WHERE id = $1", &id, new.ball.as_ref())
        .await?;
    let mut update = Update::new("oe_variations_order");
    put(&mut update, "title", new.title);
    put(&mut update, "final_schedule_days", new.days);
    put(&mut update, "currency", new.currency);
    put(&mut update, "agreed_at", new.agreed);
    put(&mut update, "signed_by", new.signed_by);
    put(&mut update, "reference_change_order_id", new.change_order);
    put(&mut update, "affected_contract_id", new.contract);
    put(&mut update, "implementation_started_at", new.started);
    put(&mut update, "implementation_completed_at", new.completed);
    put(&mut update, "ball_in_court", new.ball);
    put(&mut update, "response_due_date", new.due);
    put_record(&mut update, "metadata", new.metadata);
    update.run(&id, change.db()).await?;
    let reply = answer::<Order>(&mut change, ORDER, &id).await?;
    Ok(done(change, reply))
}

// ── Daywork sheets ───────────────────────────────────────────────────────────

pub(crate) struct SheetChange {
    work_date: Option<Option<String>>,
    description: Option<String>,
    currency: Option<String>,
    status: Option<String>,
    signature: Option<String>,
    contract: Option<Option<String>>,
    markup: Option<Num>,
}

fn markup(value: &Value) -> Option<Num> {
    let most = Num::new(100, 0);
    finite(value).filter(|n| !n.is_negative() && n.compare(most).is_ok_and(std::cmp::Ordering::is_le))
}

impl Input for SheetChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            work_date: fields.get("work_date", words(20))?.sent(),
            description: sent(fields.get("description", words(10_000))?)?,
            currency: sent(fields.get("currency", words(10))?)?,
            status: fields.get("status", choice(&SHEET_STATUSES))?.optional(),
            signature: sent(fields.get("owner_signature_ref", words(255))?)?,
            contract: fields.get("supplied_via_contract_id", id)?.sent(),
            markup: sent(fields.get("markup_percent", markup)?)?,
        })
    }
}

async fn update_daywork_sheet(
    ctx: Ctx,
    user: Principal,
    new: SheetChange,
    mut change: Change,
) -> Result<Written, Stop> {
    const SELECT: &str = "SELECT project_id, status::text FROM oe_variations_daywork_sheet WHERE id = $1 FOR UPDATE";
    let (id, status) = locked(&ctx, &user, &mut change, SELECT, "sheet_id").await?;
    let current = status.unwrap_or_default();
    if matches!(current.as_str(), "signed" | "billed") {
        return Err(MISSING);
    }
    let status = moved(new.status.as_deref(), &current, &[("disputed", &["draft"])])?;
    let mut update = Update::new("oe_variations_daywork_sheet");
    put(&mut update, "work_date", new.work_date);
    put(&mut update, "description", new.description);
    put(&mut update, "currency", new.currency);
    put(&mut update, "status", status);
    put(&mut update, "owner_signature_ref", new.signature);
    put(&mut update, "supplied_via_contract_id", new.contract);
    put_number(&mut update, "markup_percent", new.markup);
    update.run(&id, change.db()).await?;
    let reply = answer::<Daywork>(&mut change, _DAYWORK_ONE, &id).await?;
    Ok(done(change, reply))
}

// ── Claims ───────────────────────────────────────────────────────────────────

/// The moves a claim of either kind has; the last state closes it.
macro_rules! claim_moves {
    ($granted:literal) => {
        &[
            ("draft", &["submitted"][..]),
            ("submitted", &["under_review", $granted, "rejected"][..]),
            ("under_review", &[$granted, "rejected"][..]),
            ("rejected", &["draft"][..]),
        ]
    };
}

pub(crate) struct DisruptionChange {
    description: Option<String>,
    root_cause: Option<String>,
    cost: Option<Num>,
    days: Option<i32>,
    currency: Option<String>,
    evidence: Option<Vec<String>>,
    status: Option<String>,
    decision_at: Option<Option<String>>,
    decided: Option<Option<Num>>,
    notes: Option<String>,
}

impl Input for DisruptionChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            description: sent(fields.get("description", words(20_000))?)?,
            root_cause: sent(fields.get("root_cause", words(10_000))?)?,
            cost: sent(fields.get("cost_amount", money)?)?,
            days: sent(fields.get("schedule_days", span(0, 3650))?)?,
            currency: sent(fields.get("currency", words(10))?)?,
            evidence: sent(fields.get("evidence_refs", list(0, usize::MAX, text_of))?)?,
            status: fields.get("status", choice(&DISRUPTION_STATUSES))?.optional(),
            decision_at: fields.get("decision_at", words(40))?.sent(),
            decided: fields.get("decided_amount", money)?.sent(),
            notes: sent(fields.get("notes", words(10_000))?)?,
        })
    }
}

async fn update_disruption_claim(
    ctx: Ctx,
    user: Principal,
    new: DisruptionChange,
    mut change: Change,
) -> Result<Written, Stop> {
    const SELECT: &str = "SELECT project_id, status::text FROM oe_variations_disruption_claim WHERE id = $1 FOR UPDATE";
    let (id, status) = locked(&ctx, &user, &mut change, SELECT, "claim_id").await?;
    let current = status.unwrap_or_default();
    if current == "agreed" {
        return Err(MISSING);
    }
    let status = moved(new.status.as_deref(), &current, claim_moves!("agreed"))?;
    let mut update = Update::new("oe_variations_disruption_claim");
    put(&mut update, "description", new.description);
    put(&mut update, "root_cause", new.root_cause);
    put_number(&mut update, "cost_amount", new.cost);
    put(&mut update, "schedule_days", new.days);
    put(&mut update, "currency", new.currency);
    if let Some(evidence) = new.evidence {
        let evidence = Value::Array(evidence.into_iter().map(Value::String).collect());
        update.put("evidence_refs", json::dumps(&evidence), "::text::json");
    }
    put(&mut update, "status", status);
    put(&mut update, "decision_at", new.decision_at);
    if let Some(decided) = new.decided {
        update.put("decided_amount", decided.map(|n| n.to_string()), "::text::numeric");
    }
    put(&mut update, "notes", new.notes);
    update.run(&id, change.db()).await?;
    let reply = answer::<Disruption>(&mut change, _DISRUPTION_ONE, &id).await?;
    Ok(done(change, reply))
}

pub(crate) struct ExtensionChange {
    description: Option<String>,
    cause: Option<String>,
    requested: Option<i32>,
    critical: Option<bool>,
    status: Option<String>,
}

impl Input for ExtensionChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The decision is written only by granting and rejecting; a null is refused too.
        for name in ["granted_days", "decision_at", "decision_notes"] {
            if fields.get(name, |_| Some(()))?.sent().is_some() {
                return Err(MISSING);
            }
        }
        Ok(Self {
            description: sent(fields.get("description", words(20_000))?)?,
            cause: sent(fields.get("root_cause_category", choice(&CAUSES))?)?,
            requested: sent(fields.get("requested_days", span(0, 3650))?)?,
            critical: sent(fields.get("critical_path_impact", flag)?)?,
            status: fields.get("status", choice(&EXTENSION_STATUSES))?.optional(),
        })
    }
}

async fn update_eot_claim(
    ctx: Ctx,
    user: Principal,
    new: ExtensionChange,
    mut change: Change,
) -> Result<Written, Stop> {
    const SELECT: &str = "SELECT project_id, status::text FROM oe_variations_eot_claim WHERE id = $1 FOR UPDATE";
    let (id, status) = locked(&ctx, &user, &mut change, SELECT, "claim_id").await?;
    let current = status.unwrap_or_default();
    if current == "granted" {
        return Err(MISSING);
    }
    let status = moved(new.status.as_deref(), &current, claim_moves!("granted"))?;
    let mut update = Update::new("oe_variations_eot_claim");
    put(&mut update, "description", new.description);
    put(&mut update, "root_cause_category", new.cause);
    put(&mut update, "requested_days", new.requested);
    put(&mut update, "critical_path_impact", new.critical);
    put(&mut update, "status", status);
    update.run(&id, change.db()).await?;
    let reply = answer::<Extension>(&mut change, _EXTENSION_ONE, &id).await?;
    Ok(done(change, reply))
}

// ── Final account ────────────────────────────────────────────────────────────

/// `recompute_final_account`: the totals of an open account out of its project. A row in another
/// currency than the account is left out; one without a currency counts.
const RECOMPUTE: &str = "WITH account AS (SELECT id, project_id, original_contract_value, \
    btrim(currency, E' \\t\\r\\n') AS currency FROM oe_variations_final_account WHERE id = $1 AND status <> 'closed'), \
    totals AS (SELECT a.id, a.original_contract_value, \
    COALESCE((SELECT sum(v.final_cost_impact) FROM oe_variations_order v WHERE v.project_id = a.project_id \
    AND v.status <> 'voided' AND (a.currency = '' OR btrim(v.currency, E' \\t\\r\\n') IN ('', a.currency))), 0) AS v, \
    COALESCE((SELECT sum(s.total_amount) FROM oe_variations_daywork_sheet s WHERE s.project_id = a.project_id \
    AND s.status IN ('signed', 'billed') AND (a.currency = '' OR btrim(s.currency, E' \\t\\r\\n') IN ('', a.currency))), \
    0) AS d, \
    COALESCE((SELECT sum(COALESCE(c.decided_amount, c.cost_amount)) FROM oe_variations_disruption_claim c \
    WHERE c.project_id = a.project_id AND c.status = 'agreed' \
    AND (a.currency = '' OR btrim(c.currency, E' \\t\\r\\n') IN ('', a.currency))), 0) AS c FROM account a) \
    UPDATE oe_variations_final_account f SET variations_total = t.v, daywork_total = t.d, claims_total = t.c, \
    final_value = t.original_contract_value + t.v + t.d + t.c, updated_at = clock_timestamp() \
    FROM totals t WHERE f.id = t.id";

/// Python adds up at most this many agreed claims.
async fn recompute(change: &mut Change, account: &str) -> Result<(), Stop> {
    let claims: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_variations_disruption_claim c JOIN oe_variations_final_account a \
         ON a.project_id = c.project_id WHERE a.id = $1 AND c.status = 'agreed'",
    )
    .bind(account)
    .fetch_one(change.db())
    .await?;
    if claims > 1000 {
        return Err(Stop::Forward("more agreed claims than Python adds up"));
    }
    sqlx::query(RECOMPUTE).bind(account).execute(change.db()).await?;
    Ok(())
}

pub(crate) struct NewAccount {
    project_id: String,
    value: Num,
    currency: String,
    held: Num,
    released: Num,
    status: String,
}

impl Input for NewAccount {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project_id: fields.get("project_id", id)?.required()?,
            value: fields.get("original_contract_value", money)?.or(Num::ZERO)?,
            currency: fields.get("currency", words(10))?.or(String::new())?,
            held: fields.get("retention_held", money)?.or(Num::ZERO)?,
            released: fields.get("retention_released", money)?.or(Num::ZERO)?,
            status: fields.get("status", choice(&ACCOUNT_STATUSES))?.or("draft".into())?,
        })
    }
}

async fn create_final_account(_: Ctx, _: Principal, new: NewAccount, mut change: Change) -> Result<Written, Stop> {
    if new.status == "closed" {
        return Err(Stop::Forward("an account opened as closed"));
    }
    let account = new_id();
    let added = sqlx::query(
        "INSERT INTO oe_variations_final_account (id, project_id, original_contract_value, variations_total, \
         daywork_total, claims_total, retention_held, retention_released, final_value, currency, status, \
         created_at, updated_at) SELECT $1, $2, $3::text::numeric, 0, 0, 0, $4::text::numeric, $5::text::numeric, \
         0, $6, $7, t, t FROM clock_timestamp() t WHERE NOT EXISTS \
         (SELECT 1 FROM oe_variations_final_account WHERE project_id = $2) ON CONFLICT DO NOTHING",
    )
    .bind(&account)
    .bind(&new.project_id)
    .bind(new.value.to_string())
    .bind(new.held.to_string())
    .bind(new.released.to_string())
    .bind(&new.currency)
    .bind(&new.status)
    .execute(change.db())
    .await?
    .rows_affected();
    if added == 0 {
        return Err(MISSING);
    }
    recompute(&mut change, &account).await?;
    let reply = answer::<FinalAccount>(&mut change, ACCOUNT, &account).await?.created();
    Ok(done(change, reply))
}

pub(crate) struct AccountChange {
    value: Option<Num>,
    variations: Option<Num>,
    daywork: Option<Num>,
    claims: Option<Num>,
    held: Option<Num>,
    released: Option<Num>,
    currency: Option<String>,
    status: Option<String>,
    agreed: Option<Option<String>>,
}

impl Input for AccountChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            value: sent(fields.get("original_contract_value", money)?)?,
            variations: sent(fields.get("variations_total", money)?)?,
            daywork: sent(fields.get("daywork_total", money)?)?,
            claims: sent(fields.get("claims_total", money)?)?,
            held: sent(fields.get("retention_held", money)?)?,
            released: sent(fields.get("retention_released", money)?)?,
            currency: sent(fields.get("currency", words(10))?)?,
            status: sent(fields.get("status", choice(&ACCOUNT_STATUSES))?)?,
            agreed: fields.get("agreed_at", words(40))?.sent(),
        })
    }
}

async fn update_final_account(
    ctx: Ctx,
    user: Principal,
    new: AccountChange,
    mut change: Change,
) -> Result<Written, Stop> {
    const SELECT: &str = "SELECT project_id, status::text FROM oe_variations_final_account WHERE id = $1 FOR UPDATE";
    let (id, status) = locked(&ctx, &user, &mut change, SELECT, "fa_id").await?;
    let current = status.unwrap_or_default();
    if current == "closed" {
        return Err(MISSING);
    }
    if let Some(wanted) = new.status.as_deref().filter(|wanted| *wanted != current) {
        let allowed = match current.as_str() {
            "draft" => ["agreed", "disputed"].contains(&wanted),
            "agreed" => wanted == "disputed",
            "disputed" => ["draft", "agreed"].contains(&wanted),
            _ => false,
        };
        if !allowed {
            return Err(MISSING);
        }
    }
    let mut update = Update::new("oe_variations_final_account");
    put_number(&mut update, "original_contract_value", new.value);
    put_number(&mut update, "variations_total", new.variations);
    put_number(&mut update, "daywork_total", new.daywork);
    put_number(&mut update, "claims_total", new.claims);
    put_number(&mut update, "retention_held", new.held);
    put_number(&mut update, "retention_released", new.released);
    put(&mut update, "currency", new.currency);
    put(&mut update, "status", new.status);
    put(&mut update, "agreed_at", new.agreed);
    if update.changes() {
        update.run(&id, change.db()).await?;
        recompute(&mut change, &id).await?;
    }
    let reply = answer::<FinalAccount>(&mut change, ACCOUNT, &id).await?;
    Ok(done(change, reply))
}
