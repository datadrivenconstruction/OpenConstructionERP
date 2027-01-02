//! What a caller may do to a record, and the code the write would refuse with, as in `guards.py`.

use serde::{Serialize, Serializer};

/// Who asks and what they hold.
pub struct Caller {
    pub id: String,
    pub edit: bool,
    pub manage: bool,
    pub verify: bool,
}

/// A refusal: "not now", or "not for this record" when it does not apply.
#[derive(Clone, Copy)]
pub struct No {
    code: &'static str,
    applies: bool,
}

type Check = Result<(), No>;

const fn no(code: &'static str) -> Check {
    Err(No { code, applies: true })
}

const fn never(code: &'static str) -> Check {
    Err(No { code, applies: false })
}

#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct Flag {
    allowed: bool,
    applies: bool,
    reason: Option<&'static str>,
}

/// "Not for this record" from any check wins, else the first refusal counts.
fn flag(checks: &[Check]) -> Flag {
    let refusals = || checks.iter().filter_map(|check| check.err());
    match refusals().find(|no| !no.applies).or_else(|| refusals().next()) {
        Some(no) => Flag { allowed: false, applies: no.applies, reason: Some(no.code) },
        None => Flag { allowed: true, applies: true, reason: None },
    }
}

impl Caller {
    fn edits(&self) -> Check {
        if self.edit { Ok(()) } else { no("edit_required") }
    }

    fn manages(&self) -> Check {
        if self.manage { Ok(()) } else { no("manage_required") }
    }

    fn verifies(&self) -> Check {
        if self.verify { Ok(()) } else { no("verify_required") }
    }
}

/// The steps a user may take an application to, in the order the work goes.
pub const TARGETS: [&str; 7] =
    ["preparing", "internal_review", "submitted", "validated", "under_review", "info_requested", "withdrawn"];

/// Whether the life of an application has the step. `decided` only comes from a decision.
fn application_moves(from: &str, to: &str) -> bool {
    match from {
        "planned" => matches!(to, "preparing" | "withdrawn"),
        "preparing" => matches!(to, "internal_review" | "submitted" | "withdrawn"),
        "internal_review" => matches!(to, "preparing" | "submitted" | "withdrawn"),
        "submitted" => matches!(to, "validated" | "under_review" | "info_requested" | "withdrawn"),
        "validated" => matches!(to, "under_review" | "info_requested" | "withdrawn"),
        "under_review" => matches!(to, "info_requested" | "withdrawn"),
        "info_requested" => matches!(to, "under_review" | "withdrawn"),
        _ => false,
    }
}

fn application_transition(status: &str, target: &str, internal_review: bool) -> Check {
    if !application_moves(status, target) {
        return never("invalid_transition");
    }
    if target == "internal_review" && !internal_review {
        return never("internal_review_not_enabled");
    }
    if target == "submitted" && internal_review && status == "preparing" {
        return never("internal_review_required");
    }
    Ok(())
}

/// Whether an application may take the step, before a query is asked.
pub fn may_move(status: &str, target: &str, internal_review: bool) -> bool {
    application_transition(status, target, internal_review).is_ok()
}

pub struct Transitions([Flag; 7]);

impl Serialize for Transitions {
    fn serialize<S: Serializer>(&self, to: S) -> Result<S::Ok, S::Error> {
        to.collect_map(TARGETS.iter().zip(&self.0))
    }
}

#[derive(Serialize)]
pub struct ApplicationCan {
    edit: Flag,
    clock: Flag,
    decide: Flag,
    transition: Transitions,
}

pub fn application(status: &str, internal_review: bool, caller: &Caller) -> ApplicationCan {
    let edit = if matches!(status, "decided" | "withdrawn") { no("application_closed") } else { Ok(()) };
    let clock = match status {
        "decided" | "withdrawn" => never("clock_not_running"),
        "planned" | "preparing" | "internal_review" => no("clock_not_running"),
        _ => Ok(()),
    };
    let decide = match status {
        "decided" => never("already_decided"),
        "withdrawn" => never("application_not_decidable"),
        "submitted" | "validated" | "under_review" | "info_requested" => Ok(()),
        _ => no("application_not_decidable"),
    };
    ApplicationCan {
        edit: flag(&[caller.edits(), edit]),
        clock: flag(&[caller.edits(), clock]),
        decide: flag(&[caller.manages(), decide]),
        transition: Transitions(
            TARGETS.map(|target| flag(&[caller.edits(), application_transition(status, target, internal_review)])),
        ),
    }
}

impl ApplicationCan {
    const FILING: usize = 2;

    pub fn files(&self) -> bool {
        self.transition.0[Self::FILING].allowed
    }

    /// What a query found against filing.
    pub fn not_yet(&mut self, code: &'static str) {
        self.transition.0[Self::FILING] = flag(&[no(code)]);
    }

    /// The steps the life of the application has from here, whoever asks.
    pub fn offered(&self) -> Vec<&'static str> {
        TARGETS.iter().zip(&self.transition.0).filter(|(_, step)| step.applies).map(|(target, _)| *target).collect()
    }
}

#[derive(Serialize)]
pub struct DecisionCan {
    correct: Flag,
    complete_register: Flag,
}

/// `newest`: no later revision stands in its place.
pub fn decision(newest: bool, pending: bool, caller: &Caller) -> DecisionCan {
    let current = if newest { Ok(()) } else { never("decision_superseded") };
    let complete = if newest && !pending { never("register_already_complete") } else { current };
    DecisionCan { correct: flag(&[caller.manages(), current]), complete_register: flag(&[caller.manages(), complete]) }
}

const PERMIT_TARGETS: [&str; 5] = ["suspended", "in_force", "revoked", "expired", "lapsed"];

/// A suspended permit can come back, so the action waits; any other state is final for it.
fn permit_in_force(status: &str) -> Check {
    match status {
        "in_force" => Ok(()),
        "suspended" => no("permit_not_in_force"),
        _ => never("permit_not_in_force"),
    }
}

fn permit_interruption(permit: &Permit, resumed: bool) -> Check {
    permit_in_force(permit.status)?;
    if !permit.started {
        return never("work_not_started");
    }
    match (resumed, permit.paused) {
        (true, false) => never("work_not_interrupted"),
        (false, true) => never("work_already_interrupted"),
        _ => Ok(()),
    }
}

fn permit_transition(status: &str, target: &str) -> Check {
    if target == "in_force" && status == "lapsed" {
        return no("lapsed_needs_extension_decision");
    }
    let has = matches!(
        (status, target),
        ("in_force", "suspended" | "lapsed" | "revoked" | "expired") | ("suspended", "in_force" | "revoked")
    );
    if has { Ok(()) } else { never("invalid_transition") }
}

/// What the rules read of a permit.
pub struct Permit<'a> {
    pub status: &'a str,
    pub started: bool,
    pub paused: bool,
}

pub struct Moves([Flag; 5]);

impl Serialize for Moves {
    fn serialize<S: Serializer>(&self, to: S) -> Result<S::Ok, S::Error> {
        to.collect_map(PERMIT_TARGETS.iter().zip(&self.0))
    }
}

#[derive(Serialize)]
pub struct PermitCan {
    start: Flag,
    interrupt: Flag,
    resume: Flag,
    transition: Moves,
    add_condition: Flag,
    propose_conditions: Flag,
}

/// `unread` is why the document of the decision cannot be read, if it cannot. Nothing comes back
/// for the one answer that depends on the AI settings of the caller.
pub fn permit(permit: &Permit, unread: Option<&'static str>, caller: &Caller) -> Option<PermitCan> {
    let started = if permit.started { never("start_already_notified") } else { permit_in_force(permit.status) };
    let propose = match (caller.edits(), unread) {
        (Err(refused), _) => flag(&[Err(refused)]),
        (Ok(()), Some(code)) => flag(&[no(code)]),
        (Ok(()), None) => return None,
    };
    Some(PermitCan {
        start: flag(&[caller.edits(), started]),
        interrupt: flag(&[caller.edits(), permit_interruption(permit, false)]),
        resume: flag(&[caller.edits(), permit_interruption(permit, true)]),
        transition: Moves(
            PERMIT_TARGETS.map(|target| flag(&[caller.manages(), permit_transition(permit.status, target)])),
        ),
        add_condition: flag(&[caller.manages()]),
        propose_conditions: propose,
    })
}

#[derive(Serialize)]
pub struct Structural {
    #[serde(flatten)]
    flag: Flag,
    change_request_required: bool,
}

#[derive(Serialize)]
pub struct RoadmapCan {
    edit: Flag,
    add_requirement: Structural,
    accept_proposals: Structural,
    escalate: Flag,
    publish_frame_document: Flag,
}

/// `frame` is the status of the governance document that hosts permits, whether it has a container
/// and whether it is read only.
pub fn roadmap(frame: Option<(&str, bool, bool)>, caller: &Caller) -> RoadmapCan {
    let binding = frame.is_some_and(|(status, ..)| status == "binding");
    let manage = || flag(&[caller.manages()]);
    let structural = || Structural { flag: manage(), change_request_required: binding };
    let takes_a_revision = match frame {
        None => no("frame_document_not_found"),
        Some((_, false, _)) => no("frame_document_without_container"),
        Some((_, _, true)) => no("frame_document_read_only"),
        Some(_) => Ok(()),
    };
    RoadmapCan {
        edit: manage(),
        add_requirement: structural(),
        accept_proposals: structural(),
        escalate: manage(),
        publish_frame_document: flag(&[caller.manages(), takes_a_revision]),
    }
}

#[derive(Serialize)]
pub struct RequirementCan {
    edit: Flag,
    manage_fields: Flag,
    delete: Structural,
    set_dependencies: Structural,
    create_application: Flag,
    push_milestone: Flag,
}

/// `filed` tells of an application that is neither planned nor withdrawn.
pub fn requirement(responsible: Option<&str>, filed: bool, binding: bool, caller: &Caller) -> RequirementCan {
    let edits = || flag(&[caller.edits()]);
    let own = caller.manage || responsible == Some(caller.id.as_str());
    let own = if own { Ok(()) } else { no("not_requirement_owner") };
    let free = if filed { no("requirement_has_applications") } else { Ok(()) };
    let structural = |check| Structural { flag: flag(&[caller.manages(), check]), change_request_required: binding };
    RequirementCan {
        edit: flag(&[caller.edits(), own]),
        manage_fields: flag(&[caller.manages()]),
        delete: structural(free),
        set_dependencies: structural(Ok(())),
        create_application: edits(),
        push_milestone: edits(),
    }
}

/// What the rules read of a condition.
pub struct Condition<'a> {
    pub status: &'a str,
    pub trigger: &'a str,
    pub owner: Option<&'a str>,
    pub confirmed: bool,
    pub by_authority: bool,
    pub linked: bool,
    pub evidence: i64,
    /// Everyone who cannot be the second pair of eyes, next to the owner.
    pub involved: Vec<&'a str>,
}

fn condition_moves(from: &str, to: &str) -> bool {
    match to {
        "evidence_submitted" | "not_triggered" => from == "open",
        "in_compliance" => matches!(from, "open" | "breach"),
        "breach" => matches!(from, "open" | "in_compliance"),
        "waived" => matches!(from, "open" | "evidence_submitted"),
        _ => false,
    }
}

impl Condition<'_> {
    fn owned(&self, caller: &Caller) -> Check {
        let theirs = self.owner.is_none_or(|owner| owner == caller.id);
        if caller.manage || theirs { Ok(()) } else { no("not_condition_owner") }
    }

    fn open_for_edit(&self) -> Check {
        if matches!(self.status, "superseded" | "waived") { never("condition_closed") } else { Ok(()) }
    }

    /// The owner and what a gate reads are settled while the condition is open.
    fn not_frozen(&self) -> Check {
        self.open_for_edit()?;
        if self.status == "open" { Ok(()) } else { no("condition_field_frozen") }
    }

    fn add_evidence(&self) -> Check {
        if matches!(self.status, "superseded" | "waived" | "discharged") { never("condition_closed") } else { Ok(()) }
    }

    fn settled(&self) -> bool {
        matches!(self.status, "discharged" | "not_triggered" | "waived" | "superseded")
    }

    fn remove_evidence(&self) -> Check {
        if self.settled() { never("condition_closed") } else { Ok(()) }
    }

    fn submit_evidence(&self) -> Check {
        if !self.confirmed {
            return no("condition_not_confirmed");
        }
        if !condition_moves(self.status, "evidence_submitted") {
            return never("invalid_transition");
        }
        if self.evidence == 0 { no("evidence_required") } else { Ok(()) }
    }

    fn ongoing(&self, target: &str) -> Check {
        if self.trigger != "ongoing" {
            return never("condition_not_ongoing");
        }
        if condition_moves(self.status, target) { Ok(()) } else { never("invalid_transition") }
    }

    /// A manual discharge, where a document can still be attached and so is no reason to refuse.
    fn discharge(&self, mode: &str, caller: &Caller) -> Check {
        if !self.confirmed {
            return no("condition_not_confirmed");
        }
        // A settled condition has no discharge left; one still on its way can get there.
        let no_path = |code| if self.settled() { never(code) } else { no(code) };
        if mode == "self_certified" {
            if self.by_authority {
                return never("authority_discharge_required");
            }
            if self.owner.is_none() {
                return no("condition_needs_owner");
            }
            if self.status != "evidence_submitted" {
                return no_path("evidence_not_submitted");
            }
        } else if !condition_moves(self.status, mode) {
            return no_path("invalid_transition");
        }
        if self.owner == Some(caller.id.as_str()) {
            return no("verifier_is_owner");
        }
        if self.involved.contains(&caller.id.as_str()) { no("verifier_is_involved") } else { Ok(()) }
    }
}

#[derive(Serialize)]
struct Discharge {
    self_certified: Flag,
    not_triggered: Flag,
    waived_by_authority: Flag,
}

#[derive(Serialize)]
pub struct ConditionCan {
    edit: Flag,
    manage_fields: Flag,
    assign: Flag,
    add_evidence: Flag,
    remove_evidence: Flag,
    submit_evidence: Flag,
    breach: Flag,
    in_compliance: Flag,
    confirm: Flag,
    link_requirement: Flag,
    discharge: Discharge,
}

pub fn condition(row: &Condition<'_>, caller: &Caller) -> ConditionCan {
    let (edit, manage, owned) = (caller.edits(), caller.manages(), row.owned(caller));
    let discharge = |mode| flag(&[caller.verifies(), row.discharge(mode, caller)]);
    ConditionCan {
        edit: flag(&[edit, owned, row.open_for_edit()]),
        manage_fields: flag(&[manage, row.not_frozen()]),
        assign: flag(&[manage, row.not_frozen()]),
        add_evidence: flag(&[edit, owned, row.add_evidence()]),
        remove_evidence: flag(&[edit, owned, row.remove_evidence()]),
        submit_evidence: flag(&[edit, owned, row.submit_evidence()]),
        breach: flag(&[edit, row.ongoing("breach")]),
        in_compliance: flag(&[edit, owned, row.ongoing("in_compliance")]),
        confirm: flag(&[edit, if row.confirmed { never("condition_already_confirmed") } else { Ok(()) }]),
        link_requirement: flag(&[edit, if row.linked { never("condition_already_linked") } else { Ok(()) }]),
        discharge: Discharge {
            self_certified: discharge("self_certified"),
            not_triggered: discharge("not_triggered"),
            waived_by_authority: discharge("waived"),
        },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_fact_about_the_record_wins() {
        assert_eq!(flag(&[Ok(()), Ok(())]), Flag { allowed: true, applies: true, reason: None });
        assert_eq!(flag(&[no("a"), no("b")]), Flag { allowed: false, applies: true, reason: Some("a") });
        assert_eq!(flag(&[no("a"), never("b")]), Flag { allowed: false, applies: false, reason: Some("b") });
    }

    #[test]
    fn the_internal_review_is_a_way_only_where_it_is_asked_for() {
        assert!(application_transition("preparing", "submitted", false).is_ok());
        assert!(application_transition("preparing", "submitted", true).is_err());
        assert!(application_transition("preparing", "internal_review", false).is_err());
        assert!(application_transition("internal_review", "submitted", true).is_ok());
        assert!(application_transition("withdrawn", "preparing", true).is_err());
    }

    #[test]
    fn the_second_pair_of_eyes() {
        let caller = Caller { id: "me".into(), edit: true, manage: true, verify: true };
        let row = |owner, involved| Condition {
            status: "evidence_submitted",
            trigger: "before_start",
            owner: Some(owner),
            confirmed: true,
            by_authority: false,
            linked: false,
            evidence: 1,
            involved,
        };
        assert!(row("other", vec![]).discharge("self_certified", &caller).is_ok());
        assert_eq!(row("me", vec![]).discharge("waived", &caller).unwrap_err().code, "verifier_is_owner");
        assert_eq!(row("other", vec!["me"]).discharge("waived", &caller).unwrap_err().code, "verifier_is_involved");
        assert_eq!(row("other", vec![]).discharge("not_triggered", &caller).unwrap_err().code, "invalid_transition");
    }
}
