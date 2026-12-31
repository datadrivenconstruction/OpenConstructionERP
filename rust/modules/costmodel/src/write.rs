//! Changes of a cost line and of a control account, and removing a code list, a manual forecast and a
//! forecast method.

use std::collections::{HashMap, HashSet};

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{amount, decimal, flag, id, record, stripped, whole},
    json::dumps,
    moment,
    num::Num,
    projects,
    stored::{Record, failed},
};
use serde_json::{Value, json};

use crate::{Account, AccountRow, Line, LineRow, written};

const LINES: &str = "oe_costmodel_cost_line";
const ACCOUNTS: &str = "oe_costmodel_control_account";

pub(crate) fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("Python logs no activity for the cost model");
    change.done(reply, history, Events::Silent("and publishes no event"))
}

fn refused(status: StatusCode, detail: impl Into<Value>) -> Stop {
    Refusal::new(status, detail.into()).into()
}

/// A null where the column takes none, which Python answers in its own way.
pub(crate) fn some<T>(value: Option<T>) -> Result<T, Stop> {
    value.ok_or(Stop::Forward("a null Python refuses"))
}

/// A `FiniteDecimal`, which keeps the digits that were sent.
pub(crate) fn finite(value: &Value) -> Option<Num> {
    const LIMIT: Num = Num::new(10_u128.pow(22), 0);
    amount(value).filter(|number| number.abs().compare(LIMIT).is_ok_and(std::cmp::Ordering::is_lt))
}

/// `Field(max_digits=18, decimal_places=2)`, which refuses more places and keeps what was sent.
pub(crate) fn money(value: &Value) -> Option<Num> {
    amount(value).filter(|number| number.places() <= 2).filter(|_| decimal(18, 2)(value).is_some())
}

pub(crate) fn order(value: &Value) -> Option<i32> {
    whole(i64::from(i32::MIN), i64::from(i32::MAX))(value).and_then(|order| i32::try_from(order).ok())
}

fn patch(fields: &Fields) -> Result<Option<Record>, Stop> {
    match fields.get("metadata", record)?.sent() {
        Some(None) => Err(Stop::Forward("a metadata of null")),
        sent => Ok(sent.flatten()),
    }
}

/// The project of the row in the path, which stays locked until the change is done.
pub(crate) async fn project_of(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    sql: &'static str,
    id: &str,
    missing: &str,
) -> Result<String, Stop> {
    let project: Option<String> = sqlx::query_scalar(sql).bind(id).fetch_optional(change.db()).await?;
    let project = project.ok_or_else(|| refused(StatusCode::NOT_FOUND, missing))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(project)
}

pub(crate) const LINE_PROJECT: &str = "SELECT project_id FROM oe_costmodel_cost_line WHERE id = $1 FOR NO KEY UPDATE";

pub struct LineChange {
    account: Option<Option<String>>,
    code: Option<Option<String>>,
    description: Option<Option<String>>,
    unit: Option<Option<String>>,
    source: Option<Option<String>>,
    position: Option<Option<String>>,
    bill: Option<Option<String>>,
    estimates: [Option<Option<Num>>; 3],
    currency: Option<Option<String>>,
    status: Option<Option<String>>,
    metadata: Option<Record>,
}

const ESTIMATES: [&str; 3] = ["estimate_quantity", "estimate_unit_rate", "estimate_amount"];

impl Input for LineChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut estimates = [None; 3];
        for (slot, name) in estimates.iter_mut().zip(ESTIMATES) {
            *slot = fields.get(name, finite)?.sent();
        }
        Ok(Self {
            account: fields.get("control_account_id", id)?.sent(),
            code: fields.get("code", stripped(1, 80))?.sent(),
            description: fields.get("description", stripped(0, 2000))?.sent(),
            unit: fields.get("unit", stripped(0, 20))?.sent(),
            source: fields.get("source", stripped(0, 40))?.sent(),
            position: fields.get("boq_position_id", id)?.sent(),
            bill: fields.get("boq_id", id)?.sent(),
            estimates,
            currency: fields.get("currency", stripped(0, 10))?.sent(),
            status: fields.get("status", stripped(0, 40))?.sent(),
            metadata: patch(fields)?,
        })
    }
}

pub(crate) async fn line(change: &mut Change, id: &str) -> Result<LineRow, Stop> {
    sqlx::query_as(concat!(
        "SELECT l.id, l.project_id, l.control_account_id, l.code, l.description, l.unit, l.source, ",
        "l.boq_position_id, l.boq_id, l.estimate_quantity AS quantity, l.estimate_unit_rate AS unit_rate, ",
        "l.estimate_amount AS total, l.currency, l.status, l.metadata::text AS metadata_, ",
        moment!("l.created_at"),
        " AS created_at, ",
        moment!("l.updated_at"),
        " AS updated_at FROM oe_costmodel_cost_line l WHERE l.id = $1"
    ))
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)
}

pub async fn update_cost_line(
    ctx: Ctx,
    user: Principal,
    sent: LineChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("line_id")?;
    let project = project_of(&ctx, &user, &mut change, LINE_PROJECT, id, "Cost line not found").await?;
    let mut held = line(&mut change, id).await?;
    let mut update = Update::new(LINES);
    if let Some(code) = sent.code {
        let code = some(code)?;
        if code != held.head.code {
            let taken: bool = sqlx::query_scalar(
                "SELECT EXISTS (SELECT 1 FROM oe_costmodel_cost_line WHERE project_id = $1 AND code = $2 \
                 AND id <> $3)",
            )
            .bind(&project)
            .bind(&code)
            .bind(id)
            .fetch_one(change.db())
            .await?;
            if taken {
                let detail = format!("Cost line code '{code}' already exists in this project.");
                return Err(refused(StatusCode::CONFLICT, detail));
            }
        }
        update.put("code", code, "");
    }
    if let Some(account) = sent.account {
        if let Some(account) = &account {
            let of: Option<String> =
                sqlx::query_scalar("SELECT project_id FROM oe_costmodel_control_account WHERE id = $1")
                    .bind(account)
                    .fetch_optional(change.db())
                    .await?;
            if of.as_ref() != Some(&project) {
                let detail = "control_account_id does not reference a control account in this project.";
                return Err(refused(StatusCode::BAD_REQUEST, detail));
            }
        }
        update.put("control_account_id", account, "");
    }
    for (column, value) in [
        ("description", sent.description),
        ("source", sent.source),
        ("currency", sent.currency),
        ("status", sent.status),
    ] {
        if let Some(value) = value {
            update.put(column, some(value)?, "");
        }
    }
    for (column, value) in [("unit", sent.unit), ("boq_position_id", sent.position), ("boq_id", sent.bill)] {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    for (column, value) in ESTIMATES.into_iter().zip(sent.estimates) {
        if let Some(value) = value {
            update.put(column, some(value)?.to_string(), "");
        }
    }
    if let Some(patch) = sent.metadata {
        held.tail.metadata_.0.extend(patch);
        update.put("metadata", dumps(&Value::Object(held.tail.metadata_.0.clone())), "::text::json");
    }
    if update.changes() {
        update.run(id, change.db()).await?;
        held = line(&mut change, id).await?;
    }
    let reply = Reply::json(&Line {
        head: held.head,
        estimate_quantity: written(&held.quantity)?,
        estimate_unit_rate: written(&held.unit_rate)?,
        estimate_amount: written(&held.total)?,
        tail: held.tail,
    })?;
    Ok(done(change, reply))
}

pub struct AccountChange {
    parent: Option<Option<String>>,
    code: Option<Option<String>>,
    name: Option<Option<String>>,
    title: Option<Option<String>>,
    standard: Option<Option<String>>,
    status: Option<Option<String>>,
    order: Option<Option<i32>>,
    own: Option<Num>,
    leaf: Option<bool>,
    metadata: Option<Record>,
}

impl Input for AccountChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            parent: fields.get("parent_id", id)?.sent(),
            code: fields.get("code", stripped(1, 80))?.sent(),
            name: fields.get("name", stripped(1, 255))?.sent(),
            title: fields.get("title", stripped(0, 255))?.sent(),
            standard: fields.get("classification_standard", stripped(0, 40))?.sent(),
            status: fields.get("status", stripped(0, 40))?.sent(),
            order: fields.get("sort_order", order)?.sent(),
            // A null of these two is dropped.
            own: fields.get("own_amount", money)?.optional(),
            leaf: fields.get("is_leaf_postable", flag)?.optional(),
            metadata: patch(fields)?,
        })
    }
}

pub(crate) async fn account(change: &mut Change, id: &str) -> Result<AccountRow, Stop> {
    sqlx::query_as(concat!(
        "SELECT a.id, a.project_id, a.parent_id, a.company_account_id, a.code, a.name, a.title, a.level, ",
        "a.own_amount::text AS own, a.is_leaf_postable, a.classification_standard, a.status, a.sort_order, ",
        "a.metadata::text AS metadata_, ",
        moment!("a.created_at"),
        " AS created_at, ",
        moment!("a.updated_at"),
        " AS updated_at FROM oe_costmodel_control_account a WHERE a.id = $1"
    ))
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)
}

/// Each account of the project with its parent and level.
type Tree = HashMap<String, (Option<String>, i32)>;

async fn tree_of(change: &mut Change, project: &str) -> Result<Tree, Stop> {
    let rows: Vec<(String, Option<String>, i32)> =
        sqlx::query_as("SELECT id, parent_id, level FROM oe_costmodel_control_account WHERE project_id = $1")
            .bind(project)
            .fetch_all(change.db())
            .await?;
    Ok(rows.into_iter().map(|(id, parent, level)| (id, (parent, level))).collect())
}

/// Set the level of the moved account and of all that sits under it.
async fn relevel(change: &mut Change, project: &str, moved: &str) -> Result<(), Stop> {
    let tree = tree_of(change, project).await?;
    let Some((parent, _)) = tree.get(moved) else { return Ok(()) };
    let mut children: HashMap<&str, Vec<&str>> = HashMap::new();
    for (id, (parent, _)) in &tree {
        if let Some(parent) = parent {
            children.entry(parent).or_default().push(id);
        }
    }
    let above = parent.as_ref().and_then(|parent| tree.get(parent));
    let mut queue = vec![(moved, above.map_or(1, |(_, level)| if *level == 0 { 2 } else { level + 1 }))];
    let mut visited = HashSet::new();
    while let Some((id, level)) = queue.pop() {
        if !visited.insert(id) {
            continue;
        }
        let held = tree.get(id).map_or(1, |(_, level)| if *level == 0 { 1 } else { *level });
        if held != level {
            sqlx::query(
                "UPDATE oe_costmodel_control_account SET level = $2, updated_at = clock_timestamp() WHERE id = $1",
            )
            .bind(id)
            .bind(level)
            .execute(change.db())
            .await?;
        }
        queue.extend(children.get(id).into_iter().flatten().map(|child| (*child, level + 1)));
    }
    Ok(())
}

pub async fn update_control_account(
    ctx: Ctx,
    user: Principal,
    sent: AccountChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("account_id")?;
    let sql = "SELECT project_id FROM oe_costmodel_control_account WHERE id = $1 FOR NO KEY UPDATE";
    let project = project_of(&ctx, &user, &mut change, sql, id, "Control account not found").await?;
    let mut held = account(&mut change, id).await?;
    let mut update = Update::new(ACCOUNTS);
    if let Some(code) = sent.code {
        let code = some(code)?;
        if code != held.head.code {
            let taken: bool = sqlx::query_scalar(
                "SELECT EXISTS (SELECT 1 FROM oe_costmodel_control_account WHERE project_id = $1 AND code = $2 \
                 AND id <> $3)",
            )
            .bind(&project)
            .bind(&code)
            .bind(id)
            .fetch_one(change.db())
            .await?;
            if taken {
                let detail = format!("Control account code '{code}' already exists in this project.");
                return Err(refused(StatusCode::CONFLICT, detail));
            }
        }
        update.put("code", code, "");
    }
    let before = held.head.parent_id.as_ref().map(|id| id.0.as_str());
    let reparent = sent.parent.as_ref().is_some_and(|parent| parent.as_deref() != before);
    if let Some(parent) = sent.parent {
        if let Some(parent) = &parent {
            if parent == id {
                return Err(refused(StatusCode::BAD_REQUEST, "A control account cannot be its own parent."));
            }
            let tree = tree_of(&mut change, &project).await?;
            if !tree.contains_key(parent) {
                let detail = "parent_id does not reference a control account in this project.";
                return Err(refused(StatusCode::BAD_REQUEST, detail));
            }
            let mut seen = HashSet::new();
            let mut cursor = Some(parent.as_str());
            while let Some(at) = cursor.filter(|at| seen.insert(*at)) {
                if at == id {
                    let detail =
                        json!({"problem": "parent_cycle", "message": "The new parent sits under this account."});
                    return Err(refused(StatusCode::BAD_REQUEST, detail));
                }
                let found = tree.get(at).ok_or(Stop::Forward("a parent of another project"))?;
                cursor = found.0.as_deref();
            }
        }
        update.put("parent_id", parent, "");
    }
    for (column, value) in [
        ("name", sent.name),
        ("title", sent.title),
        ("classification_standard", sent.standard),
        ("status", sent.status),
    ] {
        if let Some(value) = value {
            update.put(column, some(value)?, "");
        }
    }
    if let Some(order) = sent.order {
        update.put("sort_order", some(order)?, "");
    }
    if let Some(own) = sent.own {
        update.put("own_amount", own.to_string(), "::text::numeric");
    }
    if let Some(leaf) = sent.leaf {
        update.put("is_leaf_postable", leaf, "");
    }
    if let Some(patch) = sent.metadata {
        held.tail.metadata_.0.extend(patch);
        update.put("metadata", dumps(&Value::Object(held.tail.metadata_.0.clone())), "::text::json");
    }
    let changed = update.changes();
    if changed {
        update.run(id, change.db()).await?;
    }
    if reparent {
        relevel(&mut change, &project, id).await?;
    }
    if changed {
        held = account(&mut change, id).await?;
    }
    // Python answers with the amount as it was sent.
    let own_amount = match sent.own {
        Some(own) => written(&own.to_string())?,
        None => written(&held.own)?,
    };
    let reply = Reply::json(&Account { head: &held.head, own_amount, tail: &held.tail })?;
    Ok(done(change, reply))
}

pub async fn delete_code_list(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let key = ctx.word("key")?;
    let found: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_costmodel_code_list WHERE project_id = $1 AND key = $2 FOR UPDATE")
            .bind(project)
            .bind(key)
            .fetch_optional(change.db())
            .await?;
    let problem = |status, problem: &str, message: &str, params: Value| {
        refused(status, json!({"problem": problem, "message": message, "params": params}))
    };
    let Some(found) = found else {
        let params = json!({"key": key});
        return Err(problem(StatusCode::NOT_FOUND, "code_list_unknown", "Code list not found", params));
    };
    let accounts: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_costmodel_control_account WHERE project_id = $1 AND classification_standard = $2",
    )
    .bind(project)
    .bind(key)
    .fetch_one(change.db())
    .await?;
    if accounts > 0 {
        let params = json!({"accounts": accounts});
        let message = "Accounts are built from this list";
        return Err(problem(StatusCode::CONFLICT, "code_list_in_use", message, params));
    }
    sqlx::query("DELETE FROM oe_costmodel_code_list WHERE id = $1").bind(&found).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

pub async fn clear_cost_line_forecast(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("line_id")?;
    project_of(&ctx, &user, &mut change, LINE_PROJECT, id, "Cost line not found").await?;
    let closed = sqlx::query(
        "UPDATE oe_costmodel_forecast_override SET closed_at = clock_timestamp(), closed_by = $2, \
         updated_at = clock_timestamp() WHERE cost_line_id = $1 AND closed_at IS NULL",
    )
    .bind(id)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    if closed.rows_affected() == 0 {
        return Err(refused(StatusCode::NOT_FOUND, "No manual forecast on this line"));
    }
    Ok(done(change, Reply::nothing()))
}

pub async fn clear_cost_line_method(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("line_id")?;
    project_of(&ctx, &user, &mut change, LINE_PROJECT, id, "Cost line not found").await?;
    let removed = sqlx::query("DELETE FROM oe_costmodel_forecast_method WHERE cost_line_id = $1")
        .bind(id)
        .execute(change.db())
        .await?;
    if removed.rows_affected() == 0 {
        return Err(Stop::Forward("Python translates this refusal"));
    }
    Ok(done(change, Reply::nothing()))
}
