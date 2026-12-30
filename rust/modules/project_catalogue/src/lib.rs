//! The rates of a project: where each stands against its source, the sources to copy from, and the
//! bill lines a rate can price.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop, ask, moment,
    num::{Num, Plain},
    projects,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;

const READ: &str = "project_catalogue.read";

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: Some(READ), rule: Rule::Shared };
    let of_item = Access::NoProject { permission: Some(READ), reason: "the handler checks the project of the rate" };
    Module::new("project_catalogue")
        .get("list_items", "/api/v1/project-catalogue/projects/{project_id}/items", of_project, State::On, list_items)
        .reading(|ctx| ItemQuery::read(ctx).map(drop))
        .get(
            "search_sources",
            "/api/v1/project-catalogue/projects/{project_id}/sources",
            of_project,
            State::On,
            search_sources,
        )
        .reading(|ctx| SourceQuery::read(ctx).map(drop))
        .get(
            "position_candidates",
            "/api/v1/project-catalogue/items/{item_id}/positions",
            of_item,
            State::On,
            position_candidates,
        )
}

/// Python's `casefold` for text where it is no more than lower case.
fn fold(text: &str) -> Result<String, Stop> {
    let plain = |c: char| {
        c.is_ascii()
            || matches!(c, '\u{c0}'..='\u{de}' | '\u{e0}'..='\u{12f}' | '\u{131}'..='\u{148}' | '\u{14a}'..='\u{17e}')
            || matches!(c, '\u{400}'..='\u{52f}')
            || c.to_lowercase().eq([c]) && c.to_uppercase().eq([c])
    };
    if text.chars().all(plain) {
        Ok(text.to_lowercase())
    } else {
        Err(Stop::Forward("letters that fold in their own way"))
    }
}

/// A stored text as an amount. Zero, nothing and what is no number are all a bare 0.
fn amount(text: Option<&str>) -> Result<Num, Stop> {
    let read = text.map(Num::read).transpose()?.flatten();
    Ok(read.filter(|number| !number.is_zero()).unwrap_or(Num::ZERO))
}

/// A rate with at least two decimals and no padding beyond what it carries.
#[derive(Clone, Copy)]
struct Rate(Num);

impl Serialize for Rate {
    fn serialize<S: serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut text = Plain(self.0).to_string();
        let point = text.find('.').unwrap_or_else(|| {
            text.push('.');
            text.len() - 1
        });
        while text.len() < point + 3 {
            text.push('0');
        }
        let kept = text.trim_end_matches('0').len().max(point + 3);
        serializer.serialize_str(&text[..kept])
    }
}

fn same(a: Num, b: Num) -> Result<bool, Stop> {
    Ok(a.compare(b)?.is_eq())
}

#[derive(Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
enum Standing {
    InSync,
    Overridden,
    SourceChanged,
    SourceMissing,
    Manual,
}

/// A moved source counts before a rate of the project's own.
fn standing(manual: bool, rate: Num, taken: Option<Num>, current: Option<Num>) -> Result<Standing, Stop> {
    if manual {
        return Ok(Standing::Manual);
    }
    let Some(current) = current else { return Ok(Standing::SourceMissing) };
    let Some(taken) = taken else { return Ok(Standing::SourceChanged) };
    Ok(if !same(taken, current)? {
        Standing::SourceChanged
    } else if same(rate, taken)? {
        Standing::InSync
    } else {
        Standing::Overridden
    })
}

fn deviation(rate: Num, taken: Option<Num>) -> Result<Option<Plain>, Stop> {
    let Some(taken) = taken.filter(|taken| !taken.is_zero()) else { return Ok(None) };
    rate.minus(taken)?.over(taken)?.times(Num::HUNDRED)?.round(1).map(|share| Some(Plain(share)))
}

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    project_id: Id,
    code: String,
    description: String,
    unit: String,
    item_type: String,
    rate: String,
    currency: String,
    note: String,
    source_type: String,
    source_id: Option<String>,
    source_label: String,
    source_code: String,
    source_rate: Option<String>,
    source_currency: String,
    source_synced_at: Option<String>,
    /// Whether the source is still there and in use.
    found: bool,
    current_rate: Option<String>,
    created: String,
    updated: String,
}

#[derive(Serialize)]
struct Item {
    id: Id,
    project_id: Id,
    code: String,
    description: String,
    unit: String,
    item_type: String,
    rate: Rate,
    currency: String,
    note: String,
    source_type: String,
    source_id: Option<String>,
    source_label: String,
    source_code: String,
    source_rate: Option<Rate>,
    source_currency: String,
    source_synced_at: Option<String>,
    current_source_rate: Option<Rate>,
    status: Standing,
    deviation_percent: Option<Plain>,
    linked_positions: usize,
    stale_positions: usize,
    created_at: String,
    updated_at: String,
    /// Only a write reports findings.
    warnings: [(); 0],
}

#[derive(Default, Serialize)]
struct Summary {
    total: usize,
    in_sync: usize,
    overridden: usize,
    source_changed: usize,
    source_missing: usize,
    manual: usize,
    linked_positions: usize,
    stale_positions: usize,
}

#[derive(Serialize)]
struct Items {
    items: Vec<Item>,
    total: usize,
    offset: i64,
    limit: i64,
    summary: Summary,
}

/// Cost items a caller may read: the shared ones, those of its own catalogues, all for an administrator.
macro_rules! visible {
    ($item:literal, $user:literal, $admin:literal) => {
        concat!(
            "(",
            $item,
            ".catalog_id IS NULL OR ",
            $admin,
            " OR ",
            $item,
            ".catalog_id IN (SELECT id FROM oe_costs_catalog WHERE created_by = ",
            $user,
            "))"
        )
    };
}

const ITEMS: &str = concat!(
    "SELECT t.id, t.project_id, t.code, t.description, t.unit, t.item_type, t.rate::text AS rate, t.currency, t.note, \
     t.source_type, t.source_id, t.source_label, t.source_code, t.source_rate::text AS source_rate, \
     t.source_currency, ",
    moment!("t.source_synced_at"),
    " AS source_synced_at, coalesce(c.is_active, r.is_active, false) AS found, \
     coalesce(c.rate, r.base_price) AS current_rate, ",
    moment!("t.created_at"),
    " AS created, ",
    moment!("t.updated_at"),
    " AS updated FROM oe_project_catalogue_item t \
     LEFT JOIN oe_costs_item c ON t.source_type = 'cost_item' AND c.id = t.source_id AND ",
    visible!("c", "$2", "$3"),
    " LEFT JOIN oe_catalog_resource r ON t.source_type = 'catalog_resource' AND r.id = t.source_id \
     WHERE t.project_id = $1 ORDER BY t.code, t.id"
);
/// The bill lines that name a rate of the catalogue, and what they are priced at.
const LINKS: &str = "SELECT p.metadata::json ->> 'project_catalogue_item_id', p.unit_rate \
     FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id \
     WHERE b.project_id = $1 AND p.metadata::json ->> 'project_catalogue_item_id' <> ''";

const STANDINGS: [&str; 6] = ["", "in_sync", "overridden", "source_changed", "source_missing", "manual"];

struct ItemQuery<'a> {
    status: Option<Standing>,
    search: &'a str,
    offset: i64,
    limit: i64,
}

fn search(ctx: &Ctx) -> Result<&str, Stop> {
    Ok(py_strip(ask::text(ctx, "q", 0, 200)?.unwrap_or_default()))
}

impl<'a> ItemQuery<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let status = match ask::one_of(ctx, "status", &STANDINGS)?.unwrap_or_default() {
            "in_sync" => Some(Standing::InSync),
            "overridden" => Some(Standing::Overridden),
            "source_changed" => Some(Standing::SourceChanged),
            "source_missing" => Some(Standing::SourceMissing),
            "manual" => Some(Standing::Manual),
            _ => None,
        };
        Ok(Self {
            status,
            search: search(ctx)?,
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 500)?.unwrap_or(100),
        })
    }
}

fn item(row: Row, links: &HashMap<String, Vec<Num>>) -> Result<Item, Stop> {
    let stored = |text: &str| Num::read(text)?.ok_or(Stop::Forward("a stored rate that is no number"));
    let rate = stored(&row.rate)?;
    let taken = row.source_rate.as_deref().map(stored).transpose()?;
    let current = row.found.then(|| amount(row.current_rate.as_deref())).transpose()?;
    let linked = links.get(&row.id.0).map(Vec::as_slice).unwrap_or_default();
    let mut stale = 0;
    for price in linked {
        stale += usize::from(!same(*price, rate)?);
    }
    Ok(Item {
        rate: Rate(rate),
        source_rate: taken.map(Rate),
        current_source_rate: current.map(Rate),
        status: standing(row.source_type == "manual", rate, taken, current)?,
        deviation_percent: deviation(rate, taken)?,
        linked_positions: linked.len(),
        stale_positions: stale,
        id: row.id,
        project_id: row.project_id,
        code: row.code,
        description: row.description,
        unit: row.unit,
        item_type: row.item_type,
        currency: row.currency,
        note: row.note,
        source_type: row.source_type,
        source_id: row.source_id,
        source_label: row.source_label,
        source_code: row.source_code,
        source_currency: row.source_currency,
        source_synced_at: row.source_synced_at,
        created_at: row.created,
        updated_at: row.updated,
        warnings: [],
    })
}

/// One page of what is left after the filters, and how many that is.
fn page<T>(rows: Vec<T>, offset: i64, limit: i64) -> (Vec<T>, usize) {
    let total = rows.len();
    let size = |number: i64| usize::try_from(number).unwrap_or(usize::MAX);
    (rows.into_iter().skip(size(offset)).take(size(limit)).collect(), total)
}

async fn list_items(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let ItemQuery { status, search, offset, limit } = ItemQuery::read(&ctx)?;
    let rows: Vec<Row> = sqlx::query_as(ITEMS)
        .bind(project)
        .bind(&user.id)
        .bind(user.is_admin())
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let mut links: HashMap<String, Vec<Num>> = HashMap::new();
    if !rows.is_empty() {
        let linked: Vec<(String, String)> = sqlx::query_as(LINKS).bind(project).fetch_all(&ctx.pool).await?;
        for (id, price) in linked {
            links.entry(id).or_default().push(amount(Some(&price))?);
        }
    }
    let mut items = rows.into_iter().map(|row| item(row, &links)).collect::<Result<Vec<_>, _>>()?;
    let mut summary = Summary { total: items.len(), ..Summary::default() };
    for item in &items {
        *match item.status {
            Standing::InSync => &mut summary.in_sync,
            Standing::Overridden => &mut summary.overridden,
            Standing::SourceChanged => &mut summary.source_changed,
            Standing::SourceMissing => &mut summary.source_missing,
            Standing::Manual => &mut summary.manual,
        } += 1;
        summary.linked_positions += item.linked_positions;
        summary.stale_positions += item.stale_positions;
    }
    if let Some(status) = status {
        items.retain(|item| item.status == status);
    }
    if !search.is_empty() {
        let needle = fold(search)?;
        let mut hits = Vec::new();
        for item in items {
            if fold(&item.code)?.contains(&needle) || fold(&item.description)?.contains(&needle) {
                hits.push(item);
            }
        }
        items = hits;
    }
    let (items, total) = page(items, offset, limit);
    Reply::json(&Items { items, total, offset, limit, summary })
}

struct SourceQuery<'a> {
    /// Else the rows of the resource catalogue.
    cost_items: bool,
    search: &'a str,
    region: &'a str,
    offset: i64,
    limit: i64,
}

impl<'a> SourceQuery<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            cost_items: ask::one_of(ctx, "source_type", &["cost_item", "catalog_resource"])?
                != Some("catalog_resource"),
            search: search(ctx)?,
            region: py_strip(ask::text(ctx, "region", 0, 50)?.unwrap_or_default()),
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 100)?.unwrap_or(25),
        })
    }
}

#[derive(sqlx::FromRow)]
struct SourceRow {
    id: Id,
    code: String,
    description: String,
    unit: String,
    rate: Option<String>,
    currency: String,
    catalog: String,
    source: String,
    region: String,
}

#[derive(Serialize)]
struct Hit {
    source_type: &'static str,
    source_id: Id,
    code: String,
    description: String,
    unit: String,
    rate: Rate,
    currency: String,
    label: String,
    already_added: bool,
}

#[derive(Serialize)]
struct Page<T> {
    items: Vec<T>,
    total: usize,
    offset: i64,
    limit: i64,
}

macro_rules! costs {
    ($user:literal, $admin:literal) => {
        concat!(
            "FROM oe_costs_item t LEFT JOIN oe_costs_catalog g ON g.id = t.catalog_id WHERE t.is_active \
             AND ($1::text IS NULL OR t.code ILIKE $1 OR t.description ILIKE $1) \
             AND ($2::text IS NULL OR t.region = $2) AND ",
            visible!("t", $user, $admin)
        )
    };
}
macro_rules! resources {
    () => {
        "FROM oe_catalog_resource t WHERE t.is_active \
         AND ($1::text IS NULL OR t.resource_code ILIKE $1 OR t.name ILIKE $1) AND ($2::text IS NULL OR t.region = $2)"
    };
}

const COST_COUNT: &str = concat!("SELECT count(*) ", costs!("$3", "$4"));
const COST_ROWS: &str = concat!(
    "SELECT t.id, t.code, t.description, coalesce(t.unit, '') AS unit, t.rate, coalesce(t.currency, '') AS currency, \
     coalesce(g.name, '') AS catalog, coalesce(t.source, '') AS source, coalesce(t.region, '') AS region ",
    costs!("$5", "$6"),
    " ORDER BY t.code, t.id LIMIT $3 OFFSET $4"
);
const RESOURCE_COUNT: &str = concat!("SELECT count(*) ", resources!());
const RESOURCE_ROWS: &str = concat!(
    "SELECT t.id, t.resource_code AS code, t.name AS description, coalesce(t.unit, '') AS unit, t.base_price AS rate, \
     coalesce(t.currency, '') AS currency, '' AS catalog, coalesce(t.source, '') AS source, \
     coalesce(t.region, '') AS region ",
    resources!(),
    " ORDER BY t.resource_code, t.id LIMIT $3 OFFSET $4"
);
const ADDED: &str = "SELECT source_id FROM oe_project_catalogue_item \
     WHERE project_id = $1 AND source_type = $2 AND source_id = ANY($3)";

fn label(row: &SourceRow) -> String {
    if !row.catalog.is_empty() {
        return row.catalog.clone();
    }
    let parts = [row.source.as_str(), row.region.as_str()];
    let joined = parts.into_iter().filter(|part| !part.is_empty()).collect::<Vec<_>>().join(" ");
    py_strip(&joined).to_owned()
}

async fn search_sources(ctx: Ctx, user: Principal) -> Outcome {
    let project = ctx.project()?;
    let SourceQuery { cost_items, search, region, offset, limit } = SourceQuery::read(&ctx)?;
    let like = (!search.is_empty()).then(|| format!("%{search}%"));
    let region = Some(region).filter(|region| !region.is_empty());
    let (kind, count, rows) = if cost_items {
        ("cost_item", COST_COUNT, COST_ROWS)
    } else {
        ("catalog_resource", RESOURCE_COUNT, RESOURCE_ROWS)
    };
    let mut count = sqlx::query_scalar::<sqlx::Postgres, i64>(count).bind(like.as_deref()).bind(region);
    let mut rows =
        sqlx::query_as::<sqlx::Postgres, SourceRow>(rows).bind(like.as_deref()).bind(region).bind(limit).bind(offset);
    if cost_items {
        count = count.bind(&user.id).bind(user.is_admin());
        rows = rows.bind(&user.id).bind(user.is_admin());
    }
    let total = count.fetch_one(&ctx.pool).await?;
    let rows = rows.fetch_all(&ctx.pool).await.map_err(failed)?;
    let ids: Vec<&str> = rows.iter().map(|row| row.id.0.as_str()).collect();
    let added: Vec<String> = sqlx::query_scalar(ADDED).bind(project).bind(kind).bind(ids).fetch_all(&ctx.pool).await?;
    let added: HashSet<String> = added.into_iter().collect();
    let hit = |row: SourceRow| {
        Ok(Hit {
            source_type: kind,
            rate: Rate(amount(row.rate.as_deref())?),
            label: label(&row),
            already_added: added.contains(&row.id.0),
            source_id: row.id,
            code: row.code,
            description: row.description,
            unit: row.unit,
            currency: row.currency,
        })
    };
    let items = rows.into_iter().map(hit).collect::<Result<Vec<_>, Stop>>()?;
    let total = usize::try_from(total).unwrap_or_default();
    Reply::json(&Page { items, total, offset, limit })
}

#[derive(sqlx::FromRow)]
struct Position {
    id: Id,
    boq_id: Id,
    boq_name: String,
    ordinal: String,
    description: String,
    unit: String,
    quantity: String,
    unit_rate: String,
    linked_item_id: Option<String>,
    /// A link that is no text.
    odd: bool,
}

#[derive(Serialize)]
struct Candidate {
    id: Id,
    boq_id: Id,
    boq_name: String,
    ordinal: String,
    description: String,
    unit: String,
    quantity: String,
    unit_rate: String,
    linked_item_id: Option<String>,
}

const ITEM: &str = "SELECT project_id, coalesce(unit, '') FROM oe_project_catalogue_item WHERE id = $1";
const POSITIONS: &str = "SELECT p.id, p.boq_id, b.name AS boq_name, p.ordinal, coalesce(p.description, '') AS description, \
     coalesce(p.unit, '') AS unit, coalesce(nullif(p.quantity, ''), '0') AS quantity, \
     coalesce(nullif(p.unit_rate, ''), '0') AS unit_rate, \
     nullif(p.metadata::json ->> 'project_catalogue_item_id', '') AS linked_item_id, \
     coalesce(json_typeof(CASE json_typeof(p.metadata::json) \
                              WHEN 'object' THEN p.metadata::json -> 'project_catalogue_item_id' END) \
              NOT IN ('string', 'null'), false) AS odd \
     FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id WHERE b.project_id = $1 \
     ORDER BY b.name, p.sort_order, p.ordinal, p.ctid";

async fn position_candidates(ctx: Ctx, user: Principal) -> Outcome {
    let search = search(&ctx)?;
    let same_unit = ask::flag(&ctx, "same_unit")?.unwrap_or(true);
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(100);
    let item: Option<(String, String)> =
        sqlx::query_as(ITEM).bind(ctx.id("item_id")?).fetch_optional(&ctx.pool).await?;
    let (project, unit) = item.ok_or(Stop::Forward("no such rate"))?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared)
        .await
        .map_err(|_| Stop::Forward("Python words this refusal"))?;

    let rows: Vec<Position> = sqlx::query_as(POSITIONS).bind(&project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let (needle, unit) = (fold(search)?, fold(py_strip(&unit))?);
    let mut hits = Vec::new();
    for row in rows {
        let own = py_strip(&row.unit);
        if own.is_empty() || same_unit && !unit.is_empty() && fold(own)? != unit {
            continue;
        }
        if !needle.is_empty() && !row.ordinal.contains(&needle) && !fold(&row.description)?.contains(&needle) {
            continue;
        }
        if row.odd {
            return Err(Stop::Forward("a link that is no text"));
        }
        hits.push(Candidate {
            id: row.id,
            boq_id: row.boq_id,
            boq_name: row.boq_name,
            ordinal: row.ordinal,
            description: row.description,
            unit: row.unit,
            quantity: row.quantity,
            unit_rate: row.unit_rate,
            linked_item_id: row.linked_item_id,
        });
    }
    let (items, total) = page(hits, offset, limit);
    Reply::json(&Page { items, total, offset, limit })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    #[test]
    fn rates_as_they_are_shown() {
        for (stored, shown) in [("12.5000", "12.50"), ("12.3456", "12.3456"), ("0", "0.00"), ("7.1230", "7.123")] {
            assert_eq!(serde_json::to_value(Rate(num(stored))).unwrap(), shown);
        }
    }

    #[test]
    fn where_a_rate_stands() {
        let of = |rate, taken, current| {
            standing(false, num(rate), Some(num(taken)), Some(num(current))).unwrap_or(Standing::Manual)
        };
        assert!(of("1.0000", "1.0000", "1") == Standing::InSync);
        assert!(of("2", "1", "1") == Standing::Overridden);
        assert!(of("2", "1", "2") == Standing::SourceChanged);
        assert!(standing(false, num("1"), None, None).unwrap_or(Standing::Manual) == Standing::SourceMissing);
        assert_eq!(deviation(num("9"), Some(num("8"))).unwrap().unwrap().to_string(), "12.5");
        assert!(deviation(num("9"), Some(num("0.0000"))).unwrap().is_none());
    }

    #[test]
    fn folding() {
        assert_eq!(fold("\u{dc}BER m\u{b2} \u{2013} \u{4e2d}").unwrap(), "\u{fc}ber m\u{b2} \u{2013} \u{4e2d}");
        assert!(fold("stra\u{df}e").is_err());
        assert!(fold("\u{b5}m").is_err());
    }
}
