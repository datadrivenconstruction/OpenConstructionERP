//! The read views of the register: items, long lead, the frame summary, readiness and the rule set
//! `plant_register`.

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, governance, stored::failed};
use serde_json::{Map, Value, json};

use crate::{
    IT_SERVICES, ItService, Slot, parts,
    views::{self, ROUTE_SET, View, at_least, is_ordered},
    write::missing,
};

fn flag(ctx: &Ctx, name: &str) -> Result<Option<bool>, Stop> {
    match ctx.query(name) {
        None => Ok(None),
        Some("true" | "1") => Ok(Some(true)),
        Some("false" | "0") => Ok(Some(false)),
        Some(_) => Err(Stop::Forward("a flag in another form")),
    }
}

pub(crate) fn count(ctx: &Ctx, name: &str, least: usize, most: usize, unset: usize) -> Result<usize, Stop> {
    let Some(text) = ctx.query(name) else { return Ok(unset) };
    let digits = !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit());
    let number = text.parse::<usize>().ok().filter(|number| digits && (least..=most).contains(number));
    number.ok_or(Stop::Forward("a number the schema reads itself"))
}

fn chosen<'a>(ctx: &'a Ctx, name: &str, most: usize) -> Result<Option<&'a str>, Stop> {
    match ctx.query(name) {
        Some(text) if text.chars().count() > most => Err(Stop::Forward("a filter that is too long")),
        text => Ok(text.filter(|text| !text.is_empty())),
    }
}

async fn views_of(ctx: &Ctx, only: Option<&str>) -> Result<Vec<View>, Stop> {
    let today = views::today(ctx)?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    views::load(ctx, &mut db, only, today).await
}

async fn list_items(ctx: Ctx, user: Principal) -> Outcome {
    let (long_lead, critical, overdue) = (flag(&ctx, "long_lead")?, flag(&ctx, "critical")?, flag(&ctx, "overdue")?);
    let route = chosen(&ctx, "route", 64)?;
    let class = chosen(&ctx, "class", 64)?;
    let status = chosen(&ctx, "status", 20)?;
    let offset = count(&ctx, "offset", 0, 1_000_000, 0)?;
    let limit = count(&ctx, "limit", 1, 500, 200)?;
    let mut found = views_of(&ctx, None).await?;
    found.retain(|view| {
        long_lead.is_none_or(|wanted| view.derived.long_lead == wanted)
            && critical.is_none_or(|wanted| view.derived.critical == wanted)
            && overdue.is_none_or(|wanted| (view.derived.order_status == "overdue") == wanted)
            && route.is_none_or(|wanted| view.item.procurement_route.as_deref().unwrap_or("unset") == wanted)
            && class.is_none_or(|wanted| view.item.component_class_code == wanted)
            && status.is_none_or(|wanted| view.item.status == wanted)
    });
    let total = found.len();
    let mut shown: Vec<View> = found.into_iter().skip(offset).take(limit).collect();
    views::capabilities(&ctx, &user, &mut shown).await?;
    Reply::json(&json!({"items": shown, "total": total, "offset": offset, "limit": limit}))
}

async fn get_item(ctx: Ctx, user: Principal) -> Outcome {
    let mut found = views_of(&ctx, Some(ctx.id("item_id")?)).await?;
    views::capabilities(&ctx, &user, &mut found).await?;
    match found.first() {
        Some(view) => Reply::json(view),
        None => missing(&ctx, "item_not_found"),
    }
}

/// Items with a date come first, least float first; equal ones stay in code order.
fn by_float(view: &View) -> (bool, i64) {
    (view.derived.float_days.is_none(), view.derived.float_days.unwrap_or(0))
}

async fn long_lead(ctx: Ctx, user: Principal) -> Outcome {
    let mut found = views_of(&ctx, None).await?;
    found.retain(|view| view.derived.long_lead && view.item.status != "cancelled");
    found.sort_by(|a, b| by_float(a).cmp(&by_float(b)).then_with(|| a.item.code.cmp(&b.item.code)));
    views::capabilities(&ctx, &user, &mut found).await?;
    let count = found.len();
    Reply::json(&json!({"items": found, "total": count, "offset": 0, "limit": count}))
}

#[derive(sqlx::FromRow)]
struct Position {
    id: String,
    kind: String,
    name: String,
    reach_m: Option<f64>,
    max_load_t: Option<f64>,
    from_date: Option<String>,
    to_date: Option<String>,
}

fn tally(counts: &mut Map<String, Value>, key: &str) {
    let now = counts.get(key).and_then(Value::as_u64).unwrap_or(0);
    counts.insert(key.to_owned(), json!(now + 1));
}

async fn frame_summary(ctx: Ctx, _: Principal) -> Outcome {
    let mut found = views_of(&ctx, None).await?;
    found.retain(|view| view.item.status != "cancelled");
    let project = ctx.project()?;
    let positions: Vec<Position> = sqlx::query_as(
        "SELECT id, kind, name, reach_m::float8 AS reach_m, max_load_t::float8 AS max_load_t, \
                from_date::text AS from_date, to_date::text AS to_date \
           FROM oe_site_logistics_plant_position WHERE project_id = $1 ORDER BY kind",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let pin: Option<(String, String, i32)> = sqlx::query_as(
        "SELECT catalogue_source, catalogue_id, catalogue_version FROM oe_plant_settings WHERE project_id = $1",
    )
    .bind(project)
    .fetch_optional(&ctx.pool)
    .await?;
    let services: Vec<ItService> =
        sqlx::query_as(IT_SERVICES).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let (mut by_class, mut by_route) = (Map::new(), Map::new());
    for view in &found {
        tally(&mut by_class, &view.item.item_class);
        tally(&mut by_route, view.item.procurement_route.as_deref().filter(|r| !r.is_empty()).unwrap_or("unset"));
    }
    let counted = |test: fn(&View) -> bool| found.iter().filter(|view| test(view)).count();
    let mut long: Vec<&View> = found.iter().filter(|view| view.derived.long_lead).collect();
    long.sort_by_key(|view| by_float(view));
    let long: Vec<Value> = long
        .into_iter()
        .map(|view| {
            json!({
                "code": view.item.code, "title": view.item.title,
                "effective_lead_weeks": view.derived.effective_lead_weeks, "lead_source": view.derived.lead_source,
                "latest_order_date": view.derived.latest_order_date, "float_days": view.derived.float_days,
                "procurement_route": view.item.procurement_route,
            })
        })
        .collect();
    let positions: Vec<Value> = positions
        .into_iter()
        .map(|p| {
            json!({
                "id": p.id, "kind": p.kind, "name": p.name, "reach_m": p.reach_m, "max_load_t": p.max_load_t,
                "from_date": p.from_date, "to_date": p.to_date,
            })
        })
        .collect();
    let services: Vec<Value> = services
        .iter()
        .map(|s| json!({"id": s.id, "kind": s.kind, "responsible_party": s.responsible_party, "status": s.status}))
        .collect();
    let catalogue =
        pin.map_or_else(|| "shipped:neutral".to_owned(), |(source, id, version)| format!("{source}:{id}@{version}"));
    Reply::json(&json!({
        "catalogue": catalogue,
        "item_count": found.len(),
        "critical_count": counted(|view| view.derived.critical),
        "long_lead_count": counted(|view| view.derived.long_lead),
        "overdue_count": counted(|view| view.derived.order_status == "overdue"),
        "by_item_class": by_class,
        "by_route": by_route,
        "long_lead": long,
        "site_plant": positions,
        "it_services": services,
    }))
}

/// One result of one rule. `failed` names the texts of the rule and what goes into them.
struct Finding {
    rule: &'static str,
    severity: &'static str,
    element: String,
    failed: Option<(&'static str, Vec<(&'static str, String)>)>,
}

const ERROR: &str = "error";
const WARNING: &str = "warning";

fn finding(
    out: &mut Vec<Finding>,
    rule: &'static str,
    severity: &'static str,
    passed: bool,
    element: &str,
    values: Vec<(&'static str, String)>,
) {
    let failed = (!passed).then_some((rule, values));
    out.push(Finding { rule, severity, element: element.to_owned(), failed });
}

/// A rule about one item at a time: nothing where it does not apply.
fn each(
    out: &mut Vec<Finding>,
    items: &[View],
    rule: &'static str,
    judge: impl Fn(&View) -> Option<(&'static str, bool, Vec<(&'static str, String)>)>,
) {
    for view in items {
        if let Some((severity, passed, mut values)) = judge(view) {
            values.push(("item", view.item.code.clone()));
            finding(out, rule, severity, passed, &view.item.code, values);
        }
    }
}

fn graded(view: &View) -> &'static str {
    if at_least(&view.item.status, ROUTE_SET) { ERROR } else { WARNING }
}

/// The first day of the gates that enable construction start, and whether the project has a model.
async fn gate_date(ctx: &Ctx) -> Result<Option<String>, Stop> {
    let Some(model) = governance::catalogue(ctx).await? else { return Ok(None) };
    let phases: Vec<&str> = model
        .phases
        .iter()
        .filter(|phase| phase.enables.iter().any(|what| what == "construction_start"))
        .map(|phase| phase.code.as_str())
        .collect();
    let codes: Vec<&str> = model
        .gates
        .iter()
        .filter(|gate| phases.contains(&gate.to_phase.as_str()))
        .map(|gate| gate.code.as_str())
        .collect();
    if codes.is_empty() {
        return Ok(None);
    }
    let gates = governance::gates(ctx, &model).await?;
    let days = gates.iter().filter(|gate| codes.contains(&gate.code.as_str())).filter_map(|gate| gate.target_date);
    Ok(days.min().map(|day| day.to_string()))
}

/// Every rule against the register of the project, with the items the rules saw.
async fn findings(ctx: &Ctx) -> Result<(Vec<View>, Vec<Finding>), Stop> {
    let today = views::today(ctx)?.to_string();
    let mut items = views_of(ctx, None).await?;
    items.retain(|view| view.item.status != "cancelled");
    let gate = gate_date(ctx).await?;
    let slots: Vec<Slot> =
        sqlx::query_as(crate::SLOTS_OF_PROJECT).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    let services: Vec<ItService> =
        sqlx::query_as(IT_SERVICES).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    let held: Vec<(&str, &Slot)> = slots
        .iter()
        .filter(|slot| slot.status == "held")
        .filter_map(|slot| {
            let item = items.iter().find(|view| view.item.id.0 == slot.plant_item_id.0)?;
            Some((item.item.code.as_str(), slot))
        })
        .collect();
    let mut out = Vec::new();
    each(&mut out, &items, "lead_time_has_enquiry_date", |v| {
        v.derived.long_lead.then(|| (ERROR, v.quote_count > 0, Vec::new()))
    });
    each(&mut out, &items, "lead_time_fresh", |v| {
        (v.basis_count > 0 && !is_ordered(&v.item.status)).then(|| (WARNING, !v.derived.quote_stale, Vec::new()))
    });
    each(&mut out, &items, "single_basis_quote", |v| {
        at_least(&v.item.status, 2).then(|| (ERROR, v.basis_count == 1, Vec::new()))
    });
    each(&mut out, &items, "critical_has_market_evidence", |v| {
        (v.derived.critical && at_least(&v.item.status, 1)).then(|| (graded(v), v.derived.market_evidence, Vec::new()))
    });
    each(&mut out, &items, "order_not_overdue", |v| {
        let date = v.derived.latest_order_date.clone()?;
        let severity = if v.derived.order_status == "due_soon" { WARNING } else { ERROR };
        (!is_ordered(&v.item.status)).then(|| (severity, v.derived.order_status == "ok", vec![("date", date)]))
    });
    each(&mut out, &items, "vendor_bound_has_reason", |v| {
        let named = v.derived.vendor_findings.contains(&"neutral_spec_names_vendor");
        let bare = v.derived.vendor_findings.contains(&"vendor_bound_needs_reason");
        Some(if named { (WARNING, false, Vec::new()) } else { (ERROR, !bare, Vec::new()) })
    });
    each(&mut out, &items, "critical_has_decision_paper", |v| {
        (v.derived.critical && at_least(&v.item.status, 1))
            .then(|| (graded(v), v.derived.paper_status.as_deref() == Some("approved"), Vec::new()))
    });
    each(&mut out, &items, "route_consistent_with_package_plan", |v| {
        let found = &v.route_findings;
        v.item.procurement_route.is_some().then(|| (ERROR, found.is_empty(), vec![("reason", found.join(","))]))
    });
    for (code, slot) in &held {
        let passed = parts::hold_blockers(slot)?.is_empty();
        finding(&mut out, "slot_terms_complete", ERROR, passed, code, vec![("item", (*code).to_owned())]);
    }
    for view in items.iter().filter(|view| view.derived.slot_after_order_date) {
        let code = &view.item.code;
        out.push(Finding {
            rule: "slot_terms_complete",
            severity: WARNING,
            element: code.clone(),
            failed: Some(("slot_after_order_date", vec![("item", code.clone())])),
        });
    }
    for (code, slot) in &held {
        let passed = slot.convert_by_date.as_ref().is_none_or(|day| *day >= today);
        finding(&mut out, "slot_not_expired", ERROR, passed, code, vec![("item", (*code).to_owned())]);
    }
    each(&mut out, &items, "delivery_limits_complete", |v| {
        let limited = matches!(v.item.item_class.as_str(), "main_component" | "user_equipment");
        let gaps = &v.derived.delivery_limit_gaps;
        (limited && at_least(&v.item.status, 2)).then(|| (graded(v), gaps.is_empty(), vec![("steps", gaps.join(", "))]))
    });
    each(&mut out, &items, "critical_has_strategic_spares", |v| {
        (v.derived.critical && at_least(&v.item.status, ROUTE_SET))
            .then(|| (ERROR, v.derived.strategic_spares_ok, Vec::new()))
    });
    each(&mut out, &items, "redundancy_quantity", |v| Some((WARNING, v.derived.redundancy_ok, Vec::new())));
    for service in &services {
        let Some(from) = &service.needed_from else { continue };
        let late = gate.as_ref().is_some_and(|gate| from > gate);
        if service.kind != "cde_access" || service.status == "retired" || late {
            continue;
        }
        let linked = service.cde_container_id.is_some();
        finding(&mut out, "it_cde_linked", ERROR, linked, &service.id.0, Vec::new());
    }
    Ok((items, out))
}

async fn validation(ctx: Ctx, _: Principal) -> Outcome {
    let (_, found) = findings(&ctx).await?;
    let texts = ctx.texts("modules/plant_register/messages")?;
    let mut rows = Vec::with_capacity(found.len());
    for finding in found {
        let (message, suggestion) = match &finding.failed {
            None => (texts.say("plant.common.ok", &[])?, None),
            Some((key, values)) => {
                let mut values = values.clone();
                for (name, text) in &mut values {
                    if *name == "reason" {
                        let said = text.split(',').map(|found| match found.split_once(':') {
                            Some((_, reason)) => texts.say(&format!("plant.reasons.{reason}"), &[]),
                            None => texts.say(&format!("plant.errors.{found}"), &[]),
                        });
                        *text = said.collect::<Result<Vec<_>, _>>()?.join("; ");
                    }
                }
                let values: Vec<(&str, &str)> = values.iter().map(|(name, text)| (*name, text.as_str())).collect();
                let message = texts.say(&format!("plant.rules.{key}.fail"), &values)?;
                (message, Some(texts.say(&format!("plant.rules.{key}.suggestion"), &[])?))
            }
        };
        rows.push(json!({
            "rule_id": format!("plant_register.{}", finding.rule), "passed": finding.failed.is_none(),
            "severity": finding.severity, "message": message, "element_ref": finding.element,
            "suggestion": suggestion,
        }));
    }
    let count = rows.len();
    Reply::json(&json!({"items": rows, "total": count, "offset": 0, "limit": count}))
}

/// Whether the frame document of the plant area exists, and whether a file is attached to it.
async fn frame_document(ctx: &Ctx) -> Result<Option<Option<String>>, Stop> {
    let Some(model) = governance::catalogue(ctx).await? else { return Ok(None) };
    let Some(host) = model.host("plant") else { return Ok(None) };
    let sql = "SELECT d.container_id FROM oe_governance_document d JOIN oe_governance_area a ON a.id = d.area_id \
                WHERE d.project_id = $1 AND NOT a.retired AND a.code = $2 AND d.doc_type = $3 \
                ORDER BY a.sort_order LIMIT 1";
    Ok(sqlx::query_scalar(sql).bind(ctx.project()?).bind(&host.area).bind(&host.code).fetch_optional(&ctx.pool).await?)
}

/// `at_least(route_set)` and an approved paper, or the item is open.
fn critical_open(view: &View) -> bool {
    view.derived.critical
        && (!at_least(&view.item.status, ROUTE_SET) || view.derived.paper_status.as_deref() != Some("approved"))
}

/// A long-lead item is secured by one fresh basis quote and an order, or a date that has not passed.
fn long_lead_open(view: &View) -> bool {
    let quoted = view.basis_count == 1 && !view.derived.quote_stale;
    let dated = is_ordered(&view.item.status)
        || (view.derived.latest_order_date.is_some() && view.derived.order_status != "overdue");
    view.derived.long_lead && !(quoted && dated)
}

async fn readiness(ctx: Ctx, _: Principal) -> Outcome {
    let (items, found) = findings(&ctx).await?;
    let errors: Vec<Value> = found
        .iter()
        .filter(|finding| finding.failed.is_some() && finding.severity == ERROR)
        .map(|finding| json!({"rule_id": format!("plant_register.{}", finding.rule), "element_ref": finding.element}))
        .collect();
    let open = |test: fn(&View) -> bool| -> Vec<String> {
        items.iter().filter(|view| test(view)).map(|view| view.item.code.clone()).collect()
    };
    let (critical, long) = (open(critical_open), open(long_lead_open));
    let frame = frame_document(&ctx).await?;
    let attached = matches!(frame, Some(Some(_)));
    let model = "SELECT EXISTS (SELECT 1 FROM oe_governance_model WHERE project_id = $1)";
    let gates: bool = sqlx::query_scalar(model).bind(ctx.project()?).fetch_one(&ctx.pool).await?;
    let ready = errors.is_empty() && critical.is_empty() && long.is_empty() && (attached || !gates);
    Reply::json(&json!({
        "gates_in_use": gates,
        "ready": ready,
        "error_findings": errors,
        "critical_open": critical,
        "long_lead_open": long,
        "frame_document_attached": attached,
        "frame_document_exists": frame.is_some(),
    }))
}

async fn submittal_lead_time(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let item: Option<String> = sqlx::query_scalar(
        "SELECT id FROM oe_plant_item WHERE project_id = $1 AND submittal_id = $2 AND status <> 'cancelled' \
          ORDER BY code LIMIT 1",
    )
    .bind(project)
    .bind(ctx.id("submittal_id")?)
    .fetch_optional(&ctx.pool)
    .await?;
    let view = match &item {
        None => None,
        Some(item) => {
            let mut db = ctx.pool.acquire().await.map_err(failed)?;
            views::load(&ctx, &mut db, Some(item), views::today_now()).await?.into_iter().next()
        }
    };
    let view = view.as_ref();
    Reply::json(&json!({
        "owned_by_plant_item": view.is_some(),
        "reason": view.map(|_| "lead_time_owned_by_plant_item"),
        "plant_item_id": view.map(|view| &view.item.id),
        "plant_item_code": view.map(|view| &view.item.code),
        "effective_lead_weeks": view.and_then(|view| view.derived.effective_lead_weeks),
        "long_lead": view.map(|view| view.derived.long_lead),
        "latest_order_date": view.and_then(|view| view.derived.latest_order_date.as_ref()),
    }))
}

macro_rules! at {
    ($path:literal) => {
        concat!("/api/v1/plant-register/projects/{project_id}/", $path)
    };
}

pub fn declare(module: Module) -> Module {
    let of_project = Access::Project { permission: Some("plant.read"), rule: Rule::Shared };
    module
        .get("list_items", at!("items"), of_project, State::On, list_items)
        .get("get_item", at!("items/{item_id}"), of_project, State::On, get_item)
        .get("long_lead", at!("long-lead"), of_project, State::On, long_lead)
        .get("frame_summary", at!("frame-summary"), of_project, State::On, frame_summary)
        .get("readiness", at!("readiness"), of_project, State::On, readiness)
        .get("validation", at!("validation"), of_project, State::On, validation)
        .get(
            "submittal_lead_time",
            at!("submittals/{submittal_id}/lead-time"),
            of_project,
            State::On,
            submittal_lead_time,
        )
}
