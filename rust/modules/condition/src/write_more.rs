//! Removing a project's own scale and editing what a rating records beside its grade. Python keeps
//! no history of these and publishes no event. A grade and what it is derived from are checked
//! against a scale, which Python resolves.

use std::cmp::Ordering;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Field, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update,
    Written,
    body::{amount, day, stripped},
    num::Num,
    projects,
    stored::failed,
};
use serde_json::Value;

use crate::records::{AssessmentResponse, assessment_response};

const MISSING: Stop = Stop::Forward("Python words this refusal");
const TABLE: &str = "oe_condition_assessment";
const ASSETS: [&str; 3] = ["bim_element", "plant_item", "element"];
/// Text columns that may be cleared, with the longest text each takes.
const TEXTS: [(&str, usize); 8] = [
    ("asset_ref", 100),
    ("element_code", 60),
    ("area", 255),
    ("defect_description", 5000),
    ("recommended_action", 2000),
    ("unit", 20),
    ("notes", 5000),
    ("currency", 3),
];
const MEASURES: [(&str, u32, u32); 2] = [("quantity", 18, 4), ("unit_cost", 18, 2)];

pub(crate) fn routes(module: Module) -> Module {
    module
        .write(
            "delete_scale",
            Method::DELETE,
            "/api/v1/condition/scales/{key}",
            Access::NoProject {
                permission: Some("condition.delete"),
                reason: "the handler checks the project the query names",
            },
            State::On,
            delete_scale,
        )
        .write_body(
            "update_assessment",
            Method::PATCH,
            "/api/v1/condition/assessments/{assessment_id}",
            Access::NoProject { permission: Some("condition.update"), reason: "the project is that of the rating" },
            State::On,
            update_assessment,
        )
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("condition records keep no history");
    change.done(reply, history, Events::Silent("and publish no event"))
}

async fn delete_scale(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    let key = ctx.word("key")?;
    let row: Option<String> =
        sqlx::query_scalar("SELECT id FROM oe_condition_scale WHERE project_id = $1 AND key = $2 FOR UPDATE")
            .bind(project)
            .bind(key)
            .fetch_optional(change.db())
            .await?;
    let row = row.ok_or(MISSING)?;
    let used: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_condition_assessment WHERE project_id = $1 AND scale_key = $2)",
    )
    .bind(project)
    .bind(key)
    .fetch_one(change.db())
    .await?;
    if used {
        return Err(MISSING);
    }
    sqlx::query("DELETE FROM oe_condition_scale WHERE id = $1").bind(&row).execute(change.db()).await?;
    Ok(done(change, Reply::nothing()))
}

pub struct Sets {
    kind: Option<String>,
    element: Option<String>,
    texts: [Option<Option<String>>; 8],
    measures: [Option<Option<Num>>; 2],
    assessed_at: Option<Option<time::Date>>,
}

/// `Decimal` with `ge=0`, `max_digits` and `decimal_places`. What has more places is left to Python.
fn measure(digits: u32, places: u32) -> impl Fn(&Value) -> Option<Num> {
    move |value| {
        let limit = Num::new(10u128.pow(digits - places), 0);
        amount(value).filter(|number| {
            !number.is_negative() && number.places() <= places && number.compare(limit).is_ok_and(Ordering::is_lt)
        })
    }
}

impl Input for Sets {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        for graded in ["rating", "severity", "extent_pct", "intensity"] {
            if fields.get(graded, |_| Some(()))?.sent().is_some() {
                return Err(Stop::Forward("a grade is checked against its scale"));
            }
        }
        // Neither column takes a null, so a null sent is Python's to fail on.
        let kind = match fields.get("asset_kind", stripped(0, 20))? {
            Field::Absent => None,
            Field::Is(kind) if ASSETS.contains(&kind.as_str()) => Some(kind),
            _ => return Err(MISSING),
        };
        let element = match fields.get("element_name", stripped(1, 255))? {
            Field::Absent => None,
            Field::Is(name) => Some(name),
            Field::Null => return Err(MISSING),
        };
        let mut texts: [Option<Option<String>>; 8] = Default::default();
        for (slot, (name, most)) in texts.iter_mut().zip(TEXTS) {
            *slot = fields.get(name, stripped(0, most))?.sent();
        }
        if let Some(Some(currency)) = &texts[7]
            && !(currency.len() == 3 && currency.bytes().all(|b| b.is_ascii_uppercase()))
        {
            return Err(MISSING);
        }
        let mut measures: [Option<Option<Num>>; 2] = Default::default();
        for (slot, (name, digits, places)) in measures.iter_mut().zip(MEASURES) {
            *slot = fields.get(name, measure(digits, places))?.sent();
        }
        Ok(Self { kind, element, texts, measures, assessed_at: fields.get("assessed_at", day)?.sent() })
    }
}

#[derive(sqlx::FromRow)]
struct Held {
    asset_kind: String,
    element_name: String,
    asset_ref: Option<String>,
    element_code: Option<String>,
    area: Option<String>,
    defect_description: Option<String>,
    recommended_action: Option<String>,
    unit: Option<String>,
    notes: Option<String>,
    currency: Option<String>,
    quantity: Option<String>,
    unit_cost: Option<String>,
    assessed_at: Option<String>,
}

async fn update_assessment(ctx: Ctx, user: Principal, new: Sets, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("assessment_id")?;
    let held: Option<Held> = sqlx::query_as(
        "SELECT asset_kind, element_name, asset_ref, element_code, area, defect_description, recommended_action, \
         unit, notes, currency, quantity::text AS quantity, unit_cost::text AS unit_cost, \
         assessed_at::text AS assessed_at FROM oe_condition_assessment WHERE id = $1 FOR UPDATE",
    )
    .bind(id)
    .fetch_optional(change.db())
    .await?;
    let held = held.ok_or(MISSING)?;
    let project: String = sqlx::query_scalar("SELECT project_id FROM oe_condition_assessment WHERE id = $1")
        .bind(id)
        .fetch_one(change.db())
        .await?;
    projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;

    let mut update = Update::new(TABLE);
    for (column, value, stored) in
        [("asset_kind", new.kind, held.asset_kind), ("element_name", new.element, held.element_name)]
    {
        if let Some(value) = value.filter(|value| *value != stored) {
            update.put(column, value, "");
        }
    }
    let stored = [
        held.asset_ref,
        held.element_code,
        held.area,
        held.defect_description,
        held.recommended_action,
        held.unit,
        held.notes,
        held.currency,
    ];
    for (((column, _), value), stored) in TEXTS.into_iter().zip(new.texts).zip(stored) {
        if let Some(value) = value {
            update.set(column, &stored, value);
        }
    }
    for (((column, _, _), value), stored) in MEASURES.into_iter().zip(new.measures).zip([held.quantity, held.unit_cost])
    {
        let Some(value) = value else { continue };
        let same = match (value, &stored) {
            (Some(value), Some(stored)) => {
                let stored = Num::read(stored)?.ok_or(Stop::Forward("a stored value that is no number"))?;
                value.compare(stored)?.is_eq()
            }
            (None, None) => true,
            _ => false,
        };
        if !same {
            update.put(column, value.map(|number| number.to_string()), "::text::numeric");
        }
    }
    if let Some(day) = new.assessed_at {
        let text = day.map(|day| day.to_string());
        if text != held.assessed_at {
            update.put("assessed_at", text, "::text::date");
        }
    }
    update.run(id, change.db()).await?;
    let row: AssessmentResponse =
        sqlx::query_as(concat!("SELECT ", assessment_response!(), "FROM oe_condition_assessment t WHERE t.id = $1"))
            .bind(id)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}
