//! One agreement in detail: the summary, its terms, what the packs of its market say, the findings
//! and the rate period in force. Its creation and changes.

use std::sync::LazyLock;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Outcome, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{self, amount, decimal as places, one_of, text},
    num::Num,
    projects, stored,
};
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

use crate::{
    CONTRACT, Contract, Use, consumed, contract, date, decimal, figure, missing,
    prices::{self, Period},
    rules, summary, term, word,
};

fn file(text: &str) -> Value {
    serde_json::from_str(text).expect("the file Python reads is JSON")
}

static MARKETS: LazyLock<Map<String, Value>> = LazyLock::new(|| {
    let data = file(include_str!("../../../../backend/app/core/country_data/framework_agreements.json"));
    let markets = data.get("markets").and_then(Value::as_object).cloned().unwrap_or_default();
    markets
        .into_iter()
        .filter(|(_, market)| market.is_object())
        .map(|(code, market)| (code.to_uppercase(), market))
        .collect()
});

static GROUPS: LazyLock<Value> =
    LazyLock::new(|| file(include_str!("../../../../backend/app/core/country_data/supranational_markets.json")));

/// The market of a country and the unions it belongs to, those that have a pack.
fn chain(country: &str) -> Vec<String> {
    let code = oe_core::text::py_strip(country).to_uppercase();
    if code.is_empty() {
        return Vec::new();
    }
    let mut unions: Vec<String> = GROUPS
        .get("markets")
        .and_then(Value::as_object)
        .map(|groups| {
            let holds = |members: &Value| {
                members.as_array().is_some_and(|members| {
                    members.iter().filter_map(Value::as_str).any(|one| one.trim().eq_ignore_ascii_case(&code))
                })
            };
            groups.iter().filter(|(_, members)| holds(members)).map(|(name, _)| name.trim().to_uppercase()).collect()
        })
        .unwrap_or_default();
    unions.sort();
    std::iter::once(code).chain(unions).filter(|market| MARKETS.contains_key(market)).collect()
}

/// `pack_profile`, and the term limit of the kind of client.
fn pack(country: &str, client_kind: &str) -> Result<(Value, Option<(i64, String)>), Stop> {
    let markets = chain(country);
    let (mut variant, mut limit) = ("neutral".to_owned(), None);
    let mut lists: [Vec<Value>; 4] = [Vec::new(), Vec::new(), Vec::new(), Vec::new()];
    let (mut preset, mut least) = (Value::Null, Value::Null);
    let truthy = |value: Option<&Value>| value.filter(|value| oe_core::json::truthy(value)).cloned();
    for market in &markets {
        let Some(entry) = MARKETS.get(market) else { continue };
        if variant == "neutral"
            && let Some(own) = entry.get("term_variant").and_then(Value::as_str).filter(|own| !own.is_empty())
        {
            own.clone_into(&mut variant);
        }
        if limit.is_none() {
            let stated = entry.get("term_limits").and_then(Value::as_array).into_iter().flatten();
            for one in stated {
                if one.get("client_kind").and_then(Value::as_str) == Some(client_kind) {
                    let years = one.get("years").and_then(Value::as_i64);
                    let source = one.get("source").and_then(Value::as_str);
                    let (Some(years), Some(source)) = (years, source) else {
                        return Err(Stop::Forward("a term limit Python reads its own way"));
                    };
                    limit = Some((years, source.to_owned()));
                    break;
                }
            }
        }
        for (list, key) in lists.iter_mut().zip(["pack_fields", "condition_tags", "escalation_templates", "notes"]) {
            for value in entry.get(key).and_then(Value::as_array).into_iter().flatten() {
                if !list.contains(value) {
                    list.push(value.clone());
                }
            }
        }
        if preset.is_null()
            && let Some(own) = truthy(entry.get("measurement_preset"))
        {
            preset = own;
        }
        if least.is_null()
            && let Some(own) = truthy(entry.get("min_value_required"))
        {
            least = own;
        }
    }
    let [fields, tags, templates, notes] = lists;
    let body = json!({
        "markets": markets,
        "term_variant": variant,
        "term_limit": limit.as_ref().map(|(years, source)| json!({"years": years, "source": source})),
        "pack_fields": fields,
        "condition_tags": tags,
        "escalation_templates": templates,
        "notes": notes,
        "measurement_preset": preset,
        "min_value_required": least,
    });
    Ok((body, limit))
}

/// Years of the term to one decimal, as `str(Decimal.normalize())` writes them.
async fn years(ctx: &Ctx, start: &str, end: &str) -> Result<Num, Stop> {
    let months: i32 = sqlx::query_scalar(
        "SELECT ((date_part('year', a) - date_part('year', s)) * 12 + date_part('month', a) - date_part('month', s) \
         - CASE WHEN date_part('day', a) < date_part('day', s) THEN 1 ELSE 0 END)::int4 \
         FROM (SELECT $2::date + 1 AS a, $1::date AS s) d",
    )
    .bind(start)
    .bind(end)
    .fetch_one(&ctx.pool)
    .await?;
    let months = u128::try_from(months).map_err(|_| Stop::Forward("a term that ends before it starts"))?;
    let years = Num::new(months, 0).over(Num::new(12, 0))?.round_even(1)?.to_string();
    let short = years.strip_suffix(".0").unwrap_or(&years);
    if !short.contains('.') && short.len() > 1 && short.ends_with('0') {
        return Err(Stop::Forward("a term Python writes with an exponent"));
    }
    decimal(short)
}

fn normal(value: Num) -> String {
    let text = value.to_string();
    if text.contains('.') { text.trim_end_matches('0').trim_end_matches('.').to_owned() } else { text }
}

/// Items ordered beyond their greatest quantity.
async fn over_max(ctx: &Ctx, agreement: &str) -> Result<Vec<(String, String, String)>, Stop> {
    let items: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT id, code, max_qty::text FROM oe_framework_rate_item WHERE agreement_id = $1 AND max_qty IS NOT NULL \
         ORDER BY sort_order, code",
    )
    .bind(agreement)
    .fetch_all(&ctx.pool)
    .await?;
    let ordered: Vec<(String, String)> = sqlx::query_as(
        "SELECT split_part(l.source_key, '@', 1), \
         sum(CASE WHEN c.status IN ('active', 'suspended', 'completed') THEN l.quantity ELSE 0 END)::text \
         FROM oe_contracts_contract_line l JOIN oe_contracts_contract c ON c.id = l.contract_id \
         WHERE c.contract_type = 'call_off' AND c.parent_contract_id = $1 AND l.origin = 'framework_item' \
         AND l.source_key IS NOT NULL GROUP BY 1",
    )
    .bind(agreement)
    .fetch_all(&ctx.pool)
    .await?;
    let mut out = Vec::new();
    for (id, code, most) in items {
        let key = format!("{}{id}", crate::PREFIX);
        let quantity = figure(ordered.iter().find(|(own, _)| *own == key).map(|(_, sum)| sum.as_str()))?;
        let most = decimal(&most)?;
        if quantity.compare(most)?.is_gt() {
            out.push((code, normal(quantity), normal(most)));
        }
    }
    Ok(out)
}

/// `cap_status` of an agreement with no new order.
fn cap_of(terms: &Value, used: Num) -> Result<Option<rules::Cap>, Stop> {
    let Some(cap) = term(terms, "cap_value")?.filter(|cap| cap.is_positive()) else { return Ok(None) };
    let threshold = term(terms, "threshold_pct")?.filter(|value| !value.is_zero()).unwrap_or(Num::new(80, 0));
    let total = used.round(2)?;
    let pct = total.over(cap)?.times(Num::HUNDRED)?.round(2)?;
    Ok(Some(rules::Cap {
        exceeded: total.compare(cap)?.is_gt(),
        threshold_reached: pct.compare(threshold)?.is_ge(),
        total_after: total,
        cap: cap.round(2)?,
        headroom_before: cap.minus(used)?.round(2)?,
        pct_after: pct,
    }))
}

/// Days left and share ordered of a guaranteed minimum, when it is at risk.
async fn min_risk(
    ctx: &Ctx,
    terms: &Value,
    ordered: Num,
    (start, end): (&str, &str),
    today: &str,
) -> Result<Option<(i32, String)>, Stop> {
    let Some(least) = term(terms, "min_value")?.filter(|least| least.is_positive()) else { return Ok(None) };
    if end <= start {
        return Ok(None);
    }
    let (span, passed, left): (i32, i32, i32) = sqlx::query_as(
        "SELECT $2::date - $1::date, greatest(0, least($3::date - $1::date, $2::date - $1::date)), \
         greatest(0, $2::date - $3::date)",
    )
    .bind(start)
    .bind(end)
    .bind(today)
    .fetch_one(&ctx.pool)
    .await?;
    let pct = ordered.over(least)?.times(Num::HUNDRED)?.round(2)?;
    let elapsed =
        Num::new(u128::from(passed.unsigned_abs()) * 100, 0).over(Num::new(u128::from(span.unsigned_abs()), 0))?;
    let at_risk = elapsed.compare(Num::new(50, 0))?.is_ge()
        && pct.compare(Num::HUNDRED)?.is_lt()
        && pct.compare(elapsed)?.is_lt();
    Ok(at_risk.then(|| (left, pct.to_string())))
}

fn used_on(used: &Use, basis: &str) -> Result<Num, Stop> {
    figure(match basis {
        "certified" => used.certified.as_deref(),
        "invoiced" => used.invoiced.as_deref(),
        _ => used.committed.as_deref(),
    })
}

/// `db` sees the rows of a change that is not complete yet.
pub(crate) async fn answer(ctx: &Ctx, db: &mut PgConnection, row: &Contract) -> Result<Value, Stop> {
    let today: String =
        sqlx::query_scalar("SELECT ((now() AT TIME ZONE 'utc')::date)::text").fetch_one(&ctx.pool).await?;
    let (_, mut out) = summary(ctx, row, &today).await?;
    // Python counts the orders of the month for the list alone.
    out["orders_this_month"] = 0.into();
    let terms = &row.terms;
    if !stored::alike(terms) {
        return Err(Stop::Forward("terms Python writes its own way"));
    }
    let country: Option<Option<String>> =
        sqlx::query_scalar("SELECT country_code FROM oe_projects_project WHERE id = $1")
            .bind(&row.project_id)
            .fetch_optional(&ctx.pool)
            .await?;
    let country = country.flatten().unwrap_or_default();
    let (profile, limit) = pack(&country, word(terms, "client_kind", "classic")?)?;
    let metadata: Option<String> = sqlx::query_scalar("SELECT metadata::text FROM oe_contracts_contract WHERE id = $1")
        .bind(&row.id)
        .fetch_one(&mut *db)
        .await?;
    let metadata = oe_core::json::record(metadata.as_deref().unwrap_or("{}"))?;
    let overrides = match metadata.get("cap_overrides") {
        None | Some(Value::Null) => Value::Array(Vec::new()),
        Some(list @ Value::Array(_)) => list.clone(),
        Some(_) => return Err(Stop::Forward("cap overrides of another shape")),
    };
    let used = consumed(ctx, row, &today).await?;
    let basis = word(terms, "cap_basis", "committed")?;
    let (start, end) = (date(row.start_date.as_deref())?, date(row.end_date.as_deref())?);
    let mut subject = rules::Subject {
        currency: row.currency.clone(),
        cap: cap_of(terms, used_on(&used, basis)?)?,
        over_max: over_max(ctx, &row.id).await?,
        ..rules::Subject::default()
    };
    if let (Some(start), Some(end)) = (start, end) {
        let committed = figure(used.committed.as_deref())?;
        subject.min_risk = min_risk(ctx, terms, committed, (start, end), &today).await?;
        if let Some((most, source)) = limit {
            subject.term = Some((years(ctx, start, end).await?, most, source));
        }
    }
    let day: String = sqlx::query_scalar(prices::TODAY).fetch_one(&mut *db).await?;
    let periods: Vec<Period> = sqlx::query_as(prices::PERIODS).bind(&row.id).fetch_all(&mut *db).await?;
    let mut shown = terms.clone();
    shown["cap_overrides"] = overrides;
    out["terms"] = shown;
    out["pack"] = profile;
    out["findings"] = json!(rules::check(ctx, &subject)?);
    out["current_period"] = Period::in_force(&periods, &day).map(Period::plain).transpose()?.unwrap_or_default();
    Ok(out)
}

/// The agreement of the path, once the caller may open its project, held until the change is complete.
async fn locked(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<Contract, Stop> {
    let sql = sqlx::AssertSqlSafe(format!("{CONTRACT}WHERE id = $1 FOR UPDATE"));
    let found = sqlx::query(sql).bind(ctx.id("agreement_id")?).fetch_optional(change.db()).await?;
    let found = found.as_ref().map(contract).transpose()?.filter(|row| row.kind == "framework");
    let Some(found) = found else { return Err(missing("Framework agreement not found")) };
    projects::check(&ctx.pool, &found.project_id, user, Rule::Shared).await?;
    Ok(found)
}

pub async fn get(ctx: Ctx, user: Principal) -> Outcome {
    let row = crate::agreement(&ctx, &user).await?;
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&answer(&ctx, &mut db, &row).await?)
}

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("Python keeps no history of this"), Events::Silent("and publishes no event"))
}

/// Each field as sent. `terms` holds those that go into the terms, in the order of the schema.
pub struct AgreementChange {
    title: Option<String>,
    start_date: Option<String>,
    end_date: Option<String>,
    cap_value: Option<Num>,
    terms: Vec<(&'static str, Value)>,
}

fn iso(value: &Value) -> Option<String> {
    body::day(value)?;
    value.as_str().filter(|day| day.len() == 10).map(str::to_owned)
}

fn money(value: &Value) -> Option<Num> {
    let fits = |number: &Num| !number.is_negative();
    amount(value).filter(fits)?;
    places(18, 2)(value).filter(fits)
}

fn threshold(value: &Value) -> Option<Num> {
    let fits = |number: &Num| number.is_positive() && number.compare(Num::HUNDRED).is_ok_and(|order| order.is_le());
    amount(value).filter(fits)?;
    places(5, 2)(value).filter(fits)
}

impl Input for AgreementChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let title = match fields.get("title", text(1, 500))?.sent() {
            Some(None) => return Err(Stop::Forward("a null for a column that holds a value")),
            other => other.flatten(),
        };
        let mut terms = Vec::new();
        let mut keep = |name: &'static str, sent: Option<Option<Value>>| {
            if let Some(value) = sent {
                terms.push((name, value.unwrap_or_default()));
            }
        };
        let word = |sent: Option<Option<String>>| sent.map(|value| value.map(Value::String));
        let figure = |sent: Option<Option<Num>>| sent.map(|value| value.map(|number| number.to_string().into()));
        keep("client_name", word(fields.get("client_name", text(0, 255))?.sent()));
        let mut dates = [None, None];
        for (held, name) in dates.iter_mut().zip(["start_date", "end_date"]) {
            match fields.get(name, iso)?.sent() {
                Some(Some(day)) => *held = Some(day),
                Some(None) => keep(name, Some(None)),
                None => {}
            }
        }
        let [start_date, end_date] = dates;
        let cap = fields.get("cap_value", money)?.sent();
        keep("cap_value", figure(cap));
        keep("min_value", figure(fields.get("min_value", money)?.sent()));
        keep("estimated_value", figure(fields.get("estimated_value", money)?.sent()));
        keep("cap_basis", word(fields.get("cap_basis", one_of(&["committed", "certified", "invoiced"]))?.sent()));
        keep("threshold_pct", figure(fields.get("threshold_pct", threshold)?.sent()));
        keep("rounding", word(fields.get("rounding", one_of(&["per_rate", "per_total"]))?.sent()));
        keep("override_policy", word(fields.get("override_policy", one_of(&["block", "warn"]))?.sent()));
        keep("client_kind", word(fields.get("client_kind", one_of(&["classic", "sector"]))?.sent()));
        let pack_values = fields.get("pack_values", body::record)?.sent();
        keep("pack_values", pack_values.map(|value| value.map(Value::Object)));
        if !terms.iter().all(|(_, value)| stored::alike(value)) {
            return Err(Stop::Forward("a number Python writes its own way"));
        }
        Ok(Self { title, start_date, end_date, cap_value: cap.flatten(), terms })
    }
}

pub async fn update(ctx: Ctx, user: Principal, new: AgreementChange, mut change: Change) -> Result<Written, Stop> {
    let mut row = locked(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_contracts_contract");
    if let Some(title) = new.title {
        update.set("title", &row.title, title.clone());
        row.title = title;
    }
    if let Some(day) = new.start_date {
        update.set("start_date", &row.start_date, Some(day.clone()));
        row.start_date = Some(day);
    }
    if let Some(day) = new.end_date {
        update.set("end_date", &row.end_date, Some(day.clone()));
        row.end_date = Some(day);
    }
    let before = row.terms.clone();
    let fields = row.terms.as_object_mut().ok_or(Stop::Forward("terms that are no object"))?;
    for (name, value) in new.terms {
        fields.insert(name.into(), value);
    }
    if !oe_core::json::equal(&before, &row.terms) {
        update.put("terms", oe_core::json::dumps(&row.terms), "::text::json");
    }
    if let Some(cap) = new.cap_value
        && !decimal(&row.total_value)?.compare(cap)?.is_eq()
    {
        update.put("total_value", cap.to_string(), "::text::numeric");
    }
    update.run(&row.id, change.db()).await?;
    let reply = Reply::json(&answer(&ctx, change.db(), &row).await?)?;
    Ok(done(change, reply))
}

pub struct Status(String);

impl Input for Status {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("status", one_of(&["active", "closed"]))?.required()?))
    }
}

pub async fn set_status(ctx: Ctx, user: Principal, new: Status, mut change: Change) -> Result<Written, Stop> {
    let mut row = locked(&ctx, &user, &mut change).await?;
    let mut update = Update::new("oe_contracts_contract");
    if new.0 == "active" {
        if row.status != "draft" {
            let detail = "Only a draft agreement can be activated";
            return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
        }
        "active".clone_into(&mut row.status);
        update.put("status", row.status.clone(), "");
        if row.signed_at.as_deref().is_none_or(str::is_empty) {
            let now: String = sqlx::query_scalar(
                "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')",
            )
            .fetch_one(change.db())
            .await?;
            update.put("signed_at", now.clone(), "");
            row.signed_at = Some(now);
        }
        let first: Option<String> = sqlx::query_scalar(
            "SELECT total_value::text FROM oe_contracts_contract WHERE id = $1 \
             AND coalesce(original_contract_value, 0) = 0 AND original_contract_value IS DISTINCT FROM total_value",
        )
        .bind(&row.id)
        .fetch_optional(change.db())
        .await?;
        if let Some(value) = first {
            update.put("original_contract_value", value, "::text::numeric");
        }
    } else {
        update.set("status", &row.status, "completed".to_owned());
        "completed".clone_into(&mut row.status);
    }
    update.run(&row.id, change.db()).await?;
    let reply = Reply::json(&answer(&ctx, change.db(), &row).await?)?;
    Ok(done(change, reply))
}
