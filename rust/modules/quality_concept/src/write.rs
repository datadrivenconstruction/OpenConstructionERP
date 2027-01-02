//! The writes of the registers. A refusal, a project whose phase model has a say and anything a
//! check of another module would decide go to Python, which gets the request unchanged.

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Event, Events, History, Module, Outcome, Principal, Reply, Rule, State, Stop,
    Written,
    body::{self, Field, Fields, Input},
    catalogues::{self, Pin},
    json, new_id,
    num::Num,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{PgConnection, Postgres, QueryBuilder};
use time::Date;

use crate::{
    Finding, Found, KIND, NAMED, Paged, ReportOut, StageOut, StandardOut, contact_names, manages, read_reports,
    read_stages, read_standards,
};

mod certification;
mod preservation;

/// What a body answers that Python may refuse.
const UNSURE: Stop = Stop::Forward("a body that Python may refuse");

pub(crate) fn routes(m: Module) -> Module {
    // `_manage` asks for the project first, then for the permission or the area of the phase model.
    let manage = Access::Project { permission: None, rule: Rule::Shared };
    let edit = Access::Project { permission: Some("quality_concept.edit"), rule: Rule::Shared };
    let m = m.write_body(
        "create_standard",
        Method::POST,
        "/api/v1/quality-concept/projects/{project_id}/standards",
        manage,
        State::On,
        create_standard,
    );
    let m = m.write(
        "delete_proof",
        Method::DELETE,
        "/api/v1/quality-concept/projects/{project_id}/proofs/{row_id}",
        manage,
        State::On,
        delete_proof,
    );
    let m = m.write(
        "apply_stages",
        Method::POST,
        "/api/v1/quality-concept/projects/{project_id}/stages/apply-catalogue",
        manage,
        State::On,
        apply_stages,
    );
    let m = m.write_body(
        "add_requirement",
        Method::POST,
        "/api/v1/quality-concept/projects/{project_id}/requirements",
        manage,
        State::On,
        add_requirement,
    );
    let m = m.write_body(
        "patch_standard",
        Method::PATCH,
        "/api/v1/quality-concept/projects/{project_id}/standards/{row_id}",
        manage,
        State::On,
        patch_standard,
    );
    let m = m.write(
        "delete_standard",
        Method::DELETE,
        "/api/v1/quality-concept/projects/{project_id}/standards/{row_id}",
        manage,
        State::On,
        delete_standard,
    );
    let m = m.write_body(
        "add_stage",
        Method::POST,
        "/api/v1/quality-concept/projects/{project_id}/stages",
        manage,
        State::On,
        create_stage,
    );
    let m = m.write_body(
        "patch_stage",
        Method::PATCH,
        "/api/v1/quality-concept/projects/{project_id}/stages/{row_id}",
        manage,
        State::On,
        patch_stage,
    );
    let m = m.write(
        "delete_stage",
        Method::DELETE,
        "/api/v1/quality-concept/projects/{project_id}/stages/{row_id}",
        manage,
        State::On,
        delete_stage,
    );
    let m = m.write(
        "delete_unit",
        Method::DELETE,
        "/api/v1/quality-concept/projects/{project_id}/acceptance-units/{row_id}",
        manage,
        State::On,
        delete_unit,
    );
    let m = m.write_body(
        "create_expert_report",
        Method::POST,
        "/api/v1/quality-concept/projects/{project_id}/expert-reports",
        edit,
        State::On,
        create_report,
    );
    let m = m.write_body(
        "patch_expert_report",
        Method::PATCH,
        "/api/v1/quality-concept/projects/{project_id}/expert-reports/{row_id}",
        edit,
        State::On,
        patch_report,
    );
    let m = m.write(
        "delete_expert_report",
        Method::DELETE,
        "/api/v1/quality-concept/projects/{project_id}/expert-reports/{row_id}",
        edit,
        State::On,
        delete_report,
    );
    let m = m.write(
        "remove_link",
        Method::DELETE,
        "/api/v1/quality-concept/projects/{project_id}/evidence-links/{row_id}",
        edit,
        State::On,
        delete_link,
    );
    let m = preservation::routes(m, edit);
    certification::routes(m, manage, edit)
}

// ── gates ──────────────────────────────────────────────────────────────────

fn managed(ctx: &Ctx, user: &Principal) -> Result<(), Stop> {
    if ctx.holds(user, "quality_concept.manage")? { Ok(()) } else { Err(Stop::Forward("Python asks the areas")) }
}

async fn modelled(db: &mut PgConnection, project: &str) -> Result<bool, Stop> {
    Ok(sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_governance_model WHERE project_id = $1)")
        .bind(project)
        .fetch_one(db)
        .await?)
}

/// `_manage` and `_plan_concept` of a project without a phase model: the concept is drafted or revised.
async fn plan(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(), Stop> {
    managed(ctx, user)?;
    let project = ctx.project()?;
    if modelled(change.db(), project).await? {
        return Err(Stop::Forward("the phase model may move the concept first"));
    }
    let state: Option<String> = sqlx::query_scalar("SELECT state FROM oe_qconcept_concept WHERE project_id = $1")
        .bind(project)
        .fetch_optional(change.db())
        .await?;
    match state.as_deref() {
        Some("draft" | "revising") => Ok(()),
        _ => Err(Stop::Forward("Python refuses a plan that is not open")),
    }
}

/// The row of this project, locked. One that is not there is refused by Python.
async fn held(db: &mut PgConnection, table: &'static str, project: &str, id: &str) -> Result<(), Stop> {
    let mut sql = QueryBuilder::<Postgres>::new("SELECT id FROM ");
    sql.push(table).push(" WHERE id = ").push_bind(id).push(" AND project_id = ").push_bind(project);
    let row: Option<String> = sql.push(" FOR UPDATE").build_query_scalar().fetch_optional(db).await?;
    row.map(drop).ok_or(Stop::Forward("Python translates this refusal"))
}

/// `contact_visible`: an administrator sees every contact, anyone else the own ones.
async fn contact(db: &mut PgConnection, user: &Principal, id: Option<&str>) -> Result<(), Stop> {
    let Some(id) = id else { return Ok(()) };
    let seen: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_contacts_contact WHERE id = $1 AND ($2 OR tenant_id = $3 OR created_by = $3))",
    )
    .bind(id)
    .bind(user.is_admin())
    .bind(&user.id)
    .fetch_one(db)
    .await?;
    if seen { Ok(()) } else { Err(Stop::Forward("a contact Python does not find")) }
}

/// The owner of the project may always be named on it. Anyone else is for Python to look up.
async fn people(db: &mut PgConnection, project: &str, ids: &[&str]) -> Result<(), Stop> {
    let owner: Option<String> = sqlx::query_scalar("SELECT owner_id FROM oe_projects_project WHERE id = $1")
        .bind(project)
        .fetch_optional(db)
        .await?;
    if ids.iter().all(|id| owner.as_deref() == Some(*id)) {
        Ok(())
    } else {
        Err(Stop::Forward("a person whom Python looks up"))
    }
}

/// `_now().date()`, as the columns hold a day.
async fn today(db: &mut PgConnection) -> Result<String, Stop> {
    Ok(sqlx::query_scalar("SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD')").fetch_one(db).await?)
}

async fn drop_links(db: &mut PgConnection, kind: &str, owner: &str) -> Result<(), Stop> {
    sqlx::query("DELETE FROM oe_qconcept_evidence_link WHERE owner_kind = $1 AND owner_id = $2")
        .bind(kind)
        .bind(owner)
        .execute(db)
        .await?;
    Ok(())
}

async fn remove(db: &mut PgConnection, table: &'static str, id: &str) -> Result<(), Stop> {
    let mut sql = QueryBuilder::<Postgres>::new("DELETE FROM ");
    sql.push(table).push(" WHERE id = ").push_bind(id);
    sql.build().execute(db).await?;
    Ok(())
}

// ── bodies and replies ─────────────────────────────────────────────────────

fn silent(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("Python writes no history here"),
        Events::Silent("Python publishes no event here"),
    )
}

/// A text that has to be one of these.
fn word(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| body::stripped(0, usize::MAX)(value).filter(|text| allowed.contains(&text.as_str()))
}

/// `^[a-z0-9][a-z0-9_]*$` with a maximum length.
fn code(most: usize) -> impl Fn(&Value) -> Option<String> {
    let letter = |c: char| c.is_ascii_lowercase() || c.is_ascii_digit();
    move |value| {
        body::stripped(1, most)(value)
            .filter(|text| text.starts_with(letter) && text.chars().all(|c| letter(c) || c == '_'))
    }
}

fn words(most: usize) -> impl Fn(&Value) -> Option<Vec<String>> {
    move |value| body::list(0, most, body::stripped(0, usize::MAX))(value)
}

/// One column of a patch: the text of the value, and the cast that makes it the column's.
struct Set {
    column: &'static str,
    value: Option<String>,
    cast: &'static str,
}

/// The columns a patch names.
#[derive(Default)]
struct Sets(Vec<Set>);

impl Sets {
    /// A column that takes no `null`.
    fn text(&mut self, column: &'static str, field: Field<String>) -> Result<(), Stop> {
        self.given(column, field, "")
    }

    fn given(&mut self, column: &'static str, field: Field<String>, cast: &'static str) -> Result<(), Stop> {
        match field.sent() {
            None => Ok(()),
            Some(Some(value)) => {
                self.0.push(Set { column, value: Some(value), cast });
                Ok(())
            }
            Some(None) => Err(UNSURE),
        }
    }

    fn nullable(&mut self, column: &'static str, field: Field<String>, cast: &'static str) {
        if let Some(value) = field.sent() {
            self.0.push(Set { column, value, cast });
        }
    }

    fn json(&mut self, column: &'static str, field: Field<Value>) -> Result<(), Stop> {
        match field.sent() {
            None => Ok(()),
            Some(Some(value)) => {
                self.0.push(Set { column, value: Some(json::dumps(&value)), cast: "::json" });
                Ok(())
            }
            Some(None) => Err(UNSURE),
        }
    }

    /// Write what differs from the row, which the handler has locked. An equal value keeps the row
    /// as it is, as the ORM does.
    async fn apply(&self, db: &mut PgConnection, table: &'static str, id: &str) -> Result<(), Stop> {
        if self.0.is_empty() {
            return Ok(());
        }
        let mut sql = QueryBuilder::<Postgres>::new("UPDATE ");
        sql.push(table).push(" SET updated_at = clock_timestamp()");
        for set in &self.0 {
            // A `json` column may be `jsonb` in the database: both branches stay text, and the
            // assignment casts as it does for a new row.
            let json = set.cast == "::json";
            sql.push(", ").push(set.column).push(if json { " = (CASE WHEN " } else { " = CASE WHEN " });
            differs(&mut sql, set);
            sql.push(" THEN ").push_bind(set.value.clone()).push("::text").push(if json { "" } else { set.cast });
            sql.push(" ELSE ").push(set.column).push(if json { "::text END)::json" } else { " END" });
        }
        sql.push(" WHERE id = ").push_bind(id).push(" AND (FALSE");
        for set in &self.0 {
            sql.push(" OR ");
            differs(&mut sql, set);
        }
        sql.push(")");
        sql.build().execute(db).await?;
        Ok(())
    }
}

fn differs(sql: &mut QueryBuilder<Postgres>, set: &Set) {
    // `json` has no equality of its own.
    let json = set.cast == "::json";
    sql.push(set.column).push(if json { "::jsonb" } else { "" });
    sql.push(" IS DISTINCT FROM ").push_bind(set.value.clone()).push("::text");
    sql.push(if json { "::jsonb" } else { set.cast });
}

/// A row and what the caller may do with it.
#[derive(Serialize)]
struct Flagged<T> {
    #[serde(flatten)]
    row: T,
    #[serde(flatten)]
    flags: Map<String, Value>,
}

/// `caps.flags`: `can` for each action, `can_reason` for the refused ones.
fn flags(checks: &[(&str, Option<&str>)]) -> Map<String, Value> {
    let can: Map<String, Value> =
        checks.iter().map(|(name, code)| ((*name).to_owned(), code.is_none().into())).collect();
    let reasons: Map<String, Value> =
        checks.iter().filter_map(|(name, code)| code.map(|c| ((*name).to_owned(), c.into()))).collect();
    let mut all = Map::new();
    all.insert("can".to_owned(), can.into());
    all.insert("can_reason".to_owned(), reasons.into());
    all
}

// ── standards ──────────────────────────────────────────────────────────────

const MANDATES: &[&str] = &["statute", "contract", "voluntary"];
const STANDARD_FIELDS: &[&str] =
    &["code", "edition", "title", "family_code", "discipline", "package_refs", "source_url", "mandate", "note"];

struct NewStandard {
    code: String,
    edition: String,
    title: String,
    family_code: Option<String>,
    discipline: String,
    source_url: Option<String>,
    mandate: String,
    note: String,
}

impl Input for NewStandard {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(STANDARD_FIELDS)?;
        if !fields.get("package_refs", words(200))?.or(Vec::new())?.is_empty() {
            return Err(Stop::Forward("Python looks the packages up"));
        }
        Ok(Self {
            code: fields.get("code", body::stripped(1, 120))?.required()?,
            edition: fields.get("edition", body::stripped(0, 40))?.or(String::new())?,
            title: fields.get("title", body::stripped(0, 500))?.or(String::new())?,
            family_code: fields.get("family_code", body::stripped(0, 64))?.optional(),
            discipline: fields.get("discipline", body::stripped(0, 40))?.or(String::new())?,
            source_url: fields.get("source_url", body::stripped(0, 500))?.optional(),
            mandate: fields.get("mandate", word(MANDATES))?.or("contract".to_owned())?,
            note: fields.get("note", body::stripped(0, 5000))?.or(String::new())?,
        })
    }
}

/// `{**_row, **caps.plan_row}` of a caller who just wrote it: nothing is refused.
async fn standard_reply(ctx: &Ctx, change: &mut Change, id: &str) -> Result<Reply, Stop> {
    let row: Option<StandardOut> = read_standards(change.db(), ctx.project()?, Some(id)).await?.pop();
    let row = row.ok_or(Stop::Forward("the row is gone"))?;
    Reply::json(&Flagged { row, flags: flags(&[("edit", None), ("delete", None)]) })
}

async fn create_standard(ctx: Ctx, user: Principal, new: NewStandard, mut change: Change) -> Result<Written, Stop> {
    plan(&ctx, &user, &mut change).await?;
    let id = new_id();
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_qconcept_standard (id, created_at, updated_at, project_id, code, edition, title, family_code, \
         discipline, package_refs, source_url, mandate, note) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8, '[]'::json, $9, $10, $11)",
    )
    .bind(&id)
    .bind(&now)
    .bind(ctx.project()?)
    .bind(new.code)
    .bind(new.edition)
    .bind(new.title)
    .bind(new.family_code)
    .bind(new.discipline)
    .bind(new.source_url)
    .bind(new.mandate)
    .bind(new.note)
    .execute(change.db())
    .await?;
    let reply = standard_reply(&ctx, &mut change, &id).await?.created();
    Ok(silent(change, reply))
}

struct StandardPatch(Sets);

impl Input for StandardPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(STANDARD_FIELDS)?;
        let mut sets = Sets::default();
        sets.text("code", fields.get("code", body::stripped(1, 120))?)?;
        sets.text("edition", fields.get("edition", body::stripped(0, 40))?)?;
        sets.text("title", fields.get("title", body::stripped(0, 500))?)?;
        sets.nullable("family_code", fields.get("family_code", body::stripped(0, 64))?, "");
        sets.text("discipline", fields.get("discipline", body::stripped(0, 40))?)?;
        let packages = fields.get("package_refs", |value| words(200)(value).map(|refs| json!(refs)))?;
        sets.json("package_refs", packages)?;
        sets.nullable("source_url", fields.get("source_url", body::stripped(0, 500))?, "");
        sets.text("mandate", fields.get("mandate", word(MANDATES))?)?;
        sets.text("note", fields.get("note", body::stripped(0, 5000))?)?;
        Ok(Self(sets))
    }
}

async fn patch_standard(ctx: Ctx, user: Principal, patch: StandardPatch, mut change: Change) -> Result<Written, Stop> {
    plan(&ctx, &user, &mut change).await?;
    let id = ctx.id("row_id")?;
    held(change.db(), "oe_qconcept_standard", ctx.project()?, id).await?;
    patch.0.apply(change.db(), "oe_qconcept_standard", id).await?;
    let reply = standard_reply(&ctx, &mut change, id).await?;
    Ok(silent(change, reply))
}

async fn delete_standard(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    plan(&ctx, &user, &mut change).await?;
    let id = ctx.id("row_id")?;
    held(change.db(), "oe_qconcept_standard", ctx.project()?, id).await?;
    remove(change.db(), "oe_qconcept_standard", id).await?;
    Ok(silent(change, Reply::empty()))
}

// ── stages ─────────────────────────────────────────────────────────────────

const ROLES: &[&str] = &["qc", "qa", "tpi", "ahj"];
const PREDICATES: &[&str] = &[
    "previous_stage_released",
    "proofs_delivered",
    "no_open_cx_issues",
    "hold_gates_released",
    "plant_item_delivered",
    "delivery_limit_agreed",
    "authority_acceptance_present",
    "systems_released",
    "documentation_slots_delivered",
];

/// `list[PreconditionIn]`, as it is stored.
fn preconditions(value: &Value) -> Option<Value> {
    body::list(0, 20, |item| {
        let fields = Fields::of(item)?;
        fields.only_known(&["code", "params"]).ok()?;
        let code = fields.get("code", word(PREDICATES)).ok()?.required().ok()?;
        let params = fields.get("params", body::record).ok()?.or(Map::new()).ok()?;
        Some(json!({"code": code, "params": params}))
    })(value)
    .map(Value::Array)
}

fn evidence_types(value: &Value) -> Option<Value> {
    words(50)(value).map(|types| json!(types))
}

struct NewStage {
    code: String,
    order: i64,
    name_override: String,
    owner: Option<String>,
    role: String,
    preconditions: Value,
    evidence_types: Value,
    applies_to: Map<String, Value>,
}

impl Input for NewStage {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "code",
            "order",
            "name_override",
            "owner_user_id",
            "release_party_role",
            "preconditions",
            "evidence_types",
            "applies_to",
        ])?;
        let everything = Map::from_iter([("mode".to_owned(), Value::from("all"))]);
        Ok(Self {
            code: fields.get("code", code(40))?.required()?,
            order: fields.get("order", body::whole(0, 1000))?.required()?,
            name_override: fields.get("name_override", body::stripped(0, 255))?.or(String::new())?,
            owner: fields.get("owner_user_id", body::id)?.optional(),
            role: fields.get("release_party_role", word(ROLES))?.or("qa".to_owned())?,
            preconditions: fields.get("preconditions", preconditions)?.or(json!([]))?,
            evidence_types: fields.get("evidence_types", evidence_types)?.or(json!([]))?,
            applies_to: fields.get("applies_to", body::record)?.or(everything)?,
        })
    }
}

async fn stage_reply(ctx: &Ctx, change: &mut Change, id: &str) -> Result<Reply, Stop> {
    let row: Option<StageOut> = read_stages(change.db(), ctx.project()?, Some(id)).await?.pop();
    Reply::json(&row.ok_or(Stop::Forward("the row is gone"))?)
}

async fn create_stage(ctx: Ctx, user: Principal, new: NewStage, mut change: Change) -> Result<Written, Stop> {
    plan(&ctx, &user, &mut change).await?;
    let project = ctx.project()?;
    people(change.db(), project, &new.owner.iter().map(String::as_str).collect::<Vec<_>>()).await?;
    let taken: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_qconcept_stage_def WHERE project_id = $1 AND code = $2)")
            .bind(project)
            .bind(&new.code)
            .fetch_one(change.db())
            .await?;
    if taken {
        return Err(Stop::Forward("Python refuses a code twice"));
    }
    let id = new_id();
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_qconcept_stage_def (id, created_at, updated_at, project_id, code, sort_order, name_override, \
         owner_user_id, release_party_role, release_user_ids, preconditions, evidence_types, applies_to, \
         catalogue_code) VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8, \
         '[]'::json, $9::text::json, $10::text::json, $11::text::json, '')",
    )
    .bind(&id)
    .bind(&now)
    .bind(project)
    .bind(new.code)
    .bind(new.order)
    .bind(new.name_override)
    .bind(new.owner)
    .bind(new.role)
    .bind(json::dumps(&new.preconditions))
    .bind(json::dumps(&new.evidence_types))
    .bind(json::dumps(&Value::Object(new.applies_to)))
    .execute(change.db())
    .await?;
    let reply = stage_reply(&ctx, &mut change, &id).await?.created();
    Ok(silent(change, reply))
}

struct StagePatch {
    sets: Sets,
    named: Vec<String>,
}

impl Input for StagePatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "order",
            "name_override",
            "owner_user_id",
            "release_party_role",
            "release_user_ids",
            "preconditions",
            "evidence_types",
            "applies_to",
        ])?;
        let mut sets = Sets::default();
        let order = fields.get("order", |value| body::whole(0, 1000)(value).map(|n| n.to_string()))?;
        sets.given("sort_order", order, "::int4")?;
        sets.text("name_override", fields.get("name_override", body::stripped(0, 255))?)?;
        let owner = fields.get("owner_user_id", body::id)?;
        let mut named: Vec<String> = owner.clone().optional().into_iter().collect();
        sets.nullable("owner_user_id", owner, "");
        sets.text("release_party_role", fields.get("release_party_role", word(ROLES))?)?;
        let users = fields.get("release_user_ids", body::list(0, 50, body::id))?;
        named.extend(users.clone().optional().unwrap_or_default());
        sets.json(
            "release_user_ids",
            match users {
                Field::Is(users) => Field::Is(json!(users)),
                Field::Null => Field::Null,
                Field::Absent => Field::Absent,
            },
        )?;
        sets.json("preconditions", fields.get("preconditions", preconditions)?)?;
        sets.json("evidence_types", fields.get("evidence_types", evidence_types)?)?;
        let applies = fields.get("applies_to", |value| body::record(value).map(Value::Object))?;
        sets.json("applies_to", applies)?;
        Ok(Self { sets, named })
    }
}

async fn patch_stage(ctx: Ctx, user: Principal, patch: StagePatch, mut change: Change) -> Result<Written, Stop> {
    plan(&ctx, &user, &mut change).await?;
    let project = ctx.project()?;
    people(change.db(), project, &patch.named.iter().map(String::as_str).collect::<Vec<_>>()).await?;
    let id = ctx.id("row_id")?;
    held(change.db(), "oe_qconcept_stage_def", project, id).await?;
    patch.sets.apply(change.db(), "oe_qconcept_stage_def", id).await?;
    let reply = stage_reply(&ctx, &mut change, id).await?;
    Ok(silent(change, reply))
}

async fn delete_stage(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    plan(&ctx, &user, &mut change).await?;
    let project = ctx.project()?;
    let id = ctx.id("row_id")?;
    held(change.db(), "oe_qconcept_stage_def", project, id).await?;
    let used: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_qconcept_stage_progress p JOIN oe_qconcept_stage_def d \
           ON d.code = p.stage_code AND d.project_id = p.project_id \
          WHERE d.id = $1 AND p.state NOT IN ('blocked', 'ready'))",
    )
    .bind(id)
    .fetch_one(change.db())
    .await?;
    if used {
        return Err(Stop::Forward("Python refuses a stage in use"));
    }
    sqlx::query(
        "DELETE FROM oe_qconcept_stage_progress p USING oe_qconcept_stage_def d \
          WHERE d.id = $1 AND d.code = p.stage_code AND d.project_id = p.project_id",
    )
    .bind(id)
    .execute(change.db())
    .await?;
    remove(change.db(), "oe_qconcept_stage_def", id).await?;
    Ok(silent(change, Reply::empty()))
}

async fn delete_unit(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    plan(&ctx, &user, &mut change).await?;
    let id = ctx.id("row_id")?;
    held(change.db(), "oe_qconcept_acceptance_unit", ctx.project()?, id).await?;
    remove(change.db(), "oe_qconcept_acceptance_unit", id).await?;
    Ok(silent(change, Reply::empty()))
}

async fn delete_proof(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    plan(&ctx, &user, &mut change).await?;
    let id = ctx.id("row_id")?;
    held(change.db(), "oe_qconcept_proof", ctx.project()?, id).await?;
    drop_links(change.db(), "proof", id).await?;
    remove(change.db(), "oe_qconcept_proof", id).await?;
    Ok(silent(change, Reply::empty()))
}

/// The commissioning levels of the pinned catalogue that the project does not have yet.
async fn apply_stages(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    plan(&ctx, &user, &mut change).await?;
    let project = ctx.project()?;
    let pin = catalogues::pin(&ctx, "oe_qconcept_concept").await?.ok_or(UNSURE)?;
    let body = catalogues::pinned(&ctx, KIND, &pin, NAMED)?;
    let levels = body.get("commissioning_stages").and_then(Value::as_array).map(Vec::as_slice).unwrap_or_default();
    let have: Vec<String> = sqlx::query_scalar("SELECT code FROM oe_qconcept_stage_def WHERE project_id = $1")
        .bind(project)
        .fetch_all(change.db())
        .await?;
    for level in levels {
        let code = level.get("code").and_then(Value::as_str).ok_or(UNSURE)?;
        if have.iter().any(|had| had == code) {
            continue;
        }
        let order = level.get("order").and_then(Value::as_i64).and_then(|n| i32::try_from(n).ok()).ok_or(UNSURE)?;
        let role = level.get("default_release_party").and_then(Value::as_str).ok_or(UNSURE)?;
        let list = |name: &str| level.get(name).cloned().unwrap_or_else(|| json!([]));
        let now = change.now().await?;
        sqlx::query(
            "INSERT INTO oe_qconcept_stage_def (id, created_at, updated_at, project_id, code, sort_order, \
             name_override, owner_user_id, release_party_role, release_user_ids, preconditions, evidence_types, \
             applies_to, catalogue_code) VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, '', \
             NULL, $6, '[]'::json, $7::text::json, $8::text::json, '{\"mode\": \"all\"}'::json, $4)",
        )
        .bind(new_id())
        .bind(&now)
        .bind(project)
        .bind(code)
        .bind(order)
        .bind(role)
        .bind(json::dumps(&list("default_preconditions")))
        .bind(json::dumps(&list("evidence_types")))
        .execute(change.db())
        .await?;
    }
    let rows = read_stages(change.db(), project, None).await?;
    let total = rows.len();
    let reply = Reply::json(&json!({"items": rows, "total": total, "offset": 0, "limit": total.max(1)}))?;
    Ok(silent(change, reply))
}

struct NewRequirement {
    category: String,
    entity: String,
    attribute: String,
    constraint_value: String,
    unit: String,
    source_ref: String,
    verification_method: Option<String>,
    rationale: String,
}

const METHODS_OF_PROOF: &[&str] =
    &["inspection", "analysis", "demonstration", "test", "document_review", "model_check"];

impl Input for NewRequirement {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "category",
            "entity",
            "attribute",
            "constraint_value",
            "unit",
            "source_ref",
            "verification_method",
            "rationale",
        ])?;
        let category = fields.get("category", body::stripped(0, 64))?.required()?;
        let named = category.strip_prefix("quality.").is_some_and(|rest| {
            !rest.is_empty() && rest.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
        });
        if !named {
            return Err(UNSURE);
        }
        Ok(Self {
            category,
            entity: fields.get("entity", body::stripped(1, 255))?.required()?,
            attribute: fields.get("attribute", body::stripped(1, 255))?.required()?,
            constraint_value: fields.get("constraint_value", body::stripped(0, 500))?.or(String::new())?,
            unit: fields.get("unit", body::stripped(0, 50))?.or(String::new())?,
            source_ref: fields.get("source_ref", body::stripped(0, 500))?.or(String::new())?,
            verification_method: fields.get("verification_method", word(METHODS_OF_PROOF))?.optional(),
            rationale: fields.get("rationale", body::stripped(0, 5000))?.or(String::new())?,
        })
    }
}

async fn add_requirement(ctx: Ctx, user: Principal, new: NewRequirement, mut change: Change) -> Result<Written, Stop> {
    plan(&ctx, &user, &mut change).await?;
    let set: Option<String> =
        sqlx::query_scalar("SELECT requirement_set_id FROM oe_qconcept_concept WHERE project_id = $1 FOR UPDATE")
            .bind(ctx.project()?)
            .fetch_one(change.db())
            .await?;
    let set = set.ok_or(Stop::Forward("Python creates the requirement set first"))?;
    let there: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_requirements_set WHERE id = $1)")
        .bind(&set)
        .fetch_one(change.db())
        .await?;
    if !there {
        return Err(UNSURE);
    }
    let method = match new.verification_method {
        Some(method) => method,
        None => {
            let pin = catalogues::pin(&ctx, "oe_qconcept_concept").await?.ok_or(UNSURE)?;
            let body = catalogues::pinned(&ctx, KIND, &pin, NAMED)?;
            let all = body.get("requirement_categories").and_then(Value::as_array);
            let category = all.and_then(|all| {
                all.iter().find(|c| c.get("code").and_then(Value::as_str) == Some(new.category.as_str()))
            });
            category.and_then(|c| c.get("verification_method")?.as_str()).unwrap_or("").to_owned()
        }
    };
    if !method.is_empty() && !METHODS_OF_PROOF.contains(&method.as_str()) {
        return Err(UNSURE);
    }
    let id = new_id();
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_requirements_item (id, created_at, updated_at, requirement_set_id, entity, attribute, \
         constraint_type, constraint_value, unit, category, priority, source_ref, status, rationale, originator, \
         originator_role, phase, verification_method, notes, created_by, metadata) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, 'equals', $6, $7, $8, 'must', $9, \
         'open', $10, '', '', '', $11, '', $12, '{}'::json)",
    )
    .bind(&id)
    .bind(&now)
    .bind(&set)
    .bind(&new.entity)
    .bind(&new.attribute)
    .bind(&new.constraint_value)
    .bind(&new.unit)
    .bind(&new.category)
    .bind(&new.source_ref)
    .bind(&new.rationale)
    .bind(&method)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&json!({
        "id": id,
        "category": new.category,
        "entity": new.entity,
        "attribute": new.attribute,
        "constraint_value": new.constraint_value,
        "unit": new.unit,
        "source_ref": new.source_ref,
        "verification_method": method,
        "status": "open",
        "rationale": new.rationale,
    }))?
    .created();
    let told = Event {
        name: "requirements.requirement.created",
        source_module: "oe_requirements",
        object: format!("requirement:{id}"),
        data: json!({"requirement_id": id, "requirement_set_id": set}),
    };
    Ok(change.done(reply, History::Silent("Python writes no history for a requirement"), Events::Send(vec![told])))
}

// ── expert reports and evidence links ──────────────────────────────────────

const TRIGGERS: &[&str] = &[
    "",
    "before_start",
    "before_concreting",
    "before_concealment",
    "after_installation",
    "before_commissioning",
    "before_acceptance",
    "on_defect",
    "on_change",
    "periodic",
];
const FREQUENCIES: &[&str] =
    &["", "once", "per_floor", "per_section", "per_package", "weekly", "monthly", "quarterly", "on_event"];
const REPORT_STATES: &[&str] = &["planned", "commissioned", "reporting", "completed", "cancelled"];
const REPORT_FIELDS: &[&str] =
    &["subject", "expert_contact_id", "trigger", "frequency", "due_dates", "commitment_ref", "state"];

fn days(value: &Value) -> Option<Value> {
    body::list(0, 200, body::day)(value).map(|days| json!(days.iter().map(Date::to_string).collect::<Vec<_>>()))
}

struct NewReport {
    subject: String,
    contact: Option<String>,
    trigger: String,
    frequency: String,
    due_dates: Value,
    commitment_ref: Option<String>,
    state: String,
}

impl Input for NewReport {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(REPORT_FIELDS)?;
        Ok(Self {
            subject: fields.get("subject", body::stripped(1, 500))?.required()?,
            contact: fields.get("expert_contact_id", body::id)?.optional(),
            trigger: fields.get("trigger", word(TRIGGERS))?.or(String::new())?,
            frequency: fields.get("frequency", word(FREQUENCIES))?.or(String::new())?,
            due_dates: fields.get("due_dates", days)?.or(json!([]))?,
            commitment_ref: fields.get("commitment_ref", body::stripped(0, 64))?.optional(),
            state: fields.get("state", body::one_of(REPORT_STATES))?.or("planned".to_owned())?,
        })
    }
}

/// `{**_row, **caps.editable}` of a caller who holds the edit permission.
async fn report_reply(ctx: &Ctx, change: &mut Change, id: &str) -> Result<Reply, Stop> {
    let row: Option<ReportOut> = read_reports(change.db(), ctx.project()?, Some(id)).await?.pop();
    let row = row.ok_or(Stop::Forward("the row is gone"))?;
    Reply::json(&Flagged { row, flags: flags(&[("edit", None), ("delete", None), ("link_evidence", None)]) })
}

async fn create_report(ctx: Ctx, user: Principal, new: NewReport, mut change: Change) -> Result<Written, Stop> {
    contact(change.db(), &user, new.contact.as_deref()).await?;
    let id = new_id();
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_qconcept_expert_report (id, created_at, updated_at, project_id, subject, expert_contact_id, \
         trigger, frequency, due_dates, commitment_ref, state) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8::text::json, $9, $10)",
    )
    .bind(&id)
    .bind(&now)
    .bind(ctx.project()?)
    .bind(new.subject)
    .bind(new.contact)
    .bind(new.trigger)
    .bind(new.frequency)
    .bind(json::dumps(&new.due_dates))
    .bind(new.commitment_ref)
    .bind(new.state)
    .execute(change.db())
    .await?;
    let reply = report_reply(&ctx, &mut change, &id).await?.created();
    Ok(silent(change, reply))
}

struct ReportPatch {
    sets: Sets,
    contact: Option<String>,
}

impl Input for ReportPatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(REPORT_FIELDS)?;
        let mut sets = Sets::default();
        sets.text("subject", fields.get("subject", body::stripped(1, 500))?)?;
        let expert = fields.get("expert_contact_id", body::id)?;
        let contact = expert.clone().optional();
        sets.nullable("expert_contact_id", expert, "");
        sets.text("trigger", fields.get("trigger", word(TRIGGERS))?)?;
        sets.text("frequency", fields.get("frequency", word(FREQUENCIES))?)?;
        sets.json("due_dates", fields.get("due_dates", days)?)?;
        sets.nullable("commitment_ref", fields.get("commitment_ref", body::stripped(0, 64))?, "");
        sets.text("state", fields.get("state", body::one_of(REPORT_STATES))?)?;
        Ok(Self { sets, contact })
    }
}

async fn patch_report(ctx: Ctx, user: Principal, patch: ReportPatch, mut change: Change) -> Result<Written, Stop> {
    contact(change.db(), &user, patch.contact.as_deref()).await?;
    let id = ctx.id("row_id")?;
    held(change.db(), "oe_qconcept_expert_report", ctx.project()?, id).await?;
    patch.sets.apply(change.db(), "oe_qconcept_expert_report", id).await?;
    let reply = report_reply(&ctx, &mut change, id).await?;
    Ok(silent(change, reply))
}

async fn delete_report(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("row_id")?;
    held(change.db(), "oe_qconcept_expert_report", ctx.project()?, id).await?;
    drop_links(change.db(), "expert_report", id).await?;
    remove(change.db(), "oe_qconcept_expert_report", id).await?;
    Ok(silent(change, Reply::empty()))
}

async fn delete_link(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("row_id")?;
    held(change.db(), "oe_qconcept_evidence_link", ctx.project()?, id).await?;
    remove(change.db(), "oe_qconcept_evidence_link", id).await?;
    Ok(silent(change, Reply::empty()))
}
