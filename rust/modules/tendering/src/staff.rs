//! What the buyer reads beside the package: addenda, the sealed state, bidder links,
//! reminders and rejections.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, json::truthy, moment, text::day};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;

use crate::{
    addenda::{records, shown},
    packages::{object, opened, sealed_deadline},
    write::{Invitation, due, invitations},
};

// ── Addenda ──

pub(crate) async fn addenda(ctx: Ctx, user: Principal) -> Outcome {
    let meta = object(&opened(&ctx, &user).await?.metadata)?;
    let mut entries = records(&meta, "addenda");
    let mut numbered = Vec::new();
    for entry in entries.drain(..) {
        // A document the register has replaced since is flagged by Python.
        if records(&entry, "document_changes").iter().any(|one| one.get("document_id").is_some_and(truthy)) {
            return Err(Stop::Forward("documents an addendum issued, which may be replaced"));
        }
        let number = match entry.get("revision_no") {
            None => 0,
            Some(value) => value.as_i64().ok_or(Stop::Forward("a revision number of another shape"))?,
        };
        numbered.push((number, entry));
    }
    numbered.sort_by_key(|(number, _)| *number);
    let id = ctx.id("package_id")?;
    Reply::json(&numbered.iter().map(|(_, entry)| shown(id, entry, &meta)).collect::<Result<Vec<_>, _>>()?)
}

// ── Sealed state ──

#[derive(Serialize, FromRow)]
struct Submission {
    bid_id: String,
    company_name: String,
    received_at: String,
    sha256: String,
}

#[derive(Serialize)]
pub(crate) struct SealedStatus {
    package_id: String,
    mode: &'static str,
    state: Option<&'static str>,
    dual_opening: bool,
    deadline_utc: Option<String>,
    server_now: String,
    deadline_passed: bool,
    first_approver_id: Option<String>,
    first_approved_at: Option<String>,
    opened_at: Option<String>,
    opened_by: Option<String>,
    submissions: Vec<Submission>,
}

#[derive(FromRow)]
struct SealRow {
    dual_opening: bool,
    first_approver_id: Option<String>,
    first_approved_at: Option<String>,
    opened_at: Option<String>,
    opened_by: Option<String>,
}

/// `SealedTenderService.status_view`, read on the connection of the caller.
pub(crate) async fn sealed_view(
    db: &mut sqlx::PgConnection,
    package: &str,
    deadline: Option<&str>,
) -> Result<SealedStatus, Stop> {
    let seal: Option<SealRow> = sqlx::query_as(concat!(
        "SELECT dual_opening, first_approver_id, ",
        moment!("first_approved_at"),
        " AS first_approved_at, ",
        moment!("opened_at"),
        " AS opened_at, opened_by FROM oe_tendering_sealing WHERE package_id = $1"
    ))
    .bind(package)
    .fetch_optional(&mut *db)
    .await?;
    let due = sealed_deadline(deadline)?;
    let (now, passed): (String, bool) = sqlx::query_as(concat!(
        "SELECT ",
        moment!("t"),
        ", coalesce(t >= $1::text::timestamptz, false) FROM clock_timestamp() t"
    ))
    .bind(&due)
    .fetch_one(&mut *db)
    .await?;
    let submissions = if seal.is_some() {
        sqlx::query_as(concat!(
            "SELECT r.bid_id, b.company_name, ",
            moment!("r.received_at"),
            " AS received_at, r.content_sha256 AS sha256 FROM oe_tendering_bid_receipt r \
               JOIN oe_tendering_bid b ON b.id = r.bid_id WHERE r.package_id = $1 ORDER BY r.received_at"
        ))
        .bind(package)
        .fetch_all(&mut *db)
        .await?
    } else {
        Vec::new()
    };
    let state = seal.as_ref().map(|seal| {
        if seal.opened_at.is_some() {
            "opened"
        } else if seal.first_approver_id.as_deref().is_some_and(|who| !who.is_empty()) {
            "awaiting_second"
        } else {
            "sealed"
        }
    });
    let mode = if seal.is_some() { "sealed" } else { "informal" };
    let seal = seal.unwrap_or(SealRow {
        dual_opening: false,
        first_approver_id: None,
        first_approved_at: None,
        opened_at: None,
        opened_by: None,
    });
    Ok(SealedStatus {
        package_id: package.to_owned(),
        mode,
        state,
        dual_opening: seal.dual_opening,
        deadline_utc: due,
        server_now: now,
        deadline_passed: passed,
        first_approver_id: seal.first_approver_id,
        first_approved_at: seal.first_approved_at,
        opened_at: seal.opened_at,
        opened_by: seal.opened_by,
        submissions,
    })
}

pub(crate) async fn sealed_status(ctx: Ctx, user: Principal) -> Outcome {
    let package = opened(&ctx, &user).await?;
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&sealed_view(&mut db, ctx.id("package_id")?, package.deadline.as_deref()).await?)
}

// ── Bidder links ──

#[derive(Serialize)]
struct Invitations {
    items: Vec<Invitation>,
    total: usize,
}

pub(crate) async fn bid_invitations(ctx: Ctx, user: Principal) -> Outcome {
    let package = opened(&ctx, &user).await?;
    let id = ctx.id("package_id")?;
    let suggested: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_contacts_party_review r JOIN oe_tendering_bid_invitation i \
           ON i.id = r.entity_id WHERE i.package_id = $1 AND i.contact_id IS NULL \
          AND r.entity_type = 'tender_invitation' AND r.status = 'pending')",
    )
    .bind(id)
    .fetch_one(&ctx.pool)
    .await?;
    if suggested {
        return Err(Stop::Forward("a suggested contact, which Python ranks"));
    }
    let mut db = ctx.pool.acquire().await?;
    let items = invitations(&mut db, id, due(package.deadline.as_deref())?).await?;
    let total = items.len();
    Reply::json(&Invitations { items, total })
}

// ── Reminders ──

#[derive(Serialize)]
struct Pending {
    id: String,
    company_name: String,
    email: String,
}

#[derive(Serialize)]
struct Finding {
    rule_id: &'static str,
}

#[derive(Serialize)]
struct Plan {
    package_id: String,
    deadline: Option<String>,
    stage_days: Option<i32>,
    stages_sent: Vec<i64>,
    recipients: Vec<Pending>,
    findings: Vec<Finding>,
}

/// `str(entry.get(name, ""))` of a stored text.
fn said(entry: &Map<String, Value>, name: &str) -> Result<String, Stop> {
    match entry.get(name) {
        None => Ok(String::new()),
        Some(Value::String(text)) => Ok(text.clone()),
        Some(_) => Err(Stop::Forward("a recipient of another shape")),
    }
}

/// `deadline_of(package).isoformat()`, which keeps the offset as written: only UTC is ported.
fn reminder_deadline(deadline: Option<&str>, bids_due: Option<&str>) -> Result<Option<String>, Stop> {
    let raw = deadline.unwrap_or_default().trim();
    if raw.is_empty() {
        return Ok(bids_due.map(|due| format!("{due}T23:59:59+00:00")));
    }
    if day(raw).is_some() {
        return Ok(Some(format!("{raw}T23:59:59.999999+00:00")));
    }
    let utc = raw.to_uppercase();
    let zoned = utc.ends_with('Z') || utc.ends_with("+00:00");
    match sealed_deadline(Some(raw))? {
        Some(instant) if zoned => Ok(Some(instant.replace('Z', "+00:00"))),
        _ => Err(Stop::Forward("a deadline written in another way")),
    }
}

pub(crate) async fn reminders(ctx: Ctx, user: Principal) -> Outcome {
    let package = opened(&ctx, &user).await?;
    let id = ctx.id("package_id")?;
    let (status, bids_due): (String, Option<String>) =
        sqlx::query_as("SELECT status, bids_due::text FROM oe_tendering_package WHERE id = $1")
            .bind(id)
            .fetch_one(&ctx.pool)
            .await?;
    let meta = object(&package.metadata)?;
    let deadline = reminder_deadline(package.deadline.as_deref(), bids_due.as_deref())?;
    let mut sent: Vec<i64> = Vec::new();
    if let Some(Value::Object(log)) = meta.get("reminders_sent") {
        for stage in log.keys() {
            sent.push(stage.parse().map_err(|_| Stop::Forward("a reminder stage of another shape"))?);
        }
    }
    sent.sort_unstable();
    let stage: Option<i32> = if matches!(status.as_str(), "issued" | "collecting") {
        sqlx::query_scalar(
            "SELECT CASE WHEN t >= d THEN NULL WHEN t >= d - interval '24 hours' THEN 1 \
                    WHEN t >= d - interval '72 hours' THEN 3 WHEN t >= d - interval '168 hours' THEN 7 END \
               FROM (SELECT clock_timestamp() AS t, $1::text::timestamptz AS d) x",
        )
        .bind(&deadline)
        .fetch_one(&ctx.pool)
        .await?
    } else {
        None
    };
    let answered: Vec<String> = sqlx::query_scalar(
        "SELECT recipient_id FROM oe_tendering_bid_invitation \
          WHERE package_id = $1 AND (submitted_at IS NOT NULL OR declined_at IS NOT NULL)",
    )
    .bind(id)
    .fetch_all(&ctx.pool)
    .await?;
    let listed = records(&meta, "recipients");
    let mut pending = Vec::new();
    let mut reachable = false;
    for entry in &listed {
        let email = said(entry, "email")?;
        if email.trim().is_empty() {
            continue;
        }
        reachable = true;
        if entry.get("status").and_then(Value::as_str) != Some("sent") {
            continue;
        }
        if entry.get("id").is_none() {
            return Err(Stop::Forward("a recipient without an id"));
        }
        let recipient = said(entry, "id")?;
        if !answered.contains(&recipient) {
            pending.push(Pending { id: recipient, company_name: said(entry, "company_name")?, email });
        }
    }
    let mut findings = Vec::new();
    if deadline.is_none() {
        findings.push(Finding { rule_id: "tendering.reminder.package_has_deadline" });
    }
    if !reachable {
        findings.push(Finding { rule_id: "tendering.reminder.recipients_have_email" });
    }
    Reply::json(&Plan {
        package_id: id.to_owned(),
        deadline,
        stage_days: stage.filter(|stage| !sent.contains(&i64::from(*stage))),
        stages_sent: sent,
        recipients: pending,
        findings,
    })
}

// ── Rejections ──

#[derive(Serialize, FromRow)]
struct Issuer {
    id: String,
    code: String,
    name: String,
    source: String,
}

#[derive(FromRow)]
struct Rejected {
    id: String,
    company_name: String,
    contact_email: String,
    metadata: String,
}

#[derive(Serialize)]
struct Rejection {
    bid_id: String,
    company_name: String,
    email: String,
    notified_at: Option<String>,
    state: String,
    last_error: Option<String>,
}

#[derive(Serialize)]
struct Rejections {
    package_id: String,
    awarded: bool,
    issuing_entity: Option<Issuer>,
    rows: Vec<Rejection>,
    pending: usize,
}

fn noted(notice: Option<&Map<String, Value>>, name: &str) -> Result<Option<String>, Stop> {
    match notice.and_then(|notice| notice.get(name)) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(Stop::Forward("a notice of another shape")),
    }
}

fn rejection(bid: Rejected) -> Result<Rejection, Stop> {
    let meta = object(&bid.metadata)?;
    let notice = meta.get("rejection_notice").and_then(Value::as_object);
    let email = oe_core::text::py_strip(&bid.contact_email).to_owned();
    let mut state = match noted(notice, "state")?.filter(|state| !state.is_empty()) {
        Some(state) => state,
        None => if email.is_empty() { "no_email" } else { "pending" }.to_owned(),
    };
    if state == "failed" && email.is_empty() {
        "no_email".clone_into(&mut state);
    }
    Ok(Rejection {
        notified_at: noted(notice, "sent_at")?,
        last_error: noted(notice, "last_error")?,
        bid_id: bid.id,
        company_name: bid.company_name,
        email,
        state,
    })
}

pub(crate) async fn rejections(ctx: Ctx, user: Principal) -> Outcome {
    let package = opened(&ctx, &user).await?;
    let id = ctx.id("package_id")?;
    let meta = object(&package.metadata)?;
    let status: String = sqlx::query_scalar("SELECT status FROM oe_tendering_package WHERE id = $1")
        .bind(id)
        .fetch_one(&ctx.pool)
        .await?;
    let issuer: Option<Issuer> = sqlx::query_as(
        "SELECT e.id, e.code, coalesce(nullif(e.legal_name, ''), e.name) AS name, x.source \
           FROM oe_tendering_package p JOIN oe_projects_project j ON j.id = p.project_id \
           CROSS JOIN LATERAL (VALUES (p.legal_entity_id, 'package', 1), (j.legal_entity_id, 'project', 2)) \
             x(entity, source, rank) \
           JOIN oe_legal_entities_entity e ON e.id = x.entity WHERE p.id = $1 ORDER BY x.rank LIMIT 1",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await?;
    let awarded = matches!(status.as_str(), "awarded" | "closed") && meta.get("awarded_bid_id").is_some_and(truthy);
    let mut rows = Vec::new();
    if awarded {
        let bids: Vec<Rejected> = sqlx::query_as(
            "SELECT id, company_name, contact_email, metadata::text AS metadata FROM oe_tendering_bid \
              WHERE package_id = $1 AND status = 'rejected' ORDER BY company_name",
        )
        .bind(id)
        .fetch_all(&ctx.pool)
        .await?;
        rows = bids.into_iter().map(rejection).collect::<Result<_, _>>()?;
    }
    let pending = rows.iter().filter(|row| row.state == "pending" || row.state == "failed").count();
    Reply::json(&Rejections { package_id: id.to_owned(), awarded, issuing_entity: issuer, rows, pending })
}
