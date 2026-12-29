//! What the picker opens with: regions, categories, the classification tree, the own catalogues.

use std::{
    collections::HashMap,
    sync::{Arc, LazyLock, Mutex, PoisonError},
    time::Duration,
};

use oe_core::{
    Cache, Ctx, Outcome, Principal, Reply, Stop, moment,
    text::{is_id, py_strip},
};
use serde::Serialize;

use crate::not_found;

/// Rows a caller may read, with the user as `$1` and whether it is an administrator as `$2`.
macro_rules! visible {
    ($item:literal) => {
        concat!(
            "(",
            $item,
            ".catalog_id IS NULL OR $2 OR ",
            $item,
            ".catalog_id IN (SELECT id FROM oe_costs_catalog WHERE created_by = $1))"
        )
    };
}
pub(crate) use visible;

/// Steps from one region to the next on the index of region, active and code, so that the size of
/// a region does not matter. `__xlate_` regions are the scratch space of a language change.
const REGIONS: &str = concat!(
    "WITH RECURSIVE step AS (",
    "(SELECT i.region FROM oe_costs_item i WHERE i.is_active AND i.region > '' AND ",
    visible!("i"),
    " ORDER BY i.region LIMIT 1) UNION ALL ",
    "SELECT (SELECT i.region FROM oe_costs_item i WHERE i.is_active AND i.region > step.region AND ",
    visible!("i"),
    " ORDER BY i.region LIMIT 1) FROM step WHERE step.region IS NOT NULL) ",
    "SELECT region FROM step WHERE region IS NOT NULL AND NOT starts_with(region, '__xlate_')"
);

pub async fn regions(ctx: Ctx, user: Principal) -> Outcome {
    let mut regions: Vec<String> =
        sqlx::query_scalar(REGIONS).bind(&user.id).bind(user.is_admin()).fetch_all(&ctx.pool).await?;
    regions.sort_unstable();
    Reply::json(&regions)
}

/// The `region` and `catalog_id` of a request. An empty region is none.
struct Filter<'a> {
    region: Option<&'a str>,
    catalog: Option<&'a str>,
}

impl<'a> Filter<'a> {
    /// A catalogue has to be the caller's own, unless it is an administrator.
    async fn read(ctx: &'a Ctx, user: &Principal) -> Result<Self, Stop> {
        let catalog = ctx.query("catalog_id");
        if let Some(id) = catalog {
            if !is_id(id) {
                return Err(Stop::Forward("a catalogue id in another spelling"));
            }
            let owner: Option<Option<String>> =
                sqlx::query_scalar("SELECT created_by FROM oe_costs_catalog WHERE id = $1")
                    .bind(id)
                    .fetch_optional(&ctx.pool)
                    .await?;
            if !owner.is_some_and(|owner| user.is_admin() || owner.as_ref() == Some(&user.id)) {
                return Err(not_found("Cost catalog not found").into());
            }
        }
        Ok(Self { region: ctx.query("region").filter(|region| !region.is_empty()), catalog })
    }
}

/// The levels of the tree, outermost first.
const DEPTH: usize = 4;
/// Stands for a level that is missing or blank.
const UNSPECIFIED: &str = "__unspecified__";

/// How many items share one classification, as stored.
#[derive(Debug, Clone, sqlx::FromRow)]
struct Branch {
    collection: Option<String>,
    department: Option<String>,
    section: Option<String>,
    subsection: Option<String>,
    count: i64,
}

/// One read of active items in the four scopes it is needed for.
struct Read {
    /// Shared items of the region `$1`.
    shared: &'static str,
    /// Items of the catalogue `$2`. Here and below a region that is null stands for all.
    of_catalog: &'static str,
    of_catalogs: &'static str,
    /// Items of the catalogues that `$2` has created.
    of_own_catalogs: &'static str,
}

macro_rules! read {
    ($columns:literal, $rest:literal) => {
        Read {
            shared: read!($columns, "i.region = $1 AND i.catalog_id IS NULL", $rest),
            of_catalog: read!($columns, "($1::text IS NULL OR i.region = $1) AND i.catalog_id = $2", $rest),
            of_catalogs: read!($columns, "i.region = $1 AND i.catalog_id IS NOT NULL", $rest),
            of_own_catalogs: read!(
                $columns,
                "i.region = $1 AND i.catalog_id IN (SELECT id FROM oe_costs_catalog WHERE created_by = $2)",
                $rest
            ),
        }
    };
    ($columns:literal, $scope:literal, $rest:literal) => {
        concat!("SELECT ", $columns, " FROM oe_costs_item i WHERE i.is_active AND ", $scope, " ", $rest)
    };
}

const NAMES: Read = read!("i.classification->>'collection'", "AND i.classification->>'collection' <> '' GROUP BY 1");
const BRANCHES: Read = read!(
    "i.classification->>'collection' AS collection, i.classification->>'department' AS department, \
     i.classification->>'section' AS section, i.classification->>'subsection' AS subsection, count(*) AS count",
    "GROUP BY 1, 2, 3, 4"
);

type ByRegion<T> = HashMap<String, Arc<Cache<Vec<T>>>>;

/// The shared items by region. A write that does not pass through this server shows after the time
/// given here; Python keeps its own answers for an hour.
struct Held<T>(LazyLock<Mutex<ByRegion<T>>>);

const KEEP: Duration = Duration::from_secs(5);
/// The caller names the region, so the number of names has to end somewhere.
const MOST_REGIONS: usize = 64;

static HELD_NAMES: Held<String> = Held(LazyLock::new(Mutex::default));
static HELD_BRANCHES: Held<Branch> = Held(LazyLock::new(Mutex::default));

impl<T> Held<T> {
    fn of(&self, region: &str) -> Arc<Cache<Vec<T>>> {
        let mut held = self.0.lock().unwrap_or_else(PoisonError::into_inner);
        if held.len() >= MOST_REGIONS && !held.contains_key(region) {
            held.clear();
        }
        held.entry(region.to_owned()).or_insert_with(|| Arc::new(Cache::new(KEEP))).clone()
    }
}

const ALL_REGIONS: Stop = Stop::Forward("all regions at once, which Python holds for an hour");

pub async fn categories(ctx: Ctx, user: Principal) -> Outcome {
    let Filter { region, catalog } = Filter::read(&ctx, &user).await?;
    let mut names: Vec<String> = if let Some(catalog) = catalog {
        sqlx::query_scalar(NAMES.of_catalog).bind(region).bind(catalog).fetch_all(&ctx.pool).await?
    } else {
        let region = region.ok_or(ALL_REGIONS)?;
        let load = async { Ok(sqlx::query_scalar(NAMES.shared).bind(region).fetch_all(&ctx.pool).await?) };
        let shared = HELD_NAMES.of(region).get(ctx.writes, load).await?;
        let mut names: Vec<String> = if user.is_admin() {
            sqlx::query_scalar(NAMES.of_catalogs).bind(region).fetch_all(&ctx.pool).await?
        } else {
            sqlx::query_scalar(NAMES.of_own_catalogs).bind(region).bind(&user.id).fetch_all(&ctx.pool).await?
        };
        names.extend(shared.iter().cloned());
        names
    };
    names.sort_unstable();
    names.dedup();
    Reply::json(&names)
}

/// What the caller may see of the classifications in the filter.
async fn branches(ctx: &Ctx, user: &Principal) -> Result<Vec<Branch>, Stop> {
    let Filter { region, catalog } = Filter::read(ctx, user).await?;
    if let Some(catalog) = catalog {
        return Ok(sqlx::query_as(BRANCHES.of_catalog).bind(region).bind(catalog).fetch_all(&ctx.pool).await?);
    }
    let region = region.ok_or(ALL_REGIONS)?;
    let load = async { Ok(sqlx::query_as(BRANCHES.shared).bind(region).fetch_all(&ctx.pool).await?) };
    let shared = HELD_BRANCHES.of(region).get(ctx.writes, load).await?;
    let own: Vec<Branch> = if user.is_admin() {
        sqlx::query_as(BRANCHES.of_catalogs).bind(region).fetch_all(&ctx.pool).await?
    } else {
        sqlx::query_as(BRANCHES.of_own_catalogs).bind(region).bind(&user.id).fetch_all(&ctx.pool).await?
    };
    Ok(shared.iter().cloned().chain(own).collect())
}

#[derive(Debug, Serialize, PartialEq, Eq)]
struct Node {
    name: String,
    count: i64,
    children: Vec<Node>,
}

#[derive(Default)]
struct Level(HashMap<String, (i64, Level)>);

impl Level {
    fn add(&mut self, path: &[String], count: i64) {
        if let Some((name, rest)) = path.split_first() {
            let (total, below) = self.0.entry(name.clone()).or_default();
            *total += count;
            below.add(rest, count);
        }
    }

    /// By name without regard to case, the unspecified one last. `None` when names differ only in
    /// case: Python then keeps them as its query happened to return them.
    fn into_nodes(self) -> Option<Vec<Node>> {
        let mut nodes = Vec::with_capacity(self.0.len());
        for (name, (count, below)) in self.0 {
            nodes.push((
                (name == UNSPECIFIED, name.to_lowercase()),
                Node { name, count, children: below.into_nodes()? },
            ));
        }
        nodes.sort_unstable_by(|(a, _), (b, _)| a.cmp(b));
        if nodes.windows(2).any(|pair| pair[0].0 == pair[1].0) {
            return None;
        }
        Some(nodes.into_iter().map(|(_, node)| node).collect())
    }
}

fn nest(rows: Vec<Branch>, depth: usize, wanted: [Option<&str>; DEPTH]) -> Option<Vec<Node>> {
    let mut tree = Level::default();
    for row in rows {
        let levels = [row.collection, row.department, row.section, row.subsection];
        if !levels
            .iter()
            .zip(wanted)
            .all(|(stored, wanted)| wanted.is_none_or(|name| is_level(stored.as_deref(), name)))
        {
            continue;
        }
        let path: Vec<String> = levels
            .into_iter()
            .take(depth)
            .map(|name| match name.as_deref().map(py_strip) {
                None | Some("") => UNSPECIFIED.to_owned(),
                Some(name) => name.to_owned(),
            })
            .collect();
        tree.add(&path, row.count);
    }
    tree.into_nodes()
}

/// Whether a stored level is the wanted one, as the SQL of Python compares them.
fn is_level(stored: Option<&str>, wanted: &str) -> bool {
    if wanted == UNSPECIFIED {
        return stored.is_none_or(|name| name.trim_matches(' ').is_empty());
    }
    stored == Some(wanted)
}

/// `"Concrete//Walls"` names the first and the third level; an empty part matches anything.
fn prefix(path: &str) -> [Option<&str>; DEPTH] {
    let mut wanted = [None; DEPTH];
    for (place, part) in wanted.iter_mut().zip(py_strip(path).trim_matches('/').split('/')) {
        *place = Some(py_strip(part)).filter(|part| !part.is_empty());
    }
    wanted
}

pub async fn category_tree(ctx: Ctx, user: Principal) -> Outcome {
    let depth = match ctx.query("depth") {
        None | Some("4") => DEPTH,
        Some("1") => 1,
        Some("2") => 2,
        Some("3") => 3,
        Some(_) => return Err(Stop::Forward("a depth outside the limits")),
    };
    let wanted = prefix(ctx.query("parent_path").unwrap_or_default());
    let rows = branches(&ctx, &user).await?;
    let nodes = nest(rows, depth, wanted).ok_or(Stop::Forward("names that differ only in case"))?;
    Reply::json(&nodes)
}

#[derive(Serialize, sqlx::FromRow)]
struct Catalog {
    id: String,
    name: String,
    description: Option<String>,
    currency: String,
    source: String,
    created_by: Option<String>,
    item_count: i64,
    #[serde(rename = "created_at")]
    created: String,
    #[serde(rename = "updated_at")]
    updated: String,
}

const CATALOGS: &str = concat!(
    "SELECT c.id, c.name, c.description, c.currency, c.source, c.created_by, ",
    "(SELECT count(*) FROM oe_costs_item i WHERE i.catalog_id = c.id AND i.is_active) AS item_count, ",
    moment!("c.created_at"),
    " AS created, ",
    moment!("c.updated_at"),
    " AS updated FROM oe_costs_catalog c WHERE $2 OR c.created_by = $1 ORDER BY c.created_at DESC"
);

pub async fn catalogs(ctx: Ctx, user: Principal) -> Outcome {
    let rows: Vec<Catalog> = sqlx::query_as(CATALOGS).bind(&user.id).bind(user.is_admin()).fetch_all(&ctx.pool).await?;
    Reply::json(&rows)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_a_prefix() {
        assert_eq!(prefix(""), [None; 4]);
        assert_eq!(prefix(" / "), [None; 4]);
        assert_eq!(prefix("/A/ B /"), [Some("A"), Some("B"), None, None]);
        assert_eq!(prefix("A//C"), [Some("A"), None, Some("C"), None]);
        assert_eq!(prefix("A/B/C/D/E"), [Some("A"), Some("B"), Some("C"), Some("D")]);
    }

    #[test]
    fn nests_and_sorts() {
        let branch = |collection: Option<&str>, department: Option<&str>, count| Branch {
            collection: collection.map(str::to_owned),
            department: department.map(str::to_owned),
            section: None,
            subsection: None,
            count,
        };
        let rows = || {
            vec![
                branch(None, None, 1),
                branch(Some("beton"), Some("Wand"), 2),
                branch(Some(" beton "), Some(" "), 3),
                branch(Some("Ziegel"), None, 4),
                branch(Some("Abbruch"), Some("x"), 5),
                branch(Some(" "), Some("y"), 6),
            ]
        };
        let top: Vec<(String, i64, usize)> = nest(rows(), 2, [None; 4])
            .unwrap()
            .into_iter()
            .map(|node| (node.name, node.count, node.children.len()))
            .collect();
        let top: Vec<(&str, i64, usize)> =
            top.iter().map(|(name, count, below)| (name.as_str(), *count, *below)).collect();
        assert_eq!(top, [("Abbruch", 5, 1), ("beton", 5, 2), ("Ziegel", 4, 1), (UNSPECIFIED, 7, 2)]);
        assert!(nest(rows(), 1, [None; 4]).unwrap().iter().all(|node| node.children.is_empty()));
        let below = |wanted| {
            nest(rows(), 2, wanted).unwrap().into_iter().map(|node| (node.name, node.count)).collect::<Vec<_>>()
        };
        assert_eq!(below([Some("beton"), None, None, None]), [("beton".to_owned(), 2)]);
        assert_eq!(below([Some(UNSPECIFIED), Some("y"), None, None]), [(UNSPECIFIED.to_owned(), 6)]);
        assert!(below([None, Some("z"), None, None]).is_empty());
        let alike = vec![branch(Some("Beton"), None, 1), branch(Some("beton"), None, 1)];
        assert!(nest(alike, 1, [None; 4]).is_none());
    }
}
