//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, Rule, State, Stop, ask,
    stored::{Fraction, Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct SavedAnswerOut {
    pub id: Id,
    pub project_id: Id,
    pub question: String,
    pub answer: String,
    pub claims: Stored<Vec<Record>>,
    pub citations: Stored<Vec<Record>>,
    pub confidence: Fraction,
    pub locale: String,
    pub target_kind: String,
    pub target_id: Option<String>,
    pub validation: Stored<Record>,
    pub created_at: String,
}

/// The columns of [`SavedAnswerOut`], from `oe_doc_assistant_answer t`.
macro_rules! saved_answer_out {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.question, ",
            "t.answer, ",
            "t.claims::text AS claims, ",
            "t.citations::text AS citations, ",
            "t.confidence, ",
            "t.locale, ",
            "t.target_kind, ",
            "t.target_id, ",
            "t.validation::text AS validation, ",
            oe_core::moment!("t.created_at"),
            " AS created_at ",
        )
    };
}
pub(crate) use saved_answer_out;

#[derive(Debug, Serialize)]
pub struct SavedAnswerListResponse {
    pub items: Vec<SavedAnswerOut>,
    pub total: i64,
    pub offset: i64,
    pub limit: i64,
}

/// The query of [`super::list_saved`].
#[derive(Debug)]
pub struct ListSaved {
    pub offset: i64,
    pub limit: i64,
}

impl ListSaved {
    pub fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 200)?.unwrap_or(50),
        })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "list_saved",
            "/api/v1/doc-assistant/saved",
            Access::Project { permission: None, rule: Rule::Shared },
            State::On,
            super::list_saved,
        )
        .reading(|ctx| ListSaved::read(ctx).map(drop))
}
