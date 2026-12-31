//! One call-off order with its lines and findings, its state and its measured quantities.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Outcome, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{amount, decimal as places, one_of},
    num::{Num, Plain},
    projects, stored,
};
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{CONTRACT, Contract, ROLLS, Roll, contract, missing, rules, summary_of, term, word};

async fn row(db: &mut PgConnection, id: &str, lock: bool) -> Result<Option<Contract>, Stop> {
    let lock = if lock { " FOR UPDATE" } else { "" };
    let sql = sqlx::AssertSqlSafe(format!("{CONTRACT}WHERE id = $1{lock}"));
    let found = sqlx::query(sql).bind(id).fetch_optional(db).await?;
    found.as_ref().map(contract).transpose()
}

/// The order of the path and its agreement, once the caller may open the project of the agreement.
async fn open(ctx: &Ctx, user: &Principal, db: &mut PgConnection, lock: bool) -> Result<(Contract, Contract), Stop> {
    let order = row(db, ctx.id("order_id")?, lock).await?.filter(|order| order.kind == "call_off");
    let Some((order, parent)) = order.and_then(|order| order.parent.clone().map(|parent| (order, parent))) else {
        return Err(missing("Order not found"));
    };
    let Some(parent) = row(db, &parent, false).await?.filter(|row| row.kind == "framework") else {
        return Err(missing("Framework agreement not found"));
    };
    projects::check(&ctx.pool, &parent.project_id, user, Rule::Shared).await?;
    Ok((order, parent))
}

#[derive(FromRow)]
struct Line {
    id: String,
    code: String,
    description: String,
    unit: Option<String>,
    quantity: String,
    unit_rate: String,
    total_value: String,
    origin: String,
    metadata: Option<String>,
}

const LINES: &str = "SELECT id, code, description, unit, quantity::text AS quantity, unit_rate::text AS unit_rate, \
     total_value::text AS total_value, origin, metadata::text AS metadata \
     FROM oe_contracts_contract_line WHERE contract_id = $1 ORDER BY order_index";

async fn lines(db: &mut PgConnection, order: &str) -> Result<Vec<Line>, Stop> {
    Ok(sqlx::query_as(LINES).bind(order).fetch_all(db).await?)
}

impl Line {
    fn metadata(&self) -> Result<Map<String, Value>, Stop> {
        let odd = Stop::Forward("line metadata of another shape");
        match self.metadata.as_deref().map(serde_json::from_str).transpose() {
            Ok(None | Some(Value::Null)) => Ok(Map::new()),
            Ok(Some(Value::Object(fields))) if fields.values().all(stored::alike) => Ok(fields),
            _ => Err(odd),
        }
    }
}

async fn answer(ctx: &Ctx, db: &mut PgConnection, order: &Contract, parent: &Contract) -> Result<Value, Stop> {
    let ids = [order.id.as_str()];
    let rolls: Vec<Roll> = sqlx::query_as(ROLLS).bind(&ids[..]).fetch_all(&mut *db).await?;
    let claim: Option<(String, Option<String>, i64)> = sqlx::query_as(
        "SELECT contract_id, sum(gross_amount)::text, count(id) FROM oe_contracts_progress_claim \
         WHERE contract_id = $1 AND status != 'rejected' GROUP BY contract_id",
    )
    .bind(&order.id)
    .fetch_optional(&mut *db)
    .await?;
    let mut out = summary_of(order, rolls.first(), claim.as_ref())?;
    let mut shown = Vec::new();
    let mut priced = Vec::new();
    for line in lines(db, &order.id).await? {
        let mut metadata = line.metadata()?;
        let measured = term(&json!(metadata), "measured_qty")?;
        let rate_build = match metadata.remove("rate_build") {
            None | Some(Value::Null) => Map::new(),
            Some(Value::Object(fields)) => fields,
            Some(_) => return Err(Stop::Forward("a rate build of another shape")),
        };
        if line.origin == "framework_item" {
            let quantity = Num::read(&line.quantity)?.ok_or(Stop::Forward("a quantity that is no number"))?;
            priced.push(rules::OrderLine { code: line.code.clone(), quantity, measured });
        }
        shown.push(json!({
            "id": line.id,
            "code": line.code,
            "description": line.description,
            "unit": line.unit,
            "quantity": line.quantity,
            "unit_rate": line.unit_rate,
            "total_value": line.total_value,
            "origin": line.origin,
            "measured_qty": measured.map(Plain),
            "rate_build": rate_build,
        }));
    }
    let subject = rules::Subject {
        agreement: parent.code.clone(),
        currency: parent.currency.clone(),
        order_currency: order.currency.clone(),
        lines: priced,
        ..rules::Subject::default()
    };
    if !stored::alike(&order.terms) {
        return Err(Stop::Forward("terms Python writes its own way"));
    }
    out["lines"] = Value::Array(shown);
    out["terms"] = order.terms.clone();
    out["findings"] = json!(rules::check(ctx, &subject)?);
    Ok(out)
}

pub async fn get(ctx: Ctx, user: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    let (order, parent) = open(&ctx, &user, &mut db, false).await?;
    Reply::json(&answer(&ctx, &mut db, &order, &parent).await?)
}

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("Python keeps no history of this"), Events::Silent("and publishes no event"))
}

const TARGETS: [&str; 3] = ["in_progress", "closed", "cancelled"];

pub struct Target(String);

impl Input for Target {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("status", one_of(&TARGETS))?.required()?))
    }
}

pub async fn set_status(ctx: Ctx, user: Principal, new: Target, mut change: Change) -> Result<Written, Stop> {
    let (mut order, parent) = open(&ctx, &user, change.db(), true).await?;
    let target = new.0.as_str();
    let current = word(&order.terms, "order_status", "draft")?.to_owned();
    let allowed = match current.as_str() {
        "draft" => target == "cancelled",
        "issued" => true,
        "in_progress" => target == "closed",
        _ => false,
    };
    if !allowed {
        let detail = format!("Cannot move an order from {current} to {target}");
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    let status = match target {
        "in_progress" => "active",
        "closed" => "completed",
        _ => "terminated",
    };
    let fields = order.terms.as_object_mut().ok_or(Stop::Forward("terms that are no object"))?;
    fields.insert("order_status".into(), target.into());
    let mut update = Update::new("oe_contracts_contract");
    update.put("terms", oe_core::json::dumps(&order.terms), "::text::json");
    update.set("status", &order.status, status.to_owned());
    status.clone_into(&mut order.status);
    update.run(&order.id, change.db()).await?;
    let reply = Reply::json(&answer(&ctx, change.db(), &order, &parent).await?)?;
    Ok(done(change, reply))
}

/// Line ids and the quantity measured to date, in the order sent.
pub struct Measured(Vec<(String, Num)>);

fn measurements(value: &Value) -> Option<Vec<(String, Num)>> {
    let one = |(line, quantity): (&String, &Value)| {
        amount(quantity)?;
        Some((line.clone(), places(18, 4)(quantity)?))
    };
    value.as_object()?.iter().map(one).collect()
}

impl Input for Measured {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("measurements", measurements)?.required()?))
    }
}

pub async fn measure(ctx: Ctx, user: Principal, new: Measured, mut change: Change) -> Result<Written, Stop> {
    let (order, parent) = open(&ctx, &user, change.db(), true).await?;
    let found = lines(change.db(), &order.id).await?;
    for (id, quantity) in &new.0 {
        let Some(line) = found.iter().find(|line| &line.id == id) else {
            let detail = format!("Line {id} not on this order");
            return Err(Refusal::new(StatusCode::NOT_FOUND, detail).into());
        };
        if quantity.is_negative() {
            let detail = "Measured quantity cannot be negative";
            return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
        }
        let mut metadata = line.metadata()?;
        let text = Value::String(Plain(*quantity).to_string());
        if metadata.get("measured_qty") != Some(&text) {
            metadata.insert("measured_qty".into(), text);
            let mut update = Update::new("oe_contracts_contract_line");
            update.put("metadata", oe_core::json::dumps(&Value::Object(metadata)), "::text::json");
            update.run(&line.id, change.db()).await?;
        }
    }
    let reply = Reply::json(&answer(&ctx, change.db(), &order, &parent).await?)?;
    Ok(done(change, reply))
}
