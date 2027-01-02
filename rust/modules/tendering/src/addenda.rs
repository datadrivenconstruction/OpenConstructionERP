//! Addenda, questions of bidders and the removal of a package, with what they publish.
//! Whatever goes to bidders by mail stays with Python.

use http::StatusCode;
use oe_core::{
    Activity, Change, Ctx, Event, Events, History, Principal, Reply, Stop, Written,
    body::{self, Fields, Input, id, stripped},
    json::{dumps, truthy},
    new_id,
    notice::{Notice, tell},
    stored::failed,
};
use serde::Deserialize;
use serde_json::{Map, Value, json};
use sqlx::PgConnection;
use time::{Duration, OffsetDateTime};

use crate::{
    mirror,
    packages::{self, Asked, closing_day, object},
    write::{Held, held, refused},
};

type Meta = Map<String, Value>;

fn event(name: &'static str, package: &str, data: Value) -> Event {
    Event { name, source_module: "oe_tendering", object: format!("tender_package:{package}"), data }
}

fn logged(package: &str, action: &'static str, metadata: Value) -> Activity {
    let metadata = metadata.as_object().cloned().unwrap_or_default();
    Activity {
        entity_type: "tender_package",
        entity_id: package.to_owned(),
        action,
        module: Some("tendering"),
        metadata,
    }
}

/// `datetime.now(UTC).isoformat()`
async fn now(change: &mut Change) -> Result<String, Stop> {
    Ok(change.now().await?.replace('Z', "+00:00"))
}

pub(crate) fn records(meta: &Meta, name: &str) -> Vec<Meta> {
    meta.get(name).and_then(Value::as_array).into_iter().flatten().filter_map(Value::as_object).cloned().collect()
}

/// `int(a.get(name, 0))` of a number we wrote ourselves.
fn number(record: &Meta, name: &str) -> Result<i64, Stop> {
    match record.get(name) {
        None => Ok(0),
        Some(value) => value.as_i64().ok_or(Stop::Forward("a revision number of another shape")),
    }
}

async fn keep(db: &mut PgConnection, package: &str, meta: &Meta, deadline: Option<&str>) -> Result<(), Stop> {
    sqlx::query(
        "UPDATE oe_tendering_package SET metadata = $2::text::json, deadline = coalesce($3, deadline), \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(package)
    .bind(dumps(&Value::Object(meta.clone())))
    .bind(deadline)
    .execute(db)
    .await?;
    Ok(())
}

/// The invited firms a published addendum still waits for.
fn pending(meta: &Meta, entry: &Meta) -> Result<Vec<String>, Stop> {
    if !entry.get("published_at").is_some_and(truthy) {
        return Ok(Vec::new());
    }
    let acknowledged = records(entry, "acknowledged_by");
    let mut waiting = Vec::new();
    for recipient in sent_to(meta) {
        let id = recipient.get("id").filter(|id| truthy(id));
        let Some(id) = id else { continue };
        let id = id.as_str().ok_or(Stop::Forward("a recipient of another shape"))?;
        if !acknowledged.iter().any(|one| one.get("bidder_id").and_then(Value::as_str) == Some(id)) {
            waiting.push(id.to_owned());
        }
    }
    Ok(waiting)
}

fn sent_to(meta: &Meta) -> Vec<Meta> {
    let mut recipients = records(meta, "recipients");
    recipients.retain(|one| one.get("status").and_then(Value::as_str) == Some("sent"));
    recipients
}

/// `_addendum_to_response` of an addendum in the shape both servers write.
pub(crate) fn shown(package: &str, entry: &Meta, meta: &Meta) -> Result<Value, Stop> {
    let text = |name: &str| entry.get(name).cloned().unwrap_or(Value::Null);
    let list = |name: &str| Value::Array(records(entry, name).into_iter().map(Value::Object).collect());
    let acknowledged = records(entry, "acknowledged_by");
    if acknowledged.iter().any(|one| !one.contains_key("user_id") || one.len() != 3) {
        return Err(Stop::Forward("an acknowledgement of another shape"));
    }
    // The stored order of the keys is not the order Python answers in.
    let acknowledged = acknowledged.iter().map(|one| {
        json!({
            "bidder_id": one.get("bidder_id"),
            "acknowledged_at": one.get("acknowledged_at"),
            "user_id": one.get("user_id"),
        })
    });
    Ok(json!({
        "id": text("id"),
        "package_id": package,
        "revision_no": number(entry, "revision_no")?,
        "title": text("title"),
        "body": text("body"),
        "published_at": text("published_at"),
        "published_by_user_id": text("published_by_user_id"),
        "acknowledged_by": acknowledged.collect::<Vec<_>>(),
        "created_at": text("created_at"),
        "updated_at": text("updated_at"),
        "document_changes": list("document_changes"),
        "boq_changes": list("boq_changes"),
        "boq_revision_no": text("boq_revision_no"),
        "previous_deadline": text("previous_deadline"),
        "new_deadline": text("new_deadline"),
        "source_clarification_id": text("source_clarification_id"),
        "notified": list("notified"),
        "pending_recipient_ids": pending(meta, entry)?,
    }))
}

// ── A new addendum ──

pub(crate) struct Addendum {
    title: String,
    body: Option<String>,
    documents: Vec<Value>,
    lines: Vec<Value>,
    deadline: Option<String>,
    question: Option<String>,
}

fn document(value: &Value) -> Option<Value> {
    let fields = Fields::of(value)?;
    let text = |name: &str, most: usize| Some(fields.get(name, stripped(0, most)).ok()?.optional());
    let filled = |name: &str, most: usize| fields.get(name, stripped(0, most)).ok()?.or(String::new()).ok();
    Some(json!({
        "document_id": fields.get("document_id", id).ok()?.optional(),
        "drawing_number": text("drawing_number", 120)?,
        "title": filled("title", 255)?,
        "revision": text("revision", 40)?,
        "note": filled("note", 1000)?,
    }))
}

fn line(value: &Value) -> Option<Value> {
    let fields = Fields::of(value)?;
    let text = |name: &str, most: usize| Some(fields.get(name, stripped(0, most)).ok()?.optional());
    let filled = |name: &str, most: usize| fields.get(name, stripped(0, most)).ok()?.or(String::new()).ok();
    Some(json!({
        "op": fields.get("op", body::one_of(&["add", "change", "delete"])).ok()?.required().ok()?,
        "position_id": text("position_id", 64)?,
        "ordinal": filled("ordinal", 60)?,
        "description": filled("description", 2000)?,
        "unit": filled("unit", 30)?,
        "quantity_before": text("quantity_before", 40)?,
        "quantity_after": text("quantity_after", 40)?,
        "description_before": text("description_before", 2000)?,
    }))
}

impl Input for Addendum {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            title: fields.get("title", stripped(1, 200))?.required()?,
            body: fields.get("body", stripped(0, 10_000))?.optional(),
            documents: fields.get("document_changes", body::list(0, 200, document))?.or(Vec::new())?,
            lines: fields.get("boq_changes", body::list(0, 2000, line))?.or(Vec::new())?,
            deadline: fields.get("new_deadline", stripped(0, 100))?.optional().filter(|text| !text.is_empty()),
            question: fields.get("source_clarification_id", id)?.optional(),
        })
    }
}

/// Append a draft: the answer and its event.
async fn draft(change: &mut Change, package: &Held, new: Addendum) -> Result<(Value, Event), Stop> {
    let mut meta = object(&package.metadata)?;
    let mut addenda = records(&meta, "addenda");
    let mut last = 0;
    for (at, one) in addenda.iter().enumerate() {
        let number = number(one, "revision_no")?;
        last = if at == 0 { number } else { last.max(number) };
    }
    if new.deadline.is_some() && closing_day(new.deadline.as_deref())?.is_none() {
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "new_deadline is not a date"));
    }
    let now = now(change).await?;
    let entry = json!({
        "id": new_id(),
        "revision_no": last + 1,
        "title": new.title,
        "body": new.body,
        "published_at": null,
        "published_by_user_id": null,
        "acknowledged_by": [],
        "created_at": now,
        "updated_at": now,
        "document_changes": new.documents,
        "boq_changes": new.lines,
        "new_deadline": new.deadline,
        "source_clarification_id": new.question,
    });
    let entry = entry.as_object().cloned().unwrap_or_default();
    addenda.push(entry.clone());
    meta.insert("addenda".into(), addenda.into_iter().map(Value::Object).collect());
    keep(change.db(), &package.id, &meta, None).await?;
    let data = json!({"package_id": package.id, "addendum_id": entry["id"], "revision_no": last + 1});
    Ok((shown(&package.id, &entry, &meta)?, event("tendering.addendum.created", &package.id, data)))
}

pub(crate) async fn create(ctx: Ctx, user: Principal, new: Addendum, mut change: Change) -> Result<Written, Stop> {
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    let (entry, event) = draft(&mut change, &package, new).await?;
    mirror::refresh(change.db(), &package.id).await?;
    let history = History::Silent("Python logs an addendum when it is published");
    Ok(change.done(Reply::json(&entry)?.created(), history, Events::Send(vec![event])))
}

/// Turn an answer into a draft, so that it binds the bidders.
pub(crate) async fn promote(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    let question = question_of(&ctx, &mut change, &package.id).await?;
    if question.answer.is_empty() {
        return Err(refused(StatusCode::CONFLICT, "Answer the question before promoting it"));
    }
    if question.addendum_id.as_deref().is_some_and(|id| !id.is_empty()) {
        return Err(refused(StatusCode::CONFLICT, "Already promoted into an addendum"));
    }
    let head: String = question.question.chars().take(180).collect();
    let (title, body) =
        (format!("Q{}: {head}", question.number), format!("{}\n\n{}", question.question, question.answer));
    // The model of an addendum trims both texts and limits the longer one.
    if body.chars().count() > 10_000 {
        return Err(Stop::Forward("a question and answer longer than an addendum"));
    }
    let new = Addendum {
        title: oe_core::text::py_strip(&title).to_owned(),
        body: Some(oe_core::text::py_strip(&body).to_owned()),
        documents: Vec::new(),
        lines: Vec::new(),
        deadline: None,
        question: Some(question.id.clone()),
    };
    let (entry, event) = draft(&mut change, &package, new).await?;
    sqlx::query("UPDATE oe_tendering_clarification SET addendum_id = $2, updated_at = clock_timestamp() WHERE id = $1")
        .bind(&question.id)
        .bind(entry["id"].as_str())
        .execute(change.db())
        .await?;
    mirror::refresh(change.db(), &package.id).await?;
    let history = History::Silent("Python logs an addendum when it is published");
    Ok(change.done(Reply::json(&entry)?.created(), history, Events::Send(vec![event])))
}

// ── Publication ──

/// The next revision of the bill, and the scope that follows the changed lines.
fn revise(meta: &mut Meta, entry: &mut Meta, now: &str) -> Result<(), Stop> {
    let changes = records(entry, "boq_changes");
    let revision = number(meta, "boq_revision_no")? + 1;
    let mut revisions = records(meta, "boq_revisions");
    let added = json!({
        "revision_no": revision,
        "addendum_id": entry.get("id"),
        "addendum_revision_no": entry.get("revision_no"),
        "changes": entry.get("boq_changes"),
        "created_at": now,
    });
    revisions.extend(added.as_object().cloned());
    meta.insert("boq_revisions".into(), revisions.into_iter().map(Value::Object).collect());
    meta.insert("boq_revision_no".into(), revision.into());
    entry.insert("boq_revision_no".into(), revision.into());
    let Some(Value::Array(scope)) = meta.get_mut("scope_position_ids") else { return Ok(()) };
    if !scope.iter().all(Value::is_string) {
        return Err(Stop::Forward("a scope of another shape"));
    }
    for change in &changes {
        let Some(position) = change.get("position_id").and_then(Value::as_str).filter(|id| !id.is_empty()) else {
            continue;
        };
        let at = scope.iter().position(|one| one.as_str() == Some(position));
        match (change.get("op").and_then(Value::as_str), at) {
            (Some("add"), None) => scope.push(position.into()),
            (Some("delete"), Some(at)) => drop(scope.remove(at)),
            _ => {}
        }
    }
    Ok(())
}

/// What Python knows of a country's tender practice, of which only this is needed.
#[derive(Deserialize)]
struct Practice {
    bid_validity_days: Option<i64>,
}

#[derive(Deserialize)]
struct Practices {
    #[serde(rename = "DEFAULT")]
    usual: Practice,
    #[serde(default)]
    countries: std::collections::HashMap<String, Practice>,
}

/// `rules_for(...).bid_validity_days`
fn validity(ctx: &Ctx, country: Option<&str>, meta: &Meta) -> Result<i64, Stop> {
    let own = meta.get("tender_rules").and_then(|rules| rules.get("bid_validity_days")).filter(|days| !days.is_null());
    if let Some(days) = own {
        return days.as_i64().ok_or(Stop::Forward("a validity of another shape"));
    }
    let practices = ctx.registry::<Practices>("core/country_data/tender_clarification.json")?;
    let country = oe_core::text::py_strip(country.unwrap_or_default()).to_uppercase();
    let of_country = practices.countries.get(&country).and_then(|row| row.bid_validity_days);
    of_country.or(practices.usual.bid_validity_days).ok_or(Stop::Forward("a table of another shape"))
}

/// Tell the owner of the project, as every publication does.
async fn tell_owner(
    db: &mut PgConnection,
    owner: Option<&str>,
    package: &Held,
    (title, body): (&str, &str),
    number: String,
) -> Result<Option<Event>, Stop> {
    let Some(owner) = owner else { return Ok(None) };
    let words = Meta::from_iter([("package".to_owned(), json!(package.name)), ("number".to_owned(), json!(number))]);
    let link = Some(format!("/tendering?package={}", package.id));
    let notice = Notice { kind: "info", about: ("tender_package", &package.id), title, body, words, link };
    tell(db, owner, notice).await.map(Some)
}

/// Mail goes to every firm that was sent the package, and mail is for Python to send.
fn nobody_to_mail(meta: &Meta) -> Result<(), Stop> {
    let mailed = |one: &Meta| one.get("email").is_some_and(|email| email.as_str() != Some(""));
    if sent_to(meta).iter().any(mailed) {
        return Err(Stop::Forward("a publication that goes to bidders by mail"));
    }
    Ok(())
}

/// The package that carries an addendum the caller may see, and where in it.
async fn carrier(ctx: &Ctx, user: &Principal, change: &mut Change) -> Result<(Held, Meta, Vec<Meta>, usize), Stop> {
    let wanted = ctx.word("addendum_id")?;
    // The text narrows the packages down, the parsed record decides.
    let holding: Vec<String> =
        sqlx::query_scalar("SELECT id FROM oe_tendering_package WHERE strpos(metadata::text, $1) > 0 ORDER BY id")
            .bind(dumps(&json!(wanted)))
            .fetch_all(change.db())
            .await?;
    let mut found = None;
    for id in holding {
        let package = match held(ctx, user, change, &id).await {
            Err(Stop::Refuse(_)) => continue,
            package => package?,
        };
        let meta = object(&package.metadata)?;
        let addenda = records(&meta, "addenda");
        let at = addenda.iter().position(|one| one.get("id").and_then(Value::as_str) == Some(wanted));
        if let Some(at) = at {
            if found.is_some() {
                return Err(Stop::Forward("an addendum two packages carry"));
            }
            found = Some((package, meta, addenda, at));
        }
    }
    found.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Addendum not found"))
}

pub(crate) async fn publish(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let wanted = ctx.word("addendum_id")?;
    let (package, mut meta, mut addenda, at) = carrier(&ctx, &user, &mut change).await?;
    let mut entry = addenda[at].clone();
    if entry.get("published_at").is_some_and(truthy) {
        return Err(refused(StatusCode::CONFLICT, "Addendum is already published"));
    }
    nobody_to_mail(&meta)?;
    let now = now(&mut change).await?;
    entry.insert("published_at".into(), now.as_str().into());
    entry.insert("published_by_user_id".into(), user.id.as_str().into());
    entry.insert("updated_at".into(), now.as_str().into());
    if entry.get("boq_changes").is_some_and(truthy) {
        revise(&mut meta, &mut entry, &now)?;
    }
    let deadline = entry.get("new_deadline").filter(|text| truthy(text)).cloned();
    let deadline =
        deadline.map(|text| text.as_str().map(str::to_owned).ok_or(Stop::Forward("a deadline of another shape")));
    let deadline = deadline.transpose()?;
    if deadline.is_some() {
        entry.insert("previous_deadline".into(), json!(package.deadline));
    }
    let revision = number(&entry, "revision_no")?;
    let (owner, country): (Option<String>, Option<String>) =
        sqlx::query_as("SELECT owner_id, country_code FROM oe_projects_project WHERE id = $1")
            .bind(&package.project_id)
            .fetch_one(change.db())
            .await?;
    addenda[at] = entry.clone();
    meta.insert("addenda".into(), addenda.iter().cloned().map(Value::Object).collect());
    // Python keeps the package before anybody is told, and once more with who was.
    keep(change.db(), &package.id, &meta, deadline.as_deref()).await?;
    mirror::refresh(change.db(), &package.id).await?;
    let words = ("notification.tender_addendum_title", "notification.tender_addendum_body");
    let told = tell_owner(change.db(), owner.as_deref(), &package, words, revision.to_string()).await?;
    entry.insert("notified".into(), json!([]));
    addenda[at] = entry.clone();
    meta.insert("addenda".into(), addenda.into_iter().map(Value::Object).collect());
    keep(change.db(), &package.id, &meta, None).await?;
    mirror::refresh(change.db(), &package.id).await?;

    let of = |name: &str| entry.get(name).cloned().unwrap_or(Value::Null);
    let mut sent: Vec<Event> = told.into_iter().collect();
    let data = json!({
        "package_id": package.id,
        "addendum_id": wanted,
        "revision_no": revision,
        "boq_revision_no": of("boq_revision_no"),
    });
    sent.push(event("tendering.addendum.published", &package.id, data));
    if truthy(&of("boq_revision_no")) {
        let data = json!({"package_id": package.id, "boq_revision_no": of("boq_revision_no")});
        sent.push(event("tendering.boq.revised", &package.id, data));
    }
    if let Some(deadline) = &deadline {
        let days = validity(&ctx, country.as_deref(), &meta)?;
        let until = match closing_day(Some(deadline))? {
            Some(day) => Some(day.checked_add(Duration::days(days)).ok_or(Stop::Forward("a date out of range"))?),
            None => None,
        };
        let data = json!({
            "package_id": package.id,
            "previous_deadline": package.deadline,
            "new_deadline": deadline,
            "bid_validity_until": until.map(|day| day.to_string()),
        });
        sent.push(event("tendering.deadline.extended", &package.id, data));
    }
    let details = json!({
        "addendum_id": of("id"),
        "revision_no": revision,
        "boq_revision_no": of("boq_revision_no"),
        "new_deadline": of("new_deadline"),
        "previous_deadline": of("previous_deadline"),
    });
    let history = History::Rows(vec![logged(&package.id, "addendum_published", details)]);
    let reply = Reply::json(&shown(&package.id, &entry, &meta)?)?;
    Ok(change.done(reply, history, Events::Send(sent)))
}

// ── Acknowledgement ──

pub(crate) struct Acknowledgement(String);

impl Input for Acknowledgement {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("bidder_id", stripped(1, 100))?.required()?))
    }
}

pub(crate) async fn acknowledge(
    ctx: Ctx,
    user: Principal,
    new: Acknowledgement,
    mut change: Change,
) -> Result<Written, Stop> {
    let wanted = ctx.word("addendum_id")?;
    let (package, mut meta, mut addenda, at) = carrier(&ctx, &user, &mut change).await?;
    let mut entry = addenda[at].clone();
    if !entry.get("published_at").is_some_and(truthy) {
        return Err(refused(StatusCode::CONFLICT, "Cannot acknowledge a draft addendum; publish it first"));
    }
    let mut acknowledged = records(&entry, "acknowledged_by");
    if acknowledged.iter().any(|one| !one.get("bidder_id").is_some_and(Value::is_string)) {
        return Err(Stop::Forward("an acknowledgement of another shape"));
    }
    let now = now(&mut change).await?;
    if !acknowledged.iter().any(|one| one.get("bidder_id").and_then(Value::as_str) == Some(new.0.as_str())) {
        let added = json!({"bidder_id": new.0, "acknowledged_at": now, "user_id": user.id});
        acknowledged.extend(added.as_object().cloned());
    }
    entry.insert("acknowledged_by".into(), acknowledged.into_iter().map(Value::Object).collect());
    entry.insert("updated_at".into(), now.into());
    addenda[at] = entry.clone();
    meta.insert("addenda".into(), addenda.into_iter().map(Value::Object).collect());
    let reply = Reply::json(&shown(&package.id, &entry, &meta)?)?;
    keep(change.db(), &package.id, &meta, None).await?;
    mirror::refresh(change.db(), &package.id).await?;
    let details = json!({"addendum_id": wanted, "bidder_id": new.0});
    let history = History::Rows(vec![logged(&package.id, "addendum_acknowledged", details)]);
    Ok(change.done(reply, history, Events::Silent("Python publishes none here")))
}

// ── Questions ──

pub(crate) struct Question {
    question: String,
    recipient: Option<String>,
    email: String,
}

impl Input for Question {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            question: fields.get("question", stripped(3, 5000))?.required()?,
            recipient: fields.get("recipient_id", stripped(0, 64))?.optional(),
            email: fields.get("asked_by_email", stripped(0, 255))?.or(String::new())?,
        })
    }
}

/// One question as the buyer sees it.
async fn answered(change: &mut Change, package: &Held, question: &str) -> Result<Reply, Stop> {
    let rows: Vec<Asked> =
        sqlx::query_as(packages::QUESTIONS).bind(&package.id).fetch_all(change.db()).await.map_err(failed)?;
    let row = rows.into_iter().find(|row| row.id == question).ok_or(Stop::Forward("the question is gone"))?;
    let close = closing_day(package.deadline.as_deref())?;
    Reply::json(&packages::shown(row, close, OffsetDateTime::now_utc().date())?)
}

pub(crate) async fn ask(ctx: Ctx, user: Principal, new: Question, mut change: Change) -> Result<Written, Stop> {
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    if ["awarded", "closed"].contains(&package.status.as_str()) {
        return Err(refused(StatusCode::CONFLICT, "Tender is closed for questions"));
    }
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_tendering_clarification (id, created_at, updated_at, package_id, number, recipient_id, \
         asked_by_email, question, asked_at, answer, status) \
         SELECT $1, t, t, $2, (SELECT coalesce(max(number), 0) + 1 FROM oe_tendering_clarification \
                                WHERE package_id = $2), $3, $4, $5, t, '', 'open' FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&package.id)
    .bind(&new.recipient)
    .bind(&new.email)
    .bind(&new.question)
    .execute(change.db())
    .await?;
    mirror::refresh(change.db(), &package.id).await?;
    let history = History::Rows(vec![logged(&package.id, "clarification_asked", json!({"clarification_id": id}))]);
    let data = json!({"package_id": package.id, "clarification_id": id});
    let sent = vec![event("tendering.clarification.asked", &package.id, data)];
    let reply = answered(&mut change, &package, &id).await?.created();
    Ok(change.done(reply, history, Events::Send(sent)))
}

#[derive(sqlx::FromRow)]
struct Asking {
    id: String,
    package_id: String,
    number: i32,
    question: String,
    answer: String,
    status: String,
    addendum_id: Option<String>,
}

/// The question of the path, locked.
async fn question_of(ctx: &Ctx, change: &mut Change, package: &str) -> Result<Asking, Stop> {
    let row: Option<Asking> = sqlx::query_as(
        "SELECT id, package_id, number, question, answer, status, addendum_id FROM oe_tendering_clarification \
          WHERE id = $1 FOR UPDATE",
    )
    .bind(ctx.id("clarification_id")?)
    .fetch_optional(change.db())
    .await?;
    row.filter(|row| row.package_id == package).ok_or(Stop::Forward("no such question of this package"))
}

pub(crate) async fn publish_answer(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    let question = question_of(&ctx, &mut change, &package.id).await?;
    if question.answer.is_empty() {
        return Err(refused(StatusCode::CONFLICT, "Answer the question before publishing"));
    }
    if question.status == "published" {
        return Err(refused(StatusCode::CONFLICT, "Answer already published"));
    }
    nobody_to_mail(&object(&package.metadata)?)?;
    sqlx::query(
        "UPDATE oe_tendering_clarification SET status = 'published', published_at = clock_timestamp(), \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&question.id)
    .execute(change.db())
    .await?;
    mirror::refresh(change.db(), &package.id).await?;
    let details = json!({"clarification_id": question.id});
    let history = History::Rows(vec![logged(&package.id, "clarification_published", details)]);
    let data = json!({"package_id": package.id, "clarification_id": question.id});
    let sent = vec![event("tendering.clarification.published", &package.id, data)];
    let reply = answered(&mut change, &package, &question.id).await?;
    Ok(change.done(reply, history, Events::Send(sent)))
}

// ── Removal ──

/// `delete_refusal`
fn kept(status: &str, bids: i64, sent: usize, links: i64, linked: i64) -> Option<&'static str> {
    [
        (status != "draft", "not_draft"),
        (bids > 0, "has_bids"),
        (sent > 0, "sent"),
        (links > 0, "has_links"),
        (linked > 0, "linked_bid_package"),
    ]
    .into_iter()
    .find_map(|(holds, reason)| holds.then_some(reason))
}

pub(crate) async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    let meta = object(&package.metadata)?;
    let was_sent = |one: &Meta| {
        one.get("status").and_then(Value::as_str) == Some("sent") || one.get("sent_at").is_some_and(truthy)
    };
    let sent = records(&meta, "recipients").iter().filter(|one| was_sent(one)).count();
    let (bids, links, linked): (i64, i64, i64) = sqlx::query_as(
        "SELECT (SELECT count(*) FROM oe_tendering_bid WHERE package_id = $1), \
                (SELECT count(*) FROM oe_tendering_bid_invitation WHERE package_id = $1), \
                (SELECT count(*) FROM oe_bid_management_package WHERE tender_id = $1 \
                    AND legacy_source IS NULL)",
    )
    .bind(&package.id)
    .fetch_one(change.db())
    .await?;
    if let Some(reason) = kept(&package.status, bids, sent, links, linked) {
        let detail = json!({
            "code": "package_in_use", "reason": reason, "status": package.status, "bids": bids, "sent": sent,
        });
        return Err(oe_core::Refusal::new(StatusCode::CONFLICT, detail).into());
    }
    sqlx::query("DELETE FROM oe_tendering_package WHERE id = $1").bind(&package.id).execute(change.db()).await?;
    mirror::remove(change.db(), &package.id).await?;
    let data = json!({"package_id": package.id, "project_id": package.project_id});
    let sent = vec![event("tendering.package.deleted", &package.id, data)];
    let history = History::Silent("only an empty draft can be deleted, and the event tells of it");
    Ok(change.done(Reply::empty(), history, Events::Send(sent)))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn record(value: Value) -> Meta {
        value.as_object().cloned().unwrap()
    }

    #[test]
    fn why_a_package_stays() {
        assert_eq!(kept("draft", 0, 0, 0, 0), None);
        assert_eq!(kept("issued", 1, 0, 0, 0), Some("not_draft"));
        assert_eq!(kept("draft", 0, 1, 1, 0), Some("sent"));
        assert_eq!(kept("draft", 0, 0, 0, 2), Some("linked_bid_package"));
    }

    #[test]
    fn a_changed_bill() {
        let mut meta = record(json!({"scope_position_ids": ["a", "b"], "boq_revision_no": 1, "boq_revisions": [{}]}));
        let mut entry = record(json!({"id": "x", "revision_no": 3, "boq_changes": [
            {"op": "add", "position_id": "c"}, {"op": "delete", "position_id": "a"}, {"op": "add", "position_id": "b"},
            {"op": "change", "position_id": "b"}, {"op": "delete", "position_id": null},
        ]}));
        revise(&mut meta, &mut entry, "now").unwrap();
        assert_eq!(meta["scope_position_ids"], json!(["b", "c"]));
        assert_eq!((&meta["boq_revision_no"], &entry["boq_revision_no"]), (&json!(2), &json!(2)));
        assert_eq!(meta["boq_revisions"][1]["addendum_revision_no"], json!(3));
    }

    #[test]
    fn who_still_has_to_acknowledge() {
        let meta = record(json!({"recipients": [{"id": "a", "status": "sent"}, {"id": "b", "status": "sent"},
                                                {"id": "c"}, {"status": "sent"}]}));
        let mut entry = record(json!({"acknowledged_by": [{"bidder_id": "a"}]}));
        assert!(pending(&meta, &entry).unwrap().is_empty());
        entry.insert("published_at".into(), json!("now"));
        assert_eq!(pending(&meta, &entry).unwrap(), ["b"]);
    }
}
