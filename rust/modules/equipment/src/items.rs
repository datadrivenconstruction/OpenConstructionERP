//! Machines of a rate table: the preview of the formula, new and changed rows and the rule report.
//!
//! The failed rules of a row that is to be saved are worded by Python.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Reply, State, Stop, Update, Written,
    body::{amount, decimal, one_of, stripped},
    new_id,
    num::Num,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::{Value, json};

use crate::catalogues::{Inputs, Item, breakdown, number};
use crate::rates::{CONVENTIONS, Catalogue, NO_TABLE, TABLE_LOCK, superseded, table};
use crate::write::{done, locked, missing};

pub(crate) fn routes(module: Module) -> Module {
    let read = Access::Permission("equipment.read");
    let of =
        |permission| Access::NoProject { permission: Some(permission), reason: "a rate table belongs to no project" };
    let keep = of("equipment.update");
    let checked = of("equipment.read");
    let changed =
        Access::NoProject { permission: Some("equipment.update"), reason: "a rate table belongs to no project" };
    let preview = "/api/v1/equipment/rate-catalogues/preview/";
    let report = "/api/v1/equipment/rate-catalogues/{catalogue_id}/validation/";
    let items = "/api/v1/equipment/rate-catalogues/{catalogue_id}/items/";
    let item = "/api/v1/equipment/rate-catalogues/items/{item_id}";
    module
        .write_body("preview", Method::POST, preview, read, State::On, preview_rates)
        .get("validate_catalogue", report, checked, State::On, validate)
        .write_body("create_item", Method::POST, items, keep, State::On, create)
        .write_body("update_item", Method::PATCH, item, changed, State::On, update)
}

/// The numbers a rule or the formula reads, in the order of [`COLUMNS`].
type Numbers = [Option<Num>; 9];

const COLUMNS: [&str; 9] = [
    "value",
    "residual",
    "life_years",
    "months_per_year",
    "interest",
    "repair",
    "hours_per_month",
    "override_monthly_rate",
    "operating_cost_per_hour",
];

/// `Decimal18_4` and no less than zero for the last two, which the caller may leave out.
fn given(at: usize) -> impl Fn(&Value) -> Option<Num> {
    move |value| match at {
        0 | 1 => decimal(18, 4)(value),
        7 | 8 => decimal(18, 4)(value).filter(|number| !number.is_negative()),
        _ => amount(value),
    }
}

#[derive(Serialize)]
struct Issue {
    rule_id: &'static str,
    severity: &'static str,
    message: &'static str,
    field: Option<()>,
    row: Option<()>,
    details: Value,
}

/// The rules of `equipment_rates` that read the rows of a table, in the order they are registered.
fn issues(rows: &[(&str, Numbers)]) -> Result<Vec<Issue>, Stop> {
    let mut found = Vec::new();
    for (key, rule_id, severity, message) in RULES {
        for (code, numbers) in rows {
            if passes(key, numbers)? {
                continue;
            }
            let details = json!({"message_key": format!("validation.equip_rate.{key}"), "code": code});
            found.push(Issue { rule_id, severity, message, field: None, row: None, details });
        }
    }
    Ok(found)
}

const RULES: [(&str, &str, &str, &str); 6] = [
    ("life_not_positive", "equip_rate.life_not_positive", "error", "Useful life n must be greater than 0."),
    (
        "months_out_of_range",
        "equip_rate.months_out_of_range",
        "error",
        "Operating months per year must be between 1 and 12.",
    ),
    (
        "residual_exceeds_value",
        "equip_rate.residual_exceeds_value",
        "error",
        "Residual value is not lower than the value.",
    ),
    (
        "hours_not_positive",
        "equip_rate.hours_not_positive",
        "error",
        "Hours per month must be greater than 0 to derive an hourly rate.",
    ),
    ("interest_unusual", "equip_rate.interest_unusual", "warning", "Interest rate is negative or above 30% p.a."),
    ("repair_unusual", "equip_rate.repair_unusual", "warning", "Repair factor above 300% of value over life."),
];

/// A rule with nothing to look at passes, as Python then reports nothing.
fn passes(key: &str, numbers: &Numbers) -> Result<bool, Stop> {
    let [value, residual, life, months, interest, repair, hours, ..] = *numbers;
    let within = |number: Num, from: Num, to: Num| -> Result<bool, Stop> {
        Ok(number.compare(from)?.is_ge() && number.compare(to)?.is_le())
    };
    Ok(match key {
        "life_not_positive" => life.is_none_or(Num::is_positive),
        "months_out_of_range" => match months {
            Some(months) => within(months, Num::ONE, Num::new(12, 0))?,
            None => true,
        },
        "residual_exceeds_value" => match (value, residual) {
            (Some(value), Some(residual)) => residual.compare(value)?.is_lt(),
            _ => true,
        },
        "hours_not_positive" => hours.is_none_or(Num::is_positive),
        "interest_unusual" => match interest {
            Some(interest) => within(interest, Num::ZERO, Num::new(3, 1))?,
            None => true,
        },
        _ => match repair {
            Some(repair) => repair.compare(Num::new(3, 0))?.is_le(),
            None => true,
        },
    })
}

fn stored(row: &Inputs) -> Result<Numbers, Stop> {
    Ok([
        number(Some(&row.value))?,
        number(Some(&row.residual))?,
        number(Some(&row.life_years))?,
        number(Some(&row.months_per_year))?,
        number(Some(&row.interest))?,
        number(Some(&row.repair))?,
        number(row.hours_per_month.as_deref())?,
        number(row.override_monthly_rate.as_deref())?,
        number(row.operating_cost_per_hour.as_deref())?,
    ])
}

/// A row as the formula reads it. A missing input leaves the rates empty unless the month is set by hand.
fn inputs(numbers: &Numbers) -> Inputs {
    let text = |at: usize| numbers[at].map(|number| number.to_string());
    let whole = numbers[..6].iter().all(Option::is_some);
    // A life of zero is one the formula does not use.
    let or_zero = |at: usize| if whole { text(at).unwrap_or_default() } else { "0".to_owned() };
    Inputs {
        id: Id(String::new()),
        catalogue_id: Id(String::new()),
        code: String::new(),
        name: String::new(),
        category: String::new(),
        size_key: String::new(),
        value: or_zero(0),
        residual: or_zero(1),
        life_years: or_zero(2),
        months_per_year: or_zero(3),
        interest: or_zero(4),
        repair: or_zero(5),
        hours_per_month: text(6),
        override_monthly_rate: text(7),
        operating_cost_per_hour: text(8),
        assets: 0,
    }
}

pub struct Preview {
    numbers: Numbers,
    convention: String,
    working_days: Option<Num>,
}

impl Input for Preview {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut numbers: Numbers = [None; 9];
        for (at, number) in numbers.iter_mut().take(8).enumerate() {
            *number = fields.get(COLUMNS[at], amount)?.optional();
        }
        Ok(Self {
            numbers,
            convention: fields.get("interest_convention", one_of(&CONVENTIONS))?.or("average_value".to_owned())?,
            working_days: fields.get("working_days_per_month", amount)?.optional(),
        })
    }
}

async fn preview_rates(_: Ctx, _: Principal, asked: Preview, change: Change) -> Result<Written, Stop> {
    let issues = issues(&[("", asked.numbers)])?;
    let sound = !issues.iter().any(|issue| issue.severity == "error");
    let rates = if sound {
        breakdown(&inputs(&asked.numbers), &asked.convention, asked.working_days)?
    } else {
        Default::default()
    };
    let valid = sound && rates.monthly.is_some();
    done(change, Reply::json(&json!({"valid": valid, "rates": rates, "issues": issues}))?)
}

async fn validate(ctx: Ctx, _: Principal) -> oe_core::Outcome {
    let id = ctx.id("catalogue_id")?;
    let there: Option<String> = sqlx::query_scalar("SELECT id FROM oe_equipment_rate_catalogue WHERE id = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await?;
    there.ok_or_else(|| missing(NO_TABLE))?;
    let rows: Vec<Inputs> = sqlx::query_as(crate::catalogues::items!("WHERE i.catalogue_id = $1 ORDER BY i.code"))
        .bind(id)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let read = rows.iter().map(|row| Ok((row.code.as_str(), stored(row)?))).collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&issues(&read)?)
}

/// The table of a machine, which must be the newest of its family.
async fn editable(change: &mut Change, catalogue: &str) -> Result<Catalogue, Stop> {
    locked(change, TABLE_LOCK, catalogue, NO_TABLE).await?;
    let head = table(change, catalogue).await?;
    if head.superseded {
        return Err(superseded());
    }
    Ok(head)
}

/// The row as it is answered, rated from the numbers as given.
fn shown(head: &Catalogue, row: Inputs) -> Result<Item, Stop> {
    let rates = breakdown(&row, &head.interest_convention, number(head.working_days_per_month.as_deref())?)?;
    Ok(Item::of(row, head.is_synthetic, rates))
}

fn sound(code: &str, numbers: Numbers) -> Result<(), Stop> {
    if issues(&[(code, numbers)])?.iter().any(|issue| issue.severity == "error") {
        return Err(Stop::Forward("Python words the failed rules"));
    }
    Ok(())
}

pub struct NewItem {
    code: String,
    name: String,
    category: String,
    size_key: String,
    numbers: Numbers,
}

impl Input for NewItem {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let mut numbers: Numbers = [None; 9];
        for (at, number) in numbers.iter_mut().enumerate() {
            let field = fields.get(COLUMNS[at], given(at))?;
            *number = if at < 6 { Some(field.required()?) } else { field.optional() };
        }
        Ok(Self {
            code: fields.get("code", stripped(1, 50))?.required()?,
            name: fields.get("name", stripped(1, 255))?.required()?,
            category: fields.get("category", stripped(0, 100))?.or(String::new())?,
            size_key: fields.get("size_key", stripped(0, 50))?.or(String::new())?,
            numbers,
        })
    }
}

async fn create(ctx: Ctx, _: Principal, new: NewItem, mut change: Change) -> Result<Written, Stop> {
    let catalogue = ctx.id("catalogue_id")?.to_owned();
    let head = editable(&mut change, &catalogue).await?;
    let taken: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_equipment_rate_item WHERE catalogue_id = $1 AND code = $2")
            .bind(&catalogue)
            .bind(&new.code)
            .fetch_optional(change.db())
            .await?;
    if taken.is_some() {
        return Err(Stop::Forward("Python words the code that is taken"));
    }
    sound(&new.code, new.numbers)?;
    let mut row = inputs(&new.numbers);
    row.id = Id(new_id());
    row.catalogue_id = Id(catalogue);
    (row.code, row.name, row.category, row.size_key) = (new.code, new.name, new.category, new.size_key);
    let mut query = sqlx::query(
        "INSERT INTO oe_equipment_rate_item (id, created_at, updated_at, catalogue_id, code, name, category, \
         size_key, value, residual, life_years, months_per_year, interest, repair, hours_per_month, \
         override_monthly_rate, operating_cost_per_hour) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::numeric, $8::text::numeric, $9::text::numeric, \
         $10::text::numeric, $11::text::numeric, $12::text::numeric, $13::text::numeric, $14::text::numeric, \
         $15::text::numeric FROM clock_timestamp() t",
    )
    .bind(&row.id.0)
    .bind(&row.catalogue_id.0)
    .bind(&row.code)
    .bind(&row.name)
    .bind(&row.category)
    .bind(&row.size_key);
    for number in new.numbers {
        query = query.bind(number.map(|number| number.to_string()));
    }
    query.execute(change.db()).await?;
    let reply = Reply::json(&shown(&head, row)?)?;
    done(change, reply.created())
}

pub struct Sets {
    texts: [Option<String>; 4],
    /// `Some(None)` empties a column that takes a null.
    numbers: [Option<Option<Num>>; 9],
}

const TEXTS: [(&str, usize, usize); 4] = [("code", 1, 50), ("name", 1, 255), ("category", 0, 100), ("size_key", 0, 50)];

impl Input for Sets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let none = || Stop::Forward("a null for a column that takes none");
        let mut texts: [Option<String>; 4] = Default::default();
        for (text, (name, least, most)) in texts.iter_mut().zip(TEXTS) {
            *text = match fields.get(name, stripped(least, most))?.sent() {
                Some(value) => Some(value.ok_or_else(none)?),
                None => None,
            };
        }
        let mut numbers = [None; 9];
        for (at, number) in numbers.iter_mut().enumerate() {
            *number = fields.get(COLUMNS[at], given(at))?.sent();
            if at < 6 && matches!(number, Some(None)) {
                return Err(none());
            }
        }
        Ok(Self { texts, numbers })
    }
}

async fn update(ctx: Ctx, _: Principal, sets: Sets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("item_id")?.to_owned();
    let lock = "SELECT catalogue_id FROM oe_equipment_rate_item WHERE id = $1 FOR UPDATE";
    let catalogue = locked(&mut change, lock, &id, "Machine not found").await?;
    let head = editable(&mut change, &catalogue).await?;
    let mut row: Inputs = sqlx::query_as(crate::catalogues::items!("WHERE i.id = $1"))
        .bind(&id)
        .fetch_one(change.db())
        .await
        .map_err(failed)?;
    let mut numbers = stored(&row)?;
    // Python writes the columns that differ, and nothing when none does.
    let mut update = Update::new("oe_equipment_rate_item");
    let before = [&mut row.code, &mut row.name, &mut row.category, &mut row.size_key];
    for ((kept, sent), (column, ..)) in before.into_iter().zip(sets.texts).zip(TEXTS) {
        let Some(sent) = sent else { continue };
        if *kept != sent {
            update.put(column, sent.clone(), "");
            *kept = sent;
        }
    }
    let mut changed = [false; 9];
    for (at, sent) in sets.numbers.into_iter().enumerate() {
        let Some(sent) = sent else { continue };
        let same = match (numbers[at], sent) {
            (Some(kept), Some(sent)) => kept.compare(sent)?.is_eq(),
            (kept, sent) => kept.is_none() && sent.is_none(),
        };
        if !same {
            update.put(COLUMNS[at], sent.map(|number| number.to_string()), "::text::numeric");
        }
        numbers[at] = sent;
        changed[at] = true;
    }
    sound(&row.code, numbers)?;
    update.run(&id, change.db()).await?;
    // What was sent is answered as sent, the rest as stored.
    let text = |at: usize, kept: String| match numbers[at] {
        Some(number) if changed[at] => number.to_string(),
        _ => kept,
    };
    let optional = |at: usize, kept: Option<String>| {
        if changed[at] { numbers[at].map(|number| number.to_string()) } else { kept }
    };
    row.value = text(0, row.value);
    row.residual = text(1, row.residual);
    row.life_years = text(2, row.life_years);
    row.months_per_year = text(3, row.months_per_year);
    row.interest = text(4, row.interest);
    row.repair = text(5, row.repair);
    row.hours_per_month = optional(6, row.hours_per_month);
    row.override_monthly_rate = optional(7, row.override_monthly_rate);
    row.operating_cost_per_hour = optional(8, row.operating_cost_per_hour);
    row.assets = 0;
    done(change, Reply::json(&shown(&head, row)?)?)
}
