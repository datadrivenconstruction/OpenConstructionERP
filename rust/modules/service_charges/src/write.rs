//! The changes to budgets and their lines, and the removal of keys and associations. Python keeps
//! no history of them and publishes no event. A record that is not there is Python's to refuse.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Field, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{amount, decimal, id, list, one_of, stripped, text, whole},
    new_id,
    num::Num,
    projects,
    stored::{Id, failed},
};

use crate::{BUDGET_BY_ID, Budget, BudgetLine, BudgetRow, LINES_OF_BUDGET, with_lines_of};

const BUDGETS: &str = "oe_service_charges_budget";
const LINES: &str = "oe_service_charges_budget_line";
const FREQUENCIES: [&str; 4] = ["annual", "semiannual", "quarterly", "monthly"];

fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("Python keeps none"), Events::Silent("nor publishes an event"))
}

fn refusal(status: StatusCode, detail: impl Into<String>) -> Stop {
    Refusal::new(status, detail.into()).into()
}

fn gone() -> Stop {
    Stop::Forward("Python translates this refusal")
}

fn no_line() -> Stop {
    refusal(StatusCode::NOT_FOUND, "Budget line not found")
}

/// A field that may be left out but that takes no `null`.
fn kept<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Absent => Ok(None),
        Field::Is(value) => Ok(Some(value)),
        Field::Null => Err(Stop::Forward("a null for a column that takes none")),
    }
}

/// `Decimal`, `ge=0`, `max_digits=18`, `decimal_places=2`. More places are refused by Python, where
/// `decimal` would round them.
fn money(value: &serde_json::Value) -> Option<Num> {
    amount(value).filter(|sent| sent.places() <= 2 && !sent.is_negative()).and_then(|_| decimal(18, 2)(value))
}

#[derive(sqlx::FromRow)]
pub(crate) struct StoredBudget {
    project_id: String,
    pub(crate) association_id: String,
    pub(crate) status: String,
    pub(crate) demand_frequency: String,
    pub(crate) default_key_id: Option<String>,
    notes: Option<String>,
}

/// The budget, locked, once the caller may open its project.
pub(crate) async fn stored_budget(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    budget: &str,
) -> Result<StoredBudget, Stop> {
    let row: Option<StoredBudget> = sqlx::query_as(
        "SELECT project_id, association_id, status, demand_frequency, default_key_id, notes \
         FROM oe_service_charges_budget WHERE id = $1 FOR UPDATE",
    )
    .bind(budget)
    .fetch_optional(change.db())
    .await?;
    let row = row.ok_or_else(gone)?;
    projects::check(&ctx.pool, &row.project_id, user, Rule::Shared).await?;
    Ok(row)
}

pub(crate) fn draft_only(status: &str) -> Result<(), Stop> {
    if status == "draft" {
        return Ok(());
    }
    Err(refusal(StatusCode::CONFLICT, "Only a draft budget can change"))
}

async fn key_of(change: &mut Change, association: &str, key: Option<&str>) -> Result<(), Stop> {
    let Some(key) = key else { return Ok(()) };
    let owner: Option<String> = sqlx::query_scalar("SELECT association_id FROM oe_service_charges_key WHERE id = $1")
        .bind(key)
        .fetch_optional(change.db())
        .await?;
    if owner.as_deref() == Some(association) {
        return Ok(());
    }
    Err(refusal(StatusCode::UNPROCESSABLE_ENTITY, "Key does not belong to the association"))
}

async fn has_category(change: &mut Change, budget: &str, category: &str, own: Option<&str>) -> Result<bool, Stop> {
    let holder: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_service_charges_budget_line WHERE budget_id = $1 AND category = $2")
            .bind(budget)
            .bind(category)
            .fetch_optional(change.db())
            .await?;
    Ok(holder.is_some() && holder.as_deref() != own)
}

pub(crate) struct NewLine {
    category: String,
    description: String,
    amount: Num,
    key: String,
}

impl NewLine {
    fn of(fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            category: fields.get("category", stripped(1, 100))?.required()?,
            description: fields.get("description", stripped(0, 500))?.or(String::new())?,
            amount: fields.get("amount", money)?.required()?,
            key: fields.get("key_id", id)?.required()?,
        })
    }
}

impl Input for NewLine {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Self::of(fields)
    }
}

/// Write one line and answer it with the amount as sent.
async fn insert_line(change: &mut Change, budget: &str, line: NewLine) -> Result<BudgetLine, Stop> {
    let ident = new_id();
    let amount = line.amount.to_string();
    sqlx::query(
        "INSERT INTO oe_service_charges_budget_line (id, created_at, updated_at, budget_id, category, \
         description, amount, key_id) SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6 FROM clock_timestamp() t",
    )
    .bind(&ident)
    .bind(budget)
    .bind(&line.category)
    .bind(&line.description)
    .bind(&amount)
    .bind(&line.key)
    .execute(change.db())
    .await?;
    Ok(BudgetLine {
        budget_id: budget.to_owned(),
        id: Id(ident),
        category: line.category,
        description: line.description,
        amount,
        key_id: Id(line.key),
    })
}

fn line_record(value: &serde_json::Value) -> Option<NewLine> {
    NewLine::of(&Fields::of(value)?).ok()
}

pub(crate) struct NewBudget {
    year: i32,
    frequency: String,
    default_key: Option<String>,
    notes: Option<String>,
    lines: Vec<NewLine>,
}

impl Input for NewBudget {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let year = fields.get("year", whole(1900, 2200))?.required()?;
        Ok(Self {
            year: i32::try_from(year).map_err(|_| Stop::Forward("a number out of range"))?,
            frequency: fields.get("demand_frequency", one_of(&FREQUENCIES))?.or("quarterly".to_owned())?,
            default_key: fields.get("default_key_id", id)?.optional(),
            notes: fields.get("notes", text(0, 5000))?.optional(),
            lines: fields.get("lines", list(0, 500, line_record))?.or(Vec::new())?,
        })
    }
}

pub(crate) async fn create_budget(
    ctx: Ctx,
    user: Principal,
    new: NewBudget,
    mut change: Change,
) -> Result<Written, Stop> {
    let association = ctx.id("association_id")?;
    // The lock keeps two budgets of one year apart.
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_service_charges_association WHERE id = $1 FOR UPDATE")
            .bind(association)
            .fetch_optional(change.db())
            .await?;
    let project = project.ok_or_else(gone)?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    let taken: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_service_charges_budget WHERE association_id = $1 AND year = $2")
            .bind(association)
            .bind(new.year)
            .fetch_optional(change.db())
            .await?;
    if taken.is_some() {
        let detail = format!("The association already has a budget for {}", new.year);
        return Err(refusal(StatusCode::CONFLICT, detail));
    }
    key_of(&mut change, association, new.default_key.as_deref()).await?;
    let mut total = Num::ZERO;
    for (at, line) in new.lines.iter().enumerate() {
        key_of(&mut change, association, Some(&line.key)).await?;
        if new.lines[..at].iter().any(|earlier| earlier.category == line.category) {
            return Err(Stop::Forward("a category twice"));
        }
        total = total.plus(line.amount)?;
    }
    let budget = new_id();
    sqlx::query(
        "INSERT INTO oe_service_charges_budget (id, created_at, updated_at, association_id, project_id, year, \
         status, demand_frequency, default_key_id, notes) \
         SELECT $1, t, t, $2, $3, $4, 'draft', $5, $6, $7 FROM clock_timestamp() t",
    )
    .bind(&budget)
    .bind(association)
    .bind(&project)
    .bind(new.year)
    .bind(&new.frequency)
    .bind(&new.default_key)
    .bind(&new.notes)
    .execute(change.db())
    .await?;
    let mut lines = Vec::with_capacity(new.lines.len());
    for line in new.lines {
        lines.push(insert_line(&mut change, &budget, line).await?);
    }
    let reply = Reply::json(&Budget {
        id: Id(budget),
        association_id: Id(association.to_owned()),
        year: new.year,
        status: "draft".to_owned(),
        demand_frequency: new.frequency,
        default_key_id: new.default_key.map(Id),
        approved_at: None,
        approved_by: None,
        notes: new.notes,
        lines,
        total: total.to_string(),
    })?
    .created();
    Ok(done(change, reply))
}

pub(crate) struct BudgetChange {
    frequency: Option<String>,
    default_key: Option<Option<String>>,
    notes: Option<Option<String>>,
}

impl Input for BudgetChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            frequency: kept(fields.get("demand_frequency", one_of(&FREQUENCIES))?)?,
            default_key: fields.get("default_key_id", id)?.sent(),
            notes: fields.get("notes", text(0, 5000))?.sent(),
        })
    }
}

pub(crate) async fn update_budget(
    ctx: Ctx,
    user: Principal,
    new: BudgetChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let budget = ctx.id("budget_id")?;
    let old = stored_budget(&ctx, &user, &mut change, budget).await?;
    draft_only(&old.status)?;
    let sent = new.default_key.as_ref().and_then(Option::as_deref);
    key_of(&mut change, &old.association_id, sent).await?;
    let mut update = Update::new(BUDGETS);
    if let Some(frequency) = new.frequency {
        update.set("demand_frequency", &old.demand_frequency, frequency);
    }
    if let Some(key) = new.default_key {
        update.set("default_key_id", &old.default_key_id, key);
    }
    if let Some(notes) = new.notes {
        update.set("notes", &old.notes, notes);
    }
    update.run(budget, change.db()).await?;
    let row: BudgetRow = sqlx::query_as(BUDGET_BY_ID).bind(budget).fetch_one(change.db()).await.map_err(failed)?;
    let lines: Vec<BudgetLine> =
        sqlx::query_as(LINES_OF_BUDGET).bind(vec![budget]).fetch_all(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&with_lines_of(row, lines))?;
    Ok(done(change, reply))
}

pub(crate) async fn delete_budget(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let budget = ctx.id("budget_id")?;
    let old = stored_budget(&ctx, &user, &mut change, budget).await?;
    draft_only(&old.status)?;
    // Lines, demands and the reconciliation go with it, as the database is told to.
    sqlx::query("DELETE FROM oe_service_charges_budget WHERE id = $1").bind(budget).execute(change.db()).await?;
    Ok(done(change, Reply::empty()))
}

pub(crate) async fn add_budget_line(
    ctx: Ctx,
    user: Principal,
    new: NewLine,
    mut change: Change,
) -> Result<Written, Stop> {
    let budget = ctx.id("budget_id")?;
    let old = stored_budget(&ctx, &user, &mut change, budget).await?;
    draft_only(&old.status)?;
    key_of(&mut change, &old.association_id, Some(&new.key)).await?;
    if has_category(&mut change, budget, &new.category, None).await? {
        return Err(refusal(StatusCode::CONFLICT, "The budget already has a line for this category"));
    }
    let line = insert_line(&mut change, budget, new).await?;
    let reply = Reply::json(&line)?.created();
    Ok(done(change, reply))
}

#[derive(sqlx::FromRow)]
struct StoredLine {
    budget_id: String,
    category: String,
    description: String,
    amount: String,
    key_id: String,
}

/// The line and its budget, the budget locked, once the caller may open its project.
async fn stored_line(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    line: &str,
) -> Result<(StoredLine, StoredBudget), Stop> {
    let budget: Option<String> =
        sqlx::query_scalar("SELECT budget_id FROM oe_service_charges_budget_line WHERE id = $1")
            .bind(line)
            .fetch_optional(change.db())
            .await?;
    let budget = stored_budget(ctx, user, change, &budget.ok_or_else(no_line)?).await?;
    let row: Option<StoredLine> = sqlx::query_as(
        "SELECT budget_id, category, description, amount::text AS amount, key_id \
         FROM oe_service_charges_budget_line WHERE id = $1 FOR UPDATE",
    )
    .bind(line)
    .fetch_optional(change.db())
    .await?;
    Ok((row.ok_or_else(no_line)?, budget))
}

pub(crate) struct LineChange {
    category: Option<String>,
    description: Option<String>,
    amount: Option<Num>,
    key: Option<String>,
}

impl Input for LineChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            category: kept(fields.get("category", stripped(1, 100))?)?,
            description: kept(fields.get("description", stripped(0, 500))?)?,
            amount: kept(fields.get("amount", money)?)?,
            key: kept(fields.get("key_id", id)?)?,
        })
    }
}

pub(crate) async fn update_budget_line(
    ctx: Ctx,
    user: Principal,
    new: LineChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let line = ctx.id("line_id")?;
    let (old, budget) = stored_line(&ctx, &user, &mut change, line).await?;
    draft_only(&budget.status)?;
    key_of(&mut change, &budget.association_id, new.key.as_deref()).await?;
    let mut update = Update::new(LINES);
    let category = new.category.unwrap_or_else(|| old.category.clone());
    if has_category(&mut change, &old.budget_id, &category, Some(line)).await? {
        return Err(Stop::Forward("a category taken already"));
    }
    update.set("category", &old.category, category.clone());
    let description = new.description.unwrap_or_else(|| old.description.clone());
    update.set("description", &old.description, description.clone());
    let key = new.key.unwrap_or_else(|| old.key_id.clone());
    update.set("key_id", &old.key_id, key.clone());
    let amount = match new.amount {
        None => old.amount,
        Some(sent) => {
            let stored = Num::read(&old.amount)?.ok_or(Stop::Forward("a stored number of another shape"))?;
            if !stored.compare(sent)?.is_eq() {
                update.put("amount", sent.to_string(), "::text::numeric");
            }
            sent.to_string()
        }
    };
    update.run(line, change.db()).await?;
    let reply = Reply::json(&BudgetLine {
        budget_id: old.budget_id,
        id: Id(line.to_owned()),
        category,
        description,
        amount,
        key_id: Id(key),
    })?;
    Ok(done(change, reply))
}

pub(crate) async fn delete_budget_line(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let line = ctx.id("line_id")?;
    let (_, budget) = stored_line(&ctx, &user, &mut change, line).await?;
    draft_only(&budget.status)?;
    sqlx::query("DELETE FROM oe_service_charges_budget_line WHERE id = $1").bind(line).execute(change.db()).await?;
    Ok(done(change, Reply::empty()))
}

pub(crate) async fn delete_key(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let key = ctx.id("key_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_service_charges_key WHERE id = $1 FOR UPDATE")
            .bind(key)
            .fetch_optional(change.db())
            .await?;
    projects::check(&ctx.pool, &project.ok_or_else(gone)?, &user, Rule::Shared).await?;
    let used: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_service_charges_budget_line WHERE key_id = $1 LIMIT 1")
            .bind(key)
            .fetch_optional(change.db())
            .await?;
    if used.is_some() {
        return Err(refusal(StatusCode::CONFLICT, "The key is used by a budget line"));
    }
    // Its lines go with it.
    sqlx::query("DELETE FROM oe_service_charges_key WHERE id = $1").bind(key).execute(change.db()).await?;
    Ok(done(change, Reply::empty()))
}

pub(crate) async fn delete_association(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let association = ctx.id("association_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_service_charges_association WHERE id = $1 FOR UPDATE")
            .bind(association)
            .fetch_optional(change.db())
            .await?;
    projects::check(&ctx.pool, &project.ok_or_else(gone)?, &user, Rule::Shared).await?;
    let statuses: Vec<String> =
        sqlx::query_scalar("SELECT status FROM oe_service_charges_budget WHERE association_id = $1 FOR UPDATE")
            .bind(association)
            .fetch_all(change.db())
            .await?;
    if statuses.iter().any(|status| status != "draft") {
        let detail = "An association with an approved budget cannot be deleted";
        return Err(refusal(StatusCode::CONFLICT, detail));
    }
    // Budgets first, their lines hold on to the keys that go with the association.
    for statement in [
        "DELETE FROM oe_service_charges_budget WHERE association_id = $1",
        "DELETE FROM oe_service_charges_association WHERE id = $1",
    ] {
        sqlx::query(statement).bind(association).execute(change.db()).await?;
    }
    Ok(done(change, Reply::empty()))
}
