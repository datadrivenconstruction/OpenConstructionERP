//! What the stage gates of the project say about the documents and gates used here.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, governance};
use serde_json::{Map, Value, json};

use crate::framework::context;

pub(crate) async fn gates(ctx: Ctx, _: Principal) -> Outcome {
    let mut items = Vec::new();
    if let Some(model) = governance::catalogue(&ctx).await? {
        let texts = ctx.texts("modules/project_governance/messages")?;
        for gate in governance::gates(&ctx, &model).await? {
            let filled =
                |language: &str| gate.label.text.as_ref()?.get(language)?.as_str().filter(|text| !text.is_empty());
            let key = gate.label.key.as_deref();
            let name = match (filled(ctx.language).or_else(|| filled("en")), key) {
                (Some(text), _) => text.to_owned(),
                (None, Some(key)) => texts.say(key, &[])?,
                (None, None) => String::new(),
            };
            let named = !name.is_empty() && Some(name.as_str()) != key;
            let name = if named { &name } else { &gate.code };
            items.push(json!({"code": gate.code, "name": name, "status": gate.status}));
        }
    }
    let used = !items.is_empty();
    Reply::json(&json!({
        "items": items,
        "gates_in_use": used,
        "gate_bound_event_triggers": ["project_governance.gate.decided", "project_governance.phase.changed"],
    }))
}

const FILES: &str = "SELECT d.read_only FROM oe_governance_document d JOIN oe_governance_area a ON a.id = d.area_id \
     WHERE d.project_id = $1 AND a.project_id = $1 AND NOT a.retired AND d.doc_type = $2 AND a.code = $3 \
     AND d.container_id IS NOT NULL";

/// Whether each export can be filed as the document that hosts it.
async fn filing(ctx: &Ctx, manages: bool) -> Result<Value, Stop> {
    let model = governance::catalogue(ctx).await?;
    let mut out = Map::new();
    for (export, subject) in [("register", "stakeholders"), ("organisation", "organisation")] {
        let Some(model) = &model else {
            let verdict = json!({"applies": false, "allowed": false, "reason": "gates_not_in_use"});
            out.insert(export.to_owned(), verdict);
            continue;
        };
        let read_only: Vec<bool> = match model.host(subject) {
            None => Vec::new(),
            Some(host) => {
                let query = sqlx::query_scalar(FILES).bind(ctx.project()?).bind(&host.code).bind(&host.area);
                query.fetch_all(&ctx.pool).await?
            }
        };
        let reason = if !manages {
            Some("no_permission")
        } else if read_only.is_empty() {
            Some("frame_document_missing")
        } else if read_only.contains(&true) {
            Some("frame_document_read_only")
        } else {
            None
        };
        out.insert(export.to_owned(), json!({"applies": true, "allowed": reason.is_none(), "reason": reason}));
    }
    Ok(Value::Object(out))
}

pub(crate) async fn settings(ctx: Ctx, user: Principal) -> Outcome {
    let manages = ctx.holds(&user, "organisation.manage")?;
    let can = json!({
        "edit": ctx.holds(&user, "stakeholders.edit")?,
        "read_personal": ctx.holds(&user, "stakeholders.read_personal")?,
        "manage_organisation": manages,
    });
    let found = match context(&ctx).await {
        // A project without settings still says what the caller may do about it.
        Err(Stop::Refuse(mut refusal)) if refusal.detail["code"] == "settings_missing" => {
            refusal.detail["can"] = can;
            return Err(refusal.into());
        }
        found => found?,
    };
    let set = &found.settings;
    Reply::json(&json!({
        "id": set.id,
        "project_id": set.project_id,
        "framework_source": set.framework_source,
        "framework_id": set.framework_id,
        "framework_version": set.framework_version,
        "analysis_method": set.analysis_method,
        "review_interval_days": set.review_interval_days,
        "owner_area_code": set.owner_area_code,
        "commitment_route_id": set.commitment_route_id,
        "framework": *found.body,
        "can": can,
        "can_file": filing(&ctx, manages).await?,
    }))
}
