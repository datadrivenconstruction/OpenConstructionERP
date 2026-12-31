//! Whether the project is ready with its stakeholders, and the rules of the module over it.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, Texts};
use serde::Serialize;
use serde_json::json;

use crate::{
    commitments::commitments,
    framework::{Context, context},
    mandates,
    organisation::{organisation, today},
    page,
    plan::{held, items},
    register::{History, Person, history, people},
};

/// Codes of the stakeholders to be managed closely, with a gap no live plan item covers.
async fn unplanned(ctx: &Ctx, found: &Context, people: &[Person], history: &History) -> Result<Vec<String>, Stop> {
    let plan = items(ctx).await?;
    let mut out: Vec<String> = people
        .iter()
        .filter(|person| person.status == "active")
        .filter(|person| {
            let current = history.by_method(person, &found.settings.analysis_method);
            current.is_some_and(|row| row.classification.as_deref() == Some("manage_closely"))
                && history.gap(person, &found.framework).is_some_and(|gap| gap > 0)
                && !plan.iter().any(|item| item.live() && item.reaches(person.id(), &person.category))
        })
        .map(|person| person.code.clone())
        .collect();
    out.sort_unstable();
    Ok(out)
}

pub(crate) async fn readiness(ctx: Ctx, _: Principal) -> Outcome {
    let day = today(&ctx)?;
    let found = context(&ctx).await?;
    let (people, history) = (people(&ctx).await?, history(&ctx).await?);
    let active = people.iter().filter(|person| person.status == "active");
    let external: Vec<&Person> = active.filter(|person| found.framework.external(&person.category)).collect();
    let assessed = external.iter().filter(|person| history.knows(person)).count();
    let gaps = unplanned(&ctx, &found, &people, &history).await?;
    let all = organisation(&ctx).await?;
    let missing = mandates::missing(&found.framework, &all.rows);
    let vacant = mandates::vacant(&found.framework, &all.holders, day, true);
    let promised = commitments(&ctx, None).await?;
    let unexplained = |c: &&crate::commitments::Commitment| c.status == "breached" && blank(&c.breach_rationale);
    let breached: Vec<&str> = promised.iter().filter(unexplained).map(|c| c.code.as_str()).collect();
    let overdue: Vec<&str> = promised.iter().filter(|c| c.overdue(day)).map(|c| c.code.as_str()).collect();
    let state = |ok: bool| if ok { "met" } else { "not_met" };
    Reply::json(&json!({
        "register_present": {"status": state(assessed > 0), "external": external.len(), "assessed": assessed},
        "key_stakeholders_planned": {"status": state(gaps.is_empty()), "without_plan": gaps.len(), "refs": gaps},
        "mandates_complete": {"status": state(missing.is_empty()), "missing": missing.len(), "refs": missing},
        "roles_filled": {"status": state(vacant.is_empty()), "vacant": vacant.len(), "refs": vacant},
        "commitments_tracked": {
            "status": state(breached.is_empty()),
            "breached": breached.len(),
            "refs": breached,
            "overdue": overdue.len(),
            "overdue_refs": overdue,
        },
    }))
}

fn blank(text: &str) -> bool {
    oe_core::text::py_strip(text).is_empty()
}

#[derive(Serialize)]
struct Finding {
    rule_id: String,
    passed: bool,
    severity: &'static str,
    message: String,
    element_ref: String,
    suggestion: Option<String>,
}

struct Findings {
    texts: Texts,
    out: Vec<Finding>,
}

impl Findings {
    fn add(&mut self, rule: &str, severity: &'static str, passed: bool, element: &str) -> Result<(), Stop> {
        let key = |end: &str| format!("stakeholders.rules.{rule}.{end}");
        let message =
            if passed { self.texts.say("common.ok", &[]) } else { self.texts.say(&key("fail"), &[("ref", element)]) };
        let suggestion = if passed { None } else { Some(self.texts.say(&key("suggestion"), &[])?) };
        self.out.push(Finding {
            rule_id: format!("stakeholders.{rule}"),
            passed,
            severity,
            message: message?,
            element_ref: element.to_owned(),
            suggestion,
        });
        Ok(())
    }
}

/// `STAKEHOLDER_RULES` in their order.
pub(crate) async fn validation(ctx: Ctx, _: Principal) -> Outcome {
    ctx.state.runs_as_shipped("stakeholders")?;
    let day = today(&ctx)?;
    let found = context(&ctx).await?;
    let framework = &found.framework;
    let (people, history) = (people(&ctx).await?, history(&ctx).await?);
    let events = held(&ctx).await?;
    let all = organisation(&ctx).await?;
    let mut rules = Findings { texts: ctx.texts("modules/stakeholders/messages")?, out: Vec::new() };
    for person in people.iter().filter(|person| person.status != "archived") {
        let known = framework.knows_category(&person.category);
        rules.add("stakeholder_has_category", "error", known, &person.code)?;
    }
    for person in people.iter().filter(|person| person.status == "active") {
        let external = framework.external(&person.category);
        let due = history.review_due(person, external, found.settings.review_interval_days, day);
        rules.add("assessment_current", "warning", !due, &person.code)?;
    }
    for code in unplanned(&ctx, &found, &people, &history).await? {
        rules.add("key_stakeholder_has_plan", "warning", false, &code)?;
    }
    for event in &events {
        let named = if event.title.is_empty() { &event.id.0 } else { &event.title };
        rules.add("feedback_reported", "warning", !event.unreported(framework, day), named)?;
    }
    let promised = commitments(&ctx, None).await?;
    for row in promised.iter().filter(|row| row.open()) {
        let complete = row.owner_user_id.is_some() && row.due_date.is_some();
        rules.add("commitment_has_owner_and_due", "warning", complete, &row.code)?;
    }
    for row in promised.iter().filter(|row| row.open()) {
        let broken = row.overdue(day) || row.status == "breached" && blank(&row.breach_rationale);
        rules.add("commitment_not_breached", "error", !broken, &row.code)?;
    }
    let missing = mandates::missing(framework, &all.rows);
    for decision in framework.decision_types.iter().filter(|decision| decision.required) {
        rules.add("mandate_one_decider", "error", !missing.contains(&decision.code.as_str()), &decision.code)?;
    }
    for conflict in mandates::conflicts(framework, &all.rows, &all.holders, &all.bodies, day) {
        let fine = conflict.severity == "warning" && conflict.acknowledged;
        rules.add("mandate_no_self_approval", "warning", fine, &conflict.decision_type)?;
    }
    let vacant = mandates::vacant(framework, &all.holders, day, true);
    for role in framework.roles.iter().filter(|role| role.required) {
        rules.add("role_not_vacant", "warning", !vacant.contains(&role.code.as_str()), &role.code)?;
    }
    for body in &all.bodies {
        rules.add("body_quorate", "warning", body.present(&all.holders, day) >= body.needed(day), &body.code)?;
    }
    // Only shipped frameworks get here, and Python refuses to start with one that breaks this rule.
    rules.add("framework_scales_valid", "error", true, &framework.id)?;
    page(&rules.out)
}
