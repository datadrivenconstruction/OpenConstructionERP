//! What changes the distribution matrix, the deliverables and the permit packages of a project.
//!
//! Every refusal of this module is translated, so Python gives it. A project with a binding frame
//! document is left to Python too, which decides whether the change needs a change request.

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update,
    Written,
    body::{flag, id, list, one_of, stripped, whole},
    json::dumps,
    new_id,
};
use serde_json::{Map, Value};
use sqlx::FromRow;

use crate::distribution;

const PURPOSES: [&str; 6] =
    ["for_approval", "for_review", "for_information", "for_construction", "for_tender", "for_record"];
const SUITABILITIES: [&str; 12] = ["S0", "S1", "S2", "S3", "S4", "S6", "S7", "A1", "A2", "A3", "A4", "A5"];
const RULE_FIELDS: [&str; 12] = [
    "recipient_list_id",
    "recipient_role_id",
    "discipline_codes",
    "form_codes",
    "phase_codes",
    "wbs_node_ids",
    "min_suitability",
    "purpose",
    "format",
    "copies_paper",
    "ack_required",
    "active",
];

pub fn routes(module: Module) -> Module {
    let of_project = |permission| Access::Project { permission: Some(permission), rule: Rule::Shared };
    let manage = of_project("design.manage");
    let edit = of_project("design.edit");
    let rules = "/api/v1/design-management/projects/{project_id}/distribution-rules";
    let rule = "/api/v1/design-management/projects/{project_id}/distribution-rules/{rid}";
    let deliverable = "/api/v1/design-management/projects/{project_id}/deliverables/{did}";
    let item = "/api/v1/design-management/projects/{project_id}/permits/{pid}/items/{item_id}";
    module
        .write_body("dist_create", Method::POST, rules, manage, State::On, create_rule)
        .write_body("dist_patch", Method::PATCH, rule, manage, State::On, update_rule)
        .write("dist_delete", Method::DELETE, rule, manage, State::On, delete_rule)
        .write("dl_delete", Method::DELETE, deliverable, edit, State::On, delete_deliverable)
        .write("permit_item_remove", Method::DELETE, item, edit, State::On, remove_permit_item)
}

fn done(change: Change, reply: Reply, history: History) -> Written {
    change.done(reply, history, Events::Silent("Python publishes no event for this change"))
}

fn unaudited() -> History {
    History::Silent("Python keeps no history of this change")
}

fn audit(entity_type: &'static str, id: &str, action: &'static str) -> History {
    History::Rows(vec![Activity { entity_type, entity_id: id.to_owned(), action, module: None, metadata: Map::new() }])
}

const REFUSED: Stop = Stop::Forward("a refusal that Python translates");

/// A field of a column that takes no null, which Python refuses.
fn filled<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(REFUSED),
        sent => Ok(sent.flatten()),
    }
}

pub struct RuleSets {
    list: Option<Option<String>>,
    role: Option<Option<String>>,
    disciplines: Option<Vec<String>>,
    forms: Option<Vec<String>>,
    phases: Option<Vec<String>>,
    nodes: Option<Vec<String>>,
    suitability: Option<Option<String>>,
    purpose: Option<Option<String>>,
    format: Option<String>,
    copies: Option<i64>,
    ack: Option<bool>,
    active: Option<bool>,
}

impl Input for RuleSets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&RULE_FIELDS)?;
        let codes = || list(0, usize::MAX, stripped(0, usize::MAX));
        Ok(Self {
            list: fields.get("recipient_list_id", id)?.sent(),
            role: fields.get("recipient_role_id", id)?.sent(),
            disciplines: filled(fields.get("discipline_codes", codes())?.sent())?,
            forms: filled(fields.get("form_codes", codes())?.sent())?,
            phases: filled(fields.get("phase_codes", codes())?.sent())?,
            nodes: filled(fields.get("wbs_node_ids", list(0, usize::MAX, id))?.sent())?,
            suitability: fields.get("min_suitability", one_of(&SUITABILITIES))?.sent(),
            purpose: fields.get("purpose", one_of(&PURPOSES))?.sent(),
            format: filled(fields.get("format", one_of(&["pdf", "native", "both"]))?.sent())?,
            copies: filled(fields.get("copies_paper", whole(0, 100))?.sent())?,
            ack: filled(fields.get("ack_required", flag)?.sent())?,
            active: filled(fields.get("active", flag)?.sent())?,
        })
    }
}

/// Python asks the governance module whether the frame document is binding; without a binding
/// document at all it cannot be.
pub(crate) async fn not_binding(change: &mut Change, project: &str) -> Result<(), Stop> {
    let binding: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_governance_document WHERE project_id = $1 AND status = 'binding')",
    )
    .bind(project)
    .fetch_one(change.db())
    .await?;
    if binding {
        return Err(Stop::Forward("the project has a binding frame document"));
    }
    Ok(())
}

/// Exactly one of a list, of this project or the personal one of the caller, and a role of this project.
async fn check_recipient(
    change: &mut Change,
    project: &str,
    user: &str,
    list: Option<&str>,
    role: Option<&str>,
) -> Result<(), Stop> {
    let found: bool = match (list, role) {
        (Some(list), None) => {
            sqlx::query_scalar(
                "SELECT EXISTS (SELECT 1 FROM oe_file_distribution_list \
                 WHERE id = $1 AND (project_id = $2 OR (project_id IS NULL AND owner_id = $3)))",
            )
            .bind(list)
            .bind(project)
            .bind(user)
            .fetch_one(change.db())
            .await?
        }
        (None, Some(role)) => {
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_design_role WHERE id = $1 AND project_id = $2)")
                .bind(role)
                .bind(project)
                .fetch_one(change.db())
                .await?
        }
        _ => false,
    };
    if found { Ok(()) } else { Err(REFUSED) }
}

async fn create_rule(ctx: Ctx, user: Principal, new: RuleSets, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    not_binding(&mut change, project).await?;
    let (list, role) = (new.list.flatten(), new.role.flatten());
    check_recipient(&mut change, project, &user.id, list.as_deref(), role.as_deref()).await?;
    let id = new_id();
    let text = |codes: Option<Vec<String>>| dumps(&Value::from(codes.unwrap_or_default()));
    sqlx::query(
        "INSERT INTO oe_design_dist_rule (id, created_at, updated_at, project_id, recipient_list_id, \
         recipient_role_id, discipline_codes, form_codes, phase_codes, wbs_node_ids, min_suitability, purpose, \
         format, copies_paper, ack_required, active) \
         SELECT $1, t, t, $2, $3, $4, $5::text::json, $6::text::json, $7::text::json, $8::text::json, $9, $10, \
         $11, $12, $13, $14 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(project)
    .bind(list)
    .bind(role)
    .bind(text(new.disciplines))
    .bind(text(new.forms))
    .bind(text(new.phases))
    .bind(text(new.nodes))
    .bind(new.suitability.flatten())
    .bind(new.purpose.flatten().unwrap_or_default())
    .bind(new.format.unwrap_or_else(|| "pdf".to_owned()))
    .bind(new.copies.unwrap_or_default())
    .bind(new.ack.unwrap_or_default())
    .bind(new.active.unwrap_or(true))
    .execute(change.db())
    .await?;
    let reply = distribution(change.db(), &id).await?.created();
    let history = audit("design_dist_rule", &id, "created");
    Ok(done(change, reply, history))
}

/// A rule as stored, to name the columns that change.
#[derive(FromRow)]
struct Held {
    recipient_list_id: Option<String>,
    recipient_role_id: Option<String>,
    discipline_codes: String,
    form_codes: String,
    phase_codes: String,
    wbs_node_ids: String,
    min_suitability: Option<String>,
    purpose: String,
    format: String,
    copies_paper: i32,
    ack_required: bool,
    active: bool,
}

async fn update_rule(ctx: Ctx, user: Principal, new: RuleSets, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let id = ctx.id("rid")?;
    not_binding(&mut change, project).await?;
    let held: Option<Held> = sqlx::query_as(
        "SELECT recipient_list_id::text, recipient_role_id::text, discipline_codes::text, form_codes::text, \
         phase_codes::text, wbs_node_ids::text, min_suitability::text, purpose::text, \
         format::text, copies_paper, ack_required, active \
         FROM oe_design_dist_rule WHERE id = $1 AND project_id = $2 FOR UPDATE",
    )
    .bind(id)
    .bind(project)
    .fetch_optional(change.db())
    .await?;
    let held = held.ok_or(REFUSED)?;
    let list = new.list.clone().unwrap_or_else(|| held.recipient_list_id.clone());
    let role = new.role.clone().unwrap_or_else(|| held.recipient_role_id.clone());
    check_recipient(&mut change, project, &user.id, list.as_deref(), role.as_deref()).await?;
    let mut update = Update::new("oe_design_dist_rule");
    if let Some(list) = new.list {
        update.set("recipient_list_id", &held.recipient_list_id, list);
    }
    if let Some(role) = new.role {
        update.set("recipient_role_id", &held.recipient_role_id, role);
    }
    for (column, old, codes) in [
        ("discipline_codes", held.discipline_codes, new.disciplines),
        ("form_codes", held.form_codes, new.forms),
        ("phase_codes", held.phase_codes, new.phases),
        ("wbs_node_ids", held.wbs_node_ids, new.nodes),
    ] {
        if let Some(codes) =
            codes.map(Value::from).filter(|codes| serde_json::from_str::<Value>(&old).ok().as_ref() != Some(codes))
        {
            update.put(column, dumps(&codes), "::text::json");
        }
    }
    if let Some(suitability) = new.suitability {
        update.set("min_suitability", &held.min_suitability, suitability);
    }
    if let Some(purpose) = new.purpose {
        update.set("purpose", &held.purpose, purpose.unwrap_or_default());
    }
    if let Some(format) = new.format {
        update.set("format", &held.format, format);
    }
    if let Some(copies) = new.copies.filter(|copies| *copies != i64::from(held.copies_paper)) {
        update.put("copies_paper", copies, "");
    }
    if let Some(ack) = new.ack {
        update.set("ack_required", &held.ack_required, ack);
    }
    if let Some(active) = new.active {
        update.set("active", &held.active, active);
    }
    update.run(id, change.db()).await?;
    let reply = distribution(change.db(), id).await?;
    Ok(done(change, reply, unaudited()))
}

/// Python deletes a rule of a binding project too.
async fn delete_rule(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let gone = sqlx::query("DELETE FROM oe_design_dist_rule WHERE id = $1 AND project_id = $2")
        .bind(ctx.id("rid")?)
        .bind(ctx.project()?)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(REFUSED);
    }
    Ok(done(change, Reply::nothing(), unaudited()))
}

async fn delete_deliverable(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("did")?;
    let found: Option<String> =
        sqlx::query_scalar("SELECT id::text FROM oe_design_deliverable WHERE id = $1 AND project_id = $2 FOR UPDATE")
            .bind(id)
            .bind(ctx.project()?)
            .fetch_optional(change.db())
            .await?;
    if found.is_none() {
        return Err(REFUSED);
    }
    sqlx::query(
        "UPDATE oe_design_drawing SET deliverable_id = NULL, updated_at = clock_timestamp() WHERE deliverable_id = $1",
    )
    .bind(id)
    .execute(change.db())
    .await?;
    sqlx::query("DELETE FROM oe_design_deliverable WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = audit("design_deliverable", id, "deleted");
    Ok(done(change, Reply::nothing(), history))
}

async fn remove_permit_item(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let permit = ctx.id("pid")?;
    let status: Option<String> =
        sqlx::query_scalar("SELECT status::text FROM oe_design_permit WHERE id = $1 AND project_id = $2 FOR UPDATE")
            .bind(permit)
            .bind(ctx.project()?)
            .fetch_optional(change.db())
            .await?;
    if !matches!(status.as_deref(), Some("assembling" | "ready")) {
        return Err(REFUSED);
    }
    // The permit is of this project, and so is an item of that permit.
    let gone = sqlx::query("DELETE FROM oe_design_permit_item WHERE id = $1 AND permit_id = $2 AND project_id = $3")
        .bind(ctx.id("item_id")?)
        .bind(permit)
        .bind(ctx.project()?)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return Err(REFUSED);
    }
    Ok(done(change, Reply::nothing(), unaudited()))
}
