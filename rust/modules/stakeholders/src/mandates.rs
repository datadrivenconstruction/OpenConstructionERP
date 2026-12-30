//! Who holds which role, who decides what, and who would approve his own proposal: `mandates.py`.

use std::collections::{BTreeMap, BTreeSet, HashMap};

use oe_core::text::py_strip;
use serde::Serialize;
use time::Date;

use crate::framework::Framework;

fn within(from: Option<Date>, to: Option<Date>, day: Date) -> bool {
    from.is_none_or(|from| from <= day) && to.is_none_or(|to| to >= day)
}

#[derive(Default)]
pub(crate) struct Row {
    pub decision_type: String,
    pub scope: String,
    pub holder_kind: String,
    pub holder_code: String,
    pub letter: String,
}

#[derive(Default)]
pub(crate) struct Holder {
    pub role_code: String,
    pub user_id: Option<String>,
    pub contact_id: Option<String>,
    pub roster_member_id: Option<String>,
    pub from: Option<Date>,
    pub to: Option<Date>,
    pub rationale: String,
}

impl Holder {
    pub fn holds(&self, day: Date) -> bool {
        within(self.from, self.to, day)
    }
}

#[derive(Default)]
pub(crate) struct Member {
    pub role_code: Option<String>,
    pub user_id: Option<String>,
    pub contact_id: Option<String>,
    pub voting: bool,
    pub from: Option<Date>,
    pub to: Option<Date>,
}

impl Member {
    pub fn sits(&self, day: Date) -> bool {
        within(self.from, self.to, day)
    }

    fn role(&self) -> Option<&str> {
        self.role_code.as_deref().filter(|role| !role.is_empty())
    }
}

#[derive(Default)]
pub(crate) struct Body {
    pub code: String,
    pub quorum_kind: String,
    pub quorum_min: Option<i32>,
    pub members: Vec<Member>,
}

#[derive(Debug, Clone, PartialEq)]
pub(crate) struct Party {
    pub user_id: Option<String>,
    pub contact_id: Option<String>,
    pub roster_member_id: Option<String>,
    pub role: Option<String>,
    pub voting: bool,
}

impl Party {
    pub fn user(&self) -> Option<&str> {
        self.user_id.as_deref().filter(|user| !user.is_empty())
    }
}

fn of_role(role: &str, voting: bool, holders: &[Holder], day: Date) -> Vec<Party> {
    let held = holders.iter().filter(|holder| holder.role_code == role && holder.holds(day));
    held.map(|holder| Party {
        user_id: holder.user_id.clone(),
        contact_id: holder.contact_id.clone(),
        roster_member_id: holder.roster_member_id.clone(),
        role: Some(role.to_owned()),
        voting,
    })
    .collect()
}

fn held(role: &str, holders: &[Holder], day: Date) -> bool {
    holders.iter().any(|holder| holder.role_code == role && holder.holds(day))
}

impl Body {
    pub fn needed(&self, day: Date) -> i64 {
        let seats = self.members.iter().filter(|m| m.voting && m.sits(day)).count();
        let seats = i64::try_from(seats).unwrap_or(i64::MAX);
        match self.quorum_kind.as_str() {
            "min_members" => self.quorum_min.filter(|least| *least != 0).unwrap_or(1).into(),
            "unanimous" => seats.max(1),
            _ => seats / 2 + 1,
        }
    }

    pub fn present(&self, holders: &[Holder], day: Date) -> i64 {
        let there = |m: &&Member| m.voting && m.sits(day) && m.role().is_none_or(|role| held(role, holders, day));
        i64::try_from(self.members.iter().filter(there).count()).unwrap_or(i64::MAX)
    }

    fn parties(&self, holders: &[Holder], day: Date) -> Vec<Party> {
        let mut out = Vec::new();
        for member in self.members.iter().filter(|m| m.sits(day)) {
            match member.role() {
                Some(role) => out.extend(of_role(role, member.voting, holders, day)),
                None => out.push(Party {
                    user_id: member.user_id.clone(),
                    contact_id: member.contact_id.clone(),
                    roster_member_id: None,
                    role: None,
                    voting: member.voting,
                }),
            }
        }
        out
    }
}

/// The required decisions nobody takes for the whole project.
pub(crate) fn missing<'a>(framework: &'a Framework, rows: &[Row]) -> Vec<&'a str> {
    let decided = |code: &str| rows.iter().any(|r| r.letter == "D" && r.scope.is_empty() && r.decision_type == code);
    framework.decision_types.iter().filter(|d| d.required && !decided(&d.code)).map(|d| d.code.as_str()).collect()
}

pub(crate) fn vacant<'a>(framework: &'a Framework, holders: &[Holder], day: Date, required: bool) -> Vec<&'a str> {
    let open = |role: &str| !held(role, holders, day);
    framework.roles.iter().filter(|r| (r.required || !required) && open(&r.code)).map(|r| r.code.as_str()).collect()
}

#[derive(Default)]
pub(crate) struct Resolution {
    pub holder_kind: Option<String>,
    pub holder_code: Option<String>,
    pub parties: Vec<Party>,
    pub flags: Vec<&'static str>,
    pub needed: Option<i64>,
    pub present: Option<i64>,
}

impl Resolution {
    pub fn voting(&self) -> BTreeSet<&str> {
        self.parties.iter().filter(|p| p.voting).filter_map(Party::user).collect()
    }
}

pub(crate) fn who_decides(
    rows: &[Row],
    decision: &str,
    scope: &str,
    holders: &[Holder],
    bodies: &[Body],
    day: Date,
) -> Resolution {
    let decider =
        |scope: &str| rows.iter().find(|r| r.letter == "D" && r.scope == scope && r.decision_type == decision);
    let mut out = Resolution::default();
    let Some(row) = decider(scope).or_else(|| decider("")) else {
        out.flags.push("mandate_missing");
        return out;
    };
    out.holder_kind = Some(row.holder_kind.clone());
    out.holder_code = Some(row.holder_code.clone());
    if row.holder_kind == "role" {
        out.parties = of_role(&row.holder_code, true, holders, day);
        if out.parties.is_empty() {
            out.flags.push("role_vacant");
        }
        return out;
    }
    let Some(body) = bodies.iter().find(|body| body.code == row.holder_code) else {
        out.flags.push("unknown_body");
        return out;
    };
    let (needed, present) = (body.needed(day), body.present(holders, day));
    out.parties = body.parties(holders, day);
    (out.needed, out.present) = (Some(needed), Some(present));
    if present < needed {
        out.flags.push("body_inquorate");
    }
    out
}

#[derive(Debug, PartialEq, Serialize)]
pub(crate) struct Conflict {
    pub decision_type: String,
    pub scope: String,
    pub user_id: String,
    pub letters: [&'static str; 2],
    pub roles: Vec<String>,
    pub severity: &'static str,
    pub acknowledged: bool,
}

/// A person who proposes and decides, or decides and signs too.
pub(crate) fn conflicts(
    framework: &Framework,
    rows: &[Row],
    holders: &[Holder],
    bodies: &[Body],
    day: Date,
) -> Vec<Conflict> {
    let bodies: HashMap<&str, &Body> = bodies.iter().map(|body| (body.code.as_str(), body)).collect();
    let mut letters: BTreeMap<(&str, &str, String), BTreeMap<&str, BTreeSet<String>>> = BTreeMap::new();
    for row in rows {
        let parties = if row.holder_kind == "role" {
            of_role(&row.holder_code, true, holders, day)
        } else {
            bodies.get(row.holder_code.as_str()).map(|body| body.parties(holders, day)).unwrap_or_default()
        };
        for party in parties.into_iter().filter(|party| party.voting) {
            let Some(user) = party.user().map(str::to_owned) else { continue };
            let by_letter = letters.entry((&row.decision_type, &row.scope, user)).or_default();
            by_letter.entry(&row.letter).or_default().insert(party.role.unwrap_or_else(|| row.holder_code.clone()));
        }
    }
    let mut out = Vec::new();
    for ((decision, scope, user), by_letter) in letters {
        let strict = framework.decision(decision).is_some_and(|decision| decision.forbid_self_approval);
        for pair in [["P", "D"], ["D", "A"]] {
            let (Some(first), Some(second)) = (by_letter.get(pair[0]), by_letter.get(pair[1])) else { continue };
            let roles: Vec<String> = first.union(second).cloned().collect();
            let known = holders.iter().any(|holder| {
                holder.user_id.as_deref() == Some(user.as_str())
                    && roles.contains(&holder.role_code)
                    && !py_strip(&holder.rationale).is_empty()
            });
            out.push(Conflict {
                decision_type: decision.to_owned(),
                scope: scope.to_owned(),
                user_id: user.clone(),
                letters: pair,
                roles,
                severity: if strict { "error" } else { "warning" },
                acknowledged: known && !strict,
            });
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    const TODAY: &str = "2026-06-15";

    fn on(day: &str) -> Date {
        oe_core::text::day(day).unwrap()
    }

    fn framework() -> Framework {
        serde_json::from_value(json!({
            "id": "f", "feedback_due_days": 30, "feedback_from_level": "consult",
            "stakeholder_categories": [], "analysis_methods": [], "engagement_levels": [], "participation_levels": [],
            "roles": [
                {"code": "client", "name_key": "", "holder_kind": "person", "multi": false, "required": true},
                {"code": "lead", "name_key": "", "holder_kind": "person", "multi": false, "required": false},
            ],
            "decision_types": [
                {"code": "award", "commitment_type": null, "approval_target_kind": null, "required": true,
                 "forbid_self_approval": true},
                {"code": "design", "commitment_type": null, "approval_target_kind": null, "required": true,
                 "forbid_self_approval": false},
            ],
        }))
        .unwrap()
    }

    fn holder(role: &str, user: &str, to: Option<Date>) -> Holder {
        Holder { role_code: role.into(), user_id: Some(user.into()), to, ..Holder::default() }
    }

    fn row(decision: &str, scope: &str, kind: &str, code: &str, letter: &str) -> Row {
        Row {
            decision_type: decision.into(),
            scope: scope.into(),
            holder_kind: kind.into(),
            holder_code: code.into(),
            letter: letter.into(),
        }
    }

    #[test]
    fn a_seat_counts_while_its_role_is_held() {
        let seat = |role: Option<&str>, voting| Member { role_code: role.map(Into::into), voting, ..Member::default() };
        let mut body = Body {
            members: vec![seat(Some("client"), true), seat(None, true), seat(Some("lead"), true), seat(None, false)],
            ..Body::default()
        };
        let holders = [holder("client", "u1", None), holder("lead", "u2", Some(on("2026-06-14")))];
        assert_eq!((body.needed(on(TODAY)), body.present(&holders, on(TODAY))), (2, 2));
        body.quorum_kind = "unanimous".into();
        assert_eq!(body.needed(on(TODAY)), 3);
        body.quorum_kind = "min_members".into();
        assert_eq!(body.needed(on(TODAY)), 1);
        body.quorum_min = Some(4);
        assert_eq!(body.needed(on(TODAY)), 4);
    }

    #[test]
    fn a_scope_falls_back_to_the_whole_project() {
        let rows = [row("award", "", "role", "client", "D"), row("award", "lot 1", "body", "board", "D")];
        let holders = [holder("client", "u1", None)];
        let ask = |scope| who_decides(&rows, "award", scope, &holders, &[], on(TODAY));
        assert_eq!(ask("lot 2").voting().into_iter().collect::<Vec<_>>(), ["u1"]);
        assert_eq!(ask("lot 1").flags, ["unknown_body"]);
        assert_eq!(who_decides(&rows, "design", "", &holders, &[], on(TODAY)).flags, ["mandate_missing"]);
        assert_eq!(missing(&framework(), &rows), ["design"]);
        assert_eq!(vacant(&framework(), &holders, on(TODAY), false), ["lead"]);
        assert!(vacant(&framework(), &holders, on(TODAY), true).is_empty());
    }

    #[test]
    fn nobody_approves_his_own_proposal() {
        let rows = [
            row("design", "", "role", "lead", "P"),
            row("design", "", "role", "client", "D"),
            row("award", "", "role", "client", "D"),
            row("award", "", "role", "lead", "A"),
        ];
        let mut holders = [holder("client", "u1", None), holder("lead", "u1", None)];
        holders[1].rationale = " agreed ".into();
        let found = conflicts(&framework(), &rows, &holders, &[], on(TODAY));
        let short: Vec<_> = found.iter().map(|c| (c.decision_type.as_str(), c.severity, c.acknowledged)).collect();
        assert_eq!(short, [("award", "error", false), ("design", "warning", true)]);
        assert_eq!(found[1].roles, ["client", "lead"]);
    }
}
