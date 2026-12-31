//! Changes of a bundle, its projects and its lines. Publishing, awarding and calling off stay with Python.

use std::collections::HashMap;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{amount, decimal, flag, id, list, one_of, text},
    new_id,
    num::Num,
    projects,
};
use serde_json::Value;
use sqlx::PgConnection;

use crate::bundle::{self, Bundle, Line, Member, Preview, Share};
use crate::catalog::{hidden, open};

const KINDS: [&str; 2] = ["subcontract", "supply"];
const MODES: [&str; 2] = ["per_project_contracts", "framework_call_off"];
const EITHER: &str = "Give a discount or a lump sum, not both";

/// A decimal of so many digits and places whose bounds hold for the number as sent and as rounded.
fn figure(digits: u32, places: u32, holds: fn(Num) -> bool) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        amount(value).filter(|number| holds(*number))?;
        decimal(digits, places)(value).filter(|number| holds(*number))
    }
}

fn not_negative(number: Num) -> bool {
    !number.is_negative()
}

fn up_to_hundred(number: Num) -> bool {
    !number.is_negative() && number.compare(Num::HUNDRED).is_ok_and(std::cmp::Ordering::is_le)
}

fn below_hundred(number: Num) -> bool {
    !number.is_negative() && number.compare(Num::HUNDRED).is_ok_and(std::cmp::Ordering::is_lt)
}

fn percent(value: &Value) -> Option<Num> {
    figure(7, 4, below_hundred)(value)
}

fn money(value: &Value) -> Option<Num> {
    figure(18, 2, not_negative)(value)
}

fn four(value: &Value) -> Option<Num> {
    figure(18, 4, not_negative)(value)
}

fn upper(currency: &str) -> Result<String, Stop> {
    if !currency.is_ascii() {
        return Err(Stop::Forward("a currency in other letters"));
    }
    Ok(currency.to_ascii_uppercase().chars().take(3).collect())
}

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("Python keeps no history of bundles"), Events::Silent("and publishes no event"))
}

fn refused(status: StatusCode, detail: &'static str) -> Stop {
    Refusal::new(status, detail).into()
}

fn editable(bundle: &Bundle) -> Result<(), Stop> {
    if matches!(bundle.status.as_str(), "draft" | "published") {
        return Ok(());
    }
    Err(refused(StatusCode::CONFLICT, "An awarded or cancelled bundle cannot be changed"))
}

fn member(bundle: &Bundle, id: &str) -> Result<usize, Stop> {
    let at = bundle.projects.iter().position(|member| member.id == id);
    at.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Project is not part of this bundle"))
}

fn line_at(bundle: &Bundle, id: &str) -> Result<usize, Stop> {
    let at = bundle.lines.iter().position(|line| line.id == id);
    at.ok_or_else(|| refused(StatusCode::NOT_FOUND, "Line not found"))
}

/// Whether two amounts are another value, as SQLAlchemy compares them.
fn differs(old: Option<Num>, new: Option<Num>) -> Result<bool, Stop> {
    Ok(match (old, new) {
        (Some(old), Some(new)) => !old.compare(new)?.is_eq(),
        (None, None) => false,
        _ => true,
    })
}

fn set_amount(update: &mut Update, column: &'static str, old: Option<Num>, new: Option<Num>) -> Result<(), Stop> {
    if differs(old, new)? {
        update.put(column, new.map(|number| number.to_string()), "::text::numeric");
    }
    Ok(())
}

async fn answer(ctx: &Ctx, db: &mut PgConnection, bundle: &Bundle) -> Result<Reply, Stop> {
    Reply::json(&bundle::detail(ctx, db, bundle, None).await?)
}

pub struct NewBundle {
    title: String,
    description: String,
    kind: String,
    mode: String,
    currency: String,
    cost_code_standard: Option<String>,
    tolerance: Num,
}

impl Input for NewBundle {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            title: fields.get("title", text(1, 500))?.required()?,
            description: fields.get("description", text(0, 5000))?.or(String::new())?,
            kind: fields.get("kind", one_of(&KINDS))?.or(KINDS[0].into())?,
            mode: fields.get("mode", one_of(&MODES))?.or(MODES[0].into())?,
            currency: fields.get("currency", text(0, 3))?.or(String::new())?,
            cost_code_standard: fields.get("cost_code_standard", text(0, 40))?.optional(),
            tolerance: fields.get("budget_tolerance_pct", figure(7, 4, up_to_hundred))?.or(Num::ZERO)?,
        })
    }
}

async fn free_code(db: &mut PgConnection) -> Result<String, Stop> {
    let count: i64 =
        sqlx::query_scalar("SELECT count(id) FROM oe_central_purchasing_bundle").fetch_one(&mut *db).await?;
    let mut next = count + 1;
    loop {
        let code = format!("CPB-{next:04}");
        let taken: bool =
            sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_central_purchasing_bundle WHERE code = $1)")
                .bind(&code)
                .fetch_one(&mut *db)
                .await?;
        if !taken {
            return Ok(code);
        }
        next += 1;
    }
}

pub async fn create(ctx: Ctx, user: Principal, new: NewBundle, mut change: Change) -> Result<Written, Stop> {
    let bundle = Bundle {
        id: new_id(),
        code: free_code(change.db()).await?,
        title: new.title,
        description: new.description,
        kind: new.kind,
        mode: new.mode,
        status: "draft".into(),
        currency: upper(&new.currency)?,
        cost_code_standard: new.cost_code_standard,
        tolerance: new.tolerance,
        vendor_name: String::new(),
        subcontractor_id: None,
        contact_id: None,
        discount_pct: None,
        lump_sum: None,
        awarded_gross: None,
        awarded_net: None,
        awarded_at: None,
        created_by: Some(user.id),
        updated_at: String::new(),
        projects: Vec::new(),
        lines: Vec::new(),
    };
    sqlx::query(
        "INSERT INTO oe_central_purchasing_bundle (id, created_at, updated_at, code, title, description, kind, mode, \
         status, currency, cost_code_standard, budget_tolerance_pct, vendor_name, created_by, metadata) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, 'draft', $7, $8, $9::text::numeric, '', $10, '{}'::json \
         FROM clock_timestamp() now",
    )
    .bind(&bundle.id)
    .bind(&bundle.code)
    .bind(&bundle.title)
    .bind(&bundle.description)
    .bind(&bundle.kind)
    .bind(&bundle.mode)
    .bind(&bundle.currency)
    .bind(&bundle.cost_code_standard)
    .bind(bundle.tolerance.to_string())
    .bind(&bundle.created_by)
    .execute(change.db())
    .await?;
    let reply = answer(&ctx, change.db(), &bundle).await?.created();
    Ok(done(change, reply))
}

/// Each field as sent: nothing when it was not.
pub struct BundleChange {
    title: Option<Option<String>>,
    description: Option<Option<String>>,
    kind: Option<Option<String>>,
    mode: Option<Option<String>>,
    currency: Option<Option<String>>,
    cost_code_standard: Option<Option<String>>,
    tolerance: Option<Option<Num>>,
    vendor_name: Option<Option<String>>,
    subcontractor_id: Option<Option<String>>,
    contact_id: Option<Option<String>>,
    discount_pct: Option<Option<Num>>,
    lump_sum: Option<Option<Num>>,
    clear_discount: bool,
    clear_lump_sum: bool,
}

impl Input for BundleChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            title: fields.get("title", text(1, 500))?.sent(),
            description: fields.get("description", text(0, 5000))?.sent(),
            kind: fields.get("kind", one_of(&KINDS))?.sent(),
            mode: fields.get("mode", one_of(&MODES))?.sent(),
            currency: fields.get("currency", text(0, 3))?.sent(),
            cost_code_standard: fields.get("cost_code_standard", text(0, 40))?.sent(),
            tolerance: fields.get("budget_tolerance_pct", figure(7, 4, up_to_hundred))?.sent(),
            vendor_name: fields.get("vendor_name", text(0, 255))?.sent(),
            subcontractor_id: fields.get("subcontractor_id", id)?.sent(),
            contact_id: fields.get("contact_id", id)?.sent(),
            discount_pct: fields.get("discount_pct", percent)?.sent(),
            lump_sum: fields.get("lump_sum", money)?.sent(),
            clear_discount: fields.get("clear_discount", flag)?.or(false)?,
            clear_lump_sum: fields.get("clear_lump_sum", flag)?.or(false)?,
        })
    }
}

/// A `null` for a column that must hold something is an error Python words itself.
fn kept<T>(sent: Option<Option<T>>) -> Result<Option<T>, Stop> {
    match sent {
        Some(None) => Err(Stop::Forward("a null for a column that holds a value")),
        other => Ok(other.flatten()),
    }
}

pub async fn update(ctx: Ctx, user: Principal, new: BundleChange, mut change: Change) -> Result<Written, Stop> {
    let mut bundle = bundle::open(&ctx, &user, change.db(), true).await?;
    editable(&bundle)?;
    let mut update = Update::new("oe_central_purchasing_bundle");
    let currency = kept(new.currency)?.map(|currency| upper(&currency)).transpose()?;
    let texts = [
        ("title", &mut bundle.title, kept(new.title)?),
        ("description", &mut bundle.description, kept(new.description)?),
        ("kind", &mut bundle.kind, kept(new.kind)?),
        ("mode", &mut bundle.mode, kept(new.mode)?),
        ("currency", &mut bundle.currency, currency),
        ("vendor_name", &mut bundle.vendor_name, kept(new.vendor_name)?),
    ];
    for (column, held, sent) in texts {
        if let Some(value) = sent {
            update.set(column, held, value.clone());
            *held = value;
        }
    }
    let optional = [
        ("cost_code_standard", &mut bundle.cost_code_standard, new.cost_code_standard),
        ("subcontractor_id", &mut bundle.subcontractor_id, new.subcontractor_id),
        ("contact_id", &mut bundle.contact_id, new.contact_id),
    ];
    for (column, held, sent) in optional {
        if let Some(value) = sent {
            update.set(column, held, value.clone());
            *held = value;
        }
    }
    if let Some(value) = kept(new.tolerance)? {
        set_amount(&mut update, "budget_tolerance_pct", Some(bundle.tolerance), Some(value))?;
        bundle.tolerance = value;
    }
    let discount = if new.clear_discount { None } else { new.discount_pct.unwrap_or(bundle.discount_pct) };
    let lump = if new.clear_lump_sum { None } else { new.lump_sum.unwrap_or(bundle.lump_sum) };
    if discount.is_some() && lump.is_some() {
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, EITHER));
    }
    set_amount(&mut update, "discount_pct", bundle.discount_pct, discount)?;
    set_amount(&mut update, "lump_sum", bundle.lump_sum, lump)?;
    (bundle.discount_pct, bundle.lump_sum) = (discount, lump);
    update.run(&bundle.id, change.db()).await?;
    let reply = answer(&ctx, change.db(), &bundle).await?;
    Ok(done(change, reply))
}

pub struct Terms(Preview);

fn rates(value: &Value) -> Option<HashMap<String, Num>> {
    let one = |(key, rate): (&String, &Value)| Some((id(&Value::String(key.clone()))?, decimal(18, 4)(rate)?));
    value.as_object()?.iter().map(one).collect()
}

impl Input for Terms {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(Preview {
            discount_pct: fields.get("discount_pct", percent)?.optional(),
            lump_sum: fields.get("lump_sum", money)?.optional(),
            rates: fields.get("rates", rates)?.or(HashMap::new())?,
        }))
    }
}

pub async fn preview(ctx: Ctx, user: Principal, new: Terms, mut change: Change) -> Result<Written, Stop> {
    let bundle = bundle::open(&ctx, &user, change.db(), false).await?;
    if new.0.discount_pct.is_some() && new.0.lump_sum.is_some() {
        return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, EITHER));
    }
    let reply = Reply::json(&bundle::detail(&ctx, change.db(), &bundle, Some(&new.0)).await?)?;
    Ok(done(change, reply))
}

pub struct NewMember {
    project_id: String,
    budget_amount: Option<Num>,
}

impl Input for NewMember {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            project_id: fields.get("project_id", id)?.required()?,
            budget_amount: fields.get("budget_amount", money)?.optional(),
        })
    }
}

pub async fn add_project(ctx: Ctx, user: Principal, new: NewMember, mut change: Change) -> Result<Written, Stop> {
    projects::check(&ctx.pool, &new.project_id, &user, Rule::Shared).await?;
    let mut bundle = bundle::open(&ctx, &user, change.db(), true).await?;
    editable(&bundle)?;
    if bundle.projects.iter().any(|member| member.project_id == new.project_id) {
        return Err(refused(StatusCode::CONFLICT, "The project is already in this bundle"));
    }
    let (legal_entity_id, currency): (Option<String>, Option<String>) =
        sqlx::query_as("SELECT legal_entity_id, currency FROM oe_projects_project WHERE id = $1")
            .bind(&new.project_id)
            .fetch_optional(change.db())
            .await?
            .ok_or_else(|| refused(StatusCode::NOT_FOUND, "Project not found"))?;
    let member = Member { id: new_id(), project_id: new.project_id, legal_entity_id, budget_amount: new.budget_amount };
    let order = i32::try_from(bundle.projects.len()).map_err(|_| Stop::Forward("too many projects"))?;
    sqlx::query(
        "INSERT INTO oe_central_purchasing_project (id, created_at, updated_at, bundle_id, project_id, \
         legal_entity_id, budget_amount, order_index) \
         SELECT $1, now, now, $2, $3, $4, $5::text::numeric, $6 FROM clock_timestamp() now",
    )
    .bind(&member.id)
    .bind(&bundle.id)
    .bind(&member.project_id)
    .bind(&member.legal_entity_id)
    .bind(member.budget_amount.map(|number| number.to_string()))
    .bind(order)
    .execute(change.db())
    .await?;
    bundle.projects.push(member);
    if bundle.currency.is_empty() {
        let currency = upper(currency.as_deref().unwrap_or(""))?;
        let mut update = Update::new("oe_central_purchasing_bundle");
        update.set("currency", &bundle.currency, currency.clone());
        update.run(&bundle.id, change.db()).await?;
        bundle.currency = currency;
    }
    let reply = answer(&ctx, change.db(), &bundle).await?;
    Ok(done(change, reply))
}

pub struct MemberChange {
    budget_amount: Option<Num>,
    clear_budget: bool,
}

impl Input for MemberChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            budget_amount: fields.get("budget_amount", money)?.optional(),
            clear_budget: fields.get("clear_budget", flag)?.or(false)?,
        })
    }
}

pub async fn update_project(ctx: Ctx, user: Principal, new: MemberChange, mut change: Change) -> Result<Written, Stop> {
    let mut bundle = bundle::open(&ctx, &user, change.db(), true).await?;
    editable(&bundle)?;
    let at = member(&bundle, ctx.id("bp_id")?)?;
    let member = &mut bundle.projects[at];
    let budget = if new.clear_budget { None } else { new.budget_amount.or(member.budget_amount) };
    let mut update = Update::new("oe_central_purchasing_project");
    set_amount(&mut update, "budget_amount", member.budget_amount, budget)?;
    member.budget_amount = budget;
    update.run(&member.id, change.db()).await?;
    let reply = answer(&ctx, change.db(), &bundle).await?;
    Ok(done(change, reply))
}

pub async fn remove_project(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let mut bundle = bundle::open(&ctx, &user, change.db(), true).await?;
    editable(&bundle)?;
    let at = member(&bundle, ctx.id("bp_id")?)?;
    let gone = bundle.projects.remove(at);
    for line in &mut bundle.lines {
        line.shares.retain(|share| share.bundle_project_id != gone.id);
    }
    sqlx::query("DELETE FROM oe_central_purchasing_share WHERE bundle_project_id = $1")
        .bind(&gone.id)
        .execute(change.db())
        .await?;
    sqlx::query("DELETE FROM oe_central_purchasing_project WHERE id = $1").bind(&gone.id).execute(change.db()).await?;
    let reply = answer(&ctx, change.db(), &bundle).await?;
    Ok(done(change, reply))
}

pub struct ShareInput {
    bundle_project_id: String,
    quantity: Option<Num>,
    /// Sent as `null` is another thing than not sent.
    cost_line_id: Option<Option<String>>,
}

fn share(value: &Value) -> Option<ShareInput> {
    let fields = Fields::of(value)?;
    Some(ShareInput {
        bundle_project_id: fields.get("bundle_project_id", id).ok()?.required().ok()?,
        quantity: fields.get("quantity", four).ok()?.optional(),
        cost_line_id: fields.get("cost_line_id", id).ok()?.sent(),
    })
}

fn shares(value: &Value) -> Option<Vec<ShareInput>> {
    list(0, usize::MAX, share)(value)
}

/// `_norm_code`
fn code_of(text: &str) -> Result<String, Stop> {
    if !text.is_ascii() || text.chars().any(|c| ('\u{1c}'..='\u{1f}').contains(&c)) {
        return Err(Stop::Forward("a cost code in other letters"));
    }
    let joined = text.split_whitespace().collect::<String>().to_ascii_uppercase();
    Ok(joined.strip_prefix("KG").map(str::to_owned).unwrap_or(joined))
}

/// The one cost line of the project that has this cost code.
async fn match_cost_line(db: &mut PgConnection, project: &str, wanted: &str) -> Result<Option<String>, Stop> {
    let wanted = code_of(wanted)?;
    if wanted.is_empty() {
        return Ok(None);
    }
    let lines: Vec<(String, String)> =
        sqlx::query_as("SELECT id, code FROM oe_costmodel_cost_line WHERE project_id = $1")
            .bind(project)
            .fetch_all(db)
            .await?;
    let mut found = Vec::new();
    for (id, code) in lines {
        if code_of(&code)? == wanted {
            found.push(id);
        }
    }
    Ok(if found.len() == 1 { found.pop() } else { None })
}

async fn apply_shares(db: &mut PgConnection, bundle: &mut Bundle, at: usize, sent: &[ShareInput]) -> Result<(), Stop> {
    for item in sent {
        let project = bundle.projects[member(bundle, &item.bundle_project_id)?].project_id.clone();
        let line = &mut bundle.lines[at];
        let found = line.shares.iter().position(|share| share.bundle_project_id == item.bundle_project_id);
        let place = found.unwrap_or(line.shares.len());
        if found.is_none() {
            line.shares.push(Share {
                id: new_id(),
                line_id: line.id.clone(),
                bundle_project_id: item.bundle_project_id.clone(),
                quantity: None,
                cost_line_id: None,
            });
        }
        let mut cost_line = item.cost_line_id.clone().flatten();
        let wanted = line.cost_code.as_deref().filter(|code| !code.is_empty());
        if cost_line.is_none()
            && line.shares[place].cost_line_id.is_none()
            && let Some(wanted) = wanted
        {
            cost_line = match_cost_line(db, &project, wanted).await?;
        }
        let share = &mut line.shares[place];
        let cost_line =
            if cost_line.is_some() || item.cost_line_id.is_some() { cost_line } else { share.cost_line_id.clone() };
        if found.is_none() {
            sqlx::query(
                "INSERT INTO oe_central_purchasing_share (id, created_at, updated_at, line_id, bundle_project_id, \
                 quantity, cost_line_id) \
                 SELECT $1, now, now, $2, $3, $4::text::numeric, $5 FROM clock_timestamp() now",
            )
            .bind(&share.id)
            .bind(&share.line_id)
            .bind(&share.bundle_project_id)
            .bind(item.quantity.map(|number| number.to_string()))
            .bind(&cost_line)
            .execute(&mut *db)
            .await?;
        } else {
            let mut update = Update::new("oe_central_purchasing_share");
            set_amount(&mut update, "quantity", share.quantity, item.quantity)?;
            update.set("cost_line_id", &share.cost_line_id, cost_line.clone());
            update.run(&share.id, db).await?;
        }
        share.quantity = item.quantity;
        share.cost_line_id = cost_line;
    }
    Ok(())
}

pub struct NewLine {
    code: String,
    description: String,
    unit: String,
    quantity: Num,
    unit_rate: Option<Num>,
    cost_code: Option<String>,
    shares: Vec<ShareInput>,
}

impl Input for NewLine {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", text(0, 80))?.or(String::new())?,
            description: fields.get("description", text(0, 5000))?.or(String::new())?,
            unit: fields.get("unit", text(0, 20))?.or(String::new())?,
            quantity: fields.get("quantity", four)?.required()?,
            unit_rate: fields.get("unit_rate", four)?.optional(),
            cost_code: fields.get("cost_code", text(0, 40))?.optional(),
            shares: fields.get("shares", shares)?.optional().unwrap_or_default(),
        })
    }
}

pub async fn add_line(ctx: Ctx, user: Principal, new: NewLine, mut change: Change) -> Result<Written, Stop> {
    let mut bundle = bundle::open(&ctx, &user, change.db(), true).await?;
    editable(&bundle)?;
    let line = Line {
        id: new_id(),
        order_index: i32::try_from(bundle.lines.len()).map_err(|_| Stop::Forward("too many lines"))?,
        code: new.code,
        description: new.description,
        unit: new.unit,
        quantity: new.quantity,
        unit_rate: new.unit_rate,
        cost_code: new.cost_code,
        shares: Vec::new(),
    };
    sqlx::query(
        "INSERT INTO oe_central_purchasing_line (id, created_at, updated_at, bundle_id, order_index, code, \
         description, unit, quantity, unit_rate, cost_code) \
         SELECT $1, now, now, $2, $3, $4, $5, $6, $7::text::numeric, $8::text::numeric, $9 FROM clock_timestamp() now",
    )
    .bind(&line.id)
    .bind(&bundle.id)
    .bind(line.order_index)
    .bind(&line.code)
    .bind(&line.description)
    .bind(&line.unit)
    .bind(line.quantity.to_string())
    .bind(line.unit_rate.map(|number| number.to_string()))
    .bind(&line.cost_code)
    .execute(change.db())
    .await?;
    bundle.lines.push(line);
    let at = bundle.lines.len() - 1;
    apply_shares(change.db(), &mut bundle, at, &new.shares).await?;
    let reply = answer(&ctx, change.db(), &bundle).await?;
    Ok(done(change, reply))
}

/// A `null` leaves the value as it is.
pub struct LineChange {
    code: Option<String>,
    description: Option<String>,
    unit: Option<String>,
    quantity: Option<Num>,
    unit_rate: Option<Num>,
    cost_code: Option<String>,
    clear_rate: bool,
    shares: Option<Vec<ShareInput>>,
}

impl Input for LineChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            code: fields.get("code", text(0, 80))?.optional(),
            description: fields.get("description", text(0, 5000))?.optional(),
            unit: fields.get("unit", text(0, 20))?.optional(),
            quantity: fields.get("quantity", four)?.optional(),
            unit_rate: fields.get("unit_rate", four)?.optional(),
            cost_code: fields.get("cost_code", text(0, 40))?.optional(),
            clear_rate: fields.get("clear_rate", flag)?.or(false)?,
            shares: fields.get("shares", shares)?.optional(),
        })
    }
}

pub async fn update_line(ctx: Ctx, user: Principal, new: LineChange, mut change: Change) -> Result<Written, Stop> {
    let mut bundle = bundle::open(&ctx, &user, change.db(), true).await?;
    editable(&bundle)?;
    let at = line_at(&bundle, ctx.id("line_id")?)?;
    let line = &mut bundle.lines[at];
    let mut update = Update::new("oe_central_purchasing_line");
    let texts = [
        ("code", &mut line.code, new.code),
        ("description", &mut line.description, new.description),
        ("unit", &mut line.unit, new.unit),
    ];
    for (column, held, sent) in texts {
        if let Some(value) = sent {
            update.set(column, held, value.clone());
            *held = value;
        }
    }
    if let Some(value) = new.cost_code {
        update.set("cost_code", &line.cost_code, Some(value.clone()));
        line.cost_code = Some(value);
    }
    let quantity = new.quantity.unwrap_or(line.quantity);
    set_amount(&mut update, "quantity", Some(line.quantity), Some(quantity))?;
    line.quantity = quantity;
    let rate = if new.clear_rate { None } else { new.unit_rate.or(line.unit_rate) };
    set_amount(&mut update, "unit_rate", line.unit_rate, rate)?;
    line.unit_rate = rate;
    update.run(&line.id, change.db()).await?;
    if let Some(sent) = &new.shares {
        apply_shares(change.db(), &mut bundle, at, sent).await?;
    }
    let reply = answer(&ctx, change.db(), &bundle).await?;
    Ok(done(change, reply))
}

pub async fn delete_line(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let mut bundle = bundle::open(&ctx, &user, change.db(), true).await?;
    editable(&bundle)?;
    let at = line_at(&bundle, ctx.id("line_id")?)?;
    let gone = bundle.lines.remove(at);
    sqlx::query("DELETE FROM oe_central_purchasing_share WHERE line_id = $1")
        .bind(&gone.id)
        .execute(change.db())
        .await?;
    sqlx::query("DELETE FROM oe_central_purchasing_line WHERE id = $1").bind(&gone.id).execute(change.db()).await?;
    for (place, line) in (0i32..).zip(&mut bundle.lines) {
        if line.order_index != place {
            let mut update = Update::new("oe_central_purchasing_line");
            update.put("order_index", place, "");
            update.run(&line.id, change.db()).await?;
            line.order_index = place;
        }
    }
    let reply = answer(&ctx, change.db(), &bundle).await?;
    Ok(done(change, reply))
}

const REMOVABLE: &str = "SELECT created_by, status FROM oe_central_purchasing_bundle WHERE id = $1 FOR UPDATE";

pub(crate) async fn delete_bundle(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let bundle = ctx.id("bundle_id")?;
    let row: Option<(Option<String>, String)> =
        sqlx::query_as(REMOVABLE).bind(bundle).fetch_optional(change.db()).await?;
    let (creator, status) = row.ok_or_else(hidden)?;
    open(&ctx, &user, bundle, creator.as_deref()).await?;
    if status == "awarded" {
        return Err(Refusal::new(StatusCode::CONFLICT, "An awarded bundle cannot be deleted").into());
    }
    // Projects, lines, shares and splits go with it by the cascades of the tables.
    sqlx::query("DELETE FROM oe_central_purchasing_bundle WHERE id = $1").bind(bundle).execute(change.db()).await?;
    Ok(change.done(
        Reply::nothing(),
        History::Silent("Python writes no history for a bundle"),
        Events::Silent("Python publishes nothing"),
    ))
}
