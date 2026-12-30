//! The kind, contract and deductions of a supplier invoice before its release. Python keeps no
//! history of it and publishes nothing.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{id, one_of, text},
    new_id, projects,
    stored::failed,
};
use serde::Serialize;
use serde_json::{Value, json};

pub(crate) struct Changes {
    kind: Option<String>,
    /// `Some(None)` takes the contract off.
    contract: Option<Option<String>>,
    net: Option<String>,
    net_note: Option<Option<String>>,
    gross: Option<String>,
    gross_note: Option<Option<String>>,
}

/// An amount that is plainly within 18 digits and 2 decimals. Python judges any other spelling.
fn amount(value: &Value) -> Option<String> {
    let written = match value {
        Value::String(written) => written.clone(),
        Value::Number(number) => number.to_string(),
        _ => return None,
    };
    let (whole, part) = written.split_once('.').unwrap_or((&written, "0"));
    let digits = |text: &str, most| (1..=most).contains(&text.len()) && text.bytes().all(|b| b.is_ascii_digit());
    (digits(whole, 16) && digits(part, 2)).then_some(written)
}

impl Input for Changes {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "kind",
            "contract_id",
            "net_deduction",
            "net_deduction_note",
            "gross_deduction",
            "gross_deduction_note",
        ])?;
        let kinds = one_of(&["interim", "final", "daywork", "credit_note"]);
        Ok(Self {
            kind: fields.get("kind", kinds)?.optional(),
            contract: fields.get("contract_id", text(0, 64))?.sent(),
            net: fields.get("net_deduction", amount)?.optional(),
            net_note: fields.get("net_deduction_note", text(0, 500))?.sent(),
            gross: fields.get("gross_deduction", amount)?.optional(),
            gross_note: fields.get("gross_deduction_note", text(0, 500))?.sent(),
        })
    }
}

#[derive(sqlx::FromRow)]
struct Release {
    id: String,
    status: String,
    amounts: bool,
}

#[derive(sqlx::FromRow, Serialize)]
struct Shown {
    invoice_id: String,
    contract_id: Option<String>,
    kind: String,
    status: String,
    release_amount: Option<String>,
    payable_amount: Option<String>,
}

fn problem(status: StatusCode, problem: &str, message: &str) -> Stop {
    Refusal::new(status, json!({"problem": problem, "message": message})).into()
}

pub(crate) async fn update_invoice(
    ctx: Ctx,
    user: Principal,
    changes: Changes,
    mut change: Change,
) -> Result<Written, Stop> {
    const INVOICE: &str = "SELECT project_id, invoice_direction FROM oe_finance_invoice WHERE id = $1";
    const ADD: &str = "\
        INSERT INTO oe_payment_release_invoice (id, created_at, updated_at, invoice_id, project_id, kind, \
               net_deduction, gross_deduction, status, snapshot) \
        SELECT $1, t, t, $2, $3, 'interim', 0, 0, 'open', '{}'::json FROM clock_timestamp() t \
            ON CONFLICT (invoice_id) DO NOTHING";
    const HELD: &str = "\
        SELECT id, status, release_amount IS NOT NULL OR payable_amount IS NOT NULL AS amounts \
          FROM oe_payment_release_invoice WHERE invoice_id = $1 FOR UPDATE";
    // What stays as it was is no change to Python.
    const STORE: &str = "\
        UPDATE oe_payment_release_invoice r SET kind = n.kind, contract_id = n.contract_id, \
               net_deduction = n.net, net_deduction_note = n.net_note, gross_deduction = n.gross, \
               gross_deduction_note = n.gross_note, updated_at = clock_timestamp() \
          FROM (SELECT id, COALESCE($2, kind) AS kind, \
                       CASE WHEN $3 THEN $4 ELSE contract_id END AS contract_id, \
                       COALESCE($5::text::numeric, net_deduction) AS net, \
                       CASE WHEN $6 THEN $7 ELSE net_deduction_note END AS net_note, \
                       COALESCE($8::text::numeric, gross_deduction) AS gross, \
                       CASE WHEN $9 THEN $10 ELSE gross_deduction_note END AS gross_note \
                  FROM oe_payment_release_invoice WHERE id = $1) n \
         WHERE r.id = n.id AND ROW(r.kind, r.contract_id, r.net_deduction, r.net_deduction_note, \
               r.gross_deduction, r.gross_deduction_note) \
               IS DISTINCT FROM ROW(n.kind, n.contract_id, n.net, n.net_note, n.gross, n.gross_note)";
    const SHOWN: &str = "\
        SELECT invoice_id, contract_id, kind, status, NULL::text AS release_amount, \
               NULL::text AS payable_amount FROM oe_payment_release_invoice WHERE id = $1";

    let invoice = ctx.id("invoice_id")?;
    let found: Option<(String, Option<String>)> =
        sqlx::query_as(INVOICE).bind(invoice).fetch_optional(change.db()).await.map_err(failed)?;
    let Some((project, direction)) = found else {
        return Err(problem(StatusCode::NOT_FOUND, "invoice_not_found", "Invoice not found"));
    };
    if direction.as_deref() != Some("payable") {
        let message = "Only supplier invoices are released for payment";
        return Err(problem(StatusCode::CONFLICT, "not_a_supplier_invoice", message));
    }
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    sqlx::query(ADD).bind(new_id()).bind(invoice).bind(&project).execute(change.db()).await.map_err(failed)?;
    let row: Release = sqlx::query_as(HELD).bind(invoice).fetch_one(change.db()).await.map_err(failed)?;
    if row.status == "released" {
        let message = "The release is confirmed; reopen it before changing the invoice";
        return Err(problem(StatusCode::CONFLICT, "invoice_released", message));
    }
    if row.amounts {
        return Err(Stop::Forward("an open release that still holds amounts"));
    }
    let contract = match changes.contract.as_ref().map(|sent| sent.as_deref().filter(|raw| !raw.is_empty())) {
        Some(Some(raw)) => {
            // Python reads more spellings of an id than this one.
            let target = id(&Value::from(raw)).ok_or(Stop::Forward("a contract id of another spelling"))?;
            let found: Option<(String, Option<String>)> =
                sqlx::query_as("SELECT project_id, counterparty_type FROM oe_contracts_contract WHERE id = $1")
                    .bind(&target)
                    .fetch_optional(change.db())
                    .await
                    .map_err(failed)?;
            let Some((theirs, counterparty)) = found else {
                return Err(problem(StatusCode::NOT_FOUND, "contract_not_found", "Contract not found"));
            };
            if counterparty.as_deref() != Some("subcontractor") {
                let message =
                    "Payment release works on contracts with a subcontractor or supplier, not on client contracts";
                return Err(problem(StatusCode::CONFLICT, "not_a_supplier_contract", message));
            }
            if theirs != project {
                let message = "The contract belongs to another project";
                return Err(problem(StatusCode::CONFLICT, "contract_in_other_project", message));
            }
            Some(target)
        }
        _ => None,
    };
    sqlx::query(STORE)
        .bind(&row.id)
        .bind(&changes.kind)
        .bind(changes.contract.is_some())
        .bind(&contract)
        .bind(&changes.net)
        .bind(changes.net_note.is_some())
        .bind(changes.net_note.flatten())
        .bind(&changes.gross)
        .bind(changes.gross_note.is_some())
        .bind(changes.gross_note.flatten())
        .execute(change.db())
        .await
        .map_err(failed)?;
    let shown: Shown = sqlx::query_as(SHOWN).bind(&row.id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&shown)?;
    Ok(change.done(
        reply,
        History::Silent("Python keeps no history of this"),
        Events::Silent("Python publishes nothing"),
    ))
}
