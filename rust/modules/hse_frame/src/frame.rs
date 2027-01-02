//! The frame of a project: reading it and the writes that change it or fill the register from it.

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Events, Fields, History, Input, Outcome, Principal, Reply, Stop, Written,
    body::{day, flag, id, list, one_of, text as plain, whole as number},
    catalogues, new_id,
};
use serde_json::{Value, json};

use crate::{
    KIND,
    change::{
        Patch, catalogue, conflict, draft, editable, ensure, entries, found, has_code, refuse, required, text, unfit,
    },
    duties::Duties,
};

pub(crate) async fn frame(ctx: Ctx, _: Principal) -> Outcome {
    let frame = found(&ctx).await?;
    let catalogue = catalogue(&ctx, frame.as_ref()).await?;
    let duties = frame.as_ref().map(|frame| Duties::of(frame, &catalogue).shown());
    Reply::json(&json!({
        "frame": frame,
        "catalogue": {
            "id": catalogue.get("id"),
            "labels": catalogue.get("labels"),
            "jurisdiction": catalogue.get("jurisdiction"),
        },
        "duties": duties,
    }))
}

/// A change of the frame that Python keeps no history of.
fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    Ok(change.done(
        reply,
        History::Silent("Python audits no such change"),
        Events::Silent("Python publishes none for this change"),
    ))
}

pub(crate) async fn create(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let frame = ensure(&ctx, &user, &mut change).await?;
    done(change, Reply::json(&frame)?.created())
}

/// `FramePatch`: the columns that were sent, each with its type.
pub(crate) struct FramePatch(Vec<(&'static str, &'static str, Value)>);

const NULLABLE: [&str; 8] = [
    "planned_start",
    "duration_working_days",
    "peak_workers",
    "person_days",
    "employers_count",
    "advance_notice_sent_on",
    "plan_issued_on",
    "plan_document_id",
];

const OTHERS: [&str; 6] = [
    "hazardous_work_codes",
    "hazardous_works_assessed",
    "advance_notice_reference",
    "plan_status",
    "later_works_status",
    "notes",
];

impl Input for FramePatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let names: Vec<&str> = NULLABLE.into_iter().chain(OTHERS).collect();
        fields.only_known(&names)?;
        let mut sent: Vec<(&'static str, &'static str, Value)> = Vec::new();
        let mut add = |name: &'static str, cast: &'static str, value: Option<Option<Value>>| {
            if let Some(value) = value {
                sent.push((name, cast, value.unwrap_or_default()));
            }
        };
        for name in ["planned_start", "advance_notice_sent_on", "plan_issued_on"] {
            add(name, "::date", fields.get(name, |v| day(v).map(|d| Value::from(d.to_string())))?.sent());
        }
        for (name, most) in [
            ("duration_working_days", 100_000),
            ("peak_workers", 100_000),
            ("person_days", 10_000_000),
            ("employers_count", 1000),
        ] {
            add(name, "::int", fields.get(name, |v| number(0, most)(v).map(Value::from))?.sent());
        }
        add("plan_document_id", "", fields.get("plan_document_id", |v| id(v).map(Value::from))?.sent());
        let codes = |v: &Value| list(0, usize::MAX, plain(0, 1000))(v).map(Value::from);
        add("hazardous_work_codes", "::text::json", fields.get("hazardous_work_codes", codes)?.sent());
        let assessed = |v: &Value| flag(v).map(Value::from);
        add("hazardous_works_assessed", "::boolean", fields.get("hazardous_works_assessed", assessed)?.sent());
        for (name, most) in [("advance_notice_reference", 120), ("notes", 10_000)] {
            add(name, "", fields.get(name, |v| plain(0, most)(v).map(Value::from))?.sent());
        }
        for (name, allowed) in [
            ("plan_status", &["not_started", "draft", "issued", "in_force"][..]),
            ("later_works_status", &["not_started", "draft", "complete"][..]),
        ] {
            add(name, "", fields.get(name, |v| one_of(allowed)(v).map(Value::from))?.sent());
        }
        // A null leaves a column alone unless it may be empty.
        sent.retain(|(name, _, value)| !value.is_null() || NULLABLE.contains(name));
        Ok(Self(sent))
    }
}

pub(crate) async fn patch(ctx: Ctx, user: Principal, new: FramePatch, mut change: Change) -> Result<Written, Stop> {
    let frame = ensure(&ctx, &user, &mut change).await?;
    draft(&ctx, &frame)?;
    let catalogue = catalogue(&ctx, Some(&frame)).await?;
    let mut patch = Patch::of("oe_hsef_frame", frame);
    let mut issued = false;
    for (name, cast, mut value) in new.0 {
        if let (true, Some(codes)) = (name == "hazardous_work_codes", value.as_array()) {
            let mut codes: Vec<String> = codes.iter().filter_map(Value::as_str).map(str::to_owned).collect();
            codes.sort_unstable();
            codes.dedup();
            let unknown: Vec<&str> = codes
                .iter()
                .map(String::as_str)
                .filter(|code| !has_code(&catalogue, "hazardous_works", code))
                .collect();
            if !unknown.is_empty() {
                return Err(unfit(&ctx, "unknown_hazardous_work", Some(&unknown.join(","))));
            }
            value = codes.into();
        }
        issued |= name == "plan_status" && matches!(value.as_str(), Some("issued" | "in_force"));
        patch.set(name, cast, value);
    }
    if issued && patch.row.get("plan_issued_on").is_none_or(Value::is_null) {
        let today: String =
            sqlx::query_scalar("SELECT ((now() AT TIME ZONE 'utc')::date)::text").fetch_one(change.db()).await?;
        patch.set("plan_issued_on", "::date", today.into());
    }
    let (frame, _) = patch.write(true, &mut change).await?;
    done(change, Reply::json(&frame)?)
}

/// `PinCatalogue`
pub(crate) struct Pinning {
    source: String,
    catalogue: String,
    version: Option<i64>,
}

impl Input for Pinning {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["source", "catalogue_id", "version"])?;
        Ok(Self {
            source: fields.get("source", one_of(&["shipped", "pack", "tenant"]))?.required()?,
            catalogue: fields.get("catalogue_id", plain(1, 64))?.required()?,
            version: fields.get("version", number(1, i64::from(i32::MAX)))?.optional(),
        })
    }
}

pub(crate) async fn pin(ctx: Ctx, user: Principal, new: Pinning, mut change: Change) -> Result<Written, Stop> {
    let frame = ensure(&ctx, &user, &mut change).await?;
    draft(&ctx, &frame)?;
    // Python words the refusal of a catalogue that cannot be pinned, and reads those of the tenant.
    let unsure = Stop::Forward("a catalogue that does not come with the code");
    if new.source != "shipped" {
        return Err(unsure);
    }
    let body = catalogues::body(&ctx, KIND, &new.catalogue, new.version)?.ok_or(unsure)?;
    let version = body.get("version").and_then(Value::as_i64).ok_or(Stop::Forward("a catalogue without a version"))?;
    let mut patch = Patch::of("oe_hsef_frame", frame);
    patch.set("catalogue_source", "", new.source.into());
    patch.set("catalogue_id", "", new.catalogue.into());
    patch.set("catalogue_version", "::int", version.into());
    let (frame, _) = patch.write(true, &mut change).await?;
    done(change, Reply::json(&frame)?)
}

/// The label of an entry in English, or its code.
pub(crate) fn label(entry: &serde_json::Map<String, Value>) -> &str {
    entry
        .get("labels")
        .and_then(|labels| labels.get("en"))
        .and_then(Value::as_str)
        .filter(|label| !label.is_empty())
        .unwrap_or_else(|| text(entry, "code"))
}

pub(crate) async fn apply_templates(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let frame = ensure(&ctx, &user, &mut change).await?;
    draft(&ctx, &frame)?;
    let catalogue = catalogue(&ctx, Some(&frame)).await?;
    let duties = Duties::of(&frame, &catalogue);
    let have: Vec<String> =
        sqlx::query_scalar("SELECT template_code FROM oe_hsef_item WHERE project_id = $1 AND template_code <> ''")
            .bind(ctx.project()?)
            .fetch_all(change.db())
            .await?;
    let (mut created, mut skipped) = (0, 0);
    for template in entries(&catalogue, "templates") {
        let code = text(template, "code");
        let applies = duties.get(template.get("applies_when").and_then(Value::as_str));
        if have.iter().any(|had| had == code) || applies == Some(false) {
            skipped += 1;
            continue;
        }
        let audience = template.get("audience").cloned().unwrap_or_else(|| json!([]));
        sqlx::query(
            "INSERT INTO oe_hsef_item (id, created_at, updated_at, project_id, frame_id, topic, template_code, \
             title, description, audience, obligation, legal_basis, status, responsible_party, target_text, \
             evidence_note, waive_reason, in_tender_documents, source, created_by, version) \
             SELECT $1, t, t, $2, $3, $4, $5, $6, '', $7::text::json, $8, $9, 'open', '', '', '', '', $10, \
             'template', $11, 1 FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(ctx.project()?)
        .bind(text(&frame, "id"))
        .bind(text(template, "topic"))
        .bind(code)
        .bind(label(template))
        .bind(audience.to_string())
        .bind(text(template, "obligation"))
        .bind(text(template, "legal_basis"))
        .bind(template.get("in_tender_documents") == Some(&Value::Bool(true)))
        .bind(&user.id)
        .execute(change.db())
        .await?;
        created += 1;
    }
    done(change, Reply::json(&json!({"created": created, "skipped": skipped}))?)
}

/// The conditions of the permits that belong to health, safety and the environment, with whether an
/// entry links them.
const CONDITIONS: &str = "SELECT c.id, c.number, c.text, c.status, c.due_date::text, c.owner_user_id, \
     c.responsible_party, EXISTS (SELECT 1 FROM oe_hsef_link l WHERE l.project_id = c.project_id \
     AND l.link_kind = 'permit_condition' AND l.link_id = c.id::text) \
     FROM oe_permits_condition c WHERE c.project_id = $1 AND c.confirmed AND c.status <> 'superseded' \
     AND coalesce(c.hse_override, c.topic IN ('hse', 'environment', 'noise', 'traffic', 'ecology', 'fire')) \
     ORDER BY c.number";

const DONE_CONDITIONS: [&str; 5] = ["discharged", "not_triggered", "waived", "superseded", "in_compliance"];

type Condition = (String, String, Option<String>, String, Option<String>, Option<String>, Option<String>, bool);

pub(crate) async fn consolidate(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let frame = ensure(&ctx, &user, &mut change).await?;
    draft(&ctx, &frame)?;
    let catalogue = catalogue(&ctx, Some(&frame)).await?;
    let Some(topic) = entries(&catalogue, "topics").into_iter().find(|topic| text(topic, "basis") == "permits") else {
        return Err(unfit(&ctx, "no_permit_topic", None));
    };
    let conditions: Vec<Condition> = sqlx::query_as(CONDITIONS).bind(ctx.project()?).fetch_all(change.db()).await?;
    let (mut created, mut present) = (0, 0);
    for (condition, number, said, status, due, owner, party, linked) in conditions {
        if linked {
            present += 1;
            continue;
        }
        let item = new_id();
        let said: String = said.unwrap_or_default().trim().chars().take(400).collect();
        let met = DONE_CONDITIONS.contains(&status.as_str());
        sqlx::query(
            "INSERT INTO oe_hsef_item (id, created_at, updated_at, project_id, frame_id, topic, title, \
             description, audience, obligation, legal_basis, status, met_on, due_date, responsible_user_id, \
             responsible_party, target_text, evidence_note, waive_reason, in_tender_documents, source, \
             created_by, version) \
             SELECT $1, t, t, $2, $3, $4, $5, '', '[\"owner\", \"contractor\"]'::json, 'mandatory', '', $6, \
             CASE WHEN $11::boolean THEN (t AT TIME ZONE 'utc')::date END, $7::date, $8, $9, '', '', '', false, \
             'permit', $10, 1 FROM clock_timestamp() t",
        )
        .bind(&item)
        .bind(ctx.project()?)
        .bind(text(&frame, "id"))
        .bind(text(topic, "code"))
        .bind(format!("{number}: {said}"))
        .bind(if met { "met" } else { "open" })
        .bind(due)
        .bind(owner)
        .bind(party.unwrap_or_default())
        .bind(&user.id)
        .bind(met)
        .execute(change.db())
        .await?;
        sqlx::query(
            "INSERT INTO oe_hsef_link (id, created_at, updated_at, project_id, item_id, link_kind, link_id, note, \
             created_by) SELECT $1, t, t, $2, $3, 'permit_condition', $4, '', $5 FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(ctx.project()?)
        .bind(&item)
        .bind(condition)
        .bind(&user.id)
        .execute(change.db())
        .await?;
        created += 1;
    }
    done(change, Reply::json(&json!({"created": created, "already_linked": present}))?)
}

/// `_audit` of an act on the frame or an entry, with the project in its details.
pub(crate) fn audited(
    ctx: &Ctx,
    entity: &'static str,
    id: &str,
    action: &'static str,
    more: Value,
) -> Result<History, Stop> {
    let mut metadata = crate::change::object(json!({"project_id": ctx.project()?}));
    metadata.extend(crate::change::object(more));
    Ok(History::Rows(vec![Activity { entity_type: entity, entity_id: id.to_owned(), action, module: None, metadata }]))
}

/// `_publish`: what the subscribers are told about the frame of a project.
pub(crate) fn told(ctx: &Ctx, names: &[&'static str]) -> Result<Events, Stop> {
    let project = ctx.project()?;
    let events = names.iter().map(|name| oe_core::Event {
        name: *name,
        source_module: "hse_frame",
        object: format!("hse_frame:{project}"),
        data: json!({"project_id": project}),
    });
    Ok(Events::Send(events.collect()))
}

pub(crate) async fn approve(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let frame = required(&ctx, &mut change).await?;
    let state = text(&frame, "state");
    if state != "in_review" {
        return Err(conflict(&ctx, "invalid_transition", Some(&format!("{state}->approve"))));
    }
    if text(&frame, "submitted_by") == user.id {
        // A project without a governance model has four eyes too.
        let four_eyes: Option<bool> =
            sqlx::query_scalar("SELECT four_eyes FROM oe_governance_model WHERE project_id = $1")
                .bind(ctx.project()?)
                .fetch_optional(change.db())
                .await?;
        if four_eyes.unwrap_or(true) {
            return Err(refuse(&ctx, StatusCode::FORBIDDEN, "approver_is_submitter", None, Vec::new()));
        }
    }
    let now = change.now().await?;
    let mut patch = Patch::of("oe_hsef_frame", frame);
    patch.set("state", "", "binding".into());
    patch.set("approved_by", "", user.id.clone().into());
    patch.set("approved_at", "::timestamptz", now.into());
    let (frame, _) = patch.write(true, &mut change).await?;
    let history = audited(&ctx, "hse_frame.frame", text(&frame, "id"), "approved", json!({}))?;
    let events = told(&ctx, &["hse_frame.frame.approved", "hse_frame.frame.binding"])?;
    Ok(change.done(Reply::json(&frame)?, history, events))
}

/// `ReviewDecision`
pub(crate) struct Decision(String);

impl Input for Decision {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["note"])?;
        Ok(Self(fields.get("note", plain(0, 10_000))?.or(String::new())?))
    }
}

pub(crate) async fn revise(ctx: Ctx, _: Principal, new: Decision, mut change: Change) -> Result<Written, Stop> {
    let frame = required(&ctx, &mut change).await?;
    let before = text(&frame, "state").to_owned();
    if editable(&frame) {
        return Err(conflict(&ctx, "invalid_transition", Some(&format!("{before}->revise"))));
    }
    let mut patch = Patch::of("oe_hsef_frame", frame);
    patch.set("state", "", "revising".into());
    patch.set("approved_by", "", Value::Null);
    patch.set("approved_at", "::timestamptz", Value::Null);
    let (frame, _) = patch.write(true, &mut change).await?;
    let more = json!({"from_status": before, "note": new.0});
    let history = audited(&ctx, "hse_frame.frame", text(&frame, "id"), "revised", more)?;
    let events = told(&ctx, &["hse_frame.frame.revising"])?;
    Ok(change.done(Reply::json(&frame)?, history, events))
}
