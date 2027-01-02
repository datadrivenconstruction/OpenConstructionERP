//! The financing plan: where the money comes from, when it is called and how far it reaches.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Outcome, Principal, Reply, State, Stop, Update, Written,
    body::{flag, id, one_of, stripped},
    new_id,
    num::Num,
    stored::failed,
};
use serde_json::{Value, json};
use sqlx::{PgConnection, Row};

use crate::{
    at,
    calc::{money, pct_of, ratio, total},
    case, conflict, day_sent, done, editable, locked, missing, money_sent, next_sort, open, plan, rate_sent, set_num,
    set_optional, set_text,
    wide::{USUAL, Wide},
};

const KINDS: [&str; 8] =
    ["equity", "shareholder_loan", "bank_loan", "bond", "grant", "subsidy", "sale_proceeds", "other"];
const STATES: [&str; 3] = ["planned", "drawn", "cancelled"];
const SOURCE: &str = "economics_source";
const TRANCHE: &str = "economics_tranche";

/// A source with the application it stands on, if that is one of the project.
#[derive(sqlx::FromRow)]
struct Source {
    id: String,
    kind: String,
    name: String,
    amount: Wide,
    interest_rate_pct: Option<Wide>,
    funding_application_id: Option<String>,
    notes: String,
    code: Option<String>,
    title: Option<String>,
    status: Option<String>,
    approved: Option<Wide>,
    requested: Option<Wide>,
}

#[derive(sqlx::FromRow)]
struct Tranche {
    id: String,
    source_id: String,
    due_on: String,
    amount: Wide,
    status: String,
    condition: String,
    drawn_on: Option<String>,
}

fn award(source: &Source) -> Result<Value, Stop> {
    let (Some(code), Some(title), Some(status)) = (&source.code, &source.title, &source.status) else {
        return Ok(Value::Null);
    };
    let granted = matches!(status.as_str(), "approved" | "closed");
    let amount = if granted { &source.approved } else { &source.requested };
    Ok(json!({
        "code": code,
        "title": title,
        "status": status,
        "amount": amount.as_ref().map(money).transpose()?,
        "basis": if granted { "approved" } else { "requested" },
    }))
}

async fn view(ctx: &Ctx, db: &mut PgConnection) -> Result<Value, Stop> {
    let plan = plan(ctx, db).await?;
    let frame = case::frame_total(ctx, db, &plan.markup_allowance).await?;
    let sources: Vec<Source> = sqlx::query_as(
        "SELECT s.id, s.kind, s.name, s.amount::text AS amount, s.interest_rate_pct::text AS interest_rate_pct, \
                s.funding_application_id, s.notes, a.code, a.title, a.status, \
                a.approved_amount::text AS approved, a.requested_amount::text AS requested \
           FROM oe_economics_funding_source s \
           LEFT JOIN oe_funding_application a ON a.id = s.funding_application_id AND a.project_id = s.project_id \
          WHERE s.project_id = $1 ORDER BY s.sort_order, s.created_at",
    )
    .bind(ctx.project()?)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let tranches: Vec<Tranche> = sqlx::query_as(
        "SELECT id, source_id, due_on, amount::text AS amount, status, condition, drawn_on \
           FROM oe_economics_tranche WHERE project_id = $1 ORDER BY due_on, created_at",
    )
    .bind(ctx.project()?)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    let flows = case::flows(ctx, db, &frame).await?;

    let mut invested = Wide::default();
    for (_, flow) in flows.iter().filter(|(_, flow)| flow.kind == "investment") {
        let years = flow.yearly()?;
        invested = invested.plus(&total(years.iter().map(|(_, amount)| amount), USUAL), USUAL);
    }
    // Without an investment line the cost frame itself is the money to find.
    let requirement = if invested.is_positive() { invested } else { frame };
    let found = total(sources.iter().map(|source| &source.amount), USUAL);
    let above_zero = |value: Wide| if value.is_positive() { value } else { Wide::default() };
    let shortfall = above_zero(requirement.minus(&found, USUAL));
    let surplus = above_zero(found.minus(&requirement, USUAL));

    let mut shown = Vec::with_capacity(sources.len());
    for source in &sources {
        let mine: Vec<&Tranche> = tranches.iter().filter(|tranche| tranche.source_id == source.id).collect();
        let counted = total(mine.iter().filter(|one| one.status != "cancelled").map(|one| &one.amount), USUAL);
        let mut calls = Vec::with_capacity(mine.len());
        for one in mine {
            calls.push(json!({
                "id": one.id,
                "due_on": one.due_on,
                "amount": money(&one.amount)?,
                "status": one.status,
                "condition": one.condition,
                "drawn_on": one.drawn_on,
            }));
        }
        shown.push(json!({
            "id": source.id,
            "kind": source.kind,
            "name": source.name,
            "amount": money(&source.amount)?,
            "share_pct": ratio(pct_of(&source.amount, &found)?.as_ref(), 2)?,
            "interest_rate_pct": ratio(source.interest_rate_pct.as_ref(), 4)?,
            "funding_application_id": source.funding_application_id,
            "award": award(source)?,
            "notes": source.notes,
            "tranche_total": money(&counted)?,
            "tranches": calls,
        }));
    }
    Ok(json!({
        "currency": plan.currency,
        "requirement": money(&requirement)?,
        "coverage": {
            "sources_total": money(&found)?,
            "shortfall": money(&shortfall)?,
            "surplus": money(&surplus)?,
            "covered": shortfall.is_zero() && requirement.is_positive(),
            "coverage_pct": ratio(pct_of(&found, &requirement)?.as_ref(), 2)?,
        },
        "sources": shown,
    }))
}

async fn get_financing(ctx: Ctx, _: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&view(&ctx, &mut db).await?)
}

/// `_application`: the application has to be one of the project.
async fn application(ctx: &Ctx, change: &mut Change, application: &str) -> Result<(), Stop> {
    let known: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_funding_application WHERE id = $1 AND project_id = $2)")
            .bind(application)
            .bind(ctx.project()?)
            .fetch_one(change.db())
            .await?;
    if known { Ok(()) } else { missing(ctx, "funding_application_not_found") }
}

struct NewSource {
    kind: String,
    name: String,
    amount: Num,
    interest_rate: Option<Num>,
    application: Option<String>,
    notes: String,
}

impl Input for NewSource {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["kind", "name", "amount", "interest_rate_pct", "funding_application_id", "notes"])?;
        Ok(Self {
            kind: body.get("kind", one_of(&KINDS))?.required()?,
            name: body.get("name", stripped(0, 255))?.or(String::new())?,
            amount: body.get("amount", money_sent)?.or(Num::ZERO)?,
            interest_rate: body.get("interest_rate_pct", rate_sent)?.optional(),
            application: body.get("funding_application_id", id)?.optional(),
            notes: body.get("notes", stripped(0, 2000))?.or(String::new())?,
        })
    }
}

async fn add_source(ctx: Ctx, _: Principal, new: NewSource, mut change: Change) -> Result<Written, Stop> {
    editable(&ctx, &mut change).await?;
    if let Some(wanted) = &new.application {
        application(&ctx, &mut change, wanted).await?;
    }
    let sort_order = next_sort(
        &ctx,
        &mut change,
        "SELECT COALESCE(MAX(sort_order), 0) FROM oe_economics_funding_source WHERE project_id = $1",
    )
    .await?;
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_economics_funding_source \
         (id, created_at, updated_at, project_id, kind, name, amount, interest_rate_pct, funding_application_id, \
          notes, sort_order) \
         SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6::text::numeric, $7, $8, $9 FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(ctx.project()?)
    .bind(&new.kind)
    .bind(&new.name)
    .bind(new.amount.to_string())
    .bind(new.interest_rate.map(|rate| rate.to_string()))
    .bind(&new.application)
    .bind(&new.notes)
    .bind(sort_order)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&view(&ctx, change.db()).await?)?.created();
    Ok(done(change, reply, SOURCE, &row, "source_added"))
}

/// A change of a source. Python passes over a field that is null as over one that is missing.
struct SourceChange {
    kind: Option<String>,
    name: Option<String>,
    amount: Option<Num>,
    interest_rate: Option<Num>,
    application: Option<String>,
    clear_application: bool,
    notes: Option<String>,
}

impl Input for SourceChange {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&[
            "kind",
            "name",
            "amount",
            "interest_rate_pct",
            "funding_application_id",
            "clear_funding_application",
            "notes",
        ])?;
        Ok(Self {
            kind: body.get("kind", one_of(&KINDS))?.optional(),
            name: body.get("name", stripped(0, 255))?.optional(),
            amount: body.get("amount", money_sent)?.optional(),
            interest_rate: body.get("interest_rate_pct", rate_sent)?.optional(),
            application: body.get("funding_application_id", id)?.optional(),
            clear_application: body.get("clear_funding_application", flag)?.or(false)?,
            notes: body.get("notes", stripped(0, 2000))?.optional(),
        })
    }
}

async fn patch_source(ctx: Ctx, _: Principal, sent: SourceChange, mut change: Change) -> Result<Written, Stop> {
    editable(&ctx, &mut change).await?;
    let row = ctx.id("source_id")?;
    let old = sqlx::query(
        "SELECT kind, name, amount::text AS amount, interest_rate_pct::text AS interest_rate_pct, \
                funding_application_id, notes \
           FROM oe_economics_funding_source WHERE project_id = $1 AND id = $2 FOR UPDATE",
    )
    .bind(ctx.project()?)
    .bind(row)
    .fetch_optional(change.db())
    .await?;
    let Some(old) = old else { return missing(&ctx, "source_not_found") };
    if let Some(wanted) = &sent.application {
        application(&ctx, &mut change, wanted).await?;
    }
    let mut update = Update::new("oe_economics_funding_source");
    if sent.clear_application || sent.application.is_some() {
        let held: Option<String> = old.try_get("funding_application_id").map_err(failed)?;
        update.set("funding_application_id", &held, sent.application);
    }
    set_text(&mut update, &old, "kind", sent.kind)?;
    set_text(&mut update, &old, "name", sent.name)?;
    set_num(&mut update, &old, "amount", sent.amount)?;
    set_num(&mut update, &old, "interest_rate_pct", sent.interest_rate)?;
    set_text(&mut update, &old, "notes", sent.notes)?;
    update.run(row, change.db()).await?;
    let reply = Reply::json(&view(&ctx, change.db()).await?)?;
    Ok(done(change, reply, SOURCE, row, "source_changed"))
}

async fn delete_source(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    editable(&ctx, &mut change).await?;
    let row = ctx.id("source_id")?;
    let drawn: Option<bool> = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_economics_tranche t \
                         WHERE t.source_id = s.id AND t.project_id = s.project_id AND t.status = 'drawn') \
           FROM oe_economics_funding_source s WHERE s.project_id = $1 AND s.id = $2 FOR UPDATE",
    )
    .bind(ctx.project()?)
    .bind(row)
    .fetch_optional(change.db())
    .await?;
    match drawn {
        None => return missing(&ctx, "source_not_found"),
        Some(true) => return conflict(&ctx, "source_has_drawn_tranches"),
        Some(false) => {}
    }
    // Its tranches go with it, by the foreign key.
    sqlx::query("DELETE FROM oe_economics_funding_source WHERE id = $1").bind(row).execute(change.db()).await?;
    let reply = Reply::json(&view(&ctx, change.db()).await?)?;
    Ok(done(change, reply, SOURCE, row, "source_deleted"))
}

struct NewTranche {
    due_on: String,
    amount: Num,
    condition: String,
}

impl Input for NewTranche {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["due_on", "amount", "condition"])?;
        Ok(Self {
            due_on: body.get("due_on", day_sent)?.required()?,
            amount: body.get("amount", money_sent)?.required()?,
            condition: body.get("condition", stripped(0, 2000))?.or(String::new())?,
        })
    }
}

async fn add_tranche(ctx: Ctx, _: Principal, new: NewTranche, mut change: Change) -> Result<Written, Stop> {
    editable(&ctx, &mut change).await?;
    let source = ctx.id("source_id")?;
    let known: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_economics_funding_source WHERE project_id = $1 AND id = $2)",
    )
    .bind(ctx.project()?)
    .bind(source)
    .fetch_one(change.db())
    .await?;
    if !known {
        return missing(&ctx, "source_not_found");
    }
    let row = new_id();
    sqlx::query(
        "INSERT INTO oe_economics_tranche \
         (id, created_at, updated_at, project_id, source_id, due_on, amount, status, condition) \
         SELECT $1, t, t, $2, $3, $4, $5::text::numeric, 'planned', $6 FROM clock_timestamp() t",
    )
    .bind(&row)
    .bind(ctx.project()?)
    .bind(source)
    .bind(&new.due_on)
    .bind(new.amount.to_string())
    .bind(&new.condition)
    .execute(change.db())
    .await?;
    let reply = Reply::json(&view(&ctx, change.db()).await?)?.created();
    Ok(done(change, reply, TRANCHE, &row, "tranche_added"))
}

struct TrancheChange {
    /// Whether it names what only an open plan may change, be it with a null.
    moves: bool,
    due_on: Option<String>,
    amount: Option<Num>,
    status: Option<String>,
    condition: Option<String>,
    drawn_on: Option<String>,
}

impl Input for TrancheChange {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        body.only_known(&["due_on", "amount", "status", "condition", "drawn_on"])?;
        let due_on = body.get("due_on", day_sent)?.sent();
        let amount = body.get("amount", money_sent)?.sent();
        Ok(Self {
            moves: due_on.is_some() || amount.is_some(),
            due_on: due_on.flatten(),
            amount: amount.flatten(),
            status: body.get("status", one_of(&STATES))?.optional(),
            condition: body.get("condition", stripped(0, 2000))?.optional(),
            drawn_on: body.get("drawn_on", day_sent)?.optional(),
        })
    }
}

async fn patch_tranche(ctx: Ctx, _: Principal, mut sent: TrancheChange, mut change: Change) -> Result<Written, Stop> {
    let plan = locked(&ctx, &mut change).await?;
    let row = ctx.id("tranche_id")?;
    let old = sqlx::query(
        "SELECT due_on, amount::text AS amount, status, condition, drawn_on \
           FROM oe_economics_tranche WHERE project_id = $1 AND id = $2 FOR UPDATE",
    )
    .bind(ctx.project()?)
    .bind(row)
    .fetch_optional(change.db())
    .await?;
    let Some(old) = old else { return missing(&ctx, "tranche_not_found") };
    // That money was drawn is a fact and can be told while the plan is approved.
    if sent.moves {
        open(&ctx, &plan)?;
    }
    if sent.status.as_deref() == Some("drawn") && sent.drawn_on.is_none() {
        let held: Option<String> = old.try_get("drawn_on").map_err(failed)?;
        if held.is_none_or(|day| day.is_empty()) {
            sent.drawn_on = Some(change.now().await?[..10].to_owned());
        }
    }
    let mut update = Update::new("oe_economics_tranche");
    set_text(&mut update, &old, "due_on", sent.due_on)?;
    set_num(&mut update, &old, "amount", sent.amount)?;
    set_text(&mut update, &old, "status", sent.status)?;
    set_text(&mut update, &old, "condition", sent.condition)?;
    set_optional(&mut update, &old, "drawn_on", sent.drawn_on)?;
    update.run(row, change.db()).await?;
    let reply = Reply::json(&view(&ctx, change.db()).await?)?;
    Ok(done(change, reply, TRANCHE, row, "tranche_changed"))
}

async fn delete_tranche(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    editable(&ctx, &mut change).await?;
    let row = ctx.id("tranche_id")?;
    let status: Option<String> =
        sqlx::query_scalar("SELECT status FROM oe_economics_tranche WHERE project_id = $1 AND id = $2 FOR UPDATE")
            .bind(ctx.project()?)
            .bind(row)
            .fetch_optional(change.db())
            .await?;
    match status.as_deref() {
        None => return missing(&ctx, "tranche_not_found"),
        Some("drawn") => return conflict(&ctx, "tranche_drawn"),
        Some(_) => {}
    }
    sqlx::query("DELETE FROM oe_economics_tranche WHERE id = $1").bind(row).execute(change.db()).await?;
    let reply = Reply::json(&view(&ctx, change.db()).await?)?;
    Ok(done(change, reply, TRANCHE, row, "tranche_deleted"))
}

pub fn declare(module: Module, read: Access, edit: Access) -> Module {
    let source = at!("financing/sources/{source_id}");
    let tranche = at!("financing/tranches/{tranche_id}");
    let tranches = at!("financing/sources/{source_id}/tranches");
    module
        .get("get_financing", at!("financing"), read, State::On, get_financing)
        .write_body("add_source", Method::POST, at!("financing/sources"), edit, State::On, add_source)
        .write_body("patch_source", Method::PATCH, source, edit, State::On, patch_source)
        .write("delete_source", Method::DELETE, source, edit, State::On, delete_source)
        .write_body("add_tranche", Method::POST, tranches, edit, State::On, add_tranche)
        .write_body("patch_tranche", Method::PATCH, tranche, edit, State::On, patch_tranche)
        .write("delete_tranche", Method::DELETE, tranche, edit, State::On, delete_tranche)
}
