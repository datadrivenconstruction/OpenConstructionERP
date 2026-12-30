//! Items and permits are stored and changed once the rules of the module let them pass. Python
//! keeps the warnings of these rules to itself, and so does this.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Stop, Update, Written,
    body::{day, flag, id, one_of, stripped, whole},
    new_id,
    stored::{Id, failed},
    text::{self, is_id},
};
use serde_json::Value;
use sqlx::PgConnection;
use time::Date;

use crate::{
    CHECK_CATEGORIES, ITEM_STATUSES, PERMIT_STATUSES, TYPES,
    records::{
        TemporaryWorksItemResponse, TemporaryWorksPermitResponse, temporary_works_item_response,
        temporary_works_permit_response,
    },
    rules::{Item, Permit, RULES, Subject},
};

const PERMIT_TYPES: &[&str] = &["permit_to_load", "permit_to_strike", "permit_to_dismantle"];

/// What a field of a change was sent with: nothing, a null or a value.
type Sent<T> = Option<Option<T>>;

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("the module keeps no history"), Events::Silent("the module publishes none"))
}

fn missing(detail: &'static str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, detail).into()
}

/// A null for a column that takes none.
fn some<T>(value: Option<T>) -> Result<T, Stop> {
    value.ok_or(Stop::Forward("a null the table refuses"))
}

fn position(value: &Value) -> Option<i32> {
    i32::try_from(whole(0, i32::MAX.into())(value)?).ok()
}

fn date(stored: Option<&String>) -> Result<Option<Date>, Stop> {
    stored.map(|day| text::day(day).ok_or(Stop::Forward("a stored day of another form"))).transpose()
}

fn text_of(id: Option<&Id>) -> Option<String> {
    id.map(|id| id.0.clone())
}

/// Of two requests at once with one reference the table refuses the second, which Python then answers.
async fn unique(project: &str, reference: &str, db: &mut PgConnection) -> Result<(), Stop> {
    let taken: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_temp_works_item WHERE project_id = $1 AND reference = $2)")
            .bind(project)
            .bind(reference)
            .fetch_one(db)
            .await?;
    if !taken {
        return Ok(());
    }
    // Python shows the reference as `repr` does.
    let plain = |c: char| match c {
        '\'' | '\\' => false,
        ' '..='~' => true,
        _ => c <= '\u{24f}' && c.is_alphanumeric(),
    };
    if !reference.chars().all(plain) {
        return Err(Stop::Forward("a reference Python quotes in its own way"));
    }
    let detail = format!("A temporary works item with reference '{reference}' already exists in this project");
    Err(Refusal::new(StatusCode::CONFLICT, detail).into())
}

// Items

/// The item of this project, which stays locked until the change is done.
async fn item(project: &str, id: &str, db: &mut PgConnection) -> Result<TemporaryWorksItemResponse, Stop> {
    const SQL: &str = concat!(
        "SELECT ",
        temporary_works_item_response!(),
        "FROM oe_temp_works_item t WHERE t.id = $1 AND t.project_id = $2 FOR UPDATE"
    );
    let found = sqlx::query_as(SQL).bind(id).bind(project).fetch_optional(db).await.map_err(failed)?;
    found.ok_or_else(|| missing("Temporary works item not found in this project"))
}

/// The records of other modules an item may point to.
const LINKS: [&str; 4] =
    ["formwork_assignment_id", "design_document_id", "check_certificate_document_id", "schedule_activity_id"];

pub struct NewItem {
    reference: String,
    title: String,
    description: Option<String>,
    kind: String,
    /// What the rules look at. Its id is empty.
    seen: Item,
    location: Option<String>,
    sort_order: i32,
    notes: Option<String>,
    links: [Option<String>; 4],
}

impl Input for NewItem {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut links = [const { None }; 4];
        for (link, name) in links.iter_mut().zip(LINKS) {
            *link = fields.get(name, id)?.optional();
        }
        Ok(Self {
            reference: fields.get("reference", stripped(1, 40))?.required()?,
            title: fields.get("title", stripped(1, 255))?.required()?,
            description: fields.get("description", stripped(0, 20_000))?.optional(),
            kind: fields.get("tw_type", one_of(TYPES))?.required()?,
            seen: Item {
                id: String::new(),
                status: fields.get("status", one_of(ITEM_STATUSES))?.or("identified".to_owned())?,
                category: fields.get("design_check_category", one_of(CHECK_CATEGORIES))?.optional(),
                designer: fields.get("designer_name", stripped(0, 255))?.optional(),
                checker: fields.get("checker_name", stripped(0, 255))?.optional(),
                coordinator: fields.get("twc_name", stripped(0, 255))?.optional(),
                coordinator_id: fields.get("twc_user_id", id)?.optional(),
                load: fields.get("required_load_date", day)?.optional(),
                strike: fields.get("required_strike_date", day)?.optional(),
                due: fields.get("design_due_date", day)?.optional(),
            },
            location: fields.get("location", stripped(0, 500))?.optional(),
            sort_order: fields.get("sort_order", position)?.or(0)?,
            notes: fields.get("notes", stripped(0, 20_000))?.optional(),
            links,
        })
    }
}

pub async fn create_item(ctx: Ctx, user: Principal, new: NewItem, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    unique(project, &new.reference, change.db()).await?;
    RULES.gate(&ctx, &Subject::Item(new.seen.clone()), None)?;
    let (id, seen) = (new_id(), new.seen);
    let [formwork, design, certificate, activity] = new.links;
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_temp_works_item (id, created_at, updated_at, project_id, reference, title, description, \
         tw_type, design_check_category, designer_name, checker_name, twc_name, twc_user_id, status, \
         required_load_date, required_strike_date, design_due_date, location, sort_order, notes, \
         formwork_assignment_id, design_document_id, check_certificate_document_id, schedule_activity_id, created_by) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, \
         $14, $15, $16, $17, $18, $19, $20, $21, $22, $23, $24)",
    )
    .bind(&id)
    .bind(now)
    .bind(project)
    .bind(new.reference)
    .bind(new.title)
    .bind(new.description)
    .bind(new.kind)
    .bind(seen.category)
    .bind(seen.designer)
    .bind(seen.checker)
    .bind(seen.coordinator)
    .bind(seen.coordinator_id)
    .bind(seen.status)
    .bind(seen.load)
    .bind(seen.strike)
    .bind(seen.due)
    .bind(new.location)
    .bind(new.sort_order)
    .bind(new.notes)
    .bind(formwork)
    .bind(design)
    .bind(certificate)
    .bind(activity)
    .bind(Some(user.id.as_str()).filter(|id| is_id(id)))
    .execute(change.db())
    .await?;
    let reply = Reply::json(&item(project, &id, change.db()).await?)?.created();
    Ok(done(change, reply))
}

pub struct ItemFields {
    /// `reference`, `title` and `tw_type`, which take no null.
    needed: [(&'static str, Sent<String>); 3],
    /// Texts and ids the rules do not look at.
    others: [(&'static str, Sent<String>); 7],
    sort_order: Sent<i32>,
    status: Sent<String>,
    category: Sent<String>,
    designer: Sent<String>,
    checker: Sent<String>,
    coordinator: Sent<String>,
    coordinator_id: Sent<String>,
    load: Sent<Date>,
    strike: Sent<Date>,
    due: Sent<Date>,
}

impl Input for ItemFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let long = |name: &'static str, most: usize| Ok::<_, Stop>((name, fields.get(name, stripped(0, most))?.sent()));
        let link = |name: &'static str| Ok::<_, Stop>((name, fields.get(name, id)?.sent()));
        Ok(Self {
            needed: [
                ("reference", fields.get("reference", stripped(1, 40))?.sent()),
                ("title", fields.get("title", stripped(1, 255))?.sent()),
                ("tw_type", fields.get("tw_type", one_of(TYPES))?.sent()),
            ],
            others: [
                long("description", 20_000)?,
                long("location", 500)?,
                long("notes", 20_000)?,
                link(LINKS[0])?,
                link(LINKS[1])?,
                link(LINKS[2])?,
                link(LINKS[3])?,
            ],
            sort_order: fields.get("sort_order", position)?.sent(),
            status: fields.get("status", one_of(ITEM_STATUSES))?.sent(),
            category: fields.get("design_check_category", one_of(CHECK_CATEGORIES))?.sent(),
            designer: fields.get("designer_name", stripped(0, 255))?.sent(),
            checker: fields.get("checker_name", stripped(0, 255))?.sent(),
            coordinator: fields.get("twc_name", stripped(0, 255))?.sent(),
            coordinator_id: fields.get("twc_user_id", id)?.sent(),
            load: fields.get("required_load_date", day)?.sent(),
            strike: fields.get("required_strike_date", day)?.sent(),
            due: fields.get("design_due_date", day)?.sent(),
        })
    }
}

impl ItemFields {
    /// Whether a field was sent that the rules look at.
    fn judged(&self) -> bool {
        let texts =
            [&self.status, &self.category, &self.designer, &self.checker, &self.coordinator, &self.coordinator_id];
        texts.into_iter().any(Option::is_some) || [self.load, self.strike, self.due].iter().any(Option::is_some)
    }
}

pub async fn update_item(ctx: Ctx, _: Principal, sent: ItemFields, mut change: Change) -> Result<Written, Stop> {
    let (project, id) = (ctx.project()?, ctx.id("item_id")?);
    let old = item(project, id, change.db()).await?;
    let judged = sent.judged();
    let mut update = Update::new("oe_temp_works_item");
    for ((column, new), old) in sent.needed.into_iter().zip([&old.reference, &old.title, &old.tw_type]) {
        let Some(new) = new else { continue };
        let new = some(new)?;
        if column == "reference" && new != *old {
            unique(project, &new, change.db()).await?;
        }
        update.set(column, old, new);
    }

    let before = Item {
        id: id.to_owned(),
        status: old.status,
        category: old.design_check_category,
        designer: old.designer_name,
        checker: old.checker_name,
        coordinator: old.twc_name,
        coordinator_id: text_of(old.twc_user_id.as_ref()),
        load: date(old.required_load_date.as_ref())?,
        strike: date(old.required_strike_date.as_ref())?,
        due: date(old.design_due_date.as_ref())?,
    };
    let mut after = before.clone();
    if let Some(status) = sent.status {
        after.status = some(status)?;
        update.set("status", &before.status, after.status.clone());
    }
    for (column, old, field, new) in [
        ("design_check_category", &before.category, &mut after.category, sent.category),
        ("designer_name", &before.designer, &mut after.designer, sent.designer),
        ("checker_name", &before.checker, &mut after.checker, sent.checker),
        ("twc_name", &before.coordinator, &mut after.coordinator, sent.coordinator),
        ("twc_user_id", &before.coordinator_id, &mut after.coordinator_id, sent.coordinator_id),
    ] {
        if let Some(new) = new {
            update.set(column, old, new.clone());
            *field = new;
        }
    }
    for (column, old, field, new) in [
        ("required_load_date", before.load, &mut after.load, sent.load),
        ("required_strike_date", before.strike, &mut after.strike, sent.strike),
        ("design_due_date", before.due, &mut after.due, sent.due),
    ] {
        if let Some(new) = new {
            update.set(column, &old, new);
            *field = new;
        }
    }
    let stored = [
        old.description,
        old.location,
        old.notes,
        text_of(old.formwork_assignment_id.as_ref()),
        text_of(old.design_document_id.as_ref()),
        text_of(old.check_certificate_document_id.as_ref()),
        text_of(old.schedule_activity_id.as_ref()),
    ];
    for ((column, new), old) in sent.others.into_iter().zip(stored) {
        if let Some(new) = new {
            update.set(column, &old, new);
        }
    }
    if let Some(position) = sent.sort_order {
        update.set("sort_order", &old.sort_order, some(position)?);
    }

    if judged {
        RULES.gate(&ctx, &Subject::Item(after), Some(&Subject::Item(before)))?;
    }
    update.run(id, change.db()).await?;
    let reply = Reply::json(&item(project, id, change.db()).await?)?;
    Ok(done(change, reply))
}

// Permits

async fn permit(project: &str, id: &str, db: &mut PgConnection) -> Result<TemporaryWorksPermitResponse, Stop> {
    const SQL: &str = concat!(
        "SELECT ",
        temporary_works_permit_response!(),
        "FROM oe_temp_works_permit t WHERE t.id = $1 AND t.project_id = $2 FOR UPDATE"
    );
    let found = sqlx::query_as(SQL).bind(id).bind(project).fetch_optional(db).await.map_err(failed)?;
    found.ok_or_else(|| missing("Temporary works permit not found in this project"))
}

pub struct NewPermit {
    number: String,
    /// What the rules look at. Its id is empty.
    seen: Permit,
    issued_by: Option<String>,
    closed_by: Option<String>,
    inspection: Option<String>,
    conditions: Option<String>,
}

impl Input for NewPermit {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            number: fields.get("permit_number", stripped(1, 40))?.required()?,
            seen: Permit {
                id: String::new(),
                kind: fields.get("permit_type", one_of(PERMIT_TYPES))?.required()?,
                status: fields.get("status", one_of(PERMIT_STATUSES))?.or("draft".to_owned())?,
                issued: fields.get("issued_at", day)?.optional(),
                start: fields.get("valid_from", day)?.optional(),
                end: fields.get("valid_to", day)?.optional(),
                closed: fields.get("closed_at", day)?.optional(),
                design_accepted: fields.get("prereq_design_check_accepted", flag)?.or(false)?,
                inspection_passed: fields.get("prereq_inspection_passed", flag)?.or(false)?,
            },
            issued_by: fields.get("issued_by", stripped(0, 255))?.optional(),
            closed_by: fields.get("closed_by", id)?.optional(),
            inspection: fields.get("inspection_id", stripped(0, 36))?.optional(),
            conditions: fields.get("conditions", stripped(0, 20_000))?.optional(),
        })
    }
}

pub async fn create_permit(ctx: Ctx, user: Principal, new: NewPermit, mut change: Change) -> Result<Written, Stop> {
    let (project, of) = (ctx.project()?, ctx.id("item_id")?);
    item(project, of, change.db()).await?;
    RULES.gate(&ctx, &Subject::Permit(new.seen.clone()), None)?;
    let (id, seen) = (new_id(), new.seen);
    let now = change.now().await?;
    sqlx::query(
        "INSERT INTO oe_temp_works_permit (id, created_at, updated_at, project_id, item_id, permit_number, \
         permit_type, status, issued_by, issued_at, valid_from, valid_to, closed_at, closed_by, inspection_id, \
         prereq_design_check_accepted, prereq_inspection_passed, conditions, created_by) \
         VALUES ($1, $2::text::timestamptz, $2::text::timestamptz, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, \
         $14, $15, $16, $17, $18)",
    )
    .bind(&id)
    .bind(now)
    .bind(project)
    .bind(of)
    .bind(new.number)
    .bind(seen.kind)
    .bind(seen.status)
    .bind(new.issued_by)
    .bind(seen.issued)
    .bind(seen.start)
    .bind(seen.end)
    .bind(seen.closed)
    .bind(new.closed_by)
    .bind(new.inspection)
    .bind(seen.design_accepted)
    .bind(seen.inspection_passed)
    .bind(new.conditions)
    .bind(Some(user.id.as_str()).filter(|id| is_id(id)))
    .execute(change.db())
    .await?;
    let reply = Reply::json(&permit(project, &id, change.db()).await?)?.created();
    Ok(done(change, reply))
}

pub struct PermitFields {
    number: Sent<String>,
    kind: Sent<String>,
    status: Sent<String>,
    issued: Sent<Date>,
    start: Sent<Date>,
    end: Sent<Date>,
    closed: Sent<Date>,
    design_accepted: Sent<bool>,
    inspection_passed: Sent<bool>,
    /// Texts and ids the rules do not look at.
    others: [(&'static str, Sent<String>); 4],
}

impl Input for PermitFields {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            number: fields.get("permit_number", stripped(1, 40))?.sent(),
            kind: fields.get("permit_type", one_of(PERMIT_TYPES))?.sent(),
            status: fields.get("status", one_of(PERMIT_STATUSES))?.sent(),
            issued: fields.get("issued_at", day)?.sent(),
            start: fields.get("valid_from", day)?.sent(),
            end: fields.get("valid_to", day)?.sent(),
            closed: fields.get("closed_at", day)?.sent(),
            design_accepted: fields.get("prereq_design_check_accepted", flag)?.sent(),
            inspection_passed: fields.get("prereq_inspection_passed", flag)?.sent(),
            others: [
                ("issued_by", fields.get("issued_by", stripped(0, 255))?.sent()),
                ("closed_by", fields.get("closed_by", id)?.sent()),
                ("inspection_id", fields.get("inspection_id", stripped(0, 36))?.sent()),
                ("conditions", fields.get("conditions", stripped(0, 20_000))?.sent()),
            ],
        })
    }
}

impl PermitFields {
    /// Whether a field was sent that the rules look at.
    fn judged(&self) -> bool {
        [&self.kind, &self.status].into_iter().any(Option::is_some)
            || [self.issued, self.start, self.end, self.closed].iter().any(Option::is_some)
            || [self.design_accepted, self.inspection_passed].iter().any(Option::is_some)
    }
}

pub async fn update_permit(ctx: Ctx, _: Principal, sent: PermitFields, mut change: Change) -> Result<Written, Stop> {
    let (project, id) = (ctx.project()?, ctx.id("permit_id")?);
    let old = permit(project, id, change.db()).await?;
    let judged = sent.judged();
    let before = Permit {
        id: id.to_owned(),
        kind: old.permit_type,
        status: old.status,
        issued: date(old.issued_at.as_ref())?,
        start: date(old.valid_from.as_ref())?,
        end: date(old.valid_to.as_ref())?,
        closed: date(old.closed_at.as_ref())?,
        design_accepted: old.prereq_design_check_accepted,
        inspection_passed: old.prereq_inspection_passed,
    };
    let mut after = before.clone();
    let mut update = Update::new("oe_temp_works_permit");
    if let Some(number) = sent.number {
        update.set("permit_number", &old.permit_number, some(number)?);
    }
    if let Some(kind) = sent.kind {
        after.kind = some(kind)?;
        update.set("permit_type", &before.kind, after.kind.clone());
    }
    if let Some(status) = sent.status {
        after.status = some(status)?;
        update.set("status", &before.status, after.status.clone());
    }
    for (column, old, field, new) in [
        ("issued_at", before.issued, &mut after.issued, sent.issued),
        ("valid_from", before.start, &mut after.start, sent.start),
        ("valid_to", before.end, &mut after.end, sent.end),
        ("closed_at", before.closed, &mut after.closed, sent.closed),
    ] {
        if let Some(new) = new {
            update.set(column, &old, new);
            *field = new;
        }
    }
    if let Some(accepted) = sent.design_accepted {
        after.design_accepted = some(accepted)?;
        update.set("prereq_design_check_accepted", &before.design_accepted, after.design_accepted);
    }
    if let Some(passed) = sent.inspection_passed {
        after.inspection_passed = some(passed)?;
        update.set("prereq_inspection_passed", &before.inspection_passed, after.inspection_passed);
    }
    let stored = [old.issued_by, text_of(old.closed_by.as_ref()), old.inspection_id, old.conditions];
    for ((column, new), old) in sent.others.into_iter().zip(stored) {
        if let Some(new) = new {
            update.set(column, &old, new);
        }
    }
    if judged {
        RULES.gate(&ctx, &Subject::Permit(after), Some(&Subject::Permit(before)))?;
    }
    update.run(id, change.db()).await?;
    let reply = Reply::json(&permit(project, id, change.db()).await?)?;
    Ok(done(change, reply))
}
