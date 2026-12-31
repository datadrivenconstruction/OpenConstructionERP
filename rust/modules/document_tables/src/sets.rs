//! Table sets: the list of a project, one set with its tables, and what the rules find in it.

use http::StatusCode;
use oe_core::{
    Ctx, Fail, Found, Outcome, Principal, Refusal, Reply, Rule, RuleSet, Severity, Stop, Texts, ask, moment,
    num::Num,
    projects,
    stored::{Id, Record, Shape, Stored, failed},
};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sqlx::{FromRow, PgExecutor};

/// Python loads this many, whatever page is asked for.
const LOADED: i64 = 100;
/// How many cells of one table a rule names.
const LISTED: usize = 50;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Column {
    pub key: String,
    pub header: String,
    #[serde(default = "plain_text")]
    pub kind: String,
    #[serde(default)]
    pub decimal_mark: Option<String>,
}

fn plain_text() -> String {
    "text".to_owned()
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Row {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub cells: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Table {
    pub index: i64,
    #[serde(default)]
    pub page: Option<i64>,
    #[serde(default)]
    pub sheet: Option<String>,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub columns: Vec<Column>,
    #[serde(default)]
    pub rows: Vec<Row>,
    #[serde(default)]
    pub warnings: Vec<String>,
}

/// A stored table of another shape is read by Python.
impl Shape for Table {
    fn read(value: Value) -> Option<Self> {
        serde_json::from_value(value).ok()
    }
}

/// A number of a table.
#[derive(Serialize)]
#[serde(transparent)]
struct Index(i64);

impl Shape for Index {
    fn read(value: Value) -> Option<Self> {
        value.as_i64().map(Self)
    }
}

#[derive(FromRow, Serialize)]
pub struct Set {
    id: Id,
    project_id: Id,
    source_kind: String,
    source_id: String,
    source_name: String,
    source_format: String,
    source_version: Option<i32>,
    status: String,
    decimal_hint: Option<String>,
    tables: Stored<Vec<Table>>,
    selected: Stored<Vec<Index>>,
    current_tables: Stored<Vec<Table>>,
    info: Stored<Record>,
    schedule_document_id: Option<Id>,
    schedule_version: i32,
    created_at: String,
    updated_at: String,
}

const ONE: &str = concat!(
    "SELECT t.id, t.project_id, t.source_kind, t.source_id, t.source_name, t.source_format, t.source_version, ",
    "t.status, t.decimal_hint, t.tables::text AS tables, t.selected::text AS selected, ",
    "t.current_tables::text AS current_tables, t.info::text AS info, t.schedule_document_id, t.schedule_version, ",
    moment!("t.created_at"),
    " AS created_at, ",
    moment!("t.updated_at"),
    " AS updated_at FROM oe_document_tables_set t WHERE t.id = $1"
);

pub async fn one<'e>(id: &str, db: impl PgExecutor<'e>) -> Result<Option<Set>, Stop> {
    sqlx::query_as(ONE).bind(id).fetch_optional(db).await.map_err(failed)
}

async fn owned(ctx: &Ctx, user: &Principal) -> Result<Set, Stop> {
    let id = ctx.id("set_id")?;
    // The project first: the tables of a set that is refused are not read.
    let project: Option<String> = sqlx::query_scalar("SELECT project_id FROM oe_document_tables_set WHERE id = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await?;
    let missing = || Refusal::new(StatusCode::NOT_FOUND, "Table set not found");
    projects::check(&ctx.pool, &project.ok_or_else(missing)?, user, Rule::Shared).await?;
    Ok(one(id, &ctx.pool).await?.ok_or_else(missing)?)
}

pub async fn get_set(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&owned(&ctx, &user).await?)
}

pub struct Asked<'a> {
    source: Option<&'a str>,
    schedule: Option<&'a str>,
    offset: i64,
    limit: i64,
}

impl<'a> Asked<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            source: ask::text(ctx, "source_id", 0, 64)?.filter(|source| !source.is_empty()),
            schedule: ask::id(ctx, "schedule_document_id")?,
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 500)?.unwrap_or(500),
        })
    }
}

#[derive(FromRow, Serialize)]
struct Summary {
    id: Id,
    source_kind: String,
    source_id: String,
    source_name: String,
    source_format: String,
    source_version: Option<i32>,
    status: String,
    table_count: i32,
    schedule_document_id: Option<Id>,
    schedule_version: i32,
    created_at: String,
}

#[derive(Serialize)]
struct Listed {
    items: Vec<Summary>,
    total: usize,
    offset: i64,
    limit: i64,
}

pub async fn list_sets(ctx: Ctx, _user: Principal) -> Outcome {
    let asked = Asked::read(&ctx)?;
    // Anything but a list has no count here, and the row is left to Python.
    let rows: Vec<Summary> = sqlx::query_as(concat!(
        "SELECT t.id, t.source_kind, t.source_id, t.source_name, t.source_format, t.source_version, t.status, ",
        "CASE WHEN json_typeof(t.tables::json) = 'array' THEN json_array_length(t.tables::json) END AS table_count, ",
        "t.schedule_document_id, t.schedule_version, ",
        moment!("t.created_at"),
        " AS created_at FROM oe_document_tables_set t WHERE t.project_id = $1 ",
        "AND ($2::text IS NULL OR t.source_id = $2) AND ($3::text IS NULL OR t.schedule_document_id = $3) ",
        "ORDER BY t.created_at DESC LIMIT $4"
    ))
    .bind(ctx.project()?)
    .bind(asked.source)
    .bind(asked.schedule)
    .bind(LOADED)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let total = rows.len();
    let skipped = usize::try_from(asked.offset).unwrap_or(usize::MAX);
    let taken = usize::try_from(asked.limit).unwrap_or(0);
    let items = rows.into_iter().skip(skipped).take(taken).collect();
    Reply::json(&Listed { items, total, offset: asked.offset, limit: asked.limit })
}

/// What the rules look at, and the words of the reader for what they find.
struct Subject {
    tables: Vec<Table>,
    words: Texts,
}

static RULES: RuleSet<Subject> = RuleSet {
    name: "document_tables",
    checks: &[
        ("document_tables.table_not_empty", table_not_empty),
        ("document_tables.numeric_columns", numeric_columns),
        ("document_tables.header_detected", header_detected),
    ],
};

impl Table {
    fn label(&self) -> String {
        let sheet = self.sheet.as_deref().filter(|sheet| !sheet.is_empty());
        let named = if self.title.is_empty() { sheet } else { Some(self.title.as_str()) };
        named.map_or_else(|| format!("#{}", self.index.saturating_add(1)), str::to_owned)
    }

    fn element(&self) -> String {
        format!("table:{}", self.index)
    }
}

fn table_not_empty(subject: &Subject) -> Found {
    if subject.tables.is_empty() {
        let message = subject.words.say("document_tables.rules.no_tables", &[])?;
        return Ok(vec![Fail::said(message, "table:none")]);
    }
    let mut found = Vec::new();
    for table in &subject.tables {
        if table.columns.is_empty() || table.rows.is_empty() {
            let label = table.label();
            let message = subject.words.say("document_tables.rules.empty_fail", &[("table", label.as_str())])?;
            found.push(Fail::said(message, &table.element()));
        }
    }
    Ok(found)
}

fn numeric_columns(subject: &Subject) -> Found {
    let mut found = Vec::new();
    for table in &subject.tables {
        let (label, mut listed) = (table.label(), 0);
        for row in &table.rows {
            for (column, cell) in table.columns.iter().zip(&row.cells) {
                if column.kind != "number" || cell.is_empty() || listed == LISTED || Num::read(cell)?.is_some() {
                    continue;
                }
                if row.id.is_empty() {
                    return Err(Stop::Forward("a table row without an id"));
                }
                let values = [("table", label.as_str()), ("column", column.header.as_str()), ("value", cell.as_str())];
                let message = subject.words.say("document_tables.rules.numeric_fail", &values)?;
                found.push(Fail::said(message, &format!("{}:{}", table.element(), row.id)));
                listed += 1;
            }
        }
    }
    Ok(found)
}

fn header_detected(subject: &Subject) -> Found {
    let mut found = Vec::new();
    for table in &subject.tables {
        if table.warnings.iter().any(|warning| warning == "no_header") {
            let label = table.label();
            let message = subject.words.say("document_tables.rules.header_fail", &[("table", label.as_str())])?;
            found.push(Fail::said(message, &table.element()));
        }
    }
    Ok(found)
}

#[derive(Serialize)]
struct Told {
    rule_id: String,
    message: String,
    element_ref: String,
}

#[derive(Serialize)]
struct Report {
    status: &'static str,
    errors: Vec<Told>,
    warnings: Vec<Told>,
}

pub async fn validate_set(ctx: Ctx, user: Principal) -> Outcome {
    let set = owned(&ctx, &user).await?;
    let tables = if set.current_tables.0.is_empty() { set.tables.0 } else { set.current_tables.0 };
    let subject = Subject { tables, words: ctx.texts("locales")? };
    let (mut errors, mut warnings) = (Vec::new(), Vec::new());
    for finding in RULES.report(&ctx, ctx.language, &subject)? {
        let told = Told { rule_id: finding.rule_id, message: finding.message, element_ref: finding.element_ref };
        match finding.severity {
            Severity::Error => errors.push(told),
            Severity::Warning => warnings.push(told),
            Severity::Info => return Err(Stop::Forward("a finding of another severity")),
        }
    }
    let status = match (errors.is_empty(), warnings.is_empty()) {
        (false, _) => "errors",
        (true, false) => "warnings",
        (true, true) => "passed",
    };
    Reply::json(&Report { status, errors, warnings })
}
