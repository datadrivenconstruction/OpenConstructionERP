//! The reports of a project, the documents of one, and the changes to a draft.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Field, Fields, Input, Module, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, Update,
    Written, ask,
    body::{day, list, one_of, record, stripped, whole},
    json::dumps,
    moment, projects,
    stored::{Fraction, Id, Record, Stored, failed, plain},
    text,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{Postgres, QueryBuilder};
use time::Date;

use crate::{
    Report, missing,
    reports::{GATE, Opened, TABLE, WEATHER, array, between, entry, refused, shown, signature},
    rows,
    rules::RULES,
    write::{REPORT_TYPES, done, report},
};

pub(crate) fn declare(module: Module, change: Access) -> Module {
    let of_project = Access::Project { permission: None, rule: Rule::Shared };
    let by_id = Access::NoProject {
        permission: Some("fieldreports.read"),
        reason: "the handler checks the project the report belongs to",
    };
    module
        .get("reports", "/api/v1/fieldreports/reports/", of_project, State::On, reports)
        .reading(|ctx| Wanted::read(ctx).map(drop))
        .get("documents", "/api/v1/fieldreports/reports/{report_id}/documents/", by_id, State::On, documents)
        .write_body("update_report", Method::PATCH, crate::REPORT, change, State::On, update_report)
}

struct Wanted<'a> {
    page: PageQuery,
    from: Option<Date>,
    to: Option<Date>,
    kind: Option<&'a str>,
    status: Option<&'a str>,
}

impl<'a> Wanted<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?,
            from: ask::day(ctx, "date_from")?,
            to: ask::day(ctx, "date_to")?,
            kind: ask::text(ctx, "type", 0, usize::MAX)?,
            status: ask::text(ctx, "status", 0, usize::MAX)?,
        })
    }
}

/// The query names only the conditions that are asked for, as in Python, because the plan decides the
/// order of the reports of one day.
async fn reports(ctx: Ctx, _: Principal) -> Outcome {
    let wanted = Wanted::read(&ctx)?;
    let mut query = QueryBuilder::<Postgres>::new(rows!("r.project_id = "));
    query.push_bind(ctx.project()?);
    if let Some(from) = wanted.from {
        query.push(" AND r.report_date >= ").push_bind(from);
    }
    if let Some(to) = wanted.to {
        query.push(" AND r.report_date <= ").push_bind(to);
    }
    if let Some(kind) = wanted.kind {
        query.push(" AND r.report_type = ").push_bind(kind);
    }
    if let Some(status) = wanted.status {
        query.push(" AND r.status = ").push_bind(status);
    }
    query.push(" ORDER BY r.report_date DESC LIMIT ").push_bind(wanted.page.limit);
    query.push(" OFFSET ").push_bind(wanted.page.offset);
    let rows: Vec<Report> = query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

#[derive(Serialize, sqlx::FromRow)]
struct Document {
    id: Id,
    name: String,
    category: String,
    file_size: i32,
    mime_type: String,
}

async fn documents(ctx: Ctx, user: Principal) -> Outcome {
    let found: Option<(Id, Stored<Option<Vec<Value>>>)> =
        sqlx::query_as("SELECT project_id, document_ids::text FROM oe_fieldreports_report WHERE id = $1")
            .bind(ctx.id("report_id")?)
            .fetch_optional(&ctx.pool)
            .await
            .map_err(failed)?;
    let (project, linked) = found.ok_or_else(missing)?;
    projects::check(&ctx.pool, &project.0, &user, Rule::Shared).await?;
    let mut ids = Vec::new();
    for linked in linked.0.unwrap_or_default() {
        let Value::String(linked) = linked else { return Err(Stop::Forward("a linked document that is no text")) };
        // A note among the documents is passed over.
        let linked = text::guid(linked)?;
        if text::is_id(&linked) {
            ids.push(linked);
        }
    }
    if ids.is_empty() {
        return Reply::json(&[(); 0]);
    }
    let rows: Vec<Document> = sqlx::query_as(
        "SELECT id, name, category, file_size, mime_type FROM oe_documents_document \
          WHERE id = ANY($1) AND project_id = $2",
    )
    .bind(ids)
    .bind(project.0)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows)
}

/// `FieldReportUpdate`. The outer `None` is a field that was not sent.
struct Patch {
    date: Option<Date>,
    report_type: Option<String>,
    weather: Option<String>,
    temperature: Option<Option<f64>>,
    humidity: Option<Option<i32>>,
    workforce: Option<Vec<Value>>,
    work: Option<String>,
    delays: Option<Option<String>>,
    delay_hours: Option<f64>,
    notes: Option<Option<String>>,
    /// The texts and lists no rule looks at, by their columns.
    texts: Vec<(&'static str, Option<String>)>,
    lists: Vec<(&'static str, Vec<String>)>,
    metadata: Option<Record>,
}

/// A field whose column takes no `null`: Python fails on it, or stores one.
fn kept<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Is(value) => Ok(Some(value)),
        Field::Absent => Ok(None),
        Field::Null => Err(Stop::Forward("a null for a column that takes none")),
    }
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let text = |name, most| Ok::<_, Stop>(fields.get(name, stripped(0, most))?.sent());
        let mut texts = Vec::new();
        for (name, most) in [
            ("wind_speed", 50),
            ("precipitation", 100),
            ("visitors", 2000),
            ("deliveries", 5000),
            ("safety_incidents", 5000),
            ("signature_by", 255),
        ] {
            texts.extend(text(name, most)?.map(|value| (name, value)));
        }
        texts.extend(fields.get("signature_data", signature)?.sent().map(|image| ("signature_data", image)));
        let mut lists = Vec::new();
        for name in ["equipment_on_site", "materials_used", "photos"] {
            let sent = kept(fields.get(name, list(0, 1000, stripped(0, usize::MAX)))?)?;
            lists.extend(sent.map(|values| (name, values)));
        }
        let share = |value: &Value| whole(0, 100)(value).and_then(|share| i32::try_from(share).ok());
        // What Python would write in the answer with an exponent.
        let number = |least, most| move |value: &Value| between(least, most)(value).filter(|number| plain(*number));
        Ok(Self {
            date: kept(fields.get("report_date", day)?)?,
            report_type: kept(fields.get("report_type", one_of(&REPORT_TYPES))?)?,
            weather: kept(fields.get("weather_condition", one_of(&WEATHER))?)?,
            temperature: fields.get("temperature_c", number(-100.0, 100.0))?.sent(),
            humidity: fields.get("humidity", share)?.sent(),
            workforce: kept(fields.get("workforce", list(0, 1000, entry))?)?,
            work: kept(fields.get("work_performed", stripped(0, 10_000))?)?,
            delays: text("delays", 5000)?,
            delay_hours: kept(fields.get("delay_hours", number(0.0, 1e4))?)?,
            notes: text("notes", 5000)?,
            texts,
            lists,
            metadata: kept(fields.get("metadata", record)?)?,
        })
    }
}

impl Patch {
    fn is_empty(&self) -> bool {
        self.date.is_none()
            && self.report_type.is_none()
            && self.weather.is_none()
            && self.temperature.is_none()
            && self.humidity.is_none()
            && self.workforce.is_none()
            && self.work.is_none()
            && self.delays.is_none()
            && self.delay_hours.is_none()
            && self.notes.is_none()
            && self.texts.is_empty()
            && self.lists.is_empty()
            && self.metadata.is_none()
    }

    /// The report as the rules see it after the change.
    fn apply(&self, row: &mut Report) {
        if let Some(date) = self.date {
            row.report_date = date.to_string();
        }
        if let Some(work) = &self.work {
            row.work_performed.clone_from(work);
        }
        if let Some(delays) = &self.delays {
            row.delays.clone_from(delays);
        }
        if let Some(hours) = self.delay_hours {
            row.delay_hours = Fraction(hours);
        }
        if let Some(notes) = &self.notes {
            row.notes.clone_from(notes);
        }
        if let Some(crew) = &self.workforce {
            row.workforce = Stored(crew.iter().filter_map(Value::as_object).cloned().collect());
        }
    }

    fn columns(self, mut metadata: Record) -> Update {
        const JSON: &str = "::text::json";
        let mut update = Update::new(TABLE);
        if let Some(date) = self.date {
            update.put("report_date", date.to_string(), "::text::date");
        }
        for (column, value) in
            [("report_type", self.report_type), ("weather_condition", self.weather), ("work_performed", self.work)]
        {
            if let Some(value) = value {
                update.put(column, value, "");
            }
        }
        if let Some(degrees) = self.temperature {
            update.put("temperature_c", degrees, "");
        }
        if let Some(share) = self.humidity {
            update.put("humidity", share, "");
        }
        if let Some(crew) = self.workforce {
            update.put("workforce", dumps(&Value::Array(crew)), JSON);
        }
        if let Some(hours) = self.delay_hours {
            update.put("delay_hours", hours, "");
        }
        let said = [self.delays.map(|text| ("delays", text)), self.notes.map(|text| ("notes", text))];
        for (column, value) in said.into_iter().flatten().chain(self.texts) {
            update.put(column, value, "");
        }
        for (column, values) in self.lists {
            update.put(column, array(&values), JSON);
        }
        if let Some(sent) = self.metadata {
            metadata.extend(sent);
            update.put("metadata", dumps(&Value::Object(metadata)), JSON);
        }
        update
    }
}

async fn update_report(ctx: Ctx, user: Principal, patch: Patch, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("report_id")?;
    let status = report(&ctx, &user, &mut change, id).await?;
    if status != "draft" {
        return Err(refused("edit a report", &status, "- only draft reports are editable"));
    }
    if patch.is_empty() {
        let reply = Reply::json(&shown(id, Vec::new(), change.db()).await?)?;
        return Ok(done(change, reply));
    }
    let mut report = Opened::read(id, change.db()).await?;
    let before = report.subject("draft")?;
    patch.apply(&mut report.row);
    let warnings = RULES.gate_quality(&ctx, ("update", GATE), &report.subject("draft")?, Some(&before))?;
    patch.columns(report.row.metadata.0).run(id, change.db()).await?;
    let reply = Reply::json(&shown(id, warnings, change.db()).await?)?;
    Ok(done(change, reply))
}
