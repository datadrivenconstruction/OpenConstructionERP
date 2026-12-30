//! Changes of a draft and of its remarks. Issuing, answering and escalating a notice publish events
//! or write files and stay with Python.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Refusal, Reply, Rule, State, Stop, Update,
    Written,
    body::{day, flag, id, list, stripped},
    json, moment, projects,
    stored::failed,
};
use serde_json::Value;
use time::Date;

use super::{Notice, REMARKS, Remark, attach, presets};

const KINDS: [&str; 4] = ["site_instruction", "nonconformance_notice", "stop_work_order", "defect_notice"];

pub fn declare(module: Module) -> Module {
    let record = Access::NoProject {
        permission: Some("site_notices.update"),
        reason: "the handler checks the project of the notice",
    };
    let remove = Access::NoProject {
        permission: Some("site_notices.delete"),
        reason: "the handler checks the project of the notice",
    };
    module
        .write_body(
            "update_notice",
            Method::PATCH,
            "/api/v1/site-notices/{notice_id}",
            record,
            State::On,
            update_notice,
        )
        .write("delete_notice", Method::DELETE, "/api/v1/site-notices/{notice_id}", remove, State::On, delete_notice)
        .write_body(
            "update_remark",
            Method::PATCH,
            "/api/v1/site-notices/{notice_id}/remarks/{remark_id}",
            record,
            State::On,
            update_remark,
        )
        .write(
            "delete_remark",
            Method::DELETE,
            "/api/v1/site-notices/{notice_id}/remarks/{remark_id}",
            record,
            State::On,
            delete_remark,
        )
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("Python writes no history for these changes");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event for them")))
}

fn refused(status: StatusCode, detail: &str) -> Stop {
    Refusal::new(status, detail).into()
}

/// The notice and its remarks as the transaction sees them, locked until it ends.
async fn notice(change: &mut Change, id: &str) -> Result<Option<Notice>, Stop> {
    let row: Option<Notice> = sqlx::query_as(notices!("WHERE t.id = $1 FOR UPDATE"))
        .bind(id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let Some(row) = row else { return Ok(None) };
    let remarks: Vec<Remark> = sqlx::query_as(REMARKS).bind(vec![id]).fetch_all(change.db()).await.map_err(failed)?;
    Ok(attach(vec![row], remarks).pop())
}

/// `_load` and `_require_draft`.
async fn draft(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Notice, Stop> {
    let row = notice(change, ctx.id("notice_id")?).await?;
    let row = row.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Notice not found"))?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    if row.status != "draft" {
        let detail = "An issued notice cannot be changed; withdraw it and issue a new one";
        return Err(refused(StatusCode::CONFLICT, detail));
    }
    Ok(row)
}

fn remark<'a>(ctx: &Ctx, row: &'a Notice) -> Result<&'a Remark, Stop> {
    let id = ctx.id("remark_id")?;
    let found = row.remarks.iter().find(|remark| remark.id.0 == id);
    found.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Remark not found"))
}

/// The answer of a change: the notice as it is now.
async fn answered(mut change: Change, id: &str) -> Result<Written, Stop> {
    let row = notice(&mut change, id).await?.ok_or(Stop::Forward("no such notice"))?;
    let reply = Reply::json(&row)?;
    done(change, reply)
}

/// `_refresh_due`: the last day any remark is due.
async fn refresh_due(change: &mut Change, id: &str) -> Result<(), Stop> {
    sqlx::query(
        "UPDATE oe_site_notices_notice SET \
           response_due_date = (SELECT max(due_date) FROM oe_site_notices_remark WHERE notice_id = $1), \
           updated_at = clock_timestamp() \
         WHERE id = $1 AND response_due_date IS DISTINCT FROM \
           (SELECT max(due_date) FROM oe_site_notices_remark WHERE notice_id = $1)",
    )
    .bind(id)
    .execute(change.db())
    .await
    .map_err(failed)?;
    Ok(())
}

// ── Notices ──

fn kind(value: &Value) -> Option<String> {
    stripped(0, 100)(value).filter(|text| KINDS.contains(&text.as_str()))
}

struct NoticePatch {
    kind: Option<String>,
    preset: Option<String>,
    language: Option<String>,
    subject: Option<String>,
    recipient_name: Option<String>,
    recipient_email: Option<Option<String>>,
    recipient_contact_id: Option<Option<String>>,
    recipient_user_ids: Option<Vec<String>>,
    sender_name: Option<String>,
    require_photo_evidence: Option<bool>,
}

impl Input for NoticePatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            kind: fields.get("kind", kind)?.optional(),
            preset: fields.get("preset", stripped(0, 16))?.optional(),
            language: fields.get("language", stripped(0, 10))?.optional(),
            subject: fields.get("subject", stripped(1, 500))?.optional(),
            recipient_name: fields.get("recipient_name", stripped(0, 255))?.optional(),
            recipient_email: fields.get("recipient_email", stripped(0, 320))?.sent(),
            recipient_contact_id: fields.get("recipient_contact_id", id)?.sent(),
            recipient_user_ids: fields.get("recipient_user_ids", list(0, 50, id))?.optional(),
            sender_name: fields.get("sender_name", stripped(0, 255))?.optional(),
            require_photo_evidence: fields.get("require_photo_evidence", flag)?.optional(),
        })
    }
}

async fn update_notice(ctx: Ctx, user: Principal, new: NoticePatch, mut change: Change) -> Result<Written, Stop> {
    let row = draft(&ctx, &user, &mut change).await?;
    // An empty preset is stored as it is; any other becomes the code it resolves to.
    let preset = match new.preset {
        Some(code) if !code.is_empty() => match presets::one(&code).get("code").and_then(Value::as_str) {
            Some(found) => Some(found.to_owned()),
            None => return Err(Stop::Forward("a preset without its code")),
        },
        other => other,
    };
    let mut update = Update::new("oe_site_notices_notice");
    if let Some(kind) = new.kind {
        update.set("kind", &row.kind, kind);
    }
    if let Some(preset) = preset {
        update.set("preset", &row.preset, preset);
    }
    if let Some(language) = new.language {
        update.set("language", &row.language, language);
    }
    if let Some(subject) = new.subject {
        update.set("subject", &row.subject, subject);
    }
    if let Some(name) = new.recipient_name {
        update.set("recipient_name", &row.recipient_name, name);
    }
    if let Some(email) = new.recipient_email {
        update.set("recipient_email", &row.recipient_email, email);
    }
    if let Some(contact) = new.recipient_contact_id
        && row.recipient_contact_id.as_ref().map(|id| id.0.as_str()) != contact.as_deref()
    {
        update.put("recipient_contact_id", contact, "");
    }
    if let Some(users) = new.recipient_user_ids
        && row.recipient_user_ids.0 != users
    {
        let users = Value::Array(users.into_iter().map(Value::from).collect());
        update.put("recipient_user_ids", json::dumps(&users), "::text::json");
    }
    if let Some(name) = new.sender_name {
        update.set("sender_name", &row.sender_name, name);
    }
    if let Some(photos) = new.require_photo_evidence {
        update.set("require_photo_evidence", &row.require_photo_evidence, photos);
    }
    update.run(&row.id.0, change.db()).await?;
    answered(change, &row.id.0).await
}

/// The remarks go with the notice, by the foreign key.
async fn delete_notice(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = draft(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_site_notices_notice WHERE id = $1")
        .bind(&row.id.0)
        .execute(change.db())
        .await
        .map_err(failed)?;
    done(change, Reply::empty())
}

// ── Remarks ──

struct RemarkPatch {
    description: Option<String>,
    location: Option<String>,
    norm_ref: Option<Option<String>>,
    required_action: Option<String>,
    due_date: Option<Date>,
}

impl Input for RemarkPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let clause = fields.get("norm_clause_id", stripped(0, 64))?.optional();
        if clause.is_some_and(|clause| !clause.is_empty()) {
            return Err(Stop::Forward("a citation of the register of norms"));
        }
        Ok(Self {
            description: fields.get("description", stripped(1, 10_000))?.optional(),
            location: fields.get("location", stripped(0, 500))?.optional(),
            norm_ref: fields.get("norm_ref", stripped(0, 500))?.sent(),
            required_action: fields.get("required_action", stripped(0, 5000))?.optional(),
            due_date: fields.get("due_date", day)?.optional(),
        })
    }
}

async fn update_remark(ctx: Ctx, user: Principal, new: RemarkPatch, mut change: Change) -> Result<Written, Stop> {
    let row = draft(&ctx, &user, &mut change).await?;
    let old = remark(&ctx, &row)?;
    let mut update = Update::new("oe_site_notices_remark");
    if let Some(description) = new.description {
        update.set("description", &old.description, description);
    }
    if let Some(location) = new.location {
        update.set("location", &old.location, location);
    }
    // A reference written by hand, or cleared, is no longer a citation.
    if let Some(norm_ref) = new.norm_ref {
        if let Some(norm_ref) = norm_ref {
            update.set("norm_ref", &old.norm_ref, norm_ref);
        }
        update.set("norm_clause_id", &old.norm_clause_id, None);
        update.set("norm_source", &old.norm_source, "free".to_owned());
    }
    if let Some(action) = new.required_action {
        update.set("required_action", &old.required_action, action);
    }
    if let Some(due) = new.due_date
        && old.due_date != Some(due.to_string())
    {
        update.put("due_date", due, "");
    }
    update.run(&old.id.0, change.db()).await?;
    refresh_due(&mut change, &row.id.0).await?;
    answered(change, &row.id.0).await
}

async fn delete_remark(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = draft(&ctx, &user, &mut change).await?;
    let old = remark(&ctx, &row)?;
    sqlx::query("DELETE FROM oe_site_notices_remark WHERE id = $1")
        .bind(&old.id.0)
        .execute(change.db())
        .await
        .map_err(failed)?;
    sqlx::query(
        "UPDATE oe_site_notices_remark r SET ordinal = x.n, updated_at = clock_timestamp() \
         FROM (SELECT id, row_number() OVER (ORDER BY ordinal) AS n FROM oe_site_notices_remark \
               WHERE notice_id = $1) x \
         WHERE r.id = x.id AND r.ordinal <> x.n",
    )
    .bind(&row.id.0)
    .execute(change.db())
    .await
    .map_err(failed)?;
    refresh_due(&mut change, &row.id.0).await?;
    answered(change, &row.id.0).await
}
