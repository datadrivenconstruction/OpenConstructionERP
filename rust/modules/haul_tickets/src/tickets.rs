use std::collections::{BTreeMap, HashMap};

use oe_core::{
    Ctx, Money, Outcome, PageQuery, Principal, Reply, Rule, Stop, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
    text::py_strip,
};
use rust_decimal::Decimal;
use serde::{Serialize, Serializer};
use serde_json::Value;
use sqlx::{Postgres, QueryBuilder};
use time::{Date, OffsetDateTime};

use crate::findings::{self, Finding, Limits};

macro_rules! select {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.project_id, t.ticket_number, t.haul_type, t.direction, t.ticket_date::text AS ticket_date, ",
            moment!("t.time_out"),
            " AS time_out, ",
            moment!("t.time_in"),
            " AS time_in, t.origin, t.origin_kind, t.destination, t.destination_kind, t.material_code, ",
            "t.material_name, t.unit, t.gross_t, t.tare_t, t.net_t, t.volume_m3, t.loads, t.quantity, ",
            "t.truck_source, t.equipment_id, t.haulier_name, t.haulier_party_id, t.plate, t.driver_name, ",
            "t.vehicle_max_gross_t, t.vehicle_capacity, t.po_id, t.rate_basis, t.rate, t.hours, t.currency, ",
            "t.amount, t.boq_position_id, t.survey_volume_id, t.stockpile_id, t.cost_code, t.status, ",
            "t.reject_reason, t.receiver_name, COALESCE(t.signature <> '', false) AS has_signature, ",
            moment!("t.signed_at"),
            " AS signed_at, t.photos::text AS photos, t.waste_code, t.waste_catalogue, t.hazardous, ",
            "t.receiving_facility, t.facility_permit_ref, t.transport_id, t.delivery_id, t.invoice_id, ",
            "t.qr_token, t.source, t.notes, ",
            moment!("t.created_at"),
            " AS created FROM oe_haul_tickets_ticket t WHERE ",
            $rest
        )
    };
}

#[derive(Serialize, sqlx::FromRow)]
pub(crate) struct Ticket {
    pub id: Id,
    project_id: Id,
    pub ticket_number: String,
    pub haul_type: String,
    direction: String,
    ticket_date: String,
    pub time_out: Option<String>,
    pub time_in: Option<String>,
    pub origin: String,
    origin_kind: String,
    pub destination: String,
    destination_kind: String,
    pub material_code: String,
    material_name: String,
    pub unit: String,
    pub gross_t: Option<Money>,
    pub tare_t: Option<Money>,
    pub net_t: Option<Money>,
    volume_m3: Option<Money>,
    loads: i32,
    pub quantity: Money,
    pub truck_source: String,
    equipment_id: Option<Id>,
    pub haulier_name: String,
    haulier_party_id: Option<Id>,
    pub plate: String,
    pub driver_name: String,
    pub vehicle_max_gross_t: Option<Money>,
    pub vehicle_capacity: Option<Money>,
    pub po_id: Option<Id>,
    rate_basis: String,
    pub rate: Option<Money>,
    hours: Option<Money>,
    currency: String,
    amount: Money,
    pub boq_position_id: Option<Id>,
    survey_volume_id: Option<Id>,
    stockpile_id: Option<Id>,
    pub cost_code: String,
    pub status: String,
    reject_reason: String,
    pub receiver_name: String,
    pub has_signature: bool,
    signed_at: Option<String>,
    #[serde(serialize_with = "named")]
    photos: Stored<Option<Vec<Record>>>,
    pub waste_code: String,
    waste_catalogue: String,
    hazardous: bool,
    pub receiving_facility: String,
    facility_permit_ref: String,
    transport_id: Option<Id>,
    delivery_id: Option<Id>,
    invoice_id: Option<Id>,
    qr_token: String,
    source: String,
    notes: String,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(skip)]
    findings: Vec<Finding>,
}

impl Ticket {
    pub(crate) fn photo_count(&self) -> usize {
        self.photos.0.as_ref().map_or(0, Vec::len)
    }
}

#[derive(Serialize)]
struct Photo<'a> {
    id: Option<&'a Value>,
    name: Option<&'a Value>,
}

/// Only the id and the name of a photo leave the server, never where it is kept.
fn named<S: Serializer>(photos: &Stored<Option<Vec<Record>>>, to: S) -> Result<S::Ok, S::Error> {
    let all = photos.0.iter().flatten();
    to.collect_seq(all.map(|photo| Photo { id: photo.get("id"), name: photo.get("name") }))
}

#[derive(Serialize)]
struct Listed<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

fn missing() -> Stop {
    Stop::Forward("Python says what was not found")
}

pub(crate) struct Asked<'a> {
    page: PageQuery,
    from: Option<Date>,
    to: Option<Date>,
    narrow: [(&'static str, Option<&'a str>); 3],
    search: Option<&'a str>,
}

pub(crate) fn asked(ctx: &Ctx) -> Result<Asked<'_>, Stop> {
    let text = |name| ask::text(ctx, name, 0, 10_000).map(|text| text.filter(|text| !text.is_empty()));
    Ok(Asked {
        page: crate::paged(ctx, 100)?,
        from: ask::day(ctx, "date_from")?,
        to: ask::day(ctx, "date_to")?,
        narrow: [
            (" AND t.status = ", text("status")?),
            (" AND t.haulier_name = ", text("haulier")?),
            (" AND t.haul_type = ", text("haul_type")?),
        ],
        search: ask::text(ctx, "q", 0, 100)?.filter(|text| !text.is_empty()),
    })
}

impl Asked<'_> {
    fn narrow(&self, query: &mut QueryBuilder<Postgres>) {
        if let Some(from) = self.from {
            query.push(" AND t.ticket_date >= ").push_bind(from);
        }
        if let Some(to) = self.to {
            query.push(" AND t.ticket_date <= ").push_bind(to);
        }
        for (test, value) in self.narrow {
            if let Some(value) = value {
                query.push(test).push_bind(value.to_owned());
            }
        }
        if let Some(search) = self.search {
            let like = format!("%{}%", py_strip(search));
            query.push(" AND (t.ticket_number ILIKE ").push_bind(like.clone());
            query.push(" OR t.plate ILIKE ").push_bind(like.clone());
            query.push(" OR t.material_name ILIKE ").push_bind(like).push(")");
        }
    }
}

const ORDER: &str = " ORDER BY t.ticket_date DESC, t.created_at DESC, t.id";

pub(crate) async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let asked = asked(&ctx)?;
    let project = ctx.project()?;
    let mut counted =
        QueryBuilder::<Postgres>::new("SELECT count(*) FROM oe_haul_tickets_ticket t WHERE t.project_id = ");
    counted.push_bind(project);
    asked.narrow(&mut counted);
    let mut query = QueryBuilder::<Postgres>::new(select!("t.project_id = "));
    query.push_bind(project);
    asked.narrow(&mut query);
    query.push(ORDER).push(" LIMIT ").push_bind(asked.page.limit).push(" OFFSET ").push_bind(asked.page.offset);
    let total: i64 = counted.build_query_scalar().fetch_one(&ctx.pool).await.map_err(failed)?;
    let items: Vec<Ticket> = query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&Listed { items, total, offset: asked.page.offset, limit: asked.page.limit })
}

#[derive(sqlx::FromRow)]
struct Rules {
    mandatory_fields: Stored<Option<Vec<String>>>,
    max_gross_t: Option<Money>,
    capacity_tolerance_pct: i32,
}

pub(crate) async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let mut ticket: Ticket = sqlx::query_as(select!("t.id = $1"))
        .bind(ctx.id("ticket_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?
        .ok_or_else(missing)?;
    projects::check(&ctx.pool, &ticket.project_id.0, &user, Rule::Shared).await?;
    let rules: Option<Rules> = sqlx::query_as(
        "SELECT mandatory_fields::text AS mandatory_fields, max_gross_t, capacity_tolerance_pct \
           FROM oe_haul_tickets_settings WHERE project_id = $1",
    )
    .bind(&ticket.project_id.0)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let limits = rules.map_or(Limits { mandatory: Vec::new(), max_gross: None, tolerance_pct: 10 }, |rules| Limits {
        mandatory: rules.mandatory_fields.0.unwrap_or_default(),
        max_gross: rules.max_gross_t,
        tolerance_pct: rules.capacity_tolerance_pct,
    });
    let same: i64 = if ticket.ticket_number.is_empty() {
        0
    } else {
        sqlx::query_scalar(
            "SELECT count(*) FROM oe_haul_tickets_ticket WHERE project_id = $1 AND lower(haulier_name) = $2 \
               AND upper(ticket_number) = $3 AND id <> $4 AND status <> 'rejected'",
        )
        .bind(&ticket.project_id.0)
        .bind(ticket.haulier_name.to_lowercase())
        .bind(ticket.ticket_number.to_uppercase())
        .bind(&ticket.id.0)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?
    };
    ctx.state.runs_as_shipped("haul_tickets")?;
    ticket.findings = findings::of(&ticket, &limits, same)?;
    Reply::json(&ticket)
}

pub(crate) fn code(ctx: &Ctx) -> Result<&str, Stop> {
    ask::required(ask::text(ctx, "code", 0, 200)?)
}

#[derive(Serialize, sqlx::FromRow)]
struct Truck {
    haulier_name: String,
    haulier_party_id: Option<Id>,
    driver_name: String,
    truck_source: String,
    equipment_id: Option<Id>,
    vehicle_max_gross_t: Option<Money>,
    vehicle_capacity: Option<Money>,
    tare_t: Option<Money>,
    material_code: String,
    material_name: String,
    unit: String,
    haul_type: String,
    origin: String,
    origin_kind: String,
    destination: String,
    destination_kind: String,
    rate_basis: String,
    rate: Option<Money>,
    boq_position_id: Option<Id>,
    cost_code: String,
    po_id: Option<Id>,
}

#[derive(Serialize)]
struct Prefill {
    plate: String,
    #[serde(flatten)]
    last: Option<Truck>,
}

#[derive(Serialize)]
#[serde(tag = "kind", rename_all = "lowercase")]
enum Scanned {
    Ticket { ticket_id: String },
    Truck { prefill: Box<Prefill> },
}

/// A ticket's QR code opens the ticket, anything else is read as a truck card.
pub(crate) async fn scan(ctx: Ctx, _: Principal) -> Outcome {
    let text = py_strip(code(&ctx)?);
    let project = ctx.project()?;
    let token = text.rsplit('/').next().unwrap_or(text);
    if !token.is_empty() {
        let found: Option<Id> =
            sqlx::query_scalar("SELECT id FROM oe_haul_tickets_ticket WHERE qr_token = $1 AND project_id = $2")
                .bind(token)
                .bind(project)
                .fetch_optional(&ctx.pool)
                .await
                .map_err(failed)?;
        if let Some(id) = found {
            return Reply::json(&Scanned::Ticket { ticket_id: id.0 });
        }
    }
    let plate = py_strip(text.strip_prefix("TRUCK:").unwrap_or(text)).to_uppercase();
    let last: Option<Truck> = sqlx::query_as(
        "SELECT haulier_name, haulier_party_id, driver_name, truck_source, equipment_id, vehicle_max_gross_t, \
                vehicle_capacity, tare_t, material_code, material_name, unit, haul_type, origin, origin_kind, \
                destination, destination_kind, rate_basis, rate, boq_position_id, cost_code, po_id \
           FROM oe_haul_tickets_ticket WHERE project_id = $1 AND upper(plate) = $2 \
          ORDER BY created_at DESC LIMIT 1",
    )
    .bind(project)
    .bind(&plate)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&Scanned::Truck { prefill: Box::new(Prefill { plate, last }) })
}

#[derive(Serialize, sqlx::FromRow)]
struct Delivery {
    delivery_id: Id,
    supplier_name: String,
    window_start: String,
    window_end: String,
    vehicle_type: Option<String>,
    materials_desc: Option<String>,
    po_ref: Option<String>,
    direction: String,
    gross_weight_t: Option<Money>,
    transport_id: Option<Id>,
    ticketed: bool,
}

/// The deliveries booked for one day (UTC), with whether a ticket already names them.
pub(crate) async fn expected(ctx: Ctx, _: Principal) -> Outcome {
    let page = crate::paged(&ctx, 200)?;
    let day = ask::day(&ctx, "day")?.unwrap_or_else(|| OffsetDateTime::now_utc().date());
    let rows: Vec<Delivery> = sqlx::query_as(concat!(
        "SELECT b.id AS delivery_id, b.supplier_name, ",
        moment!("b.window_start"),
        " AS window_start, ",
        moment!("b.window_end"),
        " AS window_end, b.vehicle_type, b.materials_desc, b.po_ref, ",
        "COALESCE(NULLIF(b.direction, ''), 'inbound') AS direction, b.gross_weight_t, b.transport_id, ",
        "b.id IN (SELECT t.delivery_id FROM oe_haul_tickets_ticket t WHERE t.project_id = $1 ",
        "AND t.delivery_id IS NOT NULL) AS ticketed FROM oe_site_logistics_delivery b WHERE b.project_id = $1 ",
        "AND (b.window_start AT TIME ZONE 'UTC')::date = $2 AND b.status NOT IN ('cancelled', 'rejected') ",
        "ORDER BY b.window_start, b.id"
    ))
    .bind(ctx.project()?)
    .bind(day)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total = i64::try_from(rows.len()).map_err(|_| Stop::Forward("a list beyond counting"))?;
    let offset = usize::try_from(page.offset).unwrap_or(usize::MAX);
    let limit = usize::try_from(page.limit).unwrap_or(usize::MAX);
    let items = rows.into_iter().skip(offset).take(limit).collect();
    Reply::json(&Listed { items, total, offset: page.offset, limit: page.limit })
}

pub(crate) struct Grouping<'a> {
    by: &'a str,
    from: Option<Date>,
    to: Option<Date>,
    counted: bool,
}

pub(crate) fn grouping(ctx: &Ctx) -> Result<Grouping<'_>, Stop> {
    Ok(Grouping {
        by: ask::one_of(ctx, "group_by", &["day", "haulier", "material", "haul_type"])?.unwrap_or("day"),
        from: ask::day(ctx, "date_from")?,
        to: ask::day(ctx, "date_to")?,
        counted: ask::flag(ctx, "verified_only")?.unwrap_or(false),
    })
}

#[derive(sqlx::FromRow)]
struct Load {
    haulier_name: String,
    truck_source: String,
    material_code: String,
    material_name: String,
    haul_type: String,
    ticket_date: String,
    loads: i32,
    net_t: Option<Money>,
    volume_m3: Option<Money>,
    amount: Money,
}

#[derive(Serialize)]
struct Total {
    key: String,
    label: String,
    loads: i64,
    tonnes: Money,
    volume_m3: Money,
    amount: Money,
    tickets: i64,
}

impl Total {
    fn new(key: &str) -> Self {
        let zero = Money(Decimal::ZERO);
        Self {
            key: key.to_owned(),
            label: key.to_owned(),
            loads: 0,
            tonnes: zero,
            volume_m3: zero,
            amount: zero,
            tickets: 0,
        }
    }

    fn take(&mut self, loads: i64, tickets: i64, amounts: [Option<Money>; 3]) -> Result<(), Stop> {
        self.loads = self.loads.saturating_add(loads);
        self.tickets = self.tickets.saturating_add(tickets);
        for (into, more) in [&mut self.tonnes, &mut self.volume_m3, &mut self.amount].into_iter().zip(amounts) {
            if let Some(more) = more {
                into.0 = findings::add(into.0, more.0)?;
            }
        }
        Ok(())
    }
}

#[derive(Serialize)]
struct Summary<'a> {
    group_by: &'a str,
    rows: Vec<Total>,
    totals: Total,
}

pub(crate) async fn summary(ctx: Ctx, _: Principal) -> Outcome {
    let asked = grouping(&ctx)?;
    let mut query = QueryBuilder::<Postgres>::new(
        "SELECT t.haulier_name, t.truck_source, t.material_code, t.material_name, t.haul_type, \
                t.ticket_date::text AS ticket_date, t.loads, t.net_t, t.volume_m3, t.amount \
           FROM oe_haul_tickets_ticket t WHERE t.status <> 'rejected' AND t.project_id = ",
    );
    query.push_bind(ctx.project()?);
    if asked.counted {
        query.push(" AND t.status IN ('verified', 'invoiced')");
    }
    if let Some(from) = asked.from {
        query.push(" AND t.ticket_date >= ").push_bind(from);
    }
    if let Some(to) = asked.to {
        query.push(" AND t.ticket_date <= ").push_bind(to);
    }
    query.push(ORDER);
    let loads: Vec<Load> = query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut groups: BTreeMap<String, Total> = BTreeMap::new();
    let mut labels: HashMap<String, String> = HashMap::new();
    for load in loads {
        let (key, label) = match asked.by {
            "haulier" => {
                let own = if load.truck_source == "own" { "own" } else { "" };
                let key = if load.haulier_name.is_empty() { own.to_owned() } else { load.haulier_name };
                (key.clone(), key)
            }
            "material" => {
                let key = if load.material_code.is_empty() { load.material_name.clone() } else { load.material_code };
                let label = if load.material_name.is_empty() { key.clone() } else { load.material_name };
                (key, label)
            }
            "haul_type" => (load.haul_type.clone(), load.haul_type),
            _ => (load.ticket_date.clone(), load.ticket_date),
        };
        labels.insert(key.clone(), label);
        // Python adds `value or ZERO`, so a stored zero leaves the plain `0` as it was.
        let amounts = [load.net_t, load.volume_m3, Some(load.amount)].map(|more| more.filter(|more| !more.0.is_zero()));
        groups.entry(key.clone()).or_insert_with(|| Total::new(&key)).take(i64::from(load.loads), 1, amounts)?;
    }
    let mut totals = Total::new("total");
    let mut rows = Vec::with_capacity(groups.len());
    for (key, mut group) in groups {
        if let Some(label) = labels.remove(&key) {
            group.label = label;
        }
        let amounts = [Some(group.tonnes), Some(group.volume_m3), Some(group.amount)];
        totals.take(group.loads, group.tickets, amounts)?;
        rows.push(group);
    }
    Reply::json(&Summary { group_by: asked.by, rows, totals })
}
