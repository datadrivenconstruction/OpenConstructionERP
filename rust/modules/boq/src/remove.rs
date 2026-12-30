//! A layout, a template, a draft rate card, a snapshot and a quantity link are removed.

use http::StatusCode;
use oe_core::{Change, Ctx, Principal, Refusal, Reply, Stop, Written, text::is_id};

use crate::{access, write::done};

fn missing(detail: &'static str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, detail).into()
}

/// Only the owner of a layout may remove it.
pub(crate) async fn layout(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let gone = sqlx::query("DELETE FROM oe_boq_layout WHERE id = $1 AND owner_id = $2")
        .bind(ctx.id("layout_id")?)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(Stop::Forward("Python translates this refusal"));
    }
    done(change, Reply::nothing())
}

pub(crate) async fn template(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.word("template_id")?;
    // A built-in template has a name for an id, and Python reads other spellings of an id.
    if !is_id(id) {
        return Err(Stop::Forward("not the id of an own template"));
    }
    let gone = sqlx::query("DELETE FROM oe_boq_template WHERE id = $1 AND owner_id = $2")
        .bind(id)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(missing("Template not found"));
    }
    done(change, Reply::nothing())
}

/// A card that was reviewed stays.
pub(crate) async fn rate_card(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let gone = sqlx::query("DELETE FROM oe_boq_rate_card WHERE id = $1 AND status = 'draft'")
        .bind(ctx.id("card_id")?)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(Stop::Forward("Python translates both refusals"));
    }
    done(change, Reply::nothing())
}

pub(crate) async fn snapshot(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let bill = access::bill(&ctx, &user).await?;
    let id = ctx.id("snapshot_id")?;
    let found: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_boq_snapshot WHERE id = $1 AND boq_id = $2 FOR UPDATE")
            .bind(id)
            .bind(bill)
            .fetch_optional(change.db())
            .await?;
    if found.is_none() {
        return Err(missing("Snapshot not found"));
    }
    let based_on: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_boq_branch WHERE base_snapshot_id = $1 AND status = 'open')",
    )
    .bind(id)
    .fetch_one(change.db())
    .await?;
    if based_on {
        return Err(Stop::Forward("Python translates this refusal"));
    }
    sqlx::query("DELETE FROM oe_boq_snapshot WHERE id = $1").bind(id).execute(change.db()).await?;
    done(change, Reply::nothing())
}

pub(crate) async fn quantity_link(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (position, _) = access::position(&ctx, &user).await?;
    let gone = sqlx::query("DELETE FROM oe_boq_quantity_link WHERE id = $1 AND position_id = $2")
        .bind(ctx.id("link_id")?)
        .bind(position)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(missing("Quantity link not found"));
    }
    done(change, Reply::nothing())
}
