//! The consistency report over risks, packages and supplies, and the packages a form suggests.

use http::Method;
use oe_core::{
    Access, Change, Ctx, History, Module, Outcome, Principal, Reply, Rule, State, Stop, new_id, write::Written,
};
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::allocations::{form_in_use, risk_findings};
use crate::items::{catalogue_of, effective_form, item_findings, list_of, text_of};
use crate::write::{activity, editing, model, quiet, refused};
use crate::{READ, rows};

const ODD: Stop = Stop::Forward("a catalogue of another form");

pub(crate) fn routes(m: Module) -> Module {
    let read = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let edit = Access::Project { permission: Some("delivery_model.edit"), rule: Rule::Shared };
    m.get(
        "package_consistency",
        "/api/v1/delivery-model/projects/{project_id}/packages/consistency",
        read,
        State::On,
        consistency,
    )
    .write(
        "derive_packages",
        Method::POST,
        "/api/v1/delivery-model/projects/{project_id}/packages/derive",
        edit,
        State::On,
        derive,
    )
}

/// The packages of the project as the replies show them, cancelled ones too.
async fn planned(ctx: &Ctx, db: &mut PgConnection) -> Result<Vec<Value>, Stop> {
    let found = rows(db, ctx.project()?, None).await?;
    found.iter().map(|row| serde_json::to_value(row.planned()).map_err(|_| ODD)).collect()
}

fn truth(value: &Value, key: &str) -> bool {
    value.get(key).and_then(Value::as_bool).unwrap_or(false)
}

fn parent_cycle(start: &str, live: &[&Value]) -> bool {
    let above = |id: &str| live.iter().find(|p| text_of(p, "id") == Some(id)).and_then(|p| text_of(p, "parent_id"));
    let mut seen = Vec::new();
    let mut current = above(start);
    while let Some(id) = current {
        if id == start {
            return true;
        }
        if seen.contains(&id) {
            return false;
        }
        seen.push(id);
        current = above(id);
    }
    false
}

fn finding(code: &str, severity: &str, on: &str, params: Value) -> Value {
    json!({"code": code, "severity": severity, "ref": on, "params": params})
}

/// `rules.package_findings`: the shape of the plan against the form, and how each package is paid.
fn package_findings(form: &Map<String, Value>, packages: &[Value]) -> Vec<Value> {
    let mut out = Vec::new();
    let live: Vec<&Value> = packages.iter().filter(|p| text_of(p, "status") != Some("cancelled")).collect();
    let word = |name: &str| form.get(name).and_then(Value::as_str).unwrap_or_default();
    let extends = !list_of(form, "scope_extends").is_empty();
    let bad = |out: &mut Vec<Value>, on: &str, reason: &str| {
        out.push(finding("packages_inconsistent_with_form", "error", on, json!({"reason": reason})));
    };
    let code = |p: &Value| text_of(p, "code").unwrap_or_default().to_owned();
    let kind = |p: &Value| text_of(p, "kind").unwrap_or_default().to_owned();
    let trade = |p: &Value| matches!(text_of(p, "kind"), Some("construction" | "supply_and_install"));
    let designs = word("design_responsibility");
    let role = word("contractor_role");
    let agreement = word("early_involvement") == "multi_party" || extends;
    if designs == "owner" {
        for p in &live {
            if truth(p, "designs") && truth(p, "builds") {
                bad(&mut out, &code(p), "owner_designs_no_design_and_build");
            }
        }
    }
    if matches!(designs, "contractor" | "split_at_stage")
        && role == "builder"
        && !agreement
        && live.iter().filter(|p| kind(p) == "design_and_construction").count() != 1
    {
        bad(&mut out, "packages", "one_design_and_construction_package");
    }
    if role == "manager_at_risk" {
        let gmp: Vec<&str> =
            live.iter().filter(|p| text_of(p, "price_basis") == Some("gmp")).filter_map(|p| text_of(p, "id")).collect();
        if gmp.is_empty() {
            bad(&mut out, "packages", "gmp_package_missing");
        }
        let under = |p: &Value, key: &str| text_of(p, key).is_some_and(|id| gmp.contains(&id));
        for p in &live {
            if trade(p) && !under(p, "id") && !under(p, "parent_id") {
                bad(&mut out, &code(p), "trade_package_under_gmp");
            }
        }
    }
    if role == "manager_agency" {
        let many = word("owner_construction_contracts") == "many";
        let holder = if many { "owner" } else { "manager" };
        for p in &live {
            let held = text_of(p, "contracting_party").filter(|party| !party.is_empty()).unwrap_or("owner");
            if trade(p) && held != holder {
                bad(&mut out, &code(p), &format!("trade_contracts_held_by_{holder}"));
            }
        }
    }
    if agreement && live.iter().filter(|p| kind(p) == "project_agreement").count() != 1 {
        bad(&mut out, "packages", "one_project_agreement");
    }
    let allowed = list_of(form, "allowed_price_bases");
    let contracts = list_of(form, "compatible_contract_types");
    for p in &live {
        if let Some(parent) = text_of(p, "parent_id") {
            if !live.iter().any(|other| text_of(other, "id") == Some(parent)) {
                bad(&mut out, &code(p), "parent_missing");
            } else if parent_cycle(text_of(p, "id").unwrap_or_default(), &live) {
                bad(&mut out, &code(p), "parent_cycle");
            }
        }
        let works = truth(p, "builds")
            || matches!(
                text_of(p, "kind"),
                Some("construction" | "supply_and_install" | "design_and_construction" | "project_agreement")
            );
        if let Some(basis) = text_of(p, "price_basis").filter(|basis| !basis.is_empty()) {
            let fits = if allowed.is_empty() {
                word("price_basis_at_award") == basis
            } else {
                allowed.iter().any(|b| b.as_str() == Some(basis))
            };
            if works && !fits {
                let params = json!({"price_basis": basis});
                out.push(finding("price_basis_inconsistent_with_form", "error", &code(p), params));
            }
        }
        if let Some(contract) = text_of(p, "linked_contract_type").filter(|contract| !contract.is_empty())
            && !contracts.is_empty()
            && !contracts.iter().any(|c| c.as_str() == Some(contract))
        {
            let params = json!({"contract_type": contract});
            out.push(finding("contract_type_inconsistent_with_form", "warning", &code(p), params));
        }
    }
    out
}

async fn consistency(ctx: Ctx, _: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    let chosen: Option<String> =
        sqlx::query_scalar("SELECT selected_form_code FROM oe_delivery_model_model WHERE project_id = $1")
            .bind(ctx.project()?)
            .fetch_optional(&mut *db)
            .await?
            .ok_or_else(refused)?;
    // The supplies first: a project under governance is left to Python here.
    let supplies = item_findings(&ctx, &mut db).await?;
    let catalogue = catalogue_of(&ctx).await?;
    let code = chosen.as_deref().filter(|code| !code.is_empty());
    let form = match code {
        Some(code) => effective_form(&ctx, &mut db, &catalogue, code).await?,
        None => None,
    };
    let mut items = risk_findings(&ctx, &mut db, &catalogue, code, form.as_ref()).await?;
    if let Some(form) = &form {
        items.extend(package_findings(form, &planned(&ctx, &mut db).await?));
    }
    items.extend(supplies);
    let count = |severity: &str| items.iter().filter(|f| text_of(f, "severity") == Some(severity)).count();
    let total = items.len();
    Reply::json(&json!({
        "form_code": chosen,
        "errors": count("error"),
        "warnings": count("warning"),
        "items": items,
        "total": total,
        "offset": 0,
        "limit": total,
    }))
}

/// The title a template gives a package, in the language of the caller.
fn title(ctx: &Ctx, template: &Value, code: &str) -> Result<String, Stop> {
    if let Some(key) = text_of(template, "title_key").filter(|key| !key.is_empty()) {
        return ctx.texts("modules/delivery_model/messages")?.say(key, &[]);
    }
    let labels = template.get("labels");
    let label = |language: &str| labels.and_then(|l| text_of(l, language)).filter(|text| !text.is_empty());
    Ok(label(ctx.language).or_else(|| labels.and_then(|l| text_of(l, "en"))).unwrap_or(code).to_owned())
}

/// `derive_packages`: the template packages of the form in use that the plan does not have yet.
async fn derive(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    editing(&ctx, &user)?;
    model(&ctx, &mut change).await?;
    let project = ctx.project()?;
    let catalogue = catalogue_of(&ctx).await?;
    let form = form_in_use(&ctx, change.db()).await?.ok_or_else(refused)?;
    let template = list_of(&catalogue, "package_templates").iter().find(|t| text_of(t, "form") == Some(form.as_str()));
    let templates = template.and_then(|t| t.get("packages")).and_then(Value::as_array).map_or(&[][..], Vec::as_slice);
    let mut have: Vec<(String, String)> =
        sqlx::query_as("SELECT code, id FROM oe_delivery_model_package WHERE project_id = $1")
            .bind(project)
            .fetch_all(change.db())
            .await?;
    let mut created: Vec<(String, Option<&str>)> = Vec::new();
    for (index, one) in templates.iter().enumerate() {
        let code = text_of(one, "code").ok_or(ODD)?;
        if have.iter().any(|(had, _)| had == code) {
            continue;
        }
        let id = new_id();
        let now = change.now().await?;
        let order = i32::try_from(have.len() + index).map_err(|_| ODD)?;
        sqlx::query(
            "INSERT INTO oe_delivery_model_package (id, created_at, updated_at, project_id, code, title, kind, \
             designs, builds, supplies, manages, party, contracting_party, price_basis, standard_form, scope, \
             wbs_ref, boq_ref, status, sort_order) \
             VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, \
             $13, '', '', '', '', 'planned', $14)",
        )
        .bind(&id)
        .bind(&now)
        .bind(project)
        .bind(code)
        .bind(title(&ctx, one, code)?)
        .bind(text_of(one, "kind").ok_or(ODD)?)
        .bind(truth(one, "designs"))
        .bind(truth(one, "builds"))
        .bind(truth(one, "supplies"))
        .bind(truth(one, "manages"))
        .bind(text_of(one, "party").unwrap_or("contractor"))
        .bind(text_of(one, "contracting_party").unwrap_or("owner"))
        .bind(text_of(one, "price_basis"))
        .bind(order)
        .execute(change.db())
        .await?;
        have.push((code.to_owned(), id.clone()));
        created.push((id, text_of(one, "parent").filter(|parent| !parent.is_empty())));
    }
    for (id, parent) in &created {
        if let Some((_, above)) = parent.and_then(|parent| have.iter().find(|(code, _)| code == parent)) {
            sqlx::query(
                "UPDATE oe_delivery_model_package SET parent_id = $2, updated_at = $3::text::timestamptz WHERE id = $1",
            )
            .bind(id)
            .bind(above)
            .bind(change.now().await?)
            .execute(change.db())
            .await?;
        }
    }
    let history = if template.is_some() {
        let model_id: String = sqlx::query_scalar("SELECT id FROM oe_delivery_model_model WHERE project_id = $1")
            .bind(project)
            .fetch_one(change.db())
            .await?;
        activity("delivery_model", &model_id, "packages_derived", json!({"count": created.len()}))
    } else {
        History::Silent("Python writes no history without a template")
    };
    let items = planned(&ctx, change.db()).await?;
    let total = items.len();
    let reply = Reply::json(&json!({
        "items": items,
        "total": total,
        "offset": 0,
        "limit": total,
        "created": created.len(),
    }))?;
    Ok(change.done(reply, history, quiet()))
}
