//! AI agents: the run history, what the runs say, how sure they rightly were, the user's own
//! agents, the drafts waiting for review and the feedback counts. Nothing here calls a model. What
//! reads the registries of agents and tools or the keys of a provider stays in Python.

mod accuracy;
mod custom;
mod feedback;
mod results;
mod runs;

use oe_core::{Access, Module, Rule, State};

const READ: &str = "ai_agents.read";

#[must_use]
pub fn module() -> Module {
    let anyone = Access::Permission("ai_agents.read");
    // These may name a project, which only narrows the caller's own rows.
    let own_rows = Access::NoProject { permission: Some(READ), reason: "the handler reads the caller's rows only" };
    let own_run = Access::NoProject { permission: Some(READ), reason: "the handler shows a run to its author only" };
    let own_agent =
        Access::NoProject { permission: Some(READ), reason: "the handler shows an agent to its owner only" };
    let of_project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    Module::new("ai_agents")
        .shipped("list_event_triggers_endpoint", "/api/v1/ai-agents/triggers/", anyone)
        .get("list_runs", "/api/v1/ai-agents/runs/", own_rows, State::On, runs::own)
        .get("list_automated_runs", "/api/v1/ai-agents/runs/automated", anyone, State::On, runs::automated)
        .get("get_run", "/api/v1/ai-agents/runs/{run_id}", own_run, State::On, runs::one)
        .get("get_run_proposals", "/api/v1/ai-agents/runs/{run_id}/proposals", own_run, State::On, results::proposals)
        .get("project_insights", "/api/v1/ai-agents/insights", own_rows, State::On, results::insights)
        .get("get_accuracy_scoreboard", "/api/v1/ai-agents/accuracy/", own_rows, State::On, accuracy::board)
        .get("list_custom", "/api/v1/ai-agents/custom/", anyone, State::On, custom::list)
        .get("get_custom", "/api/v1/ai-agents/custom/{agent_id}", own_agent, State::On, custom::one)
        .get("get_schedule", "/api/v1/ai-agents/custom/{agent_id}/schedule", own_agent, State::On, custom::schedule)
        .get(
            "list_drafts",
            "/api/v1/ai-agents/catalogue/projects/{project_id}/drafts",
            of_project,
            State::On,
            runs::drafts,
        )
        .get(
            "run_history",
            "/api/v1/ai-agents/catalogue/projects/{project_id}/runs",
            of_project,
            State::On,
            runs::history,
        )
        .get("feedback_summary", "/api/v1/ai-agents/feedback/summary", own_rows, State::On, feedback::summary)
}
