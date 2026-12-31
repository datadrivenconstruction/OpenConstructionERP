//! What a day's diary adds up to, and the weather of a day.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    num::{Num, Plain},
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::{Diary, OF_DAY, Weather, diary_for};

/// The share of the six fields and of "has an entry" that are filled, to four places.
pub(crate) async fn completeness(ctx: Ctx, user: Principal) -> Outcome {
    let diary = diary_for(&ctx, &user).await?;
    let entries: i64 = sqlx::query_scalar("SELECT count(*) FROM oe_daily_diary_entry WHERE diary_id = $1")
        .bind(&diary.id.0)
        .fetch_one(&ctx.pool)
        .await?;
    let blank = |text: Option<&str>| text.is_none_or(str::is_empty);
    let empty = [
        ("diary_date", diary.diary_date.is_empty()),
        ("site_supervisor_id", diary.site_supervisor_id.is_none()),
        ("weather_summary", diary.weather_summary.0.is_empty()),
        ("labour_count", diary.labour_count == 0),
        ("equipment_count", diary.equipment_count == 0),
        ("notes", blank(diary.notes.as_deref())),
        ("entries", entries == 0),
    ];
    let missing: Vec<&str> = empty.iter().filter(|(_, empty)| *empty).map(|(name, _)| *name).collect();
    let filled = u128::try_from(empty.len() - missing.len()).unwrap_or_default();
    let share = Num::new(filled, 0).over(Num::new(7, 0))?.round_even(4)?;
    Reply::json(&json!({"diary_id": diary.id, "completeness": Plain(share).to_string(), "missing": missing}))
}

/// `int(float(value))` of a count. Other spellings than a whole number stay with Python.
fn count(value: Option<&Value>) -> Result<i64, Stop> {
    match value {
        None | Some(Value::Null) => Ok(0),
        Some(Value::String(text)) if text.is_empty() => Ok(0),
        Some(Value::Number(number)) => number
            .as_i64()
            .filter(|number| number.unsigned_abs() < 1 << 40)
            .ok_or(Stop::Forward("a count that is no whole number")),
        Some(_) => Err(Stop::Forward("a count that is no number")),
    }
}

pub(crate) struct Crews {
    pub labour: i64,
    pub equipment: i64,
    pub by_company: Map<String, Value>,
}

/// The people and machines of the day itself and of its entries.
pub(crate) fn crews<'a>(diary: &Diary, entries: impl Iterator<Item = &'a Record>) -> Result<Crews, Stop> {
    let mut labour = i64::from(diary.labour_count);
    let mut equipment = i64::from(diary.equipment_count);
    let mut by_company = Map::new();
    for metadata in entries {
        let people = count(metadata.get("labour_count"))?;
        labour += people;
        equipment += count(metadata.get("equipment_count"))?;
        let company = match metadata.get("company") {
            None | Some(Value::Null) => continue,
            Some(Value::String(company)) => company,
            Some(_) => return Err(Stop::Forward("a company that is no text")),
        };
        if !company.is_empty() && people != 0 {
            let so_far = by_company.get(company).and_then(Value::as_i64).unwrap_or(0);
            by_company.insert(company.clone(), Value::from(so_far + people));
        }
    }
    Ok(Crews { labour, equipment, by_company })
}

#[derive(Serialize)]
struct Workforce {
    diary_id: Id,
    project_id: Id,
    diary_date: String,
    labour_count: i64,
    equipment_count: i64,
    by_company: Map<String, Value>,
}

pub(crate) async fn workforce(ctx: Ctx, user: Principal) -> Outcome {
    let diary = diary_for(&ctx, &user).await?;
    let entries: Vec<(Stored<Record>,)> = sqlx::query_as(
        "SELECT metadata::text AS metadata FROM oe_daily_diary_entry WHERE diary_id = $1 ORDER BY entry_time, id",
    )
    .bind(&diary.id.0)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let crews = crews(&diary, entries.iter().map(|(metadata,)| &metadata.0))?;
    Reply::json(&Workforce {
        diary_id: diary.id,
        project_id: diary.project_id,
        diary_date: diary.diary_date,
        labour_count: crews.labour,
        equipment_count: crews.equipment,
        by_company: crews.by_company,
    })
}

pub(crate) async fn weather_today(ctx: Ctx, _: Principal) -> Outcome {
    ask::day(&ctx, "day")?;
    let rows: Vec<Weather> = sqlx::query_as(OF_DAY)
        .bind(ctx.project()?)
        .bind(ctx.query("day"))
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}
