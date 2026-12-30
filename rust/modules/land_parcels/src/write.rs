//! Changes of the parties of a project, the removal of a right and the tolerances of the checks.
//!
//! Python records each of them in its audit log, which mirrors the row into the activity log. No
//! event is published. Every refusal is left to Python.

use oe_core::{
    Activity, Change, Ctx, Events, Fields, History, Input, Principal, Reply, Rule, Stop, Update, Written,
    body::{amount, decimal, one_of, text},
    json, new_id,
    num::Num,
    projects,
    stored::{Id, failed},
};
use serde_json::{Map, Value, json};

use crate::{Party, Tolerances, tolerances};

const MISSING: Stop = Stop::Forward("Python words this refusal");

/// One row of the audit log, and the activity that Python mirrors it into.
async fn audited(
    change: &mut Change,
    user: &Principal,
    action: &'static str,
    entity_type: &'static str,
    entity_id: &str,
    details: Value,
) -> Result<Activity, Stop> {
    sqlx::query(
        "INSERT INTO oe_core_audit_log (id, action, entity_type, entity_id, user_id, details, created_at, \
         updated_at) SELECT $1, $2, $3, $4, $5, $6::text::json, t, t FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(action)
    .bind(entity_type)
    .bind(entity_id)
    .bind(&user.id)
    .bind(json::dumps(&details))
    .execute(change.db())
    .await?;
    let metadata = match details {
        Value::Object(fields) => fields,
        _ => Map::new(),
    };
    Ok(Activity {
        entity_type,
        entity_id: entity_id.to_owned(),
        action,
        module: Some("audit_legacy_shim"),
        metadata,
    })
}

fn done(change: Change, reply: Reply, row: Activity) -> Written {
    change.done(reply, History::Rows(vec![row]), Events::Silent("Python publishes no event"))
}

/// `PartyIn`. A change writes all of it, with the defaults for what was not sent.
pub(crate) struct PartyBody {
    name: String,
    kind: String,
    reference: String,
    note: String,
}

impl Input for PartyBody {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            name: fields.get("name", text(1, 255))?.required()?,
            kind: fields
                .get("kind", one_of(&["person", "organisation", "public"]))?
                .or("person".to_owned())?,
            reference: fields.get("reference", text(0, 255))?.or(String::new())?,
            note: fields.get("note", text(0, 4000))?.or(String::new())?,
        })
    }
}

pub(crate) async fn create_party(
    ctx: Ctx,
    user: Principal,
    new: PartyBody,
    mut change: Change,
) -> Result<Written, Stop> {
    let party = Party {
        name: new.name,
        kind: new.kind,
        reference: new.reference,
        note: new.note,
        id: Id(new_id()),
    };
    sqlx::query(
        "INSERT INTO oe_land_party (id, project_id, name, kind, reference, note, created_at, updated_at) \
         SELECT $1, $2, $3, $4, $5, $6, t, t FROM clock_timestamp() t",
    )
    .bind(&party.id.0)
    .bind(ctx.project()?)
    .bind(&party.name)
    .bind(&party.kind)
    .bind(&party.reference)
    .bind(&party.note)
    .execute(change.db())
    .await?;
    let row = audited(&mut change, &user, "create", "land_party", &party.id.0, json!({ "name": party.name })).await?;
    let reply = Reply::json(&party)?.created();
    Ok(done(change, reply, row))
}

/// The party in the path, locked, of a project the caller can reach.
async fn party(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Party, Stop> {
    let party_id = ctx.id("party_id")?;
    let project: Option<Id> = sqlx::query_scalar("SELECT project_id FROM oe_land_party WHERE id = $1 FOR UPDATE")
        .bind(party_id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let project = project.ok_or(MISSING)?;
    projects::check(&ctx.pool, &project.0, user, Rule::Shared).await.map_err(|_| MISSING)?;
    sqlx::query_as("SELECT name, kind, reference, note, id FROM oe_land_party WHERE id = $1")
        .bind(party_id)
        .fetch_one(change.db())
        .await
        .map_err(failed)
}

pub(crate) async fn update_party(
    ctx: Ctx,
    user: Principal,
    new: PartyBody,
    mut change: Change,
) -> Result<Written, Stop> {
    let mut party = party(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_land_party");
    update.set("name", &party.name, new.name.clone());
    update.set("kind", &party.kind, new.kind.clone());
    update.set("reference", &party.reference, new.reference.clone());
    update.set("note", &party.note, new.note.clone());
    update.run(&party.id.0, change.db()).await?;
    (party.name, party.kind, party.reference, party.note) = (new.name, new.kind, new.reference, new.note);
    let row = audited(&mut change, &user, "update", "land_party", &party.id.0, json!({ "name": party.name })).await?;
    let reply = Reply::json(&party)?;
    Ok(done(change, reply, row))
}

pub(crate) async fn delete_party(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let party = party(&ctx, &user, &mut change).await?;
    let row = audited(&mut change, &user, "delete", "land_party", &party.id.0, json!({ "name": party.name })).await?;
    // The database takes the party off the rights that name it.
    sqlx::query("DELETE FROM oe_land_party WHERE id = $1").bind(&party.id.0).execute(change.db()).await?;
    Ok(done(change, Reply::empty(), row))
}

pub(crate) async fn delete_right(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let right_id = ctx.id("right_id")?.to_owned();
    let found: Option<(Id, String, Id)> =
        sqlx::query_as("SELECT project_id, kind, parcel_id FROM oe_land_right WHERE id = $1 FOR UPDATE")
            .bind(&right_id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let (project, kind, parcel) = found.ok_or(MISSING)?;
    projects::check(&ctx.pool, &project.0, &user, Rule::Shared).await.map_err(|_| MISSING)?;
    let details = json!({ "kind": kind, "parcel_id": parcel.0 });
    let row = audited(&mut change, &user, "delete", "land_right", &right_id, details).await?;
    sqlx::query("DELETE FROM oe_land_right WHERE id = $1").bind(&right_id).execute(change.db()).await?;
    Ok(done(change, Reply::empty(), row))
}

/// A tolerance from 0 to `most`, rounded to three places.
fn tolerance(most: u128, digits: u32) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        let sent = amount(value)?;
        let inside = !sent.is_negative() && sent.compare(Num::new(most, 0)).is_ok_and(std::cmp::Ordering::is_le);
        inside.then(|| decimal(digits, 3)(value)).flatten()
    }
}

/// `SettingsIn`.
pub(crate) struct Settings {
    area: String,
    gap: String,
}

impl Input for Settings {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            area: fields.get("area_tolerance_pct", tolerance(100, 6))?.required()?.to_string(),
            gap: fields.get("gap_tolerance_m", tolerance(10, 8))?.required()?.to_string(),
        })
    }
}

pub(crate) async fn put_settings(ctx: Ctx, user: Principal, new: Settings, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let found: Option<Id> =
        sqlx::query_scalar("SELECT id FROM oe_land_parcel_settings WHERE project_id = $1 FOR UPDATE")
            .bind(&project)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let old: Tolerances = tolerances(&mut *change.db(), &project).await?;
    if found.is_some() {
        sqlx::query(
            "UPDATE oe_land_parcel_settings SET area_tolerance_pct = $2::text::numeric, \
             gap_tolerance_m = $3::text::numeric, updated_at = clock_timestamp() WHERE project_id = $1 \
             AND (area_tolerance_pct <> $2::text::numeric OR gap_tolerance_m <> $3::text::numeric)",
        )
        .bind(&project)
        .bind(&new.area)
        .bind(&new.gap)
        .execute(change.db())
        .await?;
    } else {
        let added = sqlx::query(
            "INSERT INTO oe_land_parcel_settings (id, project_id, area_tolerance_pct, gap_tolerance_m, created_at, \
             updated_at) SELECT $1, $2, $3::text::numeric, $4::text::numeric, t, t FROM clock_timestamp() t \
             ON CONFLICT DO NOTHING",
        )
        .bind(new_id())
        .bind(&project)
        .bind(&new.area)
        .bind(&new.gap)
        .execute(change.db())
        .await?;
        if added.rows_affected() == 0 {
            return Err(Stop::Forward("another request made the settings"));
        }
    }
    let now: Tolerances = tolerances(&mut *change.db(), &project).await?;
    let details = json!({ "old": old, "new": now });
    let row = audited(&mut change, &user, "update", "land_parcel_settings", &project, details).await?;
    let reply = Reply::json(&now)?;
    Ok(done(change, reply, row))
}
