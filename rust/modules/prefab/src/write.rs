//! Editing a unit and its cost links, and taking it away with its production events. Python publishes
//! nothing for these and keeps no history.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{day, id, list, one_of, stripped},
    json::dumps,
    projects,
};
use serde_json::json;

use super::{ONE, Row, UNIT_TYPES, Unit};

/// The unit's project and reference, the unit locked, if the caller may open the project.
async fn locked(ctx: &Ctx, user: &Principal, change: &mut Change, unit: &str) -> Result<(String, String), Stop> {
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, ref FROM oe_prefab_unit WHERE id = $1 FOR UPDATE")
            .bind(unit)
            .fetch_optional(change.db())
            .await?;
    let found = found.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Prefab unit not found"))?;
    projects::check(&ctx.pool, &found.0, user, Rule::Shared).await?;
    Ok(found)
}

/// The unit as it now stands.
async fn answered(mut change: Change, unit: &str) -> Result<Written, Stop> {
    let row: Row = sqlx::query_as(ONE).bind(unit).fetch_one(change.db()).await?;
    let reply = Reply::json(&Unit::new(row)?)?;
    Ok(change.done(
        reply,
        History::Silent("Python writes no history for a unit"),
        Events::Silent("Python publishes nothing"),
    ))
}

pub(crate) struct Changes {
    r#ref: Option<String>,
    unit_type: Option<String>,
    /// `Some(None)` empties the field, here and below.
    target: Option<Option<String>>,
    drawing: Option<Option<String>>,
    elements: Option<Option<Vec<String>>>,
    element: Option<Option<String>>,
    notes: Option<Option<String>>,
}

impl Input for Changes {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // The reference and the type cannot be emptied: Python fails on a null for them.
        let needed = |sent: Option<Option<String>>| match sent {
            Some(None) => Err(Stop::Forward("a column that takes no null")),
            sent => Ok(sent.flatten()),
        };
        let date = |value: &serde_json::Value| day(value).and(value.as_str()).map(str::to_owned);
        Ok(Self {
            r#ref: needed(fields.get("ref", stripped(1, 120))?.sent())?,
            unit_type: needed(fields.get("unit_type", one_of(&UNIT_TYPES))?.sent())?,
            target: fields.get("target_install_date", date)?.sent(),
            drawing: fields.get("drawing_ref", stripped(0, 255))?.sent(),
            elements: fields.get("bim_element_ids", list(0, usize::MAX, stripped(0, usize::MAX)))?.sent(),
            element: fields.get("element_ref", stripped(0, 120))?.sent(),
            notes: fields.get("notes", stripped(0, usize::MAX))?.sent(),
        })
    }
}

impl Changes {
    const fn is_empty(&self) -> bool {
        self.r#ref.is_none()
            && self.unit_type.is_none()
            && self.target.is_none()
            && self.drawing.is_none()
            && self.elements.is_none()
            && self.element.is_none()
            && self.notes.is_none()
    }
}

pub(crate) async fn update_unit(
    ctx: Ctx,
    user: Principal,
    changes: Changes,
    mut change: Change,
) -> Result<Written, Stop> {
    const STORE: &str = "\
        UPDATE oe_prefab_unit SET ref = COALESCE($2, ref), unit_type = COALESCE($3, unit_type), \
               target_install_date = CASE WHEN $4 THEN $5::text::date ELSE target_install_date END, \
               drawing_ref = CASE WHEN $6 THEN $7 ELSE drawing_ref END, \
               bim_element_ids = CASE WHEN $8 THEN $9 ELSE bim_element_ids::text END::json, \
               element_ref = CASE WHEN $10 THEN $11 ELSE element_ref END, \
               notes = CASE WHEN $12 THEN $13 ELSE notes END, updated_at = clock_timestamp() \
         WHERE id = $1";
    let unit = ctx.id("unit_id")?;
    let (project, held) = locked(&ctx, &user, &mut change, unit).await?;
    if changes.is_empty() {
        return answered(change, unit).await;
    }
    if let Some(wanted) = changes.r#ref.as_deref().filter(|wanted| *wanted != held) {
        let taken: bool = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_prefab_unit WHERE project_id = $1 AND ref = $2 AND id <> $3)",
        )
        .bind(&project)
        .bind(wanted)
        .bind(unit)
        .fetch_one(change.db())
        .await?;
        if taken {
            let detail = format!("Unit ref '{wanted}' already exists in this project");
            return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
        }
    }
    // An emptied list is stored as the JSON `null` SQLAlchemy writes.
    let elements = changes.elements.as_ref().map(|sent| dumps(&json!(sent)));
    sqlx::query(STORE)
        .bind(unit)
        .bind(&changes.r#ref)
        .bind(&changes.unit_type)
        .bind(changes.target.is_some())
        .bind(changes.target.flatten())
        .bind(changes.drawing.is_some())
        .bind(changes.drawing.flatten())
        .bind(elements.is_some())
        .bind(elements)
        .bind(changes.element.is_some())
        .bind(changes.element.flatten())
        .bind(changes.notes.is_some())
        .bind(changes.notes.flatten())
        .execute(change.db())
        .await?;
    answered(change, unit).await
}

pub(crate) struct Links {
    position: Option<Option<String>>,
    assembly: Option<Option<String>>,
}

impl Input for Links {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            position: fields.get("boq_position_id", id)?.sent(),
            assembly: fields.get("assembly_id", id)?.sent(),
        })
    }
}

pub(crate) async fn link_unit(ctx: Ctx, user: Principal, links: Links, mut change: Change) -> Result<Written, Stop> {
    let unit = ctx.id("unit_id")?;
    let (project, _) = locked(&ctx, &user, &mut change, unit).await?;
    let refused = |status, detail: &str| Stop::from(Refusal::new(status, detail));
    if let Some(Some(position)) = &links.position {
        let theirs: Option<String> = sqlx::query_scalar(
            "SELECT b.project_id FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id WHERE p.id = $1",
        )
        .bind(position)
        .fetch_optional(change.db())
        .await?;
        let theirs = theirs.ok_or_else(|| refused(StatusCode::NOT_FOUND, "BOQ position not found"))?;
        if theirs != project {
            return Err(refused(StatusCode::BAD_REQUEST, "BOQ position belongs to a different project"));
        }
    }
    if let Some(Some(assembly)) = &links.assembly {
        let theirs: Option<Option<String>> =
            sqlx::query_scalar("SELECT project_id FROM oe_assemblies_assembly WHERE id = $1")
                .bind(assembly)
                .fetch_optional(change.db())
                .await?;
        let theirs = theirs.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Assembly not found"))?;
        if theirs.is_some_and(|theirs| theirs != project) {
            return Err(refused(StatusCode::BAD_REQUEST, "Assembly belongs to a different project"));
        }
    }
    if links.position.is_some() || links.assembly.is_some() {
        sqlx::query(
            "UPDATE oe_prefab_unit SET boq_position_id = CASE WHEN $2 THEN $3 ELSE boq_position_id END, \
             assembly_id = CASE WHEN $4 THEN $5 ELSE assembly_id END, updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(unit)
        .bind(links.position.is_some())
        .bind(links.position.flatten())
        .bind(links.assembly.is_some())
        .bind(links.assembly.flatten())
        .execute(change.db())
        .await?;
    }
    answered(change, unit).await
}

pub(crate) async fn delete_unit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let unit = ctx.id("unit_id")?;
    locked(&ctx, &user, &mut change, unit).await?;
    // The events go with it by the cascade of their table.
    sqlx::query("DELETE FROM oe_prefab_unit WHERE id = $1").bind(unit).execute(change.db()).await?;
    Ok(change.done(
        Reply::nothing(),
        History::Silent("Python writes no history for a unit"),
        Events::Silent("Python publishes nothing"),
    ))
}
