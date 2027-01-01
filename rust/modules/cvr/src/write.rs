//! Creating reports, lines and cashflow points, changing a point and removing records. Python keeps
//! no history of these; only a new report is announced.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Fields, History, Input, Principal, Refusal, Reply, Stop, Written,
    body::{amount, id, one_of, record, stripped, whole},
    json, new_id,
    num::Num,
    stored::{Record, failed},
};
use rust_decimal::Decimal;
use serde_json::{Value, json};

use crate::{LineRow, MISSING, ReportRow, cash::PointRow, checked, q2};

fn done(change: Change, reply: Reply, events: Events) -> Written {
    change.done(reply, History::Silent("cost-value reconciliation keeps no history"), events)
}

fn quiet(change: Change, reply: Reply) -> Written {
    done(change, reply, Events::Silent("and publishes no event for this change"))
}

fn refused(status: StatusCode, detail: impl Into<String>) -> Stop {
    Refusal::new(status, detail.into()).into()
}

// The fields.

/// `YYYY-MM` in ASCII digits.
fn period(value: &Value) -> Option<String> {
    let text = value.as_str()?.trim();
    let (year, month) = text.split_once('-')?;
    let digits = |part: &str| part.bytes().all(|b| b.is_ascii_digit());
    let shape = year.len() == 4 && month.len() == 2 && digits(year) && digits(month);
    (shape && ("01"..="12").contains(&month)).then(|| text.to_owned())
}

/// A sum of at least zero, rounded to cents as the service does it.
fn money(value: &Value) -> Option<String> {
    let number = amount(value).filter(|number| !number.is_negative())?;
    number.compare(Num::new(10u128.pow(14), 0)).ok().filter(|order| order.is_lt())?;
    Decimal::from_str_exact(&number.to_string()).ok().map(q2)
}

/// A currency code in the capitals the service stores.
fn currency(value: &Value) -> Option<String> {
    let code = stripped(0, 3)(value)?;
    code.is_ascii().then(|| code.to_ascii_uppercase())
}

/// `dict[str, Any]` of a schema with `str_strip_whitespace`, which strips the keys too.
fn stripped_record(value: &Value) -> Option<Record> {
    record(value).filter(|fields| fields.keys().all(|key| key.trim() == key))
}

/// A change of a column that cannot be empty. Python lets a `null` through to the database.
fn filled<T>(field: oe_core::Field<T>) -> Result<Option<T>, Stop> {
    match field.sent() {
        Some(None) => Err(Stop::Forward("a null the column does not take")),
        sent => Ok(sent.flatten()),
    }
}

fn dumped(fields: &Record) -> String {
    json::dumps(&Value::Object(fields.clone()))
}

// Reports.

pub struct NewReport {
    project: String,
    period: String,
    title: Option<String>,
    status: String,
    currency: String,
    notes: Option<String>,
    metadata: Record,
}

impl Input for NewReport {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            period: fields.get("period", period)?.required()?,
            title: fields.get("title", stripped(0, 255))?.optional(),
            status: fields.get("status", one_of(&["draft", "final"]))?.or("draft".into())?,
            currency: fields.get("currency", currency)?.or(String::new())?,
            notes: fields.get("notes", stripped(0, 5000))?.optional(),
            metadata: fields.get("metadata", stripped_record)?.or(Record::new())?,
        })
    }
}

pub async fn create_report(_: Ctx, user: Principal, new: NewReport, mut change: Change) -> Result<Written, Stop> {
    let taken: Option<i32> = sqlx::query_scalar("SELECT 1 FROM oe_cvr_report WHERE project_id = $1 AND period = $2")
        .bind(&new.project)
        .bind(&new.period)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    if taken.is_some() {
        let detail = format!("A CVR report for period '{}' already exists in this project", new.period);
        return Err(refused(StatusCode::CONFLICT, detail));
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_cvr_report (id, created_at, updated_at, project_id, period, title, status, currency, notes, \
         created_by, metadata) VALUES ($1, now(), now(), $2, $3, $4, $5, $6, $7, $8, $9::text::json)",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.period)
    .bind(&new.title)
    .bind(&new.status)
    .bind(&new.currency)
    .bind(&new.notes)
    .bind(&user.id)
    .bind(dumped(&new.metadata))
    .execute(change.db())
    .await?;
    let row: ReportRow =
        sqlx::query_as(report_sql!("WHERE id = $1")).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row.out()?)?.ordered_as(&new.metadata)?.created();
    let event = Event {
        name: "cvr.report.created",
        source_module: "cvr",
        object: format!("cvr_report:{id}"),
        data: json!({"project_id": new.project, "report_id": id, "period": new.period, "user_id": user.id}),
    };
    Ok(done(change, reply, Events::Send(vec![event])))
}

/// The project and the state of a record, which stays locked, if the user may open the project.
async fn held(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    param: &'static str,
    sql: &'static str,
) -> Result<(String, String), Stop> {
    let id = ctx.id(param)?.to_owned();
    let row: Option<(String, String)> =
        sqlx::query_as(sql).bind(&id).fetch_optional(change.db()).await.map_err(failed)?;
    let (project, state) = row.ok_or(MISSING)?;
    checked(ctx, user, &project).await?;
    Ok((id, state))
}

async fn remove(mut change: Change, sql: &'static str, id: &str) -> Result<Written, Stop> {
    sqlx::query(sql).bind(id).execute(change.db()).await?;
    Ok(quiet(change, Reply::nothing()))
}

pub async fn delete_report(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let sql = "SELECT project_id, status FROM oe_cvr_report WHERE id = $1 FOR UPDATE";
    let (id, status) = held(&ctx, &user, &mut change, "report_id", sql).await?;
    if status == "final" {
        let detail = "Cannot delete a finalized CVR report. Set it back to draft first.";
        return Err(refused(StatusCode::BAD_REQUEST, detail));
    }
    remove(change, "DELETE FROM oe_cvr_report WHERE id = $1", &id).await
}

// Lines.

const FINAL_LINES: &str = "Cannot modify lines of a finalized CVR report. Set it back to draft first.";

pub struct NewLine {
    cost_code: String,
    description: String,
    /// Cost, value, accruals, forecast cost, forecast value, budget, committed.
    figures: [String; 7],
    sort_order: i64,
    currency: String,
    metadata: Record,
}

impl Input for NewLine {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let figure = |name: &str| -> Result<String, Stop> { fields.get(name, money)?.or("0.00".into()) };
        // The service drops the WBS element of a new line, yet a bad one is still refused.
        fields.get("wbs_id", id)?.optional();
        Ok(Self {
            cost_code: fields.get("cost_code", stripped(0, 100))?.or(String::new())?,
            description: fields.get("description", stripped(0, 500))?.or(String::new())?,
            figures: [
                figure("cost_to_date")?,
                figure("value_to_date")?,
                figure("accruals")?,
                figure("forecast_cost")?,
                figure("forecast_value")?,
                figure("budget_cost")?,
                figure("committed_cost")?,
            ],
            sort_order: fields.get("sort_order", whole(0, i64::from(i32::MAX)))?.or(0)?,
            currency: fields.get("currency", stripped(0, 3))?.optional().unwrap_or_default(),
            metadata: fields.get("metadata", stripped_record)?.or(Record::new())?,
        })
    }
}

/// The single-currency guard. The refusal quotes both codes, which is only copied for plain ones.
fn same_currency(report: &str, line: &str) -> Result<(), Stop> {
    if !report.is_ascii() || !line.is_ascii() {
        return Err(Stop::Forward("a currency code Python may write in another way"));
    }
    let (report, line) = (report.trim().to_ascii_uppercase(), line.to_ascii_uppercase());
    if line.is_empty() || report.is_empty() || line == report {
        return Ok(());
    }
    if !line.bytes().chain(report.bytes()).all(|b| b.is_ascii_alphanumeric()) {
        return Err(Stop::Forward("a currency code Python quotes in its own way"));
    }
    let detail = format!(
        "Line currency '{line}' does not match report currency '{report}'. \
         All lines of a CVR report must share one currency."
    );
    Err(refused(StatusCode::BAD_REQUEST, detail))
}

pub async fn create_line(ctx: Ctx, user: Principal, new: NewLine, mut change: Change) -> Result<Written, Stop> {
    let sql = "SELECT project_id, status FROM oe_cvr_report WHERE id = $1 FOR SHARE";
    let (report, status) = held(&ctx, &user, &mut change, "report_id", sql).await?;
    if status == "final" {
        return Err(refused(StatusCode::BAD_REQUEST, FINAL_LINES));
    }
    let code: String = sqlx::query_scalar("SELECT currency FROM oe_cvr_report WHERE id = $1")
        .bind(&report)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    same_currency(&code, &new.currency)?;
    let id = new_id();
    let [cost, value, accruals, forecast_cost, forecast_value, budget, committed] = new.figures;
    sqlx::query(
        "INSERT INTO oe_cvr_line (id, created_at, updated_at, report_id, cost_code, description, cost_to_date, \
         value_to_date, accruals, forecast_cost, forecast_value, budget_cost, committed_cost, sort_order, metadata) \
         VALUES ($1, now(), now(), $2, $3, $4, $5::text::numeric, $6::text::numeric, $7::text::numeric, \
         $8::text::numeric, $9::text::numeric, $10::text::numeric, $11::text::numeric, $12, $13::text::json)",
    )
    .bind(&id)
    .bind(&report)
    .bind(&new.cost_code)
    .bind(&new.description)
    .bind(&cost)
    .bind(&value)
    .bind(&accruals)
    .bind(&forecast_cost)
    .bind(&forecast_value)
    .bind(&budget)
    .bind(&committed)
    .bind(new.sort_order as i32)
    .bind(dumped(&new.metadata))
    .execute(change.db())
    .await?;
    let mut row: LineRow =
        sqlx::query_as(line_sql!("WHERE id = $1")).bind(&id).fetch_one(change.db()).await.map_err(failed)?;
    // Python answers the figures it has rounded, not the four places the column gives back.
    row.cost_to_date = cost;
    row.value_to_date = value;
    row.accruals = accruals;
    row.forecast_cost = forecast_cost;
    row.forecast_value = forecast_value;
    row.budget_cost = budget;
    row.committed_cost = committed;
    // Python answers the metadata as it was sent, not as the column sorts it.
    let reply = Reply::json(&row.out()?)?.ordered_as(&new.metadata)?.created();
    Ok(quiet(change, reply))
}

pub async fn delete_line(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let sql = "SELECT r.project_id, r.status FROM oe_cvr_line l JOIN oe_cvr_report r ON r.id = l.report_id \
                WHERE l.id = $1 FOR UPDATE";
    let (id, status) = held(&ctx, &user, &mut change, "line_id", sql).await?;
    if status == "final" {
        return Err(refused(StatusCode::BAD_REQUEST, FINAL_LINES));
    }
    remove(change, "DELETE FROM oe_cvr_line WHERE id = $1", &id).await
}

// Cashflow points and payment applications.

pub struct NewPoint {
    project: String,
    period: String,
    cash_in: String,
    cash_out: String,
    currency: String,
    label: Option<String>,
    metadata: Record,
}

impl Input for NewPoint {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            period: fields.get("period", period)?.required()?,
            cash_in: fields.get("cash_in", money)?.or("0.00".into())?,
            cash_out: fields.get("cash_out", money)?.or("0.00".into())?,
            currency: fields.get("currency", currency)?.or(String::new())?,
            label: fields.get("label", stripped(0, 255))?.optional(),
            metadata: fields.get("metadata", stripped_record)?.or(Record::new())?,
        })
    }
}

async fn point_row(change: &mut Change, id: &str) -> Result<PointRow, Stop> {
    PointRow::read(change.db(), id).await
}

pub async fn create_point(_: Ctx, _: Principal, new: NewPoint, mut change: Change) -> Result<Written, Stop> {
    let taken: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_cvr_cashflow_point WHERE project_id = $1 AND period = $2")
            .bind(&new.project)
            .bind(&new.period)
            .fetch_optional(change.db())
            .await
            .map_err(failed)?;
    if taken.is_some() {
        let detail = format!("A cashflow point for period '{}' already exists in this project", new.period);
        return Err(refused(StatusCode::CONFLICT, detail));
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_cvr_cashflow_point (id, created_at, updated_at, project_id, period, cash_in, cash_out, \
         currency, label, metadata) VALUES ($1, now(), now(), $2, $3, $4::text::numeric, $5::text::numeric, $6, $7, \
         $8::text::json)",
    )
    .bind(&id)
    .bind(&new.project)
    .bind(&new.period)
    .bind(&new.cash_in)
    .bind(&new.cash_out)
    .bind(&new.currency)
    .bind(&new.label)
    .bind(dumped(&new.metadata))
    .execute(change.db())
    .await?;
    let mut row = point_row(&mut change, &id).await?;
    row.cash_in = new.cash_in;
    row.cash_out = new.cash_out;
    let reply = Reply::json(&row.out()?)?.ordered_as(&new.metadata)?.created();
    Ok(quiet(change, reply))
}

pub struct PointChange {
    cash_in: Option<String>,
    cash_out: Option<String>,
    currency: Option<String>,
    label: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for PointChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            cash_in: filled(fields.get("cash_in", money)?)?,
            cash_out: filled(fields.get("cash_out", money)?)?,
            currency: filled(fields.get("currency", currency)?)?,
            label: fields.get("label", stripped(0, 255))?.sent(),
            // Python stores a JSON `null` here, which it then cannot answer.
            metadata: filled(fields.get("metadata", stripped_record)?)?,
        })
    }
}

const POINT_HELD: &str = "SELECT project_id, period FROM oe_cvr_cashflow_point WHERE id = $1 FOR UPDATE";

pub async fn update_point(ctx: Ctx, user: Principal, sent: PointChange, mut change: Change) -> Result<Written, Stop> {
    let (id, _) = held(&ctx, &user, &mut change, "point_id", POINT_HELD).await?;
    let row = point_row(&mut change, &id).await?;
    let metadata = match &sent.metadata {
        Some(patch) => {
            let mut merged = json::record(&row.metadata)?;
            merged.extend(patch.clone());
            Some(dumped(&merged))
        }
        None => None,
    };
    let (label_sent, label) = (sent.label.is_some(), sent.label.flatten());
    let touched = sent.cash_in.is_some()
        || sent.cash_out.is_some()
        || sent.currency.is_some()
        || label_sent
        || metadata.is_some();
    if touched {
        sqlx::query(
            "UPDATE oe_cvr_cashflow_point SET cash_in = coalesce($2::text::numeric, cash_in), \
             cash_out = coalesce($3::text::numeric, cash_out), currency = coalesce($4, currency), \
             label = CASE WHEN $5 THEN $6 ELSE label END, metadata = coalesce($7::text, metadata::text)::json, \
             updated_at = now() WHERE id = $1",
        )
        .bind(&id)
        .bind(&sent.cash_in)
        .bind(&sent.cash_out)
        .bind(&sent.currency)
        .bind(label_sent)
        .bind(&label)
        .bind(&metadata)
        .execute(change.db())
        .await?;
    }
    let mut row = point_row(&mut change, &id).await?;
    if let Some(cash_in) = sent.cash_in {
        row.cash_in = cash_in;
    }
    if let Some(cash_out) = sent.cash_out {
        row.cash_out = cash_out;
    }
    let reply = Reply::json(&row.out()?)?;
    Ok(quiet(change, reply))
}

pub async fn delete_point(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, _) = held(&ctx, &user, &mut change, "point_id", POINT_HELD).await?;
    remove(change, "DELETE FROM oe_cvr_cashflow_point WHERE id = $1", &id).await
}

pub async fn delete_application(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let sql = "SELECT project_id, status FROM oe_cvr_payment_application WHERE id = $1 FOR UPDATE";
    let (id, _) = held(&ctx, &user, &mut change, "app_id", sql).await?;
    remove(change, "DELETE FROM oe_cvr_payment_application WHERE id = $1", &id).await
}

/// `cvr.report.finalized`, which the WIP report hears.
fn finalized(project: &str, id: &str, period: &str) -> Events {
    Events::Send(vec![Event {
        name: "cvr.report.finalized",
        source_module: "cvr",
        object: format!("cvr_report:{id}"),
        data: json!({"project_id": project, "report_id": id, "period": period}),
    }])
}

pub struct ReportChange {
    title: Option<Option<String>>,
    status: Option<String>,
    currency: Option<String>,
    notes: Option<Option<String>>,
    metadata: Option<Record>,
}

impl Input for ReportChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            title: fields.get("title", stripped(0, 255))?.sent(),
            status: filled(fields.get("status", one_of(&["draft", "final"]))?)?,
            currency: filled(fields.get("currency", currency)?)?,
            notes: fields.get("notes", stripped(0, 5000))?.sent(),
            // Python stores a JSON `null` here, which it then cannot answer.
            metadata: filled(fields.get("metadata", stripped_record)?)?,
        })
    }
}

const REPORT_HELD: &str = "SELECT project_id, status FROM oe_cvr_report WHERE id = $1 FOR UPDATE";

async fn report_row(change: &mut Change, id: &str) -> Result<ReportRow, Stop> {
    sqlx::query_as(report_sql!("WHERE id = $1")).bind(id).fetch_one(change.db()).await.map_err(failed)
}

pub async fn update_report(ctx: Ctx, user: Principal, sent: ReportChange, mut change: Change) -> Result<Written, Stop> {
    let (id, old) = held(&ctx, &user, &mut change, "report_id", REPORT_HELD).await?;
    let stored = report_row(&mut change, &id).await?;
    let metadata = match sent.metadata {
        Some(patch) => Some(json::merged(&stored.metadata, patch)?),
        None => None,
    };
    let (title_sent, title) = (sent.title.is_some(), sent.title.flatten());
    let (notes_sent, notes) = (sent.notes.is_some(), sent.notes.flatten());
    let touched = title_sent || notes_sent || sent.status.is_some() || sent.currency.is_some() || metadata.is_some();
    if !touched {
        let reply = Reply::json(&stored.out()?)?;
        return Ok(quiet(change, reply));
    }
    // Python's `update()` moves `updated_at` whether a value differs or not.
    sqlx::query(
        "UPDATE oe_cvr_report SET title = CASE WHEN $2 THEN $3 ELSE title END, status = coalesce($4, status), \
         currency = coalesce($5, currency), notes = CASE WHEN $6 THEN $7 ELSE notes END, \
         metadata = coalesce($8::text, metadata::text)::json, updated_at = now() WHERE id = $1",
    )
    .bind(&id)
    .bind(title_sent)
    .bind(&title)
    .bind(&sent.status)
    .bind(&sent.currency)
    .bind(notes_sent)
    .bind(&notes)
    .bind(&metadata)
    .execute(change.db())
    .await?;
    let row = report_row(&mut change, &id).await?;
    let events = if row.status == "final" && old != "final" {
        finalized(&row.project_id, &id, &row.period)
    } else {
        Events::Silent("and announces only the step to final")
    };
    let mut report = row.out()?;
    // Python answers the merged record in the order it merged it, not as the column sorts it.
    if let Some(metadata) = &metadata {
        report.metadata = json::record(metadata)?;
    }
    let reply = Reply::json(&report)?;
    Ok(done(change, reply, events))
}

pub async fn finalize_report(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let (id, status) = held(&ctx, &user, &mut change, "report_id", REPORT_HELD).await?;
    if status == "final" {
        return Err(refused(StatusCode::BAD_REQUEST, "Report is already final"));
    }
    sqlx::query("UPDATE oe_cvr_report SET status = 'final', updated_at = now() WHERE id = $1")
        .bind(&id)
        .execute(change.db())
        .await?;
    let report = report_row(&mut change, &id).await?.out()?;
    let events = finalized(&report.project_id, &id, &report.period);
    let reply = Reply::json(&report)?;
    Ok(done(change, reply, events))
}
