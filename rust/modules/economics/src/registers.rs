//! The registers behind the plan: securities, insurance, the tax treatment and how the processes are set up.
//! They are records of the project and stay open whatever the state of the plan is.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Outcome, Principal, Reply, State, Stop, Update, Written,
    body::{flag, one_of, stripped},
    moment, new_id,
    num::Num,
    stored::failed,
};
use serde_json::{Value, json};
use sqlx::{PgConnection, Row};

use crate::{
    at, conflict, day_sent, done, locked, missing, money_sent, next_sort, plan, set_num, set_optional, set_text,
};

const AREAS: [&str; 3] = ["receivables", "payables", "administration"];
const SECURITIES: [&str; 5] = ["performance", "warranty", "advance_payment", "bid", "other"];
const SECURITY_STATES: [&str; 4] = ["requested", "in_place", "released", "expired"];
const INSURANCES: [&str; 4] = ["builders_all_risk", "liability", "professional_indemnity", "other"];
const INSURANCE_STATES: [&str; 3] = ["requested", "in_place", "expired"];
const TREATMENTS: [&str; 5] = ["standard", "reverse_charge", "exempt", "mixed", "other"];
const SECURITY: &str = "economics_security";
const INSURANCE: &str = "economics_insurance";

#[derive(sqlx::FromRow)]
struct Security {
    id: String,
    kind: String,
    description: String,
    amount: String,
    issuer: String,
    beneficiary: String,
    reference: String,
    valid_from: Option<String>,
    valid_until: Option<String>,
    status: String,
    notes: String,
}

#[derive(sqlx::FromRow)]
struct Insurance {
    id: String,
    kind: String,
    insurer: String,
    policy_number: String,
    sum_insured: String,
    deductible: String,
    period_from: Option<String>,
    period_to: Option<String>,
    status: String,
    notes: String,
}

#[derive(sqlx::FromRow)]
struct Tax {
    vat_treatment: String,
    input_tax_deduction: Option<bool>,
    notes: String,
    confirmed_by: Option<String>,
    confirmed_at: Option<String>,
    full_name: Option<String>,
    email: Option<String>,
}

#[derive(sqlx::FromRow)]
struct Process {
    area: String,
    description: String,
    owner: String,
    status: String,
    set_up_on: Option<String>,
    notes: String,
}

/// What the questions of a gate look at in a security or an insurance.
pub struct Cover<'a> {
    pub status: &'a str,
    pub start: Option<&'a str>,
    pub end: Option<&'a str>,
}

impl Cover<'_> {
    pub fn lapsed(&self, today: &str) -> bool {
        self.status == "expired"
            || self.status == "in_place" && self.end.is_some_and(|end| !end.is_empty() && end < today)
    }
}

/// `_backed`: something is in place, nothing has run out, and what is only asked for starts later.
pub fn backed(rows: &[Cover], good: &[&str], today: &str) -> bool {
    let holds = |row: &Cover| good.iter().any(|status| *status == row.status);
    let fine = |row: &Cover| {
        if holds(row) {
            !row.lapsed(today)
        } else {
            row.status == "requested" && row.start.is_some_and(|day| day > today)
        }
    };
    rows.iter().any(holds) && rows.iter().all(fine)
}

/// The first text that is not empty.
fn named<'a>(names: &[&'a str]) -> &'a str {
    names.iter().copied().find(|name| !name.is_empty()).unwrap_or_default()
}

async fn view(ctx: &Ctx, db: &mut PgConnection) -> Result<Value, Stop> {
    plan(ctx, db).await?;
    let project = ctx.project()?;
    let securities: Vec<Security> = sqlx::query_as(
        "SELECT id, kind, description, amount::text AS amount, issuer, beneficiary, reference, valid_from, \
                valid_until, status, notes \
           FROM oe_economics_security WHERE project_id = $1 ORDER BY sort_order, created_at",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let insurances: Vec<Insurance> = sqlx::query_as(
        "SELECT id, kind, insurer, policy_number, sum_insured::text AS sum_insured, deductible::text AS deductible, \
                period_from, period_to, status, notes \
           FROM oe_economics_insurance WHERE project_id = $1 ORDER BY sort_order, created_at",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let tax: Option<Tax> = sqlx::query_as(concat!(
        "SELECT t.vat_treatment, t.input_tax_deduction, t.notes, t.confirmed_by, ",
        moment!("t.confirmed_at"),
        " AS confirmed_at, u.full_name, u.email \
           FROM oe_economics_tax t LEFT JOIN oe_users_user u ON u.id = t.confirmed_by WHERE t.project_id = $1"
    ))
    .bind(project)
    .fetch_optional(&mut *db)
    .await
    .map_err(failed)?;
    let processes: Vec<Process> = sqlx::query_as(
        "SELECT area, description, owner, status, set_up_on, notes \
           FROM oe_economics_process WHERE project_id = $1 ORDER BY area",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let today: String = sqlx::query_scalar("SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD')")
        .fetch_one(&mut *db)
        .await?;

    let mut findings = Vec::new();
    let mut add = |code: &str, about: &str, until: Option<(&str, &Option<String>)>| {
        let mut finding = json!({"code": code, "ref": about, "severity": "warning"});
        if let Some((name, day)) = until {
            // Python writes `str(None)` for a day nobody has given.
            finding[name] = day.as_deref().unwrap_or("None").into();
        }
        findings.push(finding);
    };
    let (mut secured, mut insured) = (Vec::new(), Vec::new());
    let (mut security_rows, mut insurance_rows) = (Vec::new(), Vec::new());
    for row in &securities {
        let cover = Cover { status: &row.status, start: row.valid_from.as_deref(), end: row.valid_until.as_deref() };
        let lapsed = cover.lapsed(&today);
        if lapsed {
            add("security_expired", named(&[&row.description, &row.id]), Some(("valid_until", &row.valid_until)));
        }
        secured.push(cover);
        security_rows.push(json!({
            "id": row.id,
            "kind": row.kind,
            "description": row.description,
            "amount": row.amount,
            "issuer": row.issuer,
            "beneficiary": row.beneficiary,
            "reference": row.reference,
            "valid_from": row.valid_from,
            "valid_until": row.valid_until,
            "status": row.status,
            "lapsed": lapsed,
            "notes": row.notes,
        }));
    }
    for row in &insurances {
        let cover = Cover { status: &row.status, start: row.period_from.as_deref(), end: row.period_to.as_deref() };
        let lapsed = cover.lapsed(&today);
        if lapsed {
            let about = named(&[&row.policy_number, &row.insurer, &row.id]);
            add("insurance_expired", about, Some(("period_to", &row.period_to)));
        }
        insured.push(cover);
        insurance_rows.push(json!({
            "id": row.id,
            "kind": row.kind,
            "insurer": row.insurer,
            "policy_number": row.policy_number,
            "sum_insured": row.sum_insured,
            "deductible": row.deductible,
            "period_from": row.period_from,
            "period_to": row.period_to,
            "status": row.status,
            "lapsed": lapsed,
            "notes": row.notes,
        }));
    }
    let settled = tax.as_ref().is_some_and(|tax| tax.confirmed_at.is_some() && tax.input_tax_deduction.is_some());
    if !settled {
        add("tax_not_confirmed", "project", None);
    }
    let set_up = |area: &str| processes.iter().any(|process| process.area == area && process.status == "set_up");
    for area in AREAS.into_iter().filter(|area| !set_up(area)) {
        add("process_not_set_up", area, None);
    }
    let mut process_rows = Vec::with_capacity(AREAS.len());
    for area in AREAS {
        let row = processes.iter().find(|process| process.area == area);
        process_rows.push(json!({
            "area": area,
            "description": row.map_or("", |row| &row.description),
            "owner": row.map_or("", |row| &row.owner),
            "status": row.map_or("open", |row| &row.status),
            "set_up_on": row.and_then(|row| row.set_up_on.as_deref()),
            "notes": row.map_or("", |row| &row.notes),
        }));
    }
    let tax = tax.map(|tax| {
        json!({
            "vat_treatment": tax.vat_treatment,
            "input_tax_deduction": tax.input_tax_deduction,
            "notes": tax.notes,
            "confirmed": tax.confirmed_at.is_some(),
            "confirmed_by": tax.confirmed_by,
            "confirmed_by_name": named(&[tax.full_name.as_deref().unwrap_or(""), tax.email.as_deref().unwrap_or("")]),
            // `isoformat()` of a moment in UTC.
            "confirmed_at": tax.confirmed_at.as_deref().map(|at| format!("{}+00:00", at.trim_end_matches('Z'))),
        })
    });
    Ok(json!({
        "securities": security_rows,
        "insurances": insurance_rows,
        "tax": tax,
        "process": process_rows,
        "state": {
            "securities": backed(&secured, &["in_place", "released"], &today),
            "insurance": backed(&insured, &["in_place"], &today),
            "tax": settled,
            "receivables_payables": set_up("receivables") && set_up("payables"),
            "administration": set_up("administration"),
        },
        "findings": findings,
    }))
}

async fn get_registers(ctx: Ctx, _: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&view(&ctx, &mut db).await?)
}

/// `_check_period`
fn in_order(ctx: &Ctx, start: Option<&str>, end: Option<&str>) -> Result<(), Stop> {
    match (start, end) {
        (Some(start), Some(end)) if !start.is_empty() && !end.is_empty() && end < start => {
            conflict(ctx, "period_invalid")
        }
        _ => Ok(()),
    }
}

/// A new security, or the fields of one that change. Python passes over a field of a change that is null.
struct SecurityFields {
    kind: Option<String>,
    description: Option<String>,
    amount: Option<Num>,
    issuer: Option<String>,
    beneficiary: Option<String>,
    reference: Option<String>,
    valid_from: Option<String>,
    valid_until: Option<String>,
    status: Option<String>,
    notes: Option<String>,
}

impl Input for SecurityFields {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&[
            "kind",
            "description",
            "amount",
            "issuer",
            "beneficiary",
            "reference",
            "valid_from",
            "valid_until",
            "status",
            "notes",
        ])?;
        Ok(Self {
            kind: body.get("kind", one_of(&SECURITIES))?.optional(),
            description: body.get("description", stripped(0, 255))?.optional(),
            amount: body.get("amount", money_sent)?.optional(),
            issuer: body.get("issuer", stripped(0, 255))?.optional(),
            beneficiary: body.get("beneficiary", stripped(0, 255))?.optional(),
            reference: body.get("reference", stripped(0, 120))?.optional(),
            valid_from: body.get("valid_from", day_sent)?.optional(),
            valid_until: body.get("valid_until", day_sent)?.optional(),
            status: body.get("status", one_of(&SECURITY_STATES))?.optional(),
            notes: body.get("notes", stripped(0, 2000))?.optional(),
        })
    }
}

/// The fields a new record may leave out but not send as null.
fn no_nulls(body: &Fields, names: &[&str]) -> Result<(), Stop> {
    for name in names {
        body.get(name, |_| Some(()))?.or(())?;
    }
    Ok(())
}

struct NewSecurity {
    kind: String,
    rest: SecurityFields,
}

impl Input for NewSecurity {
    fn read(ctx: &Ctx, body: &Fields) -> Result<Self, Stop> {
        no_nulls(body, &["description", "amount", "issuer", "beneficiary", "reference", "status", "notes"])?;
        let kind = body.get("kind", one_of(&SECURITIES))?.required()?;
        Ok(Self { kind, rest: SecurityFields::read(ctx, body)? })
    }
}

async fn add_security(ctx: Ctx, _: Principal, new: NewSecurity, mut change: Change) -> Result<Written, Stop> {
    plan(&ctx, change.db()).await?;
    let NewSecurity { kind, rest } = new;
    in_order(&ctx, rest.valid_from.as_deref(), rest.valid_until.as_deref())?;
    let sort_order = next_sort(
        &ctx,
        &mut change,
        "SELECT COALESCE(MAX(sort_order), 0) FROM oe_economics_security WHERE project_id = $1",
    )
    .await?;
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_economics_security \
         (id, created_at, updated_at, project_id, kind, description, amount, issuer, beneficiary, reference, \
          valid_from, valid_until, status, notes, sort_order) \
         SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6, $7, $8, $9, $10, $11, $12, $13 \
           FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(ctx.project()?)
    .bind(&kind)
    .bind(rest.description.unwrap_or_default())
    .bind(rest.amount.unwrap_or(Num::ZERO).to_string())
    .bind(rest.issuer.unwrap_or_default())
    .bind(rest.beneficiary.unwrap_or_default())
    .bind(rest.reference.unwrap_or_default())
    .bind(rest.valid_from)
    .bind(rest.valid_until)
    .bind(rest.status.unwrap_or_else(|| "requested".to_owned()))
    .bind(rest.notes.unwrap_or_default())
    .bind(sort_order)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&view(&ctx, change.db()).await?)?.created();
    Ok(done(change, reply, SECURITY, &row, "security_added"))
}

async fn patch_security(ctx: Ctx, _: Principal, sent: SecurityFields, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("row_id")?;
    let old = sqlx::query(
        "SELECT kind, description, amount::text AS amount, issuer, beneficiary, reference, valid_from, valid_until, \
                status, notes \
           FROM oe_economics_security WHERE project_id = $1 AND id = $2 FOR UPDATE",
    )
    .bind(ctx.project()?)
    .bind(row)
    .fetch_optional(change.db())
    .await?;
    let Some(old) = old else { return missing(&ctx, "security_not_found") };
    let start: Option<String> = old.try_get("valid_from").map_err(failed)?;
    let end: Option<String> = old.try_get("valid_until").map_err(failed)?;
    in_order(&ctx, sent.valid_from.as_deref().or(start.as_deref()), sent.valid_until.as_deref().or(end.as_deref()))?;
    let mut update = Update::new("oe_economics_security");
    set_text(&mut update, &old, "kind", sent.kind)?;
    set_text(&mut update, &old, "description", sent.description)?;
    set_num(&mut update, &old, "amount", sent.amount)?;
    set_text(&mut update, &old, "issuer", sent.issuer)?;
    set_text(&mut update, &old, "beneficiary", sent.beneficiary)?;
    set_text(&mut update, &old, "reference", sent.reference)?;
    set_optional(&mut update, &old, "valid_from", sent.valid_from)?;
    set_optional(&mut update, &old, "valid_until", sent.valid_until)?;
    set_text(&mut update, &old, "status", sent.status)?;
    set_text(&mut update, &old, "notes", sent.notes)?;
    update.run(row, change.db()).await?;
    let reply = Reply::json(&view(&ctx, change.db()).await?)?;
    Ok(done(change, reply, SECURITY, row, "security_changed"))
}

async fn delete_security(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("row_id")?;
    let gone = sqlx::query("DELETE FROM oe_economics_security WHERE project_id = $1 AND id = $2")
        .bind(ctx.project()?)
        .bind(row)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return missing(&ctx, "security_not_found");
    }
    let reply = Reply::json(&view(&ctx, change.db()).await?)?;
    Ok(done(change, reply, SECURITY, row, "security_deleted"))
}

/// A new insurance, or the fields of one that change.
struct InsuranceFields {
    kind: Option<String>,
    insurer: Option<String>,
    policy_number: Option<String>,
    sum_insured: Option<Num>,
    deductible: Option<Num>,
    period_from: Option<String>,
    period_to: Option<String>,
    status: Option<String>,
    notes: Option<String>,
}

impl Input for InsuranceFields {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&[
            "kind",
            "insurer",
            "policy_number",
            "sum_insured",
            "deductible",
            "period_from",
            "period_to",
            "status",
            "notes",
        ])?;
        Ok(Self {
            kind: body.get("kind", one_of(&INSURANCES))?.optional(),
            insurer: body.get("insurer", stripped(0, 255))?.optional(),
            policy_number: body.get("policy_number", stripped(0, 120))?.optional(),
            sum_insured: body.get("sum_insured", money_sent)?.optional(),
            deductible: body.get("deductible", money_sent)?.optional(),
            period_from: body.get("period_from", day_sent)?.optional(),
            period_to: body.get("period_to", day_sent)?.optional(),
            status: body.get("status", one_of(&INSURANCE_STATES))?.optional(),
            notes: body.get("notes", stripped(0, 2000))?.optional(),
        })
    }
}

struct NewInsurance {
    kind: String,
    rest: InsuranceFields,
}

impl Input for NewInsurance {
    fn read(ctx: &Ctx, body: &Fields) -> Result<Self, Stop> {
        no_nulls(body, &["insurer", "policy_number", "sum_insured", "deductible", "status", "notes"])?;
        let kind = body.get("kind", one_of(&INSURANCES))?.required()?;
        Ok(Self { kind, rest: InsuranceFields::read(ctx, body)? })
    }
}

async fn add_insurance(ctx: Ctx, _: Principal, new: NewInsurance, mut change: Change) -> Result<Written, Stop> {
    plan(&ctx, change.db()).await?;
    let NewInsurance { kind, rest } = new;
    in_order(&ctx, rest.period_from.as_deref(), rest.period_to.as_deref())?;
    let sort_order = next_sort(
        &ctx,
        &mut change,
        "SELECT COALESCE(MAX(sort_order), 0) FROM oe_economics_insurance WHERE project_id = $1",
    )
    .await?;
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_economics_insurance \
         (id, created_at, updated_at, project_id, kind, insurer, policy_number, sum_insured, deductible, \
          period_from, period_to, status, notes, sort_order) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric, $7::text::numeric, $8, $9, $10, $11, $12 \
           FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(ctx.project()?)
    .bind(&kind)
    .bind(rest.insurer.unwrap_or_default())
    .bind(rest.policy_number.unwrap_or_default())
    .bind(rest.sum_insured.unwrap_or(Num::ZERO).to_string())
    .bind(rest.deductible.unwrap_or(Num::ZERO).to_string())
    .bind(rest.period_from)
    .bind(rest.period_to)
    .bind(rest.status.unwrap_or_else(|| "requested".to_owned()))
    .bind(rest.notes.unwrap_or_default())
    .bind(sort_order)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&view(&ctx, change.db()).await?)?.created();
    Ok(done(change, reply, INSURANCE, &row, "insurance_added"))
}

async fn patch_insurance(ctx: Ctx, _: Principal, sent: InsuranceFields, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("row_id")?;
    let old = sqlx::query(
        "SELECT kind, insurer, policy_number, sum_insured::text AS sum_insured, deductible::text AS deductible, \
                period_from, period_to, status, notes \
           FROM oe_economics_insurance WHERE project_id = $1 AND id = $2 FOR UPDATE",
    )
    .bind(ctx.project()?)
    .bind(row)
    .fetch_optional(change.db())
    .await?;
    let Some(old) = old else { return missing(&ctx, "insurance_not_found") };
    let start: Option<String> = old.try_get("period_from").map_err(failed)?;
    let end: Option<String> = old.try_get("period_to").map_err(failed)?;
    in_order(&ctx, sent.period_from.as_deref().or(start.as_deref()), sent.period_to.as_deref().or(end.as_deref()))?;
    let mut update = Update::new("oe_economics_insurance");
    set_text(&mut update, &old, "kind", sent.kind)?;
    set_text(&mut update, &old, "insurer", sent.insurer)?;
    set_text(&mut update, &old, "policy_number", sent.policy_number)?;
    set_num(&mut update, &old, "sum_insured", sent.sum_insured)?;
    set_num(&mut update, &old, "deductible", sent.deductible)?;
    set_optional(&mut update, &old, "period_from", sent.period_from)?;
    set_optional(&mut update, &old, "period_to", sent.period_to)?;
    set_text(&mut update, &old, "status", sent.status)?;
    set_text(&mut update, &old, "notes", sent.notes)?;
    update.run(row, change.db()).await?;
    let reply = Reply::json(&view(&ctx, change.db()).await?)?;
    Ok(done(change, reply, INSURANCE, row, "insurance_changed"))
}

async fn delete_insurance(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let row = ctx.id("row_id")?;
    let gone = sqlx::query("DELETE FROM oe_economics_insurance WHERE project_id = $1 AND id = $2")
        .bind(ctx.project()?)
        .bind(row)
        .execute(change.db())
        .await?;
    if gone.rows_affected() == 0 {
        return missing(&ctx, "insurance_not_found");
    }
    let reply = Reply::json(&view(&ctx, change.db()).await?)?;
    Ok(done(change, reply, INSURANCE, row, "insurance_deleted"))
}

struct Treatment {
    vat_treatment: String,
    input_tax_deduction: Option<bool>,
    notes: String,
    confirm: bool,
}

impl Input for Treatment {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["vat_treatment", "input_tax_deduction", "notes", "confirm"])?;
        Ok(Self {
            vat_treatment: body.get("vat_treatment", one_of(&TREATMENTS))?.or("standard".to_owned())?,
            input_tax_deduction: body.get("input_tax_deduction", flag)?.optional(),
            notes: body.get("notes", stripped(0, 2000))?.or(String::new())?,
            confirm: body.get("confirm", flag)?.or(false)?,
        })
    }
}

async fn put_tax(ctx: Ctx, user: Principal, sent: Treatment, mut change: Change) -> Result<Written, Stop> {
    // The lock keeps two first treatments apart, of which the second fails in Python.
    locked(&ctx, &mut change).await?;
    let now = change.now().await?;
    let confirmed = sent.confirm.then(|| (user.id.clone(), now));
    let old = sqlx::query(concat!(
        "SELECT id, vat_treatment, input_tax_deduction, notes, confirmed_by, ",
        moment!("confirmed_at"),
        " AS confirmed_at FROM oe_economics_tax WHERE project_id = $1 FOR UPDATE"
    ))
    .bind(ctx.project()?)
    .fetch_optional(change.db())
    .await?;
    let row = if let Some(old) = old {
        let row: String = old.try_get("id").map_err(failed)?;
        let held: Option<bool> = old.try_get("input_tax_deduction").map_err(failed)?;
        let confirmed_by: Option<String> = old.try_get("confirmed_by").map_err(failed)?;
        let confirmed_at: Option<String> = old.try_get("confirmed_at").map_err(failed)?;
        let mut update = Update::new("oe_economics_tax");
        set_text(&mut update, &old, "vat_treatment", Some(sent.vat_treatment))?;
        update.set("input_tax_deduction", &held, sent.input_tax_deduction);
        set_text(&mut update, &old, "notes", Some(sent.notes))?;
        let (by, at) = confirmed.unzip();
        update.set("confirmed_by", &confirmed_by, by);
        if at.is_some() || confirmed_at.is_some() {
            update.put("confirmed_at", at, "::text::timestamptz");
        }
        update.run(&row, change.db()).await?;
        row
    } else {
        let row = new_id();
        let (by, at) = confirmed.unzip();
        sqlx::query(
            "INSERT INTO oe_economics_tax \
             (id, created_at, updated_at, project_id, vat_treatment, input_tax_deduction, notes, confirmed_by, \
              confirmed_at) \
             SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::timestamptz FROM clock_timestamp() t",
        )
        .bind(&row)
        .bind(ctx.project()?)
        .bind(&sent.vat_treatment)
        .bind(sent.input_tax_deduction)
        .bind(&sent.notes)
        .bind(by)
        .bind(at)
        .execute(change.db())
        .await?;
        row
    };
    let reply = Reply::json(&view(&ctx, change.db()).await?)?;
    Ok(done(change, reply, "economics_tax", &row, if sent.confirm { "tax_confirmed" } else { "tax_changed" }))
}

struct SetUp {
    description: String,
    owner: String,
    status: String,
    set_up_on: Option<String>,
    notes: String,
}

impl Input for SetUp {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["description", "owner", "status", "set_up_on", "notes"])?;
        Ok(Self {
            description: body.get("description", stripped(0, 2000))?.or(String::new())?,
            owner: body.get("owner", stripped(0, 255))?.or(String::new())?,
            status: body.get("status", one_of(&["open", "set_up"]))?.or("open".to_owned())?,
            set_up_on: body.get("set_up_on", day_sent)?.optional(),
            notes: body.get("notes", stripped(0, 2000))?.or(String::new())?,
        })
    }
}

async fn put_process(ctx: Ctx, _: Principal, sent: SetUp, mut change: Change) -> Result<Written, Stop> {
    let area = ctx.word("area")?;
    if !AREAS.contains(&area) {
        return Err(Stop::Forward("an area the schema does not know"));
    }
    locked(&ctx, &mut change).await?;
    let set_up_on = match sent.set_up_on {
        _ if sent.status != "set_up" => None,
        Some(day) => Some(day),
        None => Some(change.now().await?[..10].to_owned()),
    };
    let old = sqlx::query(
        "SELECT id, description, owner, status, set_up_on, notes \
           FROM oe_economics_process WHERE project_id = $1 AND area = $2 FOR UPDATE",
    )
    .bind(ctx.project()?)
    .bind(area)
    .fetch_optional(change.db())
    .await?;
    let row = if let Some(old) = old {
        let row: String = old.try_get("id").map_err(failed)?;
        let held: Option<String> = old.try_get("set_up_on").map_err(failed)?;
        let mut update = Update::new("oe_economics_process");
        set_text(&mut update, &old, "description", Some(sent.description))?;
        set_text(&mut update, &old, "owner", Some(sent.owner))?;
        set_text(&mut update, &old, "status", Some(sent.status))?;
        update.set("set_up_on", &held, set_up_on);
        set_text(&mut update, &old, "notes", Some(sent.notes))?;
        update.run(&row, change.db()).await?;
        row
    } else {
        let row = new_id();
        sqlx::query(
            "INSERT INTO oe_economics_process \
             (id, created_at, updated_at, project_id, area, description, owner, status, set_up_on, notes) \
             SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8 FROM clock_timestamp() t",
        )
        .bind(&row)
        .bind(ctx.project()?)
        .bind(area)
        .bind(&sent.description)
        .bind(&sent.owner)
        .bind(&sent.status)
        .bind(set_up_on)
        .bind(&sent.notes)
        .execute(change.db())
        .await?;
        row
    };
    let reply = Reply::json(&view(&ctx, change.db()).await?)?;
    Ok(done(change, reply, "economics_process", &row, "process_changed"))
}

pub fn declare(module: Module, read: Access, edit: Access) -> Module {
    let security = at!("registers/securities/{row_id}");
    let insurance = at!("registers/insurances/{row_id}");
    module
        .get("get_registers", at!("registers"), read, State::On, get_registers)
        .write_body("add_security", Method::POST, at!("registers/securities"), edit, State::On, add_security)
        .write_body("patch_security", Method::PATCH, security, edit, State::On, patch_security)
        .write("delete_security", Method::DELETE, security, edit, State::On, delete_security)
        .write_body("add_insurance", Method::POST, at!("registers/insurances"), edit, State::On, add_insurance)
        .write_body("patch_insurance", Method::PATCH, insurance, edit, State::On, patch_insurance)
        .write("delete_insurance", Method::DELETE, insurance, edit, State::On, delete_insurance)
        .write_body("put_tax", Method::PUT, at!("registers/tax"), edit, State::On, put_tax)
        .write_body("put_process", Method::PUT, at!("registers/process/{area}"), edit, State::On, put_process)
}
