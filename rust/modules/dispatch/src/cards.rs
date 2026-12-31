//! The cards of one kind the dispatcher can drag onto the board, `DispatchService.cards`.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, ask, stored::failed, text::py_strip};
use serde::Serialize;

#[derive(Serialize)]
struct Card {
    card_kind: &'static str,
    card_ref: String,
    label: String,
    subtitle: String,
    status: &'static str,
}

#[derive(Serialize)]
struct Cards {
    items: Vec<Card>,
    total: i64,
    limit: i64,
    offset: i64,
}

#[derive(sqlx::FromRow)]
struct Row {
    id: String,
    first: String,
    second: String,
    third: String,
    size: i32,
}

/// The rows of one kind: `$1` is the pattern searched for.
macro_rules! of_kind {
    ($columns:literal, $from:literal, $by_name:literal, $by_code:literal, $order:literal) => {
        (
            concat!(
                "SELECT ",
                $columns,
                " FROM ",
                $from,
                " AND ($1::text IS NULL OR ",
                $by_name,
                " ILIKE $1",
                $by_code,
                ") ORDER BY ",
                $order,
                " LIMIT $2 OFFSET $3"
            ),
            concat!("SELECT count(*) FROM ", $from, " AND ($1::text IS NULL OR ", $by_name, " ILIKE $1", $by_code, ")"),
        )
    };
}

const WORKERS: (&str, &str) = of_kind!(
    "r.id::text AS id, r.name AS first, r.code AS second, '' AS third, 0 AS size",
    "oe_resources_resource r WHERE r.resource_type = 'person' AND r.status <> 'inactive'",
    "r.name",
    " OR r.code ILIKE $1",
    "r.name"
);
const EQUIPMENT: (&str, &str) = of_kind!(
    "e.id::text AS id, e.code || ' ' || e.name AS first, e.type_code AS second, e.status AS third, 0 AS size",
    "oe_equipment_equipment e WHERE e.status <> 'decommissioned'",
    "e.name",
    " OR e.code ILIKE $1",
    "e.code"
);
const RENTALS: (&str, &str) = of_kind!(
    "r.id::text AS id, e.code || ' ' || e.name AS first, r.start_date::text AS second, \
     COALESCE(r.end_date::text, '') AS third, 0 AS size",
    "oe_equipment_rental r JOIN oe_equipment_equipment e ON e.id = r.equipment_id WHERE r.status = 'active'",
    "e.name",
    " OR e.code ILIKE $1",
    "e.code"
);
const CREWS: (&str, &str) = of_kind!(
    "c.id::text AS id, c.name AS first, c.trade AS second, '' AS third, \
     CASE WHEN json_typeof(c.member_ids::json) = 'array' THEN json_array_length(c.member_ids::json) \
          ELSE -1 END AS size",
    "oe_dispatch_crew c WHERE c.is_active",
    "c.name",
    "",
    "c.name"
);

pub(crate) async fn list_cards(ctx: Ctx, _: Principal) -> Outcome {
    let kind = ask::one_of(&ctx, "kind", &["crew", "worker", "equipment", "rental"])?.unwrap_or("worker");
    let q = py_strip(ask::text(&ctx, "q", 0, 100)?.unwrap_or_default());
    let limit = ask::whole(&ctx, "limit", 1, 200)?.unwrap_or(50);
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let like = (!q.is_empty()).then(|| format!("%{q}%"));
    let (card_kind, (rows, count)) = match kind {
        "worker" => ("worker", WORKERS),
        "equipment" => ("equipment", EQUIPMENT),
        "rental" => ("rental", RENTALS),
        _ => ("crew", CREWS),
    };
    let total: i64 = sqlx::query_scalar(count).bind(like.as_deref()).fetch_one(&ctx.pool).await.map_err(failed)?;
    let rows: Vec<Row> = sqlx::query_as(rows)
        .bind(like.as_deref())
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let items = rows
        .into_iter()
        .map(|row| {
            let (label, subtitle, status) = match card_kind {
                "equipment" => {
                    let status = if row.third == "under_maintenance" { "maintenance" } else { "" };
                    (row.first, row.second, status)
                }
                "rental" => {
                    let span = format!("{} - {}", row.second, row.third);
                    (row.first, span.trim_matches([' ', '-']).to_owned(), "")
                }
                "crew" => {
                    if row.size < 0 {
                        return Err(Stop::Forward("members that are no list"));
                    }
                    let subtitle = format!("{} {}", row.size, row.second);
                    (row.first, py_strip(&subtitle).to_owned(), "")
                }
                _ => (row.first, row.second, ""),
            };
            Ok(Card { card_kind, card_ref: row.id, label, subtitle, status })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&Cards { items, total, limit, offset })
}
