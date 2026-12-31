//! Work orders of an activity: written and changed, with the events other modules hear of.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{amount, id, one_of, record, stripped},
    json, moment, new_id,
    num::Num,
    stored::{Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{
    activity,
    activity_write::positions_in_project,
    events::{event, opened},
};

const TABLE: &str = "oe_schedule_work_order";
const UNRECORDED: History = History::Silent("Python writes no history for a work order");
const STATUSES: [&str; 5] = ["planned", "issued", "in_progress", "completed", "cancelled"];

pub(crate) fn routes(module: Module) -> Module {
    let by_record = Access::NoProject {
        permission: Some("schedule.work_orders.manage"),
        reason: "the handler checks the project of the record",
    };
    module
        .write_body(
            "create_work_order",
            Method::POST,
            "/api/v1/schedule/activities/{activity_id}/work-orders/",
            by_record,
            State::On,
            create_work_order,
        )
        .write_body(
            "update_work_order",
            Method::PATCH,
            "/api/v1/schedule/work-orders/{work_order_id}",
            by_record,
            State::On,
            update_work_order,
        )
}

#[derive(Serialize, FromRow)]
pub(crate) struct WorkOrderRow {
    id: String,
    activity_id: String,
    assembly_id: Option<String>,
    boq_position_id: Option<String>,
    code: String,
    description: String,
    assigned_to: String,
    planned_start: Option<String>,
    planned_end: Option<String>,
    actual_start: Option<String>,
    actual_end: Option<String>,
    planned_cost: String,
    actual_cost: String,
    status: String,
    #[serde(rename = "metadata_")]
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

impl WorkOrderRow {
    /// The two costs go through `float` on their way into the answer.
    pub(crate) fn answer(mut self) -> Result<Self, Stop> {
        self.planned_cost = activity::cost(&self.planned_cost)?;
        self.actual_cost = activity::cost(&self.actual_cost)?;
        Ok(self)
    }
}

/// The columns of a [`WorkOrderRow`], from `oe_schedule_work_order w`.
macro_rules! work_order {
    () => {
        concat!(
            "w.id, w.activity_id, w.assembly_id, w.boq_position_id, w.code, w.description, w.assigned_to, ",
            "w.planned_start, w.planned_end, w.actual_start, w.actual_end, w.planned_cost, w.actual_cost, w.status, ",
            "w.metadata::text AS metadata, ",
            moment!("w.created_at"),
            " AS created_at, ",
            moment!("w.updated_at"),
            " AS updated_at "
        )
    };
}

pub(crate) const WORK_ORDERS: &str = concat!(
    "SELECT ",
    work_order!(),
    "FROM oe_schedule_work_order w JOIN oe_schedule_activity a ON a.id = w.activity_id ",
    "WHERE a.schedule_id = $1 ORDER BY w.created_at DESC, w.id LIMIT $2 OFFSET $3"
);

/// `FiniteDecimal` from nothing to a trillion.
fn cost(value: &Value) -> Option<Num> {
    let most = Num::new(1_000_000_000_000, 0);
    amount(value).filter(|cost| !cost.is_negative() && cost.compare(most).is_ok_and(std::cmp::Ordering::is_le))
}

/// `_verify_work_order_assembly`: one's own assembly, for an administrator any that exists.
async fn assembly_open(user: &Principal, change: &mut Change, assembly: Option<&str>) -> Result<(), Stop> {
    let Some(assembly) = assembly else { return Ok(()) };
    let open: Option<bool> =
        sqlx::query_scalar("SELECT $2 OR owner_id IS NOT DISTINCT FROM $3 FROM oe_assemblies_assembly WHERE id = $1")
            .bind(assembly)
            .bind(user.is_admin())
            .bind(&user.id)
            .fetch_optional(change.db())
            .await?;
    if open == Some(true) { Ok(()) } else { Err(Stop::Forward("no such assembly, which Python says")) }
}

struct NewOrder {
    assembly: Option<String>,
    position: Option<String>,
    code: String,
    description: String,
    assigned_to: String,
    days: [Option<String>; 4],
    planned_cost: Num,
    actual_cost: Num,
    status: String,
    metadata: Map<String, Value>,
}

const DAYS: [&str; 4] = ["planned_start", "planned_end", "actual_start", "actual_end"];

impl Input for NewOrder {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The path counts, but what is no id is refused.
        fields.get("activity_id", id)?.or(String::new())?;
        let day = |name| fields.get(name, stripped(0, 20)).map(oe_core::Field::optional);
        Ok(Self {
            assembly: fields.get("assembly_id", id)?.optional(),
            position: fields.get("boq_position_id", id)?.optional(),
            code: fields.get("code", stripped(1, 50))?.required()?,
            description: fields.get("description", stripped(0, 5000))?.or(String::new())?,
            assigned_to: fields.get("assigned_to", stripped(0, 255))?.or(String::new())?,
            days: [day(DAYS[0])?, day(DAYS[1])?, day(DAYS[2])?, day(DAYS[3])?],
            planned_cost: fields.get("planned_cost", cost)?.or(Num::ZERO)?,
            actual_cost: fields.get("actual_cost", cost)?.or(Num::ZERO)?,
            status: fields.get("status", one_of(&STATUSES))?.or("planned".to_owned())?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

async fn create_work_order(ctx: Ctx, user: Principal, new: NewOrder, mut change: Change) -> Result<Written, Stop> {
    let activity = ctx.id("activity_id")?;
    let (schedule, project) = opened(&ctx, &user, &mut change, activity).await?;
    assembly_open(&user, &mut change, new.assembly.as_deref()).await?;
    positions_in_project(&mut change, &project, new.position.as_slice()).await?;
    let [planned_start, planned_end, actual_start, actual_end] = &new.days;
    let row: WorkOrderRow = sqlx::query_as(concat!(
        "INSERT INTO oe_schedule_work_order AS w (id, created_at, updated_at, activity_id, assembly_id, \
         boq_position_id, code, description, assigned_to, planned_start, planned_end, actual_start, actual_end, \
         planned_cost, actual_cost, status, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15::text::json \
         FROM clock_timestamp() t RETURNING ",
        work_order!()
    ))
    .bind(new_id())
    .bind(activity)
    .bind(&new.assembly)
    .bind(&new.position)
    .bind(&new.code)
    .bind(&new.description)
    .bind(&new.assigned_to)
    .bind(planned_start)
    .bind(planned_end)
    .bind(actual_start)
    .bind(actual_end)
    .bind(new.planned_cost.to_string())
    .bind(new.actual_cost.to_string())
    .bind(&new.status)
    .bind(json::dumps(&Value::Object(new.metadata)))
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let data = json!({"work_order_id": row.id, "activity_id": activity, "code": new.code});
    let events = vec![event("schedule.work_order.created", &schedule, data)];
    let reply = Reply::json(&row.answer()?)?.created();
    Ok(change.done(reply, UNRECORDED, Events::Send(events)))
}

/// What was sent of a work order, in the order of the schema.
struct OrderPatch {
    links: Vec<(&'static str, Option<String>)>,
    texts: Vec<(&'static str, String)>,
    days: Vec<(&'static str, Option<String>)>,
    metadata: Option<Map<String, Value>>,
}

impl Input for OrderPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut links = Vec::new();
        for name in ["assembly_id", "boq_position_id"] {
            links.extend(fields.get(name, id)?.sent().map(|link| (name, link)));
        }
        let mut days = Vec::new();
        for name in DAYS {
            days.extend(fields.get(name, stripped(0, 20))?.sent().map(|day| (name, day)));
        }
        let price = |value: &Value| cost(value).map(|cost| cost.to_string());
        let sent = [
            ("code", fields.get("code", stripped(1, 50))?),
            ("description", fields.get("description", stripped(0, 5000))?),
            ("assigned_to", fields.get("assigned_to", stripped(0, 255))?),
            ("planned_cost", fields.get("planned_cost", price)?),
            ("actual_cost", fields.get("actual_cost", price)?),
            ("status", fields.get("status", one_of(&STATUSES))?),
        ];
        let mut texts = Vec::new();
        for (name, field) in sent {
            if let Some(text) = field.sent() {
                texts.push((name, text.ok_or(Stop::Forward("a null where the column takes none"))?));
            }
        }
        let metadata = match fields.get("metadata", record)?.sent() {
            Some(None) => return Err(Stop::Forward("a null where the column takes none")),
            sent => sent.flatten(),
        };
        Ok(Self { links, texts, days, metadata })
    }
}

/// `list(fields)` of the event, in the order of the schema.
const FIELDS: [&str; 13] = [
    "assembly_id",
    "boq_position_id",
    "code",
    "description",
    "assigned_to",
    "planned_start",
    "planned_end",
    "actual_start",
    "actual_end",
    "planned_cost",
    "actual_cost",
    "status",
    "metadata_",
];

async fn update_work_order(ctx: Ctx, user: Principal, new: OrderPatch, mut change: Change) -> Result<Written, Stop> {
    let order = ctx.id("work_order_id")?;
    let activity: Option<String> = sqlx::query_scalar("SELECT activity_id FROM oe_schedule_work_order WHERE id = $1")
        .bind(order)
        .fetch_optional(change.db())
        .await?;
    let activity = activity.ok_or(Stop::Forward("no such work order, which Python says"))?;
    let (schedule, project) = opened(&ctx, &user, &mut change, &activity).await?;
    let stored: String =
        sqlx::query_scalar("SELECT metadata::text FROM oe_schedule_work_order WHERE id = $1 FOR UPDATE")
            .bind(order)
            .fetch_one(change.db())
            .await?;
    let link = |name| new.links.iter().find(|(column, _)| *column == name).and_then(|(_, link)| link.clone());
    assembly_open(&user, &mut change, link("assembly_id").as_deref()).await?;
    positions_in_project(&mut change, &project, link("boq_position_id").as_slice()).await?;
    let mut sent: Vec<&str> = Vec::new();
    let mut update = Update::new(TABLE);
    for (column, value) in new.links.into_iter().chain(new.days) {
        update.put(column, value, "");
        sent.push(column);
    }
    for (column, value) in new.texts {
        update.put(column, value, "");
        sent.push(column);
    }
    if let Some(fields) = new.metadata {
        update.put("metadata", json::merged(&stored, fields)?, "::text::json");
        sent.push("metadata_");
    }
    let events = if sent.is_empty() {
        Events::Silent("nothing was sent")
    } else {
        update.run(order, change.db()).await?;
        let fields: Vec<&str> = FIELDS.into_iter().filter(|name| sent.contains(name)).collect();
        let data = json!({"work_order_id": order, "activity_id": activity, "fields": fields});
        Events::Send(vec![event("schedule.work_order.updated", &schedule, data)])
    };
    let row: WorkOrderRow =
        sqlx::query_as(concat!("SELECT ", work_order!(), "FROM oe_schedule_work_order w WHERE w.id = $1"))
            .bind(order)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    Ok(change.done(Reply::json(&row.answer()?)?, UNRECORDED, events))
}
