//! Preliminaries: the site running costs of a project, line by line and rolled up by category.

mod starter;

mod write;

use http::Method;
use std::collections::BTreeMap;

use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State, Stop, moment, projects,
    stored::{Id, failed},
    text::py_strip,
};
use rust_decimal::Decimal;
use serde::Serialize;
use sqlx::FromRow;

const PERMISSION: Option<&str> = Some("preliminaries.read");

#[must_use]
pub fn module() -> Module {
    let of_project = Access::Project { permission: PERMISSION, rule: Rule::Shared };
    let by_row = Access::NoProject { permission: PERMISSION, reason: "the handler checks the project of the row" };
    let shipped = Access::NoProject { permission: PERMISSION, reason: "a list that ships with the platform" };
    let removal = Access::NoProject {
        permission: Some("preliminaries.delete"),
        reason: "the handler checks the project of the record",
    };
    Module::new("preliminaries")
        .get("get_starter_checklist", "/api/v1/preliminaries/starter-checklist/", shipped, State::On, checklist)
        .get("list_items", "/api/v1/preliminaries/items/", of_project, State::On, items)
        .get("get_summary", "/api/v1/preliminaries/projects/{project_id}/summary/", of_project, State::On, summary)
        .get("get_item", "/api/v1/preliminaries/items/{item_id}/", by_row, State::On, item)
        .write(
            "delete_item",
            Method::DELETE,
            "/api/v1/preliminaries/items/{item_id}/",
            removal,
            State::On,
            write::delete,
        )
}

#[derive(Serialize)]
struct Checklist {
    items: &'static [starter::Suggestion],
}

async fn checklist(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&Checklist { items: &starter::SUGGESTIONS })
}

#[derive(FromRow)]
struct Stored {
    id: Id,
    project_id: Id,
    label: String,
    category: String,
    item_type: String,
    rate_per_period: Money,
    periods: Money,
    fixed_amount: Money,
    sort_order: i32,
    by_time: Money,
    at_once: Money,
    created: String,
    updated: String,
}

/// Postgres rounds a half away from zero, as Python's ROUND_HALF_UP does.
macro_rules! items {
    () => {
        concat!(
            "SELECT t.id, t.project_id, t.label, t.category, t.item_type, t.rate_per_period, t.periods, \
             t.fixed_amount, t.sort_order, round(t.rate_per_period * t.periods, 2) AS by_time, \
             round(t.fixed_amount, 2) AS at_once, ",
            moment!("t.created_at"),
            " AS created, ",
            moment!("t.updated_at"),
            " AS updated FROM oe_preliminaries_item t "
        )
    };
}

impl Stored {
    fn fixed(&self) -> bool {
        py_strip(&self.item_type).to_lowercase() == "fixed"
    }

    fn total(&self) -> Decimal {
        if self.fixed() { self.at_once.0 } else { self.by_time.0 }
    }
}

#[derive(Serialize)]
struct Item {
    id: Id,
    project_id: Id,
    label: String,
    category: String,
    item_type: String,
    rate_per_period: Money,
    periods: Money,
    fixed_amount: Money,
    sort_order: i32,
    line_total: Money,
    created_at: String,
    updated_at: String,
    validation_warnings: [(); 0],
}

fn or(stored: String, fallback: &str) -> String {
    if stored.is_empty() { fallback.to_owned() } else { stored }
}

impl From<Stored> for Item {
    fn from(row: Stored) -> Self {
        let line_total = Money(row.total());
        Self {
            id: row.id,
            project_id: row.project_id,
            label: row.label,
            category: or(row.category, "general"),
            item_type: or(row.item_type, "time_related"),
            rate_per_period: row.rate_per_period,
            periods: row.periods,
            fixed_amount: row.fixed_amount,
            sort_order: row.sort_order,
            line_total,
            created_at: row.created,
            updated_at: row.updated,
            validation_warnings: [],
        }
    }
}

async fn listed(ctx: &Ctx) -> Result<Vec<Stored>, Stop> {
    sqlx::query_as(concat!(items!(), "WHERE t.project_id = $1 ORDER BY t.sort_order, t.created_at"))
        .bind(ctx.project()?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)
}

async fn items(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<Item> = listed(&ctx).await?.into_iter().map(Item::from).collect();
    Reply::json(&rows)
}

async fn item(ctx: Ctx, user: Principal) -> Outcome {
    let row: Stored = sqlx::query_as(concat!(items!(), "WHERE t.id = $1"))
        .bind(ctx.id("item_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?
        .ok_or(Stop::Forward("Python says what was not found"))?;
    projects::check(&ctx.pool, &row.project_id.0, &user, Rule::Shared).await?;
    Reply::json(&Item::from(row))
}

/// An amount of money with two places.
fn cents(amount: Decimal) -> Money {
    Money(amount).round(2)
}

#[derive(Default)]
struct Sums {
    by_time: Decimal,
    at_once: Decimal,
    count: usize,
}

#[derive(Serialize)]
struct Category {
    category: String,
    time_related_total: Money,
    fixed_total: Money,
    total: Money,
    item_count: usize,
}

#[derive(Serialize)]
struct Summary<'a> {
    project_id: &'a str,
    categories: Vec<Category>,
    time_related_total: Money,
    fixed_total: Money,
    grand_total: Money,
    item_count: usize,
}

async fn summary(ctx: Ctx, _: Principal) -> Outcome {
    let mut categories: BTreeMap<String, Sums> = BTreeMap::new();
    let mut all = Sums::default();
    for row in listed(&ctx).await? {
        let category = or(py_strip(&row.category).to_owned(), "general");
        let sums = categories.entry(category).or_default();
        for into in [sums, &mut all] {
            if row.fixed() {
                into.at_once += row.total();
            } else {
                into.by_time += row.total();
            }
            into.count += 1;
        }
    }
    let categories = categories.into_iter().map(|(category, sums)| Category {
        category,
        time_related_total: cents(sums.by_time),
        fixed_total: cents(sums.at_once),
        total: cents(sums.by_time + sums.at_once),
        item_count: sums.count,
    });
    Reply::json(&Summary {
        project_id: ctx.project()?,
        categories: categories.collect(),
        time_related_total: cents(all.by_time),
        fixed_total: cents(all.at_once),
        grand_total: cents(all.by_time + all.at_once),
        item_count: all.count,
    })
}
