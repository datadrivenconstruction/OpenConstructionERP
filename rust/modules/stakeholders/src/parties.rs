//! Writing to the register: a new party, a change of one, and an assessment of one.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, Input, Module, Principal, Reply, Rule, State, Stop, Written,
    body::{flag, id, one_of, stripped, whole},
    json,
    stored::failed,
    write::{Update, new_id},
};
use serde_json::{Map, Value, json};
use sqlx::{FromRow, PgConnection};

use crate::{
    Assessment,
    framework::{Context, NAMED, context},
    register::after_write,
    write::{logged, refuse},
};

const PERSONAL: &str = "stakeholders.read_personal";
/// Head counts are stored in a 32-bit integer.
const MOST_HEADS: i64 = 100_000_000;
const UNSURE: Stop = Stop::Forward("a body that Python judges");

/// A field that the client may leave out, send as `null`, or send.
type Sent<T> = Option<Option<T>>;

fn code_of(value: &Value) -> Option<String> {
    let text = stripped(0, 40)(value)?;
    let plain = |c: char| c.is_ascii_alphanumeric() || "._/-".contains(c);
    (text.starts_with(|c: char| c.is_ascii_alphanumeric()) && text.chars().all(plain)).then_some(text)
}

/// A decimal number as `float` reads it, without the other spellings it knows.
fn coordinate(text: &str, limit: f64) -> Option<()> {
    let digits = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
    let bare = text.strip_prefix('-').unwrap_or(text);
    let (whole, part) = bare.split_once('.').unwrap_or((bare, "0"));
    let number: f64 = text.parse().ok().filter(|_| digits(whole) && digits(part))?;
    (number.abs() <= limit).then_some(())
}

/// `StakeholderIn._geo_keys`: empty values dropped, nothing left is `None`.
fn geo(value: &Value) -> Option<Option<Map<String, Value>>> {
    let mut out = Map::new();
    for (key, value) in value.as_object()? {
        let limit = match key.as_str() {
            "address" | "parcel_ref" => None,
            "lat" => Some(90.0),
            "lon" => Some(180.0),
            _ => return None,
        };
        let text = stripped(0, usize::MAX)(value)?;
        if text.is_empty() {
            continue;
        }
        match limit {
            None if text.chars().count() > 255 => return None,
            None => {}
            Some(limit) => coordinate(&text, limit)?,
        }
        out.insert(key.clone(), Value::from(text));
    }
    Some(Some(out).filter(|out| out.as_ref().is_some_and(|out| !out.is_empty())))
}

#[derive(Default)]
struct Party {
    code: Sent<String>,
    display_name: Sent<String>,
    category: Sent<String>,
    contact_id: Sent<String>,
    is_group: Sent<bool>,
    group_size_estimate: Sent<i64>,
    parent_stakeholder_id: Sent<String>,
    user_id: Sent<String>,
    interests: Sent<String>,
    expectations: Sent<String>,
    concerns: Sent<String>,
    relationship_owner_user_id: Sent<String>,
    geo: Sent<Option<Map<String, Value>>>,
    is_confidential: Sent<bool>,
    status: Sent<String>,
    risk_id: Sent<String>,
}

const KNOWN: &[&str] = &[
    "code",
    "display_name",
    "category",
    "contact_id",
    "is_group",
    "group_size_estimate",
    "parent_stakeholder_id",
    "user_id",
    "interests",
    "expectations",
    "concerns",
    "relationship_owner_user_id",
    "geo",
    "is_confidential",
    "status",
    "risk_id",
];

impl Input for Party {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(KNOWN)?;
        let long = || stripped(0, 10_000);
        Ok(Self {
            code: fields.get("code", code_of)?.sent(),
            display_name: fields.get("display_name", stripped(0, 255))?.sent(),
            category: fields.get("category", stripped(0, 64))?.sent(),
            contact_id: fields.get("contact_id", id)?.sent(),
            is_group: fields.get("is_group", flag)?.sent(),
            group_size_estimate: fields.get("group_size_estimate", whole(0, MOST_HEADS))?.sent(),
            parent_stakeholder_id: fields.get("parent_stakeholder_id", id)?.sent(),
            user_id: fields.get("user_id", id)?.sent(),
            interests: fields.get("interests", long())?.sent(),
            expectations: fields.get("expectations", long())?.sent(),
            concerns: fields.get("concerns", long())?.sent(),
            relationship_owner_user_id: fields.get("relationship_owner_user_id", id)?.sent(),
            geo: fields.get("geo", geo)?.sent(),
            is_confidential: fields.get("is_confidential", flag)?.sent(),
            status: fields.get("status", one_of(&["active", "dormant", "archived"]))?.sent(),
            risk_id: fields.get("risk_id", id)?.sent(),
        })
    }
}

/// `_require_member`: the owner, an administrator or somebody of a team. A member through a legal
/// entity and everybody else are Python's.
pub(crate) async fn require_member(ctx: &Ctx, db: &mut PgConnection, user: &str) -> Result<(), Stop> {
    let member: Option<bool> = sqlx::query_scalar(
        "SELECT p.owner_id = $2 \
             OR EXISTS (SELECT 1 FROM oe_users_user u WHERE u.id = $2 AND u.role = 'admin') \
             OR EXISTS (SELECT 1 FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                         WHERE t.project_id = p.id AND m.user_id = $2 \
                           AND EXISTS (SELECT 1 FROM oe_users_user u WHERE u.id = $2)) \
           FROM oe_projects_project p WHERE p.id = $1",
    )
    .bind(ctx.project()?)
    .bind(user)
    .fetch_optional(db)
    .await?;
    if member == Some(true) { Ok(()) } else { Err(Stop::Forward("a user who may be no member")) }
}

/// Whether the project of the path has the row the query finds.
pub(crate) async fn of_project(ctx: &Ctx, db: &mut PgConnection, sql: &'static str, row: &str) -> Result<(), Stop> {
    let found: Option<i32> = sqlx::query_scalar(sql).bind(row).bind(ctx.project()?).fetch_optional(db).await?;
    found.map(drop).ok_or(Stop::Forward("a link to something outside the project"))
}

/// `assignable_contact`; what it refuses is Python's to say.
pub(crate) async fn assignable(user: &Principal, db: &mut PgConnection, contact: &str) -> Result<(), Stop> {
    let usable: Option<bool> = sqlx::query_scalar(
        "SELECT is_active AND ($2 OR tenant_id::text = $3 OR created_by::text = $3) IS TRUE \
         FROM oe_contacts_contact WHERE id = $1",
    )
    .bind(contact)
    .bind(user.is_admin())
    .bind(&user.id)
    .fetch_optional(db)
    .await?;
    if usable == Some(true) { Ok(()) } else { Err(Stop::Forward("a contact that Python refuses")) }
}

#[derive(FromRow)]
struct Old {
    code: String,
    display_name: String,
    category: String,
    contact_id: Option<String>,
    is_group: bool,
    group_size_estimate: Option<i32>,
    parent_stakeholder_id: Option<String>,
    user_id: Option<String>,
    interests: String,
    expectations: String,
    concerns: String,
    relationship_owner_user_id: Option<String>,
    is_confidential: bool,
    status: String,
    risk_id: Option<String>,
}

const OLD: &str = "SELECT code, display_name, category, contact_id, is_group, group_size_estimate, \
     parent_stakeholder_id, user_id, interests, expectations, concerns, relationship_owner_user_id, \
     is_confidential, status, risk_id FROM oe_stakeholders_stakeholder WHERE id = $1 AND project_id = $2 FOR UPDATE";

/// Whether walking up from `parent` reaches `row`, which would close a loop.
async fn loops(ctx: &Ctx, db: &mut PgConnection, row: &str, parent: &str) -> Result<bool, Stop> {
    let found: bool = sqlx::query_scalar(
        "WITH RECURSIVE up(id, parent) AS ( \
             SELECT id, parent_stakeholder_id FROM oe_stakeholders_stakeholder WHERE id = $1 AND project_id = $2 \
             UNION \
             SELECT s.id, s.parent_stakeholder_id FROM oe_stakeholders_stakeholder s \
               JOIN up ON s.id = up.parent WHERE s.project_id = $2) \
         SELECT EXISTS (SELECT 1 FROM up WHERE id = $3)",
    )
    .bind(parent)
    .bind(ctx.project()?)
    .bind(row)
    .fetch_one(db)
    .await?;
    Ok(found)
}

/// The checks of `_stakeholder_fields` that read other records, in its order.
async fn checked(
    ctx: &Ctx,
    user: &Principal,
    db: &mut PgConnection,
    found: &Context,
    sent: &Party,
    row: Option<(&str, &Old)>,
) -> Result<(), Stop> {
    if let Some(category) = &sent.category {
        let category = category.as_deref().filter(|code| found.framework.knows_category(code));
        category.ok_or(Stop::Forward("a category the framework does not know"))?;
    }
    if let Some(Some(contact)) = &sent.contact_id {
        if row.is_none_or(|(_, old)| old.contact_id.as_ref() != Some(contact)) {
            assignable(user, db, contact).await?;
        }
    }
    if let Some(Some(parent)) = &sent.parent_stakeholder_id {
        const PARENT: &str = "SELECT 1 FROM oe_stakeholders_stakeholder WHERE id = $1 AND project_id = $2";
        of_project(ctx, db, PARENT, parent).await?;
        if let Some((id, _)) = row {
            if loops(ctx, db, id, parent).await? {
                return Err(Stop::Forward("a parent below the party itself"));
            }
        }
    }
    for user in [&sent.user_id, &sent.relationship_owner_user_id].into_iter().flatten().flatten() {
        require_member(ctx, db, user).await?;
    }
    if let Some(Some(risk)) = &sent.risk_id {
        of_project(ctx, db, "SELECT 1 FROM oe_risk_register WHERE id = $1 AND project_id = $2", risk).await?;
    }
    Ok(())
}

/// The next `S-001`, after the highest number in use.
fn next_code(codes: &[String]) -> Result<String, Stop> {
    let mut last = 0;
    for rest in codes.iter().filter_map(|code| code.strip_prefix("S-")) {
        if !rest.is_empty() && rest.bytes().all(|b| b.is_ascii_digit()) {
            last = last.max(rest.parse::<i64>().map_err(|_| Stop::Forward("a number beyond 64 bits"))?);
        } else if rest.chars().any(char::is_numeric) && !rest.chars().any(|c| c.is_ascii_alphabetic()) {
            return Err(Stop::Forward("a number that Python may read"));
        }
    }
    let next = last.checked_add(1).ok_or(Stop::Forward("a number beyond 64 bits"))?;
    Ok(format!("S-{next:03}"))
}

const TAKEN: &str = "SELECT EXISTS (SELECT 1 FROM oe_stakeholders_stakeholder WHERE project_id = $1 AND code = $2)";

const INSERT: &str = "INSERT INTO oe_stakeholders_stakeholder \
     (id, created_at, updated_at, project_id, code, display_name, category, contact_id, is_group, \
      group_size_estimate, parent_stakeholder_id, user_id, interests, expectations, concerns, \
      relationship_owner_user_id, geo, is_confidential, status, risk_id, review_notified_at, created_by) \
     SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15::text::json, $16, $17, $18, \
            NULL, $19 FROM clock_timestamp() t \
     ON CONFLICT (project_id, code) DO NOTHING";

async fn create_stakeholder(ctx: Ctx, user: Principal, sent: Party, mut change: Change) -> Result<Written, Stop> {
    let found = context(&ctx).await?;
    if sent.category.is_none() {
        return Err(Stop::Forward("a party without a category"));
    }
    checked(&ctx, &user, change.db(), &found, &sent, None).await?;
    let category = sent.category.clone().flatten().ok_or(UNSURE)?;
    let private = found.framework.category(&category).ok_or(UNSURE)?.private_person;
    let contact = sent.contact_id.clone().flatten();
    let is_group = sent.is_group.flatten().unwrap_or(false);
    let mut name = sent.display_name.clone().flatten().unwrap_or_default();
    if contact.is_none() && name.is_empty() {
        return Err(Stop::Forward("a party without a name"));
    }
    if private && contact.is_some() && !is_group {
        name = String::new();
    }
    let confidential = sent.is_confidential.flatten().unwrap_or(private && !is_group);
    let project = ctx.project()?;
    let code = match sent.code.clone().flatten().filter(|code| !code.is_empty()) {
        Some(code) => code,
        None => {
            let codes: Vec<String> =
                sqlx::query_scalar("SELECT code FROM oe_stakeholders_stakeholder WHERE project_id = $1")
                    .bind(project)
                    .fetch_all(change.db())
                    .await?;
            next_code(&codes)?
        }
    };
    let taken: bool = sqlx::query_scalar(TAKEN).bind(project).bind(&code).fetch_one(change.db()).await?;
    if taken {
        return refuse(&ctx, StatusCode::CONFLICT, "duplicate_code");
    }
    let row = new_id();
    let size = sent.group_size_estimate.flatten().map(i32::try_from).transpose().map_err(|_| UNSURE)?;
    let geo = sent.geo.clone().map(|geo| geo.flatten().map(Value::Object));
    let stored = geo.as_ref().map(|geo| geo.as_ref().map_or_else(|| "null".to_owned(), json::dumps));
    let text = |sent: &Sent<String>| sent.clone().flatten().unwrap_or_default();
    let status = sent.status.clone().flatten().unwrap_or_else(|| "active".to_owned());
    let added = sqlx::query(INSERT)
        .bind(&row)
        .bind(project)
        .bind(&code)
        .bind(&name)
        .bind(&category)
        .bind(&contact)
        .bind(is_group)
        .bind(size)
        .bind(sent.parent_stakeholder_id.clone().flatten())
        .bind(sent.user_id.clone().flatten())
        .bind(text(&sent.interests))
        .bind(text(&sent.expectations))
        .bind(text(&sent.concerns))
        .bind(sent.relationship_owner_user_id.clone().flatten())
        .bind(stored)
        .bind(confidential)
        .bind(&status)
        .bind(sent.risk_id.clone().flatten())
        .bind(&user.id)
        .execute(change.db())
        .await?;
    if added.rows_affected() == 0 {
        return refuse(&ctx, StatusCode::CONFLICT, "duplicate_code");
    }
    let personal = ctx.holds(&user, PERSONAL)?;
    let view = after_write(&ctx, change.db(), &found, &row, personal, geo.flatten()).await?;
    let reply = Reply::json(&view)?.created();
    let mut metadata = Map::new();
    metadata.insert("code".to_owned(), Value::from(code));
    metadata.insert("category".to_owned(), Value::from(category.clone()));
    let history = logged("stakeholder", &row, "created", metadata);
    let told = Event {
        name: "stakeholders.stakeholder.created",
        source_module: "stakeholders",
        object: format!("stakeholder:{row}"),
        data: json!({"project_id": project, "stakeholder_id": row, "category": category}),
    };
    Ok(change.done(reply, history, Events::Send(vec![told])))
}

/// What the history says of a change: each field as `str` writes it, before and after.
#[derive(Default)]
struct Diff {
    before: Map<String, Value>,
    after: Map<String, Value>,
}

impl Diff {
    fn note(&mut self, column: &'static str, old: Option<String>, new: Option<String>) {
        self.before.insert(column.to_owned(), Value::from(old));
        self.after.insert(column.to_owned(), Value::from(new));
    }

    fn text(&mut self, update: &mut Update, column: &'static str, old: Option<&str>, new: Option<String>) {
        let old = old.map(str::to_owned);
        self.note(column, old.clone(), new.clone());
        update.set(column, &old, new);
    }

    fn flag(&mut self, update: &mut Update, column: &'static str, old: bool, new: bool) {
        let shown = |value: bool| Some(if value { "True" } else { "False" }.to_owned());
        self.note(column, shown(old), shown(new));
        update.set(column, &old, new);
    }
}

async fn update_stakeholder(ctx: Ctx, user: Principal, sent: Party, mut change: Change) -> Result<Written, Stop> {
    let found = context(&ctx).await?;
    let row = ctx.id("stakeholder_id")?;
    let old: Option<Old> =
        sqlx::query_as(OLD).bind(row).bind(ctx.project()?).fetch_optional(change.db()).await.map_err(failed)?;
    let old = old.ok_or_else(|| NAMED.not_found(&ctx, "stakeholder_not_found"))?;
    if sent.geo.is_some() {
        return Err(Stop::Forward("a history that holds a record as Python prints it"));
    }
    checked(&ctx, &user, change.db(), &found, &sent, Some((row, &old))).await?;
    let code = sent.code.clone().flatten().filter(|code| !code.is_empty() && *code != old.code);
    if let Some(code) = &code {
        let taken: bool = sqlx::query_scalar(TAKEN).bind(ctx.project()?).bind(code).fetch_one(change.db()).await?;
        if taken {
            return Err(Stop::Forward("a code in use"));
        }
    }
    let contact = sent.contact_id.clone().unwrap_or_else(|| old.contact_id.clone());
    let mut name = sent.display_name.clone().flatten();
    if contact.is_none() && name.as_ref().unwrap_or(&old.display_name).is_empty() {
        return Err(Stop::Forward("a party without a name"));
    }
    let category = sent.category.clone().flatten().unwrap_or_else(|| old.category.clone());
    let is_group = sent.is_group.flatten().unwrap_or(old.is_group);
    if found.framework.category(&category).is_some_and(|c| c.private_person) && contact.is_some() && !is_group {
        name = Some(String::new());
    }
    let mut update = Update::new("oe_stakeholders_stakeholder");
    let mut diff = Diff::default();
    if let Some(new) = sent.category.clone() {
        diff.text(&mut update, "category", Some(&old.category), new);
    }
    let links = [
        ("contact_id", &sent.contact_id, &old.contact_id),
        ("parent_stakeholder_id", &sent.parent_stakeholder_id, &old.parent_stakeholder_id),
        ("user_id", &sent.user_id, &old.user_id),
        ("relationship_owner_user_id", &sent.relationship_owner_user_id, &old.relationship_owner_user_id),
        ("risk_id", &sent.risk_id, &old.risk_id),
    ];
    for (column, new, before) in links {
        if let Some(new) = new.clone() {
            diff.text(&mut update, column, before.as_deref(), new);
        }
    }
    let texts = [
        ("display_name", name, &old.display_name),
        ("interests", sent.interests.clone().flatten(), &old.interests),
        ("expectations", sent.expectations.clone().flatten(), &old.expectations),
        ("concerns", sent.concerns.clone().flatten(), &old.concerns),
        ("status", sent.status.clone().flatten(), &old.status),
        ("code", code, &old.code),
    ];
    for (column, new, before) in texts {
        if let Some(new) = new {
            diff.text(&mut update, column, Some(before), Some(new));
        }
    }
    if let Some(new) = sent.is_group.flatten() {
        diff.flag(&mut update, "is_group", old.is_group, new);
    }
    if let Some(new) = sent.is_confidential.flatten() {
        diff.flag(&mut update, "is_confidential", old.is_confidential, new);
    }
    if let Some(new) = sent.group_size_estimate {
        let new = new.map(i32::try_from).transpose().map_err(|_| UNSURE)?;
        let shown = |value: Option<i32>| value.map(|value| value.to_string());
        diff.note("group_size_estimate", shown(old.group_size_estimate), shown(new));
        update.set("group_size_estimate", &old.group_size_estimate, new);
    }
    update.run(row, change.db()).await?;
    let personal = ctx.holds(&user, PERSONAL)?;
    let view = after_write(&ctx, change.db(), &found, row, personal, None).await?;
    let reply = Reply::json(&view)?;
    let mut metadata = Map::new();
    metadata.insert("before".to_owned(), Value::Object(diff.before));
    metadata.insert("after".to_owned(), Value::Object(diff.after));
    let history = logged("stakeholder", row, "updated", metadata);
    Ok(change.done(reply, history, Events::Silent("stakeholders publishes nothing for a change of a party")))
}

struct Scored {
    method_code: Option<String>,
    scores: Map<String, Value>,
    current: Option<String>,
    desired: Option<String>,
    attitude: Option<i64>,
    rationale: String,
}

impl Input for Scored {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&[
            "method_code",
            "scores",
            "engagement_current",
            "engagement_desired",
            "attitude",
            "rationale",
        ])?;
        let scores = |value: &Value| {
            let scores = value.as_object()?;
            let plain =
                scores.iter().all(|(key, value)| key.trim() == key && (value.is_boolean() || value.as_i64().is_some()));
            plain.then(|| scores.clone())
        };
        Ok(Self {
            method_code: fields.get("method_code", stripped(0, 64))?.optional(),
            scores: fields.get("scores", scores)?.required()?,
            current: fields.get("engagement_current", stripped(0, 32))?.optional(),
            desired: fields.get("engagement_desired", stripped(0, 32))?.optional(),
            attitude: fields.get("attitude", whole(-2, 2))?.optional(),
            rationale: fields.get("rationale", stripped(0, 5000))?.or(String::new())?,
        })
    }
}

/// `validate_scores`: the scores in the order of the dimensions, or nothing where one is wrong.
fn validated(method: &Value, sent: &Map<String, Value>) -> Option<Map<String, Value>> {
    let mut out = Map::new();
    for dimension in method.get("dimensions")?.as_array()? {
        let code = dimension.get("code")?.as_str()?;
        let score = sent.get(code)?;
        let fits = match dimension.get("type").and_then(Value::as_str) {
            Some("bool") => score.is_boolean(),
            _ => {
                let (least, most) = (dimension.get("min")?.as_i64()?, dimension.get("max")?.as_i64()?);
                score.as_i64().is_some_and(|score| (least..=most).contains(&score))
            }
        };
        if !fits {
            return None;
        }
        out.insert(code.to_owned(), score.clone());
    }
    // A score of a dimension the method does not have.
    (out.len() == sent.len()).then_some(out)
}

/// `classify`: the first rule that holds, or the default.
fn classify(method: &Value, scores: &Map<String, Value>) -> Option<String> {
    let holds = |(dimension, condition): (&String, &Value)| {
        let score = scores.get(dimension);
        let number = score.and_then(Value::as_i64);
        let equal = condition.get("eq").and_then(Value::as_bool);
        equal.is_none_or(|equal| score.and_then(Value::as_bool) == Some(equal))
            && condition.get("gte").and_then(Value::as_i64).is_none_or(|least| number.is_some_and(|n| n >= least))
            && condition.get("lte").and_then(Value::as_i64).is_none_or(|most| number.is_some_and(|n| n <= most))
    };
    let rules = method.get("rules").and_then(Value::as_array).into_iter().flatten();
    let found = rules
        .filter(|rule| rule.get("when").and_then(Value::as_object).into_iter().flatten().all(holds))
        .map(|rule| rule.get("classification"))
        .next();
    found.unwrap_or_else(|| method.get("default")).and_then(Value::as_str).map(str::to_owned)
}

const ASSESSED_NOW: &str = "SELECT replace(to_char(clock_timestamp() AT TIME ZONE 'UTC', \
     'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), '.000000+', '+')";

async fn create_assessment(ctx: Ctx, user: Principal, sent: Scored, mut change: Change) -> Result<Written, Stop> {
    let found = context(&ctx).await?;
    let (project, stakeholder) = (ctx.project()?, ctx.id("stakeholder_id")?);
    let known: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_stakeholders_stakeholder WHERE id = $1 AND project_id = $2 FOR UPDATE")
            .bind(stakeholder)
            .bind(project)
            .fetch_optional(change.db())
            .await?;
    known.ok_or_else(|| NAMED.not_found(&ctx, "stakeholder_not_found"))?;
    let code = sent.method_code.as_deref().filter(|code| !code.is_empty()).unwrap_or(&found.settings.analysis_method);
    let method = found.method(code).ok_or(Stop::Forward("a method the framework does not know"))?;
    let scores = validated(method, &sent.scores).ok_or(Stop::Forward("scores that Python refuses"))?;
    for level in [&sent.current, &sent.desired].into_iter().flatten() {
        if !found.framework.knows_engagement(level) {
            return Err(Stop::Forward("an engagement level the framework does not know"));
        }
    }
    let version = method.get("version").and_then(Value::as_i64).and_then(|v| i32::try_from(v).ok()).ok_or(UNSURE)?;
    let classification = classify(method, &scores);
    let attitude = sent.attitude.map(i32::try_from).transpose().map_err(|_| UNSURE)?;
    let rationale = sent.rationale.clone();
    let at: String = sqlx::query_scalar(ASSESSED_NOW).fetch_one(change.db()).await?;
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_stakeholders_assessment \
         (id, created_at, updated_at, project_id, stakeholder_id, method_code, method_version, scores, \
          classification, engagement_current, engagement_desired, attitude, rationale, assessed_by, assessed_at) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::json, $7, $8, $9, $10, $11, $12, $13::text::timestamptz \
           FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(project)
    .bind(stakeholder)
    .bind(code)
    .bind(version)
    .bind(json::dumps(&Value::Object(scores.clone())))
    .bind(&classification)
    .bind(&sent.current)
    .bind(&sent.desired)
    .bind(attitude)
    .bind(&rationale)
    .bind(&user.id)
    .bind(&at)
    .execute(change.db())
    .await?;
    sqlx::query(
        "UPDATE oe_stakeholders_stakeholder SET review_notified_at = NULL, updated_at = clock_timestamp() \
          WHERE id = $1 AND review_notified_at IS NOT NULL",
    )
    .bind(stakeholder)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&Assessment {
        id: row.clone(),
        stakeholder_id: stakeholder.to_owned(),
        method_code: code.to_owned(),
        method_version: version,
        scores: scores.clone(),
        classification: classification.clone(),
        engagement_current: sent.current,
        engagement_desired: sent.desired,
        attitude,
        rationale,
        assessed_by: Some(user.id.clone()),
        assessed_at: at,
    })?
    .created();
    let mut metadata = Map::new();
    metadata.insert("method".to_owned(), Value::from(code));
    metadata.insert("classification".to_owned(), Value::from(classification.clone()));
    metadata.insert("scores".to_owned(), Value::Object(scores));
    let history = logged("stakeholder", stakeholder, "assessed", metadata);
    let told = Event {
        name: "stakeholders.stakeholder.assessed",
        source_module: "stakeholders",
        object: format!("stakeholder:{stakeholder}"),
        data: json!({
            "project_id": project,
            "stakeholder_id": stakeholder,
            "assessment_id": row,
            "classification": classification,
        }),
    };
    Ok(change.done(reply, history, Events::Send(vec![told])))
}

pub fn declare(module: Module) -> Module {
    let edit = Access::Project { permission: Some("stakeholders.edit"), rule: Rule::Shared };
    let list = "/api/v1/stakeholders/projects/{project_id}/stakeholders";
    let one = "/api/v1/stakeholders/projects/{project_id}/stakeholders/{stakeholder_id}";
    let assessments = "/api/v1/stakeholders/projects/{project_id}/stakeholders/{stakeholder_id}/assessments";
    module
        .write_body("create_stakeholder", Method::POST, list, edit, State::On, create_stakeholder)
        .write_body("update_stakeholder", Method::PATCH, one, edit, State::On, update_stakeholder)
        .write_body("create_assessment", Method::POST, assessments, edit, State::On, create_assessment)
}
