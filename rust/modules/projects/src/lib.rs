//! Projects: the list, one project, and what hangs on it.

mod market;
mod match_write;
mod parts;
mod project;
mod setup;
mod write;

use oe_core::{Access, Module, Rule, State::On};

#[must_use]
pub fn module() -> Module {
    let own = Access::SignedIn;
    let reader = Access::Project { permission: None, rule: Rule::Own };
    let owner = Access::Project { permission: None, rule: Rule::Owner };
    match_write::routes(write::routes(Module::new("projects")))
        .get("list", "/api/v1/projects/", own, On, project::list)
        .get("one", "/api/v1/projects/{project_id}", reader, On, project::one)
        .get("unit_system_default", "/api/v1/projects/unit-system-default", own, On, market::unit_system_default)
        .get("subdivisions", "/api/v1/projects/subdivisions", own, On, market::subdivisions)
        .get("wizard_presets", "/api/v1/projects/wizard/presets", own, On, setup::presets)
        .get("profile", "/api/v1/projects/{project_id}/profile", reader, On, setup::profile)
        .get("modules", "/api/v1/projects/{project_id}/modules", reader, On, setup::modules)
        .get("status_history", "/api/v1/projects/{project_id}/status-history", reader, On, parts::status_history)
        .get(
            "status_history_with_slash",
            "/api/v1/projects/{project_id}/status-history/",
            reader,
            On,
            parts::status_history,
        )
        .get("wbs", "/api/v1/projects/{project_id}/wbs/", reader, On, parts::wbs)
        .get("milestones", "/api/v1/projects/{project_id}/milestones/", owner, On, parts::milestones)
        .get(
            "folder_permissions",
            "/api/v1/projects/{project_id}/folder-permissions/",
            owner,
            On,
            parts::folder_permissions,
        )
        .get("match_settings", "/api/v1/projects/{project_id}/match-settings", owner, On, parts::match_settings)
}
