//! The basis of an estimate: the estimate classes, the documents of a project and one document.

use std::{cmp::Ordering, sync::LazyLock};

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, json, moment,
    num::Num,
    projects,
    stored::{Id, Record, Shape, Stored, failed},
};
use serde::{Deserialize, Serialize};
use serde_json::Value;

const READ: &str = "estimate_basis.read";

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let of_document =
        Access::NoProject { permission: Some(READ), reason: "the handler checks the project of the document" };
    Module::new("estimate_basis")
        .get("list_classes", "/api/v1/estimate-basis/classes", Access::Permission(READ), State::On, list_classes)
        .get(
            "list_for_project",
            "/api/v1/estimate-basis/projects/{project_id}",
            of_project,
            State::On,
            list_for_project,
        )
        .get("get_document", "/api/v1/estimate-basis/documents/{document_id}", of_document, State::On, get_document)
}

/// The catalogue of the Python module. The comparison holds the answer equal.
static CLASSES: LazyLock<Value> =
    LazyLock::new(|| serde_json::from_str(include_str!("classes.json")).expect("classes.json is checked by a test"));

async fn list_classes(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&*CLASSES)
}

/// A timestamp as Python's `isoformat()` writes it.
macro_rules! iso {
    ($column:literal) => {
        concat!("replace(", moment!($column), ", 'Z', '+00:00')")
    };
}

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    project_id: Id,
    boq_id: Option<Id>,
    title: String,
    status: String,
    inclusions: i32,
    exclusions: i32,
    assumptions: i32,
    estimate_class: Option<i32>,
    financials: Stored<Option<Record>>,
    currency: String,
    generated_at: Option<String>,
    created: String,
    updated: String,
}

#[derive(Serialize)]
struct Line {
    id: Id,
    project_id: Id,
    boq_id: Option<Id>,
    title: String,
    status: String,
    inclusion_count: i32,
    exclusion_count: i32,
    assumption_count: i32,
    estimate_class: Option<i32>,
    grand_total: String,
    currency: String,
    generated_at: Option<String>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Lines<'a> {
    project_id: &'a str,
    items: Vec<Line>,
}

const LIST: &str = concat!(
    "SELECT t.id, t.project_id, t.boq_id, t.title, t.status, \
     CASE json_typeof(t.inclusions::json) WHEN 'array' THEN json_array_length(t.inclusions::json) END AS inclusions, \
     CASE json_typeof(t.exclusions::json) WHEN 'array' THEN json_array_length(t.exclusions::json) END AS exclusions, \
     CASE json_typeof(t.assumptions::json) WHEN 'array' THEN json_array_length(t.assumptions::json) END \
          AS assumptions, \
     t.estimate_class, t.financials::text AS financials, t.currency, t.generated_at, ",
    iso!("t.created_at"),
    " AS created, ",
    iso!("t.updated_at"),
    " AS updated FROM oe_estimate_basis_document t WHERE t.project_id = $1 \
     ORDER BY t.created_at DESC, t.id LIMIT 200"
);

impl Row {
    fn shown(self) -> Result<Line, Stop> {
        let financials = self.financials.0.unwrap_or_default();
        let grand_total = match financials.get("grand_total") {
            Some(Value::String(text)) => text.clone(),
            Some(value) if json::truthy(value) => return Err(Stop::Forward("a stored total that is no text")),
            _ => String::new(),
        };
        Ok(Line {
            id: self.id,
            project_id: self.project_id,
            boq_id: self.boq_id,
            title: self.title,
            status: self.status,
            inclusion_count: self.inclusions,
            exclusion_count: self.exclusions,
            assumption_count: self.assumptions,
            estimate_class: self.estimate_class,
            grand_total,
            currency: self.currency,
            generated_at: self.generated_at,
            created_at: self.created,
            updated_at: self.updated,
        })
    }
}

async fn list_for_project(ctx: Ctx, _: Principal) -> Outcome {
    let project_id = ctx.project()?;
    let rows: Vec<Row> = sqlx::query_as(LIST).bind(project_id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let items = rows.into_iter().map(Row::shown).collect::<Result<_, _>>()?;
    Reply::json(&Lines { project_id, items })
}

#[derive(Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
enum Category {
    Inclusion,
    Exclusion,
    Assumption,
}

#[derive(Default, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
enum Source {
    #[default]
    Auto,
    Manual,
}

const fn yes() -> bool {
    true
}

#[derive(Serialize, Deserialize)]
struct Qualification {
    id: String,
    category: Category,
    text: String,
    #[serde(default)]
    trade_code: Option<String>,
    #[serde(default)]
    trade_label: Option<String>,
    #[serde(default)]
    basis: String,
    #[serde(default)]
    source: Source,
    #[serde(default = "yes")]
    enabled: bool,
    #[serde(default)]
    linked_task_id: Option<String>,
}

#[derive(Serialize, Deserialize)]
struct Present {
    code: String,
    label: String,
    core: bool,
    position_count: i64,
    total: String,
}

#[derive(Serialize, Deserialize)]
struct Absent {
    code: String,
    label: String,
}

#[derive(Default, Serialize, Deserialize)]
#[serde(default)]
struct Coverage {
    present_trades: Vec<Present>,
    absent_trades: Vec<Absent>,
    total_positions: i64,
    classified_positions: i64,
    unclassified_positions: i64,
    zero_rate_positions: i64,
    missing_quantity_positions: i64,
    provisional_positions: i64,
    by_others_positions: i64,
}

#[derive(Serialize, Deserialize)]
#[serde(default)]
struct Financials {
    direct_cost: String,
    markups_total: String,
    grand_total: String,
    currency: String,
    is_mixed_currency: bool,
    has_unresolved_escalation: bool,
    markup_count: i64,
    boq_count: i64,
}

fn nothing() -> String {
    "0.00".to_owned()
}

fn no_share() -> String {
    "0.0".to_owned()
}

impl Default for Financials {
    fn default() -> Self {
        Self {
            direct_cost: nothing(),
            markups_total: nothing(),
            grand_total: nothing(),
            currency: String::new(),
            is_mixed_currency: false,
            has_unresolved_escalation: false,
            markup_count: 0,
            boq_count: 0,
        }
    }
}

#[derive(Serialize, Deserialize)]
struct Bucket {
    source: String,
    family: String,
    #[serde(default)]
    position_count: i64,
    #[serde(default = "nothing")]
    total: String,
    #[serde(default = "no_share")]
    share_pct: String,
}

#[derive(Serialize, Deserialize)]
struct Family {
    family: String,
    #[serde(default)]
    position_count: i64,
    #[serde(default = "nothing")]
    total: String,
    #[serde(default = "no_share")]
    share_pct: String,
}

#[derive(Serialize, Deserialize)]
struct Reason {
    code: String,
    #[serde(default)]
    value: String,
}

#[derive(Default, Serialize, Deserialize)]
#[serde(default)]
struct Suggestion {
    suggested_class: i64,
    base_class: i64,
    reasons: Vec<Reason>,
}

#[derive(Serialize, Deserialize)]
#[serde(default)]
struct Provenance {
    buckets: Vec<Bucket>,
    families: Vec<Family>,
    total_positions: i64,
    priced_total: String,
    share_basis: String,
    ai_position_count: i64,
    ai_total: String,
    scored_position_count: i64,
    low_confidence_count: i64,
    low_confidence_total: String,
    model_linked_positions: i64,
    stale_links: i64,
    broken_links: i64,
    suggestion: Suggestion,
}

impl Default for Provenance {
    fn default() -> Self {
        Self {
            buckets: Vec::new(),
            families: Vec::new(),
            total_positions: 0,
            priced_total: nothing(),
            share_basis: "value".to_owned(),
            ai_position_count: 0,
            ai_total: nothing(),
            scored_position_count: 0,
            low_confidence_count: 0,
            low_confidence_total: nothing(),
            model_linked_positions: 0,
            stale_links: 0,
            broken_links: 0,
            suggestion: Suggestion::default(),
        }
    }
}

macro_rules! shapes {
    ($($name:ident)*) => {
        $(impl Shape for $name {
            fn read(value: Value) -> Option<Self> {
                // A struct also reads from a list, which Python refuses.
                value.is_object().then(|| serde_json::from_value(value).ok())?
            }
        })*
    };
}
shapes!(Qualification Coverage Financials Provenance);

type Listed = Stored<Option<Vec<Qualification>>>;

#[derive(sqlx::FromRow)]
struct Stand {
    id: Id,
    project_id: Id,
    boq_id: Option<Id>,
    title: String,
    status: String,
    notes: String,
    inclusions: Listed,
    exclusions: Listed,
    assumptions: Listed,
    coverage: Stored<Option<Coverage>>,
    financials: Stored<Option<Financials>>,
    /// The total as stored, which counts differently when it is missing.
    grand_total: Option<String>,
    provenance: Stored<Option<Provenance>>,
    currency: String,
    pricing_date: Option<String>,
    estimate_class: Option<i32>,
    accuracy_low_pct: String,
    accuracy_high_pct: String,
    market_conditions: String,
    contingency_rationale: String,
    budget_target: Stored<Option<Record>>,
    generated_at: Option<String>,
    created: String,
    updated: String,
}

#[derive(Serialize)]
struct Document {
    id: Id,
    project_id: Id,
    boq_id: Option<Id>,
    title: String,
    status: String,
    notes: String,
    inclusions: Vec<Qualification>,
    exclusions: Vec<Qualification>,
    assumptions: Vec<Qualification>,
    coverage: Coverage,
    financials: Financials,
    provenance: Provenance,
    currency: String,
    pricing_date: Option<String>,
    estimate_class: Option<i32>,
    accuracy_low_pct: String,
    accuracy_high_pct: String,
    accuracy_low_amount: String,
    accuracy_high_amount: String,
    market_conditions: String,
    contingency_rationale: String,
    budget_target: Option<Record>,
    generated_at: Option<String>,
    created_at: String,
    updated_at: String,
}

const DOCUMENT: &str = concat!(
    "SELECT t.id, t.project_id, t.boq_id, t.title, t.status, t.notes, t.inclusions::text AS inclusions, \
     t.exclusions::text AS exclusions, t.assumptions::text AS assumptions, t.coverage::text AS coverage, \
     t.financials::text AS financials, t.provenance::text AS provenance, t.currency, t.pricing_date, \
     CASE json_typeof(t.financials::json) WHEN 'object' THEN t.financials::json ->> 'grand_total' END AS grand_total, \
     t.estimate_class, t.accuracy_low_pct, t.accuracy_high_pct, t.market_conditions, t.contingency_rationale, \
     coalesce(t.budget_target::text, 'null') AS budget_target, t.generated_at, ",
    iso!("t.created_at"),
    " AS created, ",
    iso!("t.updated_at"),
    " AS updated FROM oe_estimate_basis_document t WHERE t.id = $1"
);

/// `parse_accuracy_pct`: what is no number counts as zero.
fn percent(text: &str) -> Result<Num, Stop> {
    Ok(Num::read(&text.trim().replace(['%', '+'], ""))?.unwrap_or(Num::ZERO))
}

/// The amounts that the stated accuracy means, lower one first, or two empty texts.
fn accuracy(class: Option<i32>, total: Option<&str>, low: &str, high: &str) -> Result<(String, String), Stop> {
    let (low, high) = (percent(low)?, percent(high)?);
    if class.is_none() || low.is_zero() && high.is_zero() {
        return Ok((String::new(), String::new()));
    }
    let total = Num::read(total.unwrap_or_default())?.unwrap_or(Num::ZERO);
    let amount = |percent: Num| total.times(Num::HUNDRED.plus(percent)?)?.over(Num::HUNDRED);
    let (first, second) = (amount(low)?, amount(high)?);
    let ordered = first.compare(second)? != Ordering::Greater;
    let (low, high) = if ordered { (first, second) } else { (second, first) };
    Ok((low.round(2)?.to_string(), high.round(2)?.to_string()))
}

impl Stand {
    fn shown(self) -> Result<Document, Stop> {
        let (accuracy_low_amount, accuracy_high_amount) = accuracy(
            self.estimate_class,
            self.grand_total.as_deref(),
            &self.accuracy_low_pct,
            &self.accuracy_high_pct,
        )?;
        Ok(Document {
            id: self.id,
            project_id: self.project_id,
            boq_id: self.boq_id,
            title: self.title,
            status: self.status,
            notes: self.notes,
            inclusions: self.inclusions.0.unwrap_or_default(),
            exclusions: self.exclusions.0.unwrap_or_default(),
            assumptions: self.assumptions.0.unwrap_or_default(),
            coverage: self.coverage.0.unwrap_or_default(),
            financials: self.financials.0.unwrap_or_default(),
            provenance: self.provenance.0.unwrap_or_default(),
            currency: self.currency,
            pricing_date: self.pricing_date,
            estimate_class: self.estimate_class,
            accuracy_low_pct: self.accuracy_low_pct,
            accuracy_high_pct: self.accuracy_high_pct,
            accuracy_low_amount,
            accuracy_high_amount,
            market_conditions: self.market_conditions,
            contingency_rationale: self.contingency_rationale,
            budget_target: self.budget_target.0,
            generated_at: self.generated_at,
            created_at: self.created,
            updated_at: self.updated,
        })
    }
}

async fn get_document(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Stand> =
        sqlx::query_as(DOCUMENT).bind(ctx.id("document_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such document"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared)
        .await
        .map_err(|_| Stop::Forward("Python words this refusal"))?;
    Reply::json(&row.shown()?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_classes_are_read() {
        assert!(CLASSES["items"].is_array());
    }

    #[test]
    fn the_range_of_a_stated_class() {
        let range = |class, total, low, high| accuracy(class, Some(total), low, high).unwrap();
        let both = |low: &str, high: &str| (low.to_owned(), high.to_owned());
        assert_eq!(range(Some(3), "1000.05", "-20%", "+30%"), both("800.04", "1300.07"));
        assert_eq!(range(Some(3), "100", "30", "-20"), both("80.00", "130.00"));
        assert_eq!(range(Some(3), "x", "-20", "30"), both("0.00", "0.00"));
        assert_eq!(range(None, "100", "-20", "30"), both("", ""));
        assert_eq!(range(Some(3), "100", "", "0"), both("", ""));
    }

    #[test]
    fn stored_lines_get_what_they_lack() {
        let read = |text: &str| Qualification::read(serde_json::from_str(text).unwrap());
        let line = read(r#"{"id": "a", "category": "exclusion", "text": "x", "more": 1}"#).unwrap();
        assert_eq!(
            serde_json::to_string(&line).unwrap(),
            r#"{"id":"a","category":"exclusion","text":"x","trade_code":null,"trade_label":null,"basis":"","source":"auto","enabled":true,"linked_task_id":null}"#
        );
        assert!(read(r#"{"id": "a", "category": "other", "text": "x"}"#).is_none());
    }
}
