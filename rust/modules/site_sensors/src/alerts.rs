//! The alerts of a project and the numbers of the dashboard. Python first reports every sensor that
//! fell silent, and so it answers while one of them waits for that.

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, Stop,
    page::PageQuery,
    projects,
    stored::{Fraction, failed},
};
use serde::Serialize;
use serde_json::{Map, Value};

use crate::{
    maturity::{Maturity, estimate},
    page,
    write::{Alert, alert_sql},
};

pub(crate) fn routes(module: Module) -> Module {
    let read = Some("site_sensors.read");
    let of_project = Access::Project { permission: read, rule: Rule::Shared };
    let of_any = Access::NoProject { permission: read, reason: "the handler checks the project or takes the own ones" };
    module.get("list_alerts", "/api/v1/site-sensors/alerts/", of_project, State::On, list).get(
        "summary",
        "/api/v1/site-sensors/summary/",
        of_any,
        State::On,
        summary,
    )
}

/// Leave the answer to Python while a silent sensor of the project, or of any, has no open alert.
async fn swept(ctx: &Ctx, project: Option<&str>) -> Result<(), Stop> {
    let silent: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_site_sensors_device d WHERE ($1::text IS NULL OR d.project_id = $1) \
         AND d.active AND now() - d.last_seen_at > make_interval(mins => d.offline_after_minutes) \
         AND NOT EXISTS (SELECT 1 FROM oe_site_sensors_alert a WHERE a.device_id = d.id AND a.kind = 'offline' \
         AND a.status = 'open'))",
    )
    .bind(project)
    .fetch_one(&ctx.pool)
    .await?;
    if silent { Err(Stop::Forward("a silent sensor is to be reported")) } else { Ok(()) }
}

async fn list(ctx: Ctx, _: Principal) -> Outcome {
    let cut = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 100)?;
    let project = ctx.project()?;
    swept(&ctx, Some(project)).await?;
    let rows: Vec<Alert> = sqlx::query_as(alert_sql!(
        "WHERE a.project_id = $1 AND ($2 = '' OR a.status = $2) ORDER BY a.raised_at DESC LIMIT 200"
    ))
    .bind(project)
    .bind(ctx.query("status").unwrap_or_default())
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    page(rows, cut)
}

#[derive(Serialize)]
struct Pour {
    code: String,
    pour_ref: String,
    #[serde(flatten)]
    maturity: Maturity,
}

#[derive(Serialize)]
struct Latest {
    id: String,
    kind: String,
    device_id: String,
    raised_at: String,
    value: Option<Fraction>,
    limit: Option<Fraction>,
}

#[derive(Serialize, Default)]
struct Summary {
    devices: usize,
    online: usize,
    open_alerts: usize,
    open_by_kind: Map<String, Value>,
    pours: Vec<Pour>,
    latest_alerts: Vec<Latest>,
}

/// An alert with its kind, its device, its time, the value and the limit.
type Raised = (String, String, String, String, Option<f64>, Option<f64>);

/// Add the numbers of one project, or of all of them.
async fn add(ctx: &Ctx, project: Option<&str>, to: &mut Summary) -> Result<(), Stop> {
    let devices: Vec<(String, String, String, String, bool)> = sqlx::query_as(
        "SELECT d.id::text, d.kind, d.code, d.pour_ref, d.active AND d.last_seen_at IS NOT NULL \
         FROM oe_site_sensors_device d WHERE ($1::text IS NULL OR d.project_id = $1) ORDER BY d.code",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let alerts: Vec<Raised> = sqlx::query_as(concat!(
        "SELECT a.id::text, a.kind, a.device_id::text, ",
        iso!("a.raised_at"),
        ", a.value, a.limit_value FROM oe_site_sensors_alert a WHERE ($1::text IS NULL OR a.project_id = $1) \
         AND a.status = 'open' ORDER BY a.raised_at DESC LIMIT 500"
    ))
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let silent = |device: &str| alerts.iter().any(|alert| alert.1 == "offline" && alert.2 == device);
    to.devices += devices.len();
    to.online += devices.iter().filter(|(id, _, _, _, seen)| *seen && !silent(id)).count();
    to.open_alerts += alerts.len();
    for (_, kind, ..) in &alerts {
        let held = to.open_by_kind.get(kind).and_then(Value::as_u64).unwrap_or_default();
        to.open_by_kind.insert(kind.clone(), (held + 1).into());
    }
    for (id, kind, code, pour_ref, _) in devices {
        if kind == "concrete_maturity" {
            let mut maturity = estimate(ctx, &id).await?;
            maturity.series = None;
            to.pours.push(Pour { code, pour_ref, maturity });
        }
    }
    to.latest_alerts.extend(alerts.into_iter().take(5).map(|(id, kind, device_id, raised_at, value, limit)| Latest {
        id,
        kind,
        device_id,
        raised_at,
        value: value.map(Fraction),
        limit: limit.map(Fraction),
    }));
    Ok(())
}

/// The projects a person owns or belongs to, `accessible_project_ids`.
const OWN: &str = "SELECT p.id::text FROM oe_projects_project p WHERE p.owner_id = $1 \
     OR p.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
     WHERE m.user_id = $1) \
     OR COALESCE(p.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
     IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $1) ORDER BY p.id::text";

async fn summary(ctx: Ctx, user: Principal) -> Outcome {
    let mut out = Summary::default();
    if ctx.query("project_id").is_some() {
        let project = ctx.project()?;
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
        swept(&ctx, Some(project)).await?;
        add(&ctx, Some(project), &mut out).await?;
        return Reply::json(&out);
    }
    if user.is_admin() {
        swept(&ctx, None).await?;
        add(&ctx, None, &mut out).await?;
        return Reply::json(&out);
    }
    let own: Vec<String> = sqlx::query_scalar(OWN).bind(&user.id).fetch_all(&ctx.pool).await?;
    for project in &own {
        swept(&ctx, Some(project)).await?;
    }
    for project in &own {
        add(&ctx, Some(project), &mut out).await?;
    }
    out.latest_alerts.sort_by(|a, b| b.raised_at.cmp(&a.raised_at));
    out.latest_alerts.truncate(5);
    Reply::json(&out)
}
