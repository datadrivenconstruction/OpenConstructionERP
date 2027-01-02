//! Preview, allocation, check and renumbering of drawing numbers (SPEC rules 5-9).
//!
//! A missing setup is answered here; every other refusal is translated by Python.

use std::collections::{HashMap, HashSet};

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop,
    Written,
    body::{id, record, stripped},
    catalogues::{self, Pin},
    json::dumps,
    new_id,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{
    NAMED,
    numbering::{CONTAINER_PART, Scheme, Validation, readable},
    page,
    write::not_binding,
};

const REFUSED: Stop = Stop::Forward("Python refuses in its own words");

pub(crate) fn routes(module: Module) -> Module {
    let of_project = |permission| Access::Project { permission: Some(permission), rule: Rule::Shared };
    let read = of_project("design.read");
    let edit = of_project("design.edit");
    let manage = of_project("design.manage");
    macro_rules! path {
        ($tail:literal) => {
            concat!("/api/v1/design-management/projects/{project_id}/numbering/", $tail)
        };
    }
    module
        .write_body("num_preview", Method::POST, path!("preview"), read, State::On, preview)
        .write_body("num_allocate", Method::POST, path!("allocate"), edit, State::On, allocate)
        .write_body("num_validate", Method::POST, path!("validate"), read, State::On, validate)
        .write("num_bulk", Method::POST, path!("bulk-validate"), read, State::On, bulk)
        .write("num_renumber_preview", Method::POST, path!("renumber-preview"), manage, State::On, renumber_preview)
        .write_body("num_renumber_apply", Method::POST, path!("renumber-apply"), manage, State::On, renumber_apply)
}

fn unchanged(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("Python keeps no history of this request"),
        Events::Silent("Python publishes no event for this request"),
    )
}

/// The id of the setup of a project and the scheme it has pinned.
pub(crate) async fn setup_scheme(ctx: &Ctx, db: &mut PgConnection, project: &str) -> Result<(String, Scheme), Stop> {
    let found: Option<(String, String, String, i32)> = sqlx::query_as(
        "SELECT id::text, scheme_source, scheme_id, scheme_version FROM oe_design_setup WHERE project_id = $1",
    )
    .bind(project)
    .fetch_optional(db)
    .await?;
    let Some((setup, catalogue_source, catalogue_id, catalogue_version)) = found else {
        return Err(NAMED.not_found(ctx, "setup_missing"));
    };
    let pin = Pin { catalogue_source, catalogue_id, catalogue_version };
    let body = catalogues::pinned(ctx, "drawing_numbering", &pin, NAMED)?;
    Ok((setup, Scheme::read(&body)?))
}

#[derive(FromRow)]
struct Role {
    originator_code: Option<String>,
    discipline_code: Option<String>,
}

/// What the fields of a number are filled from.
#[derive(Default)]
struct Given {
    typed: Map<String, Value>,
    phase: Option<String>,
    size: Option<String>,
    node: Option<String>,
}

/// Each field from what was typed, else from its source.
async fn field_values(
    db: &mut PgConnection,
    project: &str,
    scheme: &Scheme,
    given: &Given,
    role: Option<&Role>,
) -> Result<Map<String, Value>, Stop> {
    let code: Option<String> = sqlx::query_scalar("SELECT project_code FROM oe_projects_project WHERE id = $1")
        .bind(project)
        .fetch_one(&mut *db)
        .await?;
    let node: Option<String> = match given.node.as_deref().filter(|node| !node.is_empty()) {
        Some(node) => Some(
            sqlx::query_scalar("SELECT code FROM oe_projects_wbs WHERE id = $1 AND project_id = $2")
                .bind(node)
                .bind(project)
                .fetch_optional(&mut *db)
                .await?
                .ok_or(REFUSED)?,
        ),
        None => None,
    };
    let mut out = Map::new();
    for part in scheme.fields.iter().filter(|part| part.code != "number") {
        let source = match part.source_field.as_deref() {
            Some("project.code") => code.as_deref(),
            Some("role.originator_code") => role.and_then(|role| role.originator_code.as_deref()),
            Some("role.discipline_code") => role.and_then(|role| role.discipline_code.as_deref()),
            Some("drawing.phase_code") => given.phase.as_deref(),
            Some("drawing.sheet_size") => given.size.as_deref(),
            Some("wbs.code") => node.as_deref(),
            _ => None,
        };
        let typed = given.typed.get(&part.code).and_then(Value::as_str).filter(|value| !value.is_empty());
        let value = scheme.normalise(typed.or(source).unwrap_or_default())?;
        out.insert(part.code.clone(), Value::from(value));
    }
    Ok(out)
}

async fn counter_peek(db: &mut PgConnection, project: &str, key: &str) -> Result<i64, Stop> {
    let next: Option<i32> =
        sqlx::query_scalar("SELECT next_value FROM oe_design_number_counter WHERE project_id = $1 AND scope_key = $2")
            .bind(project)
            .bind(key)
            .fetch_optional(db)
            .await?;
    Ok(next.filter(|next| *next != 0).map_or(1, i64::from))
}

/// The counter row under a row lock, made on first use.
async fn counter_row(db: &mut PgConnection, project: &str, key: &str) -> Result<(String, i32), Stop> {
    sqlx::query(
        "INSERT INTO oe_design_number_counter (id, created_at, updated_at, project_id, scope_key, next_value) \
         SELECT $1, t, t, $2, $3, 1 FROM clock_timestamp() t \
         ON CONFLICT ON CONSTRAINT uq_oe_dsg_counter_scope DO NOTHING",
    )
    .bind(new_id())
    .bind(project)
    .bind(key)
    .execute(&mut *db)
    .await?;
    Ok(sqlx::query_as(
        "SELECT id::text, next_value FROM oe_design_number_counter WHERE project_id = $1 AND scope_key = $2 FOR UPDATE",
    )
    .bind(project)
    .bind(key)
    .fetch_one(db)
    .await?)
}

async fn move_counter(db: &mut PgConnection, counter: &str, next: i32) -> Result<(), Stop> {
    sqlx::query("UPDATE oe_design_number_counter SET next_value = $2, updated_at = clock_timestamp() WHERE id = $1")
        .bind(counter)
        .bind(next)
        .execute(db)
        .await?;
    Ok(())
}

/// Every earlier number of the drawings of a project.
async fn aliases(db: &mut PgConnection, project: &str) -> Result<HashSet<String>, Stop> {
    let stored: Vec<Option<String>> =
        sqlx::query_scalar("SELECT aliases::text FROM oe_design_drawing WHERE project_id = $1")
            .bind(project)
            .fetch_all(db)
            .await?;
    let mut out = HashSet::new();
    for text in stored.into_iter().flatten() {
        let list: Option<Vec<String>> = serde_json::from_str(&text).map_err(|_| REFUSED)?;
        out.extend(list.unwrap_or_default());
    }
    Ok(out)
}

/// `NumberRequest`.
pub(crate) struct Request {
    role: Option<String>,
    given: Given,
}

impl Input for Request {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["role_id", "phase_code", "sheet_size", "wbs_node_id", "fields"])?;
        let typed = match fields.get("fields", record)?.sent() {
            Some(None) => return Err(REFUSED),
            sent => sent.flatten().unwrap_or_default(),
        };
        let mut stripped_values = Map::new();
        for (name, value) in typed {
            let value = value.as_str().ok_or(REFUSED)?;
            if name != name.trim() {
                return Err(REFUSED);
            }
            stripped_values.insert(name, Value::from(readable(value)?.trim()));
        }
        Ok(Self {
            role: fields.get("role_id", id)?.optional(),
            given: Given {
                typed: stripped_values,
                phase: fields.get("phase_code", stripped(1, 64))?.optional(),
                size: fields.get("sheet_size", stripped(0, 10))?.optional(),
                node: fields.get("wbs_node_id", id)?.optional(),
            },
        })
    }
}

async fn role_of(db: &mut PgConnection, project: &str, role: Option<&str>) -> Result<Option<Role>, Stop> {
    let Some(role) = role else { return Ok(None) };
    let found: Option<Role> =
        sqlx::query_as("SELECT originator_code, discipline_code FROM oe_design_role WHERE id = $1 AND project_id = $2")
            .bind(role)
            .bind(project)
            .fetch_optional(db)
            .await?;
    found.map(Some).ok_or(REFUSED)
}

#[derive(Serialize)]
struct Preview<'a> {
    number: String,
    fields: &'a Map<String, Value>,
    missing: Vec<&'a str>,
    validation: Validation,
}

async fn preview(ctx: Ctx, _: Principal, new: Request, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let (_, scheme) = setup_scheme(&ctx, change.db(), project).await?;
    let role = role_of(change.db(), project, new.role.as_deref()).await?;
    let values = field_values(change.db(), project, &scheme, &new.given, role.as_ref()).await?;
    let key = scheme.scope_key(&values)?;
    let next = counter_peek(change.db(), project, &key).await?;
    let number = scheme.compose(&values, next)?;
    let validation = scheme.validate(&number)?;
    let reply = Reply::json(&Preview { number, fields: &values, missing: scheme.missing(&values), validation })?;
    Ok(unchanged(change, reply))
}

async fn allocate(ctx: Ctx, _: Principal, new: Request, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let (_, scheme) = setup_scheme(&ctx, change.db(), project).await?;
    let role = role_of(change.db(), project, new.role.as_deref()).await?;
    let values = field_values(change.db(), project, &scheme, &new.given, role.as_ref()).await?;
    if !scheme.missing(&values).is_empty() {
        return Err(REFUSED);
    }
    let (counter, mut next) = counter_row(change.db(), project, &scheme.scope_key(&values)?).await?;
    let mut taken = aliases(change.db(), project).await?;
    let used: Vec<String> = sqlx::query_scalar(
        "SELECT container_code FROM oe_cde_container WHERE project_id = $1 \
         UNION SELECT number FROM oe_design_number_reservation WHERE project_id = $1",
    )
    .bind(project)
    .fetch_all(change.db())
    .await?;
    taken.extend(used);
    let (number, parts) = loop {
        let number = scheme.compose(&values, next.into())?;
        let Some(parts) = scheme.validate(&number)?.parts else { return Err(REFUSED) };
        next = next.checked_add(1).ok_or(REFUSED)?;
        if !taken.contains(&number) {
            break (number, parts);
        }
    };
    move_counter(change.db(), &counter, next).await?;
    let reply = Reply::json(&json!({"number": number, "fields": values, "parts": parts, "scheme_id": scheme.id}))?;
    Ok(unchanged(change, reply))
}

/// `NumberValidate`.
pub(crate) struct Number(String);

impl Input for Number {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["number"])?;
        Ok(Self(fields.get("number", stripped(1, 255))?.required()?))
    }
}

async fn validate(ctx: Ctx, _: Principal, new: Number, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let (_, scheme) = setup_scheme(&ctx, change.db(), project).await?;
    let reply = Reply::json(&scheme.validate(&new.0)?)?;
    Ok(unchanged(change, reply))
}

/// A register drawing with the container it is filed as.
#[derive(FromRow)]
struct Drawing {
    id: String,
    legacy_scheme: bool,
    role_id: Option<String>,
    phase_code: Option<String>,
    sheet_size: String,
    wbs_node_id: Option<String>,
    container_id: String,
    container_code: String,
    originator_code: Option<String>,
    functional_breakdown: Option<String>,
    spatial_breakdown: Option<String>,
    form_code: Option<String>,
    discipline_code: Option<String>,
    sequence_number: Option<String>,
}

impl Drawing {
    fn column(&self, name: &str) -> Option<&str> {
        match name {
            "originator_code" => self.originator_code.as_deref(),
            "functional_breakdown" => self.functional_breakdown.as_deref(),
            "spatial_breakdown" => self.spatial_breakdown.as_deref(),
            "form_code" => self.form_code.as_deref(),
            "discipline_code" => self.discipline_code.as_deref(),
            "sequence_number" => self.sequence_number.as_deref(),
            _ => None,
        }
    }
}

async fn drawings(db: &mut PgConnection, project: &str) -> Result<Vec<Drawing>, Stop> {
    Ok(sqlx::query_as(
        "SELECT d.id::text AS id, d.legacy_scheme, d.role_id::text AS role_id, d.phase_code, d.sheet_size, \
                d.wbs_node_id::text AS wbs_node_id, c.id::text AS container_id, c.container_code, \
                c.originator_code, c.functional_breakdown, c.spatial_breakdown, c.form_code, c.discipline_code, \
                c.sequence_number \
           FROM oe_design_drawing d JOIN oe_cde_container c ON c.id = d.container_id \
          WHERE d.project_id = $1 ORDER BY c.container_code",
    )
    .bind(project)
    .fetch_all(db)
    .await?)
}

async fn bulk(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let (_, scheme) = setup_scheme(&ctx, change.db(), project).await?;
    let roles: Vec<String> = sqlx::query_scalar(
        "SELECT originator_code FROM oe_design_role \
          WHERE project_id = $1 AND status IN ('appointed', 'active') AND originator_code <> ''",
    )
    .bind(project)
    .fetch_all(change.db())
    .await?;
    let mut originators = HashSet::new();
    for code in &roles {
        originators.insert(readable(code)?.to_ascii_uppercase());
    }
    let mut out = Vec::new();
    let filed = drawings(change.db(), project).await?;
    for drawing in filed {
        let result = scheme.validate(&drawing.container_code)?;
        let mismatch = if result.valid {
            scheme.mismatch(&drawing.container_code, |column| drawing.column(column))?
        } else {
            Vec::new()
        };
        let mut issues: Vec<Value> = result.issues.iter().map(|issue| json!(issue)).collect();
        for field in mismatch {
            issues.push(json!({"code": "numbering_parts_mismatch", "field": field, "value": null}));
        }
        if let Some(originator) = drawing.originator_code.as_deref().filter(|code| !code.is_empty())
            && !originators.contains(&readable(originator)?.to_ascii_uppercase())
        {
            issues.push(json!({"code": "originator_unknown", "field": "originator", "value": originator}));
        }
        out.push(json!({
            "drawing_id": drawing.id, "container_id": drawing.container_id, "number": drawing.container_code,
            "valid": issues.is_empty(), "legacy_scheme": drawing.legacy_scheme, "issues": issues,
        }));
    }
    let reply = page(out)?;
    Ok(unchanged(change, reply))
}

async fn renumber_preview(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let (_, scheme) = setup_scheme(&ctx, change.db(), project).await?;
    let mut peeks: HashMap<String, i64> = HashMap::new();
    let mut out = Vec::new();
    let filed = drawings(change.db(), project).await?;
    for drawing in filed.into_iter().filter(|drawing| drawing.legacy_scheme) {
        let role: Option<Role> = match drawing.role_id.as_deref() {
            Some(role) => {
                sqlx::query_as("SELECT originator_code, discipline_code FROM oe_design_role WHERE id = $1")
                    .bind(role)
                    .fetch_optional(change.db())
                    .await?
            }
            None => None,
        };
        let mut typed = Map::new();
        for (field, column) in CONTAINER_PART.iter().take(5) {
            if let Some(value) = drawing.column(column) {
                typed.insert((*field).to_owned(), Value::from(value));
            }
        }
        let given = Given {
            typed,
            phase: drawing.phase_code.clone(),
            size: Some(drawing.sheet_size.clone()),
            node: drawing.wbs_node_id.clone(),
        };
        let values = field_values(change.db(), project, &scheme, &given, role.as_ref()).await?;
        let key = scheme.scope_key(&values)?;
        let next = match peeks.get(&key) {
            Some(next) => *next,
            None => counter_peek(change.db(), project, &key).await?,
        };
        peeks.insert(key, next + 1);
        out.push(json!({
            "drawing_id": drawing.id, "old": drawing.container_code, "new": scheme.compose(&values, next)?,
            "missing": scheme.missing(&values),
        }));
    }
    let reply = page(out)?;
    Ok(unchanged(change, reply))
}

/// `RenumberApply`.
pub(crate) struct Mapping(Vec<(String, String)>);

impl Input for Mapping {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["mapping"])?;
        let mapping = fields.get("mapping", record)?.required()?;
        let mut out = Vec::new();
        for (drawing, number) in mapping {
            let key = id(&Value::from(drawing.as_str())).filter(|key| *key == drawing).ok_or(REFUSED)?;
            out.push((key, readable(number.as_str().ok_or(REFUSED)?)?.trim().to_owned()));
        }
        if out.is_empty() { Err(REFUSED) } else { Ok(Self(out)) }
    }
}

#[derive(FromRow)]
struct Renumbered {
    container_id: String,
    container_code: String,
    aliases: Option<String>,
    metadata: Option<String>,
}

async fn renumber_apply(ctx: Ctx, _: Principal, new: Mapping, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    not_binding(&mut change, project).await?;
    let (setup, scheme) = setup_scheme(&ctx, change.db(), project).await?;
    let mut out = Vec::new();
    for (drawing, number) in new.0 {
        let found: Option<Renumbered> = sqlx::query_as(
            "SELECT c.id::text AS container_id, c.container_code, d.aliases::text AS aliases, \
                    c.metadata::text AS metadata \
               FROM oe_design_drawing d JOIN oe_cde_container c ON c.id = d.container_id \
              WHERE d.id = $1 AND d.project_id = $2 FOR UPDATE OF d",
        )
        .bind(&drawing)
        .bind(project)
        .fetch_optional(change.db())
        .await?;
        let found = found.ok_or(REFUSED)?;
        if number == found.container_code {
            continue;
        }
        let Some(parts) = scheme.validate(&number)?.parts else { return Err(REFUSED) };
        // A number held by another container, kept as an alias or once reserved without a holder.
        let (held, reserved): (bool, bool) = sqlx::query_as(
            "SELECT EXISTS (SELECT 1 FROM oe_cde_container WHERE project_id = $1 AND container_code = $2), \
                    EXISTS (SELECT 1 FROM oe_design_number_reservation WHERE project_id = $1 AND number = $2)",
        )
        .bind(project)
        .bind(&number)
        .fetch_one(change.db())
        .await?;
        if held || reserved || aliases(change.db(), project).await?.contains(&number) {
            return Err(REFUSED);
        }
        // Rule 8, as the CDE hook does: the counter passes the number and the number is reserved.
        if let Some(sequence) = scheme.sequence_of(&number)? {
            let scope: Map<String, Value> =
                parts.iter().filter(|(name, _)| *name != "number").map(|(k, v)| (k.clone(), v.clone())).collect();
            let (counter, next) = counter_row(change.db(), project, &scheme.scope_key(&scope)?).await?;
            if i64::from(next) <= sequence {
                let moved = i32::try_from(sequence + 1).map_err(|_| REFUSED)?;
                move_counter(change.db(), &counter, moved).await?;
            }
        }
        sqlx::query(
            "INSERT INTO oe_design_number_reservation (id, created_at, updated_at, project_id, number, reason) \
             SELECT $1, t, t, $2, $3, 'issued' FROM clock_timestamp() t \
             ON CONFLICT ON CONSTRAINT uq_oe_dsg_reservation_number DO NOTHING",
        )
        .bind(new_id())
        .bind(project)
        .bind(&number)
        .execute(change.db())
        .await?;
        let mut earlier: Vec<String> = match found.aliases.as_deref() {
            Some(text) => serde_json::from_str::<Option<Vec<String>>>(text).map_err(|_| REFUSED)?.unwrap_or_default(),
            None => Vec::new(),
        };
        earlier.push(found.container_code.clone());
        let mut metadata = match found.metadata.as_deref().map(serde_json::from_str::<Value>) {
            Some(Ok(Value::Object(map))) => map,
            None | Some(Ok(Value::Null)) => Map::new(),
            _ => return Err(REFUSED),
        };
        let extra: Map<String, Value> = parts
            .iter()
            .filter(|(name, _)| CONTAINER_PART.iter().all(|(field, _)| field != name))
            .map(|(k, v)| (k.clone(), v.clone()))
            .collect();
        metadata.insert("numbering".to_owned(), json!({"scheme": scheme.id, "parts": extra}));
        // One statement, as Python flushes the record once. A column is written only where the scheme
        // has a field for it.
        let mut statement = sqlx::query(
            "UPDATE oe_cde_container SET container_code = $2, metadata = $3::text::json, \
             originator_code = CASE WHEN $4 THEN $5 ELSE originator_code END, \
             functional_breakdown = CASE WHEN $6 THEN $7 ELSE functional_breakdown END, \
             spatial_breakdown = CASE WHEN $8 THEN $9 ELSE spatial_breakdown END, \
             form_code = CASE WHEN $10 THEN $11 ELSE form_code END, \
             discipline_code = CASE WHEN $12 THEN $13 ELSE discipline_code END, \
             sequence_number = CASE WHEN $14 THEN $15 ELSE sequence_number END, \
             updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(&found.container_id)
        .bind(&number)
        .bind(dumps(&Value::Object(metadata)));
        for (field, _) in CONTAINER_PART {
            statement = statement.bind(scheme.field(field).is_some()).bind(parts.get(field).and_then(Value::as_str));
        }
        statement.execute(change.db()).await?;
        sqlx::query(
            "UPDATE oe_design_drawing SET aliases = $2::text::json, legacy_scheme = false, scheme_id = $3, \
             scheme_version = $4, updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(&drawing)
        .bind(dumps(&json!(earlier)))
        .bind(&scheme.id)
        .bind(scheme.version)
        .execute(change.db())
        .await?;
        out.push(json!({"drawing_id": drawing, "old": found.container_code, "new": number}));
    }
    let mut metadata = Map::new();
    metadata.insert("count".to_owned(), Value::from(out.len()));
    let history = History::Rows(vec![Activity {
        entity_type: "design_setup",
        entity_id: setup,
        action: "renumbered",
        module: None,
        metadata,
    }]);
    let reply = page(out)?;
    Ok(change.done(reply, history, Events::Silent("Python publishes no event for this change")))
}
