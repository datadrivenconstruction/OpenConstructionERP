//! Smart views: what a user sees of a model by rule. The views of a user, one view, the built-in ones.

mod rules;
mod write;

use http::{Method, StatusCode};
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Refusal, Reply, State, Stop, ask, moment,
    stored::{Id, Record, alike, failed},
};
use rules::Rule;
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

const PERMISSION: &str = "smart_views.read";
const ONE: &str = "/api/v1/smart-views/{view_id}";

#[must_use]
pub fn module() -> Module {
    let readable = Access::NoProject { permission: Some(PERMISSION), reason: "the query knows who may read a view" };
    let of_view = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks who may change the view",
    };
    let new = of_view("smart_views.create");
    let edit = of_view("smart_views.update");
    let remove = of_view("smart_views.delete");
    Module::new("smart_views")
        .get("list_smart_views", "/api/v1/smart-views/", readable, State::On, listed)
        .get(
            "list_smart_view_presets",
            "/api/v1/smart-views/presets",
            Access::Permission(PERMISSION),
            State::On,
            presets,
        )
        .get("get_smart_view", "/api/v1/smart-views/{view_id}", readable, State::On, one)
        .write_body("create_smart_view", Method::POST, "/api/v1/smart-views/", new, State::On, write::create_smart_view)
        .write_body(
            "install_smart_view_preset",
            Method::POST,
            "/api/v1/smart-views/presets/{preset_id}/install",
            new,
            State::On,
            write::install_smart_view_preset,
        )
        .write_body("update_smart_view", Method::PUT, ONE, edit, State::On, write::update_smart_view)
        .write("delete_smart_view", Method::DELETE, ONE, remove, State::On, write::delete_smart_view)
}

/// `$1` is the user, `$2` whether views of archived projects count. A project is read by its owner only.
macro_rules! views {
    ($rest:literal) => {
        concat!(
            "WITH own AS (SELECT id FROM oe_projects_project WHERE owner_id = $1 AND ($2 OR status <> 'archived')) ",
            "SELECT t.id, t.scope_type, t.scope_id, t.name, t.description, t.folder, t.rules::text AS rules, ",
            "t.default_action, t.color_legend::text AS color_legend, t.created_by, ",
            moment!("t.created_at"),
            " AS created_at, ",
            moment!("t.updated_at"),
            " AS updated_at, CASE WHEN t.created_by = $1 THEN t.share_token END AS share_token ",
            "FROM oe_smart_view t WHERE ((t.scope_type = 'user' AND t.scope_id = $1) ",
            "OR (t.scope_type = 'project' AND t.scope_id IN (SELECT id FROM own)) ",
            "OR (t.scope_type = 'federation' AND t.scope_id IN ",
            "(SELECT f.id FROM oe_bim_federation f JOIN own ON own.id = f.project_id))) ",
            $rest
        )
    };
}

pub(crate) use views;

#[derive(FromRow)]
struct Row {
    id: Id,
    scope_type: String,
    scope_id: Id,
    name: String,
    description: Option<String>,
    folder: Option<String>,
    rules: String,
    default_action: String,
    color_legend: Option<String>,
    created_by: Id,
    created_at: String,
    updated_at: String,
    share_token: Option<String>,
}

#[derive(Serialize)]
struct View {
    id: Id,
    scope_type: String,
    scope_id: Id,
    name: String,
    description: Option<String>,
    folder: Option<String>,
    rules: Vec<Rule>,
    default_action: String,
    color_legend: Option<Record>,
    created_by: Id,
    created_at: String,
    updated_at: String,
    share_token: Option<String>,
}

fn record(text: &str) -> Result<Record, Stop> {
    let legend: Record = serde_json::from_str(text).map_err(|_| Stop::Forward("a legend of another shape"))?;
    if legend.values().all(alike) { Ok(legend) } else { Err(Stop::Forward("a number Python may write otherwise")) }
}

fn view(row: Row) -> Result<View, Stop> {
    let rules: Vec<Value> = serde_json::from_str(&row.rules).map_err(|_| Stop::Forward("a view without rules"))?;
    if rules.len() > 64 {
        return Err(Stop::Forward("Python refuses that many rules"));
    }
    let legend = row.color_legend.filter(|text| text != "null");
    Ok(View {
        id: row.id,
        scope_type: row.scope_type,
        scope_id: row.scope_id,
        name: row.name,
        description: row.description,
        folder: row.folder,
        rules: rules.into_iter().map(Rule::read).collect::<Result<_, _>>()?,
        default_action: row.default_action,
        color_legend: legend.map(|text| record(&text)).transpose()?,
        created_by: row.created_by,
        created_at: row.created_at,
        updated_at: row.updated_at,
        share_token: row.share_token,
    })
}

async fn listed(ctx: Ctx, user: Principal) -> Outcome {
    let rows: Vec<Row> = sqlx::query_as(views!(
        "AND ($3::text IS NULL OR t.scope_type = $3) AND ($4::text IS NULL OR t.scope_id = $4) \
         ORDER BY t.created_at DESC"
    ))
    .bind(&user.id)
    .bind(false)
    .bind(ask::text(&ctx, "scope_type", 0, 200)?)
    .bind(ask::id(&ctx, "scope_id")?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    Reply::json(&rows.into_iter().map(view).collect::<Result<Vec<_>, _>>()?)
}

async fn one(ctx: Ctx, user: Principal) -> Outcome {
    let row: Row = sqlx::query_as(views!("AND t.id = $3"))
        .bind(&user.id)
        .bind(true)
        .bind(ctx.id("view_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?
        .ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "SmartView not found"))?;
    Reply::json(&view(row)?)
}

#[derive(Serialize)]
struct Preset {
    preset_id: &'static str,
    category: &'static str,
    name: &'static str,
    description: &'static str,
    rule_count: u8,
}

const PRESETS: [Preset; 6] = [
    Preset {
        preset_id: "walls_by_fire_rating",
        category: "structure",
        name: "Walls by fire rating",
        description: "Colours every IfcWall by its FireRating property value. \
                      Walls without a FireRating remain visible but uncoloured.",
        rule_count: 1,
    },
    Preset {
        preset_id: "mep_by_discipline",
        category: "mep",
        name: "MEP by discipline",
        description: "Colours flow segments / terminals / controllers by discipline: \
                      HVAC=blue, Electrical=yellow, Plumbing=green.",
        rule_count: 3,
    },
    Preset {
        preset_id: "structural_concrete_c30",
        category: "structure",
        name: "Structural concrete C30/37+",
        description: "Highlights structural members (beam / column / slab) whose \
                      Material property contains C30 or higher (C30/37, C35/45, C40/50).",
        rule_count: 3,
    },
    Preset {
        preset_id: "doors_fire_rated",
        category: "doors",
        name: "Fire-rated doors",
        description: "Highlights fire-rated doors in green; doors without a FireRating property fade to a ghost \
                      overlay.",
        rule_count: 2,
    },
    Preset {
        preset_id: "exterior_walls",
        category: "envelope",
        name: "Exterior walls only",
        description: "Shows walls whose IsExternal property is true; hides walls \
                      marked as interior. Non-wall geometry is unaffected.",
        rule_count: 2,
    },
    Preset {
        preset_id: "spaces_by_zone",
        category: "spaces",
        name: "Spaces by zone",
        description: "Colours every IfcSpace by its LongName (room name / zone).",
        rule_count: 1,
    },
];

async fn presets(_: Ctx, _: Principal) -> Outcome {
    Reply::json(&PRESETS)
}
