//! The activity feed of a bill and of a project.

use oe_core::{Ctx, Outcome, PageQuery, Principal, Reply, Stop, moment, text::py_strip};
use serde::Serialize;

use crate::{
    access,
    stored::{Fields, object},
};

#[derive(sqlx::FromRow)]
struct Row {
    id: String,
    project_id: Option<String>,
    boq_id: Option<String>,
    user_id: Option<String>,
    user_name: Option<String>,
    action: String,
    target_type: String,
    target_id: Option<String>,
    description: Option<String>,
    changes: Option<String>,
    metadata: Option<String>,
    created: String,
}

/// Reads were once logged, too; those entries are left out.
macro_rules! feed {
    ($name:literal, $of:literal) => {
        (
            concat!("SELECT count(*) FROM oe_boq_activity_log WHERE action <> 'cost_breakdown.computed' AND ", $of),
            concat!(
                "SELECT a.id, a.project_id, a.boq_id, a.user_id, ",
                $name,
                " AS user_name, a.action, a.target_type, a.target_id, a.description, a.changes::text AS changes, ",
                "a.metadata::text AS metadata, ",
                moment!("a.created_at"),
                " AS created FROM oe_boq_activity_log a WHERE a.action <> 'cost_breakdown.computed' AND a.",
                $of,
                " ORDER BY a.created_at DESC LIMIT $2 OFFSET $3"
            ),
        )
    };
}

const OF_BILL: (&str, &str) = feed!(
    "(SELECT COALESCE(NULLIF(u.full_name, ''), NULLIF(u.email, '')) FROM oe_users_user u WHERE u.id = a.user_id)",
    "boq_id = $1"
);
/// The feed of a project names nobody.
const OF_PROJECT: (&str, &str) = feed!("NULL::text", "project_id = $1");

#[derive(Serialize)]
struct Item {
    id: String,
    project_id: Option<String>,
    boq_id: Option<String>,
    user_id: Option<String>,
    user_name: Option<String>,
    action: String,
    target_type: String,
    target_id: Option<String>,
    description: String,
    changes: Fields,
    metadata: Fields,
    created_at: String,
}

#[derive(Serialize)]
struct List {
    items: Vec<Item>,
    total: i64,
    offset: i64,
    limit: i64,
}

/// An entry without a sentence of its own is described by its action.
fn describe(action: &str, description: Option<&str>) -> String {
    let text = py_strip(description.unwrap_or_default());
    let bare = action.strip_prefix("boq.").unwrap_or(action);
    if !text.is_empty() && text != action && text.strip_prefix("boq.") != Some(action) {
        return text.to_owned();
    }
    let words = bare.replace(['.', '_'], " ");
    let words = words.split_whitespace().collect::<Vec<_>>().join(" ");
    let mut letters = words.chars();
    match letters.next() {
        Some(first) => first.to_uppercase().chain(letters).collect(),
        None => action.to_owned(),
    }
}

async fn read(ctx: &Ctx, (count, rows): (&'static str, &'static str), id: &str, page: PageQuery) -> Outcome {
    let total = sqlx::query_scalar(count).bind(id).fetch_one(&ctx.pool).await?;
    let rows: Vec<Row> = sqlx::query_as(rows).bind(id).bind(page.limit).bind(page.offset).fetch_all(&ctx.pool).await?;
    let item = |row: Row| {
        Ok(Item {
            description: describe(&row.action, row.description.as_deref()),
            changes: object(row.changes.as_deref())?,
            metadata: object(row.metadata.as_deref())?,
            id: row.id,
            project_id: row.project_id,
            boq_id: row.boq_id,
            user_id: row.user_id,
            user_name: row.user_name,
            action: row.action,
            target_type: row.target_type,
            target_id: row.target_id,
            created_at: row.created,
        })
    };
    let items = rows.into_iter().map(item).collect::<Result<_, Stop>>()?;
    Reply::json(&List { items, total, offset: page.offset, limit: page.limit })
}

fn page(ctx: &Ctx) -> Result<PageQuery, Stop> {
    PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)
}

pub async fn of_bill(ctx: Ctx, user: Principal) -> Outcome {
    let page = page(&ctx)?;
    let bill = access::bill(&ctx, &user).await?;
    read(&ctx, OF_BILL, bill, page).await
}

pub async fn of_project(ctx: Ctx, _: Principal) -> Outcome {
    read(&ctx, OF_PROJECT, ctx.project()?, page(&ctx)?).await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn descriptions() {
        for (action, description, shown) in [
            ("boq_created", Some(" Created BOQ 'A' "), "Created BOQ 'A'"),
            ("boq_created", Some("boq_created"), "Boq created"),
            ("position.updated", Some("boq.position.updated"), "Position updated"),
            ("boq.markup.added", None, "Markup added"),
            ("boq.markup.added", Some("boq.markup.added"), "Markup added"),
            ("boq.", Some(""), "boq."),
            ("", None, ""),
        ] {
            assert_eq!(describe(action, description), shown, "{action}");
        }
    }
}
