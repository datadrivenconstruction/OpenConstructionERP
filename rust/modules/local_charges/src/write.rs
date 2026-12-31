//! Entering a charge and the two decisions on a version. A body Python would refuse is left to it.

use std::collections::HashMap;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, History, Principal, Refusal, Reply, Stop, Written,
    body::{self, Fields, Input},
    new_id,
    num::Num,
    stored::{Record, failed},
};
use serde_json::{Value, json};
use sqlx::PgConnection;

use crate::{
    math::{RULES, Row, Rule, findings, normalise, open_versions},
    register::{answer, rules_of},
};

const ODD: Stop = Stop::Forward("a charge Python refuses");
const BASES: [&str; 4] = ["construction_cost", "contract_value", "gross_receipts", "taxable_sales"];
const METHODS: [&str; 4] = ["flat", "whole_base", "marginal", "fixed"];

/// A `Money` or a `Rate`: not negative, no more places and no larger than the column takes.
fn figure(digits: u32, places: u32, most: Option<Num>) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        let number = body::amount(value).filter(|n| !n.is_negative() && n.places() <= places)?;
        let limit = Num::new(10u128.pow(digits - places), 0);
        let fits = number.compare(limit).is_ok_and(std::cmp::Ordering::is_lt);
        let within = most.is_none_or(|most| number.compare(most).is_ok_and(std::cmp::Ordering::is_le));
        (fits && within).then_some(number)
    }
}

fn money(value: &Value) -> Option<Num> {
    figure(18, 4, None)(value)
}

fn rate(value: &Value) -> Option<Num> {
    figure(12, 6, Some(Num::HUNDRED))(value)
}

/// `plain`: every decimal, no trailing zeros.
fn plain(number: Num) -> String {
    let text = oe_core::num::Plain(number).to_string();
    if text.contains('.') { text.trim_end_matches('0').trim_end_matches('.').to_owned() } else { text }
}

fn over(low: Option<Num>, high: Option<Num>) -> Result<bool, Stop> {
    Ok(match (low, high) {
        (Some(low), Some(high)) => low.compare(high)?.is_gt(),
        _ => false,
    })
}

pub(crate) struct NewCharge {
    /// The columns as `json_populate_record` takes them.
    columns: Record,
    /// What the answer shows as sent rather than as the database writes it.
    sent: Record,
}

impl Input for NewCharge {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let letters = |length: usize| {
            move |value: &Value| {
                let code = body::stripped(length, length)(value)?;
                code.bytes().all(|b| b.is_ascii_alphabetic()).then(|| code.to_ascii_uppercase())
            }
        };
        let text = |name: &str, most: usize| -> Result<String, Stop> {
            fields.get(name, body::stripped(0, most))?.or(String::new())
        };
        let country = fields.get("country", letters(2))?.required()?;
        let currency = fields.get("currency", letters(3))?.required()?;
        let base = fields.get("base", body::one_of(&BASES))?.required()?;
        let method = fields.get("method", body::one_of(&METHODS))?.optional();
        let rate_pct = fields.get("rate_pct", rate)?.optional();
        let fixed = fields.get("fixed_amount", money)?.optional();
        let exempt = fields.get("exempt_amount", money)?.optional();
        let minimum = fields.get("minimum", money)?.optional();
        let maximum = fields.get("maximum", money)?.optional();
        let bracket = |value: &Value| {
            let item = value.as_object()?;
            let part = |name: &str, read: fn(&Value) -> Option<Num>| match item.get(name) {
                None | Some(Value::Null) => Some(Value::Null),
                Some(value) => read(value).map(|n| json!(plain(n))),
            };
            Some(json!({"up_to": part("up_to", money)?, "rate_pct": part("rate_pct", rate)?}))
        };
        let brackets = fields.get("brackets", body::list(0, 50, bracket))?.or(Vec::new())?;
        let exemption = body::stripped(1, 200);
        let exemptions = fields.get("exemptions", body::list(0, 50, exemption))?.or(Vec::new())?;
        let from = fields.get("valid_from", body::day)?.required()?.to_string();
        let until = fields.get("valid_until", body::day)?.optional().map(|day| day.to_string());
        let url = text("source_url", 1000)?;
        let linked = url.to_ascii_lowercase();
        if !url.is_empty() && !linked.starts_with("https://") && !linked.starts_with("http://") {
            return Err(ODD);
        }
        if until.as_ref().is_some_and(|until| *until < from) || over(minimum, maximum)? {
            return Err(ODD);
        }
        if let Some(method) = method.as_deref() {
            let flat_or_fixed = matches!(method, "flat" | "fixed");
            if (method != "flat" && rate_pct.is_some())
                || (method != "fixed" && fixed.is_some())
                || (flat_or_fixed && !brackets.is_empty())
                || (method == "fixed" && [exempt, minimum, maximum].iter().any(Option::is_some))
            {
                return Err(ODD);
            }
        }
        let name = fields.get("charge_name", body::stripped(1, 200))?.required()?;
        let code = text("charge_code", 80)?;
        let code: String = normalise(if code.is_empty() { &name } else { &code }, "_")?.chars().take(80).collect();
        if code.is_empty() {
            return Err(ODD);
        }
        let figures = [
            ("rate_pct", rate_pct),
            ("fixed_amount", fixed),
            ("exempt_amount", exempt),
            ("minimum", minimum),
            ("maximum", maximum),
        ];
        let sent: Record =
            figures.iter().map(|(name, n)| ((*name).to_owned(), json!(n.map(|n| n.to_string())))).collect();
        let Value::Object(mut columns) = json!({
            "country": country, "region": text("region", 120)?, "municipality": text("municipality", 160)?,
            "charge_code": code, "charge_name": name, "base": base, "currency": currency, "method": method,
            "brackets": brackets, "exemptions": exemptions, "valid_from": from, "valid_until": until,
            "source_title": text("source_title", 500)?, "source_article": text("source_article", 200)?,
            "source_url": url, "notes": text("notes", 5000)?,
        }) else {
            return Err(ODD);
        };
        columns.extend(sent.clone());
        Ok(Self { columns, sent })
    }
}

async fn stored(db: &mut PgConnection, id: &str) -> Result<Option<Rule>, Stop> {
    let sql = format!("{RULES} WHERE id = $1");
    let row: Option<Row> =
        sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(id).fetch_optional(db).await.map_err(failed)?;
    row.map(Rule::try_from).transpose()
}

/// What `RuleResponse.model_validate` gives of a row.
fn shown(rule: &Rule) -> Result<Record, Stop> {
    answer(rule, "unreviewed", &[], &HashMap::new())
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    Ok(change.done(reply, History::Silent("Python writes none"), Events::Silent("Python publishes none")))
}

pub(crate) async fn create(_: Ctx, user: Principal, new: NewCharge, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    let mut columns = new.columns;
    columns.insert("id".to_owned(), json!(id));
    columns.insert("chain_id".to_owned(), json!(id));
    columns.insert("entered_by".to_owned(), json!(user.id));
    sqlx::query(
        "INSERT INTO oe_local_charges_rule (id, chain_id, version, country, region, municipality, charge_code, \
                charge_name, base, currency, method, rate_pct, fixed_amount, brackets, exempt_amount, minimum, \
                maximum, exemptions, valid_from, valid_until, source_title, source_article, source_url, notes, \
                entered_by, created_at, updated_at) \
         SELECT id, chain_id, 1, country, region, municipality, charge_code, charge_name, base, currency, method, \
                rate_pct, fixed_amount, brackets, exempt_amount, minimum, maximum, exemptions, valid_from, \
                valid_until, source_title, source_article, source_url, notes, entered_by, now(), now() \
           FROM json_populate_record(NULL::oe_local_charges_rule, $1::text::json)",
    )
    .bind(Value::Object(columns).to_string())
    .execute(change.db())
    .await?;
    let rule = stored(change.db(), &id).await?.ok_or(ODD)?;
    let mut body = shown(&rule)?;
    body.extend(new.sent);
    done(change, Reply::json(&body)?.created())
}

fn refused(ctx: &Ctx, key: &str) -> Result<Stop, Stop> {
    let said = ctx.texts("locales")?.say(key, &[])?;
    Ok(Refusal::new(StatusCode::CONFLICT, said).into())
}

/// The version of the path, locked until the change is done.
async fn held(ctx: &Ctx, db: &mut PgConnection) -> Result<Rule, Stop> {
    let id = ctx.id("rule_id")?;
    sqlx::query("SELECT 1 FROM oe_local_charges_rule WHERE id = $1 FOR UPDATE").bind(id).execute(&mut *db).await?;
    stored(db, id).await?.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Local charge not found").into())
}

pub(crate) async fn review(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let rule = held(&ctx, change.db()).await?;
    if rule.reviewed || rule.withdrawn {
        return Err(refused(&ctx, "local_charges.errors.closed")?);
    }
    if rule.entered_by.as_deref() == Some(user.id.as_str()) {
        return Err(refused(&ctx, "local_charges.errors.self_review")?);
    }
    let sql = format!("{RULES} WHERE country = $1 ORDER BY chain_id, version");
    let rows: Vec<Row> =
        sqlx::query_as(sqlx::AssertSqlSafe(sql)).bind(&rule.country).fetch_all(change.db()).await.map_err(failed)?;
    // The table as it would stand after this review: a waiting version only then takes over.
    let mut after = rules_of(rows)?;
    for other in after.iter_mut().filter(|other| other.id == rule.id) {
        other.reviewed = true;
        other.reviewed_by = Some(user.id.clone());
    }
    let chain: Vec<&Rule> = after.iter().filter(|other| other.chain == rule.chain).collect();
    if !open_versions(&chain).iter().any(|open| open.id == rule.id) {
        return Err(refused(&ctx, "local_charges.errors.closed")?);
    }
    let today: String =
        sqlx::query_scalar("SELECT (now() AT TIME ZONE 'utc')::date::text").fetch_one(change.db()).await?;
    let errors = [
        "local_charges.source_required",
        "local_charges.method_required",
        "local_charges.brackets_gap",
        "local_charges.overlap",
    ];
    if findings(&after, &today)?.iter().any(|(found, element)| errors.contains(found) && *element == rule.id) {
        return Err(refused(&ctx, "local_charges.errors.not_ready")?);
    }
    sqlx::query(
        "UPDATE oe_local_charges_rule SET reviewed_by = $2, reviewed_at = now(), updated_at = now() WHERE id = $1",
    )
    .bind(&rule.id)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let body = shown(&stored(change.db(), &rule.id).await?.ok_or(ODD)?)?;
    done(change, Reply::json(&body)?)
}

pub(crate) struct Withdrawal {
    reason: String,
}

impl Input for Withdrawal {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { reason: fields.get("reason", body::stripped(3, 2000))?.required()? })
    }
}

pub(crate) async fn withdraw(ctx: Ctx, user: Principal, new: Withdrawal, mut change: Change) -> Result<Written, Stop> {
    let rule = held(&ctx, change.db()).await?;
    if rule.withdrawn {
        return Err(refused(&ctx, "local_charges.errors.closed")?);
    }
    sqlx::query(
        "UPDATE oe_local_charges_rule SET withdrawn_by = $2, withdrawn_at = now(), withdrawn_reason = $3, \
                updated_at = now() WHERE id = $1",
    )
    .bind(&rule.id)
    .bind(&user.id)
    .bind(&new.reason)
    .execute(change.db())
    .await?;
    let body = shown(&stored(change.db(), &rule.id).await?.ok_or(ODD)?)?;
    done(change, Reply::json(&body)?)
}
