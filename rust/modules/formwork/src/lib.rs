//! Formwork catalogue, priced assignments, their pour cycles and the project totals.

mod records;
mod summary;
mod write;

use oe_core::{Access, Module, Rule, State};

#[must_use]
pub fn module() -> Module {
    let by_query = Access::Project { permission: None, rule: Rule::Shared };
    let by_record = Access::NoProject { permission: None, reason: "the handler checks the project of the record" };
    let catalogue = Access::NoProject { permission: None, reason: "the catalogue belongs to no project" };
    let module = Module::new("formwork")
        .get("list_systems", "/api/v1/formwork/systems/", Access::SignedIn, State::On, records::list_systems)
        .get("get_system", "/api/v1/formwork/systems/{system_id}", catalogue, State::On, records::get_system)
        .get("get_system_usage", "/api/v1/formwork/systems/{system_id}/usage", catalogue, State::On, summary::usage)
        .get("list_assignments", "/api/v1/formwork/assignments/", by_query, State::On, records::list_assignments)
        .get(
            "get_assignment",
            "/api/v1/formwork/assignments/{assignment_id}",
            by_record,
            State::On,
            records::get_assignment,
        )
        .get(
            "get_assignment_cycle",
            "/api/v1/formwork/assignments/{assignment_id}/cycle",
            by_record,
            State::On,
            summary::cycle,
        )
        .get(
            "list_schedule_lines",
            "/api/v1/formwork/assignments/{assignment_id}/schedule-lines/",
            by_record,
            State::On,
            records::list_schedule_lines,
        )
        .get("get_project_summary", "/api/v1/formwork/summary", by_query, State::On, summary::project);
    write::declare(module)
}
