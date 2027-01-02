//! The governance catalogues of `project_governance/catalogue_store.py`: what the code ships comes
//! from [`crate::registry`], what a company wrote itself from the database. An installation with an
//! active pack is left to Python, as a pack may bring catalogues of its own.

use std::{
    borrow::Cow,
    collections::{BTreeMap, BTreeSet, HashMap},
    sync::Arc,
};

use http::StatusCode;
use serde::Deserialize;
use serde_json::{Map, Value, json};

use crate::{
    Ctx, Outcome, Principal, Refusal, Reply, Stop, ask,
    stored::{Id, Record, Stored, alike, failed},
    text::py_strip,
};

/// The catalogues of one kind, `registry_export.py`.
#[derive(Deserialize)]
struct Kind {
    diff_groups: Vec<String>,
    items: Vec<Record>,
    /// By country, under `""` for every other one.
    defaults: HashMap<String, String>,
}

/// How a module names its refusals: `"permits.errors.<code>"` of the texts in `modules/permits`.
#[derive(Clone, Copy)]
pub struct Named {
    pub module: &'static str,
    pub prefix: &'static str,
}

impl Named {
    /// `as_detail` of the module's error, with the message in the language of the reader.
    #[must_use]
    pub fn not_found(self, ctx: &Ctx, code: &str) -> Stop {
        self.refusal(ctx, StatusCode::NOT_FOUND, code)
    }

    /// `conflict`: the state of the record does not allow it now.
    #[must_use]
    pub fn conflict(self, ctx: &Ctx, code: &str) -> Stop {
        self.refusal(ctx, StatusCode::CONFLICT, code)
    }

    fn refusal(self, ctx: &Ctx, status: StatusCode, code: &str) -> Stop {
        let key = format!("{}.{code}", self.prefix);
        let said = ctx.texts(&format!("modules/{}/messages", self.module)).and_then(|texts| texts.say(&key, &[]));
        match said {
            Ok(message) => {
                let detail = json!({"code": code, "message_key": key, "message": message});
                Refusal::new(status, detail).into()
            }
            Err(stop) => stop,
        }
    }
}

const UNKNOWN: &str = "unknown_catalogue";
/// The catalogue of every kind for a country none is written for.
const NEUTRAL: &str = "neutral";
const ODD: Stop = Stop::Forward("a catalogue of another form");

fn plain(name: &str) -> bool {
    !name.is_empty() && name.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
}

fn shipped(ctx: &Ctx, kind: &str) -> Result<Arc<Kind>, Stop> {
    if !plain(kind) {
        return Err(ODD);
    }
    ctx.registry(format!("tables/catalogues/{kind}.json"))
}

/// The body of a shipped catalogue in its version, or in the latest one. `None` when there is none.
pub fn body(ctx: &Ctx, kind: &'static str, id: &str, version: Option<i64>) -> Result<Option<Arc<Record>>, Stop> {
    if !shipped(ctx, kind)?.items.iter().any(|item| item.get("id").and_then(Value::as_str) == Some(id)) {
        return Ok(None);
    }
    let body: Arc<Record> = ctx.registry(format!("tables/catalogues/{kind}/{id}.json"))?;
    Ok(Some(body).filter(|body| version.is_none_or(|version| body.get("version") == Some(&version.into()))))
}

/// What a project has pinned. Only a shipped catalogue is resolved here.
#[derive(Debug, sqlx::FromRow)]
pub struct Pin {
    pub catalogue_source: String,
    pub catalogue_id: String,
    pub catalogue_version: i32,
}

/// The body a project has pinned, or the refusal of the module.
pub fn pinned(ctx: &Ctx, kind: &'static str, pin: &Pin, named: Named) -> Result<Arc<Record>, Stop> {
    if pin.catalogue_source != "shipped" {
        return Err(Stop::Forward("a catalogue that does not come with the code"));
    }
    body(ctx, kind, &pin.catalogue_id, Some(pin.catalogue_version.into()))?.ok_or_else(|| named.not_found(ctx, UNKNOWN))
}

/// What a module has pinned for the project of the path. `table` holds one row for each project.
pub async fn pin(ctx: &Ctx, table: &'static str) -> Result<Option<Pin>, Stop> {
    let text =
        format!("SELECT catalogue_source, catalogue_id, catalogue_version FROM {table} WHERE project_id = $1 LIMIT 1");
    Ok(sqlx::query_as(sqlx::AssertSqlSafe(text)).bind(ctx.project()?).fetch_optional(&ctx.pool).await?)
}

/// The shipped catalogues that speak for this country when none of them is its default.
pub fn rivals(ctx: &Ctx, kind: &str, country: Option<&str>) -> Result<Vec<String>, Stop> {
    let country = country.map(|country| py_strip(country).to_uppercase()).unwrap_or_default();
    let speaks = |item: &Record| {
        let countries = item.get("jurisdiction_countries").and_then(Value::as_array);
        countries.is_some_and(|countries| countries.iter().any(|code| code.as_str() == Some(country.as_str())))
    };
    let shipped = shipped(ctx, kind)?;
    if shipped.defaults.contains_key(&country) {
        return Ok(Vec::new());
    }
    let ids = shipped.items.iter().filter(|item| speaks(item)).filter_map(|item| item.get("id")?.as_str());
    Ok(ids.map(str::to_owned).collect())
}

/// `default_catalogue_pin` for a new project of `country`, or the neutral catalogue of the kind.
pub fn starts_with(ctx: &Ctx, kind: &str, country: Option<&str>) -> Result<Pin, Stop> {
    if ctx.state.active_pack()?.is_some() {
        return Err(Stop::Forward("the active pack may name another catalogue"));
    }
    let shipped = shipped(ctx, kind)?;
    let country = country.map(|country| py_strip(country).to_uppercase()).unwrap_or_default();
    let id = shipped.defaults.get(&country).or_else(|| shipped.defaults.get("")).map_or(NEUTRAL, String::as_str);
    let item = shipped.items.iter().find(|item| item.get("id").and_then(Value::as_str) == Some(id));
    let version = item.and_then(|item| item.get("latest_version")).and_then(Value::as_i64);
    let catalogue_version = version.and_then(|version| i32::try_from(version).ok()).ok_or(ODD)?;
    Ok(Pin { catalogue_source: "shipped".to_owned(), catalogue_id: id.to_owned(), catalogue_version })
}

/// What a new pin of the project of the path names, by its country.
pub async fn default_pin(ctx: &Ctx, kind: &str) -> Result<Pin, Stop> {
    let country: Option<Option<String>> =
        sqlx::query_scalar("SELECT country_code FROM oe_projects_project WHERE id = $1")
            .bind(ctx.project()?)
            .fetch_optional(&ctx.pool)
            .await?;
    starts_with(ctx, kind, country.flatten().as_deref())
}

/// A shipped body as the whole answer.
pub fn answer(body: &Record) -> Outcome {
    if body.values().all(alike) { Reply::json(body) } else { Err(ODD) }
}

#[derive(sqlx::FromRow)]
struct Own {
    id: Id,
    code: String,
    name: String,
    state: String,
    based_on: String,
    review_status: Option<Stored<Value>>,
    phases: Option<Stored<Value>>,
    versions: Vec<i32>,
}

/// The catalogues of a company. The latest published body is read when there is one, else the draft.
const OWN: &str = "\
    SELECT c.id, c.code, c.name, c.state, c.based_on, (c.draft_body->'review_status')::text AS review_status, \
           (COALESCE(latest.body, c.draft_body)->'phases')::text AS phases, \
           ARRAY(SELECT v.version FROM oe_governance_catalogue_version v \
                  WHERE v.catalogue_id = c.id ORDER BY v.version) AS versions \
      FROM oe_governance_catalogue c \
      LEFT JOIN LATERAL (SELECT v.body FROM oe_governance_catalogue_version v \
                          WHERE v.catalogue_id = c.id ORDER BY v.version DESC LIMIT 1) latest ON true \
     WHERE c.tenant_id = $1 AND c.kind = $2 ORDER BY c.code";

/// `x or None` for a value that has to be of one type.
fn filled(value: Option<&Value>) -> Option<&Value> {
    value.filter(|value| match value {
        Value::Null | Value::Bool(false) => false,
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(fields) => !fields.is_empty(),
        Value::Number(number) => number.as_f64() != Some(0.0),
        Value::Bool(true) => true,
    })
}

/// `_phase_items` of a body somebody wrote.
fn phases(value: Option<&Value>) -> Result<Vec<Value>, Stop> {
    let Some(value) = filled(value) else { return Ok(Vec::new()) };
    let mut items = Vec::new();
    for phase in value.as_array().ok_or(ODD)? {
        let phase = phase.as_object().ok_or(ODD)?;
        let order = match phase.get("order") {
            None | Some(Value::Null) => None,
            Some(order) => Some(order.as_i64().ok_or(ODD)?),
        };
        let key = filled(phase.get("name_key"));
        let text = filled(phase.get("labels"));
        if key.is_some_and(|key| !key.is_string()) || text.is_some_and(|text| !text.is_object()) {
            return Err(ODD);
        }
        let item = json!({"code": phase.get("code"), "order": order, "name": {"key": key, "text": text}});
        items.push(((order.is_none(), order.unwrap_or(0)), item));
    }
    items.sort_by_key(|(at, _)| *at);
    Ok(items.into_iter().map(|(_, item)| item).collect())
}

fn own(kind: &str, row: Own) -> Result<Record, Stop> {
    let review = match row.review_status {
        None => "unconfirmed".to_owned(),
        Some(Stored(Value::Null)) => "None".to_owned(),
        Some(Stored(Value::String(status))) => status,
        Some(_) => return Err(ODD),
    };
    let item = json!({
        "kind": kind,
        "source": "tenant",
        "id": row.id,
        "code": row.code,
        "name": {"key": null, "text": {"en": row.name}},
        "state": row.state,
        "versions": row.versions,
        "latest_version": row.versions.last(),
        "based_on": row.based_on,
        "review_status": review,
        "jurisdiction_countries": [],
        "phases": phases(row.phases.as_ref().map(|phases| &phases.0))?,
    });
    if let Value::Object(item) = item { Ok(item) } else { Err(ODD) }
}

/// `CatalogueStore.list_available`: the shipped catalogues and those of the caller, each with
/// whether a new project of `country` starts with it.
pub async fn available(ctx: &Ctx, user: &Principal, kind: &str, country: Option<&str>) -> Result<Vec<Record>, Stop> {
    if ctx.state.active_pack()?.is_some() {
        return Err(Stop::Forward("the active pack may bring catalogues of its own"));
    }
    let shipped = shipped(ctx, kind)?;
    let rows: Vec<Own> = sqlx::query_as(OWN).bind(&user.id).bind(kind).fetch_all(&ctx.pool).await.map_err(failed)?;
    let country = country.map(|country| py_strip(country).to_uppercase()).unwrap_or_default();
    let default = shipped.defaults.get(&country).or_else(|| shipped.defaults.get(""));
    let mut items = shipped.items.clone();
    for item in &mut items {
        let starts = default.is_some_and(|id| item.get("id").and_then(Value::as_str) == Some(id));
        item.insert("default".to_owned(), starts.into());
    }
    for row in rows {
        let mut item = own(kind, row)?;
        item.insert("default".to_owned(), false.into());
        items.push(item);
    }
    Ok(items)
}

/// The whole list in the envelope of a page.
pub fn page(items: &[Record]) -> Outcome {
    let total = items.len();
    Reply::json(&json!({"items": items, "total": total, "offset": 0, "limit": total}))
}

/// Whether Python calls two stored values equal: `1`, `1.0` and `true` are.
fn same(a: &Value, b: &Value) -> bool {
    let number = |value: &Value| match value {
        Value::Bool(flag) => Some(f64::from(u8::from(*flag))),
        value => value.as_f64(),
    };
    match (a, b) {
        (Value::Number(a), Value::Number(b)) if !a.is_f64() && !b.is_f64() => a == b,
        (Value::Bool(a), Value::Bool(b)) => a == b,
        (Value::Number(_) | Value::Bool(_), Value::Number(_) | Value::Bool(_)) => number(a) == number(b),
        (Value::Array(a), Value::Array(b)) => a.len() == b.len() && a.iter().zip(b).all(|(a, b)| same(a, b)),
        (Value::Object(a), Value::Object(b)) => {
            a.len() == b.len() && a.iter().all(|(name, a)| b.get(name).is_some_and(|b| same(a, b)))
        }
        (a, b) => a == b,
    }
}

/// `_item_key`: what tells the entries of a list apart.
fn key(group: &str, item: &Value) -> Result<String, Stop> {
    let item = item.as_object().ok_or(ODD)?;
    let part = |name: &str| match item.get(name) {
        None | Some(Value::Null) => Ok("None"),
        Some(Value::String(text)) => Ok(text.as_str()),
        Some(_) => Err(ODD),
    };
    Ok(match group {
        "folders" => format!("{}/{}", part("area")?, part("code")?),
        "readiness_criteria" => format!("{}/{}/{}", part("area")?, part("gate")?, part("code")?),
        _ => part("code")?.to_owned(),
    })
}

fn entries<'a>(group: &str, body: &'a Record) -> Result<BTreeMap<String, &'a Value>, Stop> {
    let Some(list) = filled(body.get(group)) else { return Ok(BTreeMap::new()) };
    list.as_array().ok_or(ODD)?.iter().map(|item| Ok((key(group, item)?, item))).collect()
}

/// `diff_bodies`: the codes added, removed and changed in every list.
fn differences(old: &Record, new: &Record, groups: &[String]) -> Result<Value, Stop> {
    let lists = |name: &&String| filled(new.get(*name)).or_else(|| old.get(*name)).is_some_and(Value::is_array);
    let groups: Vec<Cow<'_, str>> = if groups.is_empty() {
        let names: BTreeSet<&String> = old.keys().chain(new.keys()).filter(lists).collect();
        names.into_iter().map(|name| name.as_str().into()).collect()
    } else {
        groups.iter().map(|name| name.as_str().into()).collect()
    };
    let mut out = Map::new();
    for group in groups {
        let (a, b) = (entries(&group, old)?, entries(&group, new)?);
        let added: Vec<_> = b.keys().filter(|key| !a.contains_key(*key)).collect();
        let removed: Vec<_> = a.keys().filter(|key| !b.contains_key(*key)).collect();
        let changed: Vec<_> =
            a.iter().filter(|(key, a)| b.get(*key).is_some_and(|b| !same(a, b))).map(|(key, _)| key).collect();
        let found = json!({"added": added, "removed": removed, "changed": changed});
        out.insert(group.into_owned(), found);
    }
    Ok(Value::Object(out))
}

/// `CatalogueStore.diff` behind `…/{catalogue_id}/diff?from=&to=`: two published versions of a
/// catalogue of the caller, which has to be of `kind` when the route is for one kind only.
pub async fn changes(ctx: &Ctx, user: &Principal, kind: Option<&str>, named: Named) -> Outcome {
    type Found = (String, Option<Stored<Record>>, Option<Stored<Record>>);
    let from = ask::required(ask::whole(ctx, "from", 1, i32::MAX.into())?)?;
    let to = ask::required(ask::whole(ctx, "to", 1, i32::MAX.into())?)?;
    let found: Option<Found> = sqlx::query_as(
        "SELECT c.kind, a.body::text, b.body::text FROM oe_governance_catalogue c \
           LEFT JOIN oe_governance_catalogue_version a ON a.catalogue_id = c.id AND a.version = $3 \
           LEFT JOIN oe_governance_catalogue_version b ON b.catalogue_id = c.id AND b.version = $4 \
          WHERE c.id = $1 AND c.tenant_id = $2",
    )
    .bind(ctx.id("catalogue_id")?)
    .bind(&user.id)
    .bind(from)
    .bind(to)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let Some((of, old, new)) = found else { return Err(named.not_found(ctx, UNKNOWN)) };
    if kind.is_some_and(|kind| kind != of) {
        return Err(Refusal::new(StatusCode::NOT_FOUND, json!({"code": UNKNOWN})).into());
    }
    let (Some(old), Some(new)) = (old, new) else { return Err(named.not_found(ctx, UNKNOWN)) };
    let groups = differences(&old.0, &new.0, &shipped(ctx, &of)?.diff_groups)?;
    Reply::json(&json!({"from": from, "to": to, "groups": groups}))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn record(value: Value) -> Record {
        value.as_object().unwrap().clone()
    }

    #[test]
    fn equal_as_in_python() {
        for (a, b, equal) in [
            (json!(1), json!(1.0), true),
            (json!(true), json!(1), true),
            (json!(false), json!(0.0), true),
            (json!(true), json!(2), false),
            (json!("1"), json!(1), false),
            (json!(null), json!(false), false),
            (json!({"a": 1, "b": [2]}), json!({"b": [2.0], "a": 1}), true),
            (json!({"a": 1}), json!({"b": 1}), false),
            (json!([1]), json!([1, 2]), false),
        ] {
            assert_eq!(same(&a, &b), equal, "{a} {b}");
        }
    }

    #[test]
    fn what_changed() {
        let old = record(json!({
            "phases": [{"code": "b", "order": 1}, {"code": "a"}, {"code": "c"}], "folders": [{"area": "x", "code": "1"}],
            "gates": null, "version": 1,
        }));
        let new = record(json!({"phases": [{"code": "b", "order": 2}, {"code": "a"}, {"order": 1}], "folders": []}));
        let groups = ["phases", "folders", "gates"].map(str::to_owned);
        let of = |old: &Record, new: &Record, groups: &[String]| differences(old, new, groups).ok();
        assert_eq!(
            of(&old, &new, &groups).unwrap(),
            json!({
                "phases": {"added": ["None"], "removed": ["c"], "changed": ["b"]},
                "folders": {"added": [], "removed": ["x/1"], "changed": []},
                "gates": {"added": [], "removed": [], "changed": []},
            })
        );
        // Without named groups every list counts, in the order of the names.
        let all = of(&old, &new, &[]).unwrap();
        assert_eq!(all.as_object().unwrap().keys().collect::<Vec<_>>(), ["folders", "phases"]);
        assert!(of(&record(json!({"phases": ["a"]})), &new, &groups).is_none());
        assert!(of(&record(json!({"phases": [{"code": 1}]})), &new, &groups).is_none());
    }

    #[test]
    fn phases_of_a_draft() {
        let written = json!([
            {"code": "late", "order": null, "labels": {}},
            {"code": "second", "order": 2, "labels": {"de": "Zwei"}},
            {"code": "first", "order": 1, "name_key": "k"},
        ]);
        let items = phases(Some(&written)).ok().unwrap();
        assert_eq!(
            Value::Array(items),
            json!([
                {"code": "first", "order": 1, "name": {"key": "k", "text": null}},
                {"code": "second", "order": 2, "name": {"key": null, "text": {"de": "Zwei"}}},
                {"code": "late", "order": null, "name": {"key": null, "text": null}},
            ])
        );
        assert!(phases(None).ok().unwrap().is_empty());
        for odd in [json!({"a": 1}), json!(["a"]), json!([{"order": "1"}]), json!([{"labels": "x"}])] {
            assert!(phases(Some(&odd)).is_err(), "{odd}");
        }
    }
}
