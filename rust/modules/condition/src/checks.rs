//! The `condition` rules over the ratings and actions of a project, `validators.py`.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Severity, Stop,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;

use crate::{MOST, Scale, all_scales};

#[derive(sqlx::FromRow)]
struct Rating {
    id: Id,
    asset_ref: Option<String>,
    element_name: String,
    scale_key: String,
    rating: i32,
    sized: bool,
}

#[derive(sqlx::FromRow)]
struct Work {
    id: Id,
    assessment_id: Option<Id>,
    asset_ref: Option<String>,
    element_name: String,
    status: String,
    first_year: i32,
    priced: bool,
}

#[derive(Debug, Serialize)]
struct Finding {
    rule_id: String,
    severity: Severity,
    message: String,
    element_ref: String,
    suggestion: Option<String>,
}

#[derive(Serialize)]
struct Report {
    status: &'static str,
    checked: usize,
    results: Vec<Finding>,
}

/// What a rule says of one record: nothing when it passes, else the values of its message.
type Said<'a> = (&'a Id, Option<Vec<(&'static str, String)>>);

struct Broken<'a> {
    rule: &'static str,
    severity: Severity,
    message: &'static str,
    /// Whether the message has a suggestion, under its key and `_fix`.
    advised: bool,
    said: Vec<Said<'a>>,
}

/// An asset is the same whatever the case its reference is written in.
fn asset(reference: Option<&str>, element: &str) -> String {
    py_strip(reference.filter(|text| !text.is_empty()).unwrap_or(element)).to_lowercase()
}

fn judge<'a>(scales: &[Scale], ratings: &'a [Rating], works: &'a [Work]) -> [Broken<'a>; 4] {
    let scales: HashMap<&str, &Scale> = scales.iter().map(|scale| (scale.key.as_str(), scale)).collect();
    let levels = |rating: &Rating| scales.get(rating.scale_key.as_str()).map_or(0, |scale| scale.levels.len());
    let poor = |rating: &&Rating| {
        let threshold = scales.get(rating.scale_key.as_str()).map_or(0, |scale| scale.action_threshold);
        threshold != 0 && rating.rating >= threshold
    };
    let live: Vec<&Work> =
        works.iter().filter(|work| matches!(work.status.as_str(), "proposed" | "approved" | "done")).collect();
    let rated: HashSet<&str> = live.iter().filter_map(|work| Some(work.assessment_id.as_ref()?.0.as_str())).collect();
    let assets: HashSet<String> =
        live.iter().map(|work| asset(work.asset_ref.as_deref(), &work.element_name)).collect();

    let mut seen = HashSet::new();
    let latest = ratings.iter().filter(|rating| seen.insert(asset(rating.asset_ref.as_deref(), &rating.element_name)));
    let named = |name: &str| ("name", name.to_owned());
    let off_scale = |rating: &'a Rating| {
        let on = usize::try_from(rating.rating).is_ok_and(|level| (1..=levels(rating)).contains(&level));
        let values = || {
            vec![
                named(&rating.element_name),
                ("rating", rating.rating.to_string()),
                ("scale", rating.scale_key.clone()),
            ]
        };
        (&rating.id, (!on).then(values))
    };
    let without_action = |rating: &'a Rating| {
        let planned = rated.contains(rating.id.0.as_str())
            || assets.contains(&asset(rating.asset_ref.as_deref(), &rating.element_name));
        (&rating.id, (!planned).then(|| vec![named(&rating.element_name), ("rating", rating.rating.to_string())]))
    };
    let unpriced = |work: &'a Work| {
        (&work.id, (!work.priced).then(|| vec![named(&work.element_name), ("year", work.first_year.to_string())]))
    };
    [
        Broken {
            rule: "rating_on_scale",
            severity: Severity::Error,
            message: "condition.rule_rating_off_scale",
            advised: false,
            said: ratings.iter().map(off_scale).collect(),
        },
        Broken {
            rule: "poor_rating_has_action",
            severity: Severity::Warning,
            message: "condition.rule_poor_without_action",
            advised: true,
            said: latest.filter(poor).map(without_action).collect(),
        },
        Broken {
            rule: "action_priced",
            severity: Severity::Warning,
            message: "condition.rule_action_unpriced",
            advised: true,
            said: works.iter().filter(|work| work.status == "approved").map(unpriced).collect(),
        },
        Broken {
            rule: "defect_record_complete",
            severity: Severity::Info,
            message: "condition.rule_defect_incomplete",
            advised: false,
            said: ratings
                .iter()
                .filter(poor)
                .map(|rating| (&rating.id, (!rating.sized).then(|| vec![named(&rating.element_name)])))
                .collect(),
        },
    ]
}

pub(crate) async fn validate(ctx: Ctx, _: Principal) -> Outcome {
    ctx.state.runs_as_shipped("condition")?;
    let project = ctx.project()?;
    let scales = all_scales(&ctx, project).await?;
    let ratings: Vec<Rating> = sqlx::query_as(
        "SELECT id, asset_ref, element_name, scale_key, rating, severity IS NOT NULL AND extent_pct IS NOT NULL AS sized \
         FROM oe_condition_assessment WHERE project_id = $1 ORDER BY assessed_at DESC, created_at DESC LIMIT $2",
    )
    .bind(project)
    .bind(MOST)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let works: Vec<Work> = sqlx::query_as(
        "SELECT id, assessment_id, asset_ref, element_name, status, first_year, unit_cost IS NOT NULL AS priced \
         FROM oe_condition_action WHERE project_id = $1 ORDER BY first_year, priority LIMIT $2",
    )
    .bind(project)
    .bind(MOST)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let texts = ctx.texts("locales")?;
    let (mut checked, mut results) = (0, Vec::new());
    for broken in judge(&scales, &ratings, &works) {
        checked += broken.said.len();
        for (id, values) in broken.said {
            let Some(values) = values else { continue };
            let values: Vec<(&str, &str)> = values.iter().map(|(name, value)| (*name, value.as_str())).collect();
            let fix = broken.advised.then(|| texts.say(&format!("{}_fix", broken.message), &[])).transpose()?;
            results.push(Finding {
                rule_id: format!("condition.{}", broken.rule),
                severity: broken.severity,
                message: texts.say(broken.message, &values)?,
                element_ref: id.0.clone(),
                suggestion: fix,
            });
        }
    }
    let has = |severity| results.iter().any(|one| one.severity == severity);
    let status = if has(Severity::Error) {
        "errors"
    } else if has(Severity::Warning) {
        "warnings"
    } else {
        "passed"
    };
    Reply::json(&Report { status, checked, results })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rating(id: &str, level: i32) -> Rating {
        Rating {
            id: Id(id.into()),
            asset_ref: Some("P-1".into()),
            element_name: "Pumpe".into(),
            scale_key: "own".into(),
            rating: level,
            sized: false,
        }
    }

    #[test]
    fn only_the_newest_rating_of_an_asset_asks_for_an_action() {
        let scale = Scale {
            key: "own".into(),
            name: String::new(),
            description: None,
            action_threshold: 2,
            levels: vec![Default::default(); 2],
            source: "custom".into(),
            pack_slug: None,
            id: None,
        };
        let ratings = [rating("new", 2), rating("old", 3)];
        let broken = judge(&[scale], &ratings, &[]);
        let failed = |at: usize| -> Vec<&str> {
            broken[at].said.iter().filter(|(_, values)| values.is_some()).map(|(id, _)| id.0.as_str()).collect()
        };
        assert_eq!(failed(0), ["old"]);
        assert_eq!(failed(1), ["new"]);
        assert_eq!(failed(3), ["new", "old"]);
    }
}
