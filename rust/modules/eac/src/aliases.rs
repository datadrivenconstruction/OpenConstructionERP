//! The parameter aliases: the shipped ones, which every tenant reads, and the caller's own,
//! `eac/aliases`. A text search has a second pass over the synonyms and stays in Python.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask, moment,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, PgConnection, Postgres, QueryBuilder};

use crate::{MISSING, condition, cut, stored};

#[derive(FromRow)]
pub(crate) struct AliasRow {
    id: String,
    scope: String,
    scope_id: Option<Id>,
    name: String,
    description: Option<String>,
    value_type_hint: String,
    default_unit: Option<String>,
    version: i32,
    is_built_in: bool,
    tenant_id: Option<Id>,
    created_at: Option<String>,
    updated_at: Option<String>,
}

#[derive(FromRow, Serialize)]
struct Synonym {
    id: Id,
    alias_id: String,
    pattern: String,
    kind: String,
    case_sensitive: bool,
    priority: i32,
    pset_filter: Option<String>,
    source_filter: String,
    unit_multiplier: String,
    created_at: Option<String>,
    updated_at: Option<String>,
}

#[derive(Serialize)]
pub(crate) struct Alias {
    id: String,
    scope: String,
    scope_id: Option<Id>,
    name: String,
    description: Option<String>,
    value_type_hint: String,
    default_unit: Option<String>,
    version: i32,
    is_built_in: bool,
    tenant_id: Option<Id>,
    synonyms: Vec<Synonym>,
    created_at: Option<String>,
    updated_at: Option<String>,
}

impl Alias {
    /// The multiplier of one synonym as it was sent, where Python answers from memory.
    pub(crate) fn multiplied(&mut self, synonym: &str, by: &str) {
        for own in self.synonyms.iter_mut().filter(|own| own.id.0 == synonym) {
            by.clone_into(&mut own.unit_multiplier);
        }
    }
}

pub(crate) const ALIAS_SQL: &str = concat!(
    "SELECT id, scope, scope_id, name, description, value_type_hint, default_unit, version, is_built_in, \
     tenant_id, ",
    moment!("a.created_at"),
    " AS created_at, ",
    moment!("a.updated_at"),
    " AS updated_at FROM oe_eac_parameter_aliases a"
);

/// The aliases with their synonyms, by priority.
pub(crate) async fn assemble(db: &mut PgConnection, rows: Vec<AliasRow>) -> Result<Vec<Alias>, Stop> {
    let ids: Vec<&str> = rows.iter().map(|row| row.id.as_str()).collect();
    let sql = concat!(
        "SELECT id, alias_id, pattern, kind, case_sensitive, priority, pset_filter, source_filter, \
         unit_multiplier::text AS unit_multiplier, ",
        moment!("s.created_at"),
        " AS created_at, ",
        moment!("s.updated_at"),
        " AS updated_at FROM oe_eac_alias_synonyms s WHERE alias_id = ANY($1) ORDER BY s.priority"
    );
    let synonyms: Vec<Synonym> = sqlx::query_as(sql).bind(&ids).fetch_all(db).await.map_err(failed)?;
    // Python writes a decimal below a millionth with an exponent.
    let tiny = |text: &str| text.trim_start_matches('-').starts_with("0.000000");
    if synonyms.iter().any(|synonym| tiny(&synonym.unit_multiplier)) {
        return Err(Stop::Forward("a multiplier Python writes otherwise"));
    }
    let mut synonyms = synonyms;
    Ok(rows
        .into_iter()
        .map(|row| {
            let (own, rest): (Vec<_>, Vec<_>) =
                std::mem::take(&mut synonyms).into_iter().partition(|synonym| synonym.alias_id == row.id);
            synonyms = rest;
            Alias {
                synonyms: own,
                id: row.id,
                scope: row.scope,
                scope_id: row.scope_id,
                name: row.name,
                description: row.description,
                value_type_hint: row.value_type_hint,
                default_unit: row.default_unit,
                version: row.version,
                is_built_in: row.is_built_in,
                tenant_id: row.tenant_id,
                created_at: row.created_at,
                updated_at: row.updated_at,
            }
        })
        .collect())
}

pub(crate) async fn list(ctx: Ctx, user: Principal) -> Outcome {
    if ctx.query("q").is_some_and(|q| !q.is_empty()) {
        return Err(Stop::Forward("a search over the synonyms"));
    }
    let scope = ask::one_of(&ctx, "scope", &["org", "project"])?;
    let scope_id = ask::id(&ctx, "scope_id")?;
    let (limit, offset) = cut(&ctx, 100, 500)?;
    let mut sql: QueryBuilder<Postgres> = QueryBuilder::new(ALIAS_SQL);
    sql.push(" WHERE (tenant_id = ").push_bind(user.id.as_str()).push(" OR tenant_id IS NULL)");
    condition(&mut sql, "scope = ", scope);
    condition(&mut sql, "scope_id = ", scope_id);
    sql.push(" ORDER BY a.name LIMIT ").push_bind(limit).push(" OFFSET ").push_bind(offset);
    let rows: Vec<AliasRow> = sql.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&assemble(&mut *ctx.pool.acquire().await?, rows).await?)
}

/// The alias of the path, when the caller may read it.
async fn readable(ctx: &Ctx, user: &Principal) -> Result<AliasRow, Stop> {
    let mut sql: QueryBuilder<Postgres> = QueryBuilder::new(ALIAS_SQL);
    sql.push(" WHERE id = ").push_bind(ctx.id("alias_id")?);
    sql.push(" AND (tenant_id = ").push_bind(user.id.as_str()).push(" OR tenant_id IS NULL)");
    let row: Option<AliasRow> = sql.build_query_as().fetch_optional(&ctx.pool).await.map_err(failed)?;
    row.ok_or(MISSING)
}

pub(crate) async fn one(ctx: Ctx, user: Principal) -> Outcome {
    let row = readable(&ctx, &user).await?;
    Reply::json(&assemble(&mut *ctx.pool.acquire().await?, vec![row]).await?.pop())
}

#[derive(FromRow)]
struct RuleRow {
    id: Id,
    name: String,
    output_mode: String,
    definition_json: String,
}

#[derive(Serialize)]
struct Usage {
    rule_id: Id,
    rule_name: String,
    rule_output_mode: String,
}

#[derive(Serialize)]
struct Usages {
    usages: Vec<Usage>,
    can_delete: bool,
}

/// Whether a rule body names the alias anywhere.
pub(crate) fn names(node: &Value, alias: &str) -> bool {
    match node {
        Value::Object(map) => {
            let here = map.get("kind").and_then(Value::as_str) == Some("alias")
                && map.get("alias_id").and_then(Value::as_str) == Some(alias);
            here || map.values().any(|value| names(value, alias))
        }
        Value::Array(items) => items.iter().any(|item| names(item, alias)),
        _ => false,
    }
}

pub(crate) async fn usages(ctx: Ctx, user: Principal) -> Outcome {
    let alias = readable(&ctx, &user).await?.id;
    let rows: Vec<RuleRow> = sqlx::query_as(
        "SELECT id, name, output_mode, definition_json::text AS definition_json FROM oe_eac_rule \
         WHERE is_active IS TRUE AND tenant_id = $1",
    )
    .bind(user.id.as_str())
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut usages = Vec::new();
    for row in rows {
        if names(&stored(&row.definition_json)?, &alias) {
            usages.push(Usage { rule_id: row.id, rule_name: row.name, rule_output_mode: row.output_mode });
        }
    }
    let can_delete = usages.is_empty();
    Reply::json(&Usages { usages, can_delete })
}
