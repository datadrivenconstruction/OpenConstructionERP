//! Recording a piece of evidence on a candidate and saving a project's settings. No event is
//! published. Refusals Python translates stay with Python.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    body::{day, decimal, flag, id, one_of, stripped},
    json, new_id, projects,
    stored::alike,
};
use serde::Serialize;
use serde_json::Value;

use crate::specs;

const MISSING: Stop = Stop::Forward("Python words this refusal");
const KEY: &str = "product_specs";
const STAGES: [&str; 5] = ["concept", "design", "tender", "construction", "handover"];

pub(crate) fn declare(module: Module) -> Module {
    module
        .write_body(
            "add_evidence",
            Method::POST,
            "/api/v1/product-specs/specs/{spec_id}/candidates/{candidate_id}/evidence",
            Access::NoProject {
                permission: Some("product_specs.write"),
                reason: "the handler checks the project of the spec",
            },
            State::On,
            add_evidence,
        )
        .write_body(
            "save_settings",
            Method::PUT,
            "/api/v1/product-specs/settings",
            Access::Project { permission: Some("product_specs.approve"), rule: Rule::Shared },
            State::On,
            save_settings,
        )
}

fn done(change: Change, reply: Reply) -> Written {
    let history = History::Silent("product specs keep their own history");
    change.done(reply, history, Events::Silent("and publish no event"))
}

pub struct Proof {
    kind: String,
    reference: String,
    issuer: Option<String>,
    valid_until: Option<String>,
    attachment: Option<String>,
}

impl Input for Proof {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let kind = fields.get("evidence_type", stripped(1, 40))?.required()?;
        // Python and Rust may lower other letters differently.
        if !kind.is_ascii() {
            return Err(Stop::Forward("a kind of evidence for Python to lower"));
        }
        Ok(Self {
            kind: kind.to_ascii_lowercase(),
            reference: fields.get("ref", stripped(0, 255))?.or(String::new())?,
            issuer: fields.get("issuer", stripped(0, 255))?.optional(),
            valid_until: fields.get("valid_until", day)?.optional().map(|day| day.to_string()),
            attachment: fields.get("attachment_id", id)?.optional(),
        })
    }
}

async fn add_evidence(ctx: Ctx, user: Principal, new: Proof, mut change: Change) -> Result<Written, Stop> {
    let spec = ctx.id("spec_id")?;
    let candidate = ctx.id("candidate_id")?;
    let project: Option<String> =
        sqlx::query_scalar("SELECT project_id FROM oe_product_specs_spec WHERE id = $1 FOR UPDATE")
            .bind(spec)
            .fetch_optional(change.db())
            .await?;
    projects::check(&ctx.pool, &project.ok_or(MISSING)?, &user, Rule::Shared).await?;
    let held: Option<(Option<String>,)> = sqlx::query_as(
        "SELECT catalog_item_id FROM oe_product_specs_candidate WHERE id = $1 AND spec_id = $2 FOR UPDATE",
    )
    .bind(candidate)
    .bind(spec)
    .fetch_optional(change.db())
    .await?;
    let (item,) = held.ok_or(MISSING)?;
    if let Some(attachment) = &new.attachment {
        let of: Option<String> =
            sqlx::query_scalar("SELECT catalog_item_id FROM oe_supplier_catalogs_item_attachment WHERE id = $1")
                .bind(attachment)
                .fetch_optional(change.db())
                .await?;
        if of.is_none() || of != item {
            return Err(MISSING);
        }
    }
    sqlx::query(
        "INSERT INTO oe_product_specs_evidence (id, created_at, updated_at, candidate_id, evidence_type, ref, \
         issuer, valid_until, attachment_id, added_by) SELECT $1, t, t, $2, $3, $4, $5, $6::text::date, $7, $8 \
         FROM clock_timestamp() t",
    )
    .bind(new_id())
    .bind(candidate)
    .bind(&new.kind)
    .bind(&new.reference)
    .bind(&new.issuer)
    .bind(&new.valid_until)
    .bind(&new.attachment)
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let answer = specs::written(change.db(), spec).await?.ok_or(Stop::Forward("a spec that has just gone"))?;
    let reply = Reply::json(&answer)?;
    Ok(done(change, reply))
}

/// `ProductSpecSettings`, written as Python dumps it.
#[derive(Serialize)]
pub struct NewSettings {
    price_unconfirmed_at_benchmark: bool,
    cutoff_stage: String,
    client_approval_threshold_pct: String,
    public_procurement: bool,
}

/// `Decimal5_2` with `ge=0, le=100`, on the number sent and on the rounded one.
fn percent(value: &Value) -> Option<String> {
    let within = |number: oe_core::num::Num| {
        !number.is_negative() && number.compare(oe_core::num::Num::HUNDRED).is_ok_and(std::cmp::Ordering::is_le)
    };
    oe_core::body::amount(value).filter(|number| within(*number))?;
    decimal(5, 2)(value).filter(|number| within(*number)).map(|number| number.to_string())
}

impl Input for NewSettings {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            price_unconfirmed_at_benchmark: fields.get("price_unconfirmed_at_benchmark", flag)?.or(true)?,
            cutoff_stage: fields.get("cutoff_stage", one_of(&STAGES))?.or("tender".to_owned())?,
            client_approval_threshold_pct: fields.get("client_approval_threshold_pct", percent)?.or("3".to_owned())?,
            public_procurement: fields.get("public_procurement", flag)?.or(false)?,
        })
    }
}

async fn save_settings(ctx: Ctx, _: Principal, new: NewSettings, mut change: Change) -> Result<Written, Stop> {
    let project = ctx.project()?;
    let stored: Option<Option<String>> =
        sqlx::query_scalar("SELECT metadata::text FROM oe_projects_project WHERE id = $1 FOR UPDATE")
            .bind(project)
            .fetch_optional(change.db())
            .await?;
    let stored = stored.ok_or(MISSING)?;
    let mut metadata = stored.as_deref().map(json::record).transpose()?.unwrap_or_default();
    let settings = serde_json::to_value(&new).map_err(|_| Stop::Forward("settings that cannot be written"))?;
    if metadata.get(KEY) != Some(&settings) {
        metadata.insert(KEY.to_owned(), settings);
        let metadata = Value::Object(metadata);
        if !alike(&metadata) {
            return Err(Stop::Forward("a number Python writes another way"));
        }
        let mut update = Update::new("oe_projects_project");
        update.put("metadata", json::dumps(&metadata), "::text::json");
        update.run(project, change.db()).await?;
    }
    let reply = Reply::json(&new)?;
    Ok(done(change, reply))
}
