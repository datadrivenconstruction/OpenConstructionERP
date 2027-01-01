//! Site logistics: the delivery board, the writes of gates and zones, and records of the plan.

use std::sync::LazyLock;

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, History, Module, Principal, Refusal, Reply, Rule, State, Stop,
    Written,
};
use serde_json::{Map, Value, json};

mod areas;
mod bill;
mod customs;
mod deliveries;
mod documents;
mod lists;
mod media;
mod permits;
mod plan;
mod reads;
mod registers;
mod remove;
mod stages;
mod values;
mod write;

const NAME: &str = "site_logistics";

#[must_use]
pub fn module() -> Module {
    let of_row = Access::NoProject {
        permission: Some("site_logistics.write"),
        reason: "the handler checks the project of the row",
    };
    let new = Access::ProjectInBody { permission: Some("site_logistics.write"), rule: Rule::Shared };
    let gate = "/api/v1/site-logistics/gates/{gate_id}";
    let module = registers::declare(plan::declare(reads::declare(Module::new(NAME))))
        .write(
            "delete_delivery",
            Method::DELETE,
            "/api/v1/site-logistics/deliveries/{delivery_id}",
            of_row,
            State::On,
            write::delete_delivery,
        )
        .write_body("create_gate", Method::POST, "/api/v1/site-logistics/gates/", new, State::On, write::create_gate)
        .write_body("update_gate", Method::PATCH, gate, of_row, State::On, write::update_gate)
        .write("delete_gate", Method::DELETE, gate, of_row, State::On, write::delete_gate)
        .write_body(
            "create_zone",
            Method::POST,
            "/api/v1/site-logistics/laydown-zones/",
            new,
            State::On,
            write::create_zone,
        )
        .write(
            "delete_zone",
            Method::DELETE,
            "/api/v1/site-logistics/laydown-zones/{zone_id}",
            of_row,
            State::On,
            write::delete_zone,
        );
    let plan = Access::Project { rule: Rule::Shared, permission: Some("site_logistics.write") };
    let mut module = module.write_body(
        "update_zone",
        Method::PATCH,
        "/api/v1/site-logistics/laydown-zones/{zone_id}",
        of_row,
        State::On,
        write::update_zone,
    );
    module = bookings(module)
        .write(
            "plan_delete_demand",
            Method::DELETE,
            "/api/v1/site-logistics/projects/{project_id}/demands/{demand_id}",
            plan,
            State::On,
            remove::demand,
        )
        .write(
            "plan_delete_stage",
            Method::DELETE,
            "/api/v1/site-logistics/projects/{project_id}/stages/{stage_id}",
            plan,
            State::On,
            remove::stage,
        )
        .write(
            "plan_delete_transport",
            Method::DELETE,
            "/api/v1/site-logistics/projects/{project_id}/transports/{transport_id}",
            plan,
            State::On,
            remove::transport,
        )
        .write(
            "plan_delete_permit",
            Method::DELETE,
            "/api/v1/site-logistics/projects/{project_id}/permits/{permit_id}",
            plan,
            State::On,
            remove::permit,
        )
        .write(
            "plan_delete_customs",
            Method::DELETE,
            "/api/v1/site-logistics/projects/{project_id}/customs/{case_id}",
            plan,
            State::On,
            remove::customs,
        )
        .write(
            "plan_delete_complaint",
            Method::DELETE,
            "/api/v1/site-logistics/projects/{project_id}/neighbour-issues/{issue_id}",
            plan,
            State::On,
            remove::complaint,
        )
        .write(
            "plan_delete_coordination",
            Method::DELETE,
            "/api/v1/site-logistics/projects/{project_id}/coordination/{entry_id}",
            plan,
            State::On,
            remove::coordination,
        );
    records(permits::declare(customs::declare(lists::declare(module)))).write(
        "delete_area",
        Method::DELETE,
        "/api/v1/site-logistics/projects/{project_id}/areas/{area_id}",
        plan,
        State::Off,
        delete_area,
    )
}

/// Booking a delivery and deciding about it.
fn bookings(module: Module) -> Module {
    let new = Access::ProjectInBody { permission: Some("site_logistics.write"), rule: Rule::Shared };
    let reason = "the handler checks the project of the row";
    let change = Access::NoProject { permission: Some("site_logistics.write"), reason };
    let decide = Access::NoProject { permission: Some("site_logistics.approve"), reason };
    let all = "/api/v1/site-logistics/deliveries/";
    let one = "/api/v1/site-logistics/deliveries/{delivery_id}";
    let approve = "/api/v1/site-logistics/deliveries/{delivery_id}/approve/";
    let reject = "/api/v1/site-logistics/deliveries/{delivery_id}/reject/";
    module
        .write_body("create_delivery", Method::POST, all, new, State::On, deliveries::create_delivery)
        .write_body("update_delivery", Method::PATCH, one, change, State::On, deliveries::update_delivery)
        .write_body("approve_delivery", Method::POST, approve, decide, State::On, deliveries::approve_delivery)
        .write_body("reject_delivery", Method::POST, reject, decide, State::On, deliveries::reject_delivery)
}

/// Writing areas, connections, demands, stages and the checklist of a customs case.
fn records(module: Module) -> Module {
    let write = Access::Project { rule: Rule::Shared, permission: Some("site_logistics.write") };
    macro_rules! path {
        ($tail:literal) => {
            concat!("/api/v1/site-logistics/projects/{project_id}/", $tail)
        };
    }
    module
        .write_body("plan_create_stage", Method::POST, path!("stages"), write, State::On, stages::create_stage)
        .write_body(
            "plan_update_stage",
            Method::PATCH,
            path!("stages/{stage_id}"),
            write,
            State::On,
            stages::update_stage,
        )
        .write_body(
            "plan_transition_stage",
            Method::POST,
            path!("stages/{stage_id}/transition"),
            write,
            State::On,
            stages::transition_stage,
        )
        .write_body("plan_create_area", Method::POST, path!("areas"), write, State::On, areas::create_area)
        .write_body("plan_update_area", Method::PATCH, path!("areas/{area_id}"), write, State::On, areas::update_area)
        .write_body(
            "plan_put_allocations",
            Method::PUT,
            path!("areas/{area_id}/allocations"),
            write,
            State::On,
            areas::put_allocations,
        )
        .write_body("plan_create_media", Method::POST, path!("media"), write, State::On, media::create_media)
        .write_body(
            "plan_update_media",
            Method::PATCH,
            path!("media/{media_id}"),
            write,
            State::On,
            media::update_media,
        )
        .write_body(
            "plan_transition_media",
            Method::POST,
            path!("media/{media_id}/transition"),
            write,
            State::On,
            media::transition_media,
        )
        .write("plan_delete_media", Method::DELETE, path!("media/{media_id}"), write, State::On, media::delete_media)
        .write_body(
            "plan_create_demand",
            Method::POST,
            path!("media/{media_id}/demands"),
            write,
            State::On,
            media::create_demand,
        )
        .write_body(
            "plan_update_demand",
            Method::PATCH,
            path!("demands/{demand_id}"),
            write,
            State::On,
            media::update_demand,
        )
        .write_body(
            "plan_add_document",
            Method::POST,
            path!("customs/{case_id}/documents"),
            write,
            State::On,
            documents::add_document,
        )
        .write_body(
            "plan_update_document",
            Method::PATCH,
            path!("customs-documents/{document_id}"),
            write,
            State::On,
            documents::update_document,
        )
}

static ERRORS: LazyLock<Value> =
    LazyLock::new(|| serde_json::from_str(include_str!(concat!(env!("OUT_DIR"), "/errors.json"))).expect("valid JSON"));

fn not_found(code: &str, language: &str) -> Stop {
    planned(StatusCode::NOT_FOUND, code, language)
}

/// The refusal of the planning service, its text in the language of the reader.
fn planned(status: StatusCode, code: &str, language: &str) -> Stop {
    explained(status, code, language, None)
}

/// A move the states do not allow, which Python answers with both of them.
fn unreachable_state(from: &str, to: &str, language: &str) -> Stop {
    explained(StatusCode::CONFLICT, "invalid_transition", language, Some(format!("{from}->{to}")))
}

fn explained(status: StatusCode, code: &str, language: &str, info: Option<String>) -> Stop {
    let text = |language: &str| ERRORS.get(language)?.get(code)?.as_str();
    let base = language.split('-').next().unwrap_or(language);
    let Some(message) = text(language).or_else(|| text(base)).or_else(|| text("en")) else {
        return Stop::Forward("an error without a text");
    };
    let mut detail = json!({
        "code": code,
        "message_key": format!("site_logistics.errors.{code}"),
        "message": message,
    });
    if let Some(info) = info {
        detail["info"] = json!(info);
    }
    Refusal::new(status, detail).into()
}

async fn delete_area(ctx: Ctx, _user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (project, area) = (ctx.project()?, ctx.id("area_id")?);
    let found: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_site_logistics_area WHERE id = $1 AND project_id = $2 FOR UPDATE")
            .bind(area)
            .bind(project)
            .fetch_optional(change.db())
            .await?;
    if found.is_none() {
        return Err(not_found("area_not_found", ctx.language));
    }
    // The zones of the area stay and lose the link. Its allocations go with it, by the foreign key.
    sqlx::query(
        "UPDATE oe_site_logistics_laydown_zone SET site_area_id = NULL, updated_at = clock_timestamp() \
         WHERE project_id = $1 AND site_area_id = $2",
    )
    .bind(project)
    .bind(area)
    .execute(change.db())
    .await?;
    sqlx::query("DELETE FROM oe_site_logistics_area WHERE id = $1").bind(area).execute(change.db()).await?;
    let history = History::Rows(vec![Activity {
        entity_type: "logistics_area",
        entity_id: area.to_owned(),
        action: "area_deleted",
        module: Some(NAME),
        metadata: Map::new(),
    }]);
    let events = Events::Send(vec![Event {
        name: "site_logistics.area_balance.changed",
        source_module: NAME,
        object: format!("logistics_area:{area}"),
        data: json!({"project_id": project, "area_id": area}),
    }]);
    Ok(change.done(Reply::empty(), history, events))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_error_is_in_the_language_of_the_reader() {
        let message = |language| match not_found("area_not_found", language) {
            Stop::Refuse(refusal) => refusal.detail["message"].as_str().unwrap().to_owned(),
            Stop::Forward(reason) => panic!("{reason}"),
        };
        assert_eq!(message("en"), "Site area not found.");
        assert_eq!(message("de"), "Fläche nicht gefunden.");
        assert_eq!(message("xx"), message("en"));
        assert!(matches!(not_found("no_such_code", "en"), Stop::Forward(_)));
    }
}
