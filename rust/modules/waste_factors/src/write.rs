//! Changes of the library, and the conversion of net quantities to gross ones.

use std::collections::{HashMap, HashSet};

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Update, Written, ask,
    body::{amount, decimal, id, list, stripped},
    new_id,
    num::Num,
    text::py_strip,
};
use serde_json::{Value, json};

use crate::Factor;

const MANAGE: &str = "waste_factors.manage";
const UNKNOWN: Stop = Stop::Forward("no such factor, which Python says");
const REFUSED: Stop = Stop::Forward("Python words this refusal");
const NULL: Stop = Stop::Forward("a null that Python answers itself");

/// Category, label, factor in hundredths and note of the factors the library starts with.
const DEFAULTS: [(&str, &str, u32, &str); 10] = [
    ("concrete", "Concrete (over-pour + spillage)", 103, "Allowance for over-pour, spillage and surface irregularity."),
    (
        "rebar",
        "Reinforcement bar (laps + offcuts)",
        110,
        "Covers lap lengths and bar offcuts beyond the net scheduled steel.",
    ),
    ("tiling", "Tiling (cuts + breakage)", 110, "Edge cuts and breakage on wall and floor tiling."),
    ("blockwork", "Blockwork (breakage + cuts)", 105, "Breakage and cutting waste on masonry blockwork."),
    ("brickwork", "Brickwork (breakage + cuts)", 105, "Breakage and cutting waste on facing and common brickwork."),
    ("plaster", "Plaster / render (mixing + spillage)", 115, "Mixing loss and spillage on wet plaster and render."),
    ("screed", "Floor screed (spillage)", 105, "Spillage and level tolerance on sand-cement screed."),
    ("timber", "Timber / carpentry (offcuts)", 110, "Offcuts and defect cutting on structural and joinery timber."),
    ("insulation", "Insulation (cuts + fitting)", 107, "Cutting and fitting waste on board and roll insulation."),
    ("structural steel", "Structural steel (offcuts)", 102, "Small offcut allowance on fabricated structural steel."),
];

pub(crate) fn routes(module: Module) -> Module {
    let manage = Access::Permission(MANAGE);
    let of = Access::NoProject { permission: Some(MANAGE), reason: "the library belongs to no project" };
    let factors = "/api/v1/waste-factors/factors/";
    let factor = "/api/v1/waste-factors/factors/{factor_id}";
    let apply_path = "/api/v1/waste-factors/apply";
    let seed = "/api/v1/waste-factors/seed-defaults";
    module
        .write_body("create_factor", Method::POST, factors, manage, State::On, create)
        .write_body("update_factor", Method::PATCH, factor, of, State::On, update)
        .write("delete_factor", Method::DELETE, factor, of, State::On, delete)
        .write("seed_defaults", Method::POST, seed, manage, State::On, seed_defaults)
        .reading(|ctx| ask::id(ctx, "tenant_id").map(drop))
        .write_body("apply_factors", Method::POST, apply_path, Access::SignedIn, State::On, apply)
}

fn done(change: Change, reply: Reply) -> Result<Written, Stop> {
    let history = History::Silent("the library keeps no history");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

/// `Decimal8_4` between 1 and 10.
fn multiplier(value: &Value) -> Option<Num> {
    decimal(8, 4)(value).filter(|number| {
        number.compare(Num::new(1, 0)).is_ok_and(std::cmp::Ordering::is_ge)
            && number.compare(Num::new(10, 0)).is_ok_and(std::cmp::Ordering::is_le)
    })
}

async fn shown(id: &str, change: &mut Change) -> Result<Factor, Stop> {
    Ok(sqlx::query_as(factor!("WHERE f.id = $1")).bind(id).fetch_one(change.db()).await?)
}

struct New {
    category: String,
    label: String,
    factor: Num,
    note: Option<String>,
    tenant_id: Option<String>,
}

impl Input for New {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            category: fields.get("category", stripped(1, 120))?.required()?,
            label: fields.get("label", stripped(0, 200))?.or(String::new())?,
            factor: fields.get("factor", multiplier)?.or(Num::new(1, 0))?,
            note: fields.get("note", stripped(0, usize::MAX))?.optional(),
            tenant_id: fields.get("tenant_id", id)?.optional(),
        })
    }
}

async fn insert(
    change: &mut Change,
    category: &str,
    label: &str,
    factor: Num,
    note: Option<&str>,
    tenant: Option<&str>,
) -> Result<String, Stop> {
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_waste_factors_factor (id, created_at, updated_at, category, label, factor, note, tenant_id) \
         SELECT $1, t, t, $2, $3, $4::text::numeric, $5, $6 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(category)
    .bind(label)
    .bind(factor.to_string())
    .bind(note)
    .bind(tenant)
    .execute(change.db())
    .await?;
    Ok(id)
}

async fn create(_: Ctx, _: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let tenant = new.tenant_id.as_deref();
    let id = insert(&mut change, &new.category, &new.label, new.factor, new.note.as_deref(), tenant).await?;
    let mut factor = shown(&id, &mut change).await?;
    // Python answers with the figure as it was sent, not with the scale of the column.
    factor.factor = new.factor.to_string();
    let reply = Reply::json(&factor)?;
    done(change, reply.created())
}

struct Changed {
    category: Option<String>,
    label: Option<String>,
    factor: Option<Num>,
    note: Option<Option<String>>,
}

impl Input for Changed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // A `null` in one of the three required columns is left out by Python.
        Ok(Self {
            category: fields.get("category", stripped(1, 120))?.sent().flatten(),
            label: fields.get("label", stripped(0, 200))?.sent().flatten(),
            factor: fields.get("factor", multiplier)?.sent().flatten(),
            note: fields.get("note", stripped(0, usize::MAX))?.sent(),
        })
    }
}

async fn update(ctx: Ctx, _: Principal, new: Changed, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("factor_id")?;
    let held: Option<(String, String, String, Option<String>)> = sqlx::query_as(
        "SELECT category, label, factor::text, note FROM oe_waste_factors_factor WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let (category, label, factor, note) = held.ok_or(UNKNOWN)?;
    let mut update = Update::new("oe_waste_factors_factor");
    if let Some(new) = new.category {
        update.set("category", &category, new);
    }
    if let Some(new) = new.label {
        update.set("label", &label, new);
    }
    if let Some(new) = new.factor {
        let held = Num::read(&factor)?.ok_or(REFUSED)?;
        if !held.compare(new)?.is_eq() {
            update.put("factor", new.to_string(), "::text::numeric");
        }
    }
    if let Some(new) = new.note
        && new != note
    {
        update.put("note", new, "");
    }
    update.run(id, change.db()).await?;
    let mut shown = shown(id, &mut change).await?;
    if let Some(new) = new.factor {
        shown.factor = new.to_string();
    }
    let reply = Reply::json(&shown)?;
    done(change, reply)
}

async fn delete(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let removed = sqlx::query("DELETE FROM oe_waste_factors_factor WHERE id = $1")
        .bind(ctx.id("factor_id")?)
        .execute(change.db())
        .await?;
    if removed.rows_affected() == 0 {
        return Err(UNKNOWN);
    }
    done(change, Reply::nothing())
}

/// The key two spellings of a category share. Lower case is `casefold` for ASCII and Latin-1
/// letters but not for `ß`; other alphabets are left to Python.
fn fold(category: &str) -> Result<String, Stop> {
    let known = |c: char| c.is_ascii() || ('À'..='þ').contains(&c) && c != 'ß';
    let category = py_strip(category);
    if category.chars().all(known) {
        Ok(category.to_lowercase())
    } else {
        Err(Stop::Forward("a category Python folds its own way"))
    }
}

async fn seed_defaults(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    let tenant = ask::id(&ctx, "tenant_id")?;
    // Two seeds at once would add every factor twice.
    sqlx::query("SELECT pg_advisory_xact_lock(hashtext('oe_waste_factors_seed'))").execute(change.db()).await?;
    let held: Vec<String> =
        sqlx::query_scalar("SELECT category FROM oe_waste_factors_factor WHERE tenant_id IS NULL OR tenant_id = $1")
            .bind(tenant)
            .fetch_all(change.db())
            .await?;
    let mut existing = held.iter().map(|category| fold(category)).collect::<Result<HashSet<_>, _>>()?;
    let (mut inserted, mut skipped) = (0, 0);
    for (category, label, hundredths, note) in DEFAULTS {
        if existing.insert(category.to_owned()) {
            insert(&mut change, category, label, Num::new(u128::from(hundredths), 2), Some(note), tenant).await?;
            inserted += 1;
        } else {
            skipped += 1;
        }
    }
    let reply = Reply::json(&json!({"inserted": inserted, "skipped": skipped, "total_after": existing.len()}))?;
    done(change, reply.created())
}

struct Lines(Vec<(String, Num)>);

/// `ApplyLineInput`.
fn line(value: &Value) -> Option<(String, Num)> {
    let fields = value.as_object()?;
    let category = fields.get("category").and_then(stripped(1, 120))?;
    let quantity = fields.get("net_qty").and_then(amount).filter(|number| !number.is_negative())?;
    Some((category, quantity))
}

impl Input for Lines {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("lines", list(0, 2000, line))?.or(Vec::new())?))
    }
}

/// Python adds nothing here; it is a POST for the size of what is asked.
async fn apply(_: Ctx, _: Principal, new: Lines, mut change: Change) -> Result<Written, Stop> {
    let held: Vec<(String, String)> =
        sqlx::query_as("SELECT category, factor::text FROM oe_waste_factors_factor").fetch_all(change.db()).await?;
    let mut factors = HashMap::new();
    for (category, factor) in held {
        factors.insert(fold(&category)?, Num::read(&factor)?.ok_or(REFUSED)?);
    }
    let mut lines = Vec::with_capacity(new.0.len());
    for (category, quantity) in new.0 {
        let found = factors.get(&fold(&category)?).copied();
        let factor = found.unwrap_or(Num::new(1, 0));
        lines.push(json!({
            "category": category,
            "net_qty": quantity.round(4)?.to_string(),
            "factor": factor.round(4)?.to_string(),
            "gross_qty": quantity.times(factor)?.round(4)?.to_string(),
            "matched": found.is_some(),
        }));
    }
    let reply = Reply::json(&json!({"lines": lines}))?;
    done(change, reply)
}
