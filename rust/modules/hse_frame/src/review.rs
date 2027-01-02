//! What the frame still lacks: the linked records of other modules, the readiness of the topics, the
//! findings, the validation report and the submission that the findings may refuse.

use http::StatusCode;
use oe_core::{Change, Ctx, Outcome, Principal, Reply, Stop, Written, ask, stored::Record};
use serde_json::{Value, json};
use sqlx::PgConnection;

use crate::{
    change::{Patch, catalogue, conflict, editable, entries, found, missing, refuse, required, text, whole},
    duties::Duties,
    frame::{audited, label, told},
    page,
};

const OPEN_CONDITIONS: [&str; 4] = ["open", "evidence_submitted", "discharge_applied", "breach"];

/// A confirmed condition of a permit that concerns health, safety or the environment.
#[derive(sqlx::FromRow)]
struct Condition {
    id: String,
    number: String,
    status: String,
    overdue: bool,
    before_start: bool,
    linked: bool,
}

async fn conditions(db: &mut PgConnection, project: &str, today: &str) -> Result<Vec<Condition>, Stop> {
    let rows = sqlx::query_as(
        "SELECT c.id::text AS id, c.number, c.status, coalesce(c.due_date < $2::date, false) AS overdue, \
         c.trigger = 'before_start' AS before_start, EXISTS (SELECT 1 FROM oe_hsef_link l \
         WHERE l.project_id = c.project_id AND l.link_kind = 'permit_condition' AND l.link_id = c.id::text) \
         AS linked FROM oe_permits_condition c WHERE c.project_id = $1 AND c.confirmed AND c.status <> 'superseded' \
         AND coalesce(c.hse_override, c.topic IN ('hse', 'environment', 'noise', 'traffic', 'ecology', 'fire')) \
         ORDER BY c.number",
    )
    .bind(project)
    .bind(today)
    .fetch_all(db)
    .await?;
    Ok(rows)
}

/// The day asked about, today without one.
async fn today(ctx: &Ctx, db: &mut PgConnection) -> Result<String, Stop> {
    let asked = ask::day(ctx, "today")?.map(|day| day.to_string());
    let day = sqlx::query_scalar("SELECT coalesce($1::date, (now() AT TIME ZONE 'utc')::date)::text")
        .bind(asked)
        .fetch_one(db)
        .await?;
    Ok(day)
}

async fn linked(db: &mut PgConnection, project: &str, today: &str) -> Result<Record, Stop> {
    let counts: String = sqlx::query_scalar(
        "SELECT json_build_object(\
         'incidents_open', (SELECT count(*) FROM oe_safety_incident WHERE project_id = $1 AND status <> 'closed'), \
         'observations_open', (SELECT count(*) FROM oe_safety_observation WHERE project_id = $1 \
             AND status <> 'closed'), \
         'permits_to_work_active', (SELECT count(*) FROM oe_hse_advanced_ptw WHERE project_id = $1 \
             AND status = 'active'), \
         'corrective_actions_open', (SELECT count(*) FROM oe_hse_advanced_capa WHERE project_id = $1 \
             AND status IN ('open', 'in_progress', 'overdue')), \
         'audits', (SELECT count(*) FROM oe_hse_advanced_audit WHERE project_id = $1), \
         'inspections', (SELECT count(*) FROM oe_cc_inspection WHERE project_id = $1))::text",
    )
    .bind(project)
    .fetch_one(&mut *db)
    .await?;
    let counts: Record = serde_json::from_str(&counts).map_err(|_| Stop::Forward("counts Rust cannot write"))?;
    let serious: Vec<String> = sqlx::query_scalar(
        "SELECT i.id::text FROM oe_safety_incident i WHERE i.project_id = $1 AND i.status <> 'closed' \
         AND i.severity IN ('major', 'severe', 'critical') AND NOT EXISTS (SELECT 1 FROM oe_hsef_link l \
         WHERE l.project_id = i.project_id AND l.link_kind = 'safety_incident' AND l.link_id = i.id::text)",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    let conditions = conditions(db, project, today).await?;
    let open = |c: &&Condition| OPEN_CONDITIONS.contains(&c.status.as_str());
    Ok(crate::change::object(json!({
        "incidents_open": counts.get("incidents_open"),
        "incidents_serious_open_unlinked": serious.len(),
        "serious_unlinked_ids": serious,
        "observations_open": counts.get("observations_open"),
        "permits_to_work_active": counts.get("permits_to_work_active"),
        "corrective_actions_open": counts.get("corrective_actions_open"),
        "audits": counts.get("audits"),
        "inspections": counts.get("inspections"),
        "permit_conditions_hse": conditions.len(),
        "permit_conditions_hse_open": conditions.iter().filter(open).count(),
        "permit_conditions_hse_overdue": conditions.iter().filter(|c| c.overdue && open(c)).count(),
    })))
}

pub(crate) async fn summary(ctx: Ctx, _: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    let today = today(&ctx, &mut db).await?;
    Reply::json(&linked(&mut db, ctx.project()?, &today).await?)
}

struct Item {
    id: String,
    topic: String,
    title: String,
    obligation: String,
    status: String,
    owned: bool,
    due: Option<String>,
    overdue: bool,
    soon: bool,
}

impl Item {
    fn done(&self) -> bool {
        matches!(self.status.as_str(), "met" | "waived" | "not_applicable")
    }
}

type ItemRow = (String, String, String, String, String, bool, Option<String>, bool, bool);

async fn items(db: &mut PgConnection, project: &str, today: &str, warn: Option<i64>) -> Result<Vec<Item>, Stop> {
    let rows: Vec<ItemRow> = sqlx::query_as(
        "SELECT id::text, topic, title, obligation, status, \
         responsible_user_id IS NOT NULL OR responsible_party ~ '\\S', due_date::text, \
         coalesce(due_date < $2::date, false), coalesce(due_date - $2::date <= $3::bigint, false) \
         FROM oe_hsef_item WHERE project_id = $1",
    )
    .bind(project)
    .bind(today)
    .bind(warn)
    .fetch_all(db)
    .await?;
    let item = |(id, topic, title, obligation, status, owned, due, overdue, soon): ItemRow| Item {
        id,
        topic,
        title,
        obligation,
        status,
        owned,
        due,
        overdue,
        soon,
    };
    Ok(rows.into_iter().map(item).collect())
}

#[derive(sqlx::FromRow)]
struct Role {
    id: String,
    role_code: String,
    status: String,
    in_force: bool,
    unqualified: bool,
    expired: bool,
}

async fn roles(db: &mut PgConnection, project: &str, today: &str) -> Result<Vec<Role>, Stop> {
    let rows = sqlx::query_as(
        "SELECT id::text AS id, role_code, status, status = 'appointed' AND coalesce(appointed_on <= $2::date, true) \
         AND coalesce(ends_on >= $2::date, true) AS in_force, NOT qualification ~ '\\S' AS unqualified, \
         coalesce(qualification_valid_until < $2::date, false) AS expired FROM oe_hsef_role WHERE project_id = $1",
    )
    .bind(project)
    .bind(today)
    .fetch_all(db)
    .await?;
    Ok(rows)
}

fn finding(code: &str, severity: &str, about: &str, params: Value) -> Value {
    json!({"code": code, "severity": severity, "ref": about, "params": params})
}

/// `validation_payload`: every finding with its code.
async fn findings(
    db: &mut PgConnection,
    project: &str,
    frame: &Record,
    catalogue: &Record,
    today: &str,
) -> Result<Vec<Value>, Stop> {
    let duties = Duties::of(frame, catalogue);
    let figures = catalogue.get("thresholds").and_then(Value::as_object);
    let figure = |name| figures.and_then(|figures| whole(figures, name));
    let mut out = Vec::new();
    let roles = roles(db, project, today).await?;
    let kinds = entries(catalogue, "role_kinds");
    for kind in &kinds {
        let trigger = kind.get("required_when").and_then(Value::as_str);
        let code = text(kind, "code");
        if trigger.is_some()
            && duties.get(trigger) == Some(true)
            && !roles.iter().any(|role| role.in_force && role.role_code == code)
        {
            let coordinator = text(kind, "party") == "coordinator";
            let finds = if coordinator { "coordinator_missing" } else { "required_role_missing" };
            out.push(finding(finds, "error", code, json!({})));
        }
    }
    for role in &roles {
        let kind = kinds.iter().find(|kind| text(kind, "code") == role.role_code);
        let needs = kind.is_some_and(|kind| kind.get("qualification_required") == Some(&Value::Bool(true)));
        if needs && role.status == "appointed" {
            let params = json!({"role": role.role_code});
            if role.unqualified {
                out.push(finding("role_without_qualification", "warning", &role.id, params));
            } else if role.expired {
                out.push(finding("role_qualification_expired", "warning", &role.id, params));
            }
        }
    }
    if duties.advance_notice == Some(true) && frame.get("advance_notice_sent_on").is_none_or(Value::is_null) {
        let planned = frame.get("planned_start").and_then(Value::as_str);
        let late: bool = sqlx::query_scalar("SELECT coalesce($1::date - $2::date < $3::bigint, false)")
            .bind(planned)
            .bind(today)
            .bind(figure("advance_notice_lead_days"))
            .fetch_one(&mut *db)
            .await?;
        let severity = if late { "error" } else { "warning" };
        out.push(finding("advance_notice_missing", severity, "advance_notice", json!({})));
    }
    let plan = text(frame, "plan_status");
    if duties.plan == Some(true) && !matches!(plan, "issued" | "in_force") {
        out.push(finding("plan_missing", "error", "plan", json!({"status": plan})));
    }
    let later = text(frame, "later_works_status");
    if duties.later_works_file == Some(true) && later != "complete" {
        out.push(finding("later_works_file_missing", "warning", "later_works_file", json!({"status": later})));
    }
    for item in items(db, project, today, figure("item_due_warn_days")).await? {
        if item.done() {
            continue;
        }
        if item.obligation == "mandatory" && !item.owned {
            out.push(finding("item_without_owner", "warning", &item.id, json!({"title": item.title})));
        }
        if let Some(due) = &item.due {
            let params = json!({"title": item.title, "due": due});
            if item.overdue {
                out.push(finding("item_overdue", "warning", &item.id, params));
            } else if item.soon {
                out.push(finding("item_due_soon", "info", &item.id, params));
            }
        }
    }
    for condition in conditions(db, project, today).await?.iter().filter(|c| !c.linked) {
        let params = json!({"number": condition.number});
        out.push(finding("permit_condition_unconsolidated", "warning", &condition.id, params));
    }
    let summary = linked(db, project, today).await?;
    for incident in summary.get("serious_unlinked_ids").and_then(Value::as_array).into_iter().flatten() {
        let about = incident.as_str().unwrap_or_default();
        out.push(finding("serious_incident_unlinked", "warning", about, json!({})));
    }
    Ok(out)
}

/// The frame of the project with its catalogue, or the refusal of a project without one.
async fn framed(ctx: &Ctx) -> Result<(Record, Record), Stop> {
    let frame = found(ctx).await?.ok_or_else(|| missing(ctx, "frame_missing"))?;
    let catalogue = catalogue(ctx, Some(&frame)).await?;
    Ok((frame, catalogue))
}

pub(crate) async fn readiness(ctx: Ctx, _: Principal) -> Outcome {
    let (frame, catalogue) = framed(&ctx).await?;
    let project = ctx.project()?;
    let mut db = ctx.pool.acquire().await?;
    let today = today(&ctx, &mut db).await?;
    let duties = Duties::of(&frame, &catalogue);
    let items = items(&mut db, project, &today, None).await?;
    let roles = roles(&mut db, project, &today).await?;
    let held = |code: &str| roles.iter().any(|role| role.in_force && role.role_code == code);
    let mut out = Vec::new();
    for topic in entries(&catalogue, "topics") {
        let code = text(topic, "code");
        let basis = topic.get("basis").and_then(Value::as_str).unwrap_or("items");
        let criterion = topic.get("criterion").and_then(Value::as_str);
        if criterion.is_none() && basis != "permits" {
            continue;
        }
        let (state, detail) = match basis {
            "items" => {
                let rows: Vec<&Item> = items.iter().filter(|item| item.topic == code).collect();
                let mandatory = |item: &&&Item| item.obligation == "mandatory";
                let state = if !rows.iter().any(|item| item.obligation == "mandatory") {
                    "unknown"
                } else if rows.iter().filter(mandatory).any(|item| !item.done()) {
                    "not_met"
                } else if rows.iter().any(|item| item.obligation != "mandatory" && !item.done()) {
                    "warning"
                } else {
                    "met"
                };
                let done = rows.iter().filter(|item| item.done()).count();
                (state, format!("{done}/{}", rows.len()))
            }
            "roles" => {
                let required: Vec<(&str, Option<bool>)> = entries(&catalogue, "role_kinds")
                    .into_iter()
                    .map(|kind| {
                        let trigger = kind.get("required_when").and_then(Value::as_str);
                        let required = trigger.map_or(Some(false), |trigger| duties.get(Some(trigger)));
                        (text(kind, "code"), required)
                    })
                    .collect();
                let lacking: Vec<&str> = required
                    .iter()
                    .filter(|(code, required)| *required == Some(true) && !held(code))
                    .map(|(code, _)| *code)
                    .collect();
                let state = if !lacking.is_empty() {
                    "not_met"
                } else if required.iter().any(|(code, required)| required.is_none() && !held(code)) {
                    "unknown"
                } else {
                    "met"
                };
                (state, lacking.join(","))
            }
            _ => {
                let all = conditions(&mut db, project, &today).await?;
                let missing = all.iter().filter(|c| !c.linked).count();
                if all.is_empty() {
                    ("unknown", "no_conditions".to_owned())
                } else if missing > 0 {
                    ("not_met", missing.to_string())
                } else {
                    let waiting = all.iter().any(|c| c.before_start && OPEN_CONDITIONS.contains(&c.status.as_str()));
                    (if waiting { "warning" } else { "met" }, all.len().to_string())
                }
            }
        };
        out.push(json!({
            "code": criterion.filter(|criterion| !criterion.is_empty()).unwrap_or(code),
            "topic": code,
            "criterion": criterion,
            "state": state,
            "detail": detail,
            "label": label(topic),
        }));
    }
    Reply::json(&json!({"frame_state": frame.get("state"), "items": out, "duties": duties.shown()}))
}

/// `HSE_FRAME_RULES`: the key, the codes it reports and its severity.
const RULES: [(&str, &[&str], &str); 9] = [
    ("coordinator_appointed", &["coordinator_missing", "required_role_missing"], "error"),
    ("advance_notice_sent", &["advance_notice_missing"], "error"),
    ("plan_issued", &["plan_missing"], "error"),
    ("later_works_file_complete", &["later_works_file_missing"], "warning"),
    ("item_has_owner", &["item_without_owner"], "warning"),
    ("item_not_overdue", &["item_overdue"], "warning"),
    ("role_qualified", &["role_without_qualification", "role_qualification_expired"], "warning"),
    ("permit_conditions_consolidated", &["permit_condition_unconsolidated"], "warning"),
    ("serious_incident_linked", &["serious_incident_unlinked"], "warning"),
];

pub(crate) async fn validation(ctx: Ctx, _: Principal) -> Outcome {
    let (frame, catalogue) = framed(&ctx).await?;
    let mut db = ctx.pool.acquire().await?;
    let today = today(&ctx, &mut db).await?;
    let found = findings(&mut db, ctx.project()?, &frame, &catalogue, &today).await?;
    let texts = ctx.texts("modules/hse_frame/messages")?;
    let mut out = Vec::new();
    for (key, codes, severity) in RULES {
        let rule = format!("hse_frame.{key}");
        let hits: Vec<&Value> =
            found.iter().filter(|f| f["code"].as_str().is_some_and(|code| codes.contains(&code))).collect();
        if hits.is_empty() {
            out.push(json!({
                "rule_id": rule,
                "passed": true,
                "severity": severity,
                "message": texts.say("hse_frame.common.ok", &[])?,
                "element_ref": null,
                "suggestion": null,
            }));
        }
        for hit in hits {
            let about = hit["ref"].as_str().unwrap_or_default();
            let mut values = vec![("ref", about)];
            let params = hit["params"].as_object().into_iter().flatten();
            values.extend(params.map(|(name, value)| (name.as_str(), value.as_str().unwrap_or_default())));
            out.push(json!({
                "rule_id": rule,
                "passed": false,
                "severity": severity,
                "message": texts.say(&format!("hse_frame.rules.{key}.fail"), &values)?,
                "element_ref": Some(about).filter(|about| !about.is_empty()),
                "suggestion": texts.say(&format!("hse_frame.rules.{key}.suggestion"), &[])?,
            }));
        }
    }
    page(out, 0, None)
}

pub(crate) async fn submit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let frame = required(&ctx, &mut change).await?;
    if !editable(&frame) {
        let state = format!("{}->submit", text(&frame, "state"));
        return Err(conflict(&ctx, "invalid_transition", Some(&state)));
    }
    let catalogue = catalogue(&ctx, Some(&frame)).await?;
    let today = today(&ctx, change.db()).await?;
    let blockers: Vec<Value> = findings(change.db(), ctx.project()?, &frame, &catalogue, &today)
        .await?
        .into_iter()
        .filter(|finding| finding["severity"] == "error")
        .collect();
    if !blockers.is_empty() {
        return Err(refuse(&ctx, StatusCode::UNPROCESSABLE_ENTITY, "frame_incomplete", None, blockers));
    }
    let now = change.now().await?;
    let mut patch = Patch::of("oe_hsef_frame", frame);
    patch.set("state", "", "in_review".into());
    patch.set("submitted_by", "", user.id.into());
    patch.set("submitted_at", "::timestamptz", now.into());
    let (frame, _) = patch.write(true, &mut change).await?;
    let history = audited(&ctx, "hse_frame.frame", text(&frame, "id"), "submitted", json!({}))?;
    let events = told(&ctx, &["hse_frame.frame.submitted"])?;
    Ok(change.done(Reply::json(&frame)?, history, events))
}
