//! Where an issue is: what a place on a sheet or in a model points at today, and the place of one record.

mod anchor;
mod records;
mod resolve;
mod rules;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Written,
};

use crate::{anchor::Anchor, resolve::resolve};

const RECORD: &str = "/api/v1/issue-anchors/records/{kind}/{record_id}";

#[must_use]
pub fn module() -> Module {
    let reason = "the handler checks the project of the record";
    let read = Access::NoProject { permission: Some("issue_anchors.read"), reason };
    let write = Access::NoProject { permission: Some("issue_anchors.write"), reason };
    let in_body = Access::ProjectInBody { permission: Some("issue_anchors.read"), rule: Rule::Shared };
    Module::new("issue_anchors")
        .get("get_record", RECORD, read, State::On, records::get)
        .write_body("validate", Method::POST, "/api/v1/issue-anchors/validate", in_body, State::On, validate)
        // Both tell the other modules. They wait for the proof of the way events take.
        .write_body("set_record", Method::PUT, RECORD, write, State::Off, records::set)
        .write("clear_record", Method::DELETE, RECORD, write, State::Off, records::clear)
}

struct Question {
    project: String,
    anchor: Anchor,
}

impl Input for Question {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", oe_core::body::id)?.required()?,
            anchor: fields.get("anchor", Anchor::of)?.required()?,
        })
    }
}

/// A question that is sent as a write. Nothing is changed.
async fn validate(_: Ctx, _: Principal, asked: Question, mut change: Change) -> Result<Written, Stop> {
    let reply = Reply::json(&resolve(change.db(), &asked.project, &asked.anchor).await?)?;
    Ok(change.done(reply, History::Silent("nothing is saved"), Events::Silent("so nobody has to hear of it")))
}
