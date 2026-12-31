//! Assemblies: the caller's recipes with their components, the figures over them and the shipped
//! templates. Word search, tag filters and anything that computes stay in Python.

use std::collections::HashMap;

use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, State, Stop, ask, moment, num,
    num::{Num, Plain},
    stored::{Id, Record, Stored, failed},
};
use serde::{Serialize, Serializer};
use serde_json::{Value, json};
use sqlx::FromRow;

mod edit;
mod rules;
mod write;

#[must_use]
pub fn module() -> Module {
    let read = Access::Permission("assemblies.read");
    let one = Access::NoProject {
        permission: Some("assemblies.read"),
        reason: "the handler lets the owner of the assembly and an admin see it",
    };
    let shipped =
        Access::NoProject { permission: Some("assemblies.read"), reason: "the templates are the same for everybody" };
    let module = Module::new("assemblies")
        .get("list", "/api/v1/assemblies/", one, State::On, list)
        .reading(|ctx| Asked::read(ctx).map(drop))
        .get("stats", "/api/v1/assemblies/stats/", read, State::On, stats)
        .get("templates", "/api/v1/assemblies/templates/", read, State::On, templates)
        .reading(|ctx| category_page(ctx).map(drop))
        .get("template", "/api/v1/assemblies/templates/{template_id}", shipped, State::On, template)
        .get("assembly", "/api/v1/assemblies/{assembly_id}", one, State::On, assembly);
    edit::routes(write::routes(module))
}

/// An admin sees every assembly, everybody else their own.
fn owner(user: &Principal) -> Option<&str> {
    (user.role != "admin").then_some(user.id.as_str())
}

/// A number kept as text, as the answer's `float`. What Python would read otherwise is left to it.
fn number(text: &str) -> Result<f64, Stop> {
    let value = num::float_of(text)?.ok_or(Stop::Forward("a stored number Python reads itself"))?;
    num::sure(value)
}

/// A stored amount written as Python writes `format(Decimal(value or "0"), "f")`.
fn amount(text: &str) -> Result<Plain, Stop> {
    let text = if text.is_empty() { "0" } else { text };
    Num::read(text)?.map(Plain).ok_or(Stop::Forward("a stored amount Python reads itself"))
}

#[derive(FromRow)]
struct Row {
    id: Id,
    code: String,
    name: String,
    description: String,
    unit: String,
    category: String,
    classification: Stored<Record>,
    total_rate: String,
    currency: String,
    bid_factor: String,
    regional_factors: Stored<Record>,
    parameters: Stored<Vec<Value>>,
    is_template: bool,
    project_id: Option<Id>,
    owner_id: Option<Id>,
    is_active: bool,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Assembly {
    id: Id,
    code: String,
    name: String,
    description: String,
    unit: String,
    category: String,
    classification: Stored<Record>,
    total_rate: f64,
    currency: String,
    bid_factor: f64,
    regional_factors: Stored<Record>,
    parameters: [(); 0],
    is_template: bool,
    project_id: Option<Id>,
    owner_id: Option<Id>,
    is_active: bool,
    component_count: i64,
    usage_count: i64,
    tags: Vec<String>,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

impl Row {
    fn answer(self, component_count: i64, usage_count: i64) -> Result<Assembly, Stop> {
        // A parameter is rewritten by its schema, which stays in Python.
        if !self.parameters.0.is_empty() {
            return Err(Stop::Forward("an assembly with parameters"));
        }
        let tags = match self.metadata.0.get("tags") {
            None => Vec::new(),
            Some(tags) => serde_json::from_value(tags.clone()).map_err(|_| Stop::Forward("tags Python refuses"))?,
        };
        Ok(Assembly {
            total_rate: number(&self.total_rate)?,
            bid_factor: number(&self.bid_factor)?,
            id: self.id,
            code: self.code,
            name: self.name,
            description: self.description,
            unit: self.unit,
            category: self.category,
            classification: self.classification,
            currency: self.currency,
            regional_factors: self.regional_factors,
            parameters: [],
            is_template: self.is_template,
            project_id: self.project_id,
            owner_id: self.owner_id,
            is_active: self.is_active,
            component_count,
            usage_count,
            tags,
            metadata: self.metadata,
            created_at: self.created_at,
            updated_at: self.updated_at,
        })
    }
}

macro_rules! assembly_rows {
    ($rest:expr) => {
        concat!(
            "SELECT a.id, a.code, a.name, a.description, a.unit, a.category, ",
            "a.classification::text AS classification, a.total_rate, a.currency, a.bid_factor, ",
            "a.regional_factors::text AS regional_factors, a.parameters::text AS parameters, a.is_template, ",
            "a.project_id, a.owner_id, a.is_active, a.metadata::text AS metadata, ",
            moment!("a.created_at"),
            " AS created_at, ",
            moment!("a.updated_at"),
            " AS updated_at FROM oe_assemblies_assembly a WHERE ",
            $rest
        )
    };
}

/// $1 the owner, $2 the category, $3 the unit, $4 the project, $5 the template flag; each or nothing.
macro_rules! listed {
    () => {
        "a.is_active AND ($1::text IS NULL OR a.owner_id = $1) AND ($2::text IS NULL OR a.category = $2) \
         AND ($3::text IS NULL OR a.unit = $3) AND ($4::text IS NULL OR a.project_id = $4) \
         AND ($5::boolean IS NULL OR a.is_template = $5)"
    };
}

const LIST: &str = assembly_rows!(concat!(listed!(), " ORDER BY a.code LIMIT $6 OFFSET $7"));
const COUNT: &str = concat!("SELECT count(*) FROM oe_assemblies_assembly a WHERE ", listed!());
const ONE: &str = assembly_rows!("a.id = $1");

struct Asked<'a> {
    category: Option<&'a str>,
    unit: Option<&'a str>,
    project: Option<&'a str>,
    is_template: Option<bool>,
    page: PageQuery,
}

impl<'a> Asked<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        if ctx.query("q").is_some_and(|q| !q.is_empty()) || ctx.query("tag").is_some_and(|tag| !tag.is_empty()) {
            return Err(Stop::Forward("a word search or a tag filter is Python's"));
        }
        Ok(Self {
            category: ctx.query("category").filter(|text| !text.is_empty()),
            unit: ctx.query("unit").filter(|text| !text.is_empty()),
            project: ask::id(ctx, "project_id")?,
            is_template: ask::flag(ctx, "is_template")?,
            page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 500)?,
        })
    }
}

/// $1 the patterns, one for each assembly; $2 the owner of the project, or nothing for every position.
const USAGE: &str = "SELECT p.metadata->>'assembly_id' FROM oe_boq_position p WHERE p.source = 'assembly' \
    AND p.metadata::text ILIKE ANY($1)";
const OWN_USAGE: &str = "SELECT p.metadata->>'assembly_id' FROM oe_boq_position p \
    JOIN oe_boq_boq b ON b.id = p.boq_id JOIN oe_projects_project j ON j.id = b.project_id \
    WHERE p.source = 'assembly' AND p.metadata::text ILIKE ANY($1) AND j.owner_id = $2 AND j.status != 'archived'";

/// How many bill positions were made from each of the assemblies.
async fn usage(ctx: &Ctx, ids: &[&str], owner: Option<&str>) -> Result<HashMap<String, i64>, Stop> {
    let mut used = HashMap::new();
    if ids.is_empty() {
        return Ok(used);
    }
    let patterns: Vec<String> = ids.iter().map(|id| format!("%\"assembly_id\": \"{id}\"%")).collect();
    let query = sqlx::query_scalar(if owner.is_some() { OWN_USAGE } else { USAGE }).bind(patterns);
    let query = match owner {
        Some(owner) => query.bind(owner),
        None => query,
    };
    let found: Vec<Option<String>> = query.fetch_all(&ctx.pool).await.map_err(failed)?;
    for id in found.into_iter().flatten() {
        if ids.contains(&id.as_str()) {
            *used.entry(id).or_default() += 1;
        }
    }
    Ok(used)
}

#[derive(Serialize)]
struct Found<T> {
    items: Vec<T>,
    total: i64,
    limit: i64,
    offset: i64,
}

async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let asked = Asked::read(&ctx)?;
    let owner = owner(&user);
    let total: i64 = sqlx::query_scalar(COUNT)
        .bind(owner)
        .bind(asked.category)
        .bind(asked.unit)
        .bind(asked.project)
        .bind(asked.is_template)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let rows: Vec<Row> = sqlx::query_as(LIST)
        .bind(owner)
        .bind(asked.category)
        .bind(asked.unit)
        .bind(asked.project)
        .bind(asked.is_template)
        .bind(asked.page.limit)
        .bind(asked.page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let ids: Vec<&str> = rows.iter().map(|row| row.id.0.as_str()).collect();
    let used = usage(&ctx, &ids, owner).await?;
    let counted: Vec<(String, i64)> = sqlx::query_as(
        "SELECT assembly_id, count(*) FROM oe_assemblies_component WHERE assembly_id = ANY($1) GROUP BY assembly_id",
    )
    .bind(&ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let counted: HashMap<String, i64> = counted.into_iter().collect();
    let items = rows
        .into_iter()
        .map(|row| {
            let components = counted.get(&row.id.0).copied().unwrap_or(0);
            let uses = used.get(&row.id.0).copied().unwrap_or(0);
            row.answer(components, uses)
        })
        .collect::<Result<Vec<_>, _>>()?;
    Reply::json(&Found { items, total, limit: asked.page.limit, offset: asked.page.offset })
}

/// Keys in the order they were first met.
struct Counts(Vec<(String, i64)>);

impl Serialize for Counts {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.collect_map(self.0.iter().map(|(name, count)| (name, count)))
    }
}

#[derive(Serialize)]
struct Stats {
    total: i64,
    most_used: Vec<Value>,
    by_category: Counts,
}

async fn stats(ctx: Ctx, user: Principal) -> Outcome {
    let owner = owner(&user);
    let total: i64 = sqlx::query_scalar(COUNT)
        .bind(owner)
        .bind(None::<&str>)
        .bind(None::<&str>)
        .bind(None::<&str>)
        .bind(None::<bool>)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let rows: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT id, name, category FROM oe_assemblies_assembly WHERE is_active \
         AND ($1::text IS NULL OR owner_id = $1) ORDER BY code LIMIT 10000",
    )
    .bind(owner)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let ids: Vec<&str> = rows.iter().map(|row| row.0.as_str()).collect();
    let used = usage(&ctx, &ids, owner).await?;
    let mut by_category: Vec<(String, i64)> = Vec::new();
    let mut at: HashMap<&str, usize> = HashMap::new();
    let mut ranked: Vec<(&str, i64)> = Vec::new();
    for (id, name, category) in &rows {
        let category = if category.is_empty() { "uncategorized" } else { category.as_str() };
        let index = *at.entry(category).or_insert_with(|| {
            by_category.push((category.to_owned(), 0));
            by_category.len() - 1
        });
        by_category[index].1 += 1;
        if let Some(&uses) = used.get(id) {
            ranked.push((name, uses));
        }
    }
    // Stable, so that equals keep the order of their codes, as in Python.
    ranked.sort_by_key(|&(_, uses)| std::cmp::Reverse(uses));
    let most_used = ranked.iter().take(5).map(|(name, uses)| json!({"name": name, "usage_count": uses})).collect();
    Reply::json(&Stats { total, most_used, by_category: Counts(by_category) })
}

#[derive(FromRow)]
struct ComponentRow {
    id: Id,
    assembly_id: Id,
    cost_item_id: Option<Id>,
    catalog_resource_id: Option<Id>,
    description: String,
    resource_type: Option<String>,
    factor: String,
    quantity: String,
    quantity_formula: Option<String>,
    tax_code: Option<String>,
    tax_rate: Option<String>,
    tax_status: Option<String>,
    price_includes_tax: Option<bool>,
    input_tax_treatment: Option<String>,
    unit: String,
    unit_cost: String,
    total: String,
    sort_order: i32,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Component {
    id: Id,
    assembly_id: Id,
    cost_item_id: Option<Id>,
    catalog_resource_id: Option<Id>,
    description: String,
    resource_type: Option<String>,
    factor: f64,
    quantity: f64,
    quantity_formula: Option<String>,
    tax_code: Option<String>,
    tax_rate: Option<String>,
    tax_status: Option<String>,
    price_includes_tax: Option<bool>,
    input_tax_treatment: Option<String>,
    unit: String,
    unit_cost: Plain,
    total: Plain,
    sort_order: i32,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
}

impl ComponentRow {
    fn answer(self) -> Result<Component, Stop> {
        Ok(Component {
            factor: number(&self.factor)?,
            quantity: number(&self.quantity)?,
            unit_cost: amount(&self.unit_cost)?,
            total: amount(&self.total)?,
            id: self.id,
            assembly_id: self.assembly_id,
            cost_item_id: self.cost_item_id,
            catalog_resource_id: self.catalog_resource_id,
            description: self.description,
            resource_type: self.resource_type,
            quantity_formula: self.quantity_formula,
            tax_code: self.tax_code,
            tax_rate: self.tax_rate,
            tax_status: self.tax_status,
            price_includes_tax: self.price_includes_tax,
            input_tax_treatment: self.input_tax_treatment,
            unit: self.unit,
            sort_order: self.sort_order,
            metadata: self.metadata,
            created_at: self.created_at,
            updated_at: self.updated_at,
        })
    }
}

const COMPONENTS: &str = concat!(
    "SELECT c.id, c.assembly_id, c.cost_item_id, c.catalog_resource_id, c.description, c.resource_type, ",
    "c.factor, c.quantity, c.quantity_formula, c.tax_code, c.tax_rate, c.tax_status, c.price_includes_tax, ",
    "c.input_tax_treatment, c.unit, c.unit_cost, c.total, c.sort_order, c.metadata::text AS metadata, ",
    moment!("c.created_at"),
    " AS created_at, ",
    moment!("c.updated_at"),
    " AS updated_at FROM oe_assemblies_component c WHERE c.assembly_id = $1 ORDER BY c.sort_order"
);

#[derive(Serialize)]
struct Detail {
    #[serde(flatten)]
    assembly: Assembly,
    components: Vec<Component>,
    computed_total: f64,
}

async fn assembly(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Row> =
        sqlx::query_as(ONE).bind(ctx.id("assembly_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    // Unknown and somebody else's are refused alike, in Python's words.
    let row = row
        .filter(|row| owner(&user).is_none_or(|me| row.owner_id.as_ref().is_some_and(|id| id.0 == me)))
        .ok_or(Stop::Forward("Python words this refusal"))?;
    let components: Vec<ComponentRow> =
        sqlx::query_as(COMPONENTS).bind(&row.id.0).fetch_all(&ctx.pool).await.map_err(failed)?;
    let components = components.into_iter().map(ComponentRow::answer).collect::<Result<Vec<_>, _>>()?;
    // The single read counts neither components nor uses.
    let assembly = row.answer(0, 0)?;
    let computed_total = assembly.total_rate;
    Reply::json(&Detail { assembly, components, computed_total })
}

#[derive(Serialize, FromRow)]
struct Template {
    id: Id,
    name: String,
    name_translations: Stored<Record>,
    category: String,
    unit: String,
    components: Stored<Vec<Record>>,
    classification: Stored<Record>,
    tags: Stored<Vec<String>>,
    is_builtin: bool,
    #[sqlx(skip)]
    component_count: usize,
    created_at: String,
    updated_at: String,
}

impl Template {
    fn counted(mut self) -> Self {
        self.component_count = self.components.0.len();
        self
    }
}

macro_rules! template_rows {
    ($rest:expr) => {
        concat!(
            "SELECT t.id, t.name, t.name_translations::text AS name_translations, t.category, t.unit, ",
            "t.components::text AS components, t.classification::text AS classification, t.tags::text AS tags, ",
            "t.is_builtin, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at FROM oe_assemblies_template t ",
            $rest
        )
    };
}

const TEMPLATES: &str =
    template_rows!("WHERE ($1::text IS NULL OR t.category = $1) ORDER BY t.category, t.name LIMIT $2 OFFSET $3");
const TEMPLATE: &str = template_rows!("WHERE t.id = $1");

fn category_page(ctx: &Ctx) -> Result<(Option<&str>, PageQuery), Stop> {
    let searched = ["q", "tag", "din276", "masterformat"]
        .into_iter()
        .any(|name| ctx.query(name).is_some_and(|text| !text.is_empty()));
    if searched {
        return Err(Stop::Forward("a search of the templates is Python's"));
    }
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 500)?;
    Ok((ctx.query("category").filter(|text| !text.is_empty()), page))
}

async fn templates(ctx: Ctx, _: Principal) -> Outcome {
    let (category, page) = category_page(&ctx)?;
    let total: i64 =
        sqlx::query_scalar("SELECT count(*) FROM oe_assemblies_template WHERE ($1::text IS NULL OR category = $1)")
            .bind(category)
            .fetch_one(&ctx.pool)
            .await
            .map_err(failed)?;
    let rows: Vec<Template> = sqlx::query_as(TEMPLATES)
        .bind(category)
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let items = rows.into_iter().map(Template::counted).collect();
    Reply::json(&Found { items, total, limit: page.limit, offset: page.offset })
}

async fn template(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<Template> =
        sqlx::query_as(TEMPLATE).bind(ctx.id("template_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("Python translates this refusal"))?.counted())
}
