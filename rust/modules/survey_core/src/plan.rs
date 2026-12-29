//! What the plan editor reads: points with their revision, the sketch layer and the history.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    json::{Writer, truthy},
    moment, room, rows,
    stored::{self, Fraction, Id, Record, failed},
};
use serde::Serialize;
use serde_json::Value;

/// Python hands out no more points than this.
const MOST: i64 = 50_000;
/// From here on the answer is read as a long one.
const MANY: i64 = 1000;

#[derive(Serialize, sqlx::FromRow)]
struct PlanPoint {
    id: Id,
    point_id: String,
    e: Fraction,
    n: Fraction,
    z: Option<Fraction>,
    code: String,
    kind: String,
    source_line: Option<i32>,
    rev: i32,
}

const POINTS: &str = "\
    SELECT p.id, p.point_id, p.e::float8 AS e, p.n::float8 AS n, p.z::float8 AS z, p.code, p.kind, p.source_line, \
           COALESCE(r.rev, 0) AS rev \
      FROM oe_survey_point p \
      LEFT JOIN (SELECT entity_id, max(rev) AS rev FROM oe_survey_edit \
                  WHERE project_id = $1 AND entity_type = 'point' GROUP BY entity_id) r ON r.entity_id = p.id \
     WHERE p.project_id = $1 ORDER BY p.source_line, p.point_id, p.id LIMIT $2";

pub(crate) async fn points(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let count = "SELECT count(*) FROM (SELECT 1 FROM oe_survey_point WHERE project_id = $1 LIMIT $2) AS few";
    let found: i64 = sqlx::query_scalar(count).bind(project).bind(MANY + 1).fetch_one(&ctx.pool).await?;
    if found > MANY {
        room::big().await?;
    }
    let mut answer = Writer::default();
    answer.open_list("items")?;
    let listed = sqlx::query_as::<_, PlanPoint>(POINTS).bind(project).bind(MOST).fetch(&ctx.pool);
    rows::each(listed, |point| answer.entry(&point)).await?;
    answer.close_list();
    answer.finish()
}

#[derive(sqlx::FromRow)]
struct Drawn {
    entity_id: String,
    rev: i32,
    after: Option<String>,
}

#[derive(Serialize)]
struct Feature {
    id: String,
    layer: Value,
    geometry: Value,
    properties: Value,
    rev: i32,
    #[serde(rename = "entityType")]
    entity_type: &'static str,
    #[serde(rename = "entityId")]
    entity_id: String,
}

#[derive(Serialize)]
struct Features {
    features: Vec<Feature>,
}

/// A stored object of an edit, or nothing.
fn object(text: Option<&str>) -> Result<Option<Record>, Stop> {
    let Some(text) = text else { return Ok(None) };
    stored::read::<Option<Record>>(text).ok_or(Stop::Forward("an edit of another shape"))
}

pub(crate) async fn sketch(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let sql = "SELECT entity_id, rev, after::text AS after FROM oe_survey_edit \
               WHERE project_id = $1 AND entity_type = 'sketch' ORDER BY entity_id, rev, id";
    let drawn: Vec<Drawn> = sqlx::query_as(sql).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    // The last revision of each entity, in the order of their ids.
    let mut latest: Vec<Drawn> = Vec::new();
    for edit in drawn {
        match latest.last_mut() {
            Some(last) if last.entity_id == edit.entity_id => *last = edit,
            _ => latest.push(edit),
        }
    }
    let mut features = Vec::new();
    for edit in latest {
        let Some(mut after) = object(edit.after.as_deref())?.filter(|after| !after.is_empty()) else { continue };
        let mut take = |name: &str| after.get_mut(name).map(Value::take).filter(truthy);
        let layer = take("layer").unwrap_or_else(|| Value::from("sketch"));
        let properties = take("properties").unwrap_or_else(|| Value::Object(Record::new()));
        let geometry = after.get_mut("geometry").map(Value::take).unwrap_or_default();
        features.push(Feature {
            id: edit.entity_id.clone(),
            layer,
            geometry,
            properties,
            rev: edit.rev,
            entity_type: "sketch",
            entity_id: edit.entity_id,
        });
    }
    Reply::json(&Features { features })
}

pub(crate) struct EditsAsked<'a> {
    entity_type: &'a str,
    entity_id: &'a str,
    limit: i64,
}

impl<'a> EditsAsked<'a> {
    pub(crate) fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            entity_type: ask::text(ctx, "entity_type", 0, 32)?.unwrap_or_default(),
            entity_id: ask::text(ctx, "entity_id", 0, 64)?.unwrap_or_default(),
            limit: ask::whole(ctx, "limit", 1, 1000)?.unwrap_or(200),
        })
    }
}

#[derive(sqlx::FromRow)]
struct Edit {
    id: Id,
    entity_type: String,
    entity_id: String,
    rev: i32,
    op: String,
    before: Option<String>,
    after: Option<String>,
    author: Option<Id>,
    author_name: String,
    created: String,
    note: String,
}

const EDITS: &str = concat!(
    "SELECT t.id, t.entity_type, t.entity_id, t.rev, t.op, t.before::text AS before, t.after::text AS after, \
     t.author, t.author_name, ",
    moment!("t.created_at"),
    " AS created, t.note FROM oe_survey_edit t WHERE t.project_id = $1 AND ($2 = '' OR t.entity_type = $2) \
     AND ($3 = '' OR t.entity_id = $3) ORDER BY t.created_at DESC, t.rev DESC, t.id LIMIT $4"
);

#[derive(Serialize)]
struct EditRow {
    id: String,
    entity_type: String,
    entity_id: String,
    rev: i32,
    op: String,
    before: Option<Record>,
    after: Option<Record>,
    author: Option<String>,
    author_name: String,
    created_at: String,
    note: String,
    summary: String,
}

#[derive(Serialize)]
struct Edits {
    items: Vec<EditRow>,
}

/// The point of an edit's geometry, when it is one. Every other shape that Python handles with an
/// exception or a silent nothing is left to Python.
fn position(state: Option<&Record>) -> Result<Option<(f64, f64)>, Stop> {
    const ODD: Stop = Stop::Forward("a geometry of another shape");
    let Some(geometry) = state.and_then(|state| state.get("geometry")).filter(|value| truthy(value)) else {
        return Ok(None);
    };
    let Value::Object(geometry) = geometry else { return Err(ODD) };
    if geometry.get("type").and_then(Value::as_str) != Some("Point") {
        return Ok(None);
    }
    let at = |index: usize| geometry.get("coordinates")?.as_array()?.get(index)?.as_f64();
    at(0).zip(at(1)).map(Some).ok_or(ODD)
}

/// `f"{value:+.3f}"`. A value exactly between two steps is an odd number of 16ths.
fn signed(value: f64) -> Result<String, Stop> {
    let parts = value * 16.0;
    if parts.fract() == 0.0 && parts % 2.0 != 0.0 || value == 0.0 && value.is_sign_negative() {
        return Err(Stop::Forward("a shift on the edge of its rounding"));
    }
    Ok(format!("{value:+.3}"))
}

/// The shift of a point in metres.
fn summary(before: Option<&Record>, after: Option<&Record>) -> Result<String, Stop> {
    let (before, after) = (position(before)?, position(after)?);
    let Some(((e0, n0), (e1, n1))) = before.zip(after) else { return Ok(String::new()) };
    let (de, dn) = (e1 - e0, n1 - n0);
    if de == 0.0 && dn == 0.0 {
        return Ok(String::new());
    }
    Ok(format!("{} / {}", signed(de)?, signed(dn)?))
}

fn row(edit: Edit) -> Result<EditRow, Stop> {
    let (before, after) = (object(edit.before.as_deref())?, object(edit.after.as_deref())?);
    Ok(EditRow {
        summary: summary(before.as_ref(), after.as_ref())?,
        id: edit.id.0,
        entity_type: edit.entity_type,
        entity_id: edit.entity_id,
        rev: edit.rev,
        op: edit.op,
        before,
        after,
        author: edit.author.map(|id| id.0),
        author_name: edit.author_name,
        created_at: edit.created,
        note: edit.note,
    })
}

pub(crate) async fn edits(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let asked = EditsAsked::read(&ctx)?;
    let found: Vec<Edit> = sqlx::query_as(EDITS)
        .bind(project)
        .bind(asked.entity_type)
        .bind(asked.entity_id)
        .bind(asked.limit)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let items = found.into_iter().map(row).collect::<Result<Vec<_>, _>>()?;
    Reply::json(&Edits { items })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_shift_of_a_point() {
        let state = |e: f64| object(Some(&format!(r#"{{"geometry":{{"type":"Point","coordinates":[{e},2.0]}}}}"#)));
        let (a, b) = (state(10.0).unwrap(), state(10.25).unwrap());
        assert_eq!(summary(a.as_ref(), b.as_ref()).unwrap(), "+0.250 / +0.000");
        assert_eq!(summary(a.as_ref(), a.as_ref()).unwrap(), "");
        assert_eq!(summary(None, a.as_ref()).unwrap(), "");
    }
}
