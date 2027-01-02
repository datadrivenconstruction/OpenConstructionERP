//! The settings of the model and the areas of a project.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::{flag, id, stripped},
    notice::{self, Notice},
    stored::failed,
    write::Update,
};
use serde_json::{Map, Value, json};

use crate::{
    common::{self, CHANGE_ROUTE, GATE_ROUTE, audit, between, unfit},
    reads::{AreaOut, model_out},
};

const NOT_PUBLISHED: &str = "Python publishes no event";

pub struct Settings {
    four_eyes: Option<Option<bool>>,
    decision: Option<Option<String>>,
    change: Option<Option<String>>,
}

impl Input for Settings {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            four_eyes: fields.get("four_eyes", flag)?.sent(),
            decision: fields.get("decision_route_id", id)?.sent(),
            change: fields.get("change_route_id", id)?.sent(),
        })
    }
}

/// `settings_freeze_violation`: nothing that changes a decision moves while one is being taken.
async fn refuse_under_decision(ctx: &Ctx, change: &mut Change) -> Result<(), Stop> {
    let gates = common::gates(change.db(), ctx.project()?, false).await?;
    if gates.iter().any(|gate| ["in_review", "on_hold"].contains(&gate.status.as_str())) {
        return Err(common::conflict(ctx, "settings_frozen_in_review"));
    }
    Ok(())
}

pub async fn update_model_settings(
    ctx: Ctx,
    user: Principal,
    sent: Settings,
    mut change: Change,
) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    let model = common::require_model(&ctx, change.db(), true).await?;
    let mut update = Update::new("oe_governance_model");
    let mut four_eyes = model.four_eyes;
    match sent.four_eyes {
        Some(None) => return Err(unfit(&ctx, "null_not_allowed")),
        Some(Some(new)) if new != model.four_eyes => {
            refuse_under_decision(&ctx, &mut change).await?;
            update.put("four_eyes", new, "");
            four_eyes = new;
        }
        _ => {}
    }
    let old = [&model.decision_route_id, &model.change_route_id].map(|id| id.as_ref().map(|id| id.0.clone()));
    let mut routes = old.clone();
    for (index, (column, kind, value)) in
        [("decision_route_id", GATE_ROUTE, sent.decision), ("change_route_id", CHANGE_ROUTE, sent.change)]
            .into_iter()
            .enumerate()
    {
        let Some(value) = value else { continue };
        if let Some(route) = &value
            && !common::pinnable(change.db(), &project, kind, route).await?
        {
            return Err(unfit(&ctx, "route_not_pinnable"));
        }
        update.set(column, &old[index], value.clone());
        routes[index] = value;
    }
    update.run(&model.id.0, change.db()).await?;
    let state = |four_eyes: bool, routes: &[Option<String>; 2]| json!({"four_eyes": four_eyes, "decision_route_id": routes[0], "change_route_id": routes[1]});
    let mut row = audit("governance_model", &model.id.0, "settings_changed", json!({}));
    row.before = Some(state(model.four_eyes, &old));
    row.after = Some(state(four_eyes, &routes));
    let model = common::require_model(&ctx, change.db(), false).await?;
    let manage = ctx.holds(&user, "governance.manage")?;
    let reply = Reply::json(&model_out(&ctx, model, manage)?)?;
    Ok(change.done(reply, History::Each(vec![row]), Events::Silent(NOT_PUBLISHED)))
}

pub struct AreaChange {
    owner: Option<Option<String>>,
    deputy: Option<Option<String>>,
    applicable: Option<Option<bool>>,
    rationale: Option<Option<String>>,
    name: Option<Option<String>>,
}

impl Input for AreaChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            owner: fields.get("owner_user_id", id)?.sent(),
            deputy: fields.get("deputy_user_id", id)?.sent(),
            applicable: fields.get("applicable", flag)?.sent(),
            rationale: fields.get("na_rationale", stripped(0, 4000))?.sent(),
            name: fields.get("name_override", stripped(0, 255))?.sent(),
        })
    }
}

pub async fn update_area(ctx: Ctx, _: Principal, sent: AreaChange, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?.to_owned();
    common::require_model(&ctx, change.db(), false).await?;
    let area = common::area(change.db(), &project, ctx.id("area_id")?, true).await?;
    let area = area.ok_or_else(|| common::not_found(&ctx, "area_not_found"))?;
    if matches!(sent.applicable, Some(None)) || matches!(sent.rationale, Some(None)) || matches!(sent.name, Some(None))
    {
        return Err(unfit(&ctx, "null_not_allowed"));
    }
    let (applicable, rationale, name) = (sent.applicable.flatten(), sent.rationale.flatten(), sent.name.flatten());
    if applicable.is_some_and(|new| new != area.applicable) {
        refuse_under_decision(&ctx, &mut change).await?;
    }
    for person in [&sent.owner, &sent.deputy].into_iter().flatten().flatten() {
        if !common::can_open(change.db(), &project, person).await? {
            return Err(unfit(&ctx, "owner_not_project_member"));
        }
    }
    if applicable == Some(false)
        && oe_core::text::py_strip(rationale.as_deref().unwrap_or(&area.na_rationale)).is_empty()
    {
        return Err(unfit(&ctx, "not_applicable_needs_rationale"));
    }
    let owner = area.owner_user_id.as_ref().map(|id| id.0.clone());
    let deputy = area.deputy_user_id.as_ref().map(|id| id.0.clone());
    let owner_changed = sent.owner.as_ref().is_some_and(|new| *new != owner);
    let mut after = Map::new();
    let mut update = Update::new("oe_governance_area");
    if let Some(new) = &sent.owner {
        update.set("owner_user_id", &owner, new.clone());
        after.insert("owner_user_id".into(), json!(new));
    }
    if let Some(new) = &sent.deputy {
        update.set("deputy_user_id", &deputy, new.clone());
        after.insert("deputy_user_id".into(), json!(new));
    }
    if let Some(new) = applicable {
        update.set("applicable", &area.applicable, new);
        after.insert("applicable".into(), new.into());
    }
    if let Some(new) = &rationale {
        update.set("na_rationale", &area.na_rationale, new.clone());
        after.insert("na_rationale".into(), new.clone().into());
    }
    if let Some(new) = &name {
        update.set("name_override", &area.name_override, new.clone());
        after.insert("name_override".into(), new.clone().into());
    }
    let mut rows = Vec::new();
    if owner_changed {
        let open: Vec<(String, String, Option<String>)> = sqlx::query_as(
            "SELECT c.id, c.status, c.confirmed_by FROM oe_governance_check c JOIN oe_governance_gate g \
               ON g.id = c.gate_id WHERE c.project_id = $1 AND c.area_id = $2 AND c.attempt_no = g.attempt_no \
               AND g.status IN ('not_started', 'in_preparation', 'in_review', 'on_hold') ORDER BY c.id FOR UPDATE OF c",
        )
        .bind(&project)
        .bind(&area.id.0)
        .fetch_all(change.db())
        .await
        .map_err(failed)?;
        for (check, status, confirmed_by) in open {
            let row = audit("governance_check", &check, "reset_on_owner_change", json!({}));
            let mut row = between(row, &status, "not_assessed");
            row.before = Some(json!({"confirmed_by": confirmed_by, "status": status}));
            rows.push(row);
            sqlx::query(
                "UPDATE oe_governance_check SET status = 'not_assessed', confirmed_by = NULL, confirmed_at = NULL, \
                 confirmed_revisions = '{}'::json, stale = false, updated_at = clock_timestamp() WHERE id = $1 \
                 AND (status <> 'not_assessed' OR confirmed_by IS NOT NULL OR confirmed_at IS NOT NULL OR stale \
                 OR confirmed_revisions::text <> '{}')",
            )
            .bind(check)
            .execute(change.db())
            .await
            .map_err(failed)?;
        }
    }
    update.run(&area.id.0, change.db()).await?;
    let mut row = audit("governance_area", &area.id.0, "updated", json!({}));
    row.before = Some(json!({"owner_user_id": owner, "deputy_user_id": deputy, "applicable": area.applicable}));
    row.after = Some(Value::Object(after));
    rows.push(row);
    let mut events = Vec::new();
    if owner_changed && let Some(Some(new)) = &sent.owner {
        let words: Map<String, Value> =
            [("project_id".to_owned(), json!(project)), ("area".to_owned(), json!(area.code))].into_iter().collect();
        let told = Notice {
            kind: "governance_area_owner",
            about: ("governance_area", &area.id.0),
            title: "notifications.governance.area_owner.title",
            body: "notifications.governance.area_owner.body",
            words: words.clone(),
            link: Some(format!("/projects/{project}/governance")),
        };
        events.push(notice::tell_with(change.db(), new, told, words).await?);
    }
    let saved = common::area(change.db(), &project, &area.id.0, false).await?;
    let saved = saved.ok_or(Stop::Forward("an area that is gone"))?;
    let catalogue = common::of_project(&ctx, change.db()).await?;
    let reply = Reply::json(&AreaOut::named(saved, catalogue.as_deref()))?;
    Ok(change.done(reply, History::Each(rows), Events::Send(events)))
}
