//! Writing packages, their lines, bidders, invitations, bids and the comparison sheet. A change that
//! takes a state further, links a bill position or answers in another language is Python's.

use std::collections::HashSet;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Field, Fields, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    body::{decimal, flag, id, list, record, stripped, whole},
    json, new_id,
    num::Num,
};
use serde_json::{Map, Value};

use crate::{
    dec::{Dec, Half},
    leveling, packages, records,
    write::{
        Held, MISSING, OF_BIDDER, OF_INVITATION, OF_LINE, answer_with_invitation, conflict, done, held, holding, kept,
        names, now, remove, written_as,
    },
};

const PACKAGES: &str = "oe_bid_management_package";
const LINE_ITEMS: &str = "oe_bid_management_line_item";
const BIDDERS: &str = "oe_bid_management_bidder";
const INVITATIONS: &str = "oe_bid_management_invitation";
const SUBMISSIONS: &str = "oe_bid_management_submission";
const PRICES: &str = "oe_bid_management_submission_line";

const OF_SUBMISSION: &str = "SELECT i.package_id FROM oe_bid_management_submission s \
    JOIN oe_bid_management_invitation i ON i.id = s.invitation_id WHERE s.id = $1";
const OF_PRICE: &str = "SELECT i.package_id FROM oe_bid_management_submission_line l \
    JOIN oe_bid_management_submission s ON s.id = l.submission_id \
    JOIN oe_bid_management_invitation i ON i.id = s.invitation_id WHERE l.id = $1";

pub(crate) fn routes(module: Module) -> Module {
    let of_record = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the package",
    };
    let creating = of_record("bid_management.create");
    let changing = of_record("bid_management.update");
    let removing = of_record("bid_management.delete");
    let in_body = Access::ProjectInBody { permission: Some("bid_management.create"), rule: Rule::Shared };
    let (on, post, patch) = (State::On, Method::POST, Method::PATCH);
    macro_rules! path {
        ($rest:literal) => {
            concat!("/api/v1/bid-management/", $rest)
        };
    }
    module
        .write_body("create_package", post.clone(), path!("bid-packages/"), in_body, on, create_package)
        .write_body("update_package", patch.clone(), path!("bid-packages/{package_id}"), changing, on, update_package)
        .write_body("create_line_item", post.clone(), path!("bid-package-line-items/"), creating, on, create_line_item)
        .write_body(
            "bulk_create_lines",
            post.clone(),
            path!("bid-packages/{package_id}/lines/bulk"),
            creating,
            on,
            bulk_create_lines,
        )
        .write_body(
            "update_line_item",
            patch.clone(),
            path!("bid-package-line-items/{line_id}"),
            changing,
            on,
            update_line_item,
        )
        .write_body("create_bidder", post.clone(), path!("bidders/"), creating, on, create_bidder)
        .write_body("update_bidder", patch.clone(), path!("bidders/{bidder_id}"), changing, on, update_bidder)
        .write_body(
            "update_invitation",
            patch.clone(),
            path!("invitations/{invitation_id}"),
            changing,
            on,
            update_invitation,
        )
        .write_body(
            "update_submission",
            patch.clone(),
            path!("submissions/{submission_id}"),
            changing,
            on,
            update_submission,
        )
        .write(
            "withdraw_submission",
            post.clone(),
            path!("submissions/{submission_id}/withdraw"),
            changing,
            on,
            withdraw_submission,
        )
        .write(
            "delete_submission",
            Method::DELETE,
            path!("submissions/{submission_id}"),
            removing,
            on,
            delete_submission,
        )
        .write_body(
            "create_submission_line",
            post.clone(),
            path!("submission-lines/"),
            creating,
            on,
            create_submission_line,
        )
        .write_body(
            "bulk_create_submission_lines",
            post.clone(),
            path!("submissions/{submission_id}/lines/bulk"),
            creating,
            on,
            bulk_create_submission_lines,
        )
        .write_body(
            "update_submission_line",
            patch,
            path!("submission-lines/{line_id}"),
            changing,
            on,
            update_submission_line,
        )
        .write(
            "delete_submission_line",
            Method::DELETE,
            path!("submission-lines/{line_id}"),
            removing,
            on,
            delete_submission_line,
        )
        .write_body("create_comparison", post.clone(), path!("comparisons/"), creating, on, create_comparison)
        .write_body(
            "get_or_create_comparison",
            post,
            path!("comparisons/get-or-create"),
            creating,
            on,
            get_or_create_comparison,
        )
}

fn nested(item: &Value) -> Result<Fields<'_>, Stop> {
    Fields::of(item).ok_or(Stop::Forward("an item that is no object"))
}

fn text_of(most: usize) -> impl Fn(&Value) -> Option<String> {
    stripped(0, most)
}

fn one_of(allowed: &'static [&'static str]) -> impl Fn(&Value) -> Option<String> {
    move |value| stripped(0, 64)(value).filter(|text| allowed.contains(&text.as_str()))
}

fn int4(value: &Value) -> Option<i32> {
    whole(i64::from(i32::MIN), i64::from(i32::MAX))(value).and_then(|number| i32::try_from(number).ok())
}

fn put<'t, T>(update: &mut Update, column: &'static str, value: Option<T>)
where
    T: sqlx::Encode<'t, sqlx::Postgres> + sqlx::Type<sqlx::Postgres>,
{
    if let Some(value) = value {
        update.put(column, value, "");
    }
}

fn put_number(update: &mut Update, column: &'static str, value: Option<Num>) {
    if let Some(value) = value {
        update.put(column, value.to_string(), "::text::numeric");
    }
}

fn put_json(update: &mut Update, column: &'static str, value: Option<String>) {
    if let Some(value) = value {
        update.put(column, value, "::text::json");
    }
}

fn object(fields: Map<String, Value>) -> String {
    json::dumps(&Value::Object(fields))
}

/// A list column that was given nothing holds the JSON `null`.
fn optional_list(names: Option<Vec<String>>) -> String {
    names.map_or_else(|| "null".to_owned(), written_as)
}

/// The answer of a new record shows a figure as it was sent, not as the column keeps it.
fn as_sent(row: &mut Value, column: &str, figure: Num) {
    row[column] = Value::String(figure.to_string());
}

fn cost_lines(value: &Value) -> Option<Vec<String>> {
    list(0, 500, stripped(0, usize::MAX))(value)
}

/// The code Python keeps. Only plain letters are capitalised the same way by both.
fn currency(value: &Value) -> Option<String> {
    stripped(1, 10)(value).filter(|code| code.is_ascii()).map(|code| code.to_ascii_uppercase())
}

/// A tender named by a package belongs to the project of the package.
async fn own_tender(change: &mut Change, tender: &str, project: &str) -> Result<(), Stop> {
    let own: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_tendering_package WHERE id = $1 AND project_id = $2)")
            .bind(tender)
            .bind(project)
            .fetch_one(change.db())
            .await?;
    if own { Ok(()) } else { Err(MISSING) }
}

// ── Packages ─────────────────────────────────────────────────────────────────

const PACKAGE_STATES: [&str; 6] = ["draft", "published", "open", "closed", "cancelled", "awarded"];
const CONFIDENTIALITY: [&str; 3] = ["public", "limited", "confidential"];
const PACKAGE_TYPES: [&str; 2] = ["subcontract", "supply"];
const METHODS: [&str; 2] = ["lowest_price", "best_value"];

pub(crate) struct NewPackage {
    project: String,
    tender: Option<String>,
    code: String,
    title: String,
    scope: String,
    instructions: String,
    deadline: Option<String>,
    due: Option<String>,
    currency: String,
    budget: Num,
    status: String,
    confidentiality: String,
    kind: String,
    metadata: Map<String, Value>,
    boq: Option<String>,
    entity: Option<String>,
    cost_lines: Option<Vec<String>>,
    method: Option<String>,
    full_scope: Option<bool>,
}

impl Input for NewPackage {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project: fields.get("project_id", id)?.required()?,
            tender: fields.get("tender_id", id)?.optional(),
            code: fields.get("code", stripped(1, 64))?.required()?,
            title: fields.get("title", text_of(500))?.or(String::new())?,
            scope: fields.get("scope_description", text_of(usize::MAX))?.or(String::new())?,
            instructions: fields.get("instructions_to_bidders", text_of(usize::MAX))?.or(String::new())?,
            deadline: fields.get("submission_deadline", text_of(40))?.optional(),
            due: fields.get("decision_due_by", text_of(40))?.optional(),
            currency: fields.get("currency", currency)?.required()?,
            budget: fields.get("total_budget_estimate", decimal(18, 2))?.or(Num::ZERO)?,
            status: fields.get("status", one_of(&PACKAGE_STATES))?.or("draft".into())?,
            confidentiality: fields.get("confidentiality_level", one_of(&CONFIDENTIALITY))?.or("limited".into())?,
            kind: fields.get("package_type", one_of(&PACKAGE_TYPES))?.or("subcontract".into())?,
            metadata: fields.get("metadata", record)?.or(Map::new())?,
            boq: fields.get("boq_id", id)?.optional(),
            entity: fields.get("legal_entity_id", id)?.optional(),
            cost_lines: fields.get("cost_line_ids", cost_lines)?.optional(),
            method: fields.get("evaluation_method", one_of(&METHODS))?.optional(),
            full_scope: fields.get("require_full_scope", flag)?.optional(),
        })
    }
}

async fn create_package(_: Ctx, user: Principal, new: NewPackage, mut change: Change) -> Result<Written, Stop> {
    if let Some(tender) = &new.tender {
        own_tender(&mut change, tender, &new.project).await?;
    }
    let package = new_id();
    let added = sqlx::query(
        "INSERT INTO oe_bid_management_package (id, created_at, updated_at, project_id, tender_id, code, title, \
         scope_description, instructions_to_bidders, submission_deadline, decision_due_by, currency, \
         total_budget_estimate, status, confidentiality_level, package_type, created_by, metadata, boq_id, \
         legal_entity_id, cost_line_ids, evaluation_method, require_full_scope) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::text::numeric, $12, $13, $14, $15, \
         $16::text::json, $17, $18, $19::text::json, $20, $21 FROM clock_timestamp() t \
         WHERE NOT EXISTS (SELECT 1 FROM oe_bid_management_package WHERE code = $4) ON CONFLICT DO NOTHING",
    )
    .bind(&package)
    .bind(&new.project)
    .bind(&new.tender)
    .bind(&new.code)
    .bind(&new.title)
    .bind(&new.scope)
    .bind(&new.instructions)
    .bind(&new.deadline)
    .bind(&new.due)
    .bind(&new.currency)
    .bind(new.budget.to_string())
    .bind(&new.status)
    .bind(&new.confidentiality)
    .bind(&new.kind)
    .bind(&user.id)
    .bind(object(new.metadata.clone()))
    .bind(&new.boq)
    .bind(&new.entity)
    .bind(optional_list(new.cost_lines))
    .bind(&new.method)
    .bind(new.full_scope)
    .execute(change.db())
    .await?
    .rows_affected();
    if added == 0 {
        return Err(MISSING);
    }
    let mut row = packages::value(change.db(), &package).await?;
    as_sent(&mut row, "total_budget_estimate", new.budget);
    let reply = Reply::json(&row)?.ordered_as(&new.metadata)?.created();
    Ok(done(change, reply))
}

pub(crate) struct PackageChange {
    tender: Option<Option<String>>,
    title: Option<String>,
    scope: Option<String>,
    instructions: Option<String>,
    deadline: Option<Option<String>>,
    due: Option<Option<String>>,
    currency: Option<String>,
    budget: Option<Num>,
    status: Option<String>,
    confidentiality: Option<String>,
    kind: Option<String>,
    metadata: Option<Map<String, Value>>,
    boq: Option<Option<String>>,
    entity: Option<Option<String>>,
    cost_lines: Option<Option<Vec<String>>>,
    method: Option<Option<String>>,
    full_scope: Option<Option<bool>>,
}

impl Input for PackageChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            tender: fields.get("tender_id", id)?.sent(),
            title: kept(fields.get("title", text_of(500))?)?,
            scope: kept(fields.get("scope_description", text_of(usize::MAX))?)?,
            instructions: kept(fields.get("instructions_to_bidders", text_of(usize::MAX))?)?,
            deadline: fields.get("submission_deadline", text_of(40))?.sent(),
            due: fields.get("decision_due_by", text_of(40))?.sent(),
            currency: kept(fields.get("currency", currency)?)?,
            budget: kept(fields.get("total_budget_estimate", decimal(18, 2))?)?,
            status: fields.get("status", one_of(&PACKAGE_STATES))?.optional(),
            confidentiality: kept(fields.get("confidentiality_level", one_of(&CONFIDENTIALITY))?)?,
            kind: kept(fields.get("package_type", one_of(&PACKAGE_TYPES))?)?,
            metadata: kept(fields.get("metadata", record)?)?,
            boq: fields.get("boq_id", id)?.sent(),
            entity: fields.get("legal_entity_id", id)?.sent(),
            cost_lines: fields.get("cost_line_ids", cost_lines)?.sent(),
            method: fields.get("evaluation_method", one_of(&METHODS))?.sent(),
            full_scope: fields.get("require_full_scope", flag)?.sent(),
        })
    }
}

async fn update_package(ctx: Ctx, user: Principal, new: PackageChange, mut change: Change) -> Result<Written, Stop> {
    let package = ctx.id("package_id")?;
    let held: Held = held(&ctx, &user, &mut change, package).await?;
    if let Some(Some(tender)) = &new.tender {
        own_tender(&mut change, tender, &held.project_id).await?;
    }
    if let Some(kind) = &new.kind
        && held.status == "awarded"
    {
        let own: bool = sqlx::query_scalar("SELECT package_type = $2 FROM oe_bid_management_package WHERE id = $1")
            .bind(package)
            .bind(kind)
            .fetch_one(change.db())
            .await?;
        if !own {
            return Err(conflict("The package type cannot change after award"));
        }
    }
    // A status moves by its own actions only.
    if new.status.is_some_and(|wanted| wanted != held.status) {
        return Err(MISSING);
    }
    let mut update = Update::new(PACKAGES);
    put(&mut update, "tender_id", new.tender);
    put(&mut update, "title", new.title);
    put(&mut update, "scope_description", new.scope);
    put(&mut update, "instructions_to_bidders", new.instructions);
    put(&mut update, "submission_deadline", new.deadline);
    put(&mut update, "decision_due_by", new.due);
    put(&mut update, "currency", new.currency);
    put_number(&mut update, "total_budget_estimate", new.budget);
    put(&mut update, "confidentiality_level", new.confidentiality);
    put(&mut update, "package_type", new.kind);
    if let Some(sent) = new.metadata {
        let mut merged = json::record(&held.metadata)?;
        merged.extend(sent);
        update.put("metadata", object(merged), "::text::json");
    }
    put(&mut update, "boq_id", new.boq);
    put(&mut update, "legal_entity_id", new.entity);
    put_json(&mut update, "cost_line_ids", new.cost_lines.map(optional_list));
    put(&mut update, "evaluation_method", new.method);
    put(&mut update, "require_full_scope", new.full_scope);
    update.run(package, change.db()).await?;
    let reply = packages::reread(change.db(), package).await?;
    Ok(done(change, reply))
}

// ── Lines of a package ───────────────────────────────────────────────────────

pub(crate) struct NewLine {
    package: String,
    code: String,
    description: String,
    unit: String,
    quantity: Num,
    alternative: bool,
    order: i32,
    parent: Option<String>,
    attachment: Option<String>,
    mandatory: bool,
}

fn new_line(fields: &Fields) -> Result<NewLine, Stop> {
    // A line of a bill takes its cost line along: Python's.
    if matches!(fields.get("boq_position_id", |_| Some(()))?, Field::Is(())) {
        return Err(Stop::Forward("a line of a bill position"));
    }
    Ok(NewLine {
        package: fields.get("package_id", id)?.required()?,
        code: fields.get("code", text_of(64))?.or(String::new())?,
        description: fields.get("description", text_of(usize::MAX))?.or(String::new())?,
        unit: fields.get("unit", text_of(20))?.or(String::new())?,
        quantity: fields.get("quantity", decimal(18, 4))?.or(Num::ZERO)?,
        alternative: fields.get("alternative_allowed", flag)?.or(false)?,
        order: fields.get("order_index", int4)?.or(0)?,
        parent: fields.get("parent_line_id", id)?.optional(),
        attachment: fields.get("spec_attachment_url", text_of(1024))?.optional(),
        mandatory: fields.get("is_mandatory", flag)?.or(true)?,
    })
}

impl Input for NewLine {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        new_line(fields)
    }
}

/// The database refuses a parent that is not on file.
async fn parent_on_file(change: &mut Change, parent: Option<&String>) -> Result<(), Stop> {
    if let Some(parent) = parent {
        let found: Option<String> = sqlx::query_scalar(OF_LINE).bind(parent).fetch_optional(change.db()).await?;
        found.ok_or(Stop::Forward("a parent line that the database refuses"))?;
    }
    Ok(())
}

async fn add_line(change: &mut Change, package: &str, new: &NewLine) -> Result<Value, Stop> {
    parent_on_file(change, new.parent.as_ref()).await?;
    let line = new_id();
    sqlx::query(
        "INSERT INTO oe_bid_management_line_item (id, created_at, updated_at, package_id, code, description, unit, \
         quantity, alternative_allowed, order_index, parent_line_id, spec_attachment_url, is_mandatory) \
         SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric, $7, $8::int8::int4, $9, $10, $11 \
         FROM clock_timestamp() t",
    )
    .bind(&line)
    .bind(package)
    .bind(&new.code)
    .bind(&new.description)
    .bind(&new.unit)
    .bind(new.quantity.to_string())
    .bind(new.alternative)
    .bind(i64::from(new.order))
    .bind(&new.parent)
    .bind(&new.attachment)
    .bind(new.mandatory)
    .execute(change.db())
    .await?;
    records::line(change.db(), &line).await
}

async fn create_line_item(ctx: Ctx, user: Principal, new: NewLine, mut change: Change) -> Result<Written, Stop> {
    held(&ctx, &user, &mut change, &new.package).await?.undecided("line items", "changed")?;
    let row = add_line(&mut change, &new.package, &new).await?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

pub(crate) struct NewLines(Vec<NewLine>);

impl Input for NewLines {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let items = fields.get("items", |value| value.as_array().cloned())?.or(Vec::new())?;
        items.iter().map(|item| new_line(&nested(item)?)).collect::<Result<_, _>>().map(Self)
    }
}

async fn bulk_create_lines(ctx: Ctx, user: Principal, new: NewLines, mut change: Change) -> Result<Written, Stop> {
    let package = ctx.id("package_id")?;
    held(&ctx, &user, &mut change, package).await?.undecided("line items", "changed")?;
    let mut rows = Vec::with_capacity(new.0.len());
    for line in &new.0 {
        rows.push(add_line(&mut change, package, line).await?);
    }
    let reply = Reply::json(&rows)?;
    Ok(done(change, reply))
}

pub(crate) struct LineChange {
    code: Option<String>,
    description: Option<String>,
    unit: Option<String>,
    quantity: Option<Num>,
    alternative: Option<bool>,
    order: Option<i32>,
    parent: Option<Option<String>>,
    attachment: Option<Option<String>>,
    mandatory: Option<bool>,
    unlinked: bool,
}

impl Input for LineChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let unlinked = match fields.get("boq_position_id", |_| Some(()))? {
            Field::Is(()) => return Err(Stop::Forward("a line of a bill position")),
            position => position.sent().is_some(),
        };
        Ok(Self {
            code: kept(fields.get("code", text_of(64))?)?,
            description: kept(fields.get("description", text_of(usize::MAX))?)?,
            unit: kept(fields.get("unit", text_of(20))?)?,
            quantity: kept(fields.get("quantity", decimal(18, 4))?)?,
            alternative: kept(fields.get("alternative_allowed", flag)?)?,
            order: kept(fields.get("order_index", int4)?)?,
            parent: fields.get("parent_line_id", id)?.sent(),
            attachment: fields.get("spec_attachment_url", text_of(1024))?.sent(),
            mandatory: kept(fields.get("is_mandatory", flag)?)?,
            unlinked,
        })
    }
}

async fn update_line_item(ctx: Ctx, user: Principal, new: LineChange, mut change: Change) -> Result<Written, Stop> {
    let line = ctx.id("line_id")?;
    holding(&ctx, &user, &mut change, OF_LINE, line).await?.undecided("line items", "changed")?;
    parent_on_file(&mut change, new.parent.as_ref().and_then(Option::as_ref)).await?;
    let mut update = Update::new(LINE_ITEMS);
    put(&mut update, "code", new.code);
    put(&mut update, "description", new.description);
    put(&mut update, "unit", new.unit);
    put_number(&mut update, "quantity", new.quantity);
    put(&mut update, "alternative_allowed", new.alternative);
    if let Some(order) = new.order {
        update.put("order_index", i64::from(order), "::int8::int4");
    }
    put(&mut update, "parent_line_id", new.parent);
    put(&mut update, "spec_attachment_url", new.attachment);
    put(&mut update, "is_mandatory", new.mandatory);
    if new.unlinked {
        update.put("boq_position_id", None::<String>, "");
    }
    update.run(line, change.db()).await?;
    let row = records::line(change.db(), line).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

// ── Bidders and invitations ──────────────────────────────────────────────────

const BIDDER_STATES: [&str; 3] = ["active", "disqualified", "withdrawn"];

/// `_resolve_bidder_links`: both records exist, and a subcontractor without a named contact brings
/// its own.
async fn linked(
    change: &mut Change,
    subcontractor: Option<&String>,
    contact: Option<String>,
) -> Result<Option<String>, Stop> {
    let mut contact = contact;
    if let Some(subcontractor) = subcontractor {
        let own: Option<String> =
            sqlx::query_scalar("SELECT contact_id::text FROM oe_subcontractors_subcontractor WHERE id = $1")
                .bind(subcontractor)
                .fetch_optional(change.db())
                .await?
                .ok_or(MISSING)?;
        contact = contact.or(own);
    }
    if let Some(contact) = &contact {
        let found: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_contacts_contact WHERE id = $1)")
            .bind(contact)
            .fetch_one(change.db())
            .await?;
        if !found {
            return Err(MISSING);
        }
    }
    Ok(contact)
}

pub(crate) struct NewBidder {
    package: String,
    company: String,
    contact_name: String,
    email: String,
    phone: String,
    country: String,
    status: String,
    notes: String,
    subcontractor: Option<String>,
    contact: Option<String>,
}

impl Input for NewBidder {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            package: fields.get("package_id", id)?.required()?,
            company: fields.get("company_name", stripped(1, 255))?.required()?,
            contact_name: fields.get("contact_name", text_of(255))?.or(String::new())?,
            email: fields.get("contact_email", text_of(255))?.or(String::new())?,
            phone: fields.get("contact_phone", text_of(64))?.or(String::new())?,
            country: fields.get("country", text_of(64))?.or(String::new())?,
            status: fields.get("status", one_of(&BIDDER_STATES))?.or("active".into())?,
            notes: fields.get("notes", text_of(usize::MAX))?.or(String::new())?,
            subcontractor: fields.get("subcontractor_id", id)?.optional(),
            contact: fields.get("contact_id", id)?.optional(),
        })
    }
}

async fn create_bidder(ctx: Ctx, user: Principal, new: NewBidder, mut change: Change) -> Result<Written, Stop> {
    held(&ctx, &user, &mut change, &new.package).await?.undecided("bidders", "changed")?;
    let contact = linked(&mut change, new.subcontractor.as_ref(), new.contact).await?;
    let bidder = new_id();
    sqlx::query(
        "INSERT INTO oe_bid_management_bidder (id, created_at, updated_at, package_id, company_name, contact_name, \
         contact_email, contact_phone, country, status, notes, subcontractor_id, contact_id) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11 FROM clock_timestamp() t",
    )
    .bind(&bidder)
    .bind(&new.package)
    .bind(&new.company)
    .bind(&new.contact_name)
    .bind(&new.email)
    .bind(&new.phone)
    .bind(&new.country)
    .bind(&new.status)
    .bind(&new.notes)
    .bind(&new.subcontractor)
    .bind(&contact)
    .execute(change.db())
    .await?;
    let reply = records::bidder(change.db(), &bidder).await?.created();
    Ok(done(change, reply))
}

pub(crate) struct BidderChange {
    company: Option<String>,
    contact_name: Option<String>,
    email: Option<String>,
    phone: Option<String>,
    country: Option<String>,
    status: Option<String>,
    notes: Option<String>,
    disqualified_for: Option<Option<String>>,
    subcontractor: Option<Option<String>>,
    contact: Option<Option<String>>,
}

impl Input for BidderChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            company: kept(fields.get("company_name", text_of(255))?)?,
            contact_name: kept(fields.get("contact_name", text_of(255))?)?,
            email: kept(fields.get("contact_email", text_of(255))?)?,
            phone: kept(fields.get("contact_phone", text_of(64))?)?,
            country: kept(fields.get("country", text_of(64))?)?,
            status: kept(fields.get("status", one_of(&BIDDER_STATES))?)?,
            notes: kept(fields.get("notes", text_of(usize::MAX))?)?,
            disqualified_for: fields.get("disqualification_reason", text_of(usize::MAX))?.sent(),
            subcontractor: fields.get("subcontractor_id", id)?.sent(),
            contact: fields.get("contact_id", id)?.sent(),
        })
    }
}

async fn update_bidder(ctx: Ctx, user: Principal, new: BidderChange, mut change: Change) -> Result<Written, Stop> {
    let bidder = ctx.id("bidder_id")?;
    holding(&ctx, &user, &mut change, OF_BIDDER, bidder).await?.undecided("bidders", "changed")?;
    let mut update = Update::new(BIDDERS);
    put(&mut update, "company_name", new.company);
    put(&mut update, "contact_name", new.contact_name);
    put(&mut update, "contact_email", new.email);
    put(&mut update, "contact_phone", new.phone);
    put(&mut update, "country", new.country);
    put(&mut update, "status", new.status);
    put(&mut update, "notes", new.notes);
    put(&mut update, "disqualification_reason", new.disqualified_for);
    if new.subcontractor.is_some() || new.contact.is_some() {
        let (stored_sub, stored_contact): (Option<String>, Option<String>) = sqlx::query_as(
            "SELECT subcontractor_id::text, contact_id::text FROM oe_bid_management_bidder WHERE id = $1 FOR UPDATE",
        )
        .bind(bidder)
        .fetch_one(change.db())
        .await?;
        // A new subcontractor brings its contact unless one is named.
        let contact = match (new.contact, &new.subcontractor) {
            (Some(contact), _) => contact,
            (None, Some(_)) => None,
            (None, None) => stored_contact,
        };
        let subcontractor = new.subcontractor.unwrap_or(stored_sub);
        let contact = linked(&mut change, subcontractor.as_ref(), contact).await?;
        update.put("subcontractor_id", subcontractor, "");
        update.put("contact_id", contact, "");
    }
    update.run(bidder, change.db()).await?;
    let reply = records::bidder(change.db(), bidder).await?;
    Ok(done(change, reply))
}

pub(crate) struct InvitationChange {
    email: Option<String>,
    company: Option<String>,
    status: Option<String>,
    reason: Option<Option<String>>,
}

impl Input for InvitationChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let states = one_of(&["pending", "sent", "opened", "submitted", "declined", "expired"]);
        Ok(Self {
            email: kept(fields.get("invitee_email", text_of(255))?)?,
            company: kept(fields.get("invitee_company_name", text_of(255))?)?,
            status: kept(fields.get("status", states)?)?,
            reason: fields.get("decline_reason", text_of(usize::MAX))?.sent(),
        })
    }
}

async fn update_invitation(
    ctx: Ctx,
    user: Principal,
    new: InvitationChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let invitation = ctx.id("invitation_id")?;
    holding(&ctx, &user, &mut change, OF_INVITATION, invitation).await?.undecided("invitations", "changed")?;
    if let Some(wanted) = &new.status {
        let same: bool = sqlx::query_scalar("SELECT status = $2 FROM oe_bid_management_invitation WHERE id = $1")
            .bind(invitation)
            .bind(wanted)
            .fetch_one(change.db())
            .await?;
        if !same {
            return Err(Stop::Forward("a move of an invitation"));
        }
    }
    let mut update = Update::new(INVITATIONS);
    put(&mut update, "invitee_email", new.email);
    put(&mut update, "invitee_company_name", new.company);
    put(&mut update, "status", new.status);
    put(&mut update, "decline_reason", new.reason);
    answer_with_invitation(change, update, invitation).await
}

// ── Bids ─────────────────────────────────────────────────────────────────────

/// `_assert_submission_mutable`: a decided package keeps its bids as they were.
fn open_to_bids(held: &Held) -> Result<(), Stop> {
    if matches!(held.status.as_str(), "awarded" | "cancelled") {
        return Err(conflict(format!("Submission is locked - package is '{}'", held.status)));
    }
    Ok(())
}

pub(crate) struct BidChange {
    submitted: Option<Option<String>>,
    total: Option<Num>,
    currency: Option<String>,
    notes: Option<String>,
    exclusions: Option<Vec<String>>,
    qualifications: Option<Vec<String>>,
    envelope: Option<Map<String, Value>>,
}

impl Input for BidChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            submitted: fields.get("submitted_at", text_of(40))?.sent(),
            total: kept(fields.get("total_amount", decimal(18, 2))?)?,
            currency: kept(fields.get("currency", text_of(10))?)?,
            notes: kept(fields.get("notes_to_owner", text_of(usize::MAX))?)?,
            exclusions: kept(fields.get("exclusions", names)?)?,
            qualifications: kept(fields.get("qualifications", names)?)?,
            envelope: kept(fields.get("envelope_payload", record)?)?,
        })
    }
}

async fn update_submission(ctx: Ctx, user: Principal, new: BidChange, mut change: Change) -> Result<Written, Stop> {
    let bid = ctx.id("submission_id")?;
    open_to_bids(&holding(&ctx, &user, &mut change, OF_SUBMISSION, bid).await?)?;
    let mut update = Update::new(SUBMISSIONS);
    put(&mut update, "submitted_at", new.submitted);
    put_number(&mut update, "total_amount", new.total);
    put(&mut update, "currency", new.currency);
    put(&mut update, "notes_to_owner", new.notes);
    put_json(&mut update, "exclusions", new.exclusions.map(written_as));
    put_json(&mut update, "qualifications", new.qualifications.map(written_as));
    put_json(&mut update, "envelope_payload", new.envelope.map(object));
    update.run(bid, change.db()).await?;
    let reply = records::submission(change.db(), bid).await?;
    Ok(done(change, reply))
}

async fn withdraw_submission(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let bid = ctx.id("submission_id")?;
    open_to_bids(&holding(&ctx, &user, &mut change, OF_SUBMISSION, bid).await?)?;
    let stored: String =
        sqlx::query_scalar("SELECT envelope_payload::text FROM oe_bid_management_submission WHERE id = $1 FOR UPDATE")
            .bind(bid)
            .fetch_one(change.db())
            .await?;
    let mut envelope = json::record(&stored)?;
    envelope.insert("withdrawn".to_owned(), Value::Bool(true));
    envelope.insert("withdrawn_at".to_owned(), Value::String(now(&mut change).await?));
    let mut update = Update::new(SUBMISSIONS);
    update.put("is_valid", false, "");
    update.put("envelope_payload", object(envelope), "::text::json");
    update.run(bid, change.db()).await?;
    let reply = records::submission(change.db(), bid).await?;
    Ok(done(change, reply))
}

async fn delete_submission(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let bid = ctx.id("submission_id")?;
    open_to_bids(&holding(&ctx, &user, &mut change, OF_SUBMISSION, bid).await?)?;
    remove(change, "DELETE FROM oe_bid_management_submission WHERE id = $1", bid).await
}

// ── Prices of a bid ──────────────────────────────────────────────────────────

const INCLUSION: [&str; 5] = ["included", "excluded", "clarification_needed", "alternative", "noted"];

/// Unit price times quantity, to cents, half even as `Decimal.quantize` does.
fn priced(unit: &str, quantity: &str) -> Result<String, Stop> {
    let total = Dec::parse(unit)?.mul(Dec::parse(quantity)?);
    let text = total.rounded(2, Half::Even)?.to_string();
    // A zero keeps its sign in Python's answer and loses it in the column.
    if text.starts_with('-') && text.bytes().all(|b| matches!(b, b'-' | b'0' | b'.')) {
        return Err(Stop::Forward("a total of minus nothing"));
    }
    Ok(text)
}

pub(crate) struct Price {
    submission: String,
    line: String,
    unit_price: Num,
    quantity: Num,
    alternative: bool,
    described: String,
    comment: String,
    inclusion: String,
    wage: bool,
}

fn price(fields: &Fields) -> Result<Price, Stop> {
    Ok(Price {
        submission: fields.get("submission_id", id)?.required()?,
        line: fields.get("line_item_id", id)?.required()?,
        unit_price: fields.get("unit_price", decimal(18, 4))?.or(Num::ZERO)?,
        quantity: fields.get("quantity_priced", decimal(18, 4))?.or(Num::ZERO)?,
        alternative: fields.get("alternative_offered", flag)?.or(false)?,
        described: fields.get("alternative_description", text_of(usize::MAX))?.or(String::new())?,
        comment: fields.get("comment", text_of(usize::MAX))?.or(String::new())?,
        inclusion: fields.get("inclusion_status", one_of(&INCLUSION))?.or("included".into())?,
        wage: fields.get("prevailing_wage_applicable", flag)?.or(false)?,
    })
}

impl Input for Price {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        price(fields)
    }
}

async fn add_price(change: &mut Change, bid: &str, new: &Price) -> Result<Value, Stop> {
    let total = priced(&new.unit_price.to_string(), &new.quantity.to_string())?;
    let line = new_id();
    sqlx::query(
        "INSERT INTO oe_bid_management_submission_line (id, created_at, updated_at, submission_id, line_item_id, \
         unit_price, quantity_priced, total_price, alternative_offered, alternative_description, comment, \
         inclusion_status, prevailing_wage_applicable) \
         SELECT $1, t, t, $2, $3, $4::text::numeric, $5::text::numeric, $6::text::numeric, $7, $8, $9, $10, $11 \
         FROM clock_timestamp() t",
    )
    .bind(&line)
    .bind(bid)
    .bind(&new.line)
    .bind(new.unit_price.to_string())
    .bind(new.quantity.to_string())
    .bind(&total)
    .bind(new.alternative)
    .bind(&new.described)
    .bind(&new.comment)
    .bind(&new.inclusion)
    .bind(new.wage)
    .execute(change.db())
    .await?;
    let mut row = records::submission_line(change.db(), &line).await?;
    as_sent(&mut row, "unit_price", new.unit_price);
    as_sent(&mut row, "quantity_priced", new.quantity);
    Ok(row)
}

async fn create_submission_line(ctx: Ctx, user: Principal, new: Price, mut change: Change) -> Result<Written, Stop> {
    let held = holding(&ctx, &user, &mut change, OF_SUBMISSION, &new.submission).await?;
    open_to_bids(&held)?;
    let package: Option<String> = sqlx::query_scalar(OF_LINE).bind(&new.line).fetch_optional(change.db()).await?;
    if package.as_ref() != Some(&held.id) {
        return Err(MISSING);
    }
    let row = add_price(&mut change, &new.submission, &new).await?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

pub(crate) struct Prices(Vec<Price>);

impl Input for Prices {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let items = fields.get("items", |value| value.as_array().cloned())?.or(Vec::new())?;
        items.iter().map(|item| price(&nested(item)?)).collect::<Result<_, _>>().map(Self)
    }
}

async fn bulk_create_submission_lines(
    ctx: Ctx,
    user: Principal,
    new: Prices,
    mut change: Change,
) -> Result<Written, Stop> {
    let bid = ctx.id("submission_id")?;
    open_to_bids(&holding(&ctx, &user, &mut change, OF_SUBMISSION, bid).await?)?;
    // Python asks only that each line is on file; the database refuses any other.
    let wanted: HashSet<&str> = new.0.iter().map(|item| item.line.as_str()).collect();
    let wanted: Vec<&str> = wanted.into_iter().collect();
    let found: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_bid_management_line_item WHERE id = ANY($1)")
        .bind(&wanted)
        .fetch_one(change.db())
        .await?;
    if usize::try_from(found).ok() != Some(wanted.len()) {
        return Err(Stop::Forward("a line that the database refuses"));
    }
    let mut rows = Vec::with_capacity(new.0.len());
    for item in &new.0 {
        rows.push(add_price(&mut change, bid, item).await?);
    }
    let reply = Reply::json(&rows)?;
    Ok(done(change, reply))
}

pub(crate) struct PriceChange {
    unit_price: Option<Num>,
    quantity: Option<Num>,
    alternative: Option<bool>,
    described: Option<String>,
    comment: Option<String>,
    inclusion: Option<String>,
    wage: Option<bool>,
}

impl Input for PriceChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            unit_price: kept(fields.get("unit_price", decimal(18, 4))?)?,
            quantity: kept(fields.get("quantity_priced", decimal(18, 4))?)?,
            alternative: kept(fields.get("alternative_offered", flag)?)?,
            described: kept(fields.get("alternative_description", text_of(usize::MAX))?)?,
            comment: kept(fields.get("comment", text_of(usize::MAX))?)?,
            inclusion: kept(fields.get("inclusion_status", one_of(&INCLUSION))?)?,
            wage: kept(fields.get("prevailing_wage_applicable", flag)?)?,
        })
    }
}

async fn update_submission_line(
    ctx: Ctx,
    user: Principal,
    new: PriceChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let line = ctx.id("line_id")?;
    open_to_bids(&holding(&ctx, &user, &mut change, OF_PRICE, line).await?)?;
    let mut update = Update::new(PRICES);
    if new.unit_price.is_some() || new.quantity.is_some() {
        let (unit, quantity): (String, String) = sqlx::query_as(
            "SELECT unit_price::text, quantity_priced::text FROM oe_bid_management_submission_line \
             WHERE id = $1 FOR UPDATE",
        )
        .bind(line)
        .fetch_one(change.db())
        .await?;
        let unit = new.unit_price.map_or(unit, |figure| figure.to_string());
        let quantity = new.quantity.map_or(quantity, |figure| figure.to_string());
        update.put("total_price", priced(&unit, &quantity)?, "::text::numeric");
    }
    put_number(&mut update, "unit_price", new.unit_price);
    put_number(&mut update, "quantity_priced", new.quantity);
    put(&mut update, "alternative_offered", new.alternative);
    put(&mut update, "alternative_description", new.described);
    put(&mut update, "comment", new.comment);
    put(&mut update, "inclusion_status", new.inclusion);
    put(&mut update, "prevailing_wage_applicable", new.wage);
    update.run(line, change.db()).await?;
    let row = records::submission_line(change.db(), line).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}

async fn delete_submission_line(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let line = ctx.id("line_id")?;
    open_to_bids(&holding(&ctx, &user, &mut change, OF_PRICE, line).await?)?;
    remove(change, "DELETE FROM oe_bid_management_submission_line WHERE id = $1", line).await
}

// ── The comparison sheet ─────────────────────────────────────────────────────

pub(crate) struct NewComparison {
    package: String,
    rule: Map<String, Value>,
    commercial: i64,
    technical: i64,
}

impl Input for NewComparison {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let new = Self {
            package: fields.get("package_id", id)?.required()?,
            rule: fields.get("technical_scoring_rule", record)?.or(Map::new())?,
            commercial: fields.get("commercial_weight_pct", whole(0, 100))?.or(100)?,
            technical: fields.get("technical_weight_pct", whole(0, 100))?.or(0)?,
        };
        if new.commercial + new.technical != 100 {
            return Err(Stop::Forward("weights that the schema refuses"));
        }
        Ok(new)
    }
}

/// The comparison of the package; `again` says whether one that is there already is answered.
async fn compare(
    ctx: Ctx,
    user: Principal,
    new: NewComparison,
    mut change: Change,
    again: bool,
) -> Result<Written, Stop> {
    held(&ctx, &user, &mut change, &new.package).await?;
    let there: Option<String> = sqlx::query_scalar("SELECT id FROM oe_bid_management_comparison WHERE package_id = $1")
        .bind(&new.package)
        .fetch_optional(change.db())
        .await?;
    if there.is_some() && !again {
        return Err(MISSING);
    }
    if there.is_none() {
        sqlx::query(
            "INSERT INTO oe_bid_management_comparison (id, created_at, updated_at, package_id, \
             technical_scoring_rule, commercial_weight_pct, technical_weight_pct, recommended_reason) \
             SELECT $1, t, t, $2, $3::text::json, $4::int8::int4, $5::int8::int4, '' FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(&new.package)
        .bind(object(new.rule.clone()))
        .bind(new.commercial)
        .bind(new.technical)
        .execute(change.db())
        .await?;
    }
    let mut reply = if there.is_some() {
        leveling::reread(change.db(), &new.package).await?
    } else {
        // Python answers a new sheet from memory: nothing was levelled, so the figures have no places yet.
        leveling::unlevelled(change.db(), &new.package).await?.ordered_as(&new.rule)?
    };
    // The plain create answers 201, the one that may find the sheet there answers 200.
    if !again {
        reply = reply.created();
    }
    Ok(done(change, reply))
}

async fn create_comparison(ctx: Ctx, user: Principal, new: NewComparison, change: Change) -> Result<Written, Stop> {
    compare(ctx, user, new, change, false).await
}

async fn get_or_create_comparison(
    ctx: Ctx,
    user: Principal,
    new: NewComparison,
    change: Change,
) -> Result<Written, Stop> {
    compare(ctx, user, new, change, true).await
}
