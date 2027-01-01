//! Removing a candidate, the market sounding log and the state of a framework agreement. Refusals
//! are translated by Python, so they are left to Python.

use http::Method;
use oe_core::{
    Access, Activity, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update,
    Written,
    body::{Field, day, flag, id, list, one_of, stripped, whole},
    new_id,
    stored::failed,
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value};

use crate::frameworks;

const REFUSED: Stop = Stop::Forward("Python translates this refusal");
const MANAGE: &str = "procurement_concept.manage";
const METHODS: [&str; 4] = ["survey", "meeting", "rfi", "notice"];
const CAPACITY: [&str; 4] = ["ample", "adequate", "tight", "insufficient"];
const PRICES: [&str; 4] = ["below_estimate", "in_line", "above_estimate", "unknown"];
const SOUNDING_FIELDS: [&str; 11] = [
    "package_ids",
    "trade",
    "held_on",
    "method",
    "participant_candidate_ids",
    "findings",
    "capacity_signal",
    "price_signal",
    "lead_time_signal_days",
    "mitigation",
    "resplit",
];

pub(crate) fn routes(module: Module) -> Module {
    let of_project = Access::Project { permission: Some("procurement_concept.edit"), rule: Rule::Shared };
    let framework = Access::NoProject {
        permission: Some("procurement_concept.frameworks.manage"),
        reason: "an agreement belongs to the company that made it",
    };
    module
        .write_body(
            "add_candidate",
            Method::POST,
            "/api/v1/procurement-concept/projects/{project_id}/packages/{package_id}/candidates",
            of_project,
            State::On,
            add_candidate,
        )
        .write_body(
            "patch_candidate",
            Method::PATCH,
            "/api/v1/procurement-concept/projects/{project_id}/candidates/{candidate_id}",
            of_project,
            State::On,
            patch_candidate,
        )
        .write(
            "delete_candidate",
            Method::DELETE,
            "/api/v1/procurement-concept/projects/{project_id}/candidates/{candidate_id}",
            of_project,
            State::On,
            delete_candidate,
        )
        .write_body(
            "create_sounding",
            Method::POST,
            "/api/v1/procurement-concept/projects/{project_id}/market-soundings",
            of_project,
            State::On,
            create_sounding,
        )
        .write_body(
            "patch_sounding",
            Method::PATCH,
            "/api/v1/procurement-concept/projects/{project_id}/market-soundings/{sounding_id}",
            of_project,
            State::On,
            patch_sounding,
        )
        .write_body(
            "framework_state",
            Method::POST,
            "/api/v1/procurement-concept/frameworks/{framework_id}/state",
            framework,
            State::On,
            framework_state,
        )
}

fn logged(entity_type: &'static str, entity_id: &str, action: &'static str) -> Activity {
    Activity {
        entity_type,
        entity_id: entity_id.to_owned(),
        action,
        module: Some("procurement_concept"),
        metadata: Map::new(),
    }
}

/// Who holds the permission steers. Who else does depends on the procurement area, which Python reads.
async fn delete_candidate(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    if !ctx.holds(&user, MANAGE)? {
        return Err(Stop::Forward("the procurement area says who else steers"));
    }
    let candidate = ctx.id("candidate_id")?;
    let done = sqlx::query("DELETE FROM oe_procurement_concept_candidate WHERE id = $1 AND project_id = $2")
        .bind(candidate)
        .bind(ctx.project()?)
        .execute(change.db())
        .await?;
    if done.rows_affected() == 0 {
        return Err(REFUSED);
    }
    let history = History::Rows(vec![logged("procurement_candidate", candidate, "deleted")]);
    Ok(change.done(Reply::empty(), history, Events::Silent("no event is published")))
}

/// A field of a change: `_In` refuses a `null` for it.
fn given<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Absent => Ok(None),
        Field::Null => Err(REFUSED),
        Field::Is(value) => Ok(Some(value)),
    }
}

/// `SoundingPatch`, which a new sounding reads too.
pub struct Sent {
    package_ids: Option<Vec<String>>,
    trade: Option<String>,
    held_on: Option<String>,
    method: Option<String>,
    participants: Option<Vec<String>>,
    findings: Option<String>,
    capacity: Option<String>,
    price: Option<String>,
    lead: Option<Option<i32>>,
    mitigation: Option<String>,
    resplit: Option<bool>,
}

impl Input for Sent {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&SOUNDING_FIELDS)?;
        let text = |name: &str, most| given(fields.get(name, stripped(0, most))?);
        let choice = |name: &str, allowed| given(fields.get(name, one_of(allowed))?);
        let date = |value: &Value| day(value).and_then(|_| value.as_str().map(str::to_owned));
        let lead = fields.get("lead_time_signal_days", whole(0, 1500))?.sent();
        let narrow = |days| i32::try_from(days).map_err(|_| Stop::Forward("days out of reach"));
        Ok(Self {
            package_ids: given(fields.get("package_ids", list(0, 100, id))?)?,
            trade: text("trade", 120)?,
            held_on: given(fields.get("held_on", date)?)?,
            method: choice("method", &METHODS)?,
            participants: given(fields.get("participant_candidate_ids", list(0, 200, id))?)?,
            findings: text("findings", 8000)?,
            capacity: choice("capacity_signal", &CAPACITY)?,
            price: choice("price_signal", &PRICES)?,
            lead: lead.map(|days| days.map(narrow).transpose()).transpose()?,
            mitigation: text("mitigation", 4000)?,
            resplit: given(fields.get("resplit", flag)?)?,
        })
    }
}

/// `_sounding_out`
#[derive(Serialize)]
struct Sounding {
    id: String,
    package_ids: Vec<String>,
    trade: String,
    held_on: String,
    method: String,
    participant_candidate_ids: Vec<String>,
    findings: String,
    capacity_signal: String,
    price_signal: String,
    lead_time_signal_days: Option<i32>,
    mitigation: String,
    resplit: bool,
    unmitigated: bool,
}

impl Sounding {
    fn judged(mut self) -> Self {
        let short = matches!(self.capacity_signal.as_str(), "tight" | "insufficient");
        self.unmitigated = short && py_strip(&self.mitigation).is_empty() && !self.resplit;
        self
    }
}

fn json_list(items: &[String]) -> String {
    Value::from(items.to_vec()).to_string()
}

const CONCEPT: &str = "SELECT 1 FROM oe_procurement_concept_concept WHERE project_id = $1";
const PACKAGES_HERE: &str = "\
    SELECT NOT EXISTS (SELECT 1 FROM json_array_elements_text($2::text::json) w(id) WHERE NOT EXISTS \
        (SELECT 1 FROM oe_procurement_concept_award_package p WHERE p.id = w.id AND p.project_id = $1))";
const CANDIDATES_HERE: &str = "\
    SELECT NOT EXISTS (SELECT 1 FROM json_array_elements_text($2::text::json) w(id) WHERE NOT EXISTS \
        (SELECT 1 FROM oe_procurement_concept_candidate c WHERE c.id = w.id AND c.project_id = $1))";

/// The project has a concept, and every package and candidate named is one of its own.
async fn references(ctx: &Ctx, sent: &Sent, change: &mut Change) -> Result<(), Stop> {
    let project = ctx.project()?;
    let concept: Option<i32> = sqlx::query_scalar(CONCEPT).bind(project).fetch_optional(change.db()).await?;
    concept.ok_or(REFUSED)?;
    for (sql, named) in [(PACKAGES_HERE, &sent.package_ids), (CANDIDATES_HERE, &sent.participants)] {
        let Some(named) = named else { continue };
        let here: bool = sqlx::query_scalar(sql).bind(project).bind(json_list(named)).fetch_one(change.db()).await?;
        if !here {
            return Err(REFUSED);
        }
    }
    Ok(())
}

async fn create_sounding(ctx: Ctx, user: Principal, sent: Sent, mut change: Change) -> Result<Written, Stop> {
    let held_on = sent.held_on.clone().ok_or(REFUSED)?;
    references(&ctx, &sent, &mut change).await?;
    let row = Sounding {
        id: new_id(),
        package_ids: sent.package_ids.unwrap_or_default(),
        trade: sent.trade.unwrap_or_default(),
        held_on,
        method: sent.method.unwrap_or_else(|| "meeting".to_owned()),
        participant_candidate_ids: sent.participants.unwrap_or_default(),
        findings: sent.findings.unwrap_or_default(),
        capacity_signal: sent.capacity.unwrap_or_else(|| "adequate".to_owned()),
        price_signal: sent.price.unwrap_or_else(|| "unknown".to_owned()),
        lead_time_signal_days: sent.lead.flatten(),
        mitigation: sent.mitigation.unwrap_or_default(),
        resplit: sent.resplit.unwrap_or(false),
        unmitigated: false,
    }
    .judged();
    sqlx::query(
        "INSERT INTO oe_procurement_concept_sounding (id, created_at, updated_at, project_id, package_ids, trade, \
         held_on, method, participant_candidate_ids, findings, capacity_signal, price_signal, \
         lead_time_signal_days, mitigation, resplit, created_by) \
         SELECT $1, now, now, $2, $3::text::json, $4, $5, $6, $7::text::json, $8, $9, $10, $11, $12, $13, $14 \
         FROM clock_timestamp() now",
    )
    .bind(&row.id)
    .bind(ctx.project()?)
    .bind(json_list(&row.package_ids))
    .bind(&row.trade)
    .bind(&row.held_on)
    .bind(&row.method)
    .bind(json_list(&row.participant_candidate_ids))
    .bind(&row.findings)
    .bind(&row.capacity_signal)
    .bind(&row.price_signal)
    .bind(row.lead_time_signal_days)
    .bind(&row.mitigation)
    .bind(row.resplit)
    .bind(&user.id)
    .execute(change.db())
    .await
    .map_err(failed)?;
    let history = History::Rows(vec![logged("procurement_sounding", &row.id, "created")]);
    let reply = Reply::json(&row)?.created();
    Ok(change.done(reply, history, Events::Silent("no event is published")))
}

#[derive(sqlx::FromRow)]
struct Held {
    package_ids: String,
    trade: String,
    held_on: String,
    method: String,
    participant_candidate_ids: String,
    findings: String,
    capacity_signal: String,
    price_signal: String,
    lead_time_signal_days: Option<i32>,
    mitigation: String,
    resplit: bool,
}

const HELD: &str = "\
    SELECT package_ids::text AS package_ids, trade, held_on, method, \
           participant_candidate_ids::text AS participant_candidate_ids, findings, capacity_signal, price_signal, \
           lead_time_signal_days, mitigation, resplit \
      FROM oe_procurement_concept_sounding WHERE id = $1 AND project_id = $2 FOR UPDATE";

/// A JSON column as Python compares it: by the list, not by the text.
fn names(
    changes: &mut Update,
    column: &'static str,
    stored: &str,
    new: Option<Vec<String>>,
) -> Result<Vec<String>, Stop> {
    let old: Vec<String> = serde_json::from_str(stored).map_err(|_| Stop::Forward("a list of another form"))?;
    let Some(new) = new else { return Ok(old) };
    if new != old {
        changes.put(column, json_list(&new), "::text::json");
    }
    Ok(new)
}

fn over(changes: &mut Update, column: &'static str, old: String, new: Option<String>) -> String {
    let Some(new) = new else { return old };
    changes.set(column, &old, new.clone());
    new
}

async fn patch_sounding(ctx: Ctx, _: Principal, sent: Sent, mut change: Change) -> Result<Written, Stop> {
    references(&ctx, &sent, &mut change).await?;
    let sounding = ctx.id("sounding_id")?;
    let held: Option<Held> =
        sqlx::query_as(HELD).bind(sounding).bind(ctx.project()?).fetch_optional(change.db()).await?;
    let held = held.ok_or(REFUSED)?;
    let mut changes = Update::new("oe_procurement_concept_sounding");
    let lead = sent.lead.unwrap_or(held.lead_time_signal_days);
    changes.set("lead_time_signal_days", &held.lead_time_signal_days, lead);
    let resplit = sent.resplit.unwrap_or(held.resplit);
    changes.set("resplit", &held.resplit, resplit);
    let row = Sounding {
        id: sounding.to_owned(),
        package_ids: names(&mut changes, "package_ids", &held.package_ids, sent.package_ids)?,
        trade: over(&mut changes, "trade", held.trade, sent.trade),
        held_on: over(&mut changes, "held_on", held.held_on, sent.held_on),
        method: over(&mut changes, "method", held.method, sent.method),
        participant_candidate_ids: names(
            &mut changes,
            "participant_candidate_ids",
            &held.participant_candidate_ids,
            sent.participants,
        )?,
        findings: over(&mut changes, "findings", held.findings, sent.findings),
        capacity_signal: over(&mut changes, "capacity_signal", held.capacity_signal, sent.capacity),
        price_signal: over(&mut changes, "price_signal", held.price_signal, sent.price),
        lead_time_signal_days: lead,
        mitigation: over(&mut changes, "mitigation", held.mitigation, sent.mitigation),
        resplit,
        unmitigated: false,
    }
    .judged();
    changes.run(sounding, change.db()).await?;
    let history = History::Rows(vec![logged("procurement_sounding", sounding, "updated")]);
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, history, Events::Silent("no event is published")))
}

pub struct Target(&'static str);

impl Input for Target {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["target"])?;
        let sent = fields.get("target", one_of(&["active", "expired", "exhausted", "terminated"]))?.required()?;
        Ok(Self(match sent.as_str() {
            "active" => "active",
            "expired" => "expired",
            "exhausted" => "exhausted",
            _ => "terminated",
        }))
    }
}

async fn framework_state(ctx: Ctx, user: Principal, new: Target, mut change: Change) -> Result<Written, Stop> {
    let framework = ctx.id("framework_id")?;
    // A token with a tenant of its own never gets here: the tenant is the user.
    let version: Option<i32> = sqlx::query_scalar(
        "SELECT version FROM oe_procurement_concept_framework WHERE id = $1 AND tenant_id = $2 FOR UPDATE",
    )
    .bind(framework)
    .bind(&user.id)
    .fetch_optional(change.db())
    .await?;
    let version = version.ok_or(REFUSED)?;
    let mut row = frameworks::own(&ctx, &user).await?;
    if !frameworks::next(&row.state).contains(&new.0) {
        return Err(REFUSED);
    }
    let mut changes = Update::new("oe_procurement_concept_framework");
    changes.put("state", new.0, "");
    changes.put("version", version + 1, "");
    changes.run(framework, change.db()).await?;
    let history = History::Moved {
        row: logged("procurement_framework", framework, new.0),
        from: std::mem::replace(&mut row.state, new.0.to_owned()),
        to: new.0.to_owned(),
    };
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, history, Events::Silent("no event is published")))
}

const SOURCES: [&str; 4] = ["market_sounding", "own_list", "framework", "public_notice"];
const LISTS: [&str; 3] = ["long", "short", "excluded"];
const CANDIDATE_FIELDS: [&str; 8] = [
    "subcontractor_id",
    "vendor_id",
    "free_name",
    "source",
    "list",
    "decision_rationale",
    "conflict_of_interest_declared",
    "conflict_note",
];

/// `CandidatePatch`, which a new candidate reads too. Only the two companies may be cleared.
pub struct Bidder {
    subcontractor: Option<Option<String>>,
    vendor: Option<Option<String>>,
    free_name: Option<String>,
    source: Option<String>,
    list: Option<String>,
    rationale: Option<String>,
    conflict: Option<bool>,
    conflict_note: Option<String>,
}

impl Input for Bidder {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&CANDIDATE_FIELDS)?;
        let text = |name: &str, most| given(fields.get(name, stripped(0, most))?);
        let choice = |name: &str, allowed| given(fields.get(name, one_of(allowed))?);
        Ok(Self {
            subcontractor: fields.get("subcontractor_id", id)?.sent(),
            vendor: fields.get("vendor_id", id)?.sent(),
            free_name: text("free_name", 255)?,
            source: choice("source", &SOURCES)?,
            list: choice("list", &LISTS)?,
            rationale: text("decision_rationale", 4000)?,
            conflict: given(fields.get("conflict_of_interest_declared", flag)?)?,
            conflict_note: text("conflict_note", 4000)?,
        })
    }
}

#[derive(sqlx::FromRow)]
struct Candidate {
    package_id: String,
    subcontractor_id: Option<String>,
    vendor_id: Option<String>,
    free_name: String,
    source: String,
    list_kind: String,
    decision_rationale: String,
    conflict_of_interest_declared: bool,
    conflict_note: String,
}

#[derive(Serialize)]
struct Listed<'a> {
    id: &'a str,
    list: &'a str,
}

const BIDDER: &str = "\
    SELECT package_id, subcontractor_id, vendor_id, free_name, source, list_kind, decision_rationale, \
           conflict_of_interest_declared, conflict_note \
      FROM oe_procurement_concept_candidate WHERE id = $1 AND project_id = $2 FOR UPDATE";
const COMPANIES: &str = "\
    SELECT ($1::text IS NULL OR EXISTS (SELECT 1 FROM oe_subcontractors_subcontractor WHERE id = $1)) \
       AND ($2::text IS NULL OR EXISTS (SELECT 1 FROM oe_supplier_catalogs_vendor WHERE id = $2))";
const TWICE: &str = "\
    SELECT EXISTS (SELECT 1 FROM oe_procurement_concept_candidate \
        WHERE package_id = $1 AND id <> $2 AND (subcontractor_id = $3 OR vendor_id = $4))";

/// `_require_company` and `_check_list_change`, whose refusals Python translates.
async fn admissible(db: &mut sqlx::PgConnection, row: &Candidate) -> Result<(), Stop> {
    let known: bool =
        sqlx::query_scalar(COMPANIES).bind(&row.subcontractor_id).bind(&row.vendor_id).fetch_one(db).await?;
    let registered = row.subcontractor_id.is_some() || row.vendor_id.is_some();
    let without_reason = row.list_kind == "excluded" && py_strip(&row.decision_rationale).is_empty();
    let unregistered = row.list_kind == "short" && !registered;
    let nameless = !registered && py_strip(&row.free_name).is_empty();
    if !known || without_reason || unregistered || nameless {
        return Err(REFUSED);
    }
    Ok(())
}

fn steers(ctx: &Ctx, user: &Principal) -> Result<(), Stop> {
    if ctx.holds(user, MANAGE)? {
        return Ok(());
    }
    Err(Stop::Forward("the procurement area says who else steers"))
}

async fn add_candidate(ctx: Ctx, user: Principal, sent: Bidder, mut change: Change) -> Result<Written, Stop> {
    let package = ctx.id("package_id")?;
    let here: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_procurement_concept_award_package WHERE id = $1 AND project_id = $2)",
    )
    .bind(package)
    .bind(ctx.project()?)
    .fetch_one(change.db())
    .await?;
    if !here {
        return Err(REFUSED);
    }
    let row = Candidate {
        package_id: package.to_owned(),
        subcontractor_id: sent.subcontractor.flatten(),
        vendor_id: sent.vendor.flatten(),
        free_name: sent.free_name.unwrap_or_default(),
        source: sent.source.unwrap_or_else(|| "own_list".to_owned()),
        list_kind: sent.list.unwrap_or_else(|| "long".to_owned()),
        decision_rationale: sent.rationale.unwrap_or_default(),
        conflict_of_interest_declared: sent.conflict.unwrap_or(false),
        conflict_note: sent.conflict_note.unwrap_or_default(),
    };
    if row.list_kind != "long" {
        steers(&ctx, &user)?;
    }
    admissible(change.db(), &row).await?;
    let id = new_id();
    let inserted = sqlx::query(
        "INSERT INTO oe_procurement_concept_candidate (id, created_at, updated_at, project_id, package_id, \
         subcontractor_id, vendor_id, free_name, source, list_kind, decision_rationale, \
         conflict_of_interest_declared, conflict_note) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11 FROM clock_timestamp() now \
         ON CONFLICT DO NOTHING",
    )
    .bind(&id)
    .bind(ctx.project()?)
    .bind(&row.package_id)
    .bind(&row.subcontractor_id)
    .bind(&row.vendor_id)
    .bind(&row.free_name)
    .bind(&row.source)
    .bind(&row.list_kind)
    .bind(&row.decision_rationale)
    .bind(row.conflict_of_interest_declared)
    .bind(&row.conflict_note)
    .execute(change.db())
    .await
    .map_err(failed)?;
    if inserted.rows_affected() == 0 {
        return Err(REFUSED);
    }
    let history = History::Rows(vec![logged("procurement_candidate", &id, "created")]);
    let reply = Reply::json(&Listed { id: &id, list: &row.list_kind })?.created();
    Ok(change.done(reply, history, Events::Silent("no event is published")))
}

async fn patch_candidate(ctx: Ctx, user: Principal, sent: Bidder, mut change: Change) -> Result<Written, Stop> {
    let candidate = ctx.id("candidate_id")?;
    let held: Option<Candidate> =
        sqlx::query_as(BIDDER).bind(candidate).bind(ctx.project()?).fetch_optional(change.db()).await?;
    let held = held.ok_or(REFUSED)?;
    if sent.list.as_ref().is_some_and(|list| *list != held.list_kind) {
        steers(&ctx, &user)?;
    }
    let mut changes = Update::new("oe_procurement_concept_candidate");
    let subcontractor = sent.subcontractor.unwrap_or_else(|| held.subcontractor_id.clone());
    changes.set("subcontractor_id", &held.subcontractor_id, subcontractor.clone());
    let vendor = sent.vendor.unwrap_or_else(|| held.vendor_id.clone());
    changes.set("vendor_id", &held.vendor_id, vendor.clone());
    let declared = sent.conflict.unwrap_or(held.conflict_of_interest_declared);
    changes.set("conflict_of_interest_declared", &held.conflict_of_interest_declared, declared);
    let row = Candidate {
        package_id: held.package_id,
        subcontractor_id: subcontractor,
        vendor_id: vendor,
        free_name: over(&mut changes, "free_name", held.free_name, sent.free_name),
        source: over(&mut changes, "source", held.source, sent.source),
        list_kind: over(&mut changes, "list_kind", held.list_kind, sent.list),
        decision_rationale: over(&mut changes, "decision_rationale", held.decision_rationale, sent.rationale),
        conflict_of_interest_declared: declared,
        conflict_note: over(&mut changes, "conflict_note", held.conflict_note, sent.conflict_note),
    };
    admissible(change.db(), &row).await?;
    let twice: bool = sqlx::query_scalar(TWICE)
        .bind(&row.package_id)
        .bind(candidate)
        .bind(&row.subcontractor_id)
        .bind(&row.vendor_id)
        .fetch_one(change.db())
        .await?;
    if twice {
        return Err(REFUSED);
    }
    changes.run(candidate, change.db()).await?;
    let history = History::Rows(vec![logged("procurement_candidate", candidate, "updated")]);
    let reply = Reply::json(&Listed { id: candidate, list: &row.list_kind })?;
    Ok(change.done(reply, history, Events::Silent("no event is published")))
}
