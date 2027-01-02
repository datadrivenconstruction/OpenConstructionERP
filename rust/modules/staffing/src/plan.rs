//! The plan header and its settings, `StaffingService.plan_view`.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule, State,
    Stop, Update, Written,
    body::{day, flag},
    governance,
};
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};
use time::Date;

use crate::write::{open_for_edit, refuse, refused};

pub(crate) const PLAN: &str = "staffing_plan";

macro_rules! instant {
    ($column:literal) => {
        concat!(
            "replace(to_char(",
            $column,
            r#" AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"+00:00"'), '.000000+', '+')"#
        )
    };
}

macro_rules! select {
    ($tail:literal) => {
        concat!(
            "SELECT id, catalogue_source, catalogue_id, catalogue_version, status, requires_accommodation, \
            commissioning_date, governance_document_id, submitted_by, ",
            instant!("submitted_at"),
            " AS submitted, approved_by, ",
            instant!("approved_at"),
            " AS approved, approval_source, bound_snapshot::text AS snapshot, version \
       FROM oe_staffing_plan WHERE project_id = $1",
            $tail
        )
    };
}

#[derive(FromRow)]
pub(crate) struct Plan {
    pub(crate) id: String,
    catalogue_source: String,
    catalogue_id: String,
    catalogue_version: i32,
    pub(crate) status: String,
    requires_accommodation: bool,
    commissioning_date: Option<Date>,
    pub(crate) governance_document_id: Option<String>,
    submitted_by: Option<String>,
    submitted: Option<String>,
    approved_by: Option<String>,
    approved: Option<String>,
    approval_source: String,
    snapshot: Option<String>,
    version: i32,
}

pub(crate) async fn locked(ctx: &Ctx, db: &mut PgConnection) -> Result<Plan, Stop> {
    let found: Option<Plan> = sqlx::query_as(select!(" FOR UPDATE")).bind(ctx.project()?).fetch_optional(db).await?;
    match found {
        Some(plan) => Ok(plan),
        None => refuse(ctx, StatusCode::NOT_FOUND, "plan_missing"),
    }
}

// --- what may be done now, `staffing/rules.py` ---

const NOT_APPLICABLE: [&str; 17] = [
    "already_in_state",
    "invalid_transition",
    "status_is_derived",
    "plan_not_editable",
    "plan_not_in_review",
    "approved_by_gate_decision",
    "position_not_recruiting",
    "resource_request_exists",
    "fill_not_confirmed",
    "fill_not_proposed",
    "fill_anonymised",
    "file_not_active",
    "file_not_ended",
    "file_not_held",
    "file_anonymised",
    "document_without_validity",
    "own_file_only",
];

pub(crate) fn can(allowed: bool, reason: &str, state: Option<&str>) -> Value {
    let refused = (!allowed).then_some(reason);
    let applies = state.is_none_or(|state| !NOT_APPLICABLE.contains(&state));
    json!({"allowed": allowed, "reason": refused, "applies": applies})
}

/// A capability from the refusal of this caller and the one the state alone gives.
pub(crate) fn flagged(refused: Option<&str>, state: Option<&str>) -> Value {
    can(refused.is_none(), refused.unwrap_or_default(), state)
}

pub(crate) fn action_refusal(
    action: &str,
    status: &str,
    can_edit: bool,
    framed: bool,
    gates: bool,
) -> Option<&'static str> {
    if !can_edit {
        return Some("edit_permission_required");
    }
    match action {
        "submit" if status != "draft" && status != "revising" => Some("plan_not_editable"),
        "submit" => (!framed && gates).then_some("frame_document_missing"),
        "return" => (status != "in_review").then_some("plan_not_in_review"),
        _ => (status == "in_review").then_some("plan_in_review"),
    }
}

fn approval_refusal(status: &str, manage: bool, gates: bool, four_eyes: bool, mine: bool) -> Option<&'static str> {
    if gates {
        Some("approved_by_gate_decision")
    } else if status != "in_review" {
        Some("plan_not_in_review")
    } else if !manage {
        Some("approval_permission_required")
    } else {
        (four_eyes && mine).then_some("approver_is_submitter")
    }
}

async fn view(ctx: &Ctx, user: &Principal, plan: Plan) -> Result<Value, Stop> {
    let project = ctx.project()?;
    let snapshot = plan.snapshot.as_deref().unwrap_or("{}").trim();
    // An approved plan keeps its positions here; their numbers are written Python's way.
    if !matches!(snapshot, "{}" | "null") {
        return Err(Stop::Forward("a plan with a bound snapshot"));
    }
    let model = governance::catalogue(ctx).await?;
    let mut framed = false;
    let mut gates = false;
    let mut area = false;
    if let Some(model) = &model {
        gates = sqlx::query_scalar(
            "SELECT EXISTS (SELECT 1 FROM oe_governance_gate WHERE project_id = $1 AND NOT historic)",
        )
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;
        if let Some(host) = model.host("staffing") {
            framed = sqlx::query_scalar(
                "SELECT EXISTS (SELECT 1 FROM oe_governance_document WHERE project_id = $1 AND doc_type = $2)",
            )
            .bind(project)
            .bind(&host.code)
            .fetch_one(&ctx.pool)
            .await?;
            area = sqlx::query_scalar(
                "SELECT EXISTS (SELECT 1 FROM oe_governance_area WHERE project_id = $1 AND NOT retired \
                  AND code = $2 AND $3 IN (owner_user_id, deputy_user_id))",
            )
            .bind(project)
            .bind(&host.area)
            .bind(&user.id)
            .fetch_one(&ctx.pool)
            .await?;
        }
    }
    let four_eyes: Option<bool> = sqlx::query_scalar("SELECT four_eyes FROM oe_governance_model WHERE project_id = $1")
        .bind(project)
        .fetch_optional(&ctx.pool)
        .await?;
    let edit = ctx.holds(user, "staffing.edit")?;
    let manage = ctx.holds(user, "staffing.manage")?;
    let assign = ctx.holds(user, "staffing.personnel.assign")? || (ctx.holds(user, "staffing.personnel.edit")? && area);
    let status = plan.status.as_str();
    let action = |name: &str| {
        flagged(action_refusal(name, status, edit, framed, gates), action_refusal(name, status, true, framed, gates))
    };
    let mine = plan.submitted_by.as_deref() == Some(user.id.as_str());
    let four_eyes = four_eyes.unwrap_or(true);
    let approve = flagged(
        approval_refusal(status, manage, gates, four_eyes, mine),
        approval_refusal(status, true, gates, four_eyes, false),
    );
    Ok(json!({
        "id": plan.id,
        "project_id": project,
        "catalogue_source": plan.catalogue_source,
        "catalogue_id": plan.catalogue_id,
        "catalogue_version": plan.catalogue_version,
        "status": plan.status,
        "requires_accommodation": plan.requires_accommodation,
        "commissioning_date": plan.commissioning_date.map(|day| day.to_string()),
        "governance_document_id": plan.governance_document_id,
        "submitted_by": plan.submitted_by,
        "submitted_at": plan.submitted,
        "approved_by": plan.approved_by,
        "approved_at": plan.approved,
        "approval_source": plan.approval_source,
        "has_bound_snapshot": false,
        "bound_snapshot": null,
        "gates_in_use": gates,
        "can": {
            "manage": can(manage, "manage_permission_required", Some("manage_permission_required")),
            "assign_owner": can(assign, "owner_assignment_forbidden", Some("owner_assignment_forbidden")),
            "submit": action("submit"),
            "return": action("return"),
            "approve": approve,
            "change_catalogue": action("change_catalogue"),
            "edit": action("edit"),
        },
    }))
}

async fn get_plan(ctx: Ctx, user: Principal) -> Outcome {
    let found: Option<Plan> = sqlx::query_as(select!("")).bind(ctx.project()?).fetch_optional(&ctx.pool).await?;
    let Some(plan) = found else {
        return refuse(&ctx, StatusCode::NOT_FOUND, "plan_missing");
    };
    // Reading a plan in review catches up with an approval of governance, which writes.
    if plan.status == "in_review" && plan.governance_document_id.is_some() {
        return Err(Stop::Forward("a plan in review that a document carries"));
    }
    Reply::json(&view(&ctx, &user, plan).await?)
}

/// The view after a change, in its transaction.
pub(crate) async fn after(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Reply, Stop> {
    let plan = locked(ctx, change.db()).await?;
    if plan.status == "in_review" && plan.governance_document_id.is_some() {
        return Err(Stop::Forward("a plan in review that a document carries"));
    }
    Reply::json(&view(ctx, user, plan).await?)
}

pub(crate) fn activity(row: &str, action: &'static str, metadata: Map<String, Value>) -> Activity {
    Activity { entity_type: PLAN, entity_id: row.to_owned(), action, module: Some("staffing"), metadata }
}

struct Settings {
    accommodation: Option<Option<bool>>,
    commissioning: Option<Option<Date>>,
}

impl Input for Settings {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["requires_accommodation", "commissioning_date"])?;
        Ok(Self {
            accommodation: body.get("requires_accommodation", flag)?.sent(),
            commissioning: body.get("commissioning_date", day)?.sent(),
        })
    }
}

async fn patch_plan(ctx: Ctx, user: Principal, sent: Settings, mut change: Change) -> Result<Written, Stop> {
    if matches!(sent.accommodation, Some(None)) {
        let empty = ["requires_accommodation"];
        return Err(refused(&ctx, StatusCode::UNPROCESSABLE_ENTITY, "field_required", &empty)?);
    }
    let plan = locked(&ctx, change.db()).await?;
    let accommodation = sent.accommodation.flatten().filter(|new| *new != plan.requires_accommodation);
    let commissioning = sent.commissioning.filter(|new| *new != plan.commissioning_date);
    let mut rows = Vec::new();
    if accommodation.is_some() || commissioning.is_some() {
        open_for_edit(&ctx, &mut change).await?;
        let mut update = Update::new("oe_staffing_plan");
        let mut metadata = Map::new();
        if let Some(new) = accommodation {
            update.put("requires_accommodation", new, "");
            metadata.insert("requires_accommodation".to_owned(), new.into());
        }
        if let Some(new) = commissioning {
            update.put("commissioning_date", new, "");
            metadata.insert("commissioning_date".to_owned(), new.map(|day| day.to_string()).into());
        }
        update.put("version", plan.version + 1, "");
        update.run(&plan.id, change.db()).await?;
        rows.push(activity(&plan.id, "plan_updated", metadata));
    }
    let reply = after(&ctx, &user, &mut change).await?;
    Ok(change.done(reply, History::Rows(rows), Events::Silent("staffing publishes nothing for a plan setting")))
}

pub fn declare(module: Module) -> Module {
    let read = Access::Project { permission: Some("staffing.read"), rule: Rule::Shared };
    let edit = Access::Project { permission: Some("staffing.edit"), rule: Rule::Shared };
    let plan = "/api/v1/staffing/projects/{project_id}/plan";
    module.get("get_plan", plan, read, State::On, get_plan).write_body(
        "patch_plan",
        Method::PATCH,
        plan,
        edit,
        State::On,
        patch_plan,
    )
}
