//! The assets of a project: the tracked elements of all its models.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    stored::{Id, Record, Stored, failed},
    text::py_strip,
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

#[derive(FromRow)]
struct Row {
    id: Id,
    model_id: Id,
    project_id: Id,
    model_name: String,
    stable_id: String,
    element_type: Option<String>,
    name: Option<String>,
    storey: Option<String>,
    discipline: Option<String>,
    asset_info: Stored<Option<Record>>,
}

#[derive(Serialize)]
struct Asset {
    id: Id,
    model_id: Id,
    project_id: Id,
    model_name: String,
    stable_id: String,
    element_type: Option<String>,
    name: Option<String>,
    storey: Option<String>,
    discipline: Option<String>,
    asset_info: Record,
    manufacturer: Option<String>,
    model: Option<String>,
    serial_number: Option<String>,
    warranty_until: Option<String>,
    operational_status: Option<String>,
    asset_tag: Option<String>,
}

#[derive(Serialize)]
struct Assets {
    items: Vec<Asset>,
    total: i64,
    offset: i64,
    limit: i64,
}

fn text(info: &Record, key: &str) -> Result<Option<String>, Stop> {
    match info.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(Stop::Forward("a field of an asset that is no text")),
    }
}

impl TryFrom<Row> for Asset {
    type Error = Stop;

    fn try_from(row: Row) -> Result<Self, Stop> {
        let info = row.asset_info.0.unwrap_or_default();
        Ok(Self {
            id: row.id,
            model_id: row.model_id,
            project_id: row.project_id,
            model_name: row.model_name,
            stable_id: row.stable_id,
            element_type: row.element_type,
            name: row.name,
            storey: row.storey,
            discipline: row.discipline,
            manufacturer: text(&info, "manufacturer")?,
            model: text(&info, "model")?,
            serial_number: text(&info, "serial_number")?,
            warranty_until: text(&info, "warranty_until")?,
            operational_status: text(&info, "operational_status")?,
            asset_tag: text(&info, "asset_tag")?,
            asset_info: info,
        })
    }
}

macro_rules! tracked {
    () => {
        " FROM oe_bim_element e JOIN oe_bim_model m ON e.model_id = m.id \
         WHERE m.project_id = $1 AND e.is_tracked_asset AND ($2::text IS NULL OR e.element_type = $2) \
         AND ($3::text IS NULL OR e.asset_info::jsonb #>> '{operational_status}' = $3) \
         AND ($4::text IS NULL OR lower(e.stable_id) LIKE $4 OR lower(coalesce(e.name, '')) LIKE $4 \
         OR lower(coalesce(e.asset_info::jsonb #>> '{serial_number}', '')) LIKE $4 \
         OR lower(coalesce(e.asset_info::jsonb #>> '{asset_tag}', '')) LIKE $4 \
         OR lower(coalesce(e.asset_info::jsonb #>> '{manufacturer}', '')) LIKE $4)"
    };
}

pub async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let project = ask::required(ask::id(&ctx, "project_id")?)?;
    let element_type = ask::text(&ctx, "element_type", 0, usize::MAX)?;
    let status = ask::text(&ctx, "operational_status", 0, usize::MAX)?;
    let search = ask::text(&ctx, "search", 1, 200)?.map(py_strip).filter(|search| !search.is_empty());
    let pattern = search.map(|search| format!("%{}%", search.to_lowercase()));
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 500)?.unwrap_or(100);
    super::may_open(&ctx, &user, project).await?;
    let total: i64 = sqlx::query_scalar(concat!("SELECT count(*)", tracked!()))
        .bind(project)
        .bind(element_type)
        .bind(status)
        .bind(pattern.as_deref())
        .fetch_one(&ctx.pool)
        .await?;
    let rows: Vec<Row> = sqlx::query_as(concat!(
        "SELECT e.id, e.model_id, m.project_id, m.name AS model_name, e.stable_id, e.element_type, e.name, ",
        "e.storey, e.discipline, e.asset_info::text AS asset_info",
        tracked!(),
        " ORDER BY m.name, e.stable_id, e.id OFFSET $5 LIMIT $6"
    ))
    .bind(project)
    .bind(element_type)
    .bind(status)
    .bind(pattern.as_deref())
    .bind(offset)
    .bind(limit)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let items = rows.into_iter().map(Asset::try_from).collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&Assets { items, total, offset, limit })
}
