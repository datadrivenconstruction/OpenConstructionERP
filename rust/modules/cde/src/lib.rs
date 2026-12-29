//! Common data environment: containers, revisions, the audit trail, organisations and readiness.
//!
//! An organisation's work in progress is shown to its own people, the project owner and
//! administrators. Settings, the go-live gate and the approval presets write on a read and stay
//! in Python, as do the routes of the naming mask that need its engine.

mod organisations;
mod reference;
mod register;

use oe_core::{Access, Module, Rule, State};

#[must_use]
pub fn module() -> Module {
    let permission = Some("cde.read");
    let read = Access::Permission("cde.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_id = Access::NoProject { permission, reason: "the handler checks the project of the container" };
    Module::new("cde")
        .get("suitability_codes", "/api/v1/cde/suitability-codes/", Access::SignedIn, State::On, reference::suitability)
        .or_anonymous()
        .get(
            "suitability_codes_bare",
            "/api/v1/cde/suitability-codes",
            Access::SignedIn,
            State::On,
            reference::suitability,
        )
        .or_anonymous()
        .get("functional_roles", "/api/v1/cde/functional-roles/", Access::SignedIn, State::On, reference::roles)
        .or_anonymous()
        .get("functional_roles_bare", "/api/v1/cde/functional-roles", Access::SignedIn, State::On, reference::roles)
        .or_anonymous()
        .get("naming_presets", "/api/v1/cde/naming/presets/", read, State::On, reference::naming_presets)
        .get("organisation_roles", "/api/v1/cde/organisations/roles/", read, State::On, reference::organisation_roles)
        .get("organisations", "/api/v1/cde/organisations/", of_project, State::On, organisations::list)
        .reading(|ctx| organisations::Filter::read(ctx).map(drop))
        .get("my_organisation", "/api/v1/cde/organisations/mine/", of_project, State::On, organisations::mine)
        .get("containers", "/api/v1/cde/containers/", of_project, State::On, register::containers)
        .reading(|ctx| register::Filter::read(ctx).map(drop))
        .get("containers_bare", "/api/v1/cde/containers", of_project, State::On, register::containers)
        .reading(|ctx| register::Filter::read(ctx).map(drop))
        .get("stats", "/api/v1/cde/stats/", of_project, State::On, register::stats)
        .get("stats_bare", "/api/v1/cde/stats", of_project, State::On, register::stats)
        .get("readiness", "/api/v1/cde/readiness/", of_project, State::On, register::readiness)
        .get("readiness_bare", "/api/v1/cde/readiness", of_project, State::On, register::readiness)
        .get("container", "/api/v1/cde/containers/{container_id}", by_id, State::On, register::container)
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
