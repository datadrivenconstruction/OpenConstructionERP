//! Who carries each risk of the catalogue: the matrix with the findings of rules 3 to 6, an
//! allocation set by hand and the confirmation of the defaults.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Outcome, Principal, Reply, Rule, State, Stop, body, new_id,
    stored::Record, write::Written,
};
use rust_decimal::Decimal;
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{
    READ,
    compare::leading_form,
    items::{catalogue_of, effective_form, list_of, text_of},
    write::{activity, editing, model, quiet, refused, word},
};

const SHARED: &str = "shared";
const BASES: &[&str] = &["contract", "insurance", "shared_pain_gain", "statute", "ground_baseline"];
const SHARED_BASES: &[&str] = &["shared_pain_gain", "ground_baseline"];
const FROZEN: &[&str] = &["approved", "binding"];
const ODD: Stop = Stop::Forward("an allocation of another form");

pub(crate) fn routes(m: Module) -> Module {
    let read = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let edit = Access::Project { permission: Some("delivery_model.edit"), rule: Rule::Shared };
    m.get("allocation_matrix", "/api/v1/delivery-model/projects/{project_id}/allocations", read, State::On, matrix)
        .write_body(
            "put_allocation",
            Method::PUT,
            "/api/v1/delivery-model/projects/{project_id}/allocations/{category_code}",
            edit,
            State::On,
            put,
        )
        .write_body(
            "confirm_allocations",
            Method::POST,
            "/api/v1/delivery-model/projects/{project_id}/allocations/confirm",
            edit,
            State::On,
            confirm,
        )
}

#[derive(FromRow)]
struct Row {
    id: String,
    category_code: String,
    party: Option<String>,
    basis: String,
    shares: String,
    rationale: String,
    not_applicable: bool,
    source: String,
    status: String,
    confirmed_by: Option<String>,
    confirmed_at: Option<String>,
    risk_item_ids: String,
}

#[derive(Clone, Serialize)]
struct Allocation {
    id: String,
    category_code: String,
    party: Option<String>,
    basis: String,
    shares: Map<String, Value>,
    rationale: String,
    not_applicable: bool,
    source: String,
    status: String,
    confirmed_by: Option<String>,
    confirmed_at: Option<String>,
    risk_item_ids: Vec<Value>,
}

#[derive(Serialize)]
struct Finding {
    code: &'static str,
    severity: &'static str,
    #[serde(rename = "ref")]
    on: String,
    params: Value,
}

#[derive(Serialize)]
struct Category {
    category_code: String,
    name_key: Value,
    description_key: Value,
    register_category: Value,
    allocation: Option<Allocation>,
    default: Option<Map<String, Value>>,
    findings: Vec<Finding>,
}

#[derive(Serialize)]
struct Matrix {
    form_code: Option<String>,
    parties: Vec<Map<String, Value>>,
    items: Vec<Category>,
    orphans: Vec<Allocation>,
    total: usize,
    offset: u8,
    limit: usize,
}

fn stored<T: serde::de::DeserializeOwned + Default>(text: &str) -> Result<T, Stop> {
    serde_json::from_str::<Option<T>>(text).map(Option::unwrap_or_default).map_err(|_| ODD)
}

/// The allocations by category, all of them held when `held`.
async fn allocations(ctx: &Ctx, db: &mut PgConnection, held: bool) -> Result<Vec<Allocation>, Stop> {
    const LOCK: &str = " FOR UPDATE";
    let text = concat!(
        "SELECT id, category_code, party, basis, shares::text AS shares, rationale, not_applicable, source, status, \
                confirmed_by, ",
        iso!("confirmed_at"),
        " AS confirmed_at, risk_item_ids::text AS risk_item_ids \
           FROM oe_delivery_model_allocation WHERE project_id = $1 ORDER BY category_code"
    );
    let text = format!("{text}{}", if held { LOCK } else { "" });
    let rows: Vec<Row> = sqlx::query_as(sqlx::AssertSqlSafe(text)).bind(ctx.project()?).fetch_all(db).await?;
    rows.into_iter()
        .map(|row| {
            Ok(Allocation {
                id: row.id,
                category_code: row.category_code,
                party: row.party,
                basis: row.basis,
                shares: stored(&row.shares)?,
                rationale: row.rationale,
                not_applicable: row.not_applicable,
                source: row.source,
                status: row.status,
                confirmed_by: row.confirmed_by,
                confirmed_at: row.confirmed_at,
                risk_item_ids: stored(&row.risk_item_ids)?,
            })
        })
        .collect()
}

fn share(value: &Value) -> Option<Decimal> {
    let text = value.as_str()?;
    let plain = !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit() || b == b'.' || b == b'-');
    plain.then(|| text.parse().ok()).flatten()
}

/// `share_errors`: the code of what is wrong with the shares of a holder.
fn share_error(party: &str, shares: &Map<String, Value>, parties: &[&str]) -> Result<Option<&'static str>, Stop> {
    if party != SHARED {
        return Ok((!shares.is_empty()).then_some("shares_without_shared_party"));
    }
    if shares.len() < 2 {
        return Ok(Some("shared_needs_two_parties"));
    }
    let mut total = Decimal::ZERO;
    for (holder, part) in shares {
        if holder == SHARED || !parties.contains(&holder.as_str()) {
            return Ok(Some("share_party_unknown"));
        }
        let part = share(part).ok_or(ODD)?;
        if part <= Decimal::ZERO {
            return Ok(Some("share_invalid"));
        }
        total += part;
    }
    Ok((total != Decimal::ONE_HUNDRED).then_some("shared_risk_not_100"))
}

/// `default_for`: the typical holder of a category under a form.
fn default_for<'a>(catalogue: &'a Record, form: Option<&str>, category: &str) -> Option<&'a Value> {
    let form = form?;
    list_of(catalogue, "default_allocations").iter().find(|a| {
        text_of(a, "risk_category") == Some(category)
            && a.get("forms").and_then(Value::as_array).is_some_and(|forms| forms.iter().any(|f| f == form))
    })
}

fn same_shares(default: Option<&Value>, given: &Map<String, Value>) -> Result<bool, Stop> {
    let empty = Map::new();
    let default = default.and_then(Value::as_object).unwrap_or(&empty);
    let mut same = default.len() == given.len();
    for (holder, part) in default {
        let part = share(part).ok_or(ODD)?;
        match given.get(holder) {
            Some(other) => same &= share(other).ok_or(ODD)? == part,
            None => same = false,
        }
    }
    Ok(same)
}

/// `hard_inconsistency`: the allocations a form cannot carry.
fn carried_wrongly(form: &Map<String, Value>, category: &Value, side: Option<&str>) -> Option<&'static str> {
    let designs = form.get("design_responsibility").and_then(Value::as_str);
    let operates =
        form.get("scope_extends").and_then(Value::as_array).is_some_and(|all| all.iter().any(|x| x == "operate"));
    match text_of(category, "concerns") {
        Some("design") if designs == Some("contractor") && side == Some("owner") => Some("contractor_designs"),
        Some("design") if designs == Some("owner") && side == Some("contractor") => Some("owner_designs"),
        Some("operation") if operates && !matches!(side, Some("operator" | "contractor")) => {
            Some("operator_carries_availability")
        }
        _ => None,
    }
}

/// `allocation_findings` for one category.
fn findings(
    catalogue: &Record,
    form_code: Option<&str>,
    form: Option<&Map<String, Value>>,
    category: &Value,
    code: &str,
    allocation: Option<&Allocation>,
) -> Result<Vec<Finding>, Stop> {
    let error = |what, params| Finding { code: what, severity: "error", on: code.to_owned(), params };
    let held = allocation.filter(|a| a.party.as_deref().is_some_and(|p| !p.is_empty()) || a.not_applicable);
    let Some(allocation) = held else { return Ok(vec![error("risk_unallocated", json!({}))]) };
    let explained = !allocation.rationale.trim().is_empty();
    if allocation.not_applicable {
        let missing = (!explained).then(|| error("not_applicable_needs_rationale", json!({})));
        return Ok(missing.into_iter().collect());
    }
    let party = allocation.party.as_deref().unwrap_or_default();
    let parties: Vec<&str> = list_of(catalogue, "parties").iter().filter_map(|p| text_of(p, "code")).collect();
    if !parties.contains(&party) {
        return Ok(vec![error("party_unknown", json!({"party": party}))]);
    }
    let mut out = Vec::new();
    if let Some(what) = share_error(party, &allocation.shares, &parties)? {
        out.push(error(what, json!({})));
    }
    if party == SHARED && !SHARED_BASES.contains(&allocation.basis.as_str()) {
        out.push(error("shared_needs_basis", json!({})));
    }
    let default = default_for(catalogue, form_code, code);
    let default_party = default.and_then(|d| text_of(d, "party"));
    let mut deviates = false;
    if let Some(default) = default {
        deviates = default_party != Some(party)
            || text_of(default, "basis") != Some(&allocation.basis)
            || party == SHARED && !same_shares(default.get("shares"), &allocation.shares)?;
    }
    if deviates && !explained {
        out.push(error("deviation_needs_rationale", json!({"default": default_party})));
    }
    let side = list_of(catalogue, "parties").iter().find(|p| text_of(p, "code") == Some(party));
    let side = side.and_then(|p| text_of(p, "side"));
    if let Some(reason) = form.and_then(|form| carried_wrongly(form, category, side)) {
        out.push(error("allocation_inconsistent_with_form", json!({"reason": reason})));
    } else if deviates {
        out.push(Finding {
            code: "allocation_deviates_from_default",
            severity: "warning",
            on: code.to_owned(),
            params: json!({"default": default_party}),
        });
    }
    Ok(out)
}

/// `_form_in_use`: the chosen form, or before a proposal the one that leads the comparison.
pub(crate) async fn form_in_use(ctx: &Ctx, db: &mut PgConnection) -> Result<Option<String>, Stop> {
    let chosen: Option<String> =
        sqlx::query_scalar("SELECT selected_form_code FROM oe_delivery_model_model WHERE project_id = $1")
            .bind(ctx.project()?)
            .fetch_optional(&mut *db)
            .await?
            .ok_or_else(refused)?;
    match chosen.filter(|code| !code.is_empty()) {
        Some(code) => Ok(Some(code)),
        None => leading_form(ctx, db).await,
    }
}

/// `rules.allocation_findings` over every category of the catalogue.
pub(crate) async fn risk_findings(
    ctx: &Ctx,
    db: &mut PgConnection,
    catalogue: &Record,
    form_code: Option<&str>,
    form: Option<&Map<String, Value>>,
) -> Result<Vec<Value>, Stop> {
    let rows = allocations(ctx, db, false).await?;
    let mut out = Vec::new();
    for category in list_of(catalogue, "risk_categories") {
        let code = text_of(category, "code").ok_or(ODD)?;
        let allocation = rows.iter().find(|row| row.category_code == code);
        for finding in findings(catalogue, form_code, form, category, code, allocation)? {
            out.push(serde_json::to_value(finding).map_err(|_| ODD)?);
        }
    }
    Ok(out)
}

fn keys(value: &Value, names: &[&str]) -> Map<String, Value> {
    names.iter().map(|name| ((*name).to_owned(), value.get(*name).cloned().unwrap_or(Value::Null))).collect()
}

/// `allocation_matrix`. `sent` are shares a write has just taken, which keep the order they were sent in.
async fn matrix_of(
    ctx: &Ctx,
    db: &mut PgConnection,
    sent: Option<(&str, &Map<String, Value>)>,
) -> Result<Matrix, Stop> {
    let catalogue = catalogue_of(ctx).await?;
    let form_code = form_in_use(ctx, db).await?;
    let form = match &form_code {
        Some(code) => effective_form(ctx, db, &catalogue, code).await?,
        None => None,
    };
    let mut rows = allocations(ctx, db, false).await?;
    if let Some((category, shares)) = sent
        && let Some(row) = rows.iter_mut().find(|row| row.category_code == category)
    {
        row.shares = shares.clone();
    }
    let categories = list_of(&catalogue, "risk_categories");
    let mut items = Vec::with_capacity(categories.len());
    for category in categories {
        let code = text_of(category, "code").ok_or(ODD)?;
        let allocation = rows.iter().find(|row| row.category_code == code);
        let default = default_for(&catalogue, form_code.as_deref(), code);
        let field = |name: &str| category.get(name).cloned().unwrap_or(Value::Null);
        items.push(Category {
            category_code: code.to_owned(),
            name_key: field("name_key"),
            description_key: field("description_key"),
            register_category: field("register_category"),
            allocation: allocation.cloned(),
            default: default
                .map(|d| keys(d, &["party", "basis", "shares", "rationale_key", "source_url", "review_status"])),
            findings: findings(&catalogue, form_code.as_deref(), form.as_ref(), category, code, allocation)?,
        });
    }
    rows.retain(|row| !categories.iter().any(|c| text_of(c, "code") == Some(&row.category_code)));
    let parties =
        list_of(&catalogue, "parties").iter().map(|p| keys(p, &["code", "name_key", "contract_party_role"])).collect();
    let total = items.len();
    Ok(Matrix { form_code, parties, items, orphans: rows, total, offset: 0, limit: total })
}

async fn matrix(ctx: Ctx, _: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&matrix_of(&ctx, &mut db, None).await?)
}

struct Put {
    party: Option<String>,
    basis: String,
    shares: Map<String, Value>,
    rationale: String,
    not_applicable: bool,
}

impl Input for Put {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["party", "basis", "shares", "rationale", "not_applicable"])?;
        let sent = fields.get("shares", |value| value.as_object().cloned())?.or(Map::new())?;
        let mut shares = Map::new();
        for (holder, part) in sent {
            let part = body::stripped(0, usize::MAX)(&part).ok_or_else(refused)?;
            shares.insert(holder, Value::from(part));
        }
        Ok(Self {
            party: fields.get("party", body::stripped(0, 40))?.optional(),
            basis: fields.get("basis", word(BASES))?.or("contract".to_owned())?,
            shares,
            rationale: fields.get("rationale", body::stripped(0, 5000))?.or(String::new())?,
            not_applicable: fields.get("not_applicable", body::flag)?.or(false)?,
        })
    }
}

/// The plan is there, held and not yet approved.
async fn unfrozen(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(), Stop> {
    editing(ctx, user)?;
    let status = model(ctx, change).await?;
    if FROZEN.contains(&status.as_str()) { Err(refused()) } else { Ok(()) }
}

async fn put(ctx: Ctx, user: Principal, new: Put, mut change: Change) -> Result<Written, Stop> {
    unfrozen(&ctx, &user, &mut change).await?;
    let category = ctx.word("category_code")?.to_owned();
    let catalogue = catalogue_of(&ctx).await?;
    if !list_of(&catalogue, "risk_categories").iter().any(|c| text_of(c, "code") == Some(&category)) {
        return Err(refused());
    }
    let parties: Vec<&str> = list_of(&catalogue, "parties").iter().filter_map(|p| text_of(p, "code")).collect();
    if new.party.as_deref().is_some_and(|party| !parties.contains(&party)) {
        return Err(refused());
    }
    let party = new.party.as_deref().unwrap_or_default();
    if (party == SHARED || !new.shares.is_empty()) && share_error(party, &new.shares, &parties)?.is_some() {
        return Err(refused());
    }
    if new.not_applicable && new.rationale.trim().is_empty() {
        return Err(refused());
    }
    let form = form_in_use(&ctx, change.db()).await?;
    let default = default_for(&catalogue, form.as_deref(), &category);
    let held = if new.not_applicable { None } else { new.party.clone() };
    let shares = if new.party.as_deref() == Some(SHARED) { new.shares } else { Map::new() };
    let typical = default
        .is_some_and(|d| text_of(d, "party") == held.as_deref() && text_of(d, "basis") == Some(new.basis.as_str()));
    let source = if typical { "catalogue_default" } else { "edited" };
    let text = serde_json::to_string(&shares).map_err(|_| ODD)?;
    let now = change.now().await?;
    let mut old = allocations(&ctx, change.db(), true).await?.into_iter().find(|row| row.category_code == category);
    // Python's session writes the new row blank at its next read, then changes it.
    let flushed = form
        .as_deref()
        .is_none_or(|code| list_of(&catalogue, "forms").iter().any(|f| text_of(f, "code") == Some(code)));
    if old.is_none() && flushed {
        sqlx::query(
            "INSERT INTO oe_delivery_model_allocation (id, created_at, updated_at, project_id, category_code, \
             party, basis, shares, rationale, not_applicable, source, status, risk_item_ids) \
             VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, NULL, 'contract', '{}', '', false, \
             'catalogue_default', 'unconfirmed', '[]')",
        )
        .bind(new_id())
        .bind(&now)
        .bind(ctx.project()?)
        .bind(&category)
        .execute(change.db())
        .await?;
        old = allocations(&ctx, change.db(), true).await?.into_iter().find(|row| row.category_code == category);
    }
    let id = match old {
        Some(old) => {
            let status = if old.status == "link_missing" { "link_missing" } else { "unconfirmed" };
            let same = old.party == held
                && old.basis == new.basis
                && old.shares == shares
                && old.rationale == new.rationale
                && old.not_applicable == new.not_applicable
                && old.source == source
                && old.status == status
                && old.confirmed_by.is_none()
                && old.confirmed_at.is_none();
            if !same {
                sqlx::query(
                    "UPDATE oe_delivery_model_allocation SET party = $2, basis = $3, shares = $4::text::json, \
                     rationale = $5, not_applicable = $6, source = $7, status = $8, confirmed_by = NULL, \
                     confirmed_at = NULL, updated_at = $9::text::timestamptz WHERE id = $1",
                )
                .bind(&old.id)
                .bind(held)
                .bind(new.basis)
                .bind(text)
                .bind(new.rationale)
                .bind(new.not_applicable)
                .bind(source)
                .bind(status)
                // A later moment than the blank row, as the second flush of Python.
                .bind(change.now().await?)
                .execute(change.db())
                .await?;
            }
            old.id
        }
        None => {
            let id = new_id();
            sqlx::query(
                "INSERT INTO oe_delivery_model_allocation (id, created_at, updated_at, project_id, category_code, \
                 party, basis, shares, rationale, not_applicable, source, status, risk_item_ids) \
                 VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7::text::json, $8, $9, \
                 $10, 'unconfirmed', '[]')",
            )
            .bind(&id)
            .bind(now)
            .bind(ctx.project()?)
            .bind(&category)
            .bind(held)
            .bind(new.basis)
            .bind(text)
            .bind(new.rationale)
            .bind(new.not_applicable)
            .bind(source)
            .execute(change.db())
            .await?;
            id
        }
    };
    let reply = Reply::json(&matrix_of(&ctx, change.db(), Some((&category, &shares))).await?)?;
    let history = activity("delivery_allocation", &id, "allocation_set", json!({"category": category}));
    Ok(change.done(reply, history, quiet()))
}

struct Confirmed(Option<Vec<String>>);

impl Input for Confirmed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["categories"])?;
        let texts = body::list(0, usize::MAX, body::stripped(0, usize::MAX));
        Ok(Self(fields.get("categories", texts)?.optional()))
    }
}

async fn confirm(ctx: Ctx, user: Principal, Confirmed(wanted): Confirmed, mut change: Change) -> Result<Written, Stop> {
    unfrozen(&ctx, &user, &mut change).await?;
    let project = ctx.project()?;
    let catalogue = catalogue_of(&ctx).await?;
    let form = form_in_use(&ctx, change.db()).await?;
    let all: Vec<&str> = list_of(&catalogue, "risk_categories").iter().filter_map(|c| text_of(c, "code")).collect();
    let wanted: Vec<&str> = match &wanted {
        Some(codes) if !codes.is_empty() => codes.iter().map(String::as_str).collect(),
        _ => all.clone(),
    };
    if wanted.iter().enumerate().any(|(i, code)| !all.contains(code) || wanted[..i].contains(code)) {
        return Err(refused());
    }
    let rows = allocations(&ctx, change.db(), true).await?;
    let now = change.now().await?;
    let mut count = 0;
    for code in wanted {
        if let Some(row) = rows.iter().find(|row| row.category_code == code) {
            if row.party.as_deref().is_none_or(str::is_empty) && !row.not_applicable {
                continue;
            }
            sqlx::query(
                "UPDATE oe_delivery_model_allocation SET status = 'confirmed', confirmed_by = $2, \
                 confirmed_at = $3::text::timestamptz, updated_at = $3::text::timestamptz WHERE id = $1",
            )
            .bind(&row.id)
            .bind(&user.id)
            .bind(&now)
            .execute(change.db())
            .await?;
        } else {
            let Some(default) = default_for(&catalogue, form.as_deref(), code) else { continue };
            let shares = default.get("shares").filter(|s| s.is_object()).cloned().unwrap_or_else(|| json!({}));
            sqlx::query(
                "INSERT INTO oe_delivery_model_allocation (id, created_at, updated_at, project_id, category_code, \
                 party, basis, shares, rationale, not_applicable, source, status, confirmed_by, confirmed_at, \
                 risk_item_ids) \
                 VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7::text::json, '', false, \
                 'catalogue_default', 'confirmed', $8, $2::text::timestamptz, '[]')",
            )
            .bind(new_id())
            .bind(&now)
            .bind(project)
            .bind(code)
            .bind(text_of(default, "party").ok_or(ODD)?)
            .bind(text_of(default, "basis").ok_or(ODD)?)
            .bind(shares.to_string())
            .bind(&user.id)
            .execute(change.db())
            .await?;
        }
        count += 1;
    }
    let model_id: String = sqlx::query_scalar("SELECT id FROM oe_delivery_model_model WHERE project_id = $1")
        .bind(project)
        .fetch_one(change.db())
        .await?;
    let reply = Reply::json(&matrix_of(&ctx, change.db(), None).await?)?;
    let history = activity("delivery_model", &model_id, "allocations_confirmed", json!({"count": count}));
    Ok(change.done(reply, history, quiet()))
}
