//! Writing the caller's own parameter aliases. A shipped alias belongs to no tenant and is never
//! written here. No event is published and no history kept. Every refusal is Python's to word.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Field, Fields, History, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{amount, flag, id, list, text, whole},
    new_id,
    stored::failed,
};
use serde_json::Value;
use sqlx::{PgConnection, QueryBuilder};

use crate::{
    aliases::{ALIAS_SQL, Alias, AliasRow, assemble, names},
    stored,
};

const MISSING: Stop = Stop::Forward("Python words this refusal");
const SCOPES: [&str; 2] = ["org", "project"];
const HINTS: [&str; 5] = ["number", "string", "boolean", "date", "any"];
const KINDS: [&str; 2] = ["exact", "regex"];
const SOURCES: [&str; 5] = ["any", "instance", "type", "pset", "external_classification"];

pub(crate) fn routes(module: Module) -> Module {
    let by = |permission| Access::NoProject { permission: Some(permission), reason: "the rows are the caller's own" };
    module
        .write_body("create_alias_route", Method::POST, "/api/v1/eac/aliases", by("eac.write"), State::On, create_alias)
        .write_body(
            "update_alias_route",
            Method::PUT,
            "/api/v1/eac/aliases/{alias_id}",
            by("eac.write"),
            State::On,
            update_alias,
        )
        .write(
            "delete_alias_route",
            Method::DELETE,
            "/api/v1/eac/aliases/{alias_id}",
            by("eac.delete"),
            State::On,
            delete_alias,
        )
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("aliases keep no history");
    change.done(reply, history, Events::Silent("and publish no event"))
}

fn word(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| value.as_str().filter(|text| allowed.contains(text)).map(str::to_owned)
}

fn any_text(value: &Value) -> Option<String> {
    text(0, usize::MAX)(value)
}

pub struct Synonym {
    pattern: String,
    kind: String,
    case_sensitive: bool,
    priority: i64,
    pset_filter: Option<String>,
    source_filter: String,
    unit_multiplier: String,
}

fn parsed(fields: &Fields) -> Result<Synonym, Stop> {
    fields.only_known(&[
        "pattern",
        "kind",
        "case_sensitive",
        "priority",
        "pset_filter",
        "source_filter",
        "unit_multiplier",
    ])?;
    let factor = |value: &Value| amount(value).map(|number| number.to_string());
    Ok(Synonym {
        pattern: fields.get("pattern", text(1, 255))?.required()?,
        kind: fields.get("kind", word(&KINDS))?.or("exact".to_owned())?,
        case_sensitive: fields.get("case_sensitive", flag)?.or(false)?,
        priority: fields.get("priority", whole(0, 100_000))?.or(100)?,
        pset_filter: fields.get("pset_filter", text(0, 255))?.optional(),
        source_filter: fields.get("source_filter", word(&SOURCES))?.or("any".to_owned())?,
        unit_multiplier: fields.get("unit_multiplier", factor)?.or("1".to_owned())?,
    })
}

fn synonym(value: &Value) -> Option<Synonym> {
    parsed(&Fields::of(value)?).ok()
}

pub struct NewAlias {
    scope: String,
    scope_id: Option<String>,
    name: String,
    description: Option<String>,
    value_type_hint: String,
    default_unit: Option<String>,
    synonyms: Vec<Synonym>,
}

impl Input for NewAlias {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "scope",
            "scope_id",
            "name",
            "description",
            "value_type_hint",
            "default_unit",
            "synonyms",
        ])?;
        Ok(Self {
            scope: fields.get("scope", word(&SCOPES))?.required()?,
            scope_id: fields.get("scope_id", id)?.optional(),
            name: fields.get("name", text(1, 128))?.required()?,
            description: fields.get("description", any_text)?.optional(),
            value_type_hint: fields.get("value_type_hint", word(&HINTS))?.or("any".to_owned())?,
            default_unit: fields.get("default_unit", text(0, 64))?.optional(),
            synonyms: fields.get("synonyms", list(0, usize::MAX, synonym))?.or(Vec::new())?,
        })
    }
}

/// Adds the synonyms and tells the id of the last one.
async fn add_synonyms(db: &mut PgConnection, alias: &str, synonyms: &[Synonym]) -> Result<Option<String>, Stop> {
    let mut last = None;
    for synonym in synonyms {
        let id = new_id();
        sqlx::query(
            "INSERT INTO oe_eac_alias_synonyms (id, created_at, updated_at, alias_id, pattern, kind, case_sensitive, \
             priority, pset_filter, source_filter, unit_multiplier) \
             SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::numeric FROM clock_timestamp() t",
        )
        .bind(&id)
        .bind(alias)
        .bind(&synonym.pattern)
        .bind(&synonym.kind)
        .bind(synonym.case_sensitive)
        .bind(synonym.priority)
        .bind(&synonym.pset_filter)
        .bind(&synonym.source_filter)
        .bind(&synonym.unit_multiplier)
        .execute(&mut *db)
        .await?;
        last = Some(id);
    }
    Ok(last)
}

/// The alias as the transaction has left it.
async fn held(db: &mut PgConnection, alias: &str) -> Result<Option<Alias>, Stop> {
    let mut sql = QueryBuilder::new(ALIAS_SQL);
    sql.push(" WHERE id = ").push_bind(alias);
    let row: AliasRow = sql.build_query_as().fetch_one(&mut *db).await.map_err(failed)?;
    Ok(assemble(db, vec![row]).await?.pop())
}

async fn create_alias(_: Ctx, user: Principal, new: NewAlias, mut change: Change) -> Result<Written, Stop> {
    let taken: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_eac_parameter_aliases WHERE scope = $1 AND scope_id IS NOT DISTINCT FROM $2 \
         AND name = $3 AND tenant_id = $4)",
    )
    .bind(&new.scope)
    .bind(&new.scope_id)
    .bind(&new.name)
    .bind(&user.id)
    .fetch_one(change.db())
    .await?;
    if taken {
        return Err(MISSING);
    }
    let alias = new_id();
    sqlx::query(
        "INSERT INTO oe_eac_parameter_aliases (id, created_at, updated_at, scope, scope_id, name, description, \
         value_type_hint, default_unit, version, is_built_in, tenant_id) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, 1, FALSE, $8 FROM clock_timestamp() t",
    )
    .bind(&alias)
    .bind(&new.scope)
    .bind(&new.scope_id)
    .bind(&new.name)
    .bind(&new.description)
    .bind(&new.value_type_hint)
    .bind(&new.default_unit)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let last = add_synonyms(change.db(), &alias, &new.synonyms).await?;
    let mut made = held(change.db(), &alias).await?;
    // Python still holds the last synonym as it was sent, the others it reads back.
    if let (Some(made), Some(id), Some(synonym)) = (&mut made, &last, new.synonyms.last()) {
        made.multiplied(id, &synonym.unit_multiplier);
    }
    let reply = Reply::json(&made)?.created();
    Ok(done(change, reply))
}

pub struct Sets {
    name: Option<String>,
    description: Option<Option<String>>,
    value_type_hint: Option<String>,
    default_unit: Option<Option<String>>,
    synonyms: Option<Vec<Synonym>>,
}

/// A field whose column holds no `null`. Python fails on one.
fn kept<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Absent => Ok(None),
        Field::Is(value) => Ok(Some(value)),
        Field::Null => Err(Stop::Forward("a null for a column that holds none")),
    }
}

impl Input for Sets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["name", "description", "value_type_hint", "default_unit", "synonyms"])?;
        Ok(Self {
            name: kept(fields.get("name", text(1, 128))?)?,
            description: fields.get("description", any_text)?.sent(),
            value_type_hint: kept(fields.get("value_type_hint", word(&HINTS))?)?,
            default_unit: fields.get("default_unit", text(0, 64))?.sent(),
            // A `null` leaves the synonyms as they are.
            synonyms: fields.get("synonyms", list(0, usize::MAX, synonym))?.optional(),
        })
    }
}

#[derive(sqlx::FromRow)]
struct Held {
    name: String,
    description: Option<String>,
    value_type_hint: String,
    default_unit: Option<String>,
    version: i32,
}

/// The caller's own alias, locked until the change is through.
async fn own(db: &mut PgConnection, alias: &str, tenant: &str) -> Result<Held, Stop> {
    let held: Option<Held> = sqlx::query_as(
        "SELECT name, description, value_type_hint, default_unit, version FROM oe_eac_parameter_aliases \
         WHERE id = $1 AND tenant_id = $2 FOR UPDATE",
    )
    .bind(alias)
    .bind(tenant)
    .fetch_optional(db)
    .await?;
    held.ok_or(MISSING)
}

async fn update_alias(ctx: Ctx, user: Principal, new: Sets, mut change: Change) -> Result<Written, Stop> {
    let alias = ctx.id("alias_id")?;
    let held = own(change.db(), alias, &user.id).await?;
    let mut update = Update::new("oe_eac_parameter_aliases");
    if let Some(name) = new.name {
        update.set("name", &held.name, name);
    }
    if let Some(description) = new.description {
        update.set("description", &held.description, description);
    }
    if let Some(hint) = new.value_type_hint {
        update.set("value_type_hint", &held.value_type_hint, hint);
    }
    if let Some(unit) = new.default_unit {
        update.set("default_unit", &held.default_unit, unit);
    }
    // Every call counts as a new version, so the row is always written.
    update.put("version", held.version.max(0).checked_add(1).ok_or(MISSING)?, "");
    update.run(alias, change.db()).await?;
    if let Some(synonyms) = &new.synonyms {
        sqlx::query("DELETE FROM oe_eac_alias_synonyms WHERE alias_id = $1").bind(alias).execute(change.db()).await?;
        add_synonyms(change.db(), alias, synonyms).await?;
    }
    let reply = Reply::json(&held(change.db(), alias).await?)?;
    Ok(done(change, reply))
}

async fn delete_alias(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let alias = ctx.id("alias_id")?;
    own(change.db(), alias, &user.id).await?;
    let bodies: Vec<String> =
        sqlx::query_scalar("SELECT definition_json::text FROM oe_eac_rule WHERE is_active IS TRUE AND tenant_id = $1")
            .bind(&user.id)
            .fetch_all(change.db())
            .await?;
    for body in bodies {
        if names(&stored(&body)?, alias) {
            return Err(MISSING);
        }
    }
    // The synonyms go with it by their foreign key.
    sqlx::query("DELETE FROM oe_eac_parameter_aliases WHERE id = $1").bind(alias).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}
