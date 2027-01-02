//! The figures of a day, and templates: making one and putting it on a schedule.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{flag, id, list, one_of, record, stripped, whole},
    json::dumps,
    moment, projects,
    stored::{Record, failed},
    write::{Event, Update, new_id},
};
use serde_json::{Map, Value, json};
use sqlx::FromRow;

use crate::{
    Template, cron,
    generated::{KPISnapshotResponse, kpisnapshot_response},
};

const NO_HISTORY: History = History::Silent("Python writes none for this");
const TYPES: [&str; 7] = [
    "project_status",
    "cost_report",
    "schedule_status",
    "safety_report",
    "inspection_report",
    "portfolio_summary",
    "progress_report",
];
const NAME_WIDTH: usize = 255;

fn event(name: &'static str, object: String, data: Value) -> Events {
    Events::Send(vec![Event { name, source_module: "oe_reporting", object, data }])
}

// ── Figures of a day ─────────────────────────────────────────────────────────

pub struct Figures {
    project: String,
    day: String,
    /// The texts and the counts, in the order of `TEXTS` and `COUNTS`.
    texts: [Option<String>; 5],
    counts: [i32; 4],
    metadata: Record,
}

const TEXTS: [&str; 5] = ["cpi", "spi", "budget_consumed_pct", "schedule_progress_pct", "risk_score_avg"];
const COUNTS: [&str; 4] = ["open_defects", "open_observations", "open_rfis", "open_submittals"];

impl Input for Figures {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut new = Self {
            project: fields.get("project_id", id)?.required()?,
            day: fields.get("snapshot_date", stripped(0, 20))?.required()?,
            texts: [const { None }; 5],
            counts: [0; 4],
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        };
        for (text, name) in new.texts.iter_mut().zip(TEXTS) {
            *text = fields.get(name, stripped(0, 20))?.optional();
        }
        for (count, name) in new.counts.iter_mut().zip(COUNTS) {
            let number = fields.get(name, whole(i32::MIN.into(), i32::MAX.into()))?.or(0)?;
            *count = i32::try_from(number).map_err(|_| Stop::Forward("a number the column does not hold"))?;
        }
        Ok(new)
    }
}

#[derive(FromRow)]
struct Held {
    id: String,
    cpi: Option<String>,
    spi: Option<String>,
    budget_consumed_pct: Option<String>,
    schedule_progress_pct: Option<String>,
    risk_score_avg: Option<String>,
    open_defects: i32,
    open_observations: i32,
    open_rfis: i32,
    open_submittals: i32,
    metadata: String,
}

/// A project has one set of figures a day, so a second one takes the place of the first.
pub async fn create_kpi_snapshot(_: Ctx, _: Principal, new: Figures, mut change: Change) -> Result<Written, Stop> {
    let held: Option<Held> = sqlx::query_as(
        "SELECT id, cpi, spi, budget_consumed_pct, schedule_progress_pct, risk_score_avg, open_defects, \
         open_observations, open_rfis, open_submittals, metadata::text AS metadata \
         FROM oe_reporting_kpi_snapshot WHERE project_id = $1 AND snapshot_date = $2 FOR UPDATE",
    )
    .bind(&new.project)
    .bind(&new.day)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let id = match held {
        Some(held) => replace(held, new, &mut change).await?,
        None => insert(new, &mut change).await?,
    };
    let row: KPISnapshotResponse =
        sqlx::query_as(concat!("SELECT ", kpisnapshot_response!(), "FROM oe_reporting_kpi_snapshot t WHERE t.id = $1"))
            .bind(&id)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    let data = json!({
        "snapshot_id": row.id.0,
        "project_id": row.project_id.0,
        "snapshot_date": row.snapshot_date,
        "cpi": row.cpi,
        "spi": row.spi,
    });
    let events = event("reporting.kpi_snapshot.created", format!("kpi_snapshot:{id}"), data);
    Ok(change.done(Reply::json(&row)?.created(), NO_HISTORY, events))
}

async fn replace(held: Held, new: Figures, change: &mut Change) -> Result<String, Stop> {
    let mut update = Update::new("oe_reporting_kpi_snapshot");
    let texts = [held.cpi, held.spi, held.budget_consumed_pct, held.schedule_progress_pct, held.risk_score_avg];
    for ((name, old), text) in TEXTS.into_iter().zip(&texts).zip(new.texts) {
        update.set(name, old, text);
    }
    let counts = [held.open_defects, held.open_observations, held.open_rfis, held.open_submittals];
    for ((name, old), count) in COUNTS.into_iter().zip(&counts).zip(new.counts) {
        update.set(name, old, count);
    }
    let metadata = Value::Object(new.metadata);
    if serde_json::from_str::<Value>(&held.metadata).ok().as_ref() != Some(&metadata) {
        update.put("metadata", dumps(&metadata), "::text::json");
    }
    update.run(&held.id, change.db()).await?;
    Ok(held.id)
}

async fn insert(new: Figures, change: &mut Change) -> Result<String, Stop> {
    let [cpi, spi, budget, schedule, risk] = new.texts;
    let [defects, observations, rfis, submittals] = new.counts;
    let id: Option<String> = sqlx::query_scalar(
        "INSERT INTO oe_reporting_kpi_snapshot (id, created_at, updated_at, project_id, snapshot_date, cpi, spi, \
         budget_consumed_pct, schedule_progress_pct, risk_score_avg, open_defects, open_observations, open_rfis, \
         open_submittals, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13::text::json FROM clock_timestamp() t \
         ON CONFLICT DO NOTHING RETURNING id",
    )
    .bind(new_id())
    .bind(new.project)
    .bind(new.day)
    .bind(cpi)
    .bind(spi)
    .bind(budget)
    .bind(schedule)
    .bind(risk)
    .bind(defects)
    .bind(observations)
    .bind(rfis)
    .bind(submittals)
    .bind(dumps(&Value::Object(new.metadata)))
    .fetch_optional(change.db())
    .await?;
    id.ok_or(Stop::Forward("figures of this day came in at the same time"))
}

// ── Templates ────────────────────────────────────────────────────────────────

/// A text without its tags, escaped for HTML as `html.escape` does.
fn plain_html(text: &str) -> String {
    let (mut left, mut rest) = (String::with_capacity(text.len()), text);
    while let Some(open) = rest.find('<') {
        let Some(length) = rest[open..].find('>') else { break };
        left.push_str(&rest[..open]);
        rest = &rest[open + length + 1..];
    }
    left.push_str(rest);
    left.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;").replace('"', "&quot;").replace('\'', "&#x27;")
}

/// `dict[str, str]` in a schema that strips its texts.
fn words(value: &Value) -> Option<Record> {
    let text = stripped(0, usize::MAX);
    record(value)
        .filter(|words| words.values().all(|word| text(word).is_some_and(|bare| Some(&*bare) == word.as_str())))
}

pub struct New {
    name: String,
    name_translations: Option<Record>,
    report_type: String,
    description: Option<String>,
    template_data: Record,
    metadata: Record,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let name = plain_html(&fields.get("name", stripped(1, NAME_WIDTH))?.required()?);
        if name.chars().count() > NAME_WIDTH {
            return Err(Stop::Forward("a name that outgrows its column once it is escaped"));
        }
        Ok(Self {
            name,
            name_translations: fields.get("name_translations", words)?.optional(),
            report_type: fields.get("report_type", one_of(&TYPES))?.required()?,
            description: fields.get("description", stripped(0, usize::MAX))?.optional().map(|text| plain_html(&text)),
            template_data: fields.get("template_data", record)?.or(Map::new())?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
        })
    }
}

pub async fn create_template(_: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    let names = new.name_translations.map_or(Value::Null, Value::Object);
    let (built, metadata) = (Value::Object(new.template_data), Value::Object(new.metadata));
    sqlx::query(
        "INSERT INTO oe_reporting_template (id, created_at, updated_at, name, name_translations, report_type, \
         description, template_data, is_system, created_by, metadata, recipients, is_scheduled) \
         SELECT $1, t, t, $2, $3::text::json, $4, $5, $6::text::json, false, $7, $8::text::json, '[]', false \
         FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.name)
    .bind(dumps(&names))
    .bind(&new.report_type)
    .bind(new.description)
    .bind(dumps(&built))
    .bind(&user.id)
    .bind(dumps(&metadata))
    .execute(change.db())
    .await?;
    let row = template(&id, &mut change).await?;
    let data = json!({
        "template_id": id,
        "name": new.name,
        "report_type": new.report_type,
        "is_system": false,
        "created_by": user.id,
    });
    let reply = Reply::json(&row)?.ordered_as(&names)?.ordered_as(&built)?.ordered_as(&metadata)?.created();
    let events = event("reporting.template.created", format!("report_template:{id}"), data);
    Ok(change.done(reply, NO_HISTORY, events))
}

async fn template(id: &str, change: &mut Change) -> Result<Template, Stop> {
    sqlx::query_as(templates!("WHERE t.id = $1")).bind(id).fetch_one(change.db()).await.map_err(failed)
}

pub struct Schedule {
    cron: Option<String>,
    recipients: Vec<String>,
    scope: Option<String>,
    is_scheduled: bool,
}

impl Input for Schedule {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            cron: fields.get("schedule_cron", stripped(0, 100))?.optional(),
            recipients: fields.get("recipients", list(0, usize::MAX, stripped(0, usize::MAX)))?.or(Vec::new())?,
            scope: fields.get("project_id_scope", id)?.optional(),
            is_scheduled: fields.get("is_scheduled", flag)?.or(true)?,
        })
    }
}

#[derive(FromRow)]
struct Planned {
    schedule_cron: Option<String>,
    recipients: String,
    is_scheduled: bool,
    next_run_at: Option<String>,
    project_id_scope: Option<String>,
}

pub async fn schedule_template(ctx: Ctx, user: Principal, new: Schedule, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("template_id")?;
    let held: Option<Planned> = sqlx::query_as(
        "SELECT schedule_cron, recipients::text AS recipients, is_scheduled, next_run_at, project_id_scope \
         FROM oe_reporting_template WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let held = held.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Report template not found"))?;
    // A schedule is taken from one project to another only by someone who may open both.
    for project in [&held.project_id_scope, &new.scope].into_iter().flatten() {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let (next, is_scheduled) = match &new.cron {
        None => (None, false),
        Some(text) => {
            let next = cron::next_run(text, &change.now().await?);
            (Some(next.ok_or(Stop::Forward("a schedule that Python words its refusal of"))?), new.is_scheduled)
        }
    };
    let mut update = Update::new("oe_reporting_template");
    let recipients = json!(new.recipients);
    if serde_json::from_str::<Value>(&held.recipients).ok().as_ref() != Some(&recipients) {
        update.put("recipients", dumps(&recipients), "::text::json");
    }
    update.set("project_id_scope", &held.project_id_scope, new.scope);
    update.set("schedule_cron", &held.schedule_cron, new.cron);
    update.set("next_run_at", &held.next_run_at, next);
    update.set("is_scheduled", &held.is_scheduled, is_scheduled);
    update.run(id, change.db()).await?;

    let row = template(id, &mut change).await?;
    let data = json!({
        "template_id": id,
        "schedule_cron": row.schedule_cron,
        "is_scheduled": row.is_scheduled,
        "next_run_at": row.next_run_at,
        "project_id_scope": row.project_id_scope.as_ref().map(|scope| &scope.0),
    });
    let events = event("reporting.template.scheduled", format!("report_template:{id}"), data);
    Ok(change.done(Reply::json(&row)?, NO_HISTORY, events))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tags_go_and_the_rest_is_escaped() {
        assert_eq!(plain_html("<b>A</b> & 'B' <br\n/>\"C\""), "A &amp; &#x27;B&#x27; &quot;C&quot;");
        assert_eq!(plain_html("1 < 2"), "1 &lt; 2");
        assert_eq!(plain_html("2 > 1 <<i>> x"), "2 &gt; 1 &gt; x");
        assert_eq!(plain_html("<script>"), "");
    }

    #[test]
    fn translations_are_bare_texts() {
        assert!(words(&json!({"de": "Bericht", "fr": ""})).is_some());
        assert!(words(&json!({"de": " Bericht"})).is_none());
        assert!(words(&json!({"de": 1})).is_none());
    }
}
