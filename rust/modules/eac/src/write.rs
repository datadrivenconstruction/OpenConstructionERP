//! Writing rules and rulesets and removing a block graph. Every row is the caller's own tenant's,
//! and none of these changes publishes. Only the removal of a graph is put in the history.

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{Field, flag, id, list, record, text},
    json::{self, dumps},
    new_id, projects,
    stored::failed,
};
use serde_json::{Map, Value};
use sqlx::{PgConnection, QueryBuilder};

use crate::{KINDS, MODES, RULE_SQL, RULESET_SQL, RuleRow, RulesetRow, object};

fn silent(change: Change, reply: Reply) -> Written {
    change.done(
        reply,
        History::Silent("rules and rulesets keep no history"),
        Events::Silent("and no change to them publishes an event"),
    )
}

fn missing(what: &str, id: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, format!("{what} {id} not found")).into()
}

// ── What may be sent ─────────────────────────────────────────────────

fn any(value: &Value) -> Option<String> {
    text(0, usize::MAX)(value)
}

fn name(value: &Value) -> Option<String> {
    text(1, 255)(value)
}

fn words(value: &Value) -> Option<Vec<String>> {
    list(0, usize::MAX, any)(value)
}

/// A field whose column holds no `null`. Python fails on one.
fn kept<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Absent => Ok(None),
        Field::Is(value) => Ok(Some(value)),
        Field::Null => Err(Stop::Forward("a null for a column that holds none")),
    }
}

/// One of the names Python accepts. It words the refusal of any other.
fn known(value: &str, allowed: &[&str]) -> Result<(), Stop> {
    if allowed.contains(&value) { Ok(()) } else { Err(Stop::Forward("Python words this refusal")) }
}

pub struct NewRule {
    ruleset_id: Option<String>,
    name: String,
    description: Option<String>,
    output_mode: String,
    definition_json: Map<String, Value>,
    formula: Option<String>,
    result_unit: Option<String>,
    tags: Vec<String>,
    project_id: Option<String>,
}

impl Input for NewRule {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "ruleset_id",
            "name",
            "description",
            "output_mode",
            "definition_json",
            "formula",
            "result_unit",
            "tags",
            "project_id",
        ])?;
        let output_mode = fields.get("output_mode", any)?.required()?;
        known(&output_mode, &MODES)?;
        Ok(Self {
            ruleset_id: fields.get("ruleset_id", id)?.optional(),
            name: fields.get("name", name)?.required()?,
            description: fields.get("description", any)?.optional(),
            output_mode,
            definition_json: fields.get("definition_json", record)?.or(Map::new())?,
            formula: fields.get("formula", any)?.optional(),
            result_unit: fields.get("result_unit", any)?.optional(),
            tags: fields.get("tags", words)?.or(Vec::new())?,
            project_id: fields.get("project_id", id)?.optional(),
        })
    }
}

/// What was sent: the outer `None` is a field that was not.
pub struct RuleChange {
    ruleset_id: Option<Option<String>>,
    name: Option<String>,
    description: Option<Option<String>>,
    output_mode: Option<String>,
    definition_json: Option<Map<String, Value>>,
    formula: Option<Option<String>>,
    result_unit: Option<Option<String>>,
    tags: Option<Vec<String>>,
    is_active: Option<bool>,
    change_reason: Option<String>,
}

impl Input for RuleChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "ruleset_id",
            "name",
            "description",
            "output_mode",
            "definition_json",
            "formula",
            "result_unit",
            "tags",
            "is_active",
            "change_reason",
        ])?;
        let output_mode = kept(fields.get("output_mode", any)?)?;
        if let Some(mode) = &output_mode {
            known(mode, &MODES)?;
        }
        Ok(Self {
            ruleset_id: fields.get("ruleset_id", id)?.sent(),
            name: kept(fields.get("name", name)?)?,
            description: fields.get("description", any)?.sent(),
            output_mode,
            definition_json: kept(fields.get("definition_json", record)?)?,
            formula: fields.get("formula", any)?.sent(),
            result_unit: fields.get("result_unit", any)?.sent(),
            tags: kept(fields.get("tags", words)?)?,
            is_active: kept(fields.get("is_active", flag)?)?,
            change_reason: fields.get("change_reason", any)?.optional(),
        })
    }
}

pub struct NewRuleset {
    name: String,
    description: Option<String>,
    kind: String,
    classifier_id: Option<String>,
    parent_ruleset_id: Option<String>,
    project_id: Option<String>,
    is_template: bool,
    is_public_in_marketplace: bool,
    tags: Vec<String>,
}

impl Input for NewRuleset {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "name",
            "description",
            "kind",
            "classifier_id",
            "parent_ruleset_id",
            "project_id",
            "is_template",
            "is_public_in_marketplace",
            "tags",
        ])?;
        let kind = fields.get("kind", any)?.or("mixed".into())?;
        known(&kind, &KINDS)?;
        Ok(Self {
            name: fields.get("name", name)?.required()?,
            description: fields.get("description", any)?.optional(),
            kind,
            classifier_id: fields.get("classifier_id", id)?.optional(),
            parent_ruleset_id: fields.get("parent_ruleset_id", id)?.optional(),
            project_id: fields.get("project_id", id)?.optional(),
            is_template: fields.get("is_template", flag)?.or(false)?,
            is_public_in_marketplace: fields.get("is_public_in_marketplace", flag)?.or(false)?,
            tags: fields.get("tags", words)?.or(Vec::new())?,
        })
    }
}

pub struct RulesetChange {
    name: Option<String>,
    description: Option<Option<String>>,
    kind: Option<String>,
    classifier_id: Option<Option<String>>,
    parent_ruleset_id: Option<Option<String>>,
    is_template: Option<bool>,
    is_public_in_marketplace: Option<bool>,
    tags: Option<Vec<String>>,
}

impl Input for RulesetChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "name",
            "description",
            "kind",
            "classifier_id",
            "parent_ruleset_id",
            "is_template",
            "is_public_in_marketplace",
            "tags",
        ])?;
        let kind = kept(fields.get("kind", any)?)?;
        if let Some(kind) = &kind {
            known(kind, &KINDS)?;
        }
        Ok(Self {
            name: kept(fields.get("name", name)?)?,
            description: fields.get("description", any)?.sent(),
            kind,
            classifier_id: fields.get("classifier_id", id)?.sent(),
            parent_ruleset_id: fields.get("parent_ruleset_id", id)?.sent(),
            is_template: kept(fields.get("is_template", flag)?)?,
            is_public_in_marketplace: kept(fields.get("is_public_in_marketplace", flag)?)?,
            tags: kept(fields.get("tags", words)?)?,
        })
    }
}

/// The list as `json.dumps` stores it.
fn listed(tags: &[String]) -> String {
    dumps(&Value::from(tags.to_vec()))
}

/// `==` of Python between two stored JSON values, for which `1`, `1.0` and `True` are equal.
fn same(a: &Value, b: &Value) -> bool {
    let number = |value: &Value| value.as_bool().map(|b| f64::from(u8::from(b))).or_else(|| value.as_f64());
    match (a, b) {
        (Value::Array(a), Value::Array(b)) => a.len() == b.len() && a.iter().zip(b).all(|(a, b)| same(a, b)),
        (Value::Object(a), Value::Object(b)) => {
            a.len() == b.len() && a.iter().all(|(key, a)| b.get(key).is_some_and(|b| same(a, b)))
        }
        (Value::Number(a), Value::Number(b)) if !a.is_f64() && !b.is_f64() => a == b,
        _ => match (number(a), number(b)) {
            (Some(a), Some(b)) => a.total_cmp(&b).is_eq(),
            _ => a == b,
        },
    }
}

// ── Rules ────────────────────────────────────────────────────────────

/// A rule of the caller's, locked until the change is through.
async fn rule(db: &mut PgConnection, id: &str, tenant: &str) -> Result<Option<RuleRow>, Stop> {
    let mut sql = QueryBuilder::new(RULE_SQL);
    sql.push(" WHERE id = ").push_bind(id).push(" AND tenant_id = ").push_bind(tenant).push(" FOR UPDATE");
    sql.build_query_as().fetch_optional(db).await.map_err(failed)
}

async fn written_rule(change: &mut Change, id: &str, user: &Principal) -> Result<Reply, Stop> {
    let row = rule(change.db(), id, &user.id).await?.ok_or(Stop::Forward("the rule is gone"))?;
    Reply::json(&row.out()?)
}

async fn keep_version(
    db: &mut PgConnection,
    rule: &str,
    number: i32,
    reason: Option<&str>,
    tenant: &str,
) -> Result<(), Stop> {
    // The body and the formula as the rule holds them now.
    sqlx::query(
        "INSERT INTO oe_eac_rule_version (id, created_at, updated_at, rule_id, version_number, definition_json, \
         formula, changed_by_user_id, change_reason, tenant_id) \
         SELECT $1, now, now, r.id, $3, r.definition_json, r.formula, $4, $5, $4 \
         FROM oe_eac_rule r, clock_timestamp() now WHERE r.id = $2",
    )
    .bind(new_id())
    .bind(rule)
    .bind(number)
    .bind(tenant)
    .bind(reason)
    .execute(db)
    .await?;
    Ok(())
}

pub async fn create_rule(ctx: Ctx, user: Principal, input: NewRule, mut change: Change) -> Result<Written, Stop> {
    if let Some(project) = &input.project_id {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let (id, definition) = (new_id(), Value::Object(input.definition_json));
    // The caller is the tenant, the author and the last to change it.
    sqlx::query(
        "INSERT INTO oe_eac_rule (id, created_at, updated_at, ruleset_id, name, description, output_mode, \
         definition_json, formula, result_unit, tags, version, is_active, tenant_id, project_id, \
         created_by_user_id, updated_by_user_id) \
         SELECT $1, now, now, $2, $3, $4, $5, $6::text::json, $7, $8, $9::text::json, 1, true, $10, $11, $10, $10 \
         FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&input.ruleset_id)
    .bind(&input.name)
    .bind(&input.description)
    .bind(&input.output_mode)
    .bind(dumps(&definition))
    .bind(&input.formula)
    .bind(&input.result_unit)
    .bind(listed(&input.tags))
    .bind(user.id.as_str())
    .bind(&input.project_id)
    .execute(change.db())
    .await?;
    keep_version(change.db(), &id, 1, Some("initial"), &user.id).await?;
    let reply = written_rule(&mut change, &id, &user).await?.ordered_as(&definition)?.created();
    Ok(silent(change, reply))
}

pub async fn update_rule(ctx: Ctx, user: Principal, input: RuleChange, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("rule_id")?;
    let old = rule(change.db(), id, &user.id).await?.ok_or_else(|| missing("Rule", id))?;
    let mut update = Update::new("oe_eac_rule");
    let mut reshaped = false;
    if let Some(body) = input.definition_json {
        let held = object(Some(&old.definition_json))?.ok_or(Stop::Forward("a rule without a body"))?;
        let body = Value::Object(body);
        if !same(&Value::Object(held), &body) {
            update.put("definition_json", dumps(&body), "::text::json");
            reshaped = true;
        }
    }
    if let Some(formula) = input.formula
        && formula != old.formula
    {
        update.put("formula", formula, "");
        reshaped = true;
    }
    if let Some(tags) = input.tags
        && tags != json::texts(&old.tags)?
    {
        update.put("tags", listed(&tags), "::text::json");
    }
    let ruleset = old.ruleset_id.map(|ruleset| ruleset.0);
    for (column, held, sent) in [
        ("ruleset_id", &ruleset, input.ruleset_id),
        ("description", &old.description, input.description),
        ("result_unit", &old.result_unit, input.result_unit),
    ] {
        if let Some(sent) = sent {
            update.set(column, held, sent);
        }
    }
    for (column, held, sent) in [("name", &old.name, input.name), ("output_mode", &old.output_mode, input.output_mode)]
    {
        if let Some(sent) = sent {
            update.set(column, held, sent);
        }
    }
    if let Some(active) = input.is_active {
        update.set("is_active", &old.is_active, active);
    }
    let author = old.updated_by_user_id.map(|author| author.0);
    update.set("updated_by_user_id", &author, Some(user.id.clone()));
    let next = if old.version == 0 { 2 } else { old.version + 1 };
    if reshaped {
        update.put("version", next, "");
    }
    update.run(id, change.db()).await?;
    if reshaped {
        keep_version(change.db(), id, next, input.change_reason.as_deref(), &user.id).await?;
    }
    let reply = written_rule(&mut change, id, &user).await?;
    Ok(silent(change, reply))
}

/// The rule stays, switched off.
pub async fn delete_rule(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("rule_id")?;
    let old = rule(change.db(), id, &user.id).await?.ok_or_else(|| missing("Rule", id))?;
    let mut update = Update::new("oe_eac_rule");
    update.set("is_active", &old.is_active, false);
    let author = old.updated_by_user_id.map(|author| author.0);
    update.set("updated_by_user_id", &author, Some(user.id.clone()));
    update.run(id, change.db()).await?;
    Ok(silent(change, Reply::nothing()))
}

// ── Rulesets ─────────────────────────────────────────────────────────

async fn ruleset(db: &mut PgConnection, id: &str, tenant: &str) -> Result<Option<RulesetRow>, Stop> {
    let mut sql = QueryBuilder::new(RULESET_SQL);
    sql.push(" WHERE id = ").push_bind(id).push(" AND tenant_id = ").push_bind(tenant).push(" FOR UPDATE");
    sql.build_query_as().fetch_optional(db).await.map_err(failed)
}

async fn written_ruleset(change: &mut Change, id: &str, user: &Principal) -> Result<Reply, Stop> {
    let row = ruleset(change.db(), id, &user.id).await?.ok_or(Stop::Forward("the ruleset is gone"))?;
    Reply::json(&row.out()?)
}

pub async fn create_ruleset(ctx: Ctx, user: Principal, input: NewRuleset, mut change: Change) -> Result<Written, Stop> {
    if let Some(project) = &input.project_id {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_eac_ruleset (id, created_at, updated_at, name, description, kind, classifier_id, \
         parent_ruleset_id, tenant_id, project_id, is_template, is_public_in_marketplace, tags) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::text::json FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(&input.name)
    .bind(&input.description)
    .bind(&input.kind)
    .bind(&input.classifier_id)
    .bind(&input.parent_ruleset_id)
    .bind(user.id.as_str())
    .bind(&input.project_id)
    .bind(input.is_template)
    .bind(input.is_public_in_marketplace)
    .bind(listed(&input.tags))
    .execute(change.db())
    .await?;
    let reply = written_ruleset(&mut change, &id, &user).await?.created();
    Ok(silent(change, reply))
}

pub async fn update_ruleset(
    ctx: Ctx,
    user: Principal,
    input: RulesetChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("ruleset_id")?;
    let old = ruleset(change.db(), id, &user.id).await?.ok_or_else(|| missing("Ruleset", id))?;
    let mut update = Update::new("oe_eac_ruleset");
    if let Some(tags) = input.tags
        && tags != json::texts(&old.tags)?
    {
        update.put("tags", listed(&tags), "::text::json");
    }
    let classifier = old.classifier_id.map(|classifier| classifier.0);
    let parent = old.parent_ruleset_id.map(|parent| parent.0);
    for (column, held, sent) in [
        ("description", &old.description, input.description),
        ("classifier_id", &classifier, input.classifier_id),
        ("parent_ruleset_id", &parent, input.parent_ruleset_id),
    ] {
        if let Some(sent) = sent {
            update.set(column, held, sent);
        }
    }
    for (column, held, sent) in [("name", &old.name, input.name), ("kind", &old.kind, input.kind)] {
        if let Some(sent) = sent {
            update.set(column, held, sent);
        }
    }
    for (column, held, sent) in [
        ("is_template", old.is_template, input.is_template),
        ("is_public_in_marketplace", old.is_public_in_marketplace, input.is_public_in_marketplace),
    ] {
        if let Some(sent) = sent {
            update.set(column, &held, sent);
        }
    }
    update.run(id, change.db()).await?;
    let reply = written_ruleset(&mut change, id, &user).await?;
    Ok(silent(change, reply))
}

pub async fn delete_ruleset(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("ruleset_id")?;
    ruleset(change.db(), id, &user.id).await?.ok_or_else(|| missing("Ruleset", id))?;
    // The relationship of Python takes the rules along, which the key alone would only let go.
    // Their versions, the runs and the results go by the keys of the database.
    sqlx::query("DELETE FROM oe_eac_rule WHERE ruleset_id = $1").bind(id).execute(change.db()).await?;
    sqlx::query("DELETE FROM oe_eac_ruleset WHERE id = $1").bind(id).execute(change.db()).await?;
    Ok(silent(change, Reply::nothing()))
}

// ── Block graphs ─────────────────────────────────────────────────────

pub async fn delete_block_graph(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("graph_id")?;
    // Its blocks and wires go with it by the keys of the database.
    let deleted = sqlx::query("DELETE FROM oe_eac_block_graph WHERE id = $1 AND tenant_id = $2")
        .bind(id)
        .bind(user.id.as_str())
        .execute(change.db())
        .await?;
    if deleted.rows_affected() == 0 {
        return Err(missing("Block graph", id));
    }
    let kept = Activity {
        entity_type: "eac_block_graph",
        entity_id: id.to_owned(),
        action: "delete",
        module: None,
        metadata: Map::new(),
    };
    Ok(change.done(Reply::nothing(), History::Rows(vec![kept]), Events::Silent("Python publishes none")))
}
