//! The BCF project list and the viewpoints of a topic.

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, stored};
use serde::Serialize;
use serde_json::{Map, Value};

use crate::{Project, unread};

macro_rules! visible {
    () => {
        "($1 OR p.owner_id = $2 \
         OR p.id IN (SELECT t.project_id FROM oe_teams_team t \
                       JOIN oe_teams_membership m ON m.team_id = t.id WHERE m.user_id = $2) \
         OR COALESCE(p.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
            IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $2)) \
         AND p.status <> 'archived'"
    };
}

const PROJECTS: &str = concat!(
    "SELECT p.id AS project_id, p.name FROM oe_projects_project p WHERE ",
    visible!(),
    " ORDER BY p.created_at DESC"
);

/// Python hides the projects of other packs while a pack is active, and only Python knows
/// whether one is. Where no listed project belongs to a pack, both answers are the same.
const OF_A_PACK: &str = concat!(
    "SELECT EXISTS (SELECT 1 FROM oe_projects_project p WHERE ",
    visible!(),
    " AND p.metadata ->> 'partner_pack' IS NOT NULL)"
);

pub(crate) async fn projects(ctx: Ctx, user: Principal) -> Outcome {
    let packed: bool = sqlx::query_scalar(OF_A_PACK).bind(user.is_admin()).bind(&user.id).fetch_one(&ctx.pool).await?;
    if packed {
        return Err(Stop::Forward("projects of a pack, which Python filters"));
    }
    let rows: Vec<Project> = sqlx::query_as(PROJECTS).bind(user.is_admin()).bind(&user.id).fetch_all(&ctx.pool).await?;
    Reply::json(&rows)
}

#[derive(Serialize)]
pub(crate) struct Vector {
    x: f64,
    y: f64,
    z: f64,
}

/// The two cameras differ in the name and the default of their last figure.
#[derive(Serialize)]
pub(crate) struct Camera {
    camera_view_point: Vector,
    camera_direction: Vector,
    camera_up_vector: Vector,
    #[serde(skip_serializing_if = "Option::is_none")]
    view_to_world_scale: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    field_of_view: Option<f64>,
}

#[derive(Serialize)]
pub(crate) struct Viewpoint {
    pub(crate) guid: String,
    pub(crate) index: usize,
    pub(crate) orthogonal_camera: Option<Camera>,
    pub(crate) perspective_camera: Option<Camera>,
    pub(crate) snapshot: Option<()>,
}

fn number(of: &Map<String, Value>, key: &str, absent: f64) -> Result<f64, Stop> {
    match of.get(key) {
        None => Ok(absent),
        Some(value) => value.as_f64().filter(|number| stored::plain(*number)).ok_or_else(unread),
    }
}

fn vector(camera: &Map<String, Value>, key: &str) -> Result<Vector, Stop> {
    let empty = Map::new();
    let of = match camera.get(key) {
        None => &empty,
        Some(value) => value.as_object().ok_or_else(unread)?,
    };
    Ok(Vector { x: number(of, "x", 0.0)?, y: number(of, "y", 0.0)?, z: number(of, "z", 0.0)? })
}

pub(crate) fn camera(data: &Map<String, Value>, key: &str, perspective: bool) -> Result<Option<Camera>, Stop> {
    let of = match data.get(key) {
        None | Some(Value::Null) => return Ok(None),
        Some(value) => value.as_object().ok_or_else(unread)?,
    };
    Ok(Some(Camera {
        camera_view_point: vector(of, "camera_view_point")?,
        camera_direction: vector(of, "camera_direction")?,
        camera_up_vector: vector(of, "camera_up_vector")?,
        view_to_world_scale: if perspective { None } else { Some(number(of, "view_to_world_scale", 1.0)?) },
        field_of_view: if perspective { Some(number(of, "field_of_view", 60.0)?) } else { None },
    }))
}

pub(crate) const TOPIC_OF_PROJECT: &str = "\
    SELECT EXISTS (SELECT 1 FROM oe_collaboration_comment \
     WHERE id = $2 AND entity_type = 'bcf_topic' AND entity_id = $1)";

const VIEWPOINTS: &str = "\
    SELECT id, data::text FROM oe_collaboration_viewpoint \
     WHERE entity_type = 'bcf_topic' AND entity_id = $1 ORDER BY created_at";

pub(crate) async fn viewpoints(ctx: Ctx, _: Principal) -> Outcome {
    let topic = ctx.id("topic_guid")?;
    let known: bool =
        sqlx::query_scalar(TOPIC_OF_PROJECT).bind(ctx.project()?).bind(topic).fetch_one(&ctx.pool).await?;
    if !known {
        return Err(Stop::Forward("Python words this refusal"));
    }
    let rows: Vec<(String, Option<String>)> = sqlx::query_as(VIEWPOINTS).bind(topic).fetch_all(&ctx.pool).await?;
    let list = rows
        .into_iter()
        .enumerate()
        .map(|(index, (guid, data))| {
            let data: Value = match data {
                Some(text) => serde_json::from_str(&text).map_err(|_| unread())?,
                None => Value::Null,
            };
            let data = match data {
                Value::Object(data) => data,
                other if !oe_core::json::truthy(&other) => Map::new(),
                _ => return Err(unread()),
            };
            Ok(Viewpoint {
                guid,
                index,
                orthogonal_camera: camera(&data, "orthogonal_camera", false)?,
                perspective_camera: camera(&data, "perspective_camera", true)?,
                snapshot: None,
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&list)
}
