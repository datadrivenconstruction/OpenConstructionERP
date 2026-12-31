//! Framework agreements: the agreements of one project, their orders, adjustments and breakdown,
//! the extras raised on an order, the price list and the rate periods.
//! The detail of an agreement or order is answered with its findings, and both are edited here.
//! Quoting, creating and issuing run the pricing engine and stay in Python, as does the list across
//! every project of the caller.
//! The changes of the price list are in `write`.

mod write;

use http::{Method, StatusCode};
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Refusal, Reply, Rule, State, Stop, ask, num::Num, projects, text,
};
use serde_json::{Value, json};
use sqlx::Row;

mod create;
mod detail;
mod orders;
mod prices;
mod rules;

const PREFIX: &str = "framework_item:";

/// Id, code, title, status, amount and currency of one extra.
type Extra = (String, String, String, String, Option<String>, String);
/// Key, label, number of orders, value and quantity of one breakdown row.
type Group = (String, String, i64, Option<String>, Option<String>);
/// Id, code, description and greatest quantity of a rate item.
type Priced = (String, String, String, Option<String>);

#[must_use]
pub fn module() -> Module {
    let permission = Some("framework.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_row = Access::NoProject { permission, reason: "the project is read from the agreement or order" };
    let row =
        |permission| Access::NoProject { permission: Some(permission), reason: "the project is read from the row" };
    let issuing = row("framework.issue_order");
    let editing = row("framework.edit_rates");
    let accepting = row("framework.accept_order");
    let creating = Access::NoProject {
        permission: Some("framework.create"),
        reason: "the project is in the body and checked in the handler",
    };
    const ONE: &str = "/api/v1/framework-agreements/{agreement_id}";
    const STATUS: &str = "/api/v1/framework-agreements/{agreement_id}/status";
    const ORDER: &str = "/api/v1/framework-agreements/orders/{order_id}";
    const ORDER_STATUS: &str = "/api/v1/framework-agreements/orders/{order_id}/status";
    const MEASUREMENTS: &str = "/api/v1/framework-agreements/orders/{order_id}/measurements";
    let module = Module::new("framework_agreements")
        .get("list", "/api/v1/framework-agreements/", of_project, State::On, list)
        .reading(|ctx| ask::id(ctx, "project_id").map(drop))
        .get("extras", "/api/v1/framework-agreements/orders/{order_id}/extras", by_row, State::On, extras)
        .get("adjustments", "/api/v1/framework-agreements/{agreement_id}/adjustments", by_row, State::On, adjustments)
        .get("orders", "/api/v1/framework-agreements/{agreement_id}/orders", by_row, State::On, orders)
        .get("list_items", "/api/v1/framework-agreements/{agreement_id}/items", by_row, State::On, prices::items)
        .get("list_periods", "/api/v1/framework-agreements/{agreement_id}/periods", by_row, State::On, prices::periods)
        .get("breakdown", "/api/v1/framework-agreements/{agreement_id}/breakdown", by_row, State::On, breakdown)
        .reading(|ctx| by(ctx).map(drop))
        .write_body(
            "create_agreement",
            Method::POST,
            "/api/v1/framework-agreements/",
            creating,
            State::On,
            create::agreement,
        )
        .get("get_order", ORDER, by_row, State::On, orders::get)
        .write_body("set_order_status", Method::POST, ORDER_STATUS, issuing, State::On, orders::set_status)
        .write_body("record_measurements", Method::POST, MEASUREMENTS, issuing, State::On, orders::measure)
        .get("get_agreement", ONE, by_row, State::On, detail::get)
        .write_body("update_agreement", Method::PATCH, ONE, editing, State::On, detail::update)
        .write_body("set_agreement_status", Method::POST, STATUS, accepting, State::On, detail::set_status);
    write::routes(module)
}

fn by(ctx: &Ctx) -> Result<&str, Stop> {
    Ok(ask::one_of(ctx, "by", &["site", "item", "month"])?.unwrap_or("site"))
}

fn missing(what: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, what).into()
}

fn decimal(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a figure that is no number"))
}

/// `Decimal(value or 0)`, which writes every zero the same way.
fn figure(text: Option<&str>) -> Result<Num, Stop> {
    let read = text.map(decimal).transpose()?.unwrap_or(Num::ZERO);
    Ok(if read.is_zero() { Num::ZERO } else { read })
}

/// A figure stored in the terms of a contract. `None` for what is not set.
fn term(terms: &Value, key: &str) -> Result<Option<Num>, Stop> {
    match terms.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) if text.is_empty() => Ok(None),
        Some(Value::String(text)) => decimal(text).map(Some),
        Some(Value::Number(number)) if number.is_i64() => decimal(&number.to_string()).map(Some),
        Some(_) => Err(Stop::Forward("a figure in the terms that Python reads its own way")),
    }
}

/// `str(terms.get(key) or default)`.
fn word<'a>(terms: &'a Value, key: &str, default: &'a str) -> Result<&'a str, Stop> {
    match terms.get(key) {
        None | Some(Value::Null) => Ok(default),
        Some(Value::String(text)) if text.is_empty() => Ok(default),
        Some(Value::String(text)) => Ok(text),
        Some(_) => Err(Stop::Forward("a word in the terms that is no text")),
    }
}

fn parse(terms: Option<String>) -> Result<Value, Stop> {
    let Some(text) = terms else { return Ok(json!({})) };
    match serde_json::from_str(&text) {
        Ok(value @ Value::Object(_)) => Ok(value),
        Ok(Value::Null) => Ok(json!({})),
        _ => Err(Stop::Forward("terms that are no object")),
    }
}

struct Contract {
    id: String,
    project_id: String,
    code: String,
    title: String,
    status: String,
    currency: String,
    start_date: Option<String>,
    end_date: Option<String>,
    signed_at: Option<String>,
    total_value: String,
    parent: Option<String>,
    kind: String,
    terms: Value,
}

const CONTRACT: &str = "SELECT id, project_id, code, title, status, currency, start_date, end_date, signed_at, \
     total_value::text AS total_value, parent_contract_id, contract_type, terms::text AS terms \
     FROM oe_contracts_contract ";

fn contract(row: &sqlx::postgres::PgRow) -> Result<Contract, Stop> {
    Ok(Contract {
        id: row.try_get("id")?,
        project_id: row.try_get("project_id")?,
        code: row.try_get("code")?,
        title: row.try_get("title")?,
        status: row.try_get("status")?,
        currency: row.try_get("currency")?,
        start_date: row.try_get("start_date")?,
        end_date: row.try_get("end_date")?,
        signed_at: row.try_get("signed_at")?,
        total_value: row.try_get("total_value")?,
        parent: row.try_get("parent_contract_id")?,
        kind: row.try_get("contract_type")?,
        terms: parse(row.try_get("terms")?)?,
    })
}

async fn find(ctx: &Ctx, id: &str) -> Result<Option<Contract>, Stop> {
    let row =
        sqlx::query(sqlx::AssertSqlSafe(format!("{CONTRACT}WHERE id = $1"))).bind(id).fetch_optional(&ctx.pool).await?;
    row.as_ref().map(contract).transpose()
}

/// The agreement of the path, once the caller may open its project.
async fn agreement(ctx: &Ctx, user: &Principal) -> Result<Contract, Stop> {
    let found = find(ctx, ctx.id("agreement_id")?).await?.filter(|row| row.kind == "framework");
    let Some(found) = found else { return Err(missing("Framework agreement not found")) };
    projects::check(&ctx.pool, &found.project_id, user, Rule::Shared).await?;
    Ok(found)
}

#[derive(sqlx::FromRow)]
struct Roll {
    contract_id: String,
    lines: i64,
    extras: Option<String>,
    ordered: Option<String>,
    measured: Option<String>,
    over: bool,
}

const ROLLS: &str = "SELECT contract_id, count(id) AS lines, \
     sum(CASE WHEN origin = 'variation' THEN total_value ELSE 0 END)::text AS extras, \
     sum(CASE WHEN origin = 'variation' THEN 0 ELSE total_value END)::text AS ordered, \
     sum(CASE WHEN origin = 'variation' THEN 0 ELSE coalesce(nullif(metadata ->> 'measured_qty', '')::numeric(18, 4), 0) \
         * unit_rate END)::text AS measured, \
     bool_or(origin != 'variation' AND coalesce(nullif(metadata ->> 'measured_qty', '')::numeric(18, 4), 0) > quantity) \
         AS over \
     FROM oe_contracts_contract_line WHERE contract_id = ANY($1) GROUP BY contract_id";

async fn orders(ctx: Ctx, user: Principal) -> Outcome {
    let row = agreement(&ctx, &user).await?;
    let text = format!(
        "{CONTRACT}WHERE contract_type = 'call_off' AND parent_contract_id = $1 \
         ORDER BY start_date DESC NULLS LAST, code DESC"
    );
    let found = sqlx::query(sqlx::AssertSqlSafe(text)).bind(&row.id).fetch_all(&ctx.pool).await?;
    let found = found.iter().map(contract).collect::<Result<Vec<_>, _>>()?;
    let ids: Vec<&str> = found.iter().map(|order| order.id.as_str()).collect();
    let rolls: Vec<Roll> = sqlx::query_as(ROLLS).bind(&ids).fetch_all(&ctx.pool).await?;
    let claims: Vec<(String, Option<String>, i64)> = sqlx::query_as(
        "SELECT contract_id, sum(gross_amount)::text, count(id) FROM oe_contracts_progress_claim \
         WHERE contract_id = ANY($1) AND status != 'rejected' GROUP BY contract_id",
    )
    .bind(&ids)
    .fetch_all(&ctx.pool)
    .await?;
    let items = found
        .iter()
        .map(|order| {
            let roll = rolls.iter().find(|roll| roll.contract_id == order.id);
            let claim = claims.iter().find(|(id, ..)| *id == order.id);
            summary_of(order, roll, claim)
        })
        .collect::<Result<Vec<_>, _>>()?;
    Reply::json(&json!({"items": items, "total": found.len()}))
}

fn summary_of(
    order: &Contract,
    roll: Option<&Roll>,
    claim: Option<&(String, Option<String>, i64)>,
) -> Result<Value, Stop> {
    let terms = &order.terms;
    let extras = figure(roll.and_then(|roll| roll.extras.as_deref()))?;
    let ordered = figure(roll.and_then(|roll| roll.ordered.as_deref()))?;
    let measured = figure(roll.and_then(|roll| roll.measured.as_deref()))?;
    let measured_pct = if ordered.is_positive() && !measured.is_zero() {
        Some(measured.over(ordered)?.times(Num::new(100, 0))?.round_even(1)?.to_string())
    } else {
        None
    };
    let claimed = figure(claim.and_then(|(_, total, _)| total.as_deref()))?;
    let mut state = word(terms, "order_status", "draft")?;
    if matches!(state, "issued" | "in_progress") {
        if claim.is_some_and(|(.., count)| *count != 0) {
            state = "claimed";
        } else if !measured.is_zero() {
            state = "measured";
        }
    }
    let ordered_at = match terms.get("ordered_at") {
        None | Some(Value::Null) => order.start_date.as_deref(),
        Some(Value::String(text)) if text.is_empty() => order.start_date.as_deref(),
        Some(Value::String(text)) => Some(text.as_str()),
        Some(_) => return Err(Stop::Forward("an order date that is no text")),
    };
    let tags = match terms.get("tags") {
        None | Some(Value::Null) => Vec::new(),
        Some(Value::Array(tags)) if tags.iter().all(Value::is_string) => tags.clone(),
        Some(_) => return Err(Stop::Forward("tags that are no list of texts")),
    };
    Ok(json!({
        "id": order.id,
        "code": order.code,
        "order_no": word(terms, "order_no", &order.code)?,
        "site_label": word(terms, "site_label", "")?,
        "project_id": order.project_id,
        "ordered_at": ordered_at,
        "tags": tags,
        "order_status": state,
        "line_count": roll.map_or(0, |roll| roll.lines),
        "net": figure(Some(&order.total_value))?.to_string(),
        "extras": extras.to_string(),
        "measured_pct": measured_pct,
        "claimed": claimed.to_string(),
        "has_extras": !extras.is_zero(),
        "measured_over_ordered": roll.is_some_and(|roll| roll.over),
    }))
}

fn page(items: Vec<Value>) -> Outcome {
    let total = items.len();
    Reply::json(&json!({"items": items, "total": total, "offset": 0, "limit": total}))
}

async fn adjustments(ctx: Ctx, user: Principal) -> Outcome {
    let row = agreement(&ctx, &user).await?;
    let found: Vec<String> = sqlx::query_scalar(
        "SELECT json_build_object('id', id, 'code', code, 'label', label, 'kind', kind, 'value', value::text, \
         'scope', scope, 'scope_items', scope_items, 'scope_group', scope_group, 'condition', condition)::text \
         FROM oe_framework_adjustment WHERE agreement_id = $1 ORDER BY code",
    )
    .bind(&row.id)
    .fetch_all(&ctx.pool)
    .await?;
    let items = found.iter().map(|text| serde_json::from_str(text)).collect::<Result<Vec<Value>, _>>();
    page(items.map_err(|_| Stop::Forward("an adjustment Rust cannot write"))?)
}

async fn extras(ctx: Ctx, user: Principal) -> Outcome {
    let order = find(&ctx, ctx.id("order_id")?).await?.filter(|row| row.kind == "call_off");
    let Some((order, parent)) = order.and_then(|order| order.parent.clone().map(|parent| (order, parent))) else {
        return Err(missing("Order not found"));
    };
    let Some(row) = find(&ctx, &parent).await?.filter(|row| row.kind == "framework") else {
        return Err(missing("Framework agreement not found"));
    };
    projects::check(&ctx.pool, &row.project_id, &user, Rule::Shared).await?;
    let found: Vec<Extra> = sqlx::query_as(
        "SELECT id, code, title, status, coalesce(agreed_cost_impact, estimated_cost_impact)::text, currency \
         FROM oe_variations_request WHERE project_id = $1 AND metadata ->> 'contract_id' = $2",
    )
    .bind(&order.project_id)
    .bind(&order.id)
    .fetch_all(&ctx.pool)
    .await?;
    let items = found
        .into_iter()
        .map(|(id, code, title, status, amount, currency)| {
            let amount = figure(amount.as_deref())?.to_string();
            Ok(json!({"id": id, "code": code, "title": title, "status": status, "amount": amount, "currency": currency}))
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    page(items)
}

fn cents(value: Num) -> Result<String, Stop> {
    Ok(value.round(2)?.to_string())
}

async fn breakdown(ctx: Ctx, user: Principal) -> Outcome {
    let by = by(&ctx)?;
    let row = agreement(&ctx, &user).await?;
    let committed = "c.contract_type = 'call_off' AND c.parent_contract_id = $1 \
                     AND c.status IN ('active', 'suspended', 'completed')";
    let sql = match by {
        "item" => format!(
            "SELECT coalesce(split_part(l.source_key, '@', 1), ''), coalesce(max(l.code), ''), \
             count(DISTINCT c.id), sum(l.total_value)::text, sum(l.quantity)::text \
             FROM oe_contracts_contract_line l JOIN oe_contracts_contract c ON c.id = l.contract_id \
             WHERE {committed} AND l.origin = 'framework_item' \
             GROUP BY split_part(l.source_key, '@', 1) ORDER BY sum(l.total_value) DESC"
        ),
        other => {
            let key = if other == "site" {
                "coalesce(c.terms ->> 'site_label', '')"
            } else {
                "coalesce(substr(c.start_date, 1, 7), '')"
            };
            let order = if other == "site" { "sum(c.total_value) DESC" } else { "1" };
            format!(
                "SELECT {key}, {key}, count(c.id), sum(c.total_value)::text, NULL::text \
                 FROM oe_contracts_contract c WHERE {committed} GROUP BY 1, 2 ORDER BY {order}"
            )
        }
    };
    let found: Vec<Group> = sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(&row.id).fetch_all(&ctx.pool).await?;
    let priced: Vec<Priced> = if by == "item" {
        sqlx::query_as(
            "SELECT id, code, description, max_qty::text FROM oe_framework_rate_item WHERE agreement_id = $1",
        )
        .bind(&row.id)
        .fetch_all(&ctx.pool)
        .await?
    } else {
        Vec::new()
    };
    let rows = found
        .into_iter()
        .map(|(key, label, count, total, quantity)| {
            let item = key.strip_prefix(PREFIX).and_then(|id| priced.iter().find(|item| item.0 == id));
            let label = item
                .map_or(label, |(_, code, description, _)| text::py_strip(&format!("{code} {description}")).to_owned());
            let quantity = if by == "item" { Some(figure(quantity.as_deref())?.to_string()) } else { None };
            Ok(json!({
                "key": key,
                "label": label,
                "orders": count,
                "committed": cents(figure(total.as_deref())?)?,
                "certified": "0",
                "quantity": quantity,
                "max_qty": item.and_then(|item| item.3.as_deref()),
            }))
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&json!({"by": by, "rows": rows}))
}

#[derive(Default)]
struct Use {
    committed: Option<String>,
    certified: Option<String>,
    invoiced: Option<String>,
    orders: i64,
    this_month: i64,
}

/// What the orders of one agreement add up to on the day `today`.
async fn consumed(ctx: &Ctx, row: &Contract, today: &str) -> Result<Use, Stop> {
    let (committed, orders, this_month, foreign): (Option<String>, i64, i64, bool) = sqlx::query_as(
        "SELECT sum(CASE WHEN status IN ('active', 'suspended', 'completed') THEN total_value ELSE 0 END)::text, \
         count(id), count(id) FILTER (WHERE status IN ('active', 'suspended', 'completed') \
         AND substr(start_date, 1, 7) = $2), coalesce(bool_or(currency != $3), false) \
         FROM oe_contracts_contract WHERE contract_type = 'call_off' AND parent_contract_id = $1",
    )
    .bind(&row.id)
    .bind(&today[..7])
    .bind(&row.currency)
    .fetch_one(&ctx.pool)
    .await?;
    if foreign {
        return Err(Stop::Forward("orders in another currency than the agreement"));
    }
    let certified = sqlx::query_scalar(
        "SELECT sum(p.gross_amount)::text FROM oe_contracts_contract c \
         JOIN oe_contracts_progress_claim p ON p.contract_id = c.id \
         WHERE c.contract_type = 'call_off' AND c.parent_contract_id = $1 \
         AND p.status IN ('approved', 'certified', 'paid')",
    )
    .bind(&row.id)
    .fetch_one(&ctx.pool)
    .await?;
    let invoiced = sqlx::query_scalar(
        "SELECT sum(i.amount_total)::text FROM oe_contracts_contract c \
         JOIN oe_contracts_progress_claim p ON p.contract_id = c.id \
         JOIN oe_finance_invoice i ON i.source_claim_id = p.id \
         WHERE c.contract_type = 'call_off' AND c.parent_contract_id = $1 \
         AND i.status NOT IN ('cancelled', 'void', 'draft')",
    )
    .bind(&row.id)
    .fetch_one(&ctx.pool)
    .await?;
    Ok(Use { committed, certified, invoiced, orders, this_month })
}

/// The first ten characters of a date column as a day.
fn date(value: Option<&str>) -> Result<Option<&str>, Stop> {
    match value.filter(|value| !value.is_empty()) {
        None => Ok(None),
        Some(value) => value
            .get(..10)
            .filter(|day| text::day(day).is_some())
            .map(Some)
            .ok_or(Stop::Forward("a date Python reads its own way")),
    }
}

/// One agreement of the list, and the share of its cap it is sorted by.
async fn summary(ctx: &Ctx, row: &Contract, today: &str) -> Result<(Num, Value), Stop> {
    let used = consumed(ctx, row, today).await?;
    let terms = &row.terms;
    let basis = word(terms, "cap_basis", "committed")?;
    let tested = figure(match basis {
        "committed" => used.committed.as_deref(),
        "certified" => used.certified.as_deref(),
        "invoiced" => used.invoiced.as_deref(),
        _ => return Err(Stop::Forward("a cap basis that is none of the three")),
    })?;
    let cap = term(terms, "cap_value")?;
    let (mut share, mut headroom) = (None, None);
    if let Some(cap) = cap.filter(|cap| cap.is_positive()) {
        share = Some(tested.over(cap)?.times(Num::new(100, 0))?.round_even(2)?);
        headroom = Some(cents(cap.minus(tested)?)?);
    }
    let start = date(row.start_date.as_deref())?;
    let end = date(row.end_date.as_deref())?;
    let elapsed = match (start, end) {
        (Some(start), Some(end)) if end > start => {
            let (days, span): (i32, i32) =
                sqlx::query_as("SELECT least(greatest($3::date, $1::date), $2::date) - $1::date, $2::date - $1::date")
                    .bind(start)
                    .bind(end)
                    .bind(today)
                    .fetch_one(&ctx.pool)
                    .await?;
            let scaled = Num::new(u128::from(days.unsigned_abs()) * 100, 0);
            Some(scaled.over(Num::new(u128::from(span.unsigned_abs()), 0))?.round_even(1)?.to_string())
        }
        _ => None,
    };
    let full = match cap.filter(|cap| !cap.is_zero()) {
        Some(cap) => tested.compare(cap)?.is_ge(),
        None => false,
    };
    let status = match row.status.as_str() {
        "completed" | "terminated" => "closed",
        "draft" if row.signed_at.as_deref().is_some_and(|at| !at.is_empty()) => "signed",
        "draft" => "draft",
        _ if full => "exhausted",
        _ if end.is_some_and(|end| end < today) => "expired",
        _ => "active",
    };
    let threshold = term(terms, "threshold_pct")?.filter(|value| !value.is_zero()).unwrap_or(Num::new(80, 0));
    let body = json!({
        "id": row.id,
        "project_id": row.project_id,
        "code": row.code,
        "title": row.title,
        "client_name": word(terms, "client_name", "")?,
        "status": status,
        "currency": row.currency,
        "start_date": row.start_date,
        "end_date": row.end_date,
        "consumption": {
            "cap": cap.map(|cap| cap.to_string()),
            "min_value": term(terms, "min_value")?.map(|value| value.to_string()),
            "committed": cents(figure(used.committed.as_deref())?)?,
            "certified": cents(figure(used.certified.as_deref())?)?,
            "invoiced": cents(figure(used.invoiced.as_deref())?)?,
            "tested": cents(tested)?,
            "headroom": headroom,
            "pct": share.map(|share| share.to_string()),
            "threshold_pct": threshold.to_string(),
            "cap_basis": basis,
            "term_elapsed_pct": elapsed,
            "orders": used.orders,
        },
        "orders_this_month": used.this_month,
    });
    Ok((share.unwrap_or(Num::ZERO), body))
}

/// The list across every project of the caller has no project in the query, so Python answers it.
async fn list(ctx: Ctx, _user: Principal) -> Outcome {
    let project = ctx.project()?;
    let text = format!(
        "{CONTRACT}WHERE contract_type = 'framework' AND (project_id = $1 OR \
         project_id = (SELECT parent_project_id FROM oe_projects_project WHERE id = $1)) ORDER BY created_at DESC"
    );
    let found = sqlx::query(sqlx::AssertSqlSafe(text)).bind(project).fetch_all(&ctx.pool).await?;
    let today: String =
        sqlx::query_scalar("SELECT ((now() AT TIME ZONE 'utc')::date)::text").fetch_one(&ctx.pool).await?;
    let mut rows = Vec::new();
    for row in &found {
        rows.push(summary(&ctx, &contract(row)?, &today).await?);
    }
    // The fullest cap first; `compare` cannot fail for figures already read.
    rows.sort_by(|a, b| b.0.compare(a.0).unwrap_or(std::cmp::Ordering::Equal));
    let items: Vec<Value> = rows.into_iter().map(|(_, body)| body).collect();
    let total = items.len();
    Reply::json(&json!({"items": items, "total": total}))
}
