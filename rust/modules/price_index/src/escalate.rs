//! What the stored rates of cost items would be at another date, by the values of one series. Nothing is kept.

use std::collections::HashMap;

use http::StatusCode;
use oe_core::{
    Change, Ctx, Fields, Input, Principal, Refusal, Reply, Rule, Stop, Written,
    body::{id, list, stripped},
    num::{Num, Plain},
    projects,
    stored::{Id, failed},
    text::{self, guid, is_id, py_strip},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::write::{SILENT, absent};

pub struct Asked {
    /// `YYYY-MM-DD`
    target: String,
    series: Option<String>,
    project: Option<String>,
    region: Option<String>,
    category: Option<String>,
    items: Option<Vec<String>>,
}

fn day(value: &Value) -> Option<String> {
    let sent = value.as_str()?;
    text::day(sent).map(|_| sent.to_owned())
}

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        // An empty filter is none.
        let filter = |name, most| -> Result<Option<String>, Stop> {
            Ok(fields.get(name, stripped(0, most))?.optional().filter(|text| !text.is_empty()))
        };
        let asked = Self {
            target: fields.get("target_date", day)?.required()?,
            series: fields.get("series_id", id)?.optional(),
            project: fields.get("project_id", id)?.optional(),
            region: filter("region", 50)?,
            category: filter("category", 255)?,
            items: fields.get("cost_item_ids", list(0, 5000, id))?.optional().filter(|ids| !ids.is_empty()),
        };
        if asked.project.is_none() && asked.items.is_none() && asked.region.is_none() && asked.category.is_none() {
            return Err(Stop::Forward("nothing chosen, which Python words"));
        }
        Ok(asked)
    }
}

#[derive(FromRow)]
struct Item {
    id: Id,
    code: String,
    unit: String,
    region: Option<String>,
    currency: String,
    rate: String,
    priced: Option<String>,
}

macro_rules! items {
    ($which:literal) => {
        concat!(
            "SELECT id, code, unit, region, currency, rate, to_char(price_as_of, 'YYYY-MM-DD') AS priced \
             FROM oe_costs_item i WHERE ",
            $which,
            " AND ",
            oe_core::visible_costs!("i", "$4", "$5"),
            " AND ($2::text IS NULL OR region = $2) AND ($3::text IS NULL OR classification ->> 'collection' = $3) \
             ORDER BY code, id"
        )
    };
}

/// Named items count even when they are no longer active.
const NAMED: &str = items!("id = ANY($1)");
const ACTIVE: &str = items!("is_active AND $1::text[] IS NULL");

const LINKED: &str = "SELECT DISTINCT p.metadata::jsonb #>> '{cost_item_id}' FROM oe_boq_position p \
     JOIN oe_boq_boq b ON b.id = p.boq_id \
     WHERE b.project_id = $1 AND p.metadata::jsonb #>> '{cost_item_id}' IS NOT NULL";

#[derive(Serialize)]
struct Line {
    cost_item_id: Id,
    code: String,
    unit: String,
    region: Option<String>,
    currency: String,
    base_rate: Option<Plain>,
    base_date: Option<String>,
    base_period: Option<String>,
    factor: Option<Plain>,
    escalated_rate: Option<Plain>,
    escalatable: bool,
    note: Option<String>,
}

#[derive(Serialize)]
struct Preview {
    series_id: String,
    series_name: String,
    target_date: String,
    target_period: String,
    item_count: usize,
    escalatable_count: usize,
    scope: &'static str,
    project_id: Option<String>,
    project_name: Option<String>,
    project_fallback: bool,
    results: Vec<Line>,
}

/// The index ratio of two months at six decimals, or why there is none.
fn ratio(points: &HashMap<String, Num>, from: &str, to: &str) -> Result<Result<Num, String>, Stop> {
    let missing = |period: &str| format!("period '{period}' not found in cost-index series");
    let Some(base) = points.get(from) else { return Ok(Err(missing(from))) };
    let Some(target) = points.get(to) else { return Ok(Err(missing(to))) };
    if !base.is_positive() {
        return Ok(Err(format!("base period '{from}' has a non-positive index value")));
    }
    Ok(Ok(target.over(*base)?.round(6)?))
}

fn preview(item: Item, points: &HashMap<String, Num>, target: &str) -> Result<Line, Stop> {
    let mut line = Line {
        cost_item_id: item.id,
        code: item.code,
        unit: item.unit,
        region: item.region,
        currency: item.currency,
        base_rate: None,
        base_date: None,
        base_period: None,
        factor: None,
        escalated_rate: None,
        escalatable: false,
        note: None,
    };
    let Some(rate) = Num::read(&item.rate)? else {
        line.note = Some("stored rate is not a number; cannot escalate".into());
        return Ok(line);
    };
    line.base_rate = Some(Plain(rate));
    let Some(priced) = item.priced else {
        line.note = Some("no price date on record (price_as_of is null); cannot escalate".into());
        return Ok(line);
    };
    let period = priced.get(..7).ok_or(Stop::Forward("a price date of another form"))?.to_owned();
    match ratio(points, &period, target)? {
        Ok(factor) => {
            line.factor = Some(Plain(factor));
            line.escalated_rate = Some(Plain(rate.times(factor)?.round(2)?));
            line.escalatable = true;
        }
        Err(why) => line.note = Some(format!("{why}; cannot escalate")),
    }
    line.base_date = Some(priced);
    line.base_period = Some(period);
    Ok(line)
}

/// The named series, or the only one there is.
async fn series_of(ctx: &Ctx, named: Option<&str>) -> Result<(Id, String), Stop> {
    let mut found: Vec<(Id, String)> =
        sqlx::query_as("SELECT id, name FROM oe_price_index_series WHERE $1::text IS NULL OR id = $1 LIMIT 2")
            .bind(named)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    if found.len() > 1 {
        let detail = "several cost-index series exist; specify series_id to choose one";
        return Err(Refusal::new(StatusCode::BAD_REQUEST, detail).into());
    }
    found.pop().ok_or_else(|| absent("Cost-index series not found"))
}

/// The cost items the positions of a project are linked to.
async fn linked(ctx: &Ctx, project: &str) -> Result<Vec<String>, Stop> {
    let links: Vec<String> = sqlx::query_scalar(LINKED).bind(project).fetch_all(&ctx.pool).await?;
    let mut ids = Vec::with_capacity(links.len());
    for link in links {
        // A link that is no id is passed over.
        let link = guid(py_strip(&link).to_owned())?;
        if is_id(&link) {
            ids.push(link);
        }
    }
    Ok(ids)
}

pub async fn escalate_preview(ctx: Ctx, user: Principal, asked: Asked, change: Change) -> Result<Written, Stop> {
    if let Some(project) = &asked.project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let (series, series_name) = series_of(&ctx, asked.series.as_deref()).await?;
    let points: HashMap<String, Num> =
        sqlx::query_as("SELECT period, factor::text FROM oe_price_index_point WHERE series_id = $1")
            .bind(&series.0)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?
            .into_iter()
            .collect();
    let (mut region, mut named, mut project_name, mut fallback) = (asked.region, asked.items, None, false);
    let mut nothing = false;
    if let Some(project) = &asked.project {
        let (name, home): (String, Option<String>) =
            sqlx::query_as("SELECT name, region FROM oe_projects_project WHERE id = $1")
                .bind(project)
                .fetch_one(&ctx.pool)
                .await?;
        project_name = Some(name);
        named = Some(linked(&ctx, project).await?).filter(|ids| !ids.is_empty());
        if named.is_none() {
            // No position names an item, so the region of the project stands in.
            fallback = true;
            region = region.or_else(|| home.map(|home| py_strip(&home).to_owned()).filter(|home| !home.is_empty()));
            nothing = region.is_none() && asked.category.is_none();
        }
    }
    let items: Vec<Item> = if nothing {
        Vec::new()
    } else {
        sqlx::query_as(if named.is_some() { NAMED } else { ACTIVE })
            .bind(&named)
            .bind(&region)
            .bind(&asked.category)
            .bind(&user.id)
            .bind(user.is_admin())
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?
    };
    let target_period = asked.target[..7].to_owned();
    let results =
        items.into_iter().map(|item| preview(item, &points, &target_period)).collect::<Result<Vec<_>, _>>()?;
    let reply = Reply::json(&Preview {
        series_id: series.0,
        series_name,
        target_date: asked.target,
        target_period,
        item_count: results.len(),
        escalatable_count: results.iter().filter(|line| line.escalatable).count(),
        scope: if asked.project.is_some() { "project" } else { "catalogue" },
        project_id: asked.project,
        project_name,
        project_fallback: fallback,
        results,
    })?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn line(rate: &str, priced: Option<&str>) -> Line {
        let points = [("2026-10", "118.2"), ("2026-11", "0"), ("2027-01", "120")];
        let points = points.map(|(period, value)| (period.to_owned(), Num::read(value).unwrap().unwrap())).into();
        let item = Item {
            id: Id("1".into()),
            code: "c".into(),
            unit: "m3".into(),
            region: None,
            currency: "EUR".into(),
            rate: rate.into(),
            priced: priced.map(str::to_owned),
        };
        preview(item, &points, "2027-01").unwrap()
    }

    #[test]
    fn a_rate_is_brought_to_the_month() {
        let line = line("100.50", Some("2026-10-07"));
        assert_eq!(line.factor.unwrap().to_string(), "1.015228");
        assert_eq!(line.escalated_rate.unwrap().to_string(), "102.03");
    }

    #[test]
    fn what_cannot_be_escalated_says_why() {
        let note = |rate, priced| line(rate, priced).note.unwrap();
        assert_eq!(note("x", None), "stored rate is not a number; cannot escalate");
        assert_eq!(note("1", None), "no price date on record (price_as_of is null); cannot escalate");
        assert_eq!(note("1", Some("2019-03-07")), "period '2019-03' not found in cost-index series; cannot escalate");
        assert_eq!(
            note("1", Some("2026-11-07")),
            "base period '2026-11' has a non-positive index value; cannot escalate"
        );
    }
}
