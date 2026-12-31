//! The register of charges and the saved calculations of a project.

use std::{
    collections::{HashMap, HashSet},
    sync::Arc,
};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    num::Num,
    registry::Currencies,
    stored::{Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Value, json};

use crate::{
    Name,
    math::{Chain, Key, Line, RULES, Row, Rule, Site, calculate, chains, findings, in_force, normalise, open_versions},
};

const BY_CHAIN: &str = " ORDER BY chain_id, version";

pub(crate) fn rules_of(rows: Vec<Row>) -> Result<Vec<Rule>, Stop> {
    rows.into_iter().map(Rule::try_from).collect()
}

async fn rules(ctx: &Ctx, country: Option<&str>) -> Result<Vec<Rule>, Stop> {
    let sql = format!("{RULES} WHERE $1::text IS NULL OR country = $1{BY_CHAIN}");
    let rows: Vec<Row> =
        sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(country).fetch_all(&ctx.pool).await.map_err(failed)?;
    rules_of(rows)
}

/// The answer of one version as it is stored, with what the schema adds.
pub(crate) fn answer(
    rule: &Rule,
    state: &str,
    issues: &[&str],
    names: &HashMap<String, String>,
) -> Result<Record, Stop> {
    let mut body: Record = serde_json::from_str(&rule.body).map_err(|_| Stop::Forward("a rule that does not read"))?;
    let brackets = match body.get("brackets") {
        Some(Value::Array(items)) => {
            let part = |item: &Value, name: &str| match item.get(name) {
                None | Some(Value::Null) => Ok(Value::Null),
                Some(text @ Value::String(_)) => Ok(text.clone()),
                Some(_) => Err(Stop::Forward("a bracket that is no text")),
            };
            let written: Result<Vec<Value>, Stop> = items
                .iter()
                .map(|item| Ok(json!({"up_to": part(item, "up_to")?, "rate_pct": part(item, "rate_pct")?})))
                .collect();
            written?
        }
        _ => return Err(Stop::Forward("brackets that are no list")),
    };
    body.insert("brackets".to_owned(), Value::Array(brackets));
    let named = |user: Option<&str>| json!(names.get(user.unwrap_or_default()));
    body.insert("entered_by_name".to_owned(), named(rule.entered_by.as_deref()));
    body.insert("reviewed_by_name".to_owned(), named(rule.reviewed_by.as_deref()));
    body.insert("state".to_owned(), json!(state));
    body.insert("issues".to_owned(), json!(issues));
    Ok(body)
}

fn state(rule: &Rule, chain: &[&Rule], today: &str) -> &'static str {
    if rule.withdrawn {
        return "withdrawn";
    }
    if !open_versions(chain).iter().any(|open| open.id == rule.id) {
        return "replaced";
    }
    if !rule.reviewed {
        return "unreviewed";
    }
    if rule.valid_from.as_str() > today {
        return "upcoming";
    }
    if in_force(chain, today).0.is_some_and(|current| current.id == rule.id) {
        return "in_force";
    }
    if rule.valid_until.as_deref().is_some_and(|until| until < today) { "expired" } else { "replaced" }
}

#[derive(Serialize)]
struct Charge {
    chain_id: Value,
    current: Record,
    versions: Vec<Record>,
}

#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: i64,
    offset: i64,
    limit: i64,
}

pub(crate) async fn charges(ctx: Ctx, _: Principal) -> Outcome {
    let country = ask::text(&ctx, "country", 2, 2)?;
    let search = ask::text(&ctx, "search", 0, 200)?.unwrap_or_default();
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(100);
    let today = match ask::day(&ctx, "today")? {
        Some(day) => day.to_string(),
        None => sqlx::query_scalar("SELECT (now() AT TIME ZONE 'utc')::date::text").fetch_one(&ctx.pool).await?,
    };
    let country = country.map(|c| oe_core::text::py_strip(c).to_uppercase());
    let rules = rules(&ctx, country.as_deref()).await?;
    let mut issues: HashMap<&str, Vec<&str>> = HashMap::new();
    for (rule, element) in findings(&rules, &today)? {
        let found = issues.entry(element).or_default();
        if !found.contains(&rule) {
            found.push(rule);
        }
    }
    let needle = normalise(search, "-")?;
    let mut shown: Vec<((Key, String), Chain<'_>)> = Vec::new();
    for chain in chains(&rules) {
        let Some(first) = chain.first().copied() else { continue };
        let text = format!("{} {} {}", first.label(), first.name, first.code);
        if normalise(&text, "-")?.contains(&needle) {
            shown.push(((first.key()?, normalise(&first.name, "-")?), chain));
        }
    }
    // The chains come in the order of their ids, which a stable sort keeps among equals.
    shown.sort_by(|((a, m), _), ((b, n), _)| (a.sorting(), m).cmp(&(b.sorting(), n)));
    let total = i64::try_from(shown.len()).unwrap_or(i64::MAX);
    let from = usize::try_from(offset).unwrap_or(usize::MAX);
    let page: Vec<Chain<'_>> =
        shown.into_iter().skip(from).take(usize::try_from(limit).unwrap_or(500)).map(|(_, chain)| chain).collect();
    let users: Vec<&str> = page
        .iter()
        .flatten()
        .flat_map(|r| [r.entered_by.as_deref(), r.reviewed_by.as_deref()])
        .flatten()
        .filter(|user| oe_core::text::is_id(user))
        .collect();
    let names: Vec<(String, String)> =
        sqlx::query_as("SELECT id::text, full_name FROM oe_users_user WHERE id::text = ANY($1) AND full_name <> ''")
            .bind(&users)
            .fetch_all(&ctx.pool)
            .await?;
    let names: HashMap<String, String> = names.into_iter().collect();
    let mut items = Vec::with_capacity(page.len());
    for chain in page {
        let current = in_force(&chain, &today).0.map(|r| r.id.clone());
        let states: Vec<&str> = chain.iter().map(|r| state(r, &chain, &today)).collect();
        let mut versions = Vec::with_capacity(chain.len());
        for (rule, state) in chain.iter().zip(&states) {
            let found = issues.get(rule.id.as_str()).map_or(&[][..], Vec::as_slice);
            versions.push((rule.version, answer(rule, state, found, &names)?, rule.id.clone(), *state));
        }
        versions.sort_by_key(|(version, ..)| -version);
        let first = versions
            .iter()
            .find(|(.., id, _)| current.as_ref() == Some(id))
            .or_else(|| versions.iter().find(|(.., state)| *state != "withdrawn"))
            .or_else(|| versions.first())
            .map(|(_, body, ..)| body.clone());
        let Some(first) = first else { continue };
        items.push(Charge {
            chain_id: first.get("chain_id").cloned().unwrap_or_default(),
            current: first,
            versions: versions.into_iter().map(|(_, body, ..)| body).collect(),
        });
    }
    Reply::json(&Page { items, total, offset, limit })
}

#[derive(sqlx::FromRow)]
struct Saved {
    country: String,
    region: String,
    municipality: String,
    on_date: String,
    currency: String,
    bases: Stored<Record>,
    exemptions: Stored<Vec<String>>,
    charges: Stored<Vec<Record>>,
    body: String,
}

/// The line of a saved charge, as `_fingerprint` reads it.
fn saved(charge: &Record) -> Result<Line, Stop> {
    let text = |name: &str| match charge.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(Stop::Forward("a saved charge of another form")),
    };
    let odd = Stop::Forward("a saved charge of another form");
    Ok(Line {
        code: text("charge_code")?.ok_or(odd)?,
        status: text("status")?.ok_or(Stop::Forward("a saved charge of another form"))?,
        rule: text("rule_id")?,
        amount: text("amount")?,
    })
}

pub(crate) async fn calculations(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 100)?.unwrap_or(20);
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_local_charges_calculation WHERE project_id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await?;
    let sql = concat!(
        "SELECT country, region, municipality, on_date::text AS on_date, currency, bases::text AS bases, \
                exemptions::text AS exemptions, charges::text AS charges, \
                json_build_object('id', id, 'project_id', project_id, 'country', country, 'region', region, \
                'municipality', municipality, 'on_date', on_date, 'currency', currency, 'bases', bases, \
                'exemptions', exemptions, 'charges', charges, 'total', total::text, \
                'provisional_total', provisional_total::text, 'complete', complete, 'created_at', ",
        oe_core::moment!("created_at"),
        ", 'created_by', created_by)::text AS body \
           FROM oe_local_charges_calculation WHERE project_id = $1 \
          ORDER BY created_at DESC, id OFFSET $2 LIMIT $3"
    );
    let rows: Vec<Saved> =
        sqlx::query_as(sql).bind(project).bind(offset).bind(limit).fetch_all(&ctx.pool).await.map_err(failed)?;
    let declared: Arc<HashMap<String, Vec<Name>>> = ctx.registry("tables/local_charge_kinds.json")?;
    let currencies = ctx.registry::<Currencies>(Currencies::FILE)?;
    let mut held: HashMap<String, Vec<Rule>> = HashMap::new();
    let mut items = Vec::with_capacity(rows.len());
    for row in rows {
        if !held.contains_key(&row.country) {
            let found = rules(&ctx, Some(&row.country)).await?;
            held.insert(row.country.clone(), found);
        }
        let mut bases = HashMap::new();
        for (code, written) in &row.bases.0 {
            let written = written.as_str().ok_or(Stop::Forward("a base that is no text"))?;
            let amount = Num::read(written)?.ok_or(Stop::Forward("a base that is no number"))?;
            bases.insert(code.clone(), amount);
        }
        let site = Site {
            place: Key::of(&row.country, &row.region, &row.municipality)?,
            on: &row.on_date,
            bases,
            currency: &row.currency,
            exemptions: &row.exemptions.0,
        };
        let expected: Vec<&str> =
            declared.get(&row.country).map(|kinds| kinds.iter().map(|k| k.code.as_str()).collect()).unwrap_or_default();
        let now = calculate(&held[&row.country], &site, &expected, &currencies)?;
        let then: Result<HashSet<Line>, Stop> = row.charges.0.iter().map(saved).collect();
        let mut body: Record =
            serde_json::from_str(&row.body).map_err(|_| Stop::Forward("a calculation that does not read"))?;
        body.insert("outdated".to_owned(), json!(now != then?));
        items.push(body);
    }
    Reply::json(&Page { items, total, offset, limit })
}
