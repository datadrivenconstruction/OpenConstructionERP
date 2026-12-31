//! Adding and editing a bar mark of the schedule. Python keeps no history of either and publishes no event.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Rule, Stop, Update, Written,
    body::{amount, decimal, id, stripped, whole},
    new_id,
    num::Num,
    projects,
    stored::Id,
};
use serde_json::Value;

use crate::bbs::{self, Entry, bars};
use crate::shapes;

const SILENT: (History, Events) =
    (History::Silent("bar schedules have no history"), Events::Silent("and publish no event"));

/// A decimal of the schema, with the range checked on the number as sent and as rounded.
pub(crate) fn within(digits: u32, places: u32, ok: fn(Num) -> bool) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        amount(value).filter(|number| ok(*number))?;
        decimal(digits, places)(value).filter(|number| ok(*number))
    }
}

fn not_negative(number: Num) -> bool {
    !number.is_negative()
}

fn diameter(number: Num) -> bool {
    number.is_positive() && number.compare(Num::HUNDRED).is_ok_and(std::cmp::Ordering::is_le)
}

type Sent<T> = Option<Option<T>>;

pub struct Line {
    member: Sent<String>,
    bar_mark: Sent<String>,
    diameter_mm: Sent<Num>,
    shape_standard: Sent<String>,
    shape_code: Sent<String>,
    dims: [Sent<Num>; 5],
    members_count: Sent<i64>,
    bars_per_member: Sent<i64>,
    steel_grade: Sent<String>,
    lap_length_mm: Sent<Num>,
    boq_position_id: Sent<String>,
    notes: Sent<String>,
}

impl Input for Line {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let size = |name: &str| Ok::<_, Stop>(fields.get(name, within(10, 1, not_negative))?.sent());
        Ok(Self {
            member: fields.get("member", stripped(1, 120))?.sent(),
            bar_mark: fields.get("bar_mark", stripped(1, 32))?.sent(),
            diameter_mm: fields.get("diameter_mm", within(8, 2, diameter))?.sent(),
            shape_standard: fields.get("shape_standard", stripped(0, 16))?.sent(),
            shape_code: fields.get("shape_code", stripped(0, 8))?.sent(),
            dims: [size("dim_a")?, size("dim_b")?, size("dim_c")?, size("dim_d")?, size("dim_e")?],
            members_count: fields.get("members_count", whole(1, 100_000))?.sent(),
            bars_per_member: fields.get("bars_per_member", whole(1, 100_000))?.sent(),
            steel_grade: fields.get("steel_grade", stripped(0, 32))?.sent(),
            lap_length_mm: size("lap_length_mm")?,
            boq_position_id: fields.get("boq_position_id", id)?.sent(),
            notes: fields.get("notes", stripped(0, 2000))?.sent(),
        })
    }
}

pub struct New {
    project: String,
    line: Line,
}

impl Input for New {
    fn read(ctx: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // These two have a default, so a `null` is refused.
        for name in ["members_count", "bars_per_member"] {
            fields.get(name, whole(1, 100_000))?.or(1)?;
        }
        for name in ["member", "bar_mark", "shape_standard", "shape_code"] {
            fields.get(name, stripped(0, 120))?.required()?;
        }
        fields.get("diameter_mm", amount)?.required()?;
        Ok(Self { project: fields.get("project_id", id)?.required()?, line: Line::read(ctx, fields)? })
    }
}

fn whole_of(sent: Sent<i64>, held: i32) -> i32 {
    sent.flatten().and_then(|number| i32::try_from(number).ok()).unwrap_or(held)
}

fn shown(number: Num) -> String {
    number.to_string()
}

fn read(text: Option<&String>) -> Result<Option<Num>, Stop> {
    text.map(|text| bbs::decimal(text)).transpose()
}

/// `compute_row` onto the entry. The stored cut length stays when `keep` says so.
fn compute(entry: &mut Entry, keep: bool) -> Result<(), Stop> {
    let diameter = bbs::decimal(&entry.diameter_mm)?;
    let length = if keep {
        bbs::decimal(&entry.cut_length_mm)?
    } else {
        let dims = [
            read(entry.dim_a.as_ref())?,
            read(entry.dim_b.as_ref())?,
            read(entry.dim_c.as_ref())?,
            read(entry.dim_d.as_ref())?,
            read(entry.dim_e.as_ref())?,
        ];
        shapes::cut_length(&entry.shape_standard, &entry.shape_code, diameter, &dims)?
            .ok_or(Stop::Forward("a shape Python refuses"))?
    };
    let weight = shapes::unit_weight(diameter)?;
    let total = length
        .times(Num::new(u128::try_from(entry.members_count).unwrap_or(0), 0))?
        .times(Num::new(u128::try_from(entry.bars_per_member).unwrap_or(0), 0))?
        .times(Num::new(1, 3))?
        .round_even(3)?;
    if !keep {
        entry.cut_length_mm = shown(length);
    }
    entry.unit_weight_kg_m = shown(weight);
    entry.total_length_m = shown(total);
    entry.weight_kg = shown(total.times(weight)?.round(3)?);
    Ok(())
}

pub async fn create(_: Ctx, user: Principal, new: New, mut change: Change) -> Result<Written, Stop> {
    let line = new.line;
    let [a, b, c, d, e] = line.dims.map(|dim| dim.flatten().map(shown));
    // The answer shows the numbers with the digits they were sent with.
    let mut entry = Entry {
        id: Id(new_id()),
        project_id: Id(new.project),
        member: line.member.flatten().unwrap_or_default(),
        member_id: None,
        bar_mark: line.bar_mark.flatten().unwrap_or_default(),
        diameter_mm: line.diameter_mm.flatten().map(shown).unwrap_or_default(),
        shape_standard: line.shape_standard.flatten().unwrap_or_default(),
        shape_code: line.shape_code.flatten().unwrap_or_default(),
        dim_a: a,
        dim_b: b,
        dim_c: c,
        dim_d: d,
        dim_e: e,
        members_count: whole_of(line.members_count, 1),
        bars_per_member: whole_of(line.bars_per_member, 1),
        steel_grade: line.steel_grade.flatten(),
        lap_length_mm: line.lap_length_mm.flatten().map(shown),
        boq_position_id: line.boq_position_id.flatten().map(Id),
        notes: line.notes.flatten(),
        cut_length_mm: String::new(),
        unit_weight_kg_m: String::new(),
        total_length_m: String::new(),
        weight_kg: String::new(),
    };
    compute(&mut entry, false)?;
    let added = sqlx::query(
        "INSERT INTO oe_rebar_bbs_entry (id, created_at, updated_at, project_id, member, bar_mark, diameter_mm, \
         shape_standard, shape_code, dim_a, dim_b, dim_c, dim_d, dim_e, members_count, bars_per_member, steel_grade, \
         lap_length_mm, boq_position_id, notes, cut_length_mm, unit_weight_kg_m, total_length_m, weight_kg, \
         created_by) \
         SELECT $1, t, t, $2, $3, $4, $5::text::numeric, $6, $7, $8::text::numeric, $9::text::numeric, \
         $10::text::numeric, $11::text::numeric, $12::text::numeric, $13, $14, $15, $16::text::numeric, $17, $18, \
         $19::text::numeric, $20::text::numeric, $21::text::numeric, $22::text::numeric, $23 \
         FROM clock_timestamp() t ON CONFLICT (project_id, member, bar_mark) DO NOTHING",
    )
    .bind(&entry.id.0)
    .bind(&entry.project_id.0)
    .bind(&entry.member)
    .bind(&entry.bar_mark)
    .bind(&entry.diameter_mm)
    .bind(&entry.shape_standard)
    .bind(&entry.shape_code)
    .bind(&entry.dim_a)
    .bind(&entry.dim_b)
    .bind(&entry.dim_c)
    .bind(&entry.dim_d)
    .bind(&entry.dim_e)
    .bind(entry.members_count)
    .bind(entry.bars_per_member)
    .bind(&entry.steel_grade)
    .bind(&entry.lap_length_mm)
    .bind(entry.boq_position_id.as_ref().map(|id| id.0.as_str()))
    .bind(&entry.notes)
    .bind(&entry.cut_length_mm)
    .bind(&entry.unit_weight_kg_m)
    .bind(&entry.total_length_m)
    .bind(&entry.weight_kg)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    if added.rows_affected() == 0 {
        return Err(Refusal::new(StatusCode::CONFLICT, "This bar mark already exists for the member").into());
    }
    let reply = Reply::json(&entry)?.created();
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

/// Set a numeric column when the number is another one: 12 is 12.00.
pub(crate) fn number(
    update: &mut Update,
    column: &'static str,
    old: Option<&String>,
    new: Option<&String>,
) -> Result<(), Stop> {
    let same = match (read(old)?, read(new)?) {
        (Some(old), Some(new)) => old.compare(new)?.is_eq(),
        (old, new) => old.is_none() && new.is_none(),
    };
    if !same {
        update.put(column, new.cloned(), "::text::numeric");
    }
    Ok(())
}

pub async fn update(ctx: Ctx, user: Principal, line: Line, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("entry_id")?;
    let old: Option<Entry> =
        sqlx::query_as(bars!("WHERE id = $1 FOR UPDATE")).bind(id).fetch_optional(change.db()).await?;
    let Some(old) = old else {
        return Err(Refusal::new(StatusCode::NOT_FOUND, "Bar mark not found").into());
    };
    projects::check(&ctx.pool, &old.project_id.0, &user, Rule::Shared).await?;

    let shaped = line.shape_standard.is_some()
        || line.shape_code.is_some()
        || line.diameter_mm.is_some()
        || line.dims.iter().any(Option::is_some);
    let mut entry = old.clone();
    // A `null` of a column that needs a value is passed over.
    if let Some(Some(member)) = line.member {
        if member != entry.member {
            entry.member_id = None;
        }
        entry.member = member;
    }
    if let Some(Some(mark)) = line.bar_mark {
        entry.bar_mark = mark;
    }
    if let Some(Some(diameter)) = line.diameter_mm {
        entry.diameter_mm = shown(diameter);
    }
    if let Some(Some(standard)) = line.shape_standard {
        entry.shape_standard = standard;
    }
    if let Some(Some(code)) = line.shape_code {
        entry.shape_code = code;
    }
    let [a, b, c, d, e] = line.dims;
    for (held, sent) in [
        (&mut entry.dim_a, a),
        (&mut entry.dim_b, b),
        (&mut entry.dim_c, c),
        (&mut entry.dim_d, d),
        (&mut entry.dim_e, e),
        (&mut entry.lap_length_mm, line.lap_length_mm),
    ] {
        if let Some(sent) = sent {
            *held = sent.map(shown);
        }
    }
    entry.members_count = whole_of(line.members_count, entry.members_count);
    entry.bars_per_member = whole_of(line.bars_per_member, entry.bars_per_member);
    if let Some(grade) = line.steel_grade {
        entry.steel_grade = grade;
    }
    if let Some(position) = line.boq_position_id {
        entry.boq_position_id = position.map(Id);
    }
    if let Some(notes) = line.notes {
        entry.notes = notes;
    }
    compute(&mut entry, !shaped)?;

    let mut update = Update::new("oe_rebar_bbs_entry");
    update.set("member", &old.member, entry.member.clone());
    let link = |entry: &Entry| entry.member_id.as_ref().map(|id| id.0.clone());
    update.set("member_id", &link(&old), link(&entry));
    update.set("bar_mark", &old.bar_mark, entry.bar_mark.clone());
    update.set("shape_standard", &old.shape_standard, entry.shape_standard.clone());
    update.set("shape_code", &old.shape_code, entry.shape_code.clone());
    update.set("members_count", &old.members_count, entry.members_count);
    update.set("bars_per_member", &old.bars_per_member, entry.bars_per_member);
    update.set("steel_grade", &old.steel_grade, entry.steel_grade.clone());
    let position = |entry: &Entry| entry.boq_position_id.as_ref().map(|id| id.0.clone());
    update.set("boq_position_id", &position(&old), position(&entry));
    update.set("notes", &old.notes, entry.notes.clone());
    for (column, old, new) in [
        ("diameter_mm", Some(&old.diameter_mm), Some(&entry.diameter_mm)),
        ("dim_a", old.dim_a.as_ref(), entry.dim_a.as_ref()),
        ("dim_b", old.dim_b.as_ref(), entry.dim_b.as_ref()),
        ("dim_c", old.dim_c.as_ref(), entry.dim_c.as_ref()),
        ("dim_d", old.dim_d.as_ref(), entry.dim_d.as_ref()),
        ("dim_e", old.dim_e.as_ref(), entry.dim_e.as_ref()),
        ("lap_length_mm", old.lap_length_mm.as_ref(), entry.lap_length_mm.as_ref()),
        ("cut_length_mm", Some(&old.cut_length_mm), Some(&entry.cut_length_mm)),
        ("unit_weight_kg_m", Some(&old.unit_weight_kg_m), Some(&entry.unit_weight_kg_m)),
        ("total_length_m", Some(&old.total_length_m), Some(&entry.total_length_m)),
        ("weight_kg", Some(&old.weight_kg), Some(&entry.weight_kg)),
    ] {
        number(&mut update, column, old, new)?;
    }
    update.run(id, change.db()).await?;
    let reply = Reply::json(&entry)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}
