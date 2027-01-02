//! The groups of a session: putting its elements into groups, taking some out of one, bringing
//! several together, and deciding on a group for which the catalogue has nothing.

use std::collections::{HashMap, HashSet};

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written, ask,
    body::{amount, flag, list, one_of, text},
    json::{dumps, equal, texts},
    new_id,
    num::{Num, float_of, sure},
    projects,
    stored::{Fraction, Id, Record, alike, failed},
    text::{is_id, py_strip},
};
use serde::{Serialize, Serializer};
use serde_json::{Map, Value, json};
use sha1::{Digest, Sha1};
use sqlx::PgConnection;

use crate::{
    labels::label,
    sources::{Element, ORIGIN_HELD, Origin, Quantities, Rows, class_in, group_key, signature, total, unit_for},
};

const GROUPS: &str = "oe_match_elements_group";
const ODD: Stop = Stop::Forward("a stored group of another shape");

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("matching keeps no history here"), Events::Silent("and publishes no event"))
}

/// The session of the request, held until the end, if the user may see its project.
pub async fn session(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(String, Origin), Stop> {
    let id = ctx.id("session_id")?.to_owned();
    let origin: Option<Origin> = sqlx::query_as(ORIGIN_HELD).bind(&id).fetch_optional(change.db()).await?;
    let origin = origin.ok_or_else(|| Stop::from(Refusal::new(StatusCode::NOT_FOUND, "Match session not found")))?;
    projects::check(&ctx.pool, &origin.project_id, user, Rule::Shared).await?;
    if origin.of_model() {
        // local/access-3-20261230 asks for the folder rights on the model.
        return Err(Stop::Forward("a session of a model"));
    }
    Ok((id, origin))
}

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    group_key: String,
    signature: Option<String>,
    element_ids: String,
    element_count: i32,
    quantities: String,
    chosen_unit: Option<String>,
    methods: String,
    chosen_candidate_id: Option<Id>,
    chosen_method: Option<String>,
    confidence: Option<String>,
    status: String,
    boq_position_id: Option<Id>,
    confirmed_by: Option<Id>,
    confirmed_at: Option<String>,
    notes: Option<String>,
    metadata: String,
}

macro_rules! rows {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.group_key, t.signature, t.element_ids::text AS element_ids, t.element_count, ",
            "t.quantities::text AS quantities, t.chosen_unit, t.methods::text AS methods, t.chosen_candidate_id, ",
            "t.chosen_method, t.confidence, t.status, t.boq_position_id, t.confirmed_by, ",
            oe_core::moment!("t.confirmed_at"),
            " AS confirmed_at, t.notes, COALESCE(t.metadata::text, 'null') AS metadata ",
            "FROM oe_match_elements_group t WHERE t.session_id = $1 AND ",
            $rest
        )
    };
}

const ONE: &str = rows!("t.group_key = $2");
const SEVERAL: &str = rows!("t.group_key = ANY($2) FOR UPDATE");
const DECIDED: &str = rows!("t.status IN ('confirmed', 'overridden', 'applied', 'tbd') FOR UPDATE");

async fn one(session: &str, key: &str, db: &mut PgConnection) -> Result<Row, Stop> {
    let row: Option<Row> = sqlx::query_as(ONE).bind(session).bind(key).fetch_optional(db).await.map_err(failed)?;
    row.ok_or(Stop::Forward("no such group"))
}

// What is answered.

#[derive(Serialize)]
struct Candidate {
    id: Option<String>,
    code: String,
    description: String,
    unit: String,
    unit_rate: Fraction,
    currency: String,
    score: Fraction,
    vector_score: Fraction,
    boosts_applied: Record,
    confidence_band: String,
    reasoning: Option<String>,
    region_code: String,
    source: String,
    language: String,
    classification: Record,
}

fn words(of: &Record, name: &str) -> Result<String, Stop> {
    match of.get(name) {
        None => Ok(String::new()),
        Some(Value::String(text)) => Ok(text.clone()),
        Some(_) => Err(ODD),
    }
}

fn perhaps(of: &Record, name: &str) -> Result<Option<String>, Stop> {
    of.get(name).filter(|value| !value.is_null()).map(|_| words(of, name)).transpose()
}

fn fraction(value: &Value) -> Result<Fraction, Stop> {
    let number = value.as_f64().ok_or(ODD)?;
    Ok(Fraction(sure(number)?))
}

fn candidate(value: &Value) -> Result<Candidate, Stop> {
    let of = value.as_object().ok_or(ODD)?;
    let number = |name: &str| of.get(name).map_or(Ok(Fraction(0.0)), fraction);
    let fields = |name: &str| match of.get(name) {
        None => Ok(Record::new()),
        Some(Value::Object(fields)) => Ok(fields.clone()),
        Some(_) => Err(ODD),
    };
    let mut boosts = fields("boosts_applied")?;
    for value in boosts.values_mut() {
        *value = json!(fraction(value)?.0);
    }
    let classification = fields("classification")?;
    if !classification.values().all(Value::is_string) || !of.contains_key("code") {
        return Err(ODD);
    }
    let band = if of.contains_key("confidence_band") { words(of, "confidence_band")? } else { "low".to_owned() };
    if !["high", "medium", "low"].contains(&band.as_str()) {
        return Err(ODD);
    }
    Ok(Candidate {
        id: perhaps(of, "id")?,
        code: words(of, "code")?,
        description: words(of, "description")?,
        unit: words(of, "unit")?,
        unit_rate: number("unit_rate")?,
        currency: words(of, "currency")?,
        score: number("score")?,
        vector_score: number("vector_score")?,
        boosts_applied: boosts,
        confidence_band: band,
        reasoning: perhaps(of, "reasoning")?,
        region_code: words(of, "region_code")?,
        source: words(of, "source")?,
        language: words(of, "language")?,
        classification,
    })
}

/// A record that keeps its order of fields.
struct Named<T>(Vec<(String, T)>);

impl<T: Serialize> Serialize for Named<T> {
    fn serialize<S: Serializer>(&self, to: S) -> Result<S::Ok, S::Error> {
        to.collect_map(self.0.iter().map(|(name, value)| (name, value)))
    }
}

#[derive(Serialize)]
struct Detail {
    id: Id,
    session_id: String,
    group_key: String,
    display_label: String,
    trade: &'static str,
    is_subtractive: bool,
    signature: Option<String>,
    element_ids: Vec<String>,
    element_count: i32,
    quantities: Named<Fraction>,
    chosen_unit: String,
    gross_quantity: Option<Fraction>,
    net_quantity: Option<Fraction>,
    opening_warning: bool,
    methods: Named<Vec<Candidate>>,
    chosen_candidate_id: Option<Id>,
    chosen_method: Option<String>,
    confidence: Option<String>,
    confidence_band: &'static str,
    status: String,
    boq_position_id: Option<Id>,
    confirmed_by: Option<Id>,
    confirmed_at: Option<String>,
    notes: Option<String>,
}

/// `_human_group_label` without a sample
fn display_label(key: &str) -> String {
    let (mut parts, mut seen) = (Vec::<String>::new(), HashSet::new());
    for (name, value) in key.split('|').filter_map(|chunk| chunk.split_once(':')) {
        let (name, value) = (py_strip(name), py_strip(value));
        let lower = value.to_lowercase();
        if value.is_empty() || lower == "none" || lower == "null" || !seen.insert(name) {
            continue;
        }
        match name {
            "ifc_class" | "category" | "element_type" => parts.push(label(value).name.into_owned()),
            "type_name" | "name" if parts.last().is_some_and(|last| last.to_lowercase() == lower) => {}
            _ => parts.push(value.to_owned()),
        }
    }
    if !parts.is_empty() {
        return parts.join(" \u{b7} ");
    }
    if key.is_empty() { "Unnamed group".to_owned() } else { key.to_owned() }
}

/// `confidence_band_for`
fn band(confidence: Option<&str>) -> Result<&'static str, Stop> {
    let Some(confidence) = confidence.filter(|text| !text.is_empty()) else { return Ok("none") };
    if ["MATCH_CONFIDENCE_HIGH", "MATCH_CONFIDENCE_MEDIUM"].iter().any(|name| std::env::var_os(name).is_some()) {
        return Err(Stop::Forward("bounds of confidence of this installation"));
    }
    let score = float_of(confidence)?.unwrap_or(0.0);
    Ok(if score >= 0.78 {
        "high"
    } else if score >= 0.62 {
        "medium"
    } else {
        "low"
    })
}

fn quantities_of(stored: &str) -> Result<Vec<(String, Fraction)>, Stop> {
    match serde_json::from_str(stored).map_err(|_| ODD)? {
        Value::Object(sums) => sums.into_iter().map(|(name, sum)| Ok((name, fraction(&sum)?))).collect(),
        Value::Null => Ok(Vec::new()),
        _ => Err(ODD),
    }
}

/// `get_group_detail`
async fn detail(session: &str, key: &str, db: &mut PgConnection) -> Result<Reply, Stop> {
    const STATES: [&str; 7] = ["unmatched", "suggested", "confirmed", "overridden", "skipped", "tbd", "applied"];
    let row = one(session, key, db).await?;
    if !STATES.contains(&row.status.as_str()) {
        return Err(ODD);
    }
    let methods = match serde_json::from_str(&row.methods).map_err(|_| ODD)? {
        Value::Object(methods) => methods,
        Value::Null => Map::new(),
        _ => return Err(ODD),
    };
    let methods = methods.into_iter().map(|(name, found)| match found {
        Value::Array(found) => Ok((name, found.iter().map(candidate).collect::<Result<_, _>>()?)),
        Value::Null => Ok((name, Vec::new())),
        _ => Err(ODD),
    });
    let quantities = quantities_of(&row.quantities)?;
    let sum = |name: &str| quantities.iter().find(|(known, _)| known == name).map(|(_, sum)| *sum);
    let unit = match row.chosen_unit.filter(|unit| !unit.is_empty()) {
        Some(unit) => unit,
        None => unit_for(|name| sum(name).map_or(0.0, |sum| sum.0), &row.group_key).to_owned(),
    };
    let (gross, net) = match unit.as_str() {
        "m3" => (sum("gross_volume_m3"), sum("net_volume_m3")),
        "m2" => (sum("gross_area_m2"), sum("net_area_m2")),
        _ => (None, None),
    };
    let warning = matches!((gross, net), (Some(gross), Some(net)) if gross.0 > 0.0 && (gross.0 - net.0).abs() < 0.01);
    let class = class_in(&row.group_key).filter(|class| !class.is_empty()).map(label);
    Reply::json(&Detail {
        id: row.id,
        session_id: session.to_owned(),
        display_label: display_label(&row.group_key),
        trade: class.as_ref().map_or("other", |class| class.trade),
        is_subtractive: class.as_ref().is_some_and(|class| class.subtractive),
        signature: row.signature,
        element_ids: texts(&row.element_ids)?,
        element_count: row.element_count,
        chosen_unit: unit,
        gross_quantity: gross,
        net_quantity: net,
        opening_warning: warning,
        methods: Named(methods.collect::<Result<_, Stop>>()?),
        chosen_candidate_id: row.chosen_candidate_id,
        chosen_method: row.chosen_method,
        confidence_band: band(row.confidence.as_deref())?,
        confidence: row.confidence,
        status: row.status,
        boq_position_id: row.boq_position_id,
        confirmed_by: row.confirmed_by,
        confirmed_at: row.confirmed_at,
        notes: row.notes,
        quantities: Named(quantities),
        group_key: row.group_key,
    })
}

// Groups made of elements.

/// What a group takes over from its elements.
struct Content {
    ids: Value,
    count: i32,
    quantities: Value,
    signature: String,
    unit: &'static str,
}

impl Content {
    fn of(key: &str, ids: &[String], members: &[&Element], fields: &[String]) -> Result<Self, Stop> {
        let sums: Quantities = total(members.iter().copied())?;
        let sum = |name: &str| sums.iter().find(|(known, _)| *known == name).map_or(0.0, |(_, sum)| *sum);
        let unit = unit_for(sum, key);
        let mut quantities = Map::new();
        for (name, sum) in &sums {
            quantities.insert((*name).to_owned(), json!(sum));
        }
        Ok(Self {
            ids: json!(ids),
            count: i32::try_from(ids.len()).map_err(|_| ODD)?,
            quantities: Value::Object(quantities),
            signature: signature(fields, members.first().map(|member| &member.attributes))?,
            unit,
        })
    }

    async fn add(&self, session: &str, key: &str, db: &mut PgConnection) -> Result<(), Stop> {
        fits(key)?;
        sqlx::query(
            "INSERT INTO oe_match_elements_group (id, created_at, updated_at, session_id, group_key, signature, \
             element_ids, element_count, quantities, chosen_unit, methods, status, metadata) \
             SELECT $1, t, t, $2, $3, $4, $5::text::json, $6, $7::text::json, $8, '{}'::json, 'unmatched', \
             '{}'::json FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(session)
        .bind(key)
        .bind(&self.signature)
        .bind(dumps(&self.ids))
        .bind(self.count)
        .bind(dumps(&self.quantities))
        .bind(self.unit)
        .execute(db)
        .await?;
        Ok(())
    }

    /// Bring a group up to date; the unit only as the caller asks for.
    async fn renew(self, row: &Row, key: &str, unit: bool, db: &mut PgConnection) -> Result<(), Stop> {
        fits(key)?;
        let stored = |text: &str| serde_json::from_str::<Value>(text).map_err(|_| ODD);
        let mut update = Update::new(GROUPS);
        update.set("group_key", &row.group_key.as_str(), key);
        if !equal(&stored(&row.element_ids)?, &self.ids) {
            update.put("element_ids", dumps(&self.ids), "::text::json");
        }
        update.set("element_count", &row.element_count, self.count);
        if !equal(&stored(&row.quantities)?, &self.quantities) {
            update.put("quantities", dumps(&self.quantities), "::text::json");
        }
        update.set("signature", &row.signature.as_deref(), Some(self.signature.as_str()));
        if unit {
            update.set("chosen_unit", &row.chosen_unit.as_deref(), Some(self.unit));
        }
        update.run(&row.id.0, db).await?;
        Ok(())
    }
}

fn fits(key: &str) -> Result<(), Stop> {
    if key.chars().count() > 500 { Err(Stop::Forward("a key too long for its column")) } else { Ok(()) }
}

fn grouped_by(origin: &Origin) -> Result<Vec<String>, Stop> {
    texts(&origin.group_by)
}

/// `rebuild_groups`
pub async fn rebuild(session: &str, origin: &Origin, db: &mut PgConnection) -> Result<(), Stop> {
    let elements = Rows::read(origin, db).await?.elements(origin)?;
    let fields = grouped_by(origin)?;
    let mut keys: Vec<String> = Vec::new();
    let mut members: HashMap<String, Vec<&Element>> = HashMap::new();
    for element in &elements {
        let key = group_key(&fields, &element.attributes)?;
        members
            .entry(key)
            .or_insert_with_key(|key| {
                keys.push(key.clone());
                Vec::new()
            })
            .push(element);
    }
    sqlx::query(
        "DELETE FROM oe_match_elements_group WHERE session_id = $1 \
         AND status IN ('unmatched', 'suggested', 'skipped')",
    )
    .bind(session)
    .execute(&mut *db)
    .await?;
    let decided: Vec<Row> = sqlx::query_as(DECIDED).bind(session).fetch_all(&mut *db).await.map_err(failed)?;
    for key in keys {
        let members = &members[&key];
        let ids: Vec<String> = members.iter().map(|member| member.id.clone()).collect();
        let content = Content::of(&key, &ids, members, &fields)?;
        match decided.iter().find(|row| row.group_key == key) {
            Some(row) => {
                let without_unit = row.chosen_unit.as_deref().unwrap_or_default().is_empty();
                content.renew(row, &key, without_unit, db).await?;
            }
            None => content.add(session, &key, db).await?,
        }
    }
    Ok(())
}

/// The group the request names.
fn asked(ctx: &Ctx) -> Result<String, Stop> {
    let key = ask::text(ctx, "group_key", 0, usize::MAX)?;
    key.map(str::to_owned).ok_or(Stop::Forward("no group is named"))
}

async fn is_taken(session: &str, key: &str, db: &mut PgConnection) -> Result<bool, Stop> {
    let sql = "SELECT EXISTS (SELECT 1 FROM oe_match_elements_group WHERE session_id = $1 AND group_key = $2)";
    Ok(sqlx::query_scalar(sql).bind(session).bind(key).fetch_one(db).await?)
}

/// The elements with these ids that the source still has.
fn found<'e>(ids: &[String], by_id: &HashMap<&str, &'e Element>) -> Vec<&'e Element> {
    ids.iter().filter_map(|id| by_id.get(id.as_str()).copied()).collect()
}

pub struct Split {
    key: String,
    ids: Vec<String>,
}

impl Input for Split {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            key: fields.get("new_group_key", text(0, usize::MAX))?.required()?,
            ids: fields.get("element_ids", list(0, usize::MAX, text(0, usize::MAX)))?.required()?,
        })
    }
}

pub async fn split(ctx: Ctx, user: Principal, sent: Split, mut change: Change) -> Result<Written, Stop> {
    let (session, origin) = session(&ctx, &user, &mut change).await?;
    let key = asked(&ctx)?;
    let row = one(&session, &key, change.db()).await?;
    let new_key = py_strip(&sent.key);
    let refuse = |status, detail: String| Err(Refusal::new(status, detail).into());
    let wrong = StatusCode::UNPROCESSABLE_ENTITY;
    if new_key.is_empty() {
        return refuse(wrong, "new_group_key must not be blank.".to_owned());
    }
    if new_key == key {
        return refuse(wrong, "new_group_key must differ from the source group key.".to_owned());
    }
    let current = texts(&row.element_ids)?;
    let held: HashSet<&String> = current.iter().collect();
    let moved: HashSet<&String> = sent.ids.iter().collect();
    let unknown = moved.difference(&held).count();
    if unknown > 0 {
        return refuse(wrong, format!("{unknown} element id(s) are not in group '{key}'."));
    }
    if moved.is_empty() {
        return refuse(wrong, "element_ids must list at least one element to split out.".to_owned());
    }
    let rest: Vec<String> = current.iter().filter(|id| !moved.contains(id)).cloned().collect();
    if rest.is_empty() {
        let detail = "Cannot split out every element - that would empty the source group. Rename it instead.";
        return refuse(wrong, detail.to_owned());
    }
    if is_taken(&session, new_key, change.db()).await? {
        return refuse(StatusCode::CONFLICT, format!("A group keyed '{new_key}' already exists in this session."));
    }
    let elements = Rows::read(&origin, change.db()).await?.elements(&origin)?;
    let by_id: HashMap<&str, &Element> = elements.iter().map(|element| (element.id.as_str(), element)).collect();
    let fields = grouped_by(&origin)?;
    let taken = Content::of(new_key, &sent.ids, &found(&sent.ids, &by_id), &fields)?;
    taken.add(&session, new_key, change.db()).await?;
    let kept = Content::of(&key, &rest, &found(&rest, &by_id), &fields)?;
    kept.renew(&row, &key, true, change.db()).await?;
    let reply = detail(&session, new_key, change.db()).await?.ordered_as(&taken.quantities)?;
    Ok(done(change, reply))
}

pub struct Merge {
    others: String,
    key: Option<String>,
}

impl Input for Merge {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            others: fields.get("other_group_key", text(0, usize::MAX))?.required()?,
            key: fields.get("new_group_key", text(0, usize::MAX))?.optional(),
        })
    }
}

pub async fn merge(ctx: Ctx, user: Principal, sent: Merge, mut change: Change) -> Result<Written, Stop> {
    let (session, origin) = session(&ctx, &user, &mut change).await?;
    let key = asked(&ctx)?;
    let row = one(&session, &key, change.db()).await?;
    let others: Vec<&str> = sent.others.split(',').map(py_strip).filter(|other| !other.is_empty()).collect();
    let refuse = |status, detail: String| Err(Refusal::new(status, detail).into());
    let wrong = StatusCode::UNPROCESSABLE_ENTITY;
    if others.is_empty() {
        return refuse(wrong, "other_group_key must name at least one group to merge.".to_owned());
    }
    if others.contains(&key.as_str()) {
        return refuse(wrong, "A group cannot be merged into itself.".to_owned());
    }
    let rows: Vec<Row> =
        sqlx::query_as(SEVERAL).bind(&session).bind(&others).fetch_all(change.db()).await.map_err(failed)?;
    let is_there = |key: &str| rows.iter().any(|row| row.group_key == key);
    let missing: Vec<&str> = others.iter().copied().filter(|other| !is_there(other)).collect();
    if !missing.is_empty() {
        let detail = format!("Group(s) not found in this session: {}.", missing.join(", "));
        return refuse(StatusCode::NOT_FOUND, detail);
    }
    let new_key = sent.key.as_deref().map(py_strip).filter(|key| !key.is_empty()).unwrap_or(&key);
    if new_key != key && !is_there(new_key) && is_taken(&session, new_key, change.db()).await? {
        return refuse(StatusCode::CONFLICT, format!("A group keyed '{new_key}' already exists in this session."));
    }
    let mut ids = texts(&row.element_ids)?;
    let mut seen: HashSet<String> = ids.iter().cloned().collect();
    for other in &rows {
        for id in texts(&other.element_ids)? {
            if seen.insert(id.clone()) {
                ids.push(id);
            }
        }
    }
    let elements = Rows::read(&origin, change.db()).await?.elements(&origin)?;
    let by_id: HashMap<&str, &Element> = elements.iter().map(|element| (element.id.as_str(), element)).collect();
    let fields = grouped_by(&origin)?;
    let gone: Vec<&str> = rows.iter().map(|row| row.id.0.as_str()).collect();
    sqlx::query("DELETE FROM oe_match_elements_group WHERE id = ANY($1)").bind(&gone).execute(change.db()).await?;
    let content = Content::of(new_key, &ids, &found(&ids, &by_id), &fields)?;
    let quantities = content.quantities.clone();
    content.renew(&row, new_key, true, change.db()).await?;
    let reply = detail(&session, new_key, change.db()).await?.ordered_as(&quantities)?;
    Ok(done(change, reply))
}

// Nothing in the catalogue.

pub struct NoMatch {
    key: String,
    action: String,
    description: Option<String>,
    unit: Option<String>,
    rate: Option<Num>,
    keep: bool,
}

impl Input for NoMatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let action = fields.get("action", one_of(&["custom", "rfq", "tbd"]))?.required()?;
        if action == "rfq" {
            return Err(Stop::Forward("a request for quotation, which another module writes"));
        }
        fields.only_known(&[
            "group_key",
            "action",
            "custom_description",
            "custom_unit",
            "custom_rate",
            "save_to_my_catalogue",
        ])?;
        Ok(Self {
            key: fields.get("group_key", text(0, usize::MAX))?.required()?,
            action,
            description: fields.get("custom_description", text(0, usize::MAX))?.optional(),
            unit: fields.get("custom_unit", text(0, usize::MAX))?.optional(),
            rate: fields.get("custom_rate", amount)?.optional(),
            keep: fields.get("save_to_my_catalogue", flag)?.or(false)?,
        })
    }
}

pub async fn no_match(ctx: Ctx, user: Principal, sent: NoMatch, mut change: Change) -> Result<Written, Stop> {
    let (session, origin) = session(&ctx, &user, &mut change).await?;
    let row = one(&session, &sent.key, change.db()).await?;
    let mut update = Update::new(GROUPS);
    if sent.action == "tbd" {
        update.set("status", &row.status.as_str(), "tbd");
        update.set("notes", &row.notes.as_deref(), Some("Pending - no good catalogue match"));
    } else {
        custom(&session, &origin, &row, &sent, &mut update, change.db()).await?;
    }
    update.run(&row.id.0, change.db()).await?;
    let reply = detail(&session, &sent.key, change.db()).await?;
    Ok(done(change, reply))
}

/// A text or else another one, without the space around it.
fn stripped_or(text: Option<&str>, otherwise: impl FnOnce() -> String) -> String {
    let text = py_strip(text.unwrap_or_default());
    if text.is_empty() { otherwise() } else { text.to_owned() }
}

/// `_apply_custom_position`
async fn custom(
    session: &str,
    origin: &Origin,
    row: &Row,
    sent: &NoMatch,
    update: &mut Update,
    db: &mut PgConnection,
) -> Result<(), Stop> {
    let description = stripped_or(sent.description.as_deref(), || display_label(&row.group_key));
    let named = [&sent.unit, &row.chosen_unit].into_iter().flatten().find(|unit| !unit.is_empty());
    let unit = stripped_or(named.map(String::as_str), || "pcs".to_owned());
    if unit.chars().count() > 20 {
        return Err(Stop::Forward("a unit too long for its column"));
    }
    let rate = sent.rate.unwrap_or(Num::ZERO).to_string();
    let item = if sent.keep { Some(keep(session, origin, &description, &unit, &rate, db).await?) } else { None };
    let mut metadata = match serde_json::from_str(&row.metadata).map_err(|_| ODD)? {
        Value::Object(fields) => fields,
        Value::Null => Map::new(),
        _ => return Err(ODD),
    };
    metadata.insert("custom_position".to_owned(), json!({"description": description, "unit": unit, "rate": rate}));
    metadata.insert("custom_saved_to_catalogue".to_owned(), item.is_some().into());
    let mut note = format!("Custom: {description} @ {rate} {unit}");
    if let Some((id, code)) = item {
        metadata.insert("custom_catalogue_code".to_owned(), code.as_str().into());
        note.push_str(&format!(" (saved to catalogue as {code})"));
        update.put("chosen_candidate_id", id, "");
    }
    let metadata = Value::Object(metadata);
    if !alike(&metadata) {
        return Err(ODD);
    }
    update.put("chosen_unit", unit, "");
    update.put("chosen_method", "custom", "");
    update.put("confidence", "1.0000", "");
    let now: String = sqlx::query_scalar("SELECT clock_timestamp()::text").fetch_one(db).await?;
    update.put("confirmed_at", now, "::text::timestamptz");
    update.put("status", "confirmed", "");
    update.put("metadata", dumps(&metadata), "::text::json");
    update.put("notes", note, "");
    Ok(())
}

/// `_save_custom_cost_item`: the id and the code of the item in the catalogue.
async fn keep(
    session: &str,
    origin: &Origin,
    description: &str,
    unit: &str,
    rate: &str,
    db: &mut PgConnection,
) -> Result<(String, String), Stop> {
    let (region, currency): (Option<String>, Option<String>) =
        sqlx::query_as("SELECT region, currency FROM oe_projects_project WHERE id = $1")
            .bind(&origin.project_id)
            .fetch_one(&mut *db)
            .await?;
    let region = region.as_deref().map(py_strip).filter(|region| !region.is_empty());
    let currency = currency.unwrap_or_default().to_uppercase();
    if py_strip(&currency).is_empty() {
        return Err(Stop::Forward("a currency that Python takes from the region"));
    }
    let digest = Sha1::digest(py_strip(&description.to_lowercase()).as_bytes());
    let code: String = digest.iter().take(5).map(|byte| format!("{byte:02x}")).collect();
    let code = format!("CUSTOM-{code}");
    let mut held: Vec<Item> = sqlx::query_as(
        "SELECT id, catalog_id, description, unit, rate, currency, is_active, \
         COALESCE(metadata::text, 'null') AS metadata \
         FROM oe_costs_item WHERE code = $1 AND region IS NOT DISTINCT FROM $2 FOR UPDATE",
    )
    .bind(&code)
    .bind(region)
    .fetch_all(&mut *db)
    .await?;
    let marks = [("custom_source", "match_elements"), ("last_session_id", session)];
    if held.len() > 1 || held.first().is_some_and(|item| item.catalog_id.is_some() || !is_id(&item.id)) {
        return Err(Stop::Forward("a code that is held otherwise"));
    }
    if let Some(item) = held.pop() {
        let mut metadata = match serde_json::from_str(&item.metadata).map_err(|_| ODD)? {
            Value::Object(fields) => fields,
            Value::Null => Map::new(),
            _ => return Err(ODD),
        };
        let before = Value::Object(metadata.clone());
        for (name, value) in marks {
            metadata.insert(name.to_owned(), value.into());
        }
        let metadata = Value::Object(metadata);
        let mut update = Update::new("oe_costs_item");
        update.set("description", &item.description.as_str(), description);
        update.set("unit", &item.unit.as_str(), unit);
        update.set("rate", &item.rate.as_str(), rate);
        update.set("currency", &item.currency.as_deref(), Some(currency.as_str()));
        update.set("is_active", &item.is_active, true);
        if !equal(&before, &metadata) {
            if !alike(&metadata) {
                return Err(ODD);
            }
            update.put("metadata", dumps(&metadata), "::text::json");
        }
        update.run(&item.id, db).await?;
        return Ok((item.id, code));
    }
    let id = new_id();
    let metadata: Record = marks.into_iter().map(|(name, value)| (name.to_owned(), value.into())).collect();
    sqlx::query(
        "INSERT INTO oe_costs_item (id, created_at, updated_at, code, description, descriptions, unit, rate, \
         currency, source, classification, components, tags, region, is_active, metadata) \
         SELECT $1, t, t, $2, $3, '{}'::json, $4, $5, $6, 'custom', '{}'::json, '[]'::json, \
         '[\"custom\", \"match-elements\"]'::json, $7, true, $8::text::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&code)
    .bind(description)
    .bind(unit)
    .bind(rate)
    .bind(&currency)
    .bind(region)
    .bind(dumps(&Value::Object(metadata)))
    .execute(db)
    .await?;
    Ok((id, code))
}

#[derive(sqlx::FromRow)]
struct Item {
    id: String,
    catalog_id: Option<String>,
    description: String,
    unit: String,
    rate: String,
    currency: Option<String>,
    is_active: bool,
    metadata: String,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn labels_a_group() {
        for (key, label) in [
            (
                "ifc_class:IfcWallStandardCase|material:Concrete C30/37|level:L01",
                "Wall \u{b7} Concrete C30/37 \u{b7} L01",
            ),
            ("ifc_class:IfcWall|type_name:WALL|material:None", "Wall"),
            ("material:A|material:B", "A"),
            ("none", "none"),
            ("", "Unnamed group"),
        ] {
            assert_eq!(display_label(key), label);
        }
    }
}
