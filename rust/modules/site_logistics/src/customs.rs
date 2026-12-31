//! Customs cases and their goods lines. The checklist of a case follows its incoterm and its lines.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Entry, Event, Events, Fields, History, Input, Module, Outcome, Principal, Reply,
    Rule, State, Stop, Update, Written,
    body::{flag as boolean, id, one_of, stripped, whole},
    new_id,
    num::Num,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{
    NAME,
    documents::{Document, reopen},
    lists::page,
    plan::{Flag, Machine, Moves, flag, may, moves},
    planned,
    registers::{audit, catalogue, date, entry, linked, some},
    values::{bounded, same_number, site_today, start},
};

const CUSTOMS: Machine = &[
    ("open", &["documents_complete"]),
    ("documents_complete", &["declared", "open"]),
    ("declared", &["cleared", "held"]),
    ("held", &["declared", "cleared"]),
    ("cleared", &["closed"]),
    ("closed", &[]),
];
const CHECKLIST: &[&str] = &["direction", "incoterm", "transport_mode"];
const PURCHASE_ORDER: &str = "SELECT project_id FROM oe_procurement_po WHERE id = $1";

/// `_guard_case_open`: why a case takes no change to its lines, or to its documents.
pub(crate) fn closed_to_change(state: &str, documents: bool) -> Option<&'static str> {
    match state {
        "cleared" | "closed" => Some("customs_closed"),
        "open" | "documents_complete" => None,
        "held" if documents => None,
        _ => Some("customs_declared"),
    }
}

/// The state of the case of the path or of a row of it.
pub(crate) async fn state_of(ctx: &Ctx, case: &str) -> Result<String, Stop> {
    sqlx::query_scalar("SELECT state FROM oe_site_logistics_customs_case WHERE id = $1 AND project_id = $2")
        .bind(case)
        .bind(ctx.project()?)
        .fetch_optional(&ctx.pool)
        .await?
        .ok_or_else(|| planned(StatusCode::NOT_FOUND, "customs_not_found", ctx.language))
}

pub(crate) fn declare(module: Module) -> Module {
    let read = Access::Project { rule: Rule::Shared, permission: Some("site_logistics.read") };
    let write = Access::Project { rule: Rule::Shared, permission: Some("site_logistics.write") };
    macro_rules! path {
        ($tail:literal) => {
            concat!("/api/v1/site-logistics/projects/{project_id}/", $tail)
        };
    }
    module
        .get("plan_list_customs", path!("customs"), read, State::On, list_customs)
        .get("plan_get_customs", path!("customs/{case_id}"), read, State::On, get_customs)
        .get("plan_list_lines", path!("customs/{case_id}/lines"), read, State::On, list_lines)
        .write_body("plan_create_customs", Method::POST, path!("customs"), write, State::On, create_customs)
        .write_body("plan_update_customs", Method::PATCH, path!("customs/{case_id}"), write, State::On, update_customs)
        .write_body(
            "plan_transition_customs",
            Method::POST,
            path!("customs/{case_id}/transition"),
            write,
            State::On,
            transition_customs,
        )
        .write_body("plan_create_line", Method::POST, path!("customs/{case_id}/lines"), write, State::On, create_line)
        .write_body("plan_update_line", Method::PATCH, path!("customs-lines/{line_id}"), write, State::On, update_line)
        .write("plan_delete_line", Method::DELETE, path!("customs-lines/{line_id}"), write, State::On, delete_line)
}

#[derive(Serialize)]
struct Steps {
    edit: Flag,
    frozen_fields: &'static [&'static str],
    delete: Flag,
    transitions: Moves,
    add_line: Flag,
    add_document: Flag,
}

#[derive(Serialize, FromRow)]
struct Case {
    id: Id,
    direction: String,
    title: String,
    incoterm: String,
    incoterm_version: String,
    named_place: String,
    transport_mode: Option<String>,
    country_of_origin: Option<String>,
    country_of_destination: Option<String>,
    declarant_party: Option<String>,
    broker_name: String,
    customs_value: Option<String>,
    currency: Option<String>,
    #[sqlx(skip)]
    values_hidden: bool,
    declaration_ref: String,
    cleared_on: Option<String>,
    po_id: Option<Id>,
    state: String,
    #[sqlx(skip)]
    #[serde(skip_serializing_if = "Option::is_none")]
    incoterm_card: Option<Value>,
    #[sqlx(skip)]
    #[serde(skip_serializing_if = "Option::is_none")]
    lines: Option<Vec<Line>>,
    #[sqlx(skip)]
    #[serde(skip_serializing_if = "Option::is_none")]
    documents: Option<Vec<Document>>,
    #[sqlx(skip)]
    can: Option<Steps>,
}

/// What `can` of a case reads of its checklist.
#[derive(Clone, Copy)]
struct Paper {
    missing: bool,
    lines: i64,
}

async fn paper(db: &mut PgConnection, case: &str) -> Result<Paper, Stop> {
    let (missing, lines): (bool, i64) = sqlx::query_as(
        "SELECT EXISTS (SELECT 1 FROM oe_site_logistics_customs_document \
                         WHERE customs_case_id = $1 AND required AND state = 'missing'), \
                (SELECT count(*) FROM oe_site_logistics_customs_line WHERE customs_case_id = $1)",
    )
    .bind(case)
    .fetch_one(db)
    .await?;
    Ok(Paper { missing, lines })
}

/// `incoterm_of`. A case of another revision of the rules is read from other catalogues, by Python.
fn incoterm<'a>(body: &'a Value, case: &Case) -> Result<Option<&'a Value>, Stop> {
    if body.get("incoterm_version").and_then(Value::as_str) != Some(case.incoterm_version.as_str()) {
        return Err(Stop::Forward("a case of another revision of the incoterms"));
    }
    Ok(entry(body, "incoterms", &case.incoterm))
}

impl Case {
    fn open(&self) -> bool {
        matches!(self.state.as_str(), "open" | "documents_complete")
    }

    fn allow(&mut self, write: bool, sees: bool, body: &Value, paper: Paper) -> Result<(), Stop> {
        self.values_hidden = !sees;
        if !sees {
            (self.customs_value, self.currency) = (None, None);
        }
        let known = incoterm(body, self)?.is_some();
        let over = matches!(self.state.as_str(), "cleared" | "closed");
        let frozen: &'static [&'static str] = if over || self.open() { &[] } else { CHECKLIST };
        self.can = Some(Steps {
            edit: flag(write, over.then_some("customs_closed"), true),
            frozen_fields: frozen,
            delete: flag(write, (!self.open()).then_some("customs_declared"), true),
            transitions: moves(CUSTOMS, &self.state, write, |target| {
                if !matches!(target, "documents_complete" | "declared") {
                    return None;
                }
                if paper.missing {
                    Some("required_document_missing")
                } else if paper.lines == 0 {
                    Some("customs_without_lines")
                } else {
                    (target == "declared" && !known).then_some("incoterm_unknown")
                }
            }),
            add_line: flag(write, closed_to_change(&self.state, false), true),
            add_document: flag(write, closed_to_change(&self.state, true), true),
        });
        Ok(())
    }
}

macro_rules! cases {
    ($rest:literal) => {
        concat!(
            "SELECT id, direction, title, incoterm, incoterm_version, \
                    named_place, transport_mode, country_of_origin, country_of_destination, declarant_party, \
                    broker_name, customs_value::text AS customs_value, currency, declaration_ref, \
                    cleared_on::text AS cleared_on, po_id, state \
               FROM oe_site_logistics_customs_case ",
            $rest
        )
    };
}

#[derive(Serialize)]
struct Both {
    edit: Flag,
    delete: Flag,
}

#[derive(Serialize, FromRow)]
struct Line {
    id: Id,
    customs_case_id: Id,
    description: String,
    hs_code: String,
    commodity_code_id: Option<Id>,
    quantity: Option<String>,
    unit: String,
    net_mass_kg: Option<String>,
    value: Option<String>,
    currency: Option<String>,
    origin_country: Option<String>,
    preferential_origin: bool,
    sort_order: i32,
    #[sqlx(skip)]
    can: Option<Both>,
}

impl Line {
    fn allow(&mut self, write: bool, sees: bool, case: &str) {
        if !sees {
            (self.value, self.currency) = (None, None);
        }
        let why = closed_to_change(case, false);
        self.can = Some(Both { edit: flag(write, why, true), delete: flag(write, why, true) });
    }
}

macro_rules! lines {
    ($rest:literal) => {
        concat!(
            "SELECT id, customs_case_id, description, hs_code, commodity_code_id, quantity::text AS quantity, unit, \
                    net_mass_kg::text AS net_mass_kg, value::text AS value, currency, origin_country, \
                    preferential_origin, sort_order \
               FROM oe_site_logistics_customs_line ",
            $rest
        )
    };
}

async fn lines_of(db: &mut PgConnection, project: &str, case: &str) -> Result<Vec<Line>, Stop> {
    sqlx::query_as(lines!("WHERE project_id = $1 AND customs_case_id = $2 ORDER BY sort_order"))
        .bind(project)
        .bind(case)
        .fetch_all(db)
        .await
        .map_err(failed)
}

fn permitted(ctx: &Ctx, user: &Principal) -> Result<(bool, bool), Stop> {
    Ok((ctx.holds(user, "site_logistics.write")?, ctx.holds(user, "site_logistics.customs")?))
}

async fn list_customs(ctx: Ctx, user: Principal) -> Outcome {
    let (write, sees) = permitted(&ctx, &user)?;
    let mut rows: Vec<Case> = sqlx::query_as(cases!("WHERE project_id = $1 ORDER BY created_at"))
        .bind(ctx.project()?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let body = catalogue(&ctx).await?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    for row in &mut rows {
        let paper = paper(&mut db, &row.id.0).await?;
        row.allow(write, sees, &body, paper)?;
    }
    page(rows, may(write))
}

/// The case of the path.
async fn found(ctx: &Ctx) -> Result<Case, Stop> {
    sqlx::query_as(cases!("WHERE id = $1 AND project_id = $2"))
        .bind(ctx.id("case_id")?)
        .bind(ctx.project()?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?
        .ok_or_else(|| planned(StatusCode::NOT_FOUND, "customs_not_found", ctx.language))
}

async fn get_customs(ctx: Ctx, user: Principal) -> Outcome {
    let (write, sees) = permitted(&ctx, &user)?;
    let project = ctx.project()?;
    let mut case = found(&ctx).await?;
    let body = catalogue(&ctx).await?;
    case.incoterm_card = Some(incoterm(&body, &case)?.cloned().unwrap_or(Value::Null));
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    let mut lines = lines_of(&mut db, project, &case.id.0).await?;
    for line in &mut lines {
        line.allow(write, sees, &case.state);
    }
    let mut documents: Vec<Document> = sqlx::query_as(
        "SELECT id, customs_case_id, kind, required, document_ref, state \
           FROM oe_site_logistics_customs_document WHERE project_id = $1 AND customs_case_id = $2 ORDER BY kind",
    )
    .bind(project)
    .bind(&case.id.0)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    for row in &mut documents {
        row.allow(write, &case.state);
    }
    let paper = paper(&mut db, &case.id.0).await?;
    (case.lines, case.documents) = (Some(lines), Some(documents));
    case.allow(write, sees, &body, paper)?;
    Reply::json(&case)
}

async fn list_lines(ctx: Ctx, user: Principal) -> Outcome {
    let (write, sees) = permitted(&ctx, &user)?;
    let case = ctx.id("case_id")?;
    let state = state_of(&ctx, case).await?;
    let mut db = ctx.pool.acquire().await.map_err(failed)?;
    let mut rows = lines_of(&mut db, ctx.project()?, case).await?;
    for row in &mut rows {
        row.allow(write, sees, &state);
    }
    page(rows, flag(write, closed_to_change(&state, false), true))
}

/// `required_documents`: the kinds our side needs, sorted.
fn required(body: &Value, case: &Case, preferential: bool) -> Result<Vec<String>, Stop> {
    let term = incoterm(body, case)?;
    let ours = if case.direction == "import" { "buyer" } else { "seller" };
    let rules = body.get("document_rules").and_then(Value::as_array);
    let rules = rules.ok_or(Stop::Forward("a catalogue without document rules"))?;
    let has = |list: Option<&Value>, value: Option<&str>| {
        list.and_then(Value::as_array).is_some_and(|list| list.iter().any(|item| item.as_str() == value))
    };
    let mut kinds = Vec::new();
    for rule in rules {
        if !has(rule.get("directions"), Some(&case.direction)) {
            continue;
        }
        if let Some(clearance) = rule.get("clearance").and_then(Value::as_str) {
            let side = term.and_then(|term| term.get(format!("{clearance}_clearance_by").as_str()));
            if side.and_then(Value::as_str) != Some(ours) {
                continue;
            }
        }
        let modes = rule.get("modes").and_then(Value::as_array);
        if modes.is_some_and(|modes| !modes.is_empty()) && !has(rule.get("modes"), case.transport_mode.as_deref()) {
            continue;
        }
        if rule.get("preferential_only").and_then(Value::as_bool) == Some(true) && !preferential {
            continue;
        }
        let kind = rule.get("kind").and_then(Value::as_str);
        kinds.push(kind.ok_or(Stop::Forward("a document rule without a kind"))?.to_owned());
    }
    kinds.sort();
    kinds.dedup();
    Ok(kinds)
}

/// `refresh_documents`: the checklist follows direction, incoterm, mode and preferential lines.
async fn refresh(change: &mut Change, project: &str, case: &Case, body: &Value) -> Result<(), Stop> {
    let preferential: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_site_logistics_customs_line \
          WHERE project_id = $1 AND customs_case_id = $2 AND preferential_origin)",
    )
    .bind(project)
    .bind(&case.id.0)
    .fetch_one(change.db())
    .await?;
    let kinds = required(body, case, preferential)?;
    sqlx::query(
        "UPDATE oe_site_logistics_customs_document SET required = (kind = ANY($3)), updated_at = clock_timestamp() \
          WHERE project_id = $1 AND customs_case_id = $2 AND required <> (kind = ANY($3))",
    )
    .bind(project)
    .bind(&case.id.0)
    .bind(&kinds)
    .execute(change.db())
    .await?;
    for kind in &kinds {
        sqlx::query(
            "INSERT INTO oe_site_logistics_customs_document (id, created_at, updated_at, project_id, \
             customs_case_id, kind, required, state) \
             SELECT $1, clock_timestamp(), clock_timestamp(), $2, $3, $4, true, 'missing' \
              WHERE NOT EXISTS (SELECT 1 FROM oe_site_logistics_customs_document \
                                 WHERE customs_case_id = $3 AND kind = $4) \
             ON CONFLICT DO NOTHING",
        )
        .bind(new_id())
        .bind(project)
        .bind(&case.id.0)
        .bind(kind)
        .execute(change.db())
        .await?;
    }
    Ok(())
}

/// `_reopen_if_incomplete`, with its history row.
async fn reopened(change: &mut Change, case: &mut Case, history: &mut Vec<History>) -> Result<(), Stop> {
    if case.state != "documents_complete" || !reopen(change, &case.id.0).await? {
        return Ok(());
    }
    "open".clone_into(&mut case.state);
    history.push(History::Full(Box::new(Entry {
        from: Some("documents_complete".to_owned()),
        to: Some("open".to_owned()),
        ..Entry::of(Activity {
            entity_type: "logistics_customs",
            entity_id: case.id.0.clone(),
            action: "customs_reopened",
            module: Some(NAME),
            metadata: Map::new(),
        })
    })));
    Ok(())
}

fn silent(change: Change, reply: Reply, history: History) -> Written {
    change.done(reply, history, Events::Silent("a customs record publishes no event"))
}

/// Two letters of a country or three of a currency, in capitals.
fn letters(value: Option<String>) -> Result<Option<String>, Stop> {
    let Some(value) = value else { return Ok(None) };
    if !value.bytes().all(|b| b.is_ascii_alphabetic()) {
        return Err(Stop::Forward("Python says that this is no code"));
    }
    Ok(Some(value.to_ascii_uppercase()))
}

/// The fields of a case. The outer `Option` says whether a field was sent, the inner one is its `null`.
pub struct CaseFields {
    direction: Option<Option<String>>,
    title: Option<Option<String>>,
    incoterm: Option<Option<String>>,
    named_place: Option<Option<String>>,
    transport_mode: Option<Option<String>>,
    country_of_origin: Option<Option<String>>,
    country_of_destination: Option<Option<String>>,
    declarant_party: Option<Option<String>>,
    broker_name: Option<Option<String>>,
    customs_value: Option<Option<Num>>,
    currency: Option<Option<String>>,
    declaration_ref: Option<Option<String>>,
    cleared_on: Option<Option<String>>,
    po_id: Option<Option<String>>,
}

impl Input for CaseFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "direction",
            "title",
            "incoterm",
            "named_place",
            "transport_mode",
            "country_of_origin",
            "country_of_destination",
            "declarant_party",
            "broker_name",
            "customs_value",
            "currency",
            "declaration_ref",
            "cleared_on",
            "po_id",
        ])?;
        Ok(Self {
            direction: fields.get("direction", one_of(&["import", "export"]))?.sent(),
            title: fields.get("title", stripped(0, 255))?.sent(),
            incoterm: fields.get("incoterm", stripped(3, 3))?.sent(),
            named_place: fields.get("named_place", stripped(0, 255))?.sent(),
            transport_mode: fields.get("transport_mode", stripped(0, 20))?.sent(),
            country_of_origin: fields.get("country_of_origin", stripped(2, 2))?.sent(),
            country_of_destination: fields.get("country_of_destination", stripped(2, 2))?.sent(),
            declarant_party: fields.get("declarant_party", one_of(&["buyer", "seller"]))?.sent(),
            broker_name: fields.get("broker_name", stripped(0, 255))?.sent(),
            customs_value: fields.get("customs_value", bounded(18, 2))?.sent(),
            currency: fields.get("currency", stripped(3, 3))?.sent(),
            declaration_ref: fields.get("declaration_ref", stripped(0, 120))?.sent(),
            cleared_on: fields.get("cleared_on", date)?.sent(),
            po_id: fields.get("po_id", id)?.sent(),
        })
    }
}

/// `_customs_checks`: the fields as they are stored.
async fn checked(
    ctx: &Ctx,
    change: &mut Change,
    body: &Value,
    mut fields: CaseFields,
    sees: bool,
) -> Result<CaseFields, Stop> {
    if !sees {
        (fields.customs_value, fields.currency) = (None, None);
    }
    if let Some(term) = fields.incoterm.take() {
        let term = term.map(|term| term.to_ascii_uppercase());
        let term = term.filter(|term| term.is_ascii() && entry(body, "incoterms", term).is_some());
        fields.incoterm = Some(Some(term.ok_or(Stop::Forward("Python says that the incoterm is unknown"))?));
    }
    if let Some(Some(mode)) = &fields.transport_mode
        && !["road", "rail", "sea", "inland_waterway", "air", "multimodal"].contains(&mode.as_str())
    {
        return Err(planned(StatusCode::UNPROCESSABLE_ENTITY, "transport_mode_invalid", ctx.language));
    }
    for code in [&mut fields.country_of_origin, &mut fields.country_of_destination, &mut fields.currency] {
        if let Some(value) = code.take() {
            *code = Some(letters(value)?);
        }
    }
    let order = fields.po_id.as_ref().and_then(Option::as_ref);
    linked(ctx, change, PURCHASE_ORDER, "po_not_found", order).await?;
    Ok(fields)
}

/// Rule 17: an amount never travels without its currency.
fn priced(ctx: &Ctx, amount: Option<&String>, currency: Option<&String>) -> Result<(), Stop> {
    if amount.is_some() && currency.is_none_or(String::is_empty) {
        return Err(planned(StatusCode::UNPROCESSABLE_ENTITY, "currency_required", ctx.language));
    }
    Ok(())
}

async fn create_customs(ctx: Ctx, user: Principal, fields: CaseFields, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let (_, sees) = permitted(&ctx, &user)?;
    start(&ctx, &mut change).await?;
    let body = catalogue(&ctx).await?;
    if fields.incoterm.as_ref().and_then(Option::as_ref).is_none() {
        return Err(planned(StatusCode::UNPROCESSABLE_ENTITY, "incoterm_unknown", ctx.language));
    }
    let fields = checked(&ctx, &mut change, &body, fields, sees).await?;
    let version = body.get("incoterm_version").and_then(Value::as_str);
    let version = version.ok_or(Stop::Forward("a catalogue without a revision"))?.to_owned();
    let text = |value: Option<Option<String>>| value.map_or(Ok(String::new()), some);
    let mut row = Case {
        id: Id(new_id()),
        direction: fields.direction.map_or(Ok("import".to_owned()), some)?,
        title: text(fields.title)?,
        incoterm: some(fields.incoterm.flatten())?,
        incoterm_version: version,
        named_place: text(fields.named_place)?,
        transport_mode: fields.transport_mode.flatten(),
        country_of_origin: fields.country_of_origin.flatten(),
        country_of_destination: fields.country_of_destination.flatten(),
        declarant_party: fields.declarant_party.flatten(),
        broker_name: text(fields.broker_name)?,
        customs_value: fields.customs_value.flatten().map(|number| number.to_string()),
        currency: fields.currency.flatten(),
        values_hidden: false,
        declaration_ref: text(fields.declaration_ref)?,
        cleared_on: fields.cleared_on.flatten(),
        po_id: fields.po_id.flatten().map(Id),
        state: "open".to_owned(),
        incoterm_card: None,
        lines: None,
        documents: None,
        can: None,
    };
    priced(&ctx, row.customs_value.as_ref(), row.currency.as_ref())?;
    sqlx::query(
        "INSERT INTO oe_site_logistics_customs_case (id, created_at, updated_at, project_id, direction, title, \
         incoterm, incoterm_version, named_place, transport_mode, country_of_origin, country_of_destination, \
         declarant_party, broker_name, customs_value, currency, declaration_ref, cleared_on, po_id, state) \
         VALUES ($1, clock_timestamp(), clock_timestamp(), $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, \
         $13::text::numeric, $14, $15, $16::text::date, $17, $18)",
    )
    .bind(&row.id.0)
    .bind(project)
    .bind(&row.direction)
    .bind(&row.title)
    .bind(&row.incoterm)
    .bind(&row.incoterm_version)
    .bind(&row.named_place)
    .bind(&row.transport_mode)
    .bind(&row.country_of_origin)
    .bind(&row.country_of_destination)
    .bind(&row.declarant_party)
    .bind(&row.broker_name)
    .bind(&row.customs_value)
    .bind(&row.currency)
    .bind(&row.declaration_ref)
    .bind(&row.cleared_on)
    .bind(row.po_id.as_ref().map(|v| &v.0))
    .bind(&row.state)
    .execute(change.db())
    .await?;
    refresh(&mut change, project, &row, &body).await?;
    let metadata = Map::from_iter([("incoterm".to_owned(), json!(row.incoterm))]);
    let history = audit("logistics_customs", &row.id.0, "customs_created", metadata);
    let paper = paper(change.db(), &row.id.0).await?;
    row.allow(true, sees, &body, paper)?;
    let reply = Reply::json(&row)?.created();
    Ok(silent(change, reply, history))
}

/// A case of the project, locked until the change is done.
async fn locked(ctx: &Ctx, change: &mut Change, case: &str) -> Result<Case, Stop> {
    sqlx::query_as(cases!("WHERE id = $1 AND project_id = $2 FOR UPDATE"))
        .bind(case)
        .bind(ctx.project()?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(|| planned(StatusCode::NOT_FOUND, "customs_not_found", ctx.language))
}

async fn update_customs(ctx: Ctx, user: Principal, fields: CaseFields, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let (_, sees) = permitted(&ctx, &user)?;
    let body = catalogue(&ctx).await?;
    let mut row = locked(&ctx, &mut change, ctx.id("case_id")?).await?;
    if matches!(row.state.as_str(), "cleared" | "closed") {
        return Err(planned(StatusCode::CONFLICT, "customs_closed", ctx.language));
    }
    let fields = checked(&ctx, &mut change, &body, fields, sees).await?;
    if !row.open() {
        let other = |sent: &Option<Option<String>>, held: Option<&String>| {
            sent.as_ref().is_some_and(|sent| sent.as_ref() != held)
        };
        if other(&fields.direction, Some(&row.direction))
            || other(&fields.incoterm, Some(&row.incoterm))
            || other(&fields.transport_mode, row.transport_mode.as_ref())
        {
            return Err(Stop::Forward("Python names the frozen fields"));
        }
    }
    let mut update = Update::new("oe_site_logistics_customs_case");
    let mut changed = Map::new();
    let revised = fields.incoterm.is_some();
    for (column, value, held) in [
        ("direction", fields.direction, &mut row.direction),
        ("title", fields.title, &mut row.title),
        ("incoterm", fields.incoterm, &mut row.incoterm),
        ("named_place", fields.named_place, &mut row.named_place),
        ("broker_name", fields.broker_name, &mut row.broker_name),
        ("declaration_ref", fields.declaration_ref, &mut row.declaration_ref),
    ] {
        if let Some(value) = value {
            let value = some(value)?;
            changed.insert(column.to_owned(), json!(value));
            update.set(column, held, value.clone());
            *held = value;
        }
    }
    for (column, value, held) in [
        ("transport_mode", fields.transport_mode, &mut row.transport_mode),
        ("country_of_origin", fields.country_of_origin, &mut row.country_of_origin),
        ("country_of_destination", fields.country_of_destination, &mut row.country_of_destination),
        ("declarant_party", fields.declarant_party, &mut row.declarant_party),
    ] {
        if let Some(value) = value {
            changed.insert(column.to_owned(), json!(value));
            if value != *held {
                update.put(column, value.clone(), "");
                *held = value;
            }
        }
    }
    // The values of the case are answered and stored, and never written into its history.
    if let Some(value) = fields.customs_value {
        let value = value.map(|number| number.to_string());
        if !same_number(row.customs_value.as_deref(), value.as_deref())? {
            update.put("customs_value", value.clone(), "::text::numeric");
        }
        row.customs_value = value;
    }
    if let Some(value) = fields.currency
        && value != row.currency
    {
        update.put("currency", value.clone(), "");
        row.currency = value;
    }
    if let Some(value) = fields.cleared_on {
        changed.insert("cleared_on".to_owned(), json!(value));
        if value != row.cleared_on {
            update.put("cleared_on", value.clone(), "::text::date");
            row.cleared_on = value;
        }
    }
    if let Some(value) = fields.po_id {
        changed.insert("po_id".to_owned(), json!(value));
        if value.as_ref() != row.po_id.as_ref().map(|v| &v.0) {
            update.put("po_id", value.clone(), "");
            row.po_id = value.map(Id);
        }
    }
    priced(&ctx, row.customs_value.as_ref(), row.currency.as_ref())?;
    if revised {
        // The case is now under the pinned catalogue's revision of the rules.
        let version = body.get("incoterm_version").and_then(Value::as_str);
        let version = version.ok_or(Stop::Forward("a catalogue without a revision"))?.to_owned();
        update.set("incoterm_version", &row.incoterm_version, version.clone());
        row.incoterm_version = version;
    }
    update.run(&row.id.0, change.db()).await?;
    let mut history = Vec::new();
    if row.open() {
        refresh(&mut change, project, &row, &body).await?;
        reopened(&mut change, &mut row, &mut history).await?;
    }
    history.push(audit("logistics_customs", &row.id.0, "customs_updated", changed));
    let paper = paper(change.db(), &row.id.0).await?;
    row.allow(true, sees, &body, paper)?;
    let reply = Reply::json(&row)?;
    Ok(silent(change, reply, History::Several(history)))
}

pub struct Target(String);

impl Input for Target {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["target"])?;
        Ok(Self(fields.get("target", stripped(1, 30))?.required()?))
    }
}

async fn transition_customs(ctx: Ctx, user: Principal, to: Target, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let (_, sees) = permitted(&ctx, &user)?;
    let body = catalogue(&ctx).await?;
    let mut row = locked(&ctx, &mut change, ctx.id("case_id")?).await?;
    let Target(target) = to;
    let next = CUSTOMS.iter().find(|(from, _)| *from == row.state).map_or(&[][..], |(_, to)| *to);
    if !next.contains(&target.as_str()) {
        return Err(planned(StatusCode::CONFLICT, "invalid_transition", ctx.language));
    }
    let checklist = paper(change.db(), &row.id.0).await?;
    if matches!(target.as_str(), "documents_complete" | "declared") {
        if checklist.missing {
            return Err(Stop::Forward("Python lists the missing documents"));
        }
        if checklist.lines == 0 {
            return Err(planned(StatusCode::UNPROCESSABLE_ENTITY, "customs_without_lines", ctx.language));
        }
    }
    if target == "declared" && incoterm(&body, &row)?.is_none() {
        return Err(planned(StatusCode::UNPROCESSABLE_ENTITY, "incoterm_unknown", ctx.language));
    }
    if target == "cleared" && row.cleared_on.is_none() {
        row.cleared_on = Some(site_today(&mut change, project).await?);
    }
    sqlx::query(
        "UPDATE oe_site_logistics_customs_case SET state = $2, cleared_on = $3::text::date, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&row.id.0)
    .bind(&target)
    .bind(&row.cleared_on)
    .execute(change.db())
    .await?;
    let history = History::Full(Box::new(Entry {
        from: Some(std::mem::replace(&mut row.state, target.clone())),
        to: Some(target.clone()),
        ..Entry::of(Activity {
            entity_type: "logistics_customs",
            entity_id: row.id.0.clone(),
            action: "customs_transition",
            module: Some(NAME),
            metadata: Map::new(),
        })
    }));
    let name = match target.as_str() {
        "cleared" => Some("site_logistics.customs.cleared"),
        "held" => Some("site_logistics.customs.held"),
        _ => None,
    };
    let events = match name {
        Some(name) => Events::Send(vec![Event {
            name,
            source_module: NAME,
            object: format!("logistics_customs:{}", row.id.0),
            data: json!({"project_id": project, "customs_case_id": row.id.0}),
        }]),
        None => Events::Silent("only a clearance and a hold are published"),
    };
    row.allow(true, sees, &body, checklist)?;
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, history, events))
}

/// The fields of a goods line.
pub struct LineFields {
    description: Option<Option<String>>,
    hs_code: Option<Option<String>>,
    commodity_code_id: Option<Option<String>>,
    quantity: Option<Option<Num>>,
    unit: Option<Option<String>>,
    net_mass_kg: Option<Option<Num>>,
    value: Option<Option<Num>>,
    currency: Option<Option<String>>,
    origin_country: Option<Option<String>>,
    preferential_origin: Option<Option<bool>>,
    sort_order: Option<Option<i64>>,
}

impl Input for LineFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "description",
            "hs_code",
            "commodity_code_id",
            "quantity",
            "unit",
            "net_mass_kg",
            "value",
            "currency",
            "origin_country",
            "preferential_origin",
            "sort_order",
        ])?;
        Ok(Self {
            description: fields.get("description", stripped(0, 2000))?.sent(),
            hs_code: fields.get("hs_code", stripped(2, 14))?.sent(),
            commodity_code_id: fields.get("commodity_code_id", id)?.sent(),
            quantity: fields.get("quantity", bounded(18, 4))?.sent(),
            unit: fields.get("unit", stripped(0, 20))?.sent(),
            net_mass_kg: fields.get("net_mass_kg", bounded(14, 3))?.sent(),
            value: fields.get("value", bounded(18, 2))?.sent(),
            currency: fields.get("currency", stripped(3, 3))?.sent(),
            origin_country: fields.get("origin_country", stripped(2, 2))?.sent(),
            preferential_origin: fields.get("preferential_origin", boolean)?.sent(),
            sort_order: fields.get("sort_order", whole(0, i64::from(i32::MAX)))?.sent(),
        })
    }
}

/// `_line_checks`
fn line_checks(body: &Value, mut fields: LineFields, sees: bool) -> Result<LineFields, Stop> {
    if !sees {
        (fields.value, fields.currency) = (None, None);
    }
    if let Some(sent) = fields.hs_code.take() {
        let digits = body.pointer("/resolved_thresholds/customs_hs_digits_min").and_then(Value::as_u64);
        let digits = digits.ok_or(Stop::Forward("a catalogue without a length of codes"))?;
        let code = sent.unwrap_or_default().replace(['.', ' '], "");
        let valid = code.bytes().all(|b| b.is_ascii_digit()) && (digits..=10).contains(&(code.len() as u64));
        if !valid {
            return Err(Stop::Forward("Python says that the code of the goods is not valid"));
        }
        fields.hs_code = Some(Some(code));
    }
    if fields.commodity_code_id.as_ref().is_some_and(Option::is_some) {
        return Err(Stop::Forward("a link to the commodity codes"));
    }
    for code in [&mut fields.origin_country, &mut fields.currency] {
        if let Some(value) = code.take() {
            *code = Some(letters(value)?);
        }
    }
    Ok(fields)
}

/// `_line_currency`: a value is in the line's own currency, else in the case's.
fn line_currency(ctx: &Ctx, row: &mut Line, case: &Case) -> Result<(), Stop> {
    if row.value.is_none() {
        return Ok(());
    }
    if row.currency.as_ref().is_none_or(String::is_empty) {
        row.currency.clone_from(&case.currency);
    }
    priced(ctx, row.value.as_ref(), row.currency.as_ref())
}

/// The case, locked, for a change to its lines.
async fn open_case(ctx: &Ctx, change: &mut Change, case: &str) -> Result<Case, Stop> {
    let case = locked(ctx, change, case).await?;
    match closed_to_change(&case.state, false) {
        Some(why) => Err(planned(StatusCode::CONFLICT, why, ctx.language)),
        None => Ok(case),
    }
}

async fn create_line(ctx: Ctx, user: Principal, fields: LineFields, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let (_, sees) = permitted(&ctx, &user)?;
    let body = catalogue(&ctx).await?;
    let mut case = open_case(&ctx, &mut change, ctx.id("case_id")?).await?;
    if fields.hs_code.as_ref().and_then(Option::as_ref).is_none_or(String::is_empty) {
        return Err(Stop::Forward("Python says that the code of the goods is required"));
    }
    let fields = line_checks(&body, fields, sees)?;
    let shown = |number: Option<Option<Num>>| number.flatten().map(|number| number.to_string());
    let mut row = Line {
        id: Id(new_id()),
        customs_case_id: Id(case.id.0.clone()),
        description: fields.description.map_or(Ok(String::new()), some)?,
        hs_code: some(fields.hs_code.flatten())?,
        commodity_code_id: None,
        quantity: shown(fields.quantity),
        unit: fields.unit.map_or(Ok(String::new()), some)?,
        net_mass_kg: shown(fields.net_mass_kg),
        value: shown(fields.value),
        currency: fields.currency.flatten(),
        origin_country: fields.origin_country.flatten(),
        preferential_origin: fields.preferential_origin.map_or(Ok(false), some)?,
        sort_order: i32::try_from(fields.sort_order.map_or(Ok(0), some)?)
            .map_err(|_| Stop::Forward("an order past the column"))?,
        can: None,
    };
    line_currency(&ctx, &mut row, &case)?;
    sqlx::query(
        "INSERT INTO oe_site_logistics_customs_line (id, created_at, updated_at, project_id, customs_case_id, \
         description, hs_code, quantity, unit, net_mass_kg, value, currency, origin_country, preferential_origin, \
         sort_order) \
         VALUES ($1, clock_timestamp(), clock_timestamp(), $2, $3, $4, $5, $6::text::numeric, $7, \
         $8::text::numeric, $9::text::numeric, $10, $11, $12, $13)",
    )
    .bind(&row.id.0)
    .bind(project)
    .bind(&case.id.0)
    .bind(&row.description)
    .bind(&row.hs_code)
    .bind(&row.quantity)
    .bind(&row.unit)
    .bind(&row.net_mass_kg)
    .bind(&row.value)
    .bind(&row.currency)
    .bind(&row.origin_country)
    .bind(row.preferential_origin)
    .bind(row.sort_order)
    .execute(change.db())
    .await?;
    refresh(&mut change, project, &case, &body).await?;
    let mut history = Vec::new();
    reopened(&mut change, &mut case, &mut history).await?;
    let metadata = Map::from_iter([("hs_code".to_owned(), json!(row.hs_code))]);
    history.push(audit("logistics_customs", &case.id.0, "line_created", metadata));
    row.allow(true, sees, &case.state);
    let reply = Reply::json(&row)?.created();
    Ok(silent(change, reply, History::Several(history)))
}

/// The line of the path and its case, both locked, the case first.
async fn line(ctx: &Ctx, change: &mut Change) -> Result<(Line, Case), Stop> {
    let (id, project) = (ctx.id("line_id")?, ctx.project()?);
    let missing = || planned(StatusCode::NOT_FOUND, "line_not_found", ctx.language);
    let case: String = sqlx::query_scalar(
        "SELECT customs_case_id FROM oe_site_logistics_customs_line WHERE id = $1 AND project_id = $2",
    )
    .bind(id)
    .bind(project)
    .fetch_optional(change.db())
    .await?
    .ok_or_else(missing)?;
    let case = open_case(ctx, change, &case).await?;
    let row: Line = sqlx::query_as(lines!("WHERE id = $1 AND project_id = $2 FOR UPDATE"))
        .bind(id)
        .bind(project)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?
        .ok_or_else(missing)?;
    Ok((row, case))
}

async fn update_line(ctx: Ctx, user: Principal, fields: LineFields, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let (_, sees) = permitted(&ctx, &user)?;
    let body = catalogue(&ctx).await?;
    let (mut row, mut case) = line(&ctx, &mut change).await?;
    let fields = line_checks(&body, fields, sees)?;
    let mut update = Update::new("oe_site_logistics_customs_line");
    let mut changed = Map::new();
    for (column, value, held) in [
        ("description", fields.description, &mut row.description),
        ("hs_code", fields.hs_code, &mut row.hs_code),
        ("unit", fields.unit, &mut row.unit),
    ] {
        if let Some(value) = value {
            let value = some(value)?;
            changed.insert(column.to_owned(), json!(value));
            update.set(column, held, value.clone());
            *held = value;
        }
    }
    for (column, value, held) in
        [("quantity", fields.quantity, &mut row.quantity), ("net_mass_kg", fields.net_mass_kg, &mut row.net_mass_kg)]
    {
        if let Some(value) = value {
            let value = value.map(|number| number.to_string());
            changed.insert(column.to_owned(), json!(value));
            if !same_number(held.as_deref(), value.as_deref())? {
                update.put(column, value.clone(), "::text::numeric");
            }
            *held = value;
        }
    }
    let (held_value, held_currency) = (row.value.clone(), row.currency.clone());
    if let Some(value) = fields.value {
        row.value = value.map(|number| number.to_string());
    }
    if let Some(value) = fields.currency {
        row.currency = value;
    }
    if let Some(value) = fields.origin_country {
        changed.insert("origin_country".to_owned(), json!(value));
        if value != row.origin_country {
            update.put("origin_country", value.clone(), "");
            row.origin_country = value;
        }
    }
    if fields.commodity_code_id.is_some() {
        // Only a null gets this far.
        changed.insert("commodity_code_id".to_owned(), Value::Null);
        if row.commodity_code_id.is_some() {
            update.put("commodity_code_id", None::<String>, "");
            row.commodity_code_id = None;
        }
    }
    if let Some(value) = fields.preferential_origin {
        let value = some(value)?;
        changed.insert("preferential_origin".to_owned(), json!(value));
        update.set("preferential_origin", &row.preferential_origin, value);
        row.preferential_origin = value;
    }
    if let Some(value) = fields.sort_order {
        let value = i32::try_from(some(value)?).map_err(|_| Stop::Forward("an order past the column"))?;
        changed.insert("sort_order".to_owned(), json!(value));
        update.set("sort_order", &row.sort_order, value);
        row.sort_order = value;
    }
    line_currency(&ctx, &mut row, &case)?;
    if !same_number(held_value.as_deref(), row.value.as_deref())? {
        update.put("value", row.value.clone(), "::text::numeric");
    }
    if held_currency != row.currency {
        update.put("currency", row.currency.clone(), "");
    }
    update.run(&row.id.0, change.db()).await?;
    refresh(&mut change, project, &case, &body).await?;
    let mut history = Vec::new();
    reopened(&mut change, &mut case, &mut history).await?;
    history.push(audit("logistics_customs", &case.id.0, "line_updated", changed));
    row.allow(true, sees, &case.state);
    let reply = Reply::json(&row)?;
    Ok(silent(change, reply, History::Several(history)))
}

async fn delete_line(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let body = catalogue(&ctx).await?;
    let (row, mut case) = line(&ctx, &mut change).await?;
    sqlx::query("DELETE FROM oe_site_logistics_customs_line WHERE id = $1")
        .bind(&row.id.0)
        .execute(change.db())
        .await?;
    refresh(&mut change, project, &case, &body).await?;
    let mut history = Vec::new();
    reopened(&mut change, &mut case, &mut history).await?;
    history.push(audit("logistics_customs", &case.id.0, "line_deleted", Map::new()));
    Ok(silent(change, Reply::empty(), History::Several(history)))
}
