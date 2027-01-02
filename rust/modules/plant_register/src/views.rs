//! Every item with its derived dates and rule inputs (`PlantService.item_views`), and what the
//! caller may do with it. Nothing derived is stored.

use std::collections::BTreeMap;

use oe_core::{
    Ctx, Principal, Stop,
    num::Num,
    stored::{Id, Record, Stored, failed},
    text::{day, py_strip},
};
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};
use time::{Date, Duration, OffsetDateTime};

use crate::{Paper, Quote, Slot, Spare, catalogue_of, owns_area, plan, write};

#[derive(Serialize, FromRow)]
pub struct ItemRow {
    pub id: Id,
    pub project_id: Id,
    pub code: String,
    pub title: String,
    pub description: String,
    pub component_class_code: String,
    pub item_class: String,
    pub quantity: String,
    pub unit: String,
    pub tag: String,
    pub wbs_id: Option<Id>,
    pub boq_position_id: Option<Id>,
    pub bim_element_ids: Stored<Vec<String>>,
    pub cx_system_id: Option<Id>,
    pub space_ref: String,
    pub performance: Stored<Vec<Record>>,
    pub redundancy_scheme: String,
    pub maintainability: Stored<Record>,
    pub vendor_policy: String,
    pub vendor_bound_reason: String,
    pub vendor_id: Option<Id>,
    pub critical_override: Option<bool>,
    pub critical_reason: String,
    pub need_activity_id: Option<Id>,
    pub need_date_fixed: Option<String>,
    pub order_buffers: Stored<Record>,
    pub procurement_route: Option<String>,
    pub contract_package_id: Option<Id>,
    pub owner_furnished_item_id: Option<Id>,
    pub purchase_order_id: Option<Id>,
    pub submittal_id: Option<Id>,
    pub maintenance_strategy: String,
    pub no_strategic_spare_reason: String,
    pub long_lead_override: Option<bool>,
    pub long_lead_override_reason: String,
    pub owner_user_id: Option<Id>,
    pub status: String,
    pub service_asset_id: Option<Id>,
    pub created_at: String,
    pub updated_at: String,
}

macro_rules! item_select {
    () => {
        concat!(
            "SELECT s.id, s.project_id, s.code, s.title, s.description, s.component_class_code, s.item_class, ",
            "s.quantity::text AS quantity, s.unit, s.tag, s.wbs_id, s.boq_position_id, ",
            "s.bim_element_ids::text AS bim_element_ids, s.cx_system_id, s.space_ref, ",
            "s.performance::text AS performance, s.redundancy_scheme, s.maintainability::text AS maintainability, ",
            "s.vendor_policy, s.vendor_bound_reason, s.vendor_id, s.critical_override, s.critical_reason, ",
            "s.need_activity_id, s.need_date_fixed::text AS need_date_fixed, s.order_buffers::text AS order_buffers, ",
            "s.procurement_route, s.contract_package_id, s.owner_furnished_item_id, s.purchase_order_id, ",
            "s.submittal_id, s.maintenance_strategy, s.no_strategic_spare_reason, s.long_lead_override, ",
            "s.long_lead_override_reason, s.owner_user_id, s.status, s.service_asset_id, ",
            oe_core::moment!("s.created_at"),
            " AS created_at, ",
            oe_core::moment!("s.updated_at"),
            " AS updated_at FROM oe_plant_item s"
        )
    };
}
pub(crate) use item_select;

fn warn_days() -> i64 {
    30
}
fn threshold() -> i64 {
    12
}
fn max_age() -> i64 {
    90
}
fn one() -> i64 {
    1
}

#[derive(Deserialize)]
#[serde(default)]
struct BufferDays {
    transport_days: i64,
    install_lead_days: i64,
    approval_buffer_days: i64,
    drawing_review_days: i64,
}

impl Default for BufferDays {
    fn default() -> Self {
        Self { transport_days: 14, install_lead_days: 21, approval_buffer_days: 14, drawing_review_days: 28 }
    }
}

#[derive(Deserialize)]
struct LeadWeeks {
    max: i64,
}

#[derive(Deserialize)]
pub struct Class {
    code: String,
    pub item_class: String,
    typical_lead_weeks: LeadWeeks,
    #[serde(default = "max_age")]
    quote_max_age_days: i64,
    needs_slot_reservation_above_weeks: Option<i64>,
    #[serde(default)]
    pub critical_by_default: bool,
    #[serde(default)]
    pub default_maintenance_strategy: String,
}

#[derive(Deserialize)]
struct Scheme {
    code: String,
    #[serde(default = "one")]
    min_quantity: i64,
}

#[derive(Deserialize)]
struct Source {
    code: String,
    market_evidence: bool,
}

#[derive(Deserialize)]
pub struct Cat {
    #[serde(default = "threshold")]
    long_lead_threshold_weeks: i64,
    #[serde(default = "warn_days")]
    warn_days: i64,
    #[serde(default)]
    order_buffer_days: BufferDays,
    component_classes: Vec<Class>,
    redundancy_schemes: Vec<Scheme>,
    lead_time_sources: Vec<Source>,
}

impl Cat {
    pub fn read(record: &Record) -> Result<Self, Stop> {
        typed(Value::Object(record.clone()))
    }

    pub fn class(&self, code: &str) -> Option<&Class> {
        self.component_classes.iter().find(|class| class.code == code)
    }

    pub fn has_scheme(&self, code: &str) -> bool {
        self.redundancy_schemes.iter().any(|scheme| scheme.code == code)
    }
}

pub fn typed<T: DeserializeOwned>(value: Value) -> Result<T, Stop> {
    serde_json::from_value(value).map_err(|_| Stop::Forward("a catalogue of another shape"))
}

/// What is computed for an item, in the order of `ItemOut`.
#[derive(Serialize)]
pub struct Derived {
    pub critical: bool,
    pub long_lead: bool,
    long_lead_threshold_weeks: i64,
    pub effective_lead_weeks: Option<i64>,
    pub lead_source: String,
    lead_basis: String,
    pub market_evidence: bool,
    pub basis_quote_id: Option<Id>,
    basis_enquiry_date: Option<String>,
    quote_age_days: Option<i64>,
    quote_max_age_days: i64,
    pub quote_stale: bool,
    need_date: Option<String>,
    date_basis: &'static str,
    pub latest_order_date: Option<String>,
    pub float_days: Option<i64>,
    pub order_status: &'static str,
    needs_slot: bool,
    paper_id: Option<Id>,
    pub paper_status: Option<String>,
    slot_id: Option<Id>,
    slot_status: Option<String>,
    pub slot_after_order_date: bool,
    pub delivery_limit_gaps: Vec<String>,
    spare_categories: Vec<String>,
    pub strategic_spares_ok: bool,
    pub redundancy_ok: bool,
    pub vendor_findings: Vec<&'static str>,
    delivery_model: &'static str,
}

#[derive(Serialize)]
pub struct View {
    #[serde(flatten)]
    pub item: ItemRow,
    #[serde(flatten)]
    pub derived: Derived,
    pub can: Value,
    #[serde(skip)]
    pub quote_count: usize,
    #[serde(skip)]
    pub basis_count: usize,
    /// Whether a spare of the item is neither handed over nor waived.
    #[serde(skip)]
    pub spares_open: bool,
    /// What the route of the item has against the package plan.
    #[serde(skip)]
    pub route_findings: Vec<String>,
}

pub const STATES: [&str; 10] = [
    "identified",
    "specified",
    "enquired",
    "route_set",
    "ordered",
    "manufactured",
    "delivered",
    "installed",
    "commissioned",
    "handed_over",
];
pub const ROUTE_SET: usize = 3;
const ORDERED: usize = 4;

/// Position in the lifecycle; `cancelled` is nowhere.
pub fn rank(state: &str) -> Option<usize> {
    STATES.iter().position(|known| *known == state)
}

pub fn at_least(state: &str, target: usize) -> bool {
    rank(state).is_some_and(|at| at >= target)
}

pub fn is_ordered(state: &str) -> bool {
    at_least(state, ORDERED)
}

pub fn today_now() -> Date {
    OffsetDateTime::now_utc().date()
}

/// The `today` of a read.
pub fn today(ctx: &Ctx) -> Result<Date, Stop> {
    match ctx.query("today") {
        None => Ok(today_now()),
        Some(text) => day(text).ok_or(Stop::Forward("a day in another form")),
    }
}

fn stored_day(text: Option<&str>) -> Result<Option<Date>, Stop> {
    text.map(|text| day(text).ok_or(Stop::Forward("a day in another form"))).transpose()
}

/// `calc.parse_day`: the first ten characters of a text as a day.
fn parse_day(text: Option<&str>) -> Result<Option<Date>, Stop> {
    let Some(text) = text else { return Ok(None) };
    let first: String = text.chars().take(10).collect();
    if first.contains('W') {
        return Err(Stop::Forward("a week date"));
    }
    Ok(day(&first))
}

#[derive(FromRow)]
struct Activity {
    id: Id,
    late_start: Option<String>,
    start_date: Option<String>,
}

#[derive(FromRow)]
struct LimitRow {
    plant_item_id: Id,
    step: String,
    party: String,
    contract_package_id: Option<Id>,
}

/// The rows of a project that the views are made of.
struct Rows {
    quotes: Vec<Quote>,
    papers: Vec<Paper>,
    slots: Vec<Slot>,
    limits: Vec<LimitRow>,
    spares: Vec<Spare>,
    activities: Vec<Activity>,
    reviews: BTreeMap<String, Option<i32>>,
    plan: plan::Plan,
}

async fn rows(ctx: &Ctx, db: &mut PgConnection, items: &[ItemRow]) -> Result<Rows, Stop> {
    let project = ctx.project()?;
    let activities: Vec<&str> =
        items.iter().filter_map(|item| Some(item.need_activity_id.as_ref()?.0.as_str())).collect();
    let submittals: Vec<&str> = items.iter().filter_map(|item| Some(item.submittal_id.as_ref()?.0.as_str())).collect();
    let quotes = sqlx::query_as(crate::QUOTES_OF_PROJECT).bind(project).fetch_all(&mut *db).await.map_err(failed)?;
    let papers = sqlx::query_as(crate::PAPERS_OF_PROJECT).bind(project).fetch_all(&mut *db).await.map_err(failed)?;
    let slots = sqlx::query_as(crate::SLOTS_OF_PROJECT).bind(project).fetch_all(&mut *db).await.map_err(failed)?;
    let limits = sqlx::query_as(
        "SELECT plant_item_id, step, party, contract_package_id FROM oe_plant_delivery_limit WHERE project_id = $1 \
          ORDER BY step",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let spares = sqlx::query_as(crate::SPARES_OF_PROJECT).bind(project).fetch_all(&mut *db).await.map_err(failed)?;
    let activities = sqlx::query_as(
        "SELECT a.id, a.late_start, a.start_date FROM oe_schedule_activity a \
           JOIN oe_schedule_schedule s ON s.id = a.schedule_id WHERE a.id = ANY($1) AND s.project_id = $2",
    )
    .bind(&activities)
    .bind(project)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let reviews: Vec<(String, Option<i32>)> = sqlx::query_as(
        "SELECT id, review_period_days FROM oe_submittals_submittal WHERE id = ANY($1) AND project_id = $2",
    )
    .bind(&submittals)
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    let plan = plan::Plan::load(db, project).await?;
    Ok(Rows { quotes, papers, slots, limits, spares, activities, reviews: reviews.into_iter().collect(), plan })
}

fn buffer(item: &ItemRow, name: &str, default: i64) -> i64 {
    item.order_buffers.0.get(name).and_then(Value::as_i64).filter(|days| *days >= 0).unwrap_or(default)
}

fn derive(item: ItemRow, cat: &Cat, steps: &[String], rows: &Rows, today: Date) -> Result<View, Stop> {
    let own = |id: &Id| id.0 == item.id.0;
    let class = cat.class(&item.component_class_code);
    let quotes: Vec<&Quote> = rows.quotes.iter().filter(|quote| own(&quote.plant_item_id)).collect();
    let live: Vec<&&Quote> = quotes.iter().filter(|quote| quote.is_basis && quote.superseded_by.is_none()).collect();
    let basis_count = live.len();
    let basis: Option<&Quote> = if basis_count == 1 { live.first().map(|quote| **quote) } else { None };
    let (weeks, lead_source) = match (basis, class) {
        (Some(quote), _) => (Some(i64::from(quote.lead_weeks_max)), quote.source.clone()),
        (None, Some(class)) => (Some(class.typical_lead_weeks.max), "catalogue_default".to_owned()),
        (None, None) => (None, "none".to_owned()),
    };
    let activity =
        item.need_activity_id.as_ref().and_then(|id| rows.activities.iter().find(|activity| activity.id.0 == id.0));
    let late = parse_day(activity.and_then(|activity| activity.late_start.as_deref()))?;
    let start = parse_day(activity.and_then(|activity| activity.start_date.as_deref()))?;
    let fixed = stored_day(item.need_date_fixed.as_deref())?;
    let (need, date_basis) = match (late, start, fixed) {
        (Some(late), _, _) => (Some(late), "activity_late_start"),
        (None, Some(start), _) => (Some(start), "activity_start"),
        (None, None, Some(fixed)) => (Some(fixed), "fixed"),
        (None, None, None) => (None, "none"),
    };
    let review = item.submittal_id.as_ref().and_then(|id| rows.reviews.get(&id.0).copied().flatten());
    let lead_basis = basis.map_or_else(|| "from_order".to_owned(), |quote| quote.lead_basis.clone());
    let latest = match (need, weeks) {
        (Some(need), Some(weeks)) => {
            let defaults = &cat.order_buffer_days;
            let mut days = weeks * 7
                + buffer(&item, "transport_days", defaults.transport_days)
                + buffer(&item, "install_lead_days", defaults.install_lead_days)
                + buffer(&item, "approval_buffer_days", defaults.approval_buffer_days);
            if lead_basis == "from_approved_drawings" {
                days += review
                    .map_or_else(|| buffer(&item, "drawing_review_days", defaults.drawing_review_days), i64::from);
            }
            let latest = need.checked_sub(Duration::days(days)).filter(|day| day.year() >= 1);
            Some(latest.ok_or(Stop::Forward("a date outside the calendar"))?)
        }
        _ => None,
    };
    let age = match basis {
        None => None,
        Some(quote) => {
            let told = stored_day(Some(quote.response_date.as_deref().unwrap_or(&quote.enquiry_date)))?;
            told.map(|told| (today - told).whole_days())
        }
    };
    let quote_max_age = class.map_or(90, |class| class.quote_max_age_days);
    let critical = item.critical_override.unwrap_or_else(|| class.is_some_and(|class| class.critical_by_default));
    let ordered = is_ordered(&item.status) || item.status == "cancelled";
    let float_days = latest.map(|latest| (latest - today).whole_days());
    let order_status = match float_days {
        Some(left) if !ordered && left < 0 => "overdue",
        Some(left) if !ordered && left <= cat.warn_days => "due_soon",
        _ => "ok",
    };
    let paper = rows.papers.iter().rfind(|paper| own(&paper.plant_item_id));
    let mine: Vec<&Slot> = rows.slots.iter().filter(|slot| own(&slot.plant_item_id)).collect();
    let slot = mine
        .iter()
        .rev()
        .find(|slot| slot.status == "requested" || slot.status == "held")
        .or_else(|| mine.last())
        .copied();
    let convert = stored_day(slot.and_then(|slot| slot.convert_by_date.as_deref()))?;
    let mut limits: BTreeMap<&str, bool> = BTreeMap::new();
    for limit in rows.limits.iter().filter(|limit| own(&limit.plant_item_id)) {
        limits.insert(&limit.step, !limit.party.is_empty() || limit.contract_package_id.is_some());
    }
    let spares: Vec<&Spare> = rows.spares.iter().filter(|spare| own(&spare.plant_item_id)).collect();
    let mut categories: Vec<String> = spares.iter().map(|spare| spare.category.clone()).collect();
    categories.sort();
    categories.dedup();
    let strategic = !critical
        || categories.iter().any(|category| category == "strategic_spares")
        || !py_strip(&item.no_strategic_spare_reason).is_empty();
    let scheme = cat.redundancy_schemes.iter().find(|scheme| scheme.code == item.redundancy_scheme);
    let redundancy = match scheme.filter(|_| !item.redundancy_scheme.is_empty()) {
        None => true,
        Some(scheme) => {
            let quantity = Num::read(&item.quantity)?.ok_or(Stop::Forward("a quantity of another form"))?;
            let least = u128::try_from(scheme.min_quantity).map_err(|_| Stop::Forward("a negative minimum"))?;
            !quantity.compare(Num::new(least, 0))?.is_lt()
        }
    };
    let mut vendor_findings = Vec::new();
    if item.vendor_policy == "bound" && py_strip(&item.vendor_bound_reason).is_empty() {
        vendor_findings.push("vendor_bound_needs_reason");
    } else if item.vendor_policy == "neutral" && item.vendor_id.is_some() {
        vendor_findings.push("neutral_spec_names_vendor");
    }
    let derived = Derived {
        critical,
        long_lead: item
            .long_lead_override
            .unwrap_or_else(|| weeks.is_some_and(|weeks| weeks >= cat.long_lead_threshold_weeks)),
        long_lead_threshold_weeks: cat.long_lead_threshold_weeks,
        effective_lead_weeks: weeks,
        market_evidence: cat.lead_time_sources.iter().any(|s| s.market_evidence && s.code == lead_source),
        lead_source,
        lead_basis,
        basis_quote_id: basis.map(|quote| quote.id.clone()),
        basis_enquiry_date: basis.map(|quote| quote.enquiry_date.clone()),
        quote_age_days: age,
        quote_max_age_days: quote_max_age,
        quote_stale: age.is_some_and(|age| age > quote_max_age),
        need_date: need.map(|day| day.to_string()),
        date_basis,
        latest_order_date: latest.map(|day| day.to_string()),
        float_days,
        order_status,
        needs_slot: class
            .and_then(|class| class.needs_slot_reservation_above_weeks)
            .zip(weeks)
            .is_some_and(|(above, weeks)| weeks > above),
        paper_id: paper.map(|paper| paper.id.clone()),
        paper_status: paper.map(|paper| paper.status.clone()),
        slot_id: slot.map(|slot| slot.id.clone()),
        slot_status: slot.map(|slot| slot.status.clone()),
        slot_after_order_date: convert.zip(latest).is_some_and(|(convert, latest)| convert > latest),
        delivery_limit_gaps: steps.iter().filter(|step| limits.get(step.as_str()) != Some(&true)).cloned().collect(),
        spare_categories: categories,
        strategic_spares_ok: strategic,
        redundancy_ok: redundancy,
        vendor_findings,
        delivery_model: "installed",
    };
    let quote_count = quotes.len();
    let spares_open = spares.iter().any(|spare| spare.status != "handed_over" && spare.status != "waived");
    let route_findings = rows.plan.route_errors(
        item.procurement_route.as_deref(),
        item.contract_package_id.as_ref().map(|id| id.0.as_str()),
        item.owner_furnished_item_id.as_ref().map(|id| id.0.as_str()),
    );
    Ok(View { item, derived, can: Value::Null, quote_count, basis_count, spares_open, route_findings })
}

/// Every item of the project, or the one asked for, in code order.
pub async fn load(ctx: &Ctx, db: &mut PgConnection, only: Option<&str>, today: Date) -> Result<Vec<View>, Stop> {
    let record = catalogue_of(ctx).await?;
    let cat = Cat::read(&record)?;
    let steps = write::steps(&record);
    let sql = concat!(item_select!(), " WHERE s.project_id = $1 AND ($2::text IS NULL OR s.id = $2) ORDER BY s.code");
    let items: Vec<ItemRow> =
        sqlx::query_as(sql).bind(ctx.project()?).bind(only).fetch_all(&mut *db).await.map_err(failed)?;
    let rows = rows(ctx, db, &items).await?;
    items.into_iter().map(|item| derive(item, &cat, &steps, &rows, today)).collect()
}

// What the caller may do

const GONE: [&str; 7] = [
    "item_closed",
    "specification_frozen",
    "classification_frozen",
    "route_frozen",
    "invalid_transition",
    "state_read_from_source",
    "handover_needs_commissioned",
];
const MANUAL: [&str; 5] = ["specified", "enquired", "route_set", "manufactured", "cancelled"];

/// Why an action is not open for reasons that lie in the item, with the rules that block.
type Refused = Option<(String, Vec<String>)>;

fn because(code: &str) -> Refused {
    Some((code.to_owned(), Vec::new()))
}

/// The code of a `blocked` refusal with these rules.
pub fn blocked_code(rules: &[String]) -> String {
    match rules {
        [one] => one.split(':').next().unwrap_or_default().to_owned(),
        _ => "transition_blocked".to_owned(),
    }
}

fn blocked(rules: Vec<String>) -> Refused {
    (!rules.is_empty()).then(|| (blocked_code(&rules), rules))
}

/// `[{code, message_key, reason, reason_key}]`
pub fn violations(rules: &[String]) -> Vec<Value> {
    rules
        .iter()
        .map(|rule| {
            let (code, reason) = rule.split_once(':').unwrap_or((rule, ""));
            let reason_key = (!reason.is_empty()).then(|| format!("plant.reasons.{reason}"));
            json!({
                "code": code, "message_key": format!("plant.errors.{code}"), "reason": reason,
                "reason_key": reason_key,
            })
        })
        .collect()
}

/// The edges of `ITEM_FSM` and what each is described as.
pub fn edge(from: &str, to: &str) -> Option<&'static str> {
    const READ: [&str; 5] = ["route_set", "ordered", "delivered", "installed", "commissioned"];
    let chain = rank(from).zip(rank(to)).is_some_and(|(from, to)| to == from + 1);
    if chain {
        return Some("");
    }
    if (READ.contains(&from) || from == "manufactured") && READ.contains(&to) && from != to {
        return Some("read from its source");
    }
    if from == "route_set" && to == "specified" {
        return Some("route withdrawn");
    }
    if from == "enquired" && to == "specified" {
        return Some("basis quote withdrawn");
    }
    (to == "cancelled" && rank(from).is_some_and(|at| at < 9)).then_some("")
}

/// Whether a step by hand is one the rules guard.
pub fn reads_rules(status: &str, target: &str) -> bool {
    edge(status, target).is_some() && matches!(target, "enquired" | "route_set") && rank(target) > rank(status)
}

/// Every rule that stops `target`.
pub fn transition_blockers(view: &View, target: &str) -> Vec<String> {
    let derived = &view.derived;
    let mut out: Vec<String> = Vec::new();
    let mut add = |rule: &str| out.push(rule.to_owned());
    if target == "enquired" && derived.basis_quote_id.is_none() {
        add("basis_quote_required");
    }
    if target != "route_set" {
        return out;
    }
    if derived.basis_quote_id.is_none() {
        add("basis_quote_required");
    }
    if derived.critical {
        if !derived.market_evidence {
            add("critical_without_market_evidence");
        }
        if derived.paper_status.as_deref() != Some("approved") {
            add("critical_without_decision");
        }
        if derived.quote_stale {
            add("lead_time_stale");
        }
    }
    let limited = matches!(view.item.item_class.as_str(), "main_component" | "user_equipment");
    if limited && !derived.delivery_limit_gaps.is_empty() {
        add("delivery_limit_gap");
    }
    out.extend(view.route_findings.iter().cloned());
    out
}

pub fn handover_blockers(view: &View) -> Vec<String> {
    let mut out = Vec::new();
    if view.spares_open {
        out.push("spares_not_handed_over".to_owned());
    }
    if !view.derived.strategic_spares_ok {
        out.push("critical_without_strategic_spares".to_owned());
    }
    out
}

pub fn closed(status: &str) -> bool {
    matches!(status, "handed_over" | "cancelled")
}

pub fn open_specification(status: &str) -> bool {
    matches!(status, "identified" | "specified" | "enquired")
}

/// The right to edit, and why not.
pub async fn edit_reason(ctx: &Ctx, user: &Principal) -> Result<Option<&'static str>, Stop> {
    Ok(if !ctx.holds(user, "plant.edit")? {
        Some("edit_permission_required")
    } else if ctx.holds(user, "plant.manage")? || owns_area(ctx, user).await? {
        None
    } else {
        Some("not_equipment_owner")
    })
}

/// Put `can` on every view.
pub async fn capabilities(ctx: &Ctx, user: &Principal, views: &mut [View]) -> Result<(), Stop> {
    if views.is_empty() {
        return Ok(());
    }
    let right = edit_reason(ctx, user).await?;
    let manages = ctx.holds(user, "plant.manage")?;
    for view in views {
        let status = view.item.status.as_str();
        let edit: Refused = if closed(status) { because("item_closed") } else { None };
        let specification =
            edit.clone().or_else(|| if open_specification(status) { None } else { because("specification_frozen") });
        let classification = edit.clone().or_else(|| {
            if !manages {
                because("manage_required")
            } else if open_specification(status) {
                None
            } else {
                because("classification_frozen")
            }
        });
        let route = if is_ordered(status) || status == "cancelled" { because("route_frozen") } else { None };
        let handover = if status == "commissioned" {
            blocked(handover_blockers(view))
        } else {
            because("handover_needs_commissioned")
        };
        let mut actions = vec![
            ("edit".to_owned(), edit),
            ("edit_specification".to_owned(), specification),
            ("edit_classification".to_owned(), classification),
            ("set_route".to_owned(), route),
            ("handover".to_owned(), handover),
        ];
        for target in MANUAL {
            let refused = if edge(status, target).is_none() {
                because("invalid_transition")
            } else if reads_rules(status, target) {
                blocked(transition_blockers(view, target))
            } else {
                None
            };
            actions.push((format!("transition_{target}"), refused));
        }
        let mut can = Map::new();
        for (action, refused) in actions {
            let verdict = match (refused, right) {
                (Some((code, _)), _) if GONE.contains(&code.as_str()) => {
                    json!({"applies": false, "allowed": false, "reason": code, "violations": []})
                }
                (_, Some(reason)) => json!({"applies": true, "allowed": false, "reason": reason, "violations": []}),
                (Some((code, rules)), None) => {
                    json!({"applies": true, "allowed": false, "reason": code, "violations": violations(&rules)})
                }
                (None, None) => json!({"applies": true, "allowed": true, "reason": null, "violations": []}),
            };
            can.insert(action, verdict);
        }
        view.can = Value::Object(can);
    }
    Ok(())
}
