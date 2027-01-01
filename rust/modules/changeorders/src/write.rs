//! A draft change order and its lines are changed and removed. Python keeps no history of this and
//! publishes no event. The order is locked, so that its amount follows one change after the other.

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Entry, Events, Fields, History, Input, Money, Principal, Refusal, Reply, Rule, Stop, Update,
    Written,
    body::{Field, amount, id, one_of, record, stripped, whole},
    json::dumps,
    new_id,
    num::{Num, Plain},
    projects,
    registry::Currencies,
    stored::{Id, Record, Stored, alike, failed},
    text::{is_id, py_strip},
};
use rust_decimal::Decimal;
use serde_json::Value;
use sqlx::FromRow;

use crate::{
    LINE, ONE, finished,
    rules::{Allocation, Line, RULES, Subject},
};

const SILENT: (History, Events) =
    (History::Silent("Python writes none for this"), Events::Silent("and publishes no event"));
const REASONS: [&str; 7] =
    ["client_request", "design_change", "unforeseen", "regulatory", "error", "non_conformance", "value_engineering"];
const TYPES: [&str; 3] = ["works_change", "site_confirmation", "claim"];
/// Exclusive, `_MONEY_MAX`.
const MOST: Num = Num::new(1_000_000_000_000_000, 0);
/// Keys of the metadata that Python fills or reads itself on a new order.
const SERVERS: [&str; 3] = ["standalone_overlap_acknowledged", "variation_order_id", "external_approval"];

pub struct NewOrder {
    project: String,
    title: String,
    description: String,
    reason_category: String,
    variation_type: Option<String>,
    days: i32,
    currency: String,
    /// As sent, which is how Python answers it.
    impact: Option<(Num, Money)>,
    metadata: Record,
}

/// An amount whose text Python gives back unchanged.
fn as_sent(value: &Value) -> Option<(Num, Money)> {
    let text = py_strip(value.as_str()?);
    let digits = text.strip_prefix('-').unwrap_or(text);
    let (whole, part) = digits.split_once('.').map_or((digits, None), |(whole, part)| (whole, Some(part)));
    let plain = |part: &str| !part.is_empty() && part.bytes().all(|byte| byte.is_ascii_digit());
    if !plain(whole) || (whole.len() > 1 && whole.starts_with('0')) || !part.is_none_or(plain) {
        return None;
    }
    let sent = Decimal::from_str_exact(text).ok()?;
    let negative_nothing = sent.is_zero() && text.starts_with('-');
    (!negative_nothing).then_some(())?;
    Some((money(value)?, Money(sent)))
}

impl Input for NewOrder {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let days = fields.get("schedule_impact_days", whole(0, i32::MAX.into()))?.or(0)?;
        let written =
            |value: &Value| value.as_str().filter(|text| text.chars().count() <= 50).and_then(|_| as_sent(value));
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            title: fields.get("title", stripped(1, 255))?.required()?,
            description: fields.get("description", stripped(0, 5000))?.or(String::new())?,
            reason_category: fields.get("reason_category", one_of(&REASONS))?.or(REASONS[0].to_owned())?,
            variation_type: fields.get("variation_type", one_of(&TYPES))?.optional(),
            days: i32::try_from(days).map_err(|_| Stop::Forward("a large number of days"))?,
            currency: fields.get("currency", stripped(0, 10))?.or(String::new())?,
            impact: fields.get("cost_impact", written)?.optional(),
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        })
    }
}

/// `create_order`: the next code of the project, its currency, the rules, and a warning when the
/// project has variation orders that may cover the same scope.
pub async fn create(ctx: Ctx, _: Principal, new: NewOrder, mut change: Change) -> Result<Written, Stop> {
    if SERVERS.iter().any(|key| new.metadata.contains_key(*key)) {
        return Err(Stop::Forward("metadata that Python fills or reads itself"));
    }
    let currency = if new.currency.is_empty() {
        let of_project: Option<Option<String>> =
            sqlx::query_scalar("SELECT currency FROM oe_projects_project WHERE id = $1")
                .bind(&new.project)
                .fetch_optional(change.db())
                .await?;
        of_project.flatten().unwrap_or_default()
    } else {
        new.currency
    };
    let count: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_changeorders_order WHERE project_id = $1")
        .bind(&new.project)
        .fetch_one(change.db())
        .await?;
    let code = format!("CO-{:03}", count + 1);
    let order = new_id();
    let (impact, shown) = new.impact.unwrap_or((Num::ZERO, Money(Decimal::ZERO)));
    let subject = Subject {
        id: String::new(),
        project: new.project.clone(),
        code: code.clone(),
        status: (String::new(), "draft".to_owned()),
        impact,
        currency: currency.clone(),
        quantum: Num::new(1, places(&ctx, &currency)?),
        days: new.days.into(),
        linked: Vec::new(),
        allocations: Vec::new(),
        lines: Vec::new(),
    };
    RULES.gate_money(&ctx, "create", &subject, None)?;
    let active: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM oe_variations_order WHERE project_id = $1 \
         AND status NOT IN ('rejected', 'cancelled', 'voided')",
    )
    .bind(&new.project)
    .fetch_one(change.db())
    .await?;
    let sent = dumps(&Value::Object(new.metadata.clone()));
    let mut metadata = new.metadata;
    if active > 0 {
        let warning = format!(
            "This project has {active} active variation order(s). If this change order covers scope already \
             handled by a variation, consider linking it to the variation order instead to avoid duplicate \
             commercial values."
        );
        metadata.insert("standalone_overlap_warning".to_owned(), Value::String(warning));
    }
    let metadata = Value::Object(metadata);
    if !alike(&metadata) {
        return Err(Stop::Forward("metadata that may be stored in another form"));
    }
    // A code taken meanwhile is Python's to answer: it tries the next one.
    sqlx::query(
        "INSERT INTO oe_changeorders_order (id, created_at, updated_at, project_id, code, title, description, \
         reason_category, variation_type, status, schedule_impact_days, currency, cost_impact, metadata, \
         linked_po_ids, linked_rfi_ids) SELECT $1, t, t, $2, $3, $4, $5, $6, $7, 'draft', $8, $9, \
         $10::text::numeric, $11::text::json, '[]', '[]' FROM clock_timestamp() t",
    )
    .bind(&order)
    .bind(&new.project)
    .bind(&code)
    .bind(&new.title)
    .bind(&new.description)
    .bind(&new.reason_category)
    .bind(&new.variation_type)
    .bind(new.days)
    .bind(&currency)
    .bind(impact.to_string())
    .bind(sent)
    .execute(change.db())
    .await
    .map_err(failed)?;
    if active > 0 {
        // The warning is a second write in Python too.
        let mut update = Update::new("oe_changeorders_order");
        update.put("metadata", dumps(&metadata), "::text::json");
        update.run(&order, change.db()).await?;
    }
    let row: crate::Order = sqlx::query_as(ONE).bind(&order).fetch_one(change.db()).await.map_err(failed)?;
    let mut row = finished(&ctx, vec![row]).await?.remove(0);
    row.cost_impact = shown;
    row.metadata = Stored::sent(metadata)?;
    let history = History::Full(Box::new(Entry {
        to: Some("draft".to_owned()),
        ..Entry::of(Activity {
            entity_type: "change_order",
            entity_id: order,
            action: "created",
            module: None,
            metadata: Record::new(),
        })
    }));
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, history, Events::Silent("Python publishes no event")))
}

pub async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("order_id")?;
    let (project, status): (String, String) =
        sqlx::query_as("SELECT project_id, status FROM oe_changeorders_order WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?
            .ok_or_else(crate::missing)?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    if status != "draft" {
        return Err(Refusal::new(StatusCode::BAD_REQUEST, "Only draft change orders can be deleted").into());
    }
    sqlx::query("DELETE FROM oe_changeorders_order WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

/// A change of a column that cannot be empty. Python lets a `null` through to the database.
fn filled<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Is(value) => Ok(Some(value)),
        Field::Absent => Ok(None),
        Field::Null => Err(Stop::Forward("a null the column does not take")),
    }
}

/// These have checks in other modules or a log of their own.
fn left_to_python(fields: &Fields, names: &[&str]) -> Result<(), Stop> {
    for name in names {
        if fields.get(name, |_| Some(()))? != Field::Absent {
            return Err(Stop::Forward("a field that Python checks elsewhere"));
        }
    }
    Ok(())
}

/// A text of at most 50 characters that is an amount.
fn money(value: &Value) -> Option<Num> {
    let read = match value {
        Value::String(text) if text.chars().count() > 50 => None,
        Value::String(text) => amount(&Value::from(py_strip(text))),
        _ => amount(value),
    };
    read.filter(|number| number.abs().compare(MOST).is_ok_and(std::cmp::Ordering::is_lt))
}

/// A number becomes a text without an exponent first.
fn quantity(value: &Value) -> Option<Num> {
    let number = money(value).filter(|number| !number.is_negative())?;
    if value.is_number() { Num::read(&Plain(number).to_string()).ok()? } else { Some(number) }
}

fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored amount that is no number"))
}

#[derive(FromRow)]
pub struct Held {
    pub project_id: String,
    pub code: String,
    pub status: String,
    pub submitted_by: Option<String>,
    cost_impact: String,
    pub currency: String,
    schedule_impact_days: i32,
    metadata: Stored<Record>,
    linked_po_ids: Stored<Vec<Value>>,
    commitment_allocations: Stored<Vec<Value>>,
}

#[derive(FromRow)]
struct HeldLine {
    id: Id,
    original_quantity: String,
    new_quantity: String,
    original_rate: String,
    new_rate: String,
    cost_delta: String,
}

impl Held {
    /// The variation order whose amount this one mirrors.
    pub fn mirrors(&self) -> bool {
        match self.metadata.0.get("variation_order_id") {
            None | Some(Value::Null) => false,
            Some(Value::String(id)) => !id.is_empty(),
            Some(_) => true,
        }
    }

    /// As the rules see it, without its links and allocations.
    pub fn subject(&self, id: &str, places: u32, lines: Vec<Line>) -> Result<Subject, Stop> {
        Ok(Subject {
            id: id.to_owned(),
            project: self.project_id.clone(),
            code: self.code.clone(),
            status: (self.status.clone(), self.status.clone()),
            impact: number(&self.cost_impact)?,
            currency: self.currency.clone(),
            quantum: Num::new(1, places),
            days: self.schedule_impact_days.into(),
            linked: Vec::new(),
            allocations: Vec::new(),
            lines,
        })
    }

    /// The purchase orders the rules count.
    pub fn linked(&self) -> Vec<String> {
        let ids = self.linked_po_ids.0.iter().filter_map(Value::as_str);
        ids.filter(|id| is_id(id)).map(str::to_owned).collect()
    }

    /// `allocations_of`: those of another shape do not count.
    pub fn allocations(&self) -> Result<Vec<Allocation>, Stop> {
        let mut found = Vec::new();
        for row in &self.commitment_allocations.0 {
            let text = |name: &str| row.get(name).and_then(Value::as_str);
            let Some(kind) = text("kind").filter(|kind| matches!(*kind, "purchase_order" | "subcontract")) else {
                continue;
            };
            let (Some(id), Some(amount)) = (text("id").filter(|id| is_id(id)), text("amount")) else {
                return Err(Stop::Forward("a stored allocation of another shape"));
            };
            found.push(Allocation { kind: kind.to_owned(), id: id.to_owned(), amount: number(amount)? });
        }
        Ok(found)
    }
}

/// The order, locked. The user may see its project.
pub async fn opened(ctx: &Ctx, user: &Principal, id: &str, change: &mut Change) -> Result<Held, Stop> {
    let row: Held = sqlx::query_as(
        "SELECT project_id, code, status, submitted_by, cost_impact::text, currency, schedule_impact_days, \
         metadata::text AS metadata, COALESCE(NULLIF(linked_po_ids::text, 'null'), '[]') AS linked_po_ids, \
         COALESCE(NULLIF(commitment_allocations::text, 'null'), '[]') AS commitment_allocations \
         FROM oe_changeorders_order WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?
    .ok_or_else(crate::missing)?;
    projects::check(&ctx.pool, &row.project_id, user, Rule::Shared).await?;
    Ok(row)
}

pub async fn lines(order: &str, change: &mut Change) -> Result<Vec<Line>, Stop> {
    let rows: Vec<HeldLine> = sqlx::query_as(
        "SELECT id, original_quantity::text, new_quantity::text, original_rate::text, new_rate::text, \
         cost_delta::text FROM oe_changeorders_item WHERE change_order_id = $1 ORDER BY sort_order",
    )
    .bind(order)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let line = |row: HeldLine| -> Result<Line, Stop> {
        Ok(Line {
            id: Some(row.id.0),
            before: (number(&row.original_quantity)?, number(&row.original_rate)?),
            after: (number(&row.new_quantity)?, number(&row.new_rate)?),
            delta: number(&row.cost_delta)?,
        })
    };
    rows.into_iter().map(line).collect()
}

/// The places of the currency.
pub fn places(ctx: &Ctx, currency: &str) -> Result<u32, Stop> {
    Ok(ctx.registry::<Currencies>(Currencies::FILE)?.minor_units(currency))
}

pub struct OrderPatch {
    title: Option<String>,
    description: Option<String>,
    reason_category: Option<String>,
    variation_type: Option<Option<String>>,
    days: Option<i32>,
    currency: Option<String>,
    impact: Option<Num>,
    due: Option<Option<String>>,
}

impl Input for OrderPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        left_to_python(
            fields,
            &["status", "metadata", "linked_po_ids", "linked_rfi_ids", "commitment_allocations", "ball_in_court"],
        )?;
        let days = |value: &Value| whole(0, i32::MAX.into())(value).and_then(|days| i32::try_from(days).ok());
        let written = |value: &Value| value.is_string().then(|| money(value))?;
        Ok(Self {
            title: filled(fields.get("title", stripped(1, 255))?)?,
            description: filled(fields.get("description", stripped(0, 5000))?)?,
            reason_category: filled(fields.get("reason_category", one_of(&REASONS))?)?,
            variation_type: fields.get("variation_type", one_of(&TYPES))?.sent(),
            days: filled(fields.get("schedule_impact_days", days)?)?,
            currency: filled(fields.get("currency", stripped(0, 10))?)?,
            impact: filled(fields.get("cost_impact", written)?)?,
            due: fields.get("response_due_date", stripped(0, 40))?.sent(),
        })
    }
}

pub async fn update_order(ctx: Ctx, user: Principal, patch: OrderPatch, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("order_id")?;
    let row = opened(&ctx, &user, id, &mut change).await?;
    if row.status != "draft" {
        return Err(Refusal::new(StatusCode::BAD_REQUEST, "Only draft change orders can be edited").into());
    }
    if patch.impact.is_some() && row.mirrors() {
        return Err(Stop::Forward("the amount of a mirrored order"));
    }
    // Python writes every field it was sent, also one that stays the same.
    let mut update = Update::new("oe_changeorders_order");
    if let Some(title) = patch.title {
        update.put("title", title, "");
    }
    if let Some(description) = patch.description {
        update.put("description", description, "");
    }
    if let Some(reason) = patch.reason_category {
        update.put("reason_category", reason, "");
    }
    if let Some(kind) = patch.variation_type {
        update.put("variation_type", kind, "");
    }
    if let Some(days) = patch.days {
        update.put("schedule_impact_days", days, "");
    }
    if let Some(currency) = &patch.currency {
        update.put("currency", currency.clone(), "");
    }
    if let Some(impact) = patch.impact {
        update.put("cost_impact", impact.to_string(), "::text::numeric");
    }
    if let Some(due) = patch.due {
        update.put("response_due_date", due, "");
    }
    if update.changes() {
        let before = row.subject(id, places(&ctx, &row.currency)?, lines(id, &mut change).await?)?;
        let currency = patch.currency.unwrap_or_else(|| row.currency.clone());
        let after = Subject {
            impact: patch.impact.unwrap_or(before.impact),
            quantum: Num::new(1, places(&ctx, &currency)?),
            currency,
            days: patch.days.map_or(before.days, i64::from),
            linked: row.linked(),
            allocations: row.allocations()?,
            ..before.clone()
        };
        RULES.gate_money(&ctx, "update", &after, Some(&before))?;
        update.run(id, change.db()).await?;
    }
    let order: crate::Order = sqlx::query_as(ONE).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&finished(&ctx, vec![order]).await?.remove(0))?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

/// A draft whose lines set its amount, with the lines and the place of the one in the path.
async fn priced(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(Held, Vec<Line>, usize), Stop> {
    let id = ctx.id("order_id")?;
    let item = ctx.id("item_id")?;
    let row = opened(ctx, user, id, change).await?;
    if row.mirrors() {
        return Err(Stop::Forward("a line of a mirrored order"));
    }
    if row.status != "draft" {
        let detail = "Items can only be modified while change order is in 'draft' status";
        return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
    }
    let lines = lines(id, change).await?;
    let at = lines.iter().position(|line| line.id.as_deref() == Some(item));
    let at = at.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Change order item not found"))?;
    Ok((row, lines, at))
}

fn sum(lines: &[Line], places: u32) -> Result<Num, Stop> {
    lines.iter().try_fold(Num::ZERO, |sum, line| sum.plus(line.delta))?.round(places)
}

/// `_recalculate_cost_impact`: the order takes the sum of its lines, when it is another one.
async fn add_up(order: &str, row: &Held, places: u32, total: Num, change: &mut Change) -> Result<(), Stop> {
    if number(&row.cost_impact)?.round(places)?.compare(total)?.is_ne() {
        let mut update = Update::new("oe_changeorders_order");
        update.put("cost_impact", total.to_string(), "::text::numeric");
        update.run(order, change.db()).await?;
    }
    Ok(())
}

pub struct LinePatch {
    description: Option<String>,
    change_type: Option<String>,
    original_quantity: Option<Num>,
    new_quantity: Option<Num>,
    original_rate: Option<Num>,
    new_rate: Option<Num>,
    unit: Option<String>,
    sort_order: Option<i32>,
}

impl Input for LinePatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        left_to_python(fields, &["metadata", "cost_line_id", "cost_line_reason"])?;
        let place = |value: &Value| whole(0, i32::MAX.into())(value).and_then(|place| i32::try_from(place).ok());
        Ok(Self {
            description: filled(fields.get("description", stripped(1, 5000))?)?,
            change_type: filled(fields.get("change_type", one_of(&["added", "removed", "modified"]))?)?,
            original_quantity: filled(fields.get("original_quantity", quantity)?)?,
            new_quantity: filled(fields.get("new_quantity", quantity)?)?,
            original_rate: filled(fields.get("original_rate", quantity)?)?,
            new_rate: filled(fields.get("new_rate", quantity)?)?,
            unit: filled(fields.get("unit", stripped(0, 20))?)?,
            sort_order: filled(fields.get("sort_order", place)?)?,
        })
    }
}

pub async fn update_item(ctx: Ctx, user: Principal, patch: LinePatch, mut change: Change) -> Result<Written, Stop> {
    let (row, mut lines, at) = priced(&ctx, &user, &mut change).await?;
    let (order, item) = (ctx.id("order_id")?, ctx.id("item_id")?);
    let places = places(&ctx, &row.currency)?;
    // Python judges the changed line last.
    let mut line = lines.remove(at);
    let mut update = Update::new("oe_changeorders_item");
    let numbers = [
        ("original_quantity", patch.original_quantity, &mut line.before.0),
        ("new_quantity", patch.new_quantity, &mut line.after.0),
        ("original_rate", patch.original_rate, &mut line.before.1),
        ("new_rate", patch.new_rate, &mut line.after.1),
    ];
    let mut priced_anew = false;
    for (column, sent, value) in numbers {
        if let Some(sent) = sent {
            update.put(column, sent.to_string(), "::text::numeric");
            *value = sent;
            priced_anew = true;
        }
    }
    if priced_anew {
        let delta = line.after.0.times(line.after.1)?.minus(line.before.0.times(line.before.1)?)?;
        line.delta = delta.round(places)?;
        update.put("cost_delta", line.delta.to_string(), "::text::numeric");
    }
    if let Some(description) = patch.description {
        update.put("description", description, "");
    }
    if let Some(kind) = patch.change_type {
        update.put("change_type", kind, "");
    }
    if let Some(unit) = patch.unit {
        update.put("unit", unit, "");
    }
    if let Some(place) = patch.sort_order {
        update.put("sort_order", place, "");
    }
    if update.changes() {
        line.id = None;
        lines.push(line);
        let total = sum(&lines, places)?;
        let subject = Subject { impact: total, ..row.subject(order, places, lines)? };
        RULES.gate_money(&ctx, "update_item", &subject, None)?;
        update.run(item, change.db()).await?;
        add_up(order, &row, places, total, &mut change).await?;
    }
    let line: crate::Line = sqlx::query_as(LINE).bind(item).fetch_one(change.db()).await.map_err(failed)?;
    Ok(change.done(Reply::json(&line)?, SILENT.0, SILENT.1))
}

pub async fn delete_item(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (row, mut lines, at) = priced(&ctx, &user, &mut change).await?;
    let (order, item) = (ctx.id("order_id")?, ctx.id("item_id")?);
    let places = places(&ctx, &row.currency)?;
    lines.remove(at);
    sqlx::query("DELETE FROM oe_changeorders_item WHERE id = $1").bind(item).execute(change.db()).await?;
    add_up(order, &row, places, sum(&lines, places)?, &mut change).await?;
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}
