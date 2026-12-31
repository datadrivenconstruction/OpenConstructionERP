//! Common data environment: containers, revisions, the audit trail, organisations and readiness.
//!
//! An organisation's work in progress is shown to its own people, the project owner and
//! administrators. Reading the settings, the go-live gate and the approval presets writes, so those
//! reads stay in Python, as do the routes of the naming mask that need its engine.

mod organisations;
mod reference;
mod register;
mod write;

use http::Method;
use oe_core::{Access, Module, Rule, State};

#[must_use]
pub fn module() -> Module {
    let permission = Some("cde.read");
    let read = Access::Permission("cde.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project of the container" };
    let update = Access::Project { permission: Some("cde.update"), rule: Rule::Shared };
    let naming = Access::NoProject {
        permission: Some("cde.naming.manage"),
        reason: "the handler checks the project the query names",
    };
    let edit =
        Access::NoProject { permission: Some("cde.update"), reason: "the handler checks the project of the container" };
    Module::new("cde")
        .shipped("list_functional_roles", "/api/v1/cde/functional-roles/", Access::SignedIn)
        .or_anonymous()
        .shipped("list_functional_roles_bare", "/api/v1/cde/functional-roles", Access::SignedIn)
        .or_anonymous()
        .shipped("list_suitability_codes", "/api/v1/cde/suitability-codes/", Access::SignedIn)
        .or_anonymous()
        .shipped("list_suitability_codes_bare", "/api/v1/cde/suitability-codes", Access::SignedIn)
        .or_anonymous()
        .write_body("update_cde_settings", Method::PATCH, "/api/v1/cde/settings/", update, State::On, write::settings)
        .write_body(
            "update_cde_settings_bare",
            Method::PATCH,
            "/api/v1/cde/settings",
            update,
            State::On,
            write::settings,
        )
        .write(
            "delete_folder_naming",
            Method::DELETE,
            "/api/v1/cde/naming/folders/{folder_id}",
            naming,
            State::On,
            write::delete_folder_naming,
        )
        .get("naming_presets", "/api/v1/cde/naming/presets/", read, State::On, reference::naming_presets)
        .get("organisation_roles", "/api/v1/cde/organisations/roles/", read, State::On, reference::organisation_roles)
        .get("organisations", "/api/v1/cde/organisations/", of_project, State::On, organisations::list)
        .reading(|ctx| organisations::Filter::read(ctx).map(drop))
        .get("my_organisation", "/api/v1/cde/organisations/mine/", of_project, State::On, organisations::mine)
        .get("containers", "/api/v1/cde/containers/", of_project, State::On, register::containers)
        .reading(|ctx| register::Filter::read(ctx).map(drop))
        .get("containers_bare", "/api/v1/cde/containers", of_project, State::On, register::containers)
        .reading(|ctx| register::Filter::read(ctx).map(drop))
        // Off: Python groups without an order, and two disciplines can share the key "other".
        .get("stats", "/api/v1/cde/stats/", of_project, State::Off, register::stats)
        .get("stats_bare", "/api/v1/cde/stats", of_project, State::Off, register::stats)
        .get("readiness", "/api/v1/cde/readiness/", of_project, State::On, register::readiness)
        .get("readiness_bare", "/api/v1/cde/readiness", of_project, State::On, register::readiness)
        .get("container", "/api/v1/cde/containers/{container_id}", by_id, State::On, register::container)
        .write_body(
            "update_container",
            Method::PATCH,
            "/api/v1/cde/containers/{container_id}",
            edit,
            State::On,
            write::container,
        )
        .get("get_go_live_gate", "/api/v1/cde/go-live/", of_project, State::On, register::go_live)
        .get("get_go_live_gate_bare", "/api/v1/cde/go-live", of_project, State::On, register::go_live)
        .get("history", "/api/v1/cde/containers/{container_id}/history/", by_id, State::On, register::history)
        .get(
            "transmittals",
            "/api/v1/cde/containers/{container_id}/transmittals/",
            by_id,
            State::On,
            register::transmittals,
        )
        .get("revisions", "/api/v1/cde/containers/{container_id}/revisions/", by_id, State::On, register::revisions)
        .get("revision", "/api/v1/cde/revisions/{revision_id}", by_id, State::On, register::revision)
}
