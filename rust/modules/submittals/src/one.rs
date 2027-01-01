//! Creating, changing and deleting a submittal and its way through the review, which other modules
//! hear of. The final approval stays with Python, which counts how often somebody approves.

use http::{Method, StatusCode};
use oe_core::{
    Access, Activity, Change, Ctx, Entry, Event, Events, Field, Fields, History, Input, Module, Principal, Refusal,
    Reply, Rule, State, Stop, Update, Written, approval,
    body::{flag, id, list, one_of, record, stripped, text, whole},
    json::{dumps, merged},
    new_id, permissions, projects,
    stored::{Record, failed},
    text::{guid, is_id, py_strip},
};
use serde_json::{Map, Value, json};
use time::OffsetDateTime;

use crate::{ONE, Submittal, TYPES, finished};

const PATH: &str = "/api/v1/submittals/{submittal_id}";
const STATUSES: [&str; 8] = [
    "draft",
    "submitted",
    "under_review",
    "approved",
    "approved_as_noted",
    "revise_and_resubmit",
    "rejected",
    "closed",
];
/// What a reviewer decides, with the letter the stamp has when none is given.
const DECISIONS: [(&str, &str); 4] =
    [("approved", "A"), ("approved_as_noted", "B"), ("revise_and_resubmit", "C"), ("rejected", "D")];

pub fn declare(module: Module) -> Module {
    let by_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project the submittal belongs to",
    };
    module
        .write_body(
            "create_submittal",
            Method::POST,
            "/api/v1/submittals/",
            Access::ProjectInBody { permission: Some("submittals.create"), rule: Rule::Shared },
            State::On,
            create_submittal,
        )
        .write_body(
            "update_submittal",
            Method::PATCH,
            PATH,
            by_record("submittals.update"),
            State::On,
            update_submittal,
        )
        .write("delete_submittal", Method::DELETE, PATH, by_record("submittals.delete"), State::On, delete_submittal)
        .write(
            "submit_submittal",
            Method::POST,
            "/api/v1/submittals/{submittal_id}/submit/",
            by_record("submittals.update"),
            State::On,
            submit_submittal,
        )
        .write_body(
            "review_submittal",
            Method::POST,
            "/api/v1/submittals/{submittal_id}/review/",
            Access::NoProject {
                permission: None,
                reason: "Python asks for the role first, so the handler does, then for the permission and the project",
            },
            State::On,
            review_submittal,
        )
        .write_body(
            "start_submittal_approval",
            Method::POST,
            "/api/v1/submittals/{submittal_id}/route/",
            by_record("submittals.update"),
            State::On,
            start_submittal_approval,
        )
}

fn event(name: &'static str, submittal: &str, data: Value) -> Event {
    Event { name, source_module: "oe_submittals", object: format!("submittal:{submittal}"), data }
}

fn today() -> String {
    OffsetDateTime::now_utc().date().to_string()
}

async fn read(change: &mut Change, submittal: &str) -> Result<Submittal, Stop> {
    sqlx::query_as(ONE).bind(submittal).fetch_one(change.db()).await.map_err(failed)
}

/// The submittal, locked, when its project is open to the user.
async fn opened(ctx: &Ctx, user: &Principal, change: &mut Change, submittal: &str) -> Result<Submittal, Stop> {
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_submittals_submittal WHERE id = $1 FOR UPDATE")
            .bind(submittal)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Submittal not found"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    read(change, submittal).await
}

async fn answer(ctx: &Ctx, row: Submittal) -> Result<Reply, Stop> {
    Reply::json(&finished(ctx, vec![row], OffsetDateTime::now_utc().date()).await?[0])
}

/// Python names those who are to hold or receive a submittal and cannot open its project. What is no
/// id of a user is passed over.
async fn all_have_access<'a>(
    ctx: &Ctx,
    change: &mut Change,
    project: &str,
    people: impl Iterator<Item = &'a String>,
) -> Result<(), Stop> {
    let mut asked: Vec<&str> = Vec::new();
    for person in people {
        if is_id(person) {
            asked.push(person);
        } else {
            guid(person.clone())?;
        }
    }
    if asked.is_empty() {
        return Ok(());
    }
    let roles: Vec<(String, String)> = sqlx::query_as("SELECT id, role FROM oe_users_user WHERE id = ANY($1)")
        .bind(&asked)
        .fetch_all(change.db())
        .await?;
    for person in asked {
        let role = roles.iter().find(|(id, _)| id == person).map(|(_, role)| role.clone()).unwrap_or_default();
        let user = Principal { id: person.to_owned(), role, metadata: Value::Null };
        match projects::check(&ctx.pool, project, &user, Rule::Shared).await {
            Err(Stop::Refuse(_)) => {
                return Err(Stop::Forward("somebody who cannot open the project, which Python says"));
            }
            checked => checked?,
        }
    }
    Ok(())
}

/// `^\d{4}-\d{2}-\d{2}$`; other digits than these are left to Python.
fn day(value: &Value) -> Option<String> {
    let shape = |(at, b): (usize, u8)| if at == 4 || at == 7 { b == b'-' } else { b.is_ascii_digit() };
    stripped(10, 10)(value).filter(|day| day.len() == 10 && day.bytes().enumerate().all(shape))
}

/// The id of a user, or nothing for a blank text.
fn person(value: &Value) -> Option<Option<String>> {
    match value {
        Value::Null => Some(None),
        Value::String(text) => match py_strip(text) {
            "" => Some(None),
            id if is_id(id) => Some(Some(id.to_owned())),
            _ => None,
        },
        _ => None,
    }
}

/// Up to 200 different users in the order given.
fn distribution(value: &Value) -> Option<Vec<String>> {
    let mut people: Vec<String> = Vec::new();
    for entry in value.as_array()? {
        if let Some(person) = person(entry)?
            && !people.contains(&person)
        {
            people.push(person);
        }
    }
    (people.len() <= 200).then_some(people)
}

/// The code of a trade as it is stored, whatever way it was typed.
fn discipline(value: &Value) -> Option<Option<String>> {
    let text = value.as_str().filter(|text| text.is_ascii())?;
    let code = py_strip(text).to_ascii_lowercase().replace(['-', ' '], "_");
    if code.is_empty() {
        return Some(None);
    }
    let known = code.len() <= 50
        && code.starts_with(|c: char| c.is_ascii_lowercase())
        && code.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_');
    known.then_some(Some(code))
}

fn country(value: &Value) -> Option<Option<String>> {
    let code = py_strip(value.as_str()?);
    if code.is_empty() {
        return Some(None);
    }
    (code.len() == 2 && code.bytes().all(|b| b.is_ascii_alphabetic())).then(|| Some(code.to_ascii_uppercase()))
}

/// A name of at most 255 characters, or nothing for a blank one.
fn name(value: &Value) -> Option<Option<String>> {
    stripped(0, 255)(value).map(|text| Some(text).filter(|text| !text.is_empty()))
}

fn number(least: i64, most: i64) -> impl Fn(&Value) -> Option<i32> {
    move |value| whole(least, most)(value).and_then(|number| i32::try_from(number).ok())
}

/// What a submittal may be created with and changed to.
struct Patch {
    title: Option<String>,
    description: Option<Option<String>>,
    spec_section: Option<Option<String>>,
    submittal_type: Option<String>,
    status: Option<String>,
    ball_in_court: Option<Option<String>>,
    current_revision: Option<i32>,
    submitted_by_org: Option<Option<String>>,
    reviewer_id: Option<Option<String>>,
    approver_id: Option<Option<String>>,
    date_submitted: Option<Option<String>>,
    date_required: Option<Option<String>>,
    date_returned: Option<Option<String>>,
    linked_boq_item_ids: Option<Vec<String>>,
    long_lead: Option<bool>,
    linked_drawing_ids: Option<Vec<String>>,
    metadata: Option<Map<String, Value>>,
    discipline: Option<Option<String>>,
    manufacturer: Option<Option<String>>,
    model_reference: Option<Option<String>>,
    country_of_origin: Option<Option<String>>,
    supplier: Option<Option<String>>,
    review_period_days: Option<Option<i32>>,
    required_on_site_date: Option<Option<String>>,
    lead_time_weeks: Option<Option<i32>>,
    distribution_list: Option<Vec<String>>,
}

/// What was sent for a column that takes no null.
fn some<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    field.sent().map(|value| value.ok_or(Stop::Forward("a null where the column takes none"))).transpose()
}

/// What was sent, when a blank text is as good as a null.
fn blank<T>(field: Field<Option<T>>) -> Option<Option<T>> {
    field.sent().map(Option::flatten)
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let ids = |most| list(0, most, stripped(0, usize::MAX));
        Ok(Self {
            title: some(fields.get("title", stripped(1, 500))?)?,
            description: fields.get("description", stripped(0, 5000))?.sent(),
            spec_section: fields.get("spec_section", stripped(0, 100))?.sent(),
            submittal_type: some(fields.get("submittal_type", one_of(&TYPES))?)?,
            status: some(fields.get("status", one_of(&STATUSES))?)?,
            ball_in_court: blank(fields.get("ball_in_court", person)?),
            current_revision: some(fields.get("current_revision", number(1, i64::from(i32::MAX)))?)?,
            submitted_by_org: fields.get("submitted_by_org", stripped(0, 255))?.sent(),
            reviewer_id: fields.get("reviewer_id", stripped(0, 36))?.sent(),
            approver_id: fields.get("approver_id", stripped(0, 36))?.sent(),
            date_submitted: fields.get("date_submitted", day)?.sent(),
            date_required: fields.get("date_required", day)?.sent(),
            date_returned: fields.get("date_returned", day)?.sent(),
            linked_boq_item_ids: some(fields.get("linked_boq_item_ids", ids(usize::MAX))?)?,
            long_lead: some(fields.get("long_lead", flag)?)?,
            linked_drawing_ids: some(fields.get("linked_drawing_ids", ids(500))?)?,
            metadata: some(fields.get("metadata", record)?)?,
            discipline: blank(fields.get("discipline", discipline)?),
            manufacturer: blank(fields.get("manufacturer", name)?),
            model_reference: blank(fields.get("model_reference", name)?),
            country_of_origin: blank(fields.get("country_of_origin", country)?),
            supplier: blank(fields.get("supplier", name)?),
            review_period_days: fields.get("review_period_days", number(0, 365))?.sent(),
            required_on_site_date: fields.get("required_on_site_date", day)?.sent(),
            lead_time_weeks: fields.get("lead_time_weeks", number(0, 260))?.sent(),
            // Python stores an empty list for a null.
            distribution_list: fields.get("distribution_list", distribution)?.sent().map(Option::unwrap_or_default),
        })
    }
}

struct New {
    project: String,
    title: String,
    kind: String,
    rest: Patch,
}

impl Input for New {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        const LEFT_OUT: Stop = Stop::Forward("a submittal without its title or type, which Python refuses");
        let mut rest = Patch::read(ctx, fields)?;
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            title: rest.title.take().ok_or(LEFT_OUT)?,
            kind: rest.submittal_type.take().ok_or(LEFT_OUT)?,
            rest,
        })
    }
}

/// The number at the end of `SUB-007` and of `SUB-007b`, or nothing.
fn ordinal(number: &str) -> Result<Option<u64>, Stop> {
    let last = number.rsplit('-').next().unwrap_or_default();
    let end = last.find(|c: char| !c.is_ascii_digit()).unwrap_or(last.len());
    if last[end..].starts_with(char::is_numeric) {
        return Err(Stop::Forward("a digit of another script"));
    }
    if end == 0 {
        return Ok(None);
    }
    last[..end].parse().map(Some).map_err(|_| Stop::Forward("a number out of range"))
}

/// The next number of the project. Those who create one at the same time wait here.
async fn next_number(change: &mut Change, project: &str) -> Result<String, Stop> {
    sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended('oe-submittal-number:' || $1, 0))")
        .bind(project)
        .execute(change.db())
        .await?;
    let numbers: Vec<String> =
        sqlx::query_scalar("SELECT submittal_number FROM oe_submittals_submittal WHERE project_id = $1")
            .bind(project)
            .fetch_all(change.db())
            .await?;
    let mut last = 0;
    for number in numbers {
        last = last.max(ordinal(&number)?.unwrap_or(0));
    }
    Ok(format!("SUB-{:03}", last.saturating_add(1)))
}

async fn create_submittal(ctx: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let New { project, title, kind, rest } = new;
    let people = rest.distribution_list.unwrap_or_default();
    all_have_access(&ctx, &mut change, &project, people.iter()).await?;
    let status = rest.status.unwrap_or_else(|| "draft".to_owned());
    let reviewer = rest.reviewer_id.flatten();
    let ball = rest.ball_in_court.flatten().unwrap_or_else(|| match &reviewer {
        Some(reviewer) if status == "submitted" && !reviewer.is_empty() => reviewer.clone(),
        _ => user.id.clone(),
    });
    let mut metadata = rest.metadata.unwrap_or_default();
    if let Some(description) = rest.description.flatten().filter(|text| !text.is_empty()) {
        metadata.insert("description".to_owned(), description.into());
    }
    let metadata = Value::Object(metadata);
    let number = next_number(&mut change, &project).await?;
    let submittal = new_id();
    sqlx::query(
        "INSERT INTO oe_submittals_submittal (id, created_at, updated_at, project_id, submittal_number, title, \
         spec_section, submittal_type, status, ball_in_court, current_revision, submitted_by_org, reviewer_id, \
         approver_id, date_submitted, date_required, date_returned, linked_boq_item_ids, discipline, manufacturer, \
         model_reference, country_of_origin, supplier, review_period_days, required_on_site_date, long_lead, \
         lead_time_weeks, linked_drawing_ids, distribution_list, review_history, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16::text::json, $17, $18, \
         $19, $20, $21, $22, $23, $24, $25, $26::text::json, $27::text::json, '[]', $28, $29::text::json \
         FROM clock_timestamp() t",
    )
    .bind(&submittal)
    .bind(&project)
    .bind(&number)
    .bind(title)
    .bind(rest.spec_section.flatten())
    .bind(kind)
    .bind(status)
    .bind(ball)
    .bind(rest.current_revision.unwrap_or(1))
    .bind(rest.submitted_by_org.flatten())
    .bind(reviewer)
    .bind(rest.approver_id.flatten())
    .bind(rest.date_submitted.flatten())
    .bind(rest.date_required.flatten())
    .bind(rest.date_returned.flatten())
    .bind(dumps(&json!(rest.linked_boq_item_ids.unwrap_or_default())))
    .bind(rest.discipline.flatten())
    .bind(rest.manufacturer.flatten())
    .bind(rest.model_reference.flatten())
    .bind(rest.country_of_origin.flatten())
    .bind(rest.supplier.flatten())
    .bind(rest.review_period_days.flatten())
    .bind(rest.required_on_site_date.flatten())
    .bind(rest.long_lead.unwrap_or(false))
    .bind(rest.lead_time_weeks.flatten())
    .bind(dumps(&json!(rest.linked_drawing_ids.unwrap_or_default())))
    .bind(dumps(&json!(people)))
    .bind(&user.id)
    .bind(dumps(&metadata))
    .execute(change.db())
    .await?;
    let row = read(&mut change, &submittal).await?;
    let reply = answer(&ctx, row).await?.ordered_as(&metadata)?.created();
    let data = json!({"project_id": project, "submittal_id": submittal, "submittal_number": number});
    let events = Events::Send(vec![event("submittal.created", &submittal, data)]);
    Ok(change.done(reply, History::Silent("Python writes no history for a new submittal"), events))
}

/// Whether a plain change may move the status. Python words the refusals.
fn may_move(from: &str, to: &str) -> bool {
    from == to || matches!((from, to), ("submitted", "under_review") | ("revise_and_resubmit" | "rejected", "draft"))
}

/// The metadata after a change, when it touches them. The description is kept there too.
fn noted(old: &Record, sent: Option<Map<String, Value>>, text: Option<Option<String>>) -> Result<Option<String>, Stop> {
    if sent.is_none() && text.is_none() {
        return Ok(None);
    }
    let kept = dumps(&Value::Object(old.clone()));
    let mut after = merged(&kept, sent.unwrap_or_default())?;
    if let Some(text) = text {
        let mut metadata: Map<String, Value> =
            serde_json::from_str(&after).map_err(|_| Stop::Forward("a stored record of another shape"))?;
        match text.filter(|text| !text.is_empty()) {
            Some(text) => drop(metadata.insert("description".to_owned(), text.into())),
            None => drop(metadata.shift_remove("description")),
        }
        after = dumps(&Value::Object(metadata));
    }
    Ok(Some(after))
}

async fn update_submittal(ctx: Ctx, user: Principal, new: Patch, mut change: Change) -> Result<Written, Stop> {
    let submittal = ctx.id("submittal_id")?;
    let old = opened(&ctx, &user, &mut change, submittal).await?;
    if old.status == "closed" {
        return Err(Stop::Forward("a closed submittal, which Python says"));
    }
    all_have_access(&ctx, &mut change, &old.project_id.0, new.distribution_list.iter().flatten()).await?;
    if new.status.as_deref().is_some_and(|to| !may_move(&old.status, to)) {
        return Err(Stop::Forward("a status a plain change cannot give, which Python says"));
    }
    let metadata = noted(&old.metadata.0, new.metadata, new.description)?;

    let mut update = Update::new("oe_submittals_submittal");
    macro_rules! put {
        ($($field:ident),+) => {$(
            if let Some(value) = new.$field {
                update.put(stringify!($field), value, "");
            }
        )+};
    }
    macro_rules! put_ids {
        ($($field:ident),+) => {$(
            if let Some(value) = new.$field {
                update.put(stringify!($field), dumps(&json!(value)), "::text::json");
            }
        )+};
    }
    put!(title, spec_section, submittal_type, status, ball_in_court, current_revision, submitted_by_org);
    put!(reviewer_id, approver_id, date_submitted, date_required, date_returned, long_lead, discipline);
    put!(manufacturer, model_reference, country_of_origin, supplier, review_period_days, required_on_site_date);
    put!(lead_time_weeks);
    put_ids!(linked_boq_item_ids, linked_drawing_ids, distribution_list);
    if let Some(metadata) = metadata {
        update.put("metadata", metadata, "::text::json");
    }
    let silent = History::Silent("Python writes no history for a plain change");
    if !update.changes() {
        let reply = answer(&ctx, old).await?;
        return Ok(change.done(reply, silent, Events::Silent("nothing was sent")));
    }
    update.run(submittal, change.db()).await?;
    let row = read(&mut change, submittal).await?;
    let data = json!({
        "project_id": row.project_id.0,
        "submittal_id": submittal,
        "submittal_number": row.submittal_number,
    });
    let reply = answer(&ctx, row).await?;
    Ok(change.done(reply, silent, Events::Send(vec![event("submittal.updated", submittal, data)])))
}

async fn delete_submittal(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let submittal = ctx.id("submittal_id")?;
    let row = opened(&ctx, &user, &mut change, submittal).await?;
    if matches!(row.status.as_str(), "approved" | "approved_as_noted" | "closed") {
        let detail =
            format!("Cannot delete a submittal in status '{}': it is the approval record and is kept.", row.status);
        return Err(Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    sqlx::query("DELETE FROM oe_submittals_submittal WHERE id = $1").bind(submittal).execute(change.db()).await?;
    let data = json!({"project_id": row.project_id.0, "submittal_id": submittal});
    let events = Events::Send(vec![event("submittal.deleted", submittal, data)]);
    Ok(change.done(Reply::nothing(), History::Silent("Python writes no history for a deleted submittal"), events))
}

/// A row of the history about a new status.
struct Step<'a> {
    submittal: &'a Submittal,
    to: &'a str,
    reason: String,
    metadata: Value,
    before: Value,
    after: Value,
}

impl Step<'_> {
    fn entry(self) -> Entry {
        let row = Activity {
            entity_type: "submittal",
            entity_id: self.submittal.id.0.clone(),
            action: "status_changed",
            module: Some("submittals"),
            metadata: self.metadata.as_object().cloned().unwrap_or_default(),
        };
        Entry {
            from: Some(self.submittal.status.clone()),
            to: Some(self.to.to_owned()),
            reason: Some(self.reason),
            parent: Some(("project", self.submittal.project_id.0.clone())),
            before: Some(self.before),
            after: Some(self.after),
            ..Entry::of(row)
        }
    }
}

/// Send a draft or a returned submittal to its reviewer.
async fn submit(ctx: &Ctx, change: &mut Change, old: &Submittal) -> Result<(History, Event), Stop> {
    let submittal = old.id.0.as_str();
    let project = old.project_id.0.as_str();
    let people = old.ball_in_court.iter().chain(&old.distribution_list.0);
    all_have_access(ctx, change, project, people).await?;
    // Python names who created it as the one who submits it.
    let author = old.created_by.clone().filter(|author| !author.is_empty());
    let author = author.ok_or(Stop::Forward("a submittal nobody has created"))?;
    let reviewer = old.reviewer_id.clone().map(guid).transpose()?;

    let mut update = Update::new("oe_submittals_submittal");
    update.put("status", "submitted", "");
    update.put("date_submitted", today(), "");
    update.put("date_returned", None::<String>, "");
    let returned = old.status == "revise_and_resubmit"
        || matches!(old.review_outcome.as_deref(), Some("revise_and_resubmit" | "rejected"));
    let revision = if returned || old.current_revision == 0 { old.current_revision + 1 } else { old.current_revision };
    if revision != old.current_revision {
        update.put("current_revision", revision, "");
    }
    if returned {
        update.put("review_outcome", None::<String>, "");
        update.put("review_code", None::<String>, "");
    }
    if let Some(reviewer) = &reviewer {
        update.put("ball_in_court", reviewer.clone(), "");
    }
    update.run(submittal, change.db()).await?;

    let step = Step {
        submittal: old,
        to: "submitted",
        reason: "Submittal submitted via submit_submittal()".to_owned(),
        metadata: json!({"submittal_number": old.submittal_number, "revision": revision}),
        before: json!({"status": old.status, "revision": old.current_revision}),
        after: json!({"status": "submitted", "revision": revision}),
    };
    let entry = Entry { actor: Some(author.clone()), ..step.entry() };
    let data = json!({
        "project_id": project,
        "submittal_id": submittal,
        "submittal_number": old.submittal_number,
        "title": old.title,
        "current_revision": revision,
        "reviewer_id": reviewer,
        "submitted_by": author,
    });
    Ok((History::Full(Box::new(entry)), event("submittal.submitted", submittal, data)))
}

async fn submit_submittal(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let submittal = ctx.id("submittal_id")?;
    let old = opened(&ctx, &user, &mut change, submittal).await?;
    if !matches!(old.status.as_str(), "draft" | "revise_and_resubmit") {
        return Err(Stop::Forward("a submittal that is under way, which Python says"));
    }
    let (history, sent) = submit(&ctx, &mut change, &old).await?;
    let row = read(&mut change, submittal).await?;
    let reply = answer(&ctx, row).await?;
    Ok(change.done(reply, history, Events::Send(vec![sent])))
}

struct Review {
    status: String,
    notes: Option<String>,
    code: Option<String>,
    resubmit_for_record: bool,
}

impl Input for Review {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            status: fields.get("status", one_of(&DECISIONS.map(|(decision, _)| decision)))?.required()?,
            notes: fields.get("notes", text(0, 5000))?.optional(),
            code: fields.get("code", text(0, 20))?.optional(),
            resubmit_for_record: fields.get("resubmit_for_record", flag)?.or(false)?,
        })
    }
}

impl Review {
    /// The entry of the history of reviews, `history_entry`.
    fn entry(&self, old: &Submittal, mark: &str, day: &str, reviewer: &str, notes: Option<&str>) -> Value {
        let submitted = old.date_submitted.as_deref().filter(|day| !day.is_empty());
        json!({
            "revision": old.current_revision,
            "outcome": self.status,
            "code": mark,
            "date_submitted": submitted.map(|day| day.chars().take(10).collect::<String>()),
            "date_returned": day,
            "reviewer_id": reviewer,
            "notes": notes,
            "resubmit_for_record": self.resubmit_for_record && self.status == "approved_as_noted",
        })
    }
}

async fn review_submittal(ctx: Ctx, user: Principal, review: Review, mut change: Change) -> Result<Written, Stop> {
    permissions::manager(&user.role, ctx.language)?;
    if !ctx.holds(&user, "submittals.update")? {
        return Err(Stop::Forward("Python words this refusal"));
    }
    let submittal = ctx.id("submittal_id")?;
    let old = opened(&ctx, &user, &mut change, submittal).await?;
    if !matches!(old.status.as_str(), "submitted" | "under_review") {
        return Err(Stop::Forward("a submittal that is not under review, which Python says"));
    }
    let to = review.status.as_str();
    let returned = matches!(to, "revise_and_resubmit" | "rejected");
    let ball = if returned { old.created_by.clone() } else { Some(user.id.clone()) };
    let notes = review.notes.as_deref().map(py_strip).filter(|notes| !notes.is_empty());
    let letter = DECISIONS.iter().find(|(decision, _)| *decision == to).map_or("", |(_, letter)| letter);
    let mark = review.code.as_deref().map(py_strip).filter(|code| !code.is_empty()).unwrap_or(letter);
    let day = today();
    let mut reviews: Vec<Value> = old.review_history.0.iter().filter(|entry| entry.is_object()).cloned().collect();
    reviews.push(review.entry(&old, mark, &day, &user.id, notes));

    let mut update = Update::new("oe_submittals_submittal");
    update.put("status", to, "");
    update.put("reviewer_id", user.id.as_str(), "");
    update.put("date_returned", day.as_str(), "");
    update.put("ball_in_court", ball.clone(), "");
    update.put("review_outcome", to, "");
    update.put("review_code", mark, "");
    update.put("review_history", dumps(&Value::Array(reviews)), "::text::json");
    if let Some(notes) = notes {
        let mut metadata = old.metadata.0.clone();
        metadata.insert("review_notes".to_owned(), notes.into());
        update.put("metadata", dumps(&Value::Object(metadata)), "::text::json");
    }
    update.run(submittal, change.db()).await?;
    let row = read(&mut change, submittal).await?;

    let ball = ball.filter(|ball| !ball.is_empty());
    let author = old.created_by.clone().filter(|author| !author.is_empty());
    let step = Step {
        submittal: &old,
        to,
        reason: match notes {
            Some(notes) => format!("Submittal reviewed: decision={to} - {notes}"),
            None => format!("Submittal reviewed: decision={to}"),
        },
        metadata: json!({"reviewer_id": user.id, "review_notes": notes}),
        before: json!({"status": old.status}),
        after: json!({"status": to, "ball_in_court": ball}),
    };
    let history = History::Full(Box::new(step.entry()));
    let project = &old.project_id.0;
    let data = json!({
        "project_id": project,
        "submittal_id": submittal,
        "title": old.title,
        "decision": to,
        "reviewer_id": user.id,
        "ball_in_court": ball,
        "submitted_by": author,
    });
    let mut events = vec![event("submittal.reviewed", submittal, data)];
    if returned {
        let name = if to == "rejected" { "submittal.rejected" } else { "submittal.revise_resubmit" };
        let data = json!({
            "project_id": project,
            "submittal_id": submittal,
            "submittal_number": old.submittal_number,
            "title": old.title,
            "reviewer_id": user.id,
            "submitted_by": author,
            "reason": notes.unwrap_or_default(),
        });
        events.push(event(name, submittal, data));
    }
    let reply = answer(&ctx, row).await?;
    Ok(change.done(reply, history, Events::Send(events)))
}

struct Route {
    route: String,
}

impl Input for Route {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self { route: fields.get("route_id", id)?.required()? })
    }
}

async fn start_submittal_approval(ctx: Ctx, user: Principal, body: Route, mut change: Change) -> Result<Written, Stop> {
    if !ctx.holds(&user, "approval_routes.write")? {
        return Err(Stop::Forward("a second permission, which Python asks for"));
    }
    let submittal = ctx.id("submittal_id")?;
    let old = opened(&ctx, &user, &mut change, submittal).await?;
    if !matches!(old.status.as_str(), "draft" | "submitted" | "under_review" | "revise_and_resubmit") {
        return Err(Stop::Forward("a submittal that is decided, which Python says"));
    }
    let (started, begun, event) = approval::start(&mut change, &user, &body.route, "submittal", submittal).await?;
    let mut history = vec![begun];
    let mut events = vec![event];
    if matches!(old.status.as_str(), "draft" | "revise_and_resubmit") {
        let (step, sent) = submit(&ctx, &mut change, &old).await?;
        history.push(step);
        events.push(sent);
    }
    let mut metadata = old.metadata.0;
    metadata.insert("approval_instance_id".to_owned(), started.id.clone().into());
    let mut update = Update::new("oe_submittals_submittal");
    update.put("metadata", dumps(&Value::Object(metadata)), "::text::json");
    update.run(submittal, change.db()).await?;
    let reply = Reply::json(&started)?.created();
    Ok(change.done(reply, History::Several(history), Events::Send(events)))
}

#[cfg(test)]
mod tests {
    use super::{country, discipline, distribution, may_move, ordinal};
    use serde_json::json;

    #[test]
    fn numbers_already_given() {
        for (number, wanted) in
            [("SUB-007", Some(7)), ("SUB-007b", Some(7)), ("SUB-007-R2", None), ("B-12", Some(12)), ("", None)]
        {
            assert_eq!(ordinal(number).unwrap(), wanted, "{number}");
        }
        assert!(ordinal("SUB-1\u{b2}").is_err());
    }

    #[test]
    fn codes_as_they_are_typed() {
        assert_eq!(discipline(&json!(" Fire-Safety 2 ")), Some(Some("fire_safety_2".to_owned())));
        assert_eq!((discipline(&json!(" ")), discipline(&json!("2x"))), (Some(None), None));
        assert_eq!(country(&json!(" tr ")), Some(Some("TR".to_owned())));
        assert_eq!((country(&json!("")), country(&json!("TUR"))), (Some(None), None));
    }

    #[test]
    fn everybody_receives_it_once() {
        let (a, b) = ("7c2e0000-0000-4000-8007-000000000001", "7c2e0000-0000-4000-8007-000000000002");
        assert_eq!(distribution(&json!([b, a, " ", null, b])), Some(vec![b.to_owned(), a.to_owned()]));
        assert!(distribution(&json!(["Ada"])).is_none() && distribution(&json!(a)).is_none());
    }

    #[test]
    fn decisions_have_routes_of_their_own() {
        assert!(may_move("draft", "draft") && may_move("rejected", "draft") && may_move("submitted", "under_review"));
        assert!(
            !may_move("draft", "submitted") && !may_move("submitted", "approved") && !may_move("rejected", "closed")
        );
    }
}
