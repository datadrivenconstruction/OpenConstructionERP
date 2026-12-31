//! Payment runs as they are read: the list, and one run that can no longer change. A draft or
//! approved run is checked against the release rules each time, which Python does.

use std::collections::HashMap;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::{MISSING, reads::contact_names};

const STATUSES: [&str; 4] = ["draft", "approved", "executed", "cancelled"];

pub(crate) fn routes(module: Module) -> Module {
    let read = Access::NoProject {
        permission: Some("finance.read"),
        reason: "the handler keeps to the runs whose every project the caller can open",
    };
    module.get("list_payment_runs", "/api/v1/finance/payment-runs/", read, State::On, runs).get(
        "get_payment_run",
        "/api/v1/finance/payment-runs/{run_id}",
        read,
        State::On,
        run,
    )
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
async fn complete(ctx: &Ctx, runs: &mut [Run]) -> Result<(), Stop> {
    let ids: Vec<&str> = runs.iter().map(|run| run.id.0.as_str()).collect();
    let items: Vec<Item> = sqlx::query_as(ITEMS).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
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
    complete(&ctx, &mut items).await?;
    let total = items.len();
    Reply::json(&json!({ "items": items, "total": total }))
}

async fn run(ctx: Ctx, user: Principal) -> Outcome {
    let found: Run = sqlx::query_as(ONE)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(ctx.id("run_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?
        .ok_or(MISSING)?;
    if matches!(found.status.as_str(), "draft" | "approved") {
        return Err(Stop::Forward("an open run is checked by the release rules"));
    }
    let mut runs = [found];
    complete(&ctx, &mut runs).await?;
    let [found] = runs;
    Reply::json(&found)
}
