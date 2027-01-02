//! The writes of the main contract tender that publish nothing and write no audit record.
//! A record that is not found goes to Python, which also knows it under the id of a newer one.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, History, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{self, Fields, Input},
    json::dumps,
    moment, new_id, projects,
    stored::failed,
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::{FromRow, PgConnection};
use time::OffsetDateTime;

use crate::{
    mirror,
    packages::{self, Asked, closing_day, object, sealed_deadline},
};

pub(crate) fn refused(status: StatusCode, detail: &'static str) -> Stop {
    Refusal::new(status, detail).into()
}

pub(crate) fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("Python writes no history here"), Events::Silent("Python publishes none here"))
}

#[derive(FromRow)]
pub(crate) struct Held {
    pub id: String,
    pub name: String,
    pub project_id: String,
    pub deadline: Option<String>,
    pub status: String,
    pub metadata: String,
}

/// Lock the package and check its project.
pub(crate) async fn held(ctx: &Ctx, user: &Principal, change: &mut Change, id: &str) -> Result<Held, Stop> {
    let package: Option<Held> = sqlx::query_as(
        "SELECT id, name, project_id, deadline, status, metadata::text AS metadata FROM oe_tendering_package \
          WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let package = package.ok_or(Stop::Forward("an id Python may know under another name"))?;
    projects::check(&ctx.pool, &package.project_id, user, Rule::Shared).await?;
    Ok(package)
}

/// The one rule on sealed tenders for these writes: nothing of the award before the opening.
/// After it Python writes down who read, so Python answers.
pub(crate) async fn sealed_gate(db: &mut PgConnection, package: &str) -> Result<(), Stop> {
    let opened: Option<bool> =
        sqlx::query_scalar("SELECT opened_at IS NOT NULL FROM oe_tendering_sealing WHERE package_id = $1")
            .bind(package)
            .fetch_optional(db)
            .await?;
    match opened {
        None => Ok(()),
        Some(false) => Err(refused(StatusCode::CONFLICT, "sealed_not_opened")),
        Some(true) => Err(Stop::Forward("an opened sealed tender, whose reads Python records")),
    }
}

// ── Package documents ──

pub(crate) struct Attached(Vec<String>);

impl Input for Attached {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("document_ids", body::list(1, 200, body::id))?.required()?))
    }
}

#[derive(Serialize, FromRow)]
struct PackageDocument {
    id: String,
    document_id: String,
    name: String,
    file_size: i32,
    mime_type: String,
    category: String,
    revision_code: Option<String>,
    added_at: String,
}

pub(crate) async fn attach(ctx: Ctx, user: Principal, new: Attached, mut change: Change) -> Result<Written, Stop> {
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    let mut wanted: Vec<String> = Vec::new();
    for id in new.0 {
        if !wanted.contains(&id) {
            wanted.push(id);
        }
    }
    let found: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_documents_document WHERE id = ANY($1) AND project_id = $2")
            .bind(&wanted)
            .bind(&package.project_id)
            .fetch_one(change.db())
            .await?;
    if usize::try_from(found).ok() != Some(wanted.len()) {
        return Err(refused(StatusCode::NOT_FOUND, "document_not_found"));
    }
    for document in &wanted {
        sqlx::query(
            "INSERT INTO oe_tendering_package_document (id, created_at, updated_at, package_id, document_id, added_by) \
             SELECT $1, t, t, $2, $3, $4 FROM clock_timestamp() t \
              WHERE NOT EXISTS (SELECT 1 FROM oe_tendering_package_document \
                                 WHERE package_id = $2 AND document_id = $3)",
        )
        .bind(new_id())
        .bind(&package.id)
        .bind(document)
        .bind(&user.id)
        .execute(change.db())
        .await?;
    }
    let listed: Vec<PackageDocument> = sqlx::query_as(concat!(
        "SELECT l.id, d.id AS document_id, d.name, coalesce(d.file_size, 0) AS file_size, \
         coalesce(d.mime_type, '') AS mime_type, coalesce(d.category, '') AS category, d.revision_code, ",
        moment!("l.created_at"),
        " AS added_at FROM oe_tendering_package_document l \
           JOIN oe_documents_document d ON d.id = l.document_id AND d.project_id = $2 \
          WHERE l.package_id = $1 ORDER BY l.created_at"
    ))
    .bind(&package.id)
    .bind(&package.project_id)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&listed)?;
    Ok(done(change, reply))
}

pub(crate) async fn detach(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let link = ctx.id("link_id")?;
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    let removed = sqlx::query("DELETE FROM oe_tendering_package_document WHERE id = $1 AND package_id = $2")
        .bind(link)
        .bind(&package.id)
        .execute(change.db())
        .await?
        .rows_affected();
    if removed == 0 {
        return Err(refused(StatusCode::NOT_FOUND, "Package document not found"));
    }
    Ok(done(change, Reply::empty()))
}

// ── Recipients and their links ──

pub(crate) async fn remove_recipient(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let wanted = ctx.word("recipient_id")?;
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    let mut metadata = object(&package.metadata)?;
    let listed: Vec<&Map<String, Value>> = metadata
        .get("recipients")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter_map(Value::as_object)
        .collect();
    let mut remaining = Vec::new();
    for entry in &listed {
        let id = match entry.get("id") {
            None => "None",
            Some(Value::String(id)) => id,
            Some(_) => return Err(Stop::Forward("a recipient of another shape")),
        };
        if id != wanted {
            remaining.push(Value::Object((*entry).clone()));
        }
    }
    if remaining.len() == listed.len() {
        return Err(refused(StatusCode::NOT_FOUND, "Recipient not found"));
    }
    metadata.insert("recipients".into(), Value::Array(remaining));
    sqlx::query(
        "UPDATE oe_tendering_package SET metadata = $2::text::json, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&package.id)
    .bind(dumps(&Value::Object(metadata)))
    .execute(change.db())
    .await?;
    sqlx::query(
        "UPDATE oe_tendering_bid_invitation SET revoked_at = clock_timestamp(), updated_at = clock_timestamp() \
          WHERE package_id = $1 AND recipient_id = $2 AND revoked_at IS NULL",
    )
    .bind(&package.id)
    .bind(wanted)
    .execute(change.db())
    .await?;
    mirror::refresh(change.db(), &package.id).await?;
    Ok(done(change, Reply::nothing()))
}

/// The moment a link lasts to at least, as the deadline names it. A day alone lasts to its end.
pub(crate) fn due(deadline: Option<&str>) -> Result<Option<String>, Stop> {
    let raw = deadline.unwrap_or_default().trim();
    if raw.is_empty() {
        return Ok(None);
    }
    if oe_core::text::day(raw).is_some() {
        return Ok(Some(format!("{raw}T23:59:59.999999Z")));
    }
    sealed_deadline(Some(raw))?.map(Some).ok_or(Stop::Forward("a deadline written in another way"))
}

#[derive(Serialize, FromRow)]
pub(crate) struct Invitation {
    id: String,
    package_id: String,
    recipient_id: String,
    company_name: String,
    email: String,
    status: String,
    expires_at: String,
    opened_at: Option<String>,
    draft_saved_at: Option<String>,
    submitted_at: Option<String>,
    revoked_at: Option<String>,
    declined_at: Option<String>,
    decline_reason: Option<String>,
    file_count: i64,
    bid_id: Option<String>,
    created_at: String,
    contact_id: Option<String>,
    contact_name: String,
    contact_match_method: Option<String>,
    contact_match_confidence: Option<f64>,
    #[sqlx(skip)]
    suggestion: (),
}

/// A link with its state as of now; `$2` is the moment of the deadline and the caller adds the `WHERE`.
/// The two columns are filled for the list only, as in Python.
macro_rules! select_invitations {
    ($files:literal, $contact:literal) => {
        concat!(
            "SELECT id, package_id, recipient_id, company_name, email, CASE \
             WHEN revoked_at IS NOT NULL THEN 'revoked' WHEN submitted_at IS NOT NULL THEN 'submitted' \
             WHEN declined_at IS NOT NULL THEN 'declined' WHEN clock_timestamp() > expiry THEN 'expired' \
             WHEN opened_at IS NOT NULL THEN 'opened' ELSE 'not_opened' END AS status, ",
            moment!("expiry"),
            " AS expires_at, ",
            moment!("opened_at"),
            " AS opened_at, ",
            moment!("draft_saved_at"),
            " AS draft_saved_at, ",
            moment!("submitted_at"),
            " AS submitted_at, ",
            moment!("revoked_at"),
            " AS revoked_at, ",
            moment!("declined_at"),
            " AS declined_at, decline_reason, ",
            $files,
            " AS file_count, bid_id, ",
            moment!("created_at"),
            " AS created_at, contact_id, ",
            $contact,
            " AS contact_name, contact_match_method, contact_match_confidence FROM (SELECT i.*, \
             CASE WHEN $2::text IS NULL THEN expires_at WHEN created_at < $2::text::timestamptz \
             THEN $2::text::timestamptz ELSE greatest(expires_at, $2::text::timestamptz) END AS expiry \
             FROM oe_tendering_bid_invitation i) i "
        )
    };
}

/// Every link of a package, newest first.
pub(crate) async fn invitations(
    db: &mut PgConnection,
    package: &str,
    due: Option<String>,
) -> Result<Vec<Invitation>, Stop> {
    const LIST: &str = concat!(
        select_invitations!(
            "(SELECT count(*) FROM oe_tendering_bid_file f \
              WHERE f.package_id = i.package_id AND f.recipient_id = i.recipient_id)",
            "coalesce((SELECT coalesce(nullif(concat_ws(' ', nullif(c.first_name, ''), nullif(c.last_name, '')), ''), \
             nullif(c.company_name, ''), nullif(c.primary_email, ''), '') FROM oe_contacts_contact c \
             WHERE c.id = i.contact_id), '')"
        ),
        "WHERE package_id = $1 ORDER BY i.created_at DESC"
    );
    Ok(sqlx::query_as(LIST).bind(package).bind(due).fetch_all(db).await?)
}

const INVITATION: &str = concat!(select_invitations!("0::bigint", "''"), "WHERE id = $1");

/// Lock an invitation of this package.
async fn invitation_of(change: &mut Change, package: &str, invitation: &str) -> Result<(), Stop> {
    let of: Option<String> =
        sqlx::query_scalar("SELECT package_id FROM oe_tendering_bid_invitation WHERE id = $1 FOR UPDATE")
            .bind(invitation)
            .fetch_optional(change.db())
            .await?;
    if of.as_deref() != Some(package) {
        return Err(Stop::Forward("no such invitation of this package"));
    }
    Ok(())
}

pub(crate) async fn revoke(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let invitation = ctx.id("invitation_id")?;
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    invitation_of(&mut change, &package.id, invitation).await?;
    let due = due(package.deadline.as_deref())?;
    let revoked = sqlx::query(
        "UPDATE oe_tendering_bid_invitation SET revoked_at = clock_timestamp(), updated_at = clock_timestamp() \
          WHERE id = $1 AND revoked_at IS NULL",
    )
    .bind(invitation)
    .execute(change.db())
    .await?
    .rows_affected();
    if revoked > 0 {
        mirror::refresh(change.db(), &package.id).await?;
    }
    let row: Invitation =
        sqlx::query_as(INVITATION).bind(invitation).bind(due).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

// ── The contact behind a bidder ──

pub(crate) struct Party(String);

impl Input for Party {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("contact_id", body::id)?.required()?))
    }
}

/// The statements for one kind of record that names a bidder.
struct Bidder {
    kind: &'static str,
    link: &'static str,
    unlink: &'static str,
    read: &'static str,
}

macro_rules! bidder {
    ($kind:literal, $table:literal) => {
        Bidder {
            kind: $kind,
            link: concat!(
                "UPDATE ",
                $table,
                " SET contact_id = $2, contact_match_method = 'manual', contact_match_confidence = 1.0, \
                  updated_at = clock_timestamp() WHERE id = $1 AND (contact_id IS DISTINCT FROM $2 \
                  OR contact_match_method IS DISTINCT FROM 'manual' OR contact_match_confidence IS DISTINCT FROM 1.0)"
            ),
            unlink: concat!(
                "UPDATE ",
                $table,
                " SET contact_id = NULL, contact_match_method = NULL, contact_match_confidence = NULL, \
                  updated_at = clock_timestamp() WHERE id = $1 AND (contact_id IS NOT NULL \
                  OR contact_match_method IS NOT NULL OR contact_match_confidence IS NOT NULL)"
            ),
            read: concat!(
                "SELECT t.id AS entity_id, t.contact_id, coalesce(\
                   nullif(concat_ws(' ', nullif(c.first_name, ''), nullif(c.last_name, '')), ''), \
                   nullif(c.company_name, ''), nullif(c.primary_email, ''), '') AS contact_name, \
                 t.contact_match_method, t.contact_match_confidence FROM ",
                $table,
                " t LEFT JOIN oe_contacts_contact c ON c.id = t.contact_id WHERE t.id = $1"
            ),
        }
    };
}

const INVITED: Bidder = bidder!("tender_invitation", "oe_tendering_bid_invitation");
const BID: Bidder = bidder!("tender_bid", "oe_tendering_bid");

#[derive(Serialize, FromRow)]
struct Linked {
    entity_id: String,
    contact_id: Option<String>,
    contact_name: String,
    contact_match_method: Option<String>,
    contact_match_confidence: Option<f64>,
}

async fn linked(change: &mut Change, bidder: &Bidder, row: &str) -> Result<Reply, Stop> {
    let row: Linked = sqlx::query_as(bidder.read).bind(row).fetch_one(change.db()).await.map_err(failed)?;
    Reply::json(&row)
}

async fn link(
    user: &Principal,
    mut change: Change,
    bidder: &Bidder,
    (package, row): (&str, &str),
    contact: &str,
) -> Result<Written, Stop> {
    let found: Option<(bool, bool)> = sqlx::query_as(
        "SELECT coalesce(tenant_id = $2, false) OR coalesce(created_by = $2, false), is_active \
           FROM oe_contacts_contact WHERE id = $1",
    )
    .bind(contact)
    .bind(&user.id)
    .fetch_optional(change.db())
    .await?;
    let Some((_, active)) = found.filter(|(own, _)| *own || user.is_admin()) else {
        return Err(refused(StatusCode::NOT_FOUND, "Assignee contact not found"));
    };
    if !active {
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "Assignee contact is deactivated"));
    }
    sqlx::query(bidder.link).bind(row).bind(contact).execute(change.db()).await?;
    // Python refreshes the copy even where the link was there.
    mirror::refresh(change.db(), package).await?;
    let reply = linked(&mut change, bidder, row).await?;
    Ok(done(change, reply))
}

/// A removed link is remembered as turned down, so that matching does not propose it again.
async fn unlink(mut change: Change, bidder: &Bidder, (package, row): (&str, &str)) -> Result<Written, Stop> {
    let previous: Option<String> = sqlx::query_scalar::<_, Option<String>>(match bidder.kind {
        "tender_bid" => "SELECT contact_id FROM oe_tendering_bid WHERE id = $1",
        _ => "SELECT contact_id FROM oe_tendering_bid_invitation WHERE id = $1",
    })
    .bind(row)
    .fetch_one(change.db())
    .await?;
    sqlx::query(bidder.unlink).bind(row).execute(change.db()).await?;
    if let Some(previous) = previous {
        sqlx::query(
            "INSERT INTO oe_contacts_party_review AS r (id, created_at, updated_at, entity_type, entity_id, \
             contact_id, method, confidence, reason, status) \
             SELECT $1, t, t, $2, $3, $4, 'manual', 0, 'weak', 'rejected' FROM clock_timestamp() t \
             ON CONFLICT (entity_type, entity_id, contact_id) \
             DO UPDATE SET status = 'rejected', updated_at = clock_timestamp() WHERE r.status <> 'rejected'",
        )
        .bind(new_id())
        .bind(bidder.kind)
        .bind(row)
        .bind(previous)
        .execute(change.db())
        .await?;
    }
    mirror::refresh(change.db(), package).await?;
    let reply = linked(&mut change, bidder, row).await?;
    Ok(done(change, reply))
}

pub(crate) async fn link_invitation(
    ctx: Ctx,
    user: Principal,
    new: Party,
    mut change: Change,
) -> Result<Written, Stop> {
    let invitation = ctx.id("invitation_id")?;
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    invitation_of(&mut change, &package.id, invitation).await?;
    link(&user, change, &INVITED, (&package.id, invitation), &new.0).await
}

pub(crate) async fn unlink_invitation(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let invitation = ctx.id("invitation_id")?;
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    invitation_of(&mut change, &package.id, invitation).await?;
    unlink(change, &INVITED, (&package.id, invitation)).await
}

/// The package and the bid, both locked, once the project is checked.
pub(crate) async fn bid_of(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, String), Stop> {
    let bid = ctx.id("bid_id")?;
    let package: Option<String> =
        sqlx::query_scalar("SELECT package_id FROM oe_tendering_bid WHERE id = $1 FOR UPDATE")
            .bind(bid)
            .fetch_optional(change.db())
            .await?;
    let package = package.ok_or(Stop::Forward("an id Python may know under another name"))?;
    held(ctx, user, change, &package).await?;
    Ok((package, bid.to_owned()))
}

pub(crate) async fn link_bid(ctx: Ctx, user: Principal, new: Party, mut change: Change) -> Result<Written, Stop> {
    let (package, bid) = bid_of(&ctx, &user, &mut change).await?;
    link(&user, change, &BID, (&package, &bid), &new.0).await
}

pub(crate) async fn unlink_bid(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (package, bid) = bid_of(&ctx, &user, &mut change).await?;
    unlink(change, &BID, (&package, &bid)).await
}

// ── Questions of bidders ──

pub(crate) struct Answer(String);

impl Input for Answer {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("answer", body::stripped(1, 10_000))?.required()?))
    }
}

pub(crate) async fn answer(ctx: Ctx, user: Principal, new: Answer, mut change: Change) -> Result<Written, Stop> {
    let clarification = ctx.id("clarification_id")?;
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    let row: Option<(String, String)> =
        sqlx::query_as("SELECT package_id, status FROM oe_tendering_clarification WHERE id = $1 FOR UPDATE")
            .bind(clarification)
            .fetch_optional(change.db())
            .await?;
    let Some((_, status)) = row.filter(|(of, _)| *of == package.id) else {
        return Err(Stop::Forward("no such question of this package"));
    };
    if status == "published" {
        return Err(refused(StatusCode::CONFLICT, "Answer already published"));
    }
    let close = closing_day(package.deadline.as_deref())?;
    sqlx::query(
        "UPDATE oe_tendering_clarification SET answer = $2, answered_at = clock_timestamp(), answered_by = $3, \
         status = 'answered', updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(clarification)
    .bind(&new.0)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    mirror::refresh(change.db(), &package.id).await?;
    let rows: Vec<Asked> =
        sqlx::query_as(packages::QUESTIONS).bind(&package.id).fetch_all(change.db()).await.map_err(failed)?;
    let row = rows.into_iter().find(|row| row.id == clarification).ok_or(Stop::Forward("the question is gone"))?;
    let reply = Reply::json(&packages::shown(row, close, OffsetDateTime::now_utc().date())?)?;
    Ok(done(change, reply))
}

// ── Negotiation rounds ──

pub(crate) async fn delete_round(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let round = ctx.id("round_id")?;
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    sealed_gate(change.db(), &package.id).await?;
    if !["draft", "issued", "collecting", "evaluating"].contains(&package.status.as_str()) {
        return Err(Stop::Forward("a decided package, which Python words"));
    }
    let of: Option<String> =
        sqlx::query_scalar("SELECT package_id FROM oe_tendering_negotiation_round WHERE id = $1 FOR UPDATE")
            .bind(round)
            .fetch_optional(change.db())
            .await?;
    if of.as_deref() != Some(package.id.as_str()) {
        return Err(refused(StatusCode::NOT_FOUND, "Negotiation round not found"));
    }
    sqlx::query(
        "UPDATE oe_tendering_award_terms SET round_id = NULL, updated_at = clock_timestamp() \
          WHERE package_id = $1 AND round_id = $2",
    )
    .bind(&package.id)
    .bind(round)
    .execute(change.db())
    .await?;
    sqlx::query("DELETE FROM oe_tendering_negotiation_round WHERE id = $1").bind(round).execute(change.db()).await?;
    Ok(done(change, Reply::empty()))
}
