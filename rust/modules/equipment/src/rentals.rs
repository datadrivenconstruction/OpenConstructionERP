//! Hiring a machine to a project and taking it back.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Outcome, Principal, Reply, Rule, State, Stop, Written,
    body::{decimal, id, one_of, stripped},
    new_id,
    num::Num,
    projects,
    stored::failed,
    text::day,
};
use serde_json::{Value, json};

use crate::{
    RENTAL, Rental, catalogues,
    work::{announce, event},
    write::{conflict, iso, missing},
};

pub(crate) fn routes(module: Module) -> Module {
    let assign = |reason| Access::NoProject { permission: Some("equipment.assign"), reason };
    let create = "/api/v1/equipment/rentals/";
    let back = "/api/v1/equipment/rentals/{rental_id}/return";
    module
        .write_body(
            "create_rental",
            Method::POST,
            create,
            assign("the handler checks the project of the body"),
            State::On,
            hire,
        )
        .write(
            "return_rental",
            Method::POST,
            back,
            assign("the handler checks the project of the rental"),
            State::On,
            give_back,
        )
}

fn money(value: &Value) -> Option<Num> {
    decimal(18, 4)(value)
}

pub struct NewRental {
    equipment: String,
    project: String,
    start: String,
    end: Option<String>,
    per_day: Num,
    per_hour: Num,
    currency: String,
    reason: Option<String>,
}

impl Input for NewRental {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let new = Self {
            equipment: fields.get("equipment_id", id)?.required()?,
            project: fields.get("project_id", id)?.required()?,
            start: fields.get("start_date", iso)?.required()?,
            end: fields.get("end_date", iso)?.optional(),
            per_day: fields.get("internal_rate_per_day", money)?.or(Num::ZERO)?,
            per_hour: fields.get("internal_rate_per_hour", money)?.or(Num::ZERO)?,
            currency: fields.get("currency", stripped(0, 3))?.or(String::new())?,
            reason: fields.get("override_reason", stripped(0, 500))?.optional(),
        };
        // Checked and not used: a new rental is active.
        fields.get("status", one_of(&["active", "returned"]))?.or("active".to_owned())?;
        Ok(new)
    }
}

/// Out of service, or an inspection type whose latest certificate has run out.
const BLOCKED: &str = "SELECT NOT EXISTS (SELECT 1 FROM oe_equipment_equipment WHERE id = $1 AND status = 'active') \
    OR EXISTS (SELECT 1 FROM oe_equipment_inspection WHERE equipment_id = $1 \
    GROUP BY inspection_type HAVING max(valid_until COLLATE \"C\") < to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD'))";

async fn hire(ctx: Ctx, user: Principal, new: NewRental, mut change: Change) -> Result<Written, Stop> {
    projects::check(&ctx.pool, &new.project, &user, Rule::Shared).await?;
    let machine = &new.equipment;
    let blocked: bool = sqlx::query_scalar(BLOCKED).bind(machine).fetch_one(change.db()).await?;
    if blocked {
        return Err(conflict(format!(
            "Equipment {machine} is blocked from assignment (status != active or inspection expired)"
        )));
    }
    if let Some(end) = &new.end
        && *end < new.start
    {
        return Err(conflict(format!("Rental end_date {end} is before start_date {}", new.start)));
    }
    // Where the rate came from, when the machine is linked to a catalogue.
    let defaults = catalogues::defaults(&ctx, machine).await?;
    let mut metadata = json!({});
    if let Some(item) = &defaults.item_id {
        let overridden = match defaults.hourly_rate {
            Some(rate) => new.per_hour.compare(rate)?.is_ne(),
            None => false,
        };
        let mut source = json!({
            "item_id": item.0,
            "catalogue": defaults.catalogue_name,
            "catalogue_hourly_rate": defaults.hourly_rate.map(|rate| rate.to_string()),
            "overridden": overridden,
        });
        if overridden && let Some(reason) = new.reason.as_ref().filter(|r| !r.is_empty()) {
            source["reason"] = json!(reason);
        }
        metadata["rate_source"] = source;
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_equipment_rental (id, created_at, updated_at, equipment_id, project_id, start_date, end_date, \
         internal_rate_per_day, internal_rate_per_hour, currency, status, metadata) VALUES ($1, clock_timestamp(), \
         clock_timestamp(), $2, $3, $4, $5, $6::numeric, $7::numeric, $8, 'active', $9::json)",
    )
    .bind(&id)
    .bind(machine)
    .bind(&new.project)
    .bind(&new.start)
    .bind(&new.end)
    .bind(new.per_day.to_string())
    .bind(new.per_hour.to_string())
    .bind(&new.currency)
    .bind(metadata.to_string())
    .execute(change.db())
    .await?;
    let rental: Rental = sqlx::query_as(RENTAL).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let mut reply = serde_json::to_value(&rental).map_err(|_| Stop::Forward("a rental that JSON cannot hold"))?;
    // Python answers with the rates as they were sent, not as the column holds them.
    reply["internal_rate_per_day"] = json!(new.per_day.to_string());
    reply["internal_rate_per_hour"] = json!(new.per_hour.to_string());
    let assigned = event(
        "equipment.assigned",
        machine,
        json!({
            "equipment_id": machine,
            "project_id": new.project,
            "rental_id": id,
            "start_date": new.start,
            "internal_rate_per_day": new.per_day.to_string(),
            "internal_rate_per_hour": new.per_hour.to_string(),
        }),
    );
    announce(change, Reply::json(&reply)?.created(), vec![assigned])
}

#[derive(sqlx::FromRow)]
struct Out {
    id: String,
    project_id: String,
    equipment_id: String,
    start_date: Option<String>,
    status: String,
    per_day: String,
    per_hour: String,
    currency: String,
    telematics: bool,
    hours: bool,
}

const OUT: &str = "SELECT id, project_id, equipment_id, start_date, status, internal_rate_per_day::text AS per_day, \
    internal_rate_per_hour::text AS per_hour, currency, \
    COALESCE(metadata->>'billing_mode' = 'telematics', false) AS telematics, \
    COALESCE(metadata->>'hours_logged' IS NOT NULL, false) AS hours \
    FROM oe_equipment_rental WHERE id = $1 FOR UPDATE";

/// A stored rate as `str(rate or 0)` writes it.
fn rate(text: &str) -> Result<(Num, String), Stop> {
    let number = Num::read(text)?.ok_or(Stop::Forward("a rate of another shape"))?;
    Ok((number, if number.is_zero() { "0".to_owned() } else { text.to_owned() }))
}

async fn give_back(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let asked = match ctx.query("end_date") {
        None => None,
        Some(text) => Some(day(text).ok_or(Stop::Forward("a day Python may read otherwise"))?),
    };
    let out: Option<Out> =
        sqlx::query_as(OUT).bind(ctx.id("rental_id")?).fetch_optional(change.db()).await.map_err(failed)?;
    let out = out.ok_or_else(|| missing("Rental not found"))?;
    projects::check(&ctx.pool, &out.project_id, &user, Rule::Shared).await?;
    if out.status == "returned" {
        return Err(conflict("Rental has already been returned".to_owned()));
    }
    if out.hours {
        return Err(Stop::Forward("a rental billed by logged hours"));
    }
    let end = asked.unwrap_or_else(|| time::OffsetDateTime::now_utc().date());
    let end_text = end.to_string();
    let start = out.start_date.clone().unwrap_or_default();
    if !start.is_empty() && end_text < start {
        return Err(conflict(format!("Return date {end_text} is before the rental start date {start}")));
    }
    let from = day(&start).ok_or(Stop::Forward("a start that Python reads its own way"))?;
    let (per_day, per_day_text) = rate(&out.per_day)?;
    let (_, per_hour_text) = rate(&out.per_hour)?;
    let amount = if out.telematics || !per_day.is_positive() {
        Num::ZERO
    } else {
        Num::new(u128::try_from((end - from).whole_days() + 1).unwrap_or(0), 0).times(per_day)?
    };
    sqlx::query(
        "UPDATE oe_equipment_rental SET status = 'returned', end_date = $2, billing_calculated_at = \
         to_char(clock_timestamp() AT TIME ZONE 'utc', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&out.id)
    .bind(&end_text)
    .execute(change.db())
    .await?;
    let rental: Rental = sqlx::query_as(RENTAL).bind(&out.id).fetch_one(change.db()).await.map_err(failed)?;
    let mut events = Vec::new();
    if amount.is_positive() {
        events.push(event(
            "equipment.rental_returned",
            &out.equipment_id,
            json!({
                "rental_id": out.id,
                "project_id": out.project_id,
                "equipment_id": out.equipment_id,
                "start_date": start,
                "end_date": end_text,
                "internal_rate_per_day": per_day_text,
                "internal_rate_per_hour": per_hour_text,
                "billing_amount": amount.to_string(),
                "billing_type": "daily",
                "currency": out.currency,
            }),
        ));
    }
    announce(change, Reply::json(&rental)?, events)
}
