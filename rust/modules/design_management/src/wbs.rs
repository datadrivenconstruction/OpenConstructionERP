//! The one breakdown tree of a project: its rules, who points at a node, and the changes to it.
//! Every refusal is left to Python, which words it.

use std::collections::{HashMap, HashSet, VecDeque};

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule, State,
    Stop, Written,
    body::{Field, id, one_of, stripped, whole},
    json::dumps,
    new_id,
    stored::failed,
};
use serde::{Serialize, Serializer, ser::SerializeMap};
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

const REFUSED: Stop = Stop::Forward("Python refuses in its own words");
const KINDS: [&str; 5] = ["location", "system", "package", "phase", "cost"];

pub(crate) fn routes(module: Module) -> Module {
    let of_project = |permission| Access::Project { permission: Some(permission), rule: Rule::Shared };
    let (read, edit) = (of_project("design.read"), of_project("design.edit"));
    macro_rules! path {
        ($tail:literal) => {
            concat!("/api/v1/design-management/projects/{project_id}/", $tail)
        };
    }
    module
        .get("wbs_tree", path!("wbs"), read, State::On, tree)
        .get("wbs_unresolved", path!("wbs/unresolved"), read, State::On, unresolved)
        .write_body("wbs_create", Method::POST, path!("wbs"), edit, State::On, create)
        .write_body("wbs_patch", Method::PATCH, path!("wbs/{node_id}"), edit, State::On, patch)
        .write_body(
            "wbs_renumber_preview",
            Method::POST,
            path!("wbs/{node_id}/renumber-preview"),
            read,
            State::On,
            renumber_preview,
        )
        .write("wbs_delete", Method::DELETE, path!("wbs/{node_id}"), edit, State::On, delete)
}

#[derive(FromRow, Clone)]
struct Node {
    id: String,
    parent_id: Option<String>,
    code: String,
    name: String,
    level: i32,
    sort_order: i32,
    metadata: Option<String>,
}

macro_rules! nodes {
    ($tail:literal) => {
        concat!(
            "SELECT id::text AS id, parent_id::text AS parent_id, code, name, level, sort_order, \
             metadata::text AS metadata FROM oe_projects_wbs WHERE project_id = $1 ",
            $tail
        )
    };
}

const ORDERED: &str = nodes!("ORDER BY level, sort_order, code");

async fn load(db: &mut PgConnection, project: &str) -> Result<Vec<Node>, Stop> {
    sqlx::query_as(ORDERED).bind(project).fetch_all(db).await.map_err(failed)
}

fn meta(node: &Node) -> Result<Map<String, Value>, Stop> {
    match node.metadata.as_deref().and_then(|text| serde_json::from_str::<Value>(text).ok()) {
        Some(Value::Object(map)) => Ok(map),
        None | Some(Value::Null) => Ok(Map::new()),
        Some(_) => Err(Stop::Forward("a stored value of another shape")),
    }
}

/// `bool()` of Python.
fn truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(flag)) => *flag,
        Some(Value::String(text)) => !text.is_empty(),
        Some(Value::Number(number)) => number.as_f64() != Some(0.0),
        Some(Value::Array(items)) => !items.is_empty(),
        Some(Value::Object(map)) => !map.is_empty(),
    }
}

/// `str.casefold` for what codes are made of.
fn fold(text: &str) -> String {
    text.to_lowercase().replace('ß', "ss").replace('ς', "σ")
}

fn key(code: &str) -> String {
    fold(code.trim())
}

/// Every node below one, parents before children.
fn below<'a>(nodes: &'a [Node], top: &str) -> Vec<&'a Node> {
    let mut children: HashMap<&str, Vec<&Node>> = HashMap::new();
    for node in nodes {
        if let Some(parent) = &node.parent_id {
            children.entry(parent).or_default().push(node);
        }
    }
    let mut queue: VecDeque<&Node> = children.get(top).into_iter().flatten().copied().collect();
    let (mut out, mut seen) = (Vec::new(), HashSet::new());
    while let Some(node) = queue.pop_front() {
        if seen.insert(node.id.as_str()) {
            queue.extend(children.get(node.id.as_str()).into_iter().flatten().copied());
            out.push(node);
        }
    }
    out
}

struct Settings {
    hierarchical: bool,
    separator: String,
}

async fn settings(db: &mut PgConnection, project: &str) -> Result<Settings, Stop> {
    let found: Option<(bool, String)> =
        sqlx::query_as("SELECT hierarchical_codes, wbs_separator FROM oe_design_setup WHERE project_id = $1")
            .bind(project)
            .fetch_optional(db)
            .await
            .map_err(failed)?;
    let (hierarchical, separator) = found.unwrap_or_else(|| (true, ".".to_owned()));
    Ok(Settings { hierarchical, separator })
}

/// Rules 1-3 for a new or moved node.
fn check(nodes: &[Node], code: &str, parent: Option<&str>, own: Option<&str>, settings: &Settings) -> Result<(), Stop> {
    let taken = nodes.iter().any(|node| Some(node.id.as_str()) != own && key(&node.code) == key(code));
    if code.trim().is_empty() || taken {
        return Err(REFUSED);
    }
    let Some(parent) = parent else { return Ok(()) };
    let parent = nodes.iter().find(|node| node.id == parent).ok_or(REFUSED)?;
    if truthy(meta(parent)?.get("closed")) {
        return Err(REFUSED);
    }
    if let Some(own) = own
        && (parent.id == own || below(nodes, own).iter().any(|node| node.id == parent.id))
    {
        return Err(REFUSED);
    }
    let prefix = format!("{}{}", parent.code, settings.separator);
    if settings.hierarchical && !(code.starts_with(&prefix) && code.len() > prefix.len()) {
        return Err(REFUSED);
    }
    Ok(())
}

/// The new codes of a node and its subtree, only where they change, in the order of the tree walk.
fn plan(nodes: &[Node], top: &str, new: &str, separator: &str) -> Result<Vec<(String, String, String)>, Stop> {
    let node = nodes.iter().find(|node| node.id == top).ok_or(REFUSED)?;
    let old = &node.code;
    let prefix = format!("{old}{separator}");
    let mut planned = vec![(node, new.to_owned())];
    for child in below(nodes, top) {
        if child.code.starts_with(&prefix) {
            planned.push((child, format!("{new}{}", &child.code[old.len()..])));
        }
    }
    let inside: HashSet<&str> = planned.iter().map(|(node, _)| node.id.as_str()).collect();
    let outside: HashSet<String> =
        nodes.iter().filter(|node| !inside.contains(node.id.as_str())).map(|node| key(&node.code)).collect();
    let mut seen = HashSet::new();
    for (_, code) in &planned {
        if outside.contains(&key(code)) || !seen.insert(key(code)) {
            return Err(REFUSED);
        }
    }
    Ok(planned
        .into_iter()
        .filter(|(node, code)| node.code != *code)
        .map(|(node, code)| (node.id.clone(), node.code.clone(), code))
        .collect())
}

#[derive(FromRow)]
struct Reference {
    row_id: String,
    value: Option<String>,
}

struct Pointer {
    module: &'static str,
    table: &'static str,
    row_id: String,
    value: String,
}

/// `REFERENCE_COLUMNS`: module, table, column and how its rows reach the project.
const COLUMNS: [(&str, &str, &str, &str); 11] = [
    ("boq", "oe_boq_position", "wbs_id", "JOIN oe_boq_boq p ON p.id = t.boq_id WHERE p.project_id = $1"),
    (
        "finance",
        "oe_finance_invoice_item",
        "wbs_id",
        "JOIN oe_finance_invoice p ON p.id = t.invoice_id WHERE p.project_id = $1",
    ),
    ("finance", "oe_finance_budget", "wbs_id", "WHERE t.project_id = $1"),
    (
        "procurement",
        "oe_procurement_po_item",
        "wbs_id",
        "JOIN oe_procurement_po p ON p.id = t.po_id WHERE p.project_id = $1",
    ),
    (
        "fieldreports",
        "oe_fieldreports_workforce",
        "wbs_id",
        "JOIN oe_fieldreports_report p ON p.id = t.field_report_id WHERE p.project_id = $1",
    ),
    ("inspections", "oe_inspections_inspection", "wbs_id", "WHERE t.project_id = $1"),
    ("cvr", "oe_cvr_line", "wbs_id", "JOIN oe_cvr_report p ON p.id = t.report_id WHERE p.project_id = $1"),
    (
        "field_time",
        "oe_field_time_line",
        "wbs",
        "JOIN oe_field_time_timesheet p ON p.id = t.timesheet_id WHERE p.project_id = $1",
    ),
    (
        "schedule",
        "oe_schedule_activity",
        "wbs_code",
        "JOIN oe_schedule_schedule p ON p.id = t.schedule_id WHERE p.project_id = $1",
    ),
    ("design_management", "oe_design_drawing", "wbs_node_id", "WHERE t.project_id = $1"),
    ("design_management", "oe_design_deliverable", "wbs_node_id", "WHERE t.project_id = $1"),
];

const LISTS: [(&str, &str); 2] = [("oe_design_role", "responsible_wbs_ids"), ("oe_design_dist_rule", "wbs_node_ids")];

async fn references(db: &mut PgConnection, project: &str) -> Result<Vec<Pointer>, Stop> {
    let mut out = Vec::new();
    for (module, table, column, scope) in COLUMNS {
        let there: bool =
            sqlx::query_scalar("SELECT to_regclass($1) IS NOT NULL").bind(table).fetch_one(&mut *db).await?;
        if !there {
            continue;
        }
        let sql = format!(
            "SELECT t.id::text AS row_id, t.{column}::text AS value FROM {table} t {scope} AND t.{column} IS NOT NULL"
        );
        // Every part of the statement is a constant of this file.
        let rows: Vec<Reference> =
            sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(project).fetch_all(&mut *db).await.map_err(failed)?;
        for row in rows {
            let value = row.value.unwrap_or_default().trim().to_owned();
            if !value.is_empty() {
                out.push(Pointer { module, table, row_id: row.row_id, value });
            }
        }
    }
    for (table, column) in LISTS {
        let sql = format!("SELECT id::text AS row_id, {column}::text AS value FROM {table} WHERE project_id = $1");
        let rows: Vec<Reference> =
            sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(project).fetch_all(&mut *db).await.map_err(failed)?;
        for row in rows {
            let items = match row.value.as_deref().map(serde_json::from_str::<Value>) {
                None | Some(Ok(Value::Null)) => Vec::new(),
                Some(Ok(Value::Array(items))) => items,
                _ => return Err(Stop::Forward("a stored list of another shape")),
            };
            for item in items {
                match item {
                    Value::String(value) if value.is_empty() => {}
                    Value::String(value) => {
                        out.push(Pointer { module: "design_management", table, row_id: row.row_id.clone(), value });
                    }
                    _ => return Err(Stop::Forward("a stored reference that is no text")),
                }
            }
        }
    }
    Ok(out)
}

/// A node for an id or a code; of two nodes with one code the later one.
struct Index<'a> {
    ids: HashMap<String, &'a str>,
    codes: HashMap<String, &'a str>,
}

impl<'a> Index<'a> {
    fn new(nodes: &'a [Node]) -> Self {
        Self {
            ids: nodes.iter().map(|node| (node.id.to_lowercase(), node.id.as_str())).collect(),
            codes: nodes.iter().map(|node| (key(&node.code), node.id.as_str())).collect(),
        }
    }

    fn resolve(&self, value: &str) -> Option<&'a str> {
        let value = value.trim();
        self.ids.get(&value.to_lowercase()).or_else(|| self.codes.get(&fold(value))).copied()
    }
}

/// A JSON object whose keys stay in the order given.
struct Ordered<T>(Vec<(String, T)>);

impl<T: Serialize> Serialize for Ordered<T> {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut map = serializer.serialize_map(Some(self.0.len()))?;
        for (name, value) in &self.0 {
            map.serialize_entry(name, value)?;
        }
        map.end()
    }
}

#[derive(Serialize)]
struct Shown {
    id: String,
    parent_id: Option<String>,
    code: String,
    name: String,
    level: i32,
    sort_order: i32,
    kind: Value,
    discipline: Value,
    closed: bool,
    duplicate_code: bool,
    references: Ordered<usize>,
}

fn shown(node: &Node, references: Vec<(String, usize)>, duplicate_code: bool) -> Result<Shown, Stop> {
    let mut meta = meta(node)?;
    let closed = truthy(meta.get("closed"));
    Ok(Shown {
        id: node.id.clone(),
        parent_id: node.parent_id.clone(),
        code: node.code.clone(),
        name: node.name.clone(),
        level: node.level,
        sort_order: node.sort_order,
        kind: meta.remove("kind").unwrap_or_default(),
        discipline: meta.remove("discipline").unwrap_or_default(),
        closed,
        duplicate_code,
        references: Ordered(references),
    })
}

#[derive(Serialize)]
struct Tree {
    items: Vec<Shown>,
    total: usize,
    offset: usize,
    limit: usize,
    duplicates: Ordered<Vec<String>>,
}

async fn tree(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let mut db = ctx.pool.acquire().await?;
    let nodes = load(&mut db, project).await?;
    let mut counts: HashMap<&str, Vec<(String, usize)>> = HashMap::new();
    let index = Index::new(&nodes);
    for pointer in references(&mut db, project).await? {
        let Some(node) = index.resolve(&pointer.value) else { continue };
        let modules = counts.entry(node).or_default();
        match modules.iter_mut().find(|(module, _)| module == pointer.module) {
            Some((_, count)) => *count += 1,
            None => modules.push((pointer.module.to_owned(), 1)),
        }
    }
    let mut groups: Vec<(String, String, Vec<String>)> = Vec::new();
    for node in &nodes {
        let folded = key(&node.code);
        match groups.iter_mut().find(|(known, ..)| *known == folded) {
            Some((.., ids)) => ids.push(node.id.clone()),
            None => groups.push((folded, node.code.clone(), vec![node.id.clone()])),
        }
    }
    groups.retain(|(.., ids)| ids.len() > 1);
    let duplicate: HashSet<&String> = groups.iter().flat_map(|(.., ids)| ids).collect();
    let mut items = Vec::with_capacity(nodes.len());
    for node in &nodes {
        let references = counts.remove(node.id.as_str()).unwrap_or_default();
        items.push(shown(node, references, duplicate.contains(&node.id))?);
    }
    let total = items.len();
    let duplicates = Ordered(groups.into_iter().map(|(_, code, ids)| (code, ids)).collect());
    Reply::json(&Tree { items, total, offset: 0, limit: total, duplicates })
}

#[derive(Serialize)]
struct Unresolved {
    module: &'static str,
    table: &'static str,
    row_id: String,
    value: String,
}

async fn unresolved(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let mut db = ctx.pool.acquire().await?;
    let nodes = load(&mut db, project).await?;
    let index = Index::new(&nodes);
    let items: Vec<Unresolved> = references(&mut db, project)
        .await?
        .into_iter()
        .filter(|pointer| index.resolve(&pointer.value).is_none())
        .map(|Pointer { module, table, row_id, value }| Unresolved { module, table, row_id, value })
        .collect();
    super::page(items)
}

/// The lock of every write of the tree of one project.
async fn lock(change: &mut Change, project: &str) -> Result<(), Stop> {
    sqlx::query("SELECT id FROM oe_projects_project WHERE id = $1 FOR UPDATE")
        .bind(project)
        .execute(change.db())
        .await
        .map_err(failed)?;
    Ok(())
}

async fn node(change: &mut Change, project: &str, id: &str) -> Result<Node, Stop> {
    let found: Option<Node> = sqlx::query_as(nodes!("AND id = $2 FOR UPDATE"))
        .bind(project)
        .bind(id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    found.ok_or(REFUSED)
}

fn written(change: Change, reply: Reply, id: &str, action: &'static str, metadata: Value) -> Written {
    let metadata = match metadata {
        Value::Object(map) => map,
        _ => Map::new(),
    };
    let history = History::Rows(vec![Activity {
        entity_type: "projects_wbs",
        entity_id: id.to_owned(),
        action,
        module: None,
        metadata,
    }]);
    change.done(reply, history, Events::Silent("Python publishes none"))
}

/// A field that may be left out but never sent as `null`.
fn kept<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field.sent() {
        Some(None) => Err(REFUSED),
        sent => Ok(sent.flatten()),
    }
}

/// `WbsCreate`, which forbids fields it does not know.
struct New {
    code: String,
    name: Option<String>,
    parent: Option<String>,
    kind: Option<String>,
    discipline: Option<String>,
    wbs_type: Option<String>,
    order: i32,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["code", "name", "parent_id", "kind", "discipline", "wbs_type", "sort_order"])?;
        let order = kept(fields.get("sort_order", whole(i32::MIN.into(), i32::MAX.into()))?)?.unwrap_or_default();
        Ok(Self {
            code: fields.get("code", stripped(1, 50))?.required()?,
            name: kept(fields.get("name", stripped(0, 255))?)?,
            parent: fields.get("parent_id", id)?.optional(),
            kind: kept(fields.get("kind", one_of(&KINDS))?)?,
            discipline: fields.get("discipline", stripped(0, 20))?.optional(),
            wbs_type: kept(fields.get("wbs_type", stripped(0, 50))?)?,
            order: i32::try_from(order).map_err(|_| REFUSED)?,
        })
    }
}

async fn create(ctx: Ctx, _: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    lock(&mut change, project).await?;
    let nodes = load(change.db(), project).await?;
    let settings = settings(change.db(), project).await?;
    let code = new.code.trim().to_owned();
    check(&nodes, &code, new.parent.as_deref(), None, &settings)?;
    let level = new
        .parent
        .as_deref()
        .and_then(|parent| nodes.iter().find(|node| node.id == parent))
        .map_or(0, |parent| parent.level + 1);
    let mut metadata = Map::new();
    let kind = new.kind.filter(|kind| !kind.is_empty()).unwrap_or_else(|| "package".to_owned());
    metadata.insert("kind".to_owned(), Value::from(kind));
    if let Some(discipline) = new.discipline.filter(|text| !text.is_empty()) {
        metadata.insert("discipline".to_owned(), Value::from(discipline));
    }
    let node = Node {
        id: new_id(),
        parent_id: new.parent,
        name: new.name.filter(|name| !name.is_empty()).unwrap_or_else(|| code.clone()),
        code,
        level,
        sort_order: new.order,
        metadata: Some(dumps(&Value::Object(metadata))),
    };
    sqlx::query(
        "INSERT INTO oe_projects_wbs (id, created_at, updated_at, project_id, parent_id, code, name, level, \
         sort_order, wbs_type, metadata) SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9::text::json \
         FROM clock_timestamp() t",
    )
    .bind(&node.id)
    .bind(project)
    .bind(&node.parent_id)
    .bind(&node.code)
    .bind(&node.name)
    .bind(node.level)
    .bind(node.sort_order)
    .bind(new.wbs_type.filter(|text| !text.is_empty()).unwrap_or_else(|| "cost".to_owned()))
    .bind(&node.metadata)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&shown(&node, Vec::new(), false)?)?.created();
    Ok(written(change, reply, &node.id, "created", json!({"code": node.code})))
}

/// `WbsPatch`. A parent and a discipline may be sent as `null`, the rest may not.
struct Patch {
    code: Option<String>,
    name: Option<String>,
    parent: Option<Option<String>>,
    kind: Option<String>,
    discipline: Option<Option<String>>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["code", "name", "parent_id", "kind", "discipline"])?;
        Ok(Self {
            code: kept(fields.get("code", stripped(1, 50))?)?,
            name: kept(fields.get("name", stripped(0, 255))?)?,
            parent: fields.get("parent_id", id)?.sent(),
            kind: kept(fields.get("kind", one_of(&KINDS))?)?,
            discipline: fields.get("discipline", stripped(0, 20))?.sent(),
        })
    }
}

async fn patch(ctx: Ctx, _: Principal, new: Patch, mut change: Change) -> Result<Written, Stop> {
    let (project, target) = (ctx.project()?, ctx.id("node_id")?);
    lock(&mut change, project).await?;
    let row = node(&mut change, project, target).await?;
    let stored = load(change.db(), project).await?;
    let settings = settings(change.db(), project).await?;
    let parent = new.parent.unwrap_or_else(|| row.parent_id.clone());
    let code = new.code.filter(|code| !code.is_empty()).unwrap_or_else(|| row.code.clone()).trim().to_owned();
    check(&stored, &code, parent.as_deref(), Some(&row.id), &settings)?;
    let renumbered = if code == row.code { Vec::new() } else { plan(&stored, &row.id, &code, &settings.separator)? };
    let mut nodes: HashMap<&str, Node> = stored.iter().map(|node| (node.id.as_str(), node.clone())).collect();
    for (id, _, code) in &renumbered {
        nodes.get_mut(id.as_str()).ok_or(REFUSED)?.code.clone_from(code);
    }
    if parent != row.parent_id {
        let level = parent.as_deref().and_then(|parent| nodes.get(parent)).map_or(0, |parent| parent.level + 1);
        let delta = level - row.level;
        for child in below(&stored, &row.id) {
            nodes.get_mut(child.id.as_str()).ok_or(REFUSED)?.level += delta;
        }
        let moved = nodes.get_mut(row.id.as_str()).ok_or(REFUSED)?;
        moved.parent_id = parent;
        moved.level += delta;
    }
    let before = meta(&row)?;
    let mut metadata = before.clone();
    if let Some(kind) = new.kind {
        metadata.insert("kind".to_owned(), Value::from(kind));
    }
    if let Some(discipline) = new.discipline {
        metadata.insert("discipline".to_owned(), discipline.map_or(Value::Null, Value::from));
    }
    let patched = nodes.get_mut(row.id.as_str()).ok_or(REFUSED)?;
    if metadata != before {
        patched.metadata = Some(dumps(&Value::Object(metadata)));
    }
    if let Some(name) = new.name {
        patched.name = name;
    }
    for old in &stored {
        let now = &nodes[old.id.as_str()];
        let same = old.code == now.code
            && old.name == now.name
            && old.level == now.level
            && old.parent_id == now.parent_id
            && old.metadata == now.metadata;
        if same {
            continue;
        }
        sqlx::query(
            "UPDATE oe_projects_wbs SET code = $2, name = $3, level = $4, parent_id = $5, \
             metadata = $6::text::json, updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(&now.id)
        .bind(&now.code)
        .bind(&now.name)
        .bind(now.level)
        .bind(&now.parent_id)
        .bind(&now.metadata)
        .execute(change.db())
        .await?;
    }
    let reply = Reply::json(&shown(&nodes[row.id.as_str()], Vec::new(), false)?)?;
    Ok(written(change, reply, &row.id, "updated", json!({"renumbered": renumbered.len()})))
}

/// `RenumberPreview`.
struct Renumber(String);

impl Input for Renumber {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["code"])?;
        Ok(Self(fields.get("code", stripped(1, 50))?.required()?))
    }
}

#[derive(Serialize)]
struct Step {
    id: String,
    old: String,
    new: String,
}

async fn renumber_preview(ctx: Ctx, _: Principal, new: Renumber, mut change: Change) -> Result<Written, Stop> {
    let (project, target) = (ctx.project()?, ctx.id("node_id")?);
    let row = node(&mut change, project, target).await?;
    let nodes = load(change.db(), project).await?;
    let settings = settings(change.db(), project).await?;
    let items: Vec<Step> = plan(&nodes, &row.id, &new.0, &settings.separator)?
        .into_iter()
        .map(|(id, old, new)| Step { id, old, new })
        .collect();
    let reply = super::page(items)?;
    Ok(change.done(reply, History::Silent("a preview changes nothing"), Events::Silent("Python publishes none")))
}

async fn delete(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let (project, target) = (ctx.project()?, ctx.id("node_id")?);
    lock(&mut change, project).await?;
    let row = node(&mut change, project, target).await?;
    let nodes = load(change.db(), project).await?;
    let mut subtree: HashSet<&str> = below(&nodes, &row.id).iter().map(|node| node.id.as_str()).collect();
    subtree.insert(&row.id);
    let index = Index::new(&nodes);
    let referenced = references(change.db(), project)
        .await?
        .iter()
        .any(|pointer| index.resolve(&pointer.value).is_some_and(|node| subtree.contains(node)));
    if referenced {
        return Err(REFUSED);
    }
    // The relationship of Python removes the whole subtree with the node.
    sqlx::query(
        "WITH RECURSIVE below AS (SELECT id FROM oe_projects_wbs WHERE id = $1 UNION \
         SELECT w.id FROM oe_projects_wbs w JOIN below b ON w.parent_id = b.id) \
         DELETE FROM oe_projects_wbs WHERE id IN (SELECT id FROM below)",
    )
    .bind(&row.id)
    .execute(change.db())
    .await?;
    Ok(written(change, Reply::empty(), &row.id, "deleted", Value::Null))
}
