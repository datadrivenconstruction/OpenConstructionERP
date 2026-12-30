//! Written by rust/port.py.

use oe_core::{
    Access, Ctx, Module, State, Stop, ask,
    stored::{Id, Record, Stored},
};
use serde::Serialize;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct SkillOut {
    pub id: Id,
    pub project_id: Id,
    pub key: String,
    pub kind: String,
    pub title: String,
    pub rule: Stored<Record>,
    pub instructions: String,
    pub examples: Stored<Vec<Record>>,
    pub tags: Stored<Vec<String>>,
    pub priority: i32,
    pub is_active: bool,
    pub version: i32,
    pub source: String,
    pub updated_by: Option<Id>,
    pub created_at: Option<String>,
    pub updated_at: Option<String>,
}

/// The columns of [`SkillOut`], from `oe_project_skills_skill t`.
macro_rules! skill_out {
    () => {
        concat!(
            "t.id, ",
            "t.project_id, ",
            "t.key, ",
            "t.kind, ",
            "t.title, ",
            "t.rule::text AS rule, ",
            "t.instructions, ",
            "t.examples::text AS examples, ",
            "t.tags::text AS tags, ",
            "t.priority, ",
            "t.is_active, ",
            "t.version, ",
            "t.source, ",
            "t.updated_by, ",
            oe_core::moment!("t.created_at"),
            " AS created_at, ",
            oe_core::moment!("t.updated_at"),
            " AS updated_at ",
        )
    };
}
pub(crate) use skill_out;

#[derive(Debug, Serialize, sqlx::FromRow)]
pub struct SkillVersionOut {
    pub id: Id,
    pub skill_id: Id,
    pub version: i32,
    pub snapshot: Stored<Record>,
    pub changed_by: Option<Id>,
    pub change_note: String,
    pub created_at: Option<String>,
}

/// The columns of [`SkillVersionOut`], from `oe_project_skills_version t`.
macro_rules! skill_version_out {
    () => {
        concat!(
            "t.id, ",
            "t.skill_id, ",
            "t.version, ",
            "t.snapshot::text AS snapshot, ",
            "t.changed_by, ",
            "t.change_note, ",
            oe_core::moment!("t.created_at"),
            " AS created_at ",
        )
    };
}
pub(crate) use skill_version_out;

#[derive(Debug, Serialize)]
pub struct SkillVersionListResponse {
    pub items: Vec<SkillVersionOut>,
    pub total: i64,
    pub offset: i64,
    pub limit: i64,
}

/// The query of [`super::skill_versions`].
#[derive(Debug)]
pub struct SkillVersions {
    pub offset: i64,
    pub limit: i64,
}

impl SkillVersions {
    pub fn read(ctx: &Ctx) -> Result<Self, Stop> {
        Ok(Self {
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 500)?.unwrap_or(500),
        })
    }
}

/// Every route of this file, answered by the function of the same name in the parent.
pub fn declare(module: Module) -> Module {
    module
        .get(
            "get_skill",
            "/api/v1/project-skills/{skill_id}",
            Access::NoProject {
                permission: Some("project_skills.read"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            super::get_skill,
        )
        .get(
            "skill_versions",
            "/api/v1/project-skills/{skill_id}/versions",
            Access::NoProject {
                permission: Some("project_skills.read"),
                reason: "the handler checks the project of the record",
            },
            State::On,
            super::skill_versions,
        )
}
