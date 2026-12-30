//! Recipients added to and files taken off a transmittal that is still a draft. Every refusal is
//! left to Python to word.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Rule, Stop, Written,
    body::stripped,
    new_id, projects,
    stored::{Id, failed},
};
use serde::Serialize;

const SILENT: (History, Events) = (History::Silent("Python keeps none"), Events::Silent("and publishes no event"));

pub struct New {
    email: String,
    name: Option<String>,
    role: Option<String>,
}

/// An address that pydantic is certain to accept and that Python stores as its lower case.
fn simple_email(text: &str) -> Option<String> {
    let email = text.to_ascii_lowercase();
    let (local, domain) = email.split_once('@')?;
    let dotted = |part: &str, more: &str| {
        part.split('.').all(|label| {
            !label.is_empty() && label.bytes().all(|b| b.is_ascii_alphanumeric() || more.as_bytes().contains(&b))
        })
    };
    let top = domain.rsplit_once('.')?.1;
    let special = ["arpa", "invalid", "local", "localhost", "onion", "test"].contains(&top);
    let labels = domain.split('.').all(|label| !label.starts_with('-') && !label.ends_with('-') && label.len() < 64);
    let dashes = domain.split('.').any(|label| label.get(2..4) == Some("--"));
    let sure = text.is_ascii()
        && local.len() <= 64
        && email.len() <= 254
        && dotted(local, "_+-")
        && dotted(domain, "-")
        && labels
        && !dashes
        && !special
        && top.len() >= 2
        && top.bytes().all(|b| b.is_ascii_alphabetic());
    sure.then_some(email)
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let email = fields.get("email", stripped(1, 254))?.required()?;
        Ok(Self {
            email: simple_email(&email).ok_or(Stop::Forward("an address Python has to judge"))?,
            name: fields.get("display_name", stripped(0, 128))?.optional(),
            role: fields.get("role", stripped(0, 32))?.optional(),
        })
    }
}

#[derive(Serialize, sqlx::FromRow)]
struct Recipient {
    id: Id,
    transmittal_id: Id,
    email: String,
    display_name: Option<String>,
    role: Option<String>,
    acknowledged_at: Option<String>,
    #[sqlx(skip)]
    acknowledge_token: Option<String>,
}

macro_rules! recipient {
    () => {
        concat!(
            "t.id, t.transmittal_id, t.email, t.display_name, t.role, ",
            oe_core::moment!("t.acknowledged_at"),
            " AS acknowledged_at"
        )
    };
}

/// The status of the transmittal in the path, locked, if the user may open its project.
async fn status(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<String, Stop> {
    let row: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_file_transmittal WHERE id = $1 FOR UPDATE")
            .bind(ctx.id("transmittal_id")?)
            .fetch_optional(change.db())
            .await?;
    let (project, status) = row.ok_or(Stop::Forward("no such transmittal"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    Ok(status)
}

fn draft(status: &str) -> Result<(), Stop> {
    if status == "draft" { Ok(()) } else { Err(Stop::Forward("a transmittal that has gone out")) }
}

pub async fn add_recipient(ctx: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    draft(&status(&ctx, &user, &mut change).await?)?;
    let transmittal = ctx.id("transmittal_id")?;
    let listed: Vec<(String, String)> =
        sqlx::query_as("SELECT id, email FROM oe_file_transmittal_recipient WHERE transmittal_id = $1")
            .bind(transmittal)
            .fetch_all(change.db())
            .await?;
    let there = listed.into_iter().find(|(_, email)| email.to_lowercase() == new.email);
    let row: Recipient = if let Some((id, _)) = there {
        sqlx::query_as(concat!("SELECT ", recipient!(), " FROM oe_file_transmittal_recipient t WHERE t.id = $1"))
            .bind(id)
            .fetch_one(change.db())
            .await
            .map_err(failed)?
    } else {
        sqlx::query_as(concat!(
            "INSERT INTO oe_file_transmittal_recipient AS t \
             (id, created_at, updated_at, transmittal_id, email, display_name, role) \
             SELECT $1, now, now, $2, $3, $4, $5 FROM clock_timestamp() now RETURNING ",
            recipient!()
        ))
        .bind(new_id())
        .bind(transmittal)
        .bind(&new.email)
        .bind(&new.name)
        .bind(&new.role)
        .fetch_one(change.db())
        .await
        .map_err(failed)?
    };
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

pub async fn remove_item(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    draft(&status(&ctx, &user, &mut change).await?)?;
    let done = sqlx::query("DELETE FROM oe_file_transmittal_item WHERE id = $1 AND transmittal_id = $2")
        .bind(ctx.id("item_id")?)
        .bind(ctx.id("transmittal_id")?)
        .execute(change.db())
        .await?;
    if done.rows_affected() == 0 {
        return Err(Stop::Forward("no such item on this transmittal"));
    }
    Ok(change.done(Reply::empty(), SILENT.0, SILENT.1))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_plain_addresses() {
        assert_eq!(simple_email("A.b+c@Example.COM").as_deref(), Some("a.b+c@example.com"));
        for other in ["a", "a@b", "a..b@c.de", ".a@c.de", "a@c.local", "a@-c.de", "ü@c.de", "a@c.d3", "a b@c.de"] {
            assert_eq!(simple_email(other), None, "{other}");
        }
    }
}
