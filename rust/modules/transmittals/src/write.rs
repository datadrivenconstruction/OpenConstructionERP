//! Writes on transmittals that are not issued yet: recipients added and removed, and the whole one deleted.
//! Every refusal is left to Python to word.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Written,
    body::{id, text},
    moment, new_id, projects,
    stored::failed,
};

use crate::Recipient;

pub(crate) const SILENT: (History, Events) =
    (History::Silent("Python keeps none"), Events::Silent("and publishes no event"));
pub(crate) const ROOT: &str = "the handler checks the project of the transmittal";

pub(crate) fn routes(module: Module) -> Module {
    let update = Access::NoProject { permission: Some("transmittals.update"), reason: ROOT };
    let delete = Access::NoProject { permission: Some("transmittals.delete"), reason: ROOT };
    module
        .write_body(
            "add_recipient",
            Method::POST,
            "/api/v1/transmittals/{transmittal_id}/recipients/",
            update,
            State::On,
            add_recipient,
        )
        .write(
            "remove_recipient",
            Method::DELETE,
            "/api/v1/transmittals/{transmittal_id}/recipients/{recipient_id}",
            update,
            State::On,
            remove_recipient,
        )
        .write(
            "delete_transmittal",
            Method::DELETE,
            "/api/v1/transmittals/{transmittal_id}",
            delete,
            State::On,
            delete_transmittal,
        )
}

pub(crate) struct NewRecipient {
    pub organisation: Option<String>,
    pub user: Option<String>,
    pub name: Option<String>,
    pub email: Option<String>,
    pub action: Option<String>,
}

/// The text as Python cleans it, for characters that are certain to count as printable.
fn cleaned(value: Option<String>) -> Result<Option<String>, Stop> {
    let Some(value) = value else { return Ok(None) };
    if !value.chars().all(|c| c == ' ' || c.is_ascii_graphic() || c.is_alphabetic()) {
        return Err(Stop::Forward("a character Python may take out"));
    }
    let value = value.trim_matches(' ');
    Ok((!value.is_empty()).then(|| value.to_owned()))
}

impl NewRecipient {
    pub(crate) fn of(fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            organisation: fields.get("recipient_org_id", id)?.optional(),
            user: fields.get("recipient_user_id", id)?.optional(),
            name: cleaned(fields.get("recipient_name", text(0, 200))?.optional())?,
            email: cleaned(fields.get("recipient_email", text(0, 320))?.optional())?,
            action: cleaned(fields.get("action_required", text(0, 100))?.optional())?,
        })
    }
}

impl Input for NewRecipient {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Self::of(fields)
    }
}

/// The id of the transmittal in the path, locked, if the user may open its project, and whether it
/// has been issued.
async fn found<'c>(ctx: &'c Ctx, user: &Principal, change: &mut Change) -> Result<(&'c str, bool), Stop> {
    let id = ctx.id("transmittal_id")?;
    let row: Option<(String, bool)> =
        sqlx::query_as("SELECT project_id, is_locked FROM oe_transmittals_transmittal WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, locked) = row.ok_or(Stop::Forward("no such transmittal"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok((id, locked))
}

pub(crate) async fn unlocked<'c>(ctx: &'c Ctx, user: &Principal, change: &mut Change) -> Result<&'c str, Stop> {
    let (id, locked) = found(ctx, user, change).await?;
    if locked { Err(Stop::Forward("an issued transmittal")) } else { Ok(id) }
}

async fn add_recipient(ctx: Ctx, user: Principal, new: NewRecipient, mut change: Change) -> Result<Written, Stop> {
    let transmittal = unlocked(&ctx, &user, &mut change).await?;
    let row: Recipient = sqlx::query_as(concat!(
        "INSERT INTO oe_transmittals_recipient AS t \
         (id, created_at, updated_at, transmittal_id, recipient_org_id, recipient_user_id, recipient_name, \
          recipient_email, action_required) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7 FROM clock_timestamp() now \
         RETURNING t.id, t.transmittal_id, t.recipient_org_id, t.recipient_user_id, t.recipient_name, \
          t.recipient_email, t.action_required, ",
        moment!("t.acknowledged_at"),
        " AS acknowledged_at, t.response, ",
        moment!("t.responded_at"),
        " AS responded_at, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at"
    ))
    .bind(new_id())
    .bind(transmittal)
    .bind(&new.organisation)
    .bind(&new.user)
    .bind(&new.name)
    .bind(&new.email)
    .bind(&new.action)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

async fn remove_recipient(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let transmittal = unlocked(&ctx, &user, &mut change).await?;
    let done = sqlx::query("DELETE FROM oe_transmittals_recipient WHERE id = $1 AND transmittal_id = $2")
        .bind(ctx.id("recipient_id")?)
        .bind(transmittal)
        .execute(change.db())
        .await?;
    if done.rows_affected() == 0 {
        return Err(Stop::Forward("no such recipient on this transmittal"));
    }
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}

async fn delete_transmittal(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let transmittal = unlocked(&ctx, &user, &mut change).await?;
    for sql in [
        "DELETE FROM oe_transmittals_recipient WHERE transmittal_id = $1",
        "DELETE FROM oe_transmittals_item WHERE transmittal_id = $1",
        "DELETE FROM oe_transmittals_transmittal WHERE id = $1",
    ] {
        sqlx::query(sql).bind(transmittal).execute(change.db()).await?;
    }
    Ok(change.done(Reply::nothing(), SILENT.0, SILENT.1))
}
