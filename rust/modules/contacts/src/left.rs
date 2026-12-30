//! Turning down a suggested link between a record and a contact. Confirming writes the record of
//! another module and stays in Python, as does every refusal.

use oe_core::{
    Change, Ctx, Events, History, Principal, Reply, Stop, Written,
    stored::{Fraction, Id, failed},
};
use serde::Serialize;

const REFUSED: Stop = Stop::Forward("Python refuses in its own words");

#[derive(Serialize, sqlx::FromRow)]
struct ReviewItem {
    id: Id,
    entity_type: String,
    entity_id: Id,
    entity_name: String,
    entity_email: String,
    contact_id: Id,
    contact_name: String,
    contact_email: String,
    method: String,
    confidence: Fraction,
    reason: String,
    status: String,
}

/// `_item`: the labels of the record and of the contact, empty where the record is gone.
const ITEM: &str = "SELECT r.id, r.entity_type, r.entity_id, \
     coalesce(i.company_name, b.company_name, u.full_name, '') AS entity_name, \
     coalesce(i.email, b.contact_email, u.email, '') AS entity_email, r.contact_id, \
     coalesce(nullif(concat_ws(' ', nullif(c.first_name, ''), nullif(c.last_name, '')), ''), \
     nullif(c.company_name, ''), c.primary_email, '') AS contact_name, \
     coalesce(c.primary_email, '') AS contact_email, r.method, r.confidence, r.reason, r.status \
     FROM oe_contacts_party_review r \
     LEFT JOIN oe_tendering_bid_invitation i ON r.entity_type = 'tender_invitation' AND i.id = r.entity_id \
     LEFT JOIN oe_tendering_bid b ON r.entity_type = 'tender_bid' AND b.id = r.entity_id \
     LEFT JOIN oe_portal_user u ON r.entity_type = 'portal_user' AND u.id = r.entity_id \
     LEFT JOIN oe_contacts_contact c ON c.id = r.contact_id \
     WHERE r.id = $1";

pub(crate) async fn reject_review(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("review_id")?;
    let held: Option<(Option<String>, String)> =
        sqlx::query_as("SELECT owner_id, status FROM oe_contacts_party_review WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    let (owner, status) = held.ok_or(REFUSED)?;
    // Python reads the role of the account, not the one of the token.
    let admin: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_users_user WHERE id = $1 AND role = 'admin')")
            .bind(&user.id)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    if (!admin && owner.unwrap_or_default() != user.id) || status != "pending" {
        return Err(REFUSED);
    }
    sqlx::query(
        "UPDATE oe_contacts_party_review SET status = 'rejected', reviewed_by = $2, updated_at = clock_timestamp() \
         WHERE id = $1",
    )
    .bind(id)
    .bind(&user.id)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let row: ReviewItem = sqlx::query_as(ITEM).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let history = History::Silent("Python logs no activity for a decision");
    Ok(change.done(Reply::json(&row)?, history, Events::Silent("and publishes no event")))
}
