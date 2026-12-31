//! The framework a project has pinned, and what the module says when there is none.

use std::sync::Arc;

use http::StatusCode;
use oe_core::{
    Ctx, Refusal, Stop,
    catalogues::{self, Named, Pin},
    stored::{Id, Record, failed},
};
use serde::Deserialize;
use serde_json::{Value, json};
use sqlx::FromRow;

pub(crate) const KIND: &str = "stakeholder_framework";
pub(crate) const NAMED: Named = Named { module: "stakeholders", prefix: "stakeholders.errors" };
/// The type of the decision on what somebody was promised.
pub(crate) const COMMITMENT: &str = "stakeholder_commitment";

#[derive(Deserialize)]
pub(crate) struct Category {
    pub code: String,
    pub kind: String,
    #[serde(default)]
    pub private_person: bool,
}

#[derive(Deserialize)]
pub(crate) struct Coded {
    pub code: String,
}

#[derive(Deserialize)]
pub(crate) struct Format {
    pub code: String,
    pub default_level: String,
    #[serde(default)]
    pub default_channels: Vec<String>,
}

#[derive(Deserialize)]
pub(crate) struct BodyType {
    pub code: String,
    pub default_decision_level: i32,
}

#[derive(Deserialize)]
pub(crate) struct Level {
    pub code: String,
    pub order: i64,
}

#[derive(Deserialize)]
pub(crate) struct Role {
    pub code: String,
    pub name_key: String,
    pub holder_kind: String,
    pub multi: bool,
    pub required: bool,
}

#[derive(Deserialize)]
pub(crate) struct Decision {
    pub code: String,
    pub commitment_type: Option<String>,
    pub approval_target_kind: Option<String>,
    pub required: bool,
    pub forbid_self_approval: bool,
}

#[derive(Deserialize)]
pub(crate) struct Dimension {
    pub code: String,
    #[serde(rename = "type")]
    pub form: String,
}

#[derive(Deserialize)]
pub(crate) struct Method {
    pub code: String,
    pub dimensions: Vec<Dimension>,
}

/// What the answers need of `StakeholderFramework`.
#[derive(Deserialize)]
pub(crate) struct Framework {
    pub id: String,
    pub feedback_due_days: i64,
    pub feedback_from_level: String,
    pub stakeholder_categories: Vec<Category>,
    pub analysis_methods: Vec<Method>,
    pub engagement_levels: Vec<Level>,
    pub participation_levels: Vec<Level>,
    pub roles: Vec<Role>,
    pub decision_types: Vec<Decision>,
    #[serde(default)]
    pub channels: Vec<Coded>,
    #[serde(default)]
    pub participation_formats: Vec<Format>,
    #[serde(default)]
    pub body_types: Vec<BodyType>,
}

fn order(levels: &[Level], code: Option<&str>) -> Option<i64> {
    // Of two equal codes the later one counts, as in a dict.
    levels.iter().rev().find(|level| Some(level.code.as_str()) == code).map(|level| level.order)
}

impl Framework {
    pub fn external(&self, category: &str) -> bool {
        self.stakeholder_categories.iter().find(|c| c.code == category).is_some_and(|c| c.kind == "external")
    }

    pub fn knows_category(&self, category: &str) -> bool {
        self.stakeholder_categories.iter().any(|c| c.code == category)
    }

    pub fn category(&self, code: &str) -> Option<&Category> {
        self.stakeholder_categories.iter().find(|c| c.code == code)
    }

    pub fn knows_level(&self, code: &str) -> bool {
        order(&self.participation_levels, Some(code)).is_some()
    }

    pub fn knows_engagement(&self, code: &str) -> bool {
        order(&self.engagement_levels, Some(code)).is_some()
    }

    pub fn format(&self, code: &str) -> Option<&Format> {
        self.participation_formats.iter().find(|f| f.code == code)
    }

    pub fn decision(&self, code: &str) -> Option<&Decision> {
        self.decision_types.iter().find(|d| d.code == code)
    }

    pub fn gap(&self, current: Option<&str>, desired: Option<&str>) -> Option<i64> {
        Some(order(&self.engagement_levels, desired)? - order(&self.engagement_levels, current)?)
    }

    /// Whether an event of this level has to be reported back to those who took part.
    pub fn wants_feedback(&self, level: &str) -> bool {
        let least = order(&self.participation_levels, Some(&self.feedback_from_level)).unwrap_or(1);
        order(&self.participation_levels, Some(level)).is_some_and(|order| order >= least)
    }
}

#[derive(FromRow)]
pub(crate) struct Settings {
    pub id: Id,
    pub project_id: Id,
    pub framework_source: String,
    pub framework_id: String,
    pub framework_version: i32,
    pub analysis_method: String,
    pub review_interval_days: i32,
    pub owner_area_code: String,
    pub commitment_route_id: Option<Id>,
}

const SETTINGS: &str = "SELECT id, project_id, framework_source, framework_id, framework_version, analysis_method, \
     review_interval_days, owner_area_code, commitment_route_id FROM oe_stakeholders_settings WHERE project_id = $1";

pub(crate) struct Context {
    pub settings: Settings,
    pub framework: Arc<Framework>,
    /// The framework as Python writes it.
    pub body: Arc<Record>,
}

impl Context {
    /// One of the lists of the framework, or of its method `code`.
    pub fn method(&self, code: &str) -> Option<&Value> {
        let methods = self.body.get("analysis_methods")?.as_array()?;
        methods.iter().find(|method| method.get("code").and_then(Value::as_str) == Some(code))
    }
}

/// `StakeholderService.context`.
pub(crate) async fn context(ctx: &Ctx) -> Result<Context, Stop> {
    let found: Option<Settings> =
        sqlx::query_as(SETTINGS).bind(ctx.project()?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let settings = found.ok_or_else(|| NAMED.not_found(ctx, "settings_missing"))?;
    let pin = Pin {
        catalogue_source: settings.framework_source.clone(),
        catalogue_id: settings.framework_id.clone(),
        catalogue_version: settings.framework_version,
    };
    let body = catalogues::pinned(ctx, KIND, &pin, NAMED)?;
    let framework = ctx.registry(format!("tables/catalogues/{KIND}/{}.json", settings.framework_id))?;
    Ok(Context { settings, framework, body })
}

/// `{"code": "stakeholder_not_found"}` and the like, which carries no text.
pub(crate) fn missing(code: &str) -> Stop {
    Refusal::new(StatusCode::NOT_FOUND, json!({"code": code})).into()
}
