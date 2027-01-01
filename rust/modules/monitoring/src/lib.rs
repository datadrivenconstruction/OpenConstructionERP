//! Settlement and movement monitoring: adding a project's own threshold profile, adding and removing
//! points. The changes are kept in the audit log, and Python publishes no event.

mod points;

use http::Method;
use oe_core::{
    Access, Audit, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Written,
    new_id, stored,
};
use serde::Serialize;
use serde_json::{Map, Value};

#[must_use]
pub fn module() -> Module {
    let write = Access::Project { permission: Some("survey.write"), rule: Rule::Shared };
    let by_id =
        Access::NoProject { permission: Some("survey.write"), reason: "the handler checks the project of the point" };
    Module::new("monitoring")
        .write_body(
            "create_profile",
            Method::POST,
            "/api/v1/monitoring/projects/{project_id}/profiles",
            write,
            State::On,
            create_profile,
        )
        .write_body(
            "create_point",
            Method::POST,
            "/api/v1/monitoring/projects/{project_id}/points",
            write,
            State::On,
            points::create,
        )
        .write("delete_point", Method::DELETE, "/api/v1/monitoring/points/{point_id}", by_id, State::On, points::delete)
}

/// The limits of a profile, in the order of the schema.
const LIMITS: [&str; 6] = ["alert_mm", "action_mm", "alarm_mm", "rate_alert", "rate_action", "rate_alarm"];

struct Profile {
    name: String,
    reference: String,
    limits: [Option<f64>; 6],
}

fn limit(value: &Value) -> Option<f64> {
    value.as_f64().filter(|number| *number > 0.0 && *number <= 100_000.0 && stored::plain(*number))
}

/// Each family rises, without two alike.
fn rising(family: &[Option<f64>]) -> bool {
    let given: Vec<f64> = family.iter().copied().flatten().collect();
    given.windows(2).all(|pair| pair[0] < pair[1])
}

impl Input for Profile {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let name = fields.get("name", oe_core::body::stripped(1, 255))?.required()?;
        let reference = fields.get("reference", oe_core::body::stripped(0, 255))?.or(String::new())?;
        let mut limits = [None; 6];
        for (slot, key) in limits.iter_mut().zip(LIMITS) {
            *slot = fields.get(key, limit)?.optional();
        }
        if limits.iter().all(Option::is_none) || !rising(&limits[..3]) || !rising(&limits[3..]) {
            return Err(Stop::Forward("thresholds Python refuses"));
        }
        Ok(Self { name, reference, limits })
    }
}

#[derive(Serialize)]
struct Thresholds {
    alert_mm: Option<f64>,
    action_mm: Option<f64>,
    alarm_mm: Option<f64>,
    rate_alert: Option<f64>,
    rate_action: Option<f64>,
    rate_alarm: Option<f64>,
}

#[derive(Serialize)]
struct Created {
    key: String,
    name: String,
    source: &'static str,
    country: &'static str,
    reference: String,
    edition: &'static str,
    clause: &'static str,
    status: &'static str,
    thresholds: Thresholds,
}

async fn create_profile(ctx: Ctx, user: Principal, new: Profile, mut change: Change) -> Result<Written, Stop> {
    let id = new_id();
    // `str(float)`, which the column rounds as it rounds Python's decimal.
    let text = new.limits.map(|limit| limit.map(|number| format!("{number:?}")));
    let [alert, action, alarm, rate_alert, rate_action, rate_alarm] = &text;
    sqlx::query(
        "INSERT INTO oe_monitoring_profile (id, created_at, updated_at, project_id, name, alert_mm, action_mm, \
         alarm_mm, rate_alert, rate_action, rate_alarm, reference, created_by) \
         SELECT $1, now, now, $2, $3, $4::text::numeric, $5::text::numeric, $6::text::numeric, $7::text::numeric, \
         $8::text::numeric, $9::text::numeric, $10, $11 FROM clock_timestamp() now",
    )
    .bind(&id)
    .bind(ctx.project()?)
    .bind(&new.name)
    .bind(alert)
    .bind(action)
    .bind(alarm)
    .bind(rate_alert)
    .bind(rate_action)
    .bind(rate_alarm)
    .bind(&new.reference)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let mut sent = Map::new();
    sent.insert("name".to_owned(), Value::from(new.name.as_str()));
    sent.insert("reference".to_owned(), Value::from(new.reference.as_str()));
    for (key, limit) in LIMITS.into_iter().zip(new.limits) {
        sent.insert(key.to_owned(), Value::from(limit));
    }
    let mut details = Map::new();
    details.insert("profile".to_owned(), Value::Object(sent));
    change
        .audit(&Audit {
            action: "create",
            entity_type: "monitoring",
            entity_id: Some(id.clone()),
            user_id: Some(user.id.clone()),
            ip_address: None,
            details,
        })
        .await?;
    let [alert_mm, action_mm, alarm_mm, rate_alert, rate_action, rate_alarm] = new.limits;
    let reply = Reply::json(&Created {
        key: format!("project:{id}"),
        name: new.name,
        source: "project",
        country: "",
        reference: new.reference,
        edition: "",
        clause: "",
        status: "",
        thresholds: Thresholds { alert_mm, action_mm, alarm_mm, rate_alert, rate_action, rate_alarm },
    })?
    .created();
    let history = History::Silent("the audit entry is its history");
    Ok(change.done(reply, history, Events::Silent("Python publishes none")))
}
