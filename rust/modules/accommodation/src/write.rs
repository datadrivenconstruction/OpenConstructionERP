//! The writes no rule of the module looks at. Every other write runs the rules, which Python does.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, History, Money, Principal, Refusal, Reply, Stop, Written,
    body::{self, Fields, Input},
    stored::{Id, failed},
};
use serde::Serialize;
use sqlx::FromRow;

use crate::{OF_HOUSE_LOCKED, check};

fn missing(detail: &'static str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, detail).into()
}

fn removed(change: Change) -> Written {
    change.done(
        Reply::nothing(),
        History::Silent("Python writes no history for a removal"),
        Events::Silent("the module publishes none"),
    )
}

pub(crate) async fn delete_house(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("accommodation_id")?;
    let project: Option<String> = sqlx::query_scalar(OF_HOUSE_LOCKED).bind(row).fetch_optional(change.db()).await?;
    check(&ctx, &project.ok_or_else(|| missing("Accommodation not found"))?, &user).await?;
    sqlx::query(
        "UPDATE oe_accommodation_accommodation SET deleted_at = clock_timestamp(), updated_at = clock_timestamp() \
          WHERE id = $1",
    )
    .bind(row)
    .execute(change.db())
    .await?;
    Ok(removed(change))
}

pub(crate) async fn delete_charge(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("charge_id")?;
    let status: Option<String> =
        sqlx::query_scalar("SELECT status FROM oe_accommodation_charge WHERE id = $1 FOR UPDATE")
            .bind(row)
            .fetch_optional(change.db())
            .await?;
    let status = status.ok_or_else(|| missing("Charge not found"))?;
    let project: Option<String> = sqlx::query_scalar(
        "SELECT h.project_id FROM oe_accommodation_charge c JOIN oe_accommodation_booking b ON b.id = c.booking_id \
           JOIN oe_accommodation_room r ON r.id = b.room_id \
           JOIN oe_accommodation_accommodation h ON h.id = r.accommodation_id \
          WHERE c.id = $1 AND h.deleted_at IS NULL",
    )
    .bind(row)
    .fetch_optional(change.db())
    .await?;
    check(&ctx, &project.ok_or_else(|| missing("Accommodation not found"))?, &user).await?;
    if status == "paid" || status == "waived" {
        return Err(Stop::Forward("a settled charge, which Python names"));
    }
    sqlx::query("DELETE FROM oe_accommodation_charge WHERE id = $1").bind(row).execute(change.db()).await?;
    Ok(removed(change))
}

pub(crate) struct Occupant(String);

impl Input for Occupant {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let contact = fields.get("employee_contact_id", body::id)?.required()?;
        // Asked for and checked, but the choice of the room does not look at it.
        fields.get("start_date", body::day)?.required()?;
        Ok(Self(contact))
    }
}

#[derive(Serialize, FromRow)]
struct Suggestion {
    room_id: Id,
    room_label: String,
    accommodation_id: Id,
    accommodation_name: String,
    accommodation_kind: String,
    capacity: i32,
    base_rate: Money,
    base_rate_currency: String,
}

/// A POST that reads only: the stay is booked by another request.
pub(crate) async fn suggest(_: Ctx, user: Principal, new: Occupant, mut change: Change) -> Result<Written, Stop> {
    let owned: Option<bool> = sqlx::query_scalar(
        "SELECT coalesce(tenant_id = $2 OR (tenant_id IS NULL AND created_by = $2), false) \
           FROM oe_contacts_contact WHERE id = $1",
    )
    .bind(&new.0)
    .bind(&user.id)
    .fetch_optional(change.db())
    .await?;
    if !owned.is_some_and(|owned| owned || user.is_admin()) {
        return Err(missing("Employee contact not found"));
    }
    let room: Option<Suggestion> = sqlx::query_as(
        "SELECT r.id AS room_id, r.label AS room_label, h.id AS accommodation_id, h.name AS accommodation_name, \
                h.kind AS accommodation_kind, r.capacity, r.base_rate, r.base_rate_currency \
           FROM oe_accommodation_room r JOIN oe_accommodation_accommodation h ON h.id = r.accommodation_id \
          WHERE r.status = 'available' AND h.kind = 'worker_camp' AND h.deleted_at IS NULL \
            AND ($1 OR h.project_id IN (SELECT p.id FROM oe_projects_project p WHERE p.owner_id = $2)) \
          ORDER BY r.label LIMIT 1",
    )
    .bind(user.is_admin())
    .bind(&user.id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&room.ok_or_else(|| missing("No available room"))?)?;
    Ok(change.done(reply, History::Silent("nothing is changed"), Events::Silent("the module publishes none")))
}
