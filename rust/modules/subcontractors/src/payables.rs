//! The approval of finance and the payable it raises: `approve_payment_application_finance` and
//! `finance_bridge`. A certificate, a lapsed insurance or a document policy is left to Python.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, State, Stop,
    Update, Written,
    body::{id, list},
    finance::{budget_sync, id_of, in_turn, numbering::next_number},
    new_id,
    num::Num,
    stored::{Record, Stored},
};
use serde_json::{Map, Value, json};

use crate::{
    claims::{APPLICATION, NO_AGREEMENT, application, conflict, held, quoted, read, wanted},
    write::money,
};

pub(crate) fn routes(module: Module) -> Module {
    module.write_body(
        "approve_payment_finance",
        Method::POST,
        "/api/v1/subcontractors/payment-applications/{payment_id}/approve-finance",
        Access::NoProject {
            permission: Some("subcontractors.approve_payment_finance"),
            reason: "the handler checks the project of the agreement",
        },
        State::On,
        approve,
    )
}

/// The amounts a person named, line by line.
pub struct Approval(Vec<(String, Num)>);

impl Input for Approval {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let line = |value: &Value| {
            let fields = Fields::of(value)?;
            let line = fields.get("line_id", id).ok()?.required().ok()?;
            let amount = fields.get("approved_amount", money).ok()?.required().ok()?;
            Some((line, amount))
        };
        Ok(Self(fields.get("lines", list(0, usize::MAX, line))?.or(Vec::new())?))
    }
}

/// `Decimal(str(value or 0))`: a stored zero loses its places.
fn amount(stored: &str) -> Result<Num, Stop> {
    let number = read(stored)?;
    Ok(if number.is_zero() { Num::ZERO } else { number })
}

fn unprocessable(detail: Value) -> Stop {
    Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into()
}

/// What finance writes on an invoice that stands for a pay application.
pub(crate) const SOURCE: &str = "subcontract_payment_application";

#[derive(sqlx::FromRow)]
pub(crate) struct Terms {
    subcontractor_id: String,
    project_id: String,
    title: String,
    currency: String,
    retention: String,
    waiver: bool,
    certificate: bool,
}

impl Terms {
    pub(crate) async fn of(change: &mut Change, agreement: &str) -> Result<Option<Self>, Stop> {
        Ok(sqlx::query_as(
            "SELECT a.subcontractor_id::text AS subcontractor_id, a.project_id::text AS project_id, a.title, \
                    COALESCE(a.currency, '') AS currency, COALESCE(a.retention_percent, 0)::text AS retention, \
                    a.requires_lien_waiver AS waiver, \
                    (upper(btrim(COALESCE(pr.country_code, ''))) = 'TR' \
                     OR COALESCE(a.metadata::jsonb ? 'hakedis', false) \
                     OR COALESCE(c.terms::jsonb ? 'hakedis', false)) AS certificate \
               FROM oe_subcontractors_agreement a \
               LEFT JOIN oe_projects_project pr ON pr.id = a.project_id \
               LEFT JOIN oe_contracts_contract c ON c.id = a.contract_id \
              WHERE a.id = $1",
        )
        .bind(agreement)
        .fetch_optional(change.db())
        .await?)
    }
}

/// Refuses without the lien waiver the agreement asks for. A lapsed certificate is left to Python.
pub(crate) async fn covered(change: &mut Change, payment: &str, terms: &Terms) -> Result<(), Stop> {
    let lapsed: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_subcontractors_certificate WHERE subcontractor_id = $1 AND is_mandatory \
          AND (revoked OR valid_until <= CURRENT_DATE))",
    )
    .bind(&terms.subcontractor_id)
    .fetch_one(change.db())
    .await?;
    if lapsed {
        return Err(Stop::Forward("a mandatory certificate that may have lapsed"));
    }
    if terms.waiver {
        let (waivers, short): (i64, bool) = sqlx::query_as(
            "SELECT count(w.id), COALESCE(max(w.amount), 0) < p.net_amount \
               FROM oe_subcontractors_payment_application p \
               LEFT JOIN oe_subcontractors_lien_waiver w ON w.payment_application_id = p.id \
                    AND (w.waiver_type LIKE 'conditional%' OR w.waiver_type LIKE 'unconditional%') \
              WHERE p.id = $1 GROUP BY p.net_amount",
        )
        .bind(payment)
        .fetch_one(change.db())
        .await?;
        if waivers == 0 || short {
            let reason = if waivers == 0 { "missing_waiver" } else { "waiver_amount_mismatch" };
            return Err(conflict(json!({
                "code": reason,
                "message": "This payment is blocked until a signed lien waiver covering the amount is on file.",
                "reasons": [reason],
            })));
        }
    }
    Ok(())
}

/// Refuses as the gates before the approval do, or leaves to Python what only it can judge.
async fn gates(change: &mut Change, payment: &str, terms: &Terms) -> Result<(), Stop> {
    covered(change, payment, terms).await?;
    let blocks: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_subcontractors_document_policy \
          WHERE scope = 'installation' AND enforcement = 'block')",
    )
    .fetch_one(change.db())
    .await?;
    if blocks {
        return Err(Stop::Forward("a policy that asks for documents before an approval"));
    }
    Ok(())
}

async fn approve(ctx: Ctx, user: Principal, Approval(named): Approval, mut change: Change) -> Result<Written, Stop> {
    // Python writes the lines before the application, so the rows are taken in that order.
    let lines: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT id::text, COALESCE(claimed_amount, 0)::text, COALESCE(approved_amount, 0)::text \
           FROM oe_subcontractors_payment_application_line WHERE payment_application_id = $1 \
          ORDER BY id FOR NO KEY UPDATE",
    )
    .bind(ctx.id("payment_id")?)
    .fetch_all(change.db())
    .await?;
    let row = wanted(&ctx, &user, &mut change).await?;
    let payment = row.id.0.clone();
    let terms = Terms::of(&mut change, &row.agreement_id.0).await?.ok_or(NO_AGREEMENT)?;
    gates(&mut change, &payment, &terms).await?;
    if row.status != "foreman_approved" {
        let text = format!("Invalid payment transition: {} -> finance_approved", row.status);
        return Err(Refusal::new(StatusCode::BAD_REQUEST, text).into());
    }
    if terms.certificate {
        return Err(Stop::Forward("a payment certificate goes with the approval"));
    }

    // `_approved_line_amounts`
    let mut chosen: Vec<(&str, Num)> = Vec::new();
    for (line, sum) in &named {
        let Some((_, claimed, _)) = lines.iter().find(|(id, ..)| id == line) else {
            return Err(unprocessable(json!({
                "code": "line_not_on_payment_application",
                "message": "That line is not on this payment application.",
                "line_id": line,
            })));
        };
        if chosen.iter().any(|(id, _)| id == line) {
            return Err(unprocessable(json!({
                "code": "line_named_twice",
                "message": "A line may be approved only once per approval.",
                "line_id": line,
            })));
        }
        let claimed = amount(claimed)?;
        if sum.compare(claimed)?.is_gt() {
            return Err(unprocessable(json!({
                "code": "approved_above_claimed",
                "message": "An approved amount cannot exceed what was claimed on the line.",
                "line_id": line,
                "claimed_amount": claimed.to_string(),
            })));
        }
        chosen.push((line, *sum));
    }
    let (mut before, mut after, mut moved) = (Map::new(), Map::new(), Vec::new());
    let (mut claimed_total, mut approved_total, mut refused) = (Num::ZERO, Num::ZERO, Num::ZERO);
    for (line, claimed, approved) in &lines {
        let (claimed, was) = (amount(claimed)?, amount(approved)?);
        let now = match chosen.iter().find(|(id, _)| id == line) {
            Some((_, sum)) => *sum,
            None if was.is_zero() => claimed,
            None => was,
        };
        claimed_total = claimed_total.plus(claimed)?;
        approved_total = approved_total.plus(now)?;
        if claimed.compare(now)?.is_gt() {
            refused = refused.plus(claimed.minus(now)?)?;
        }
        before.insert(line.clone(), json!({"claimed": claimed.to_string(), "approved": was.to_string()}));
        after.insert(line.clone(), json!({"claimed": claimed.to_string(), "approved": now.to_string()}));
        if now.compare(was)?.is_ne() {
            moved.push((line.as_str(), now));
        }
    }

    // `_approved_payable`
    let rest = amount(&row.gross_amount.to_string())?.minus(refused)?;
    let gross = if rest.is_negative() { Num::ZERO } else { rest };
    let (retention, net) = held(gross, amount(&terms.retention)?)?;

    if let Some(claim) = &row.progress_claim_id {
        let status: Option<String> = sqlx::query_scalar("SELECT status FROM oe_contracts_progress_claim WHERE id = $1")
            .bind(&claim.0)
            .fetch_optional(change.db())
            .await?;
        if let Some(status) = status.filter(|status| !matches!(status.as_str(), "draft" | "submitted")) {
            let accrual: bool = sqlx::query_scalar(
                "SELECT EXISTS (SELECT 1 FROM oe_subcontractors_retention_ledger \
                  WHERE payment_application_id = $1 AND released_amount = 0 \
                    AND accrued_amount <> $2::text::numeric)",
            )
            .bind(&payment)
            .bind(retention.to_string())
            .fetch_one(change.db())
            .await?;
            if !moved.is_empty() || accrual {
                let message = format!(
                    "The pay application is billed on a claim that is {}, so its amounts can no longer change. \
                     Approve it as billed, or correct the claim first.",
                    quoted(&status)?
                );
                return Err(conflict(
                    json!({"code": "claim_not_editable", "message": message, "claim_status": status}),
                ));
            }
        }
    }

    let mut metadata: Record = row.metadata.0.clone();
    if metadata.get("payable_invoice_id").is_some_and(|invoice| !invoice.is_null()) {
        return Err(Stop::Forward("a payable that was raised before"));
    }
    for (line, sum) in moved {
        sqlx::query(
            "UPDATE oe_subcontractors_payment_application_line SET approved_amount = $2::text::numeric, \
             updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(line)
        .bind(sum.to_string())
        .execute(change.db())
        .await?;
    }
    sqlx::query(
        "UPDATE oe_subcontractors_retention_ledger SET accrued_amount = $2::text::numeric, \
         updated_at = clock_timestamp() \
          WHERE payment_application_id = $1 AND released_amount = 0 AND accrued_amount <> $2::text::numeric",
    )
    .bind(&payment)
    .bind(retention.to_string())
    .execute(change.db())
    .await?;

    let invoice = raise(&mut change, &user, &row, &terms, gross, retention).await?;
    metadata.insert("payable_invoice_id".to_owned(), invoice.clone().into());
    let now = change.now().await?;
    let mut update = Update::new(APPLICATION);
    update.put("status", "finance_approved", "");
    update.put("finance_approved_at", now, "::text::timestamptz");
    update.put("finance_approved_by", user.id.clone(), "");
    update.put("approved_gross_amount", gross.to_string(), "::text::numeric");
    update.put("approved_retention_amount", retention.to_string(), "::text::numeric");
    update.put("approved_net_amount", net.to_string(), "::text::numeric");
    update.run(&payment, change.db()).await?;
    // Python names the payable in a change of its own.
    let mut update = Update::new(APPLICATION);
    update.put("metadata", Value::Object(metadata.clone()).to_string(), "::text::json");
    update.run(&payment, change.db()).await?;
    name_waivers(&mut change, &payment, &invoice).await?;
    budget_sync::sync(change.db(), &terms.project_id).await?;

    let mut answer = application(&mut change, &payment).await?;
    answer.metadata = Stored::sent(Value::Object(metadata))?;

    let mut facts = Map::new();
    for (name, sum) in [
        ("claimed_total", claimed_total),
        ("approved_total", approved_total),
        ("approved_gross_amount", gross),
        ("approved_retention_amount", retention),
        ("approved_net_amount", net),
    ] {
        facts.insert(name.to_owned(), sum.to_string().into());
    }
    let activity = Activity {
        entity_type: "subcontractor_payment_application",
        entity_id: payment,
        action: "status_changed",
        module: Some("subcontractors"),
        metadata: facts,
    };
    let history = History::Moved { row: activity, from: row.status.clone(), to: "finance_approved".to_owned() }
        .under("subcontract_agreement", row.agreement_id.0.clone())
        .between(
            Some(json!({"status": row.status, "lines": before})),
            Some(json!({"status": "finance_approved", "lines": after})),
        );
    let events = Events::Silent("Python publishes none for an approval");
    Ok(change.done(Reply::json(&answer)?, history, events))
}

/// The waivers of an application name the payable it is paid on.
pub(crate) async fn name_waivers(change: &mut Change, payment: &str, invoice: &str) -> Result<(), Stop> {
    sqlx::query(
        "UPDATE oe_subcontractors_lien_waiver SET invoice_id = $2, updated_at = clock_timestamp() \
          WHERE payment_application_id = $1",
    )
    .bind(payment)
    .bind(invoice)
    .execute(change.db())
    .await?;
    Ok(())
}

/// `raise_payable_for_pay_app`: the approved gross as a draft payable, its retention broken out.
pub(crate) async fn raise(
    change: &mut Change,
    user: &Principal,
    row: &crate::records::PaymentApplication,
    terms: &Terms,
    gross: Num,
    retention: Num,
) -> Result<String, Stop> {
    let contact: Option<String> =
        sqlx::query_scalar("SELECT NULLIF(contact_id::text, '') FROM oe_subcontractors_subcontractor WHERE id = $1")
            .bind(&terms.subcontractor_id)
            .fetch_optional(change.db())
            .await?
            .flatten();
    let date = match &row.period_end {
        Some(end) => end.clone(),
        None => {
            sqlx::query_scalar("SELECT (clock_timestamp() AT TIME ZONE 'UTC')::date::text")
                .fetch_one(change.db())
                .await?
        }
    };
    let currency = if row.currency.is_empty() { &terms.currency } else { &row.currency };
    let number = next_number(change.db(), &terms.project_id, "payable").await?;
    let invoice = new_id();
    let metadata = json!({
        "source": SOURCE,
        "payment_application_id": row.id.0,
        "application_number": row.application_number,
        "agreement_id": row.agreement_id.0,
        "subcontractor_id": terms.subcontractor_id,
    });
    sqlx::query(
        "INSERT INTO oe_finance_invoice (id, project_id, contact_id, invoice_direction, invoice_number, \
         invoice_date, currency_code, amount_subtotal, tax_amount, tax_components, retention_amount, amount_total, \
         status, notes, document_ids, created_by, metadata) \
         VALUES ($1, $2, $3, 'payable', $4, $5, $6, $7::numeric, 0, '[]'::json, $8::numeric, $7::numeric, 'draft', \
         $9, '[]'::json, $10, $11::text::json)",
    )
    .bind(&invoice)
    .bind(&terms.project_id)
    .bind(contact)
    .bind(number)
    .bind(date)
    .bind(currency.trim().to_uppercase())
    .bind(gross.to_string())
    .bind(retention.to_string())
    .bind(format!("{}, payment application {}", terms.title, row.application_number))
    .bind(&user.id)
    .bind(metadata.to_string())
    .execute(change.db())
    .await?;
    sqlx::query(
        "INSERT INTO oe_finance_invoice_item (id, invoice_id, description, quantity, unit, unit_rate, amount, \
         cost_category, sort_order) VALUES ($1, $2, $3, 1, 'psch', $4::numeric, $4::numeric, 'subcontractor', 0)",
    )
    .bind(new_id())
    .bind(&invoice)
    .bind(format!("{}, {}", terms.title, row.application_number))
    .bind(gross.to_string())
    .execute(change.db())
    .await?;
    Ok(invoice)
}

/// `open_payable_for_pay_app`: the payable that goes with a rejection, refused once money has moved.
pub(crate) async fn open(change: &mut Change, metadata: &Record) -> Result<Option<(String, String)>, Stop> {
    let invoice = match metadata.get("payable_invoice_id") {
        None | Some(Value::Null) => return Ok(None),
        Some(Value::String(invoice)) if invoice.is_empty() => return Ok(None),
        Some(invoice) => id_of(invoice.as_str())?.ok_or(Stop::Forward("a payable named in another way"))?,
    };
    in_turn(change.db(), "invoice", &invoice).await?;
    let found: Option<(String, String, bool)> = sqlx::query_as(
        "SELECT status, project_id::text, EXISTS (SELECT 1 FROM oe_finance_payment p WHERE p.invoice_id = i.id) \
           FROM oe_finance_invoice i WHERE id = $1",
    )
    .bind(&invoice)
    .fetch_optional(change.db())
    .await?;
    let Some((status, project, paid)) = found else { return Ok(None) };
    match status.as_str() {
        "cancelled" => Ok(None),
        "draft" | "pending" | "approved" | "sent" if !paid => Ok(Some((invoice, project))),
        "paid" | "credit_note_issued" => Err(moved_on()),
        _ if paid => Err(moved_on()),
        _ => Err(Stop::Forward("a payable Python refuses to cancel")),
    }
}

fn moved_on() -> Stop {
    conflict(json!({
        "code": "payable_paid",
        "message": "The payable raised for this payment application has been paid on, \
                    so it can no longer be rejected.",
    }))
}

/// `cancel_payable`
pub(crate) async fn cancel(change: &mut Change, (invoice, project): (String, String)) -> Result<(), Stop> {
    sqlx::query("UPDATE oe_finance_invoice SET status = 'cancelled', updated_at = clock_timestamp() WHERE id = $1")
        .bind(&invoice)
        .execute(change.db())
        .await?;
    budget_sync::sync(change.db(), &project).await
}
