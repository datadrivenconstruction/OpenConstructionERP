//! The positions of the plan and who fills them, `StaffingService.position_views` and the changes of
//! both. Naming a line manager and confirming a fill stay in Python.

use std::collections::{BTreeMap, HashMap};

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule,
    State, Stop, Update, Written,
    body::{day, flag, id, one_of, stripped, whole},
    catalogues::{self, Pin},
    governance, new_id,
};
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};
use time::Date;

use crate::{
    KIND, NAMED, PHASES,
    absence::log,
    plan::{can, flagged},
    write::{not_in_review, open_for_edit, refuse, refused},
};

macro_rules! at {
    ($path:literal) => {
        concat!("/api/v1/staffing/projects/{project_id}/", $path)
    };
}

const POSITION: &str = "staffing_position";
const FILL: &str = "staffing_fill";
const CUSTOM: &str = "custom";
const SETTABLE: [&str; 4] = ["open", "recruiting", "on_hold", "cancelled"];
const CHANNELS: [&str; 5] = ["internal", "agency", "direct", "framework", "consultant_contract"];
const MOVES: [(&str, &str, &str); 8] = [
    ("open", "recruiting", "recruiting started"),
    ("recruiting", "open", "recruiting stopped"),
    ("open", "on_hold", "put on hold"),
    ("recruiting", "on_hold", "put on hold"),
    ("on_hold", "open", "resumed"),
    ("open", "cancelled", "cancelled"),
    ("recruiting", "cancelled", "cancelled"),
    ("on_hold", "cancelled", "cancelled"),
];
const UNPROCESSABLE: StatusCode = StatusCode::UNPROCESSABLE_ENTITY;

// --- what the reader may do ---

/// `Actor`. A view that Python builds without one grants nothing.
#[derive(Default)]
struct Rights {
    user: Option<String>,
    edit: bool,
    manage: bool,
    may_assign: bool,
}

async fn rights(ctx: &Ctx, user: &Principal) -> Result<Rights, Stop> {
    let mut may_assign = ctx.holds(user, "staffing.personnel.assign")?;
    if !may_assign
        && ctx.holds(user, "staffing.personnel.edit")?
        && let Some(model) = governance::catalogue(ctx).await?
        && let Some(host) = model.host("staffing")
    {
        may_assign = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_governance_area WHERE project_id = $1 AND NOT retired \
              AND code = $2 AND $3 IN (owner_user_id, deputy_user_id))",
        )
        .bind(ctx.project()?)
        .bind(&host.area)
        .bind(&user.id)
        .fetch_one(&ctx.pool)
        .await?;
    }
    Ok(Rights {
        user: Some(user.id.clone()),
        edit: ctx.holds(user, "staffing.edit")?,
        manage: ctx.holds(user, "staffing.manage")?,
        may_assign,
    })
}

// --- the staffing model of the plan ---

#[derive(FromRow)]
struct PlanPin {
    id: String,
    status: String,
    catalogue_source: String,
    catalogue_id: String,
    catalogue_version: i32,
}

async fn plan_pin(ctx: &Ctx, db: &mut PgConnection) -> Result<Option<PlanPin>, Stop> {
    Ok(sqlx::query_as(
        "SELECT id, status, catalogue_source, catalogue_id, catalogue_version FROM oe_staffing_plan \
          WHERE project_id = $1",
    )
    .bind(ctx.project()?)
    .fetch_optional(db)
    .await?)
}

fn model_of(ctx: &Ctx, plan: &PlanPin) -> Result<Value, Stop> {
    let pin = Pin {
        catalogue_source: plan.catalogue_source.clone(),
        catalogue_id: plan.catalogue_id.clone(),
        catalogue_version: plan.catalogue_version,
    };
    let body = catalogues::pinned(ctx, KIND, &pin, NAMED)?;
    serde_json::to_value(&*body).map_err(|_| Stop::Forward("a staffing model that cannot be read"))
}

fn entries<'a>(model: &'a Value, name: &str) -> &'a [Value] {
    model.get(name).and_then(Value::as_array).map_or(&[], Vec::as_slice)
}

fn entry<'a>(model: &'a Value, list: &str, code: &str) -> Option<&'a Value> {
    entries(model, list).iter().find(|row| row.get("code").and_then(Value::as_str) == Some(code))
}

fn words<'a>(row: &'a Value, name: &str) -> impl Iterator<Item = &'a str> {
    entries(row, name).iter().filter_map(Value::as_str)
}

// --- who is cleared to work, `StaffingService.people` ---

#[derive(FromRow)]
struct Assigned {
    member: String,
    role_code: Option<String>,
    status: String,
    from_date: Date,
}

#[derive(FromRow)]
struct Paper {
    file: String,
    kind: String,
    waived: bool,
    held: bool,
    status: Option<String>,
    valid_until: Option<Date>,
}

async fn cleared(ctx: &Ctx, db: &mut PgConnection, model: &Value) -> Result<HashMap<String, bool>, Stop> {
    let project = ctx.project()?;
    let assigned: Vec<Assigned> = sqlx::query_as(
        "SELECT f.roster_member_id AS member, p.role_code, f.status, f.from_date FROM oe_staffing_fill f \
           LEFT JOIN oe_staffing_position p ON p.id = f.position_id AND p.project_id = f.project_id \
          WHERE f.project_id = $1 AND f.status <> 'ended' AND f.roster_member_id IS NOT NULL \
          ORDER BY f.from_date, f.id",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    let files: Vec<(String, String, String, bool)> = sqlx::query_as(
        "SELECT roster_member_id, id, employment_basis, nationality_required FROM oe_staffing_file \
          WHERE project_id = $1 AND roster_member_id IS NOT NULL ORDER BY created_at",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    let papers: Vec<Paper> = sqlx::query_as(
        "SELECT d.personnel_file_id AS file, d.document_kind AS kind, d.waived, c.id IS NOT NULL AS held, \
                c.status, c.valid_until FROM oe_staffing_document d \
           LEFT JOIN oe_credentials_credential c ON c.id = d.credential_id AND c.project_id = d.project_id \
          WHERE d.project_id = $1 ORDER BY d.document_kind",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    let today: Date = sqlx::query_scalar("SELECT (now() AT TIME ZONE 'UTC')::date").fetch_one(&mut *db).await?;
    let mut people: BTreeMap<&str, Vec<&Assigned>> = BTreeMap::new();
    for row in &assigned {
        people.entry(&row.member).or_default().push(row);
    }
    let mut out = HashMap::new();
    for (member, own) in people {
        let file = files.iter().rev().find(|file| file.0 == member);
        let mut required: Vec<&str> = Vec::new();
        for role in own.iter().filter_map(|row| entry(model, "roles", row.role_code.as_deref()?)) {
            for kind in words(role, "required_document_kinds") {
                if !required.contains(&kind) {
                    required.push(kind);
                }
            }
        }
        let extra = [
            (file.is_some_and(|file| file.2 == "posted_worker"), "a1_posting_certificate"),
            (file.is_some_and(|file| file.3), "work_permit"),
        ];
        for (wanted, kind) in extra {
            if wanted && entry(model, "document_kinds", kind).is_some() && !required.contains(&kind) {
                required.push(kind);
            }
        }
        let confirmed = own.iter().filter(|row| row.status == "confirmed").map(|row| row.from_date).min();
        let start = confirmed.or_else(|| own.iter().map(|row| row.from_date).min());
        let on = start.map_or(today, |start| start.max(today));
        let good = required.iter().all(|kind| {
            let paper = file.and_then(|file| papers.iter().rev().find(|p| p.file == file.1 && p.kind == *kind));
            paper.is_some_and(|paper| {
                let stopped = matches!(paper.status.as_deref(), Some("revoked" | "suspended"));
                paper.waived || (paper.held && !stopped && paper.valid_until.is_none_or(|until| until >= on))
            })
        });
        out.insert(member.to_owned(), good);
    }
    Ok(out)
}

// --- the views ---

#[derive(FromRow)]
struct Position {
    id: String,
    role_code: String,
    custom_label: String,
    organisation: String,
    phase: String,
    title: String,
    fte: String,
    headcount: i32,
    entry_date: Option<Date>,
    exit_date: Option<Date>,
    required_before: Option<String>,
    key_role: bool,
    handover_role: bool,
    status: String,
    recruiting_channel: Option<String>,
    owner_user_id: Option<String>,
    resource_request_id: Option<String>,
    contract_id: Option<String>,
    rfq_id: Option<String>,
    notes: String,
    covered: String,
    filled: bool,
}

#[derive(FromRow)]
struct Fill {
    id: String,
    position_id: String,
    member: Option<String>,
    share: String,
    from_date: Date,
    to_date: Option<Date>,
    status: String,
    name: Option<String>,
}

fn fill_refusal(action: &str, fill: &Fill, plan: &str, edit: bool, own: bool) -> Option<&'static str> {
    if !edit {
        return Some("edit_permission_required");
    }
    if plan == "in_review" {
        return Some("plan_in_review");
    }
    let status = fill.status.as_str();
    match action {
        "confirm" if status == "confirmed" => Some("already_in_state"),
        "confirm" if status != "proposed" => Some("invalid_transition"),
        "confirm" if fill.member.is_none() => Some("fill_anonymised"),
        "confirm" => own.then_some("owner_cannot_confirm_own_fill"),
        "end" if status == "ended" => Some("already_in_state"),
        "end" => (status != "confirmed").then_some("fill_not_confirmed"),
        _ => (status != "proposed").then_some("fill_not_proposed"),
    }
}

fn status_refusal(stored: &str, target: &str, plan: &str, edit: bool) -> Option<&'static str> {
    if !edit {
        Some("edit_permission_required")
    } else if plan == "in_review" {
        Some("plan_in_review")
    } else if stored == target {
        Some("already_in_state")
    } else {
        (!MOVES.iter().any(|row| row.0 == stored && row.1 == target)).then_some("invalid_transition")
    }
}

fn request_refusal(position: &Position, edit: bool) -> Option<&'static str> {
    if !edit {
        Some("edit_permission_required")
    } else if position.status != "recruiting" {
        Some("position_not_recruiting")
    } else if position.resource_request_id.is_some() {
        Some("resource_request_exists")
    } else {
        (position.entry_date.is_none() || position.exit_date.is_none()).then_some("position_dates_required")
    }
}

async fn views(ctx: &Ctx, rights: &Rights, db: &mut PgConnection) -> Result<Vec<Value>, Stop> {
    let project = ctx.project()?;
    let positions: Vec<Position> = sqlx::query_as(
        "SELECT p.id, p.role_code, p.custom_label, p.organisation, p.phase, p.title, p.fte::text AS fte, \
                p.headcount, p.entry_date, p.exit_date, p.required_before, p.key_role, p.handover_role, p.status, \
                p.recruiting_channel, p.owner_user_id, p.resource_request_id, p.contract_id, p.rfq_id, p.notes, \
                COALESCE(c.total, 0)::text AS covered, COALESCE(c.total, 0) >= p.fte * p.headcount AS filled \
           FROM oe_staffing_position p LEFT JOIN LATERAL (\
                SELECT sum(f.fte_share) AS total FROM oe_staffing_fill f \
                 WHERE f.project_id = p.project_id AND f.position_id = p.id AND f.status = 'confirmed' \
                   AND (p.entry_date IS NULL OR (f.from_date <= p.entry_date \
                        AND (f.to_date IS NULL OR p.entry_date <= f.to_date)))) c ON TRUE \
          WHERE p.project_id = $1 ORDER BY p.sort_order, p.entry_date, p.id",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    let fills: Vec<Fill> = sqlx::query_as(
        "SELECT f.id, f.position_id, f.roster_member_id AS member, f.fte_share::text AS share, f.from_date, \
                f.to_date, f.status, m.display_name AS name FROM oe_staffing_fill f \
           LEFT JOIN oe_teams_roster_member m ON m.id = f.roster_member_id AND m.project_id = f.project_id \
          WHERE f.project_id = $1 ORDER BY f.from_date, f.id",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    let plan = plan_pin(ctx, db).await?;
    let good = match &plan {
        Some(plan) => cleared(ctx, db, &model_of(ctx, plan)?).await?,
        None => HashMap::new(),
    };
    let stage = plan.as_ref().map_or("draft", |plan| plan.status.as_str());
    let day = |day: Option<Date>| day.map(|day| day.to_string());
    let mut out = Vec::with_capacity(positions.len());
    for p in &positions {
        let own_position = rights.user.is_some() && p.owner_user_id == rights.user && !rights.may_assign;
        let mut rows = Vec::new();
        for f in fills.iter().filter(|f| f.position_id == p.id) {
            let one = |action: &str| {
                flagged(
                    fill_refusal(action, f, stage, rights.edit, own_position),
                    fill_refusal(action, f, stage, true, false),
                )
            };
            rows.push(json!({
                "id": f.id,
                "position_id": f.position_id,
                "roster_member_id": f.member,
                "name": f.name,
                "fte_share": f.share,
                "from_date": f.from_date.to_string(),
                "to_date": day(f.to_date),
                "status": f.status,
                "cleared_to_work": f.member.as_ref().and_then(|member| good.get(member)),
                "can": {"confirm": one("confirm"), "end": one("end"), "delete": one("delete")},
            }));
        }
        let effective = match p.status.as_str() {
            "on_hold" | "cancelled" => p.status.as_str(),
            _ if p.filled => "filled",
            stored => stored,
        };
        let mut status = Map::new();
        for target in SETTABLE {
            let refused = status_refusal(&p.status, target, stage, rights.edit);
            let state = status_refusal(&p.status, target, stage, true);
            status.insert(target.to_owned(), flagged(refused, state));
        }
        let (gate, why) = if !rights.manage {
            (false, "manage_permission_required")
        } else {
            (p.status == "open", "gate_fields_frozen")
        };
        out.push(json!({
            "id": p.id,
            "role_code": p.role_code,
            "custom_label": p.custom_label,
            "organisation": p.organisation,
            "phase": p.phase,
            "title": p.title,
            "fte": p.fte,
            "headcount": p.headcount,
            "entry_date": day(p.entry_date),
            "exit_date": day(p.exit_date),
            "required_before": p.required_before,
            "key_role": p.key_role,
            "handover_role": p.handover_role,
            "status": effective,
            "stored_status": p.status,
            "recruiting_channel": p.recruiting_channel,
            "owner_user_id": p.owner_user_id,
            "resource_request_id": p.resource_request_id,
            "contract_id": p.contract_id,
            "rfq_id": p.rfq_id,
            "notes": p.notes,
            "covered_fte": p.covered,
            "fills": rows,
            "can": {
                "gate_fields": can(gate, why, (!gate).then_some(why)),
                "status": status,
                "request_resource": flagged(request_refusal(p, rights.edit), request_refusal(p, true)),
            },
        }));
    }
    Ok(out)
}

fn found(views: Vec<Value>, row: &str) -> Result<Value, Stop> {
    let view = views.into_iter().find(|view| view.get("id").and_then(Value::as_str) == Some(row));
    view.ok_or(Stop::Forward("a position that is not in its own plan"))
}

fn found_fill(views: Vec<Value>, row: &str) -> Result<Value, Stop> {
    let fills = views.into_iter().filter_map(|mut view| view.get_mut("fills").map(Value::take));
    let fills = fills.filter_map(|fills| match fills {
        Value::Array(fills) => Some(fills),
        _ => None,
    });
    let fill = fills.flatten().find(|fill| fill.get("id").and_then(Value::as_str) == Some(row));
    fill.ok_or(Stop::Forward("a fill that is not in its own plan"))
}

#[derive(serde::Serialize)]
struct Page {
    items: Vec<Value>,
    total: usize,
    offset: usize,
    limit: usize,
}

async fn list_positions(ctx: Ctx, user: Principal) -> Outcome {
    let rights = rights(&ctx, &user).await?;
    let mut db = ctx.pool.acquire().await?;
    let items = views(&ctx, &rights, &mut db).await?;
    let total = items.len();
    Reply::json(&Page { items, total, offset: 0, limit: total })
}

/// `org_chart`: per phase, per organisation, the positions with their people.
async fn org_chart(ctx: Ctx, _: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    let mut phases = Map::new();
    for view in views(&ctx, &Rights::default(), &mut db).await? {
        if view["status"] == "cancelled" {
            continue;
        }
        let people: Vec<Value> = entries(&view, "fills")
            .iter()
            .filter(|fill| fill["status"] != "ended")
            .map(|fill| json!({"name": fill["name"], "fte_share": fill["fte_share"], "status": fill["status"]}))
            .collect();
        let text = |name: &str| view[name].as_str().unwrap_or_default().to_owned();
        let row = json!({
            "position_id": view["id"],
            "role_code": view["role_code"],
            "custom_label": view["custom_label"],
            "title": view["title"],
            "key_role": view["key_role"],
            "vacant": view["status"] != "filled",
            "people": people,
        });
        let organisations = phases.entry(text("phase")).or_insert_with(|| Value::Object(Map::new()));
        if let Value::Object(organisations) = organisations
            && let Value::Array(rows) = organisations.entry(text("organisation")).or_insert_with(|| json!([]))
        {
            rows.push(row);
        }
    }
    let phases: Vec<Value> = phases
        .into_iter()
        .map(|(phase, organisations)| {
            let organisations: Vec<Value> = match organisations {
                Value::Object(map) => map,
                _ => Map::new(),
            }
            .into_iter()
            .map(|(organisation, positions)| json!({"organisation": organisation, "positions": positions}))
            .collect();
            json!({"phase": phase, "organisations": organisations})
        })
        .collect();
    Reply::json(&json!({"phases": phases}))
}

// --- a position ---

/// A decimal written plainly, which Python writes back the way it came.
fn share(value: &Value) -> Option<String> {
    let text = match value {
        Value::String(text) => text.clone(),
        Value::Number(number) => number.as_u64()?.to_string(),
        _ => return None,
    };
    let (whole, part) = text.split_once('.').map_or((text.as_str(), None), |(whole, part)| (whole, Some(part)));
    let digits = |text: &str| !text.is_empty() && text.len() <= 12 && text.bytes().all(|b| b.is_ascii_digit());
    let plain = digits(whole) && part.is_none_or(digits) && (whole.len() == 1 || !whole.starts_with('0'));
    plain.then_some(text)
}

/// `_fte_error`: above zero, at most one, two decimals.
fn share_error(text: &str) -> Option<&'static str> {
    let (whole, part) = text.split_once('.').unwrap_or((text, ""));
    let part = part.trim_end_matches('0');
    let in_range = (whole == "0" && !part.is_empty()) || (whole == "1" && part.is_empty());
    if !in_range { Some("fte_out_of_range") } else { (part.len() > 2).then_some("fte_precision") }
}

fn code(most: usize) -> impl Fn(&Value) -> Option<String> {
    move |value| {
        stripped(1, most)(value).filter(|text| {
            !text.starts_with('_') && text.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
        })
    }
}

/// `PositionIn` and `PositionPatch`: the outer `Option` says whether the field was sent.
struct Sent {
    role_code: Option<Option<String>>,
    phase: Option<Option<String>>,
    custom_label: Option<Option<String>>,
    organisation: Option<Option<String>>,
    title: Option<Option<String>>,
    fte: Option<Option<String>>,
    headcount: Option<Option<i64>>,
    entry_date: Option<Option<Date>>,
    exit_date: Option<Option<Date>>,
    required_before: Option<Option<String>>,
    key_role: Option<Option<bool>>,
    handover_role: Option<Option<bool>>,
    recruiting_channel: Option<Option<String>>,
    owner_user_id: Option<Option<String>>,
    contract_id: Option<Option<String>>,
    rfq_id: Option<Option<String>>,
    notes: Option<Option<String>>,
    sort_order: Option<Option<i64>>,
    status: Option<Option<String>>,
}

const FIELDS: [&str; 18] = [
    "role_code",
    "phase",
    "custom_label",
    "organisation",
    "title",
    "fte",
    "headcount",
    "entry_date",
    "exit_date",
    "required_before",
    "key_role",
    "handover_role",
    "recruiting_channel",
    "owner_user_id",
    "contract_id",
    "rfq_id",
    "notes",
    "sort_order",
];

fn read(body: &Fields) -> Result<Sent, Stop> {
    Ok(Sent {
        role_code: body.get("role_code", code(64))?.sent(),
        phase: body.get("phase", one_of(&PHASES))?.sent(),
        custom_label: body.get("custom_label", stripped(0, 255))?.sent(),
        organisation: body.get("organisation", code(40))?.sent(),
        title: body.get("title", stripped(0, 255))?.sent(),
        fte: body.get("fte", share)?.sent(),
        headcount: body.get("headcount", whole(1, 999))?.sent(),
        entry_date: body.get("entry_date", day)?.sent(),
        exit_date: body.get("exit_date", day)?.sent(),
        required_before: body.get("required_before", code(64))?.sent(),
        key_role: body.get("key_role", flag)?.sent(),
        handover_role: body.get("handover_role", flag)?.sent(),
        recruiting_channel: body.get("recruiting_channel", one_of(&CHANNELS))?.sent(),
        owner_user_id: body.get("owner_user_id", id)?.sent(),
        contract_id: body.get("contract_id", id)?.sent(),
        rfq_id: body.get("rfq_id", id)?.sent(),
        notes: body.get("notes", stripped(0, 4000))?.sent(),
        sort_order: body.get("sort_order", whole(0, 100_000))?.sent(),
        status: None,
    })
}

struct NewPosition(Sent);

impl Input for NewPosition {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&FIELDS)?;
        Ok(Self(read(body)?))
    }
}

struct PositionChange(Sent);

impl Input for PositionChange {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        let mut known = FIELDS.to_vec();
        known.push("status");
        body.only_known(&known)?;
        let mut sent = read(body)?;
        sent.status = body.get("status", stripped(0, 20))?.sent();
        Ok(Self(sent))
    }
}

/// What `_check_position` reads.
struct Checked<'a> {
    role: &'a str,
    phase: &'a str,
    label: &'a str,
    organisation: &'a str,
    fte: &'a str,
    entry: Option<Date>,
    exit: Option<Date>,
}

fn check(ctx: &Ctx, model: &Value, row: &Checked<'_>) -> Result<(), Stop> {
    let role = entry(model, "roles", row.role);
    if row.role == CUSTOM {
        if row.label.is_empty() || row.organisation.is_empty() {
            return refuse(ctx, UNPROCESSABLE, "custom_role_needs_label");
        }
    } else if let Some(role) = role {
        if !words(role, "phases").any(|phase| phase == row.phase) {
            return refuse(ctx, UNPROCESSABLE, "phase_not_for_role");
        }
    } else {
        return refuse(ctx, UNPROCESSABLE, "role_unknown");
    }
    if entry(model, "organisations", row.organisation).is_none() {
        return refuse(ctx, UNPROCESSABLE, "organisation_unknown");
    }
    let dates = row.entry.zip(row.exit).is_some_and(|(entry, exit)| exit < entry);
    match (share_error(row.fte), dates) {
        (None, false) => Ok(()),
        (Some(error), false) => Err(refused(ctx, UNPROCESSABLE, error, &[row.role])?),
        (None, true) => Err(refused(ctx, UNPROCESSABLE, "exit_before_entry", &[row.role])?),
        (Some(_), true) => Err(Stop::Forward("two faults in one position")),
    }
}

fn activity(entity_type: &'static str, row: &str, action: &'static str, metadata: Map<String, Value>) -> Activity {
    Activity { entity_type, entity_id: row.to_owned(), action, module: Some("staffing"), metadata }
}

const SILENT: Events = Events::Silent("staffing publishes nothing for this change");

async fn create_position(ctx: Ctx, user: Principal, new: NewPosition, mut change: Change) -> Result<Written, Stop> {
    let NewPosition(sent) = new;
    let (Some(Some(role_code)), Some(Some(phase))) = (sent.role_code, sent.phase) else {
        return Err(Stop::Forward("a position without a role or a phase"));
    };
    open_for_edit(&ctx, &mut change).await?;
    let plan = plan_pin(&ctx, change.db()).await?.ok_or(Stop::Forward("the plan went away"))?;
    let model = model_of(&ctx, &plan)?;
    let role = entry(&model, "roles", &role_code);
    let text = |name: &str| role.and_then(|role| role.get(name)).and_then(Value::as_str).map(str::to_owned);
    let is_set = |name: &str| role.and_then(|role| role.get(name)).and_then(Value::as_bool).unwrap_or(false);
    let key_role = is_set("key_role");
    let handover_role = is_set("handover_role");
    let tag = text("required_before").filter(|tag| !tag.is_empty() && phase != "operation");
    let rights = rights(&ctx, &user).await?;
    let other = sent.key_role.flatten().is_some_and(|sent| sent != key_role)
        || sent.handover_role.flatten().is_some_and(|sent| sent != handover_role)
        || sent.required_before.as_ref().and_then(Option::as_ref).is_some_and(|sent| Some(sent) != tag.as_ref());
    if !rights.manage && other {
        return refuse(&ctx, StatusCode::FORBIDDEN, "manage_permission_required");
    }
    if sent.owner_user_id.flatten().is_some() {
        return Err(Stop::Forward("a position with a line manager"));
    }
    let label = sent.custom_label.flatten().unwrap_or_default();
    let organisation = sent.organisation.flatten().or_else(|| text("organisation")).unwrap_or_default();
    let fte = sent.fte.flatten().or_else(|| role.map(|_| text("default_fte").unwrap_or_else(|| "1".to_owned())));
    let fte = fte.unwrap_or_else(|| "1".to_owned());
    let entry_date = sent.entry_date.flatten();
    let exit_date = sent.exit_date.flatten();
    let checked = Checked {
        role: &role_code,
        phase: &phase,
        label: &label,
        organisation: &organisation,
        fte: &fte,
        entry: entry_date,
        exit: exit_date,
    };
    check(&ctx, &model, &checked)?;
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_staffing_position \
         (id, created_at, updated_at, project_id, plan_id, role_code, custom_label, organisation, phase, title, fte, \
          headcount, entry_date, exit_date, required_before, key_role, handover_role, status, recruiting_channel, \
          contract_id, rfq_id, notes, sort_order) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::numeric, $10, $11, $12, $13, $14, $15, 'open', $16, \
                $17, $18, $19, $20 FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(ctx.project()?)
    .bind(&plan.id)
    .bind(&role_code)
    .bind(&label)
    .bind(&organisation)
    .bind(&phase)
    .bind(sent.title.flatten().unwrap_or_default())
    .bind(&fte)
    .bind(sent.headcount.flatten().unwrap_or(1) as i32)
    .bind(entry_date)
    .bind(exit_date)
    .bind(sent.required_before.flatten().or(tag))
    .bind(sent.key_role.flatten().unwrap_or(key_role))
    .bind(sent.handover_role.flatten().unwrap_or(handover_role))
    .bind(sent.recruiting_channel.flatten())
    .bind(sent.contract_id.flatten())
    .bind(sent.rfq_id.flatten())
    .bind(sent.notes.flatten().unwrap_or_default())
    .bind(sent.sort_order.flatten().unwrap_or(0) as i32)
    .execute(change.db())
    .await?;
    let mut view = found(views(&ctx, &rights, change.db()).await?, &row)?;
    // The row Python answers with is the one it has just made, with the share as it was given.
    view["fte"] = fte.into();
    let mut metadata = Map::new();
    metadata.insert("role".to_owned(), role_code.into());
    metadata.insert("owner_user_id".to_owned(), Value::Null);
    let reply = Reply::json(&view)?.created();
    let history = History::Rows(vec![activity(POSITION, &row, "position_created", metadata)]);
    Ok(change.done(reply, history, SILENT))
}

#[derive(FromRow)]
struct Stored {
    role_code: String,
    phase: String,
    custom_label: String,
    organisation: String,
    title: String,
    fte: String,
    headcount: i32,
    entry_date: Option<Date>,
    exit_date: Option<Date>,
    required_before: Option<String>,
    key_role: bool,
    handover_role: bool,
    status: String,
    recruiting_channel: Option<String>,
    owner_user_id: Option<String>,
    contract_id: Option<String>,
    rfq_id: Option<String>,
    notes: String,
    sort_order: i32,
}

async fn stored(ctx: &Ctx, change: &mut Change, row: &str) -> Result<Stored, Stop> {
    let found: Option<Stored> = sqlx::query_as(
        "SELECT role_code, phase, custom_label, organisation, title, fte::text AS fte, headcount, entry_date, \
                exit_date, required_before, key_role, handover_role, status, recruiting_channel, owner_user_id, \
                contract_id, rfq_id, notes, sort_order FROM oe_staffing_position \
          WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(row)
    .bind(ctx.project()?)
    .fetch_optional(change.db())
    .await?;
    match found {
        Some(found) => Ok(found),
        None => refuse(ctx, StatusCode::NOT_FOUND, "position_not_found"),
    }
}

/// The value a field that cannot be empty ends up with.
fn kept<T: Clone>(sent: &Option<Option<T>>, old: &T) -> Result<T, Stop> {
    match sent {
        None => Ok(old.clone()),
        Some(Some(new)) => Ok(new.clone()),
        Some(None) => Err(Stop::Forward("null for a field that cannot be empty")),
    }
}

async fn update_position(ctx: Ctx, user: Principal, sent: PositionChange, mut change: Change) -> Result<Written, Stop> {
    let PositionChange(sent) = sent;
    let row = ctx.id("position_id")?;
    let old = stored(&ctx, &mut change, row).await?;
    let role_code = kept(&sent.role_code, &old.role_code)?;
    let phase = kept(&sent.phase, &old.phase)?;
    let label = kept(&sent.custom_label, &old.custom_label)?;
    let organisation = kept(&sent.organisation, &old.organisation)?;
    let title = kept(&sent.title, &old.title)?;
    let fte = kept(&sent.fte, &old.fte)?;
    let headcount = kept(&sent.headcount.map(|new| new.map(|new| new as i32)), &old.headcount)?;
    let key_role = kept(&sent.key_role, &old.key_role)?;
    let handover_role = kept(&sent.handover_role, &old.handover_role)?;
    let notes = kept(&sent.notes, &old.notes)?;
    let sort_order = kept(&sent.sort_order.map(|new| new.map(|new| new as i32)), &old.sort_order)?;
    match sent.status.as_ref().and_then(Option::as_deref) {
        Some("filled") => return refuse(&ctx, UNPROCESSABLE, "status_is_derived"),
        Some(_) => return Err(Stop::Forward("a change of state beside other changes")),
        None => {}
    }
    let entry_date = sent.entry_date.unwrap_or(old.entry_date);
    let exit_date = sent.exit_date.unwrap_or(old.exit_date);
    let required_before = sent.required_before.unwrap_or_else(|| old.required_before.clone());
    let channel = sent.recruiting_channel.unwrap_or_else(|| old.recruiting_channel.clone());
    let contract = sent.contract_id.unwrap_or_else(|| old.contract_id.clone());
    let rfq = sent.rfq_id.unwrap_or_else(|| old.rfq_id.clone());
    open_for_edit(&ctx, &mut change).await?;
    let plan = plan_pin(&ctx, change.db()).await?.ok_or(Stop::Forward("the plan went away"))?;
    let model = model_of(&ctx, &plan)?;
    let rights = rights(&ctx, &user).await?;
    if key_role != old.key_role || handover_role != old.handover_role || required_before != old.required_before {
        if !rights.manage {
            return refuse(&ctx, StatusCode::FORBIDDEN, "manage_permission_required");
        }
        if old.status != "open" {
            return refuse(&ctx, StatusCode::CONFLICT, "gate_fields_frozen");
        }
    }
    if sent.owner_user_id.as_ref().is_some_and(|new| *new != old.owner_user_id) {
        return Err(Stop::Forward("a change of the line manager"));
    }
    let checked = Checked {
        role: &role_code,
        phase: &phase,
        label: &label,
        organisation: &organisation,
        fte: &fte,
        entry: entry_date,
        exit: exit_date,
    };
    check(&ctx, &model, &checked)?;
    let mut update = Update::new("oe_staffing_position");
    update.set("role_code", &old.role_code, role_code);
    update.set("phase", &old.phase, phase);
    update.set("custom_label", &old.custom_label, label);
    update.set("organisation", &old.organisation, organisation);
    update.set("title", &old.title, title);
    let other: bool = sqlx::query_scalar("SELECT $1::text::numeric <> $2::text::numeric")
        .bind(&fte)
        .bind(&old.fte)
        .fetch_one(change.db())
        .await?;
    if other {
        update.put("fte", fte, "::text::numeric");
    }
    update.set("headcount", &old.headcount, headcount);
    update.set("entry_date", &old.entry_date, entry_date);
    update.set("exit_date", &old.exit_date, exit_date);
    update.set("required_before", &old.required_before, required_before);
    update.set("key_role", &old.key_role, key_role);
    update.set("handover_role", &old.handover_role, handover_role);
    update.set("recruiting_channel", &old.recruiting_channel, channel);
    update.set("contract_id", &old.contract_id, contract);
    update.set("rfq_id", &old.rfq_id, rfq);
    update.set("notes", &old.notes, notes);
    update.set("sort_order", &old.sort_order, sort_order);
    update.run(row, change.db()).await?;
    // Unlike a new row, a changed one is read again before Python answers.
    let view = found(views(&ctx, &rights, change.db()).await?, row)?;
    let reply = Reply::json(&view)?;
    let history = History::Rows(vec![activity(POSITION, row, "position_updated", Map::new())]);
    Ok(change.done(reply, history, SILENT))
}

struct Target(String);

impl Input for Target {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["status"])?;
        Ok(Self(body.get("status", stripped(0, 20))?.required()?))
    }
}

async fn set_status(ctx: Ctx, _: Principal, sent: Target, mut change: Change) -> Result<Written, Stop> {
    let Target(target) = sent;
    if target == "filled" {
        return refuse(&ctx, UNPROCESSABLE, "status_is_derived");
    }
    let row = ctx.id("position_id")?;
    let old = stored(&ctx, &mut change, row).await?;
    let plan: Option<String> =
        sqlx::query_scalar("SELECT status FROM oe_staffing_plan WHERE project_id = $1 FOR UPDATE")
            .bind(ctx.project()?)
            .fetch_optional(change.db())
            .await?;
    let Some(plan) = plan else {
        return refuse(&ctx, StatusCode::NOT_FOUND, "plan_missing");
    };
    if let Some(reason) = status_refusal(&old.status, &target, &plan, true) {
        return refuse(&ctx, StatusCode::CONFLICT, reason);
    }
    open_for_edit(&ctx, &mut change).await?;
    let why = MOVES.iter().find(|move_| move_.0 == old.status && move_.1 == target);
    let why = why.ok_or(Stop::Forward("a move without a description"))?.2;
    sqlx::query("UPDATE oe_staffing_position SET status = $2, updated_at = clock_timestamp() WHERE id = $1")
        .bind(row)
        .bind(&target)
        .execute(change.db())
        .await?;
    let view = found(views(&ctx, &Rights::default(), change.db()).await?, row)?;
    let reply = Reply::json(&view)?;
    let event = Event {
        name: "staffing.position.status_changed",
        source_module: "staffing",
        object: format!("{POSITION}:{row}"),
        data: json!({"project_id": ctx.project()?, "position_id": row, "from": old.status, "to": target}),
    };
    let history = log(&ctx, POSITION, row, old.status, target, why)?;
    Ok(change.done(reply, history, Events::Send(vec![event])))
}

// --- a fill ---

struct NewFill {
    member: String,
    share: String,
    from_date: Date,
    to_date: Option<Date>,
}

impl Input for NewFill {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["roster_member_id", "fte_share", "from_date", "to_date"])?;
        Ok(Self {
            member: body.get("roster_member_id", id)?.required()?,
            share: body.get("fte_share", share)?.or("1".to_owned())?,
            from_date: body.get("from_date", day)?.required()?,
            to_date: body.get("to_date", day)?.optional(),
        })
    }
}

async fn create_fill(ctx: Ctx, _: Principal, new: NewFill, mut change: Change) -> Result<Written, Stop> {
    not_in_review(&ctx, &mut change).await?;
    let position = ctx.id("position_id")?;
    let known: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_staffing_position WHERE id = $1 AND project_id = $2)")
            .bind(position)
            .bind(ctx.project()?)
            .fetch_one(change.db())
            .await?;
    if !known {
        return refuse(&ctx, StatusCode::NOT_FOUND, "position_not_found");
    }
    let member: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_teams_roster_member WHERE id = $1 AND project_id = $2)")
            .bind(&new.member)
            .bind(ctx.project()?)
            .fetch_one(change.db())
            .await?;
    if !member {
        return refuse(&ctx, StatusCode::NOT_FOUND, "roster_member_not_found");
    }
    let dates = new.to_date.is_some_and(|to| to < new.from_date).then_some("exit_before_entry");
    if let Some(error) = share_error(&new.share).or(dates) {
        return refuse(&ctx, UNPROCESSABLE, error);
    }
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_staffing_fill \
         (id, created_at, updated_at, project_id, position_id, roster_member_id, fte_share, from_date, to_date, status) \
         SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6, $7, 'proposed' FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(ctx.project()?)
    .bind(position)
    .bind(&new.member)
    .bind(&new.share)
    .bind(new.from_date)
    .bind(new.to_date)
    .execute(change.db())
    .await?;
    let mut view = found_fill(views(&ctx, &Rights::default(), change.db()).await?, &row)?;
    view["fte_share"] = new.share.into();
    let reply = Reply::json(&view)?.created();
    let history = History::Rows(vec![activity(FILL, &row, "fill_proposed", Map::new())]);
    Ok(change.done(reply, history, SILENT))
}

async fn end_fill(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    not_in_review(&ctx, &mut change).await?;
    let row = ctx.id("fill_id")?;
    let found: Option<(String, Date, Option<Date>, Date)> = sqlx::query_as(
        "SELECT status, from_date, to_date, (now() AT TIME ZONE 'UTC')::date FROM oe_staffing_fill \
          WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(row)
    .bind(ctx.project()?)
    .fetch_optional(change.db())
    .await?;
    let Some((status, from_date, to_date, today)) = found else {
        return refuse(&ctx, StatusCode::NOT_FOUND, "fill_not_found");
    };
    if status == "ended" {
        return refuse(&ctx, StatusCode::CONFLICT, "already_in_state");
    }
    if status != "confirmed" {
        return refuse(&ctx, StatusCode::CONFLICT, "fill_not_confirmed");
    }
    let end = to_date.filter(|to| *to <= today).unwrap_or(today).max(from_date);
    sqlx::query("UPDATE oe_staffing_fill SET status = 'ended', updated_at = clock_timestamp() WHERE id = $1")
        .bind(row)
        .execute(change.db())
        .await?;
    // Python writes the last day in a second change of the row.
    let mut update = Update::new("oe_staffing_fill");
    update.set("to_date", &to_date, Some(end));
    update.run(row, change.db()).await?;
    let view = found_fill(views(&ctx, &Rights::default(), change.db()).await?, row)?;
    let reply = Reply::json(&view)?;
    let moved = log(&ctx, FILL, row, status, "ended".to_owned(), "fill ended")?;
    let mut metadata = Map::new();
    metadata.insert("to_date".to_owned(), end.to_string().into());
    let history = History::Several(vec![moved, History::Rows(vec![activity(FILL, row, "fill_ended", metadata)])]);
    let event = Event {
        name: "staffing.fill.ended",
        source_module: "staffing",
        object: format!("{FILL}:{row}"),
        data: json!({"project_id": ctx.project()?, "fill_id": row}),
    };
    Ok(change.done(reply, history, Events::Send(vec![event])))
}

pub fn declare(module: Module) -> Module {
    let read = Access::Project { permission: Some("staffing.read"), rule: Rule::Shared };
    let edit = Access::Project { permission: Some("staffing.edit"), rule: Rule::Shared };
    let all = at!("positions");
    let one = at!("positions/{position_id}");
    module
        .get("list_positions", all, read, State::On, list_positions)
        .get("org_chart", at!("org-chart"), read, State::On, org_chart)
        .write_body("create_position", Method::POST, all, edit, State::On, create_position)
        .write_body("update_position", Method::PATCH, one, edit, State::On, update_position)
        .write_body(
            "set_position_status",
            Method::POST,
            at!("positions/{position_id}/status"),
            edit,
            State::On,
            set_status,
        )
        .write_body("create_fill", Method::POST, at!("positions/{position_id}/fills"), edit, State::On, create_fill)
        .write("end_fill", Method::POST, at!("fills/{fill_id}/end"), edit, State::On, end_fill)
}
