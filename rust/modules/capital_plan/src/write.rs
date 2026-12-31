//! Writes of capital plans, their envelopes, scenarios and items.
//!
//! Python keeps no history of these and publishes no event. Every refusal is left to Python, which
//! words it in the user's language.

use oe_core::{
    Change, Ctx, Events, Field, Fields, History, Input, Principal, Reply, Stop, Update, Written,
    body::{self, amount, flag, id, list, one_of, stripped, whole},
    json, moment, new_id,
    num::Num,
    stored::{Id, Record, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;

use crate::{Plan, Scenario};

const MISSING: Stop = Stop::Forward("Python translates this refusal");

const STATUSES: [&str; 3] = ["proposed", "funded", "deferred"];

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("Python logs no activity for these"), Events::Silent("and publishes no event"))
}

// What the fields of a body may hold. Each returns nothing when Python may refuse or read otherwise.

fn currency(value: &Value) -> Option<String> {
    stripped(3, 3)(value).filter(|code| code.is_ascii()).map(|code| code.to_ascii_uppercase())
}

fn number(least: i32, most: i32) -> impl Fn(&Value) -> Option<i32> {
    move |value| whole(least.into(), most.into())(value).and_then(|number| i32::try_from(number).ok())
}

fn year() -> impl Fn(&Value) -> Option<i32> {
    number(1900, 2200)
}

/// `Decimal` with `ge=0`, `max_digits=18` and `decimal_places=2`.
fn money(value: &Value) -> Option<Num> {
    let limit = Num::new(10_u128.pow(16), 0);
    amount(value).filter(|number| {
        !number.is_negative() && number.places() <= 2 && number.compare(limit).is_ok_and(std::cmp::Ordering::is_lt)
    })
}

/// One of `phasing`: from 0 to 1, kept as `str` of the `Decimal`.
fn fraction(value: &Value) -> Option<String> {
    amount(value)
        .filter(|number| !number.is_negative() && number.compare(Num::ONE).is_ok_and(std::cmp::Ordering::is_le))
        .map(|number| number.to_string())
}

fn item_status(value: &Value) -> Option<String> {
    one_of(&STATUSES)(value)
}

// Plans.

/// `dict[str, Any]` of a schema that strips its texts: the values stay, the keys do not.
fn record(value: &Value) -> Option<Record> {
    let fields = body::record(value)?;
    fields.keys().all(|key| key.trim() == key && py_strip(key) == key).then_some(fields)
}

/// `PlanCreate`.
pub(crate) struct NewPlan {
    name: String,
    node_id: Option<String>,
    currency: String,
    start_year: i32,
    horizon_years: i32,
    metadata: Record,
}

impl Input for NewPlan {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["name", "node_id", "currency", "start_year", "horizon_years", "metadata"])?;
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            node_id: fields.get("node_id", id)?.optional(),
            currency: fields.get("currency", currency)?.required()?,
            start_year: fields.get("start_year", year())?.required()?,
            horizon_years: fields.get("horizon_years", number(1, 15))?.or(5)?,
            metadata: fields.get("metadata", record)?.or(Record::new())?,
        })
    }
}

/// `PlanPatch`. A `null` changes nothing, except for the node.
pub(crate) struct PlanChange {
    name: Option<String>,
    node_id: Option<Option<String>>,
    currency: Option<String>,
    start_year: Option<i32>,
    horizon_years: Option<i32>,
}

impl Input for PlanChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["name", "node_id", "currency", "start_year", "horizon_years"])?;
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.optional(),
            node_id: fields.get("node_id", id)?.sent(),
            currency: fields.get("currency", currency)?.optional(),
            start_year: fields.get("start_year", year())?.optional(),
            horizon_years: fields.get("horizon_years", number(1, 15))?.optional(),
        })
    }
}

async fn node_on_file(change: &mut Change, node: &str) -> Result<(), Stop> {
    let found: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_portfolio_node WHERE id = $1)")
        .bind(node)
        .fetch_one(change.db())
        .await?;
    if found { Ok(()) } else { Err(MISSING) }
}

/// The plan in the path, locked, so that the rules over its parts hold for requests at once.
async fn locked_plan(ctx: &Ctx, change: &mut Change) -> Result<String, Stop> {
    let plan_id = ctx.id("plan_id")?.to_owned();
    let found: Option<Id> = sqlx::query_scalar("SELECT id FROM oe_capital_plan WHERE id = $1 FOR UPDATE")
        .bind(&plan_id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    found.ok_or(MISSING)?;
    Ok(plan_id)
}

async fn shown_plan(change: &mut Change, plan_id: &str) -> Result<Plan, Stop> {
    sqlx::query_as(crate::plans!("WHERE t.id = $1")).bind(plan_id).fetch_one(change.db()).await.map_err(failed)
}

const ADD_SCENARIO: &str = "INSERT INTO oe_capital_plan_scenario \
    (id, plan_id, name, is_baseline, notes, created_at, updated_at) \
    SELECT $1, $2, $3, $4, $5, t, t FROM clock_timestamp() t";

async fn add_scenario(
    change: &mut Change,
    plan_id: &str,
    name: &str,
    is_baseline: bool,
    notes: &str,
) -> Result<String, Stop> {
    let scenario_id = new_id();
    sqlx::query(ADD_SCENARIO)
        .bind(&scenario_id)
        .bind(plan_id)
        .bind(name)
        .bind(is_baseline)
        .bind(notes)
        .execute(change.db())
        .await?;
    Ok(scenario_id)
}

pub(crate) async fn create_plan(_: Ctx, user: Principal, new: NewPlan, mut change: Change) -> Result<Written, Stop> {
    if let Some(node) = &new.node_id {
        node_on_file(&mut change, node).await?;
    }
    let plan_id = new_id();
    sqlx::query(
        "INSERT INTO oe_capital_plan (id, node_id, name, currency, start_year, horizon_years, created_by, \
         metadata, created_at, updated_at) \
         SELECT $1, $2, $3, $4, $5, $6, $7, $8::text::json, t, t FROM clock_timestamp() t",
    )
    .bind(&plan_id)
    .bind(&new.node_id)
    .bind(&new.name)
    .bind(&new.currency)
    .bind(new.start_year)
    .bind(new.horizon_years)
    .bind(&user.id)
    .bind(json::dumps(&Value::Object(new.metadata.clone())))
    .execute(change.db())
    .await?;
    // A plan always has a baseline to hang items on.
    add_scenario(&mut change, &plan_id, "Baseline", true, "").await?;
    let reply = Reply::json(&shown_plan(&mut change, &plan_id).await?)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

pub(crate) async fn patch_plan(ctx: Ctx, _: Principal, new: PlanChange, mut change: Change) -> Result<Written, Stop> {
    let plan_id = locked_plan(&ctx, &mut change).await?;
    if let Some(Some(node)) = &new.node_id {
        node_on_file(&mut change, node).await?;
    }
    let old = shown_plan(&mut change, &plan_id).await?;
    let mut update = Update::new("oe_capital_plan");
    if let Some(name) = new.name {
        update.set("name", &old.name, name);
    }
    if let Some(node) = new.node_id
        && old.node_id.map(|id| id.0) != node
    {
        update.put("node_id", node, "");
    }
    if let Some(currency) = new.currency {
        update.set("currency", &old.currency, currency);
    }
    if let Some(start_year) = new.start_year {
        update.set("start_year", &old.start_year, start_year);
    }
    if let Some(horizon_years) = new.horizon_years {
        update.set("horizon_years", &old.horizon_years, horizon_years);
    }
    update.run(&plan_id, change.db()).await?;
    let reply = Reply::json(&shown_plan(&mut change, &plan_id).await?)?;
    Ok(done(change, reply))
}

/// `$1` the caller, `$2` whether an administrator, `j` a project: as `accessible_project_ids` decides.
macro_rules! accessible {
    () => {
        "($2::bool OR j.owner_id = $1 \
         OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                     WHERE m.user_id = $1) \
         OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
            IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $1))"
    };
}

/// The items `i` the caller may see: those of no project and of the projects they may open.
macro_rules! visible {
    () => {
        concat!(
            "($2::bool OR i.project_id IS NULL OR EXISTS (SELECT 1 FROM oe_projects_project j \
             WHERE j.id = i.project_id AND ",
            accessible!(),
            "))"
        )
    };
}

pub(crate) async fn delete_plan(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let plan_id = locked_plan(&ctx, &mut change).await?;
    let hidden: bool = sqlx::query_scalar(concat!(
        "SELECT EXISTS (SELECT 1 FROM oe_capital_plan_item i \
         JOIN oe_capital_plan_scenario s ON s.id = i.scenario_id WHERE s.plan_id = $3 AND NOT ",
        visible!(),
        ")"
    ))
    .bind(&user.id)
    .bind(user.is_admin())
    .bind(&plan_id)
    .fetch_one(change.db())
    .await?;
    if hidden {
        return Err(MISSING);
    }
    sqlx::query("DELETE FROM oe_capital_plan WHERE id = $1").bind(&plan_id).execute(change.db()).await?;
    Ok(done(change, Reply::empty()))
}

// Envelopes.

struct Money {
    year: i32,
    amount: String,
    label: String,
}

/// `EnvelopesReplace`.
pub(crate) struct Envelopes(Vec<Money>);

fn envelope(value: &Value) -> Option<Money> {
    let fields = Fields::of(value)?;
    fields.only_known(&["year", "amount", "label"]).ok()?;
    Some(Money {
        year: fields.get("year", year()).ok()?.required().ok()?,
        amount: fields.get("amount", money).ok()?.required().ok()?.to_string(),
        label: fields.get("label", stripped(0, 100)).ok()?.or(String::new()).ok()?,
    })
}

impl Input for Envelopes {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["envelopes"])?;
        Ok(Self(fields.get("envelopes", list(0, 500, envelope))?.or(Vec::new())?))
    }
}

/// `EnvelopeResponse`, with the amount as it was sent: Python does not read it again.
#[derive(Serialize)]
struct Placed {
    id: String,
    plan_id: String,
    year: i32,
    amount: String,
    label: String,
}

pub(crate) async fn replace_envelopes(
    ctx: Ctx,
    _: Principal,
    new: Envelopes,
    mut change: Change,
) -> Result<Written, Stop> {
    let plan_id = locked_plan(&ctx, &mut change).await?;
    let mut keys: Vec<(i32, &str)> = new.0.iter().map(|one| (one.year, one.label.as_str())).collect();
    keys.sort_unstable();
    keys.dedup();
    if keys.len() != new.0.len() {
        return Err(MISSING);
    }
    sqlx::query("DELETE FROM oe_capital_plan_envelope WHERE plan_id = $1").bind(&plan_id).execute(change.db()).await?;
    let ids: Vec<String> = new.0.iter().map(|_| new_id()).collect();
    let years: Vec<i32> = new.0.iter().map(|one| one.year).collect();
    let amounts: Vec<&str> = new.0.iter().map(|one| one.amount.as_str()).collect();
    let labels: Vec<&str> = new.0.iter().map(|one| one.label.as_str()).collect();
    sqlx::query(
        "INSERT INTO oe_capital_plan_envelope (id, plan_id, year, amount, label, created_at, updated_at) \
         SELECT r.id, $1, r.year, r.amount::numeric, r.label, clock_timestamp(), clock_timestamp() \
         FROM unnest($2::text[], $3::int4[], $4::text[], $5::text[]) AS r (id, year, amount, label)",
    )
    .bind(&plan_id)
    .bind(&ids)
    .bind(&years)
    .bind(&amounts)
    .bind(&labels)
    .execute(change.db())
    .await?;
    // The database orders the labels, as for the list Python reads back.
    let ordered: Vec<String> =
        sqlx::query_scalar("SELECT id::text FROM oe_capital_plan_envelope WHERE plan_id = $1 ORDER BY year, label")
            .bind(&plan_id)
            .fetch_all(change.db())
            .await?;
    let mut sent: std::collections::HashMap<String, Money> = ids.into_iter().zip(new.0).collect();
    let placed: Vec<Placed> = ordered
        .into_iter()
        .filter_map(|id| {
            let one = sent.remove(&id)?;
            Some(Placed { id, plan_id: plan_id.clone(), year: one.year, amount: one.amount, label: one.label })
        })
        .collect();
    let reply = Reply::json(&placed)?;
    Ok(done(change, reply))
}

// Scenarios.

/// `ScenarioCreate`.
pub(crate) struct NewScenario {
    name: String,
    is_baseline: bool,
    notes: String,
}

impl Input for NewScenario {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["name", "is_baseline", "notes"])?;
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.required()?,
            is_baseline: fields.get("is_baseline", flag)?.or(false)?,
            notes: fields.get("notes", stripped(0, 5000))?.or(String::new())?,
        })
    }
}

/// `ScenarioPatch`. A `null` changes nothing.
pub(crate) struct ScenarioChange {
    name: Option<String>,
    is_baseline: Option<bool>,
    notes: Option<String>,
}

impl Input for ScenarioChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["name", "is_baseline", "notes"])?;
        Ok(Self {
            name: fields.get("name", stripped(1, 255))?.optional(),
            is_baseline: fields.get("is_baseline", flag)?.optional(),
            notes: fields.get("notes", stripped(0, 5000))?.optional(),
        })
    }
}

async fn baseline_free(change: &mut Change, plan_id: &str, except: Option<&str>) -> Result<(), Stop> {
    let taken: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_capital_plan_scenario \
         WHERE plan_id = $1 AND is_baseline AND ($2::text IS NULL OR id <> $2))",
    )
    .bind(plan_id)
    .bind(except)
    .fetch_one(change.db())
    .await?;
    if taken { Err(MISSING) } else { Ok(()) }
}

async fn shown_scenario(change: &mut Change, scenario_id: &str) -> Result<Scenario, Stop> {
    sqlx::query_as(concat!(
        "SELECT t.id, t.plan_id, t.name, t.is_baseline, t.notes, ",
        moment!("t.created_at"),
        " AS created_at, ",
        moment!("t.updated_at"),
        " AS updated_at FROM oe_capital_plan_scenario t WHERE t.id = $1"
    ))
    .bind(scenario_id)
    .fetch_one(change.db())
    .await
    .map_err(failed)
}

/// The plan and the scenario of it that the path names, the plan locked.
async fn scenario_of_plan(ctx: &Ctx, change: &mut Change) -> Result<(String, Scenario), Stop> {
    let plan_id = locked_plan(ctx, change).await?;
    let scenario_id = ctx.id("scenario_id")?.to_owned();
    let found: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_capital_plan_scenario WHERE id = $1 AND plan_id = $2)")
            .bind(&scenario_id)
            .bind(&plan_id)
            .fetch_one(change.db())
            .await?;
    if !found {
        return Err(MISSING);
    }
    let scenario = shown_scenario(change, &scenario_id).await?;
    Ok((plan_id, scenario))
}

pub(crate) async fn create_scenario(
    ctx: Ctx,
    _: Principal,
    new: NewScenario,
    mut change: Change,
) -> Result<Written, Stop> {
    let plan_id = locked_plan(&ctx, &mut change).await?;
    if new.is_baseline {
        baseline_free(&mut change, &plan_id, None).await?;
    }
    let scenario_id = add_scenario(&mut change, &plan_id, &new.name, new.is_baseline, &new.notes).await?;
    let reply = Reply::json(&shown_scenario(&mut change, &scenario_id).await?)?.created();
    Ok(done(change, reply))
}

pub(crate) async fn patch_scenario(
    ctx: Ctx,
    _: Principal,
    new: ScenarioChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let (plan_id, old) = scenario_of_plan(&ctx, &mut change).await?;
    let scenario_id = old.id.0.clone();
    if new.is_baseline == Some(true) {
        baseline_free(&mut change, &plan_id, Some(&scenario_id)).await?;
    }
    let mut update = Update::new("oe_capital_plan_scenario");
    if let Some(name) = new.name {
        update.set("name", &old.name, name);
    }
    if let Some(is_baseline) = new.is_baseline {
        update.set("is_baseline", &old.is_baseline, is_baseline);
    }
    if let Some(notes) = new.notes {
        update.set("notes", &old.notes, notes);
    }
    update.run(&scenario_id, change.db()).await?;
    let reply = Reply::json(&shown_scenario(&mut change, &scenario_id).await?)?;
    Ok(done(change, reply))
}

pub(crate) async fn delete_scenario(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (plan_id, scenario) = scenario_of_plan(&ctx, &mut change).await?;
    if scenario.is_baseline {
        return Err(MISSING);
    }
    // An item the caller cannot see must live on in another scenario of the plan.
    let lost: bool = sqlx::query_scalar(concat!(
        "SELECT EXISTS (SELECT 1 FROM oe_capital_plan_item i WHERE i.scenario_id = $3 AND NOT ",
        visible!(),
        " AND NOT EXISTS (SELECT 1 FROM oe_capital_plan_item o \
             JOIN oe_capital_plan_scenario s ON s.id = o.scenario_id \
             WHERE s.plan_id = $4 AND s.id <> $3 AND o.project_id IS NOT DISTINCT FROM i.project_id \
             AND o.title = i.title AND o.priority = i.priority AND o.start_year = i.start_year \
             AND o.duration_years = i.duration_years AND o.total_cost = i.total_cost \
             AND o.status = i.status AND o.score IS NOT DISTINCT FROM i.score \
             AND COALESCE(NULLIF(o.phasing_json::text, 'null'), '[]')::jsonb \
                 = COALESCE(NULLIF(i.phasing_json::text, 'null'), '[]')::jsonb))"
    ))
    .bind(&user.id)
    .bind(user.is_admin())
    .bind(&scenario.id.0)
    .bind(&plan_id)
    .fetch_one(change.db())
    .await?;
    if lost {
        return Err(MISSING);
    }
    sqlx::query("DELETE FROM oe_capital_plan_scenario WHERE id = $1").bind(&scenario.id.0).execute(change.db()).await?;
    Ok(done(change, Reply::empty()))
}

// Items.

/// `ItemCreate`.
pub(crate) struct NewItem {
    title: String,
    project_id: Option<String>,
    priority: i32,
    start_year: i32,
    duration_years: i32,
    total_cost: String,
    phasing: Vec<String>,
    status: String,
    score: Option<i32>,
}

const ITEM_FIELDS: [&str; 9] =
    ["title", "project_id", "priority", "start_year", "duration_years", "total_cost", "phasing", "status", "score"];

impl Input for NewItem {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&ITEM_FIELDS)?;
        Ok(Self {
            title: fields.get("title", stripped(1, 255))?.required()?,
            project_id: fields.get("project_id", id)?.optional(),
            priority: fields.get("priority", number(1, 5))?.or(3)?,
            start_year: fields.get("start_year", year())?.required()?,
            duration_years: fields.get("duration_years", number(1, 30))?.or(1)?,
            total_cost: match fields.get("total_cost", money)? {
                Field::Absent => "0".to_owned(),
                sent => sent.required()?.to_string(),
            },
            phasing: fields.get("phasing", list(0, 30, fraction))?.optional().unwrap_or_default(),
            status: fields.get("status", item_status)?.or("proposed".to_owned())?,
            score: fields.get("score", number(0, 100))?.optional(),
        })
    }
}

/// `ItemPatch`.
pub(crate) struct ItemChange {
    title: Option<String>,
    project_id: Option<Option<String>>,
    priority: Option<i32>,
    start_year: Option<i32>,
    /// Sent, even as a `null`, it drops fractions that were given for another duration.
    duration_years: Option<Option<i32>>,
    total_cost: Option<Num>,
    phasing: Option<Vec<String>>,
    status: Option<String>,
    score: Option<Option<i32>>,
}

impl Input for ItemChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&ITEM_FIELDS)?;
        Ok(Self {
            title: fields.get("title", stripped(1, 255))?.optional(),
            project_id: fields.get("project_id", id)?.sent(),
            priority: fields.get("priority", number(1, 5))?.optional(),
            start_year: fields.get("start_year", year())?.optional(),
            duration_years: fields.get("duration_years", number(1, 30))?.sent(),
            total_cost: fields.get("total_cost", money)?.optional(),
            phasing: fields.get("phasing", list(0, 30, fraction))?.optional(),
            status: fields.get("status", item_status)?.optional(),
            score: fields.get("score", number(0, 100))?.sent(),
        })
    }
}

/// `ItemResponse`.
#[derive(Serialize, sqlx::FromRow)]
struct Item {
    id: Id,
    scenario_id: Id,
    project_id: Option<Id>,
    title: String,
    priority: i32,
    start_year: i32,
    duration_years: i32,
    total_cost: String,
    #[sqlx(skip)]
    phasing: Vec<String>,
    #[serde(skip)]
    stored_phasing: String,
    status: String,
    score: Option<i32>,
}

/// The fractions of a stored list, which holds them as the texts `str` made of them.
fn fractions(stored: &str) -> Result<Vec<String>, Stop> {
    if stored.trim() == "null" {
        return Ok(Vec::new());
    }
    let texts = json::texts(stored)?;
    let written = |text: &String| Num::read(text).ok().flatten().is_some_and(|number| &number.to_string() == text);
    if texts.iter().all(written) { Ok(texts) } else { Err(Stop::Forward("a stored fraction of another spelling")) }
}

impl Item {
    fn read(mut self) -> Result<Self, Stop> {
        self.phasing = fractions(&self.stored_phasing)?;
        Ok(self)
    }
}

/// `SELECT` of items `i`, with what follows it.
macro_rules! items {
    ($($tail:expr),+) => {
        concat!(
            "SELECT i.id, i.scenario_id, i.project_id, i.title, i.priority, i.start_year, i.duration_years, \
             i.total_cost::text AS total_cost, i.phasing_json::text AS stored_phasing, i.status, i.score \
             FROM oe_capital_plan_item i ",
            $($tail),+
        )
    };
}

async fn scenario_on_file(ctx: &Ctx, change: &mut Change) -> Result<String, Stop> {
    let scenario_id = ctx.id("scenario_id")?.to_owned();
    let found: Option<Id> = sqlx::query_scalar("SELECT id FROM oe_capital_plan_scenario WHERE id = $1 FOR UPDATE")
        .bind(&scenario_id)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    found.ok_or(MISSING)?;
    Ok(scenario_id)
}

/// A linked project must be on file, not archived, and open to the caller.
async fn reachable(change: &mut Change, user: &Principal, project: &str) -> Result<(), Stop> {
    let found: bool = sqlx::query_scalar(concat!(
        "SELECT EXISTS (SELECT 1 FROM oe_projects_project j WHERE j.id = $3 AND j.status <> 'archived' AND ",
        accessible!(),
        ")"
    ))
    .bind(&user.id)
    .bind(user.is_admin())
    .bind(project)
    .fetch_one(change.db())
    .await?;
    if found { Ok(()) } else { Err(MISSING) }
}

pub(crate) async fn create_item(ctx: Ctx, user: Principal, new: NewItem, mut change: Change) -> Result<Written, Stop> {
    let scenario_id = scenario_on_file(&ctx, &mut change).await?;
    if let Some(project) = &new.project_id {
        reachable(&mut change, &user, project).await?;
    }
    let item_id = new_id();
    sqlx::query(
        "INSERT INTO oe_capital_plan_item (id, scenario_id, project_id, title, priority, start_year, \
         duration_years, total_cost, phasing_json, status, score, created_at, updated_at) \
         SELECT $1, $2, $3, $4, $5, $6, $7, $8::text::numeric, $9::text::json, $10, $11, t, t \
         FROM clock_timestamp() t",
    )
    .bind(&item_id)
    .bind(&scenario_id)
    .bind(&new.project_id)
    .bind(&new.title)
    .bind(new.priority)
    .bind(new.start_year)
    .bind(new.duration_years)
    .bind(&new.total_cost)
    .bind(json::dumps(&Value::from(new.phasing.clone())))
    .bind(&new.status)
    .bind(new.score)
    .execute(change.db())
    .await?;
    // Python answers with the values as they were sent.
    let reply = Reply::json(&Item {
        id: Id(item_id),
        scenario_id: Id(scenario_id),
        project_id: new.project_id.map(Id),
        title: new.title,
        priority: new.priority,
        start_year: new.start_year,
        duration_years: new.duration_years,
        total_cost: new.total_cost,
        phasing: new.phasing,
        stored_phasing: String::new(),
        status: new.status,
        score: new.score,
    })?
    .created();
    Ok(done(change, reply))
}

/// The item in the path, locked, if the caller may see it.
async fn seen_item(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Item, Stop> {
    let item: Option<Item> = sqlx::query_as(items!("WHERE i.id = $3 AND ", visible!(), " FOR UPDATE OF i"))
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(ctx.id("item_id")?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    item.ok_or(MISSING)?.read()
}

pub(crate) async fn patch_item(
    ctx: Ctx,
    user: Principal,
    new: ItemChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let mut item = seen_item(&ctx, &user, &mut change).await?;
    if let Some(Some(project)) = &new.project_id {
        reachable(&mut change, &user, project).await?;
    }
    let mut update = Update::new("oe_capital_plan_item");
    if let Some(title) = new.title {
        update.set("title", &item.title, title.clone());
        item.title = title;
    }
    if let Some(project) = new.project_id {
        if item.project_id.as_ref().map(|id| &id.0) != project.as_ref() {
            update.put("project_id", project.clone(), "");
        }
        item.project_id = project.map(Id);
    }
    if let Some(priority) = new.priority {
        update.set("priority", &item.priority, priority);
        item.priority = priority;
    }
    if let Some(start_year) = new.start_year {
        update.set("start_year", &item.start_year, start_year);
        item.start_year = start_year;
    }
    let lasts = new.duration_years.is_some();
    if let Some(Some(duration)) = new.duration_years {
        update.set("duration_years", &item.duration_years, duration);
        item.duration_years = duration;
    }
    if let Some(cost) = new.total_cost {
        let old = Num::read(&item.total_cost)?.ok_or(Stop::Forward("a stored amount that is no number"))?;
        // Python compares by value and answers with what was sent.
        if old.compare(cost)? != std::cmp::Ordering::Equal {
            update.put("total_cost", cost.to_string(), "::text::numeric");
        }
        item.total_cost = cost.to_string();
    }
    if let Some(status) = new.status {
        update.set("status", &item.status, status.clone());
        item.status = status;
    }
    if let Some(score) = new.score {
        if item.score != score {
            update.put("score", score, "");
        }
        item.score = score;
    }
    // A new duration without new fractions drops the old ones.
    let phasing = new.phasing.or_else(|| (lasts && !item.phasing.is_empty()).then(Vec::new));
    if let Some(phasing) = phasing {
        if item.phasing != phasing {
            update.put("phasing_json", json::dumps(&Value::from(phasing.clone())), "::text::json");
        }
        item.phasing = phasing;
    }
    update.run(&item.id.0, change.db()).await?;
    let reply = Reply::json(&item)?;
    Ok(done(change, reply))
}

pub(crate) async fn delete_item(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let item = seen_item(&ctx, &user, &mut change).await?;
    sqlx::query("DELETE FROM oe_capital_plan_item WHERE id = $1").bind(&item.id.0).execute(change.db()).await?;
    Ok(done(change, Reply::empty()))
}

/// `ApplyStatuses`: the id and the status of each.
pub(crate) struct Statuses(Vec<(String, String)>);

fn status_change(value: &Value) -> Option<(String, String)> {
    let fields = Fields::of(value)?;
    fields.only_known(&["id", "status"]).ok()?;
    Some((fields.get("id", id).ok()?.required().ok()?, fields.get("status", item_status).ok()?.required().ok()?))
}

impl Input for Statuses {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["items"])?;
        Ok(Self(fields.get("items", list(1, 1000, status_change))?.required()?))
    }
}

pub(crate) async fn apply_statuses(
    ctx: Ctx,
    user: Principal,
    new: Statuses,
    mut change: Change,
) -> Result<Written, Stop> {
    let scenario_id = scenario_on_file(&ctx, &mut change).await?;
    // Of an item named twice the last status counts.
    let wanted: std::collections::BTreeMap<String, String> = new.0.into_iter().collect();
    let (ids, statuses): (Vec<String>, Vec<String>) = wanted.into_iter().unzip();
    let found: i64 = sqlx::query_scalar(concat!(
        "SELECT count(*) FROM oe_capital_plan_item i WHERE i.scenario_id = $3 AND i.id = ANY($4) AND ",
        visible!()
    ))
    .bind(&user.id)
    .bind(user.is_admin())
    .bind(&scenario_id)
    .bind(&ids)
    .fetch_one(change.db())
    .await?;
    if usize::try_from(found).ok() != Some(ids.len()) {
        return Err(MISSING);
    }
    sqlx::query(
        "UPDATE oe_capital_plan_item i SET status = r.status, updated_at = clock_timestamp() \
         FROM unnest($2::text[], $3::text[]) AS r (id, status) \
         WHERE i.id = r.id AND i.scenario_id = $1 AND i.status <> r.status",
    )
    .bind(&scenario_id)
    .bind(&ids)
    .bind(&statuses)
    .execute(change.db())
    .await?;
    let listed: Vec<Item> = sqlx::query_as(items!(
        "WHERE i.scenario_id = $3 AND ",
        visible!(),
        " ORDER BY i.priority, i.start_year, i.title, i.id"
    ))
    .bind(&user.id)
    .bind(user.is_admin())
    .bind(&scenario_id)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let listed = listed.into_iter().map(Item::read).collect::<Result<Vec<_>, _>>()?;
    let reply = Reply::json(&listed)?;
    Ok(done(change, reply))
}
