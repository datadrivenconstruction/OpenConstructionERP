//! The permit types of the catalogue a project has pinned, `catalogue_for`: its own over those of
//! the catalogues it extends. Only catalogues that ship with the code are read here.

use std::sync::Arc;

use oe_core::{
    Ctx, Stop,
    catalogues::{self, Pin},
    workdays::Workdays,
};
use serde::{Deserialize, Serialize};
use time::{Date, Duration, Month};

use crate::KIND;

const UNSURE: Stop = Stop::Forward("a pinned catalogue that Python words or reads");

#[derive(Deserialize)]
pub(crate) struct Period {
    pub period: u16,
    pub unit: String,
}

impl Period {
    /// `add_period` without a calendar: a period in working days needs one.
    pub(crate) fn after(&self, start: Date) -> Result<Date, Stop> {
        let count = i32::from(self.period);
        let months = match self.unit.as_str() {
            "calendar_days" => return Ok(start + Duration::days(count.into())),
            "weeks" => return Ok(start + Duration::weeks(count.into())),
            "months" => count,
            "years" => count * 12,
            _ => return Err(Stop::Forward("a period in working days")),
        };
        let months = i32::from(u8::from(start.month())) - 1 + months;
        let year = start.year() + months / 12;
        let month: Month = u8::try_from(months % 12 + 1).ok().and_then(|month| month.try_into().ok()).ok_or(UNSURE)?;
        // The last day of a month that has no such day.
        (28..=start.day().max(28))
            .rev()
            .find_map(|last| Date::from_calendar_date(year, month, start.day().min(last)).ok())
            .ok_or(UNSURE)
    }

    /// `add_period` in the calendar of the project.
    pub(crate) fn after_in(&self, start: Date, days: &Workdays) -> Result<Date, Stop> {
        if self.unit == "working_days" { days.after(start, self.period.into()) } else { self.after(start) }
    }
}

#[derive(Default, Deserialize)]
pub(crate) struct Extension {
    #[serde(default)]
    pub mode: String,
    pub max: Option<i64>,
    pub unit: Option<String>,
    #[serde(default)]
    pub reason_required: bool,
}

#[derive(Deserialize)]
struct Variant {
    code: String,
    #[serde(flatten)]
    period: Period,
}

fn receipt() -> String {
    "receipt".to_owned()
}

fn nothing() -> String {
    "none".to_owned()
}

#[derive(Deserialize)]
pub(crate) struct Clock {
    #[serde(flatten)]
    period: Option<Period>,
    #[serde(default = "receipt")]
    pub start_event: String,
    #[serde(default)]
    pub stop_on_rfi: bool,
    #[serde(default = "nothing")]
    pub deemed_outcome: String,
    #[serde(default)]
    pub deemed_requires_notice: bool,
    pub source_url: Option<String>,
    pub review_status: Option<String>,
    #[serde(default)]
    pub extension: Extension,
    #[serde(default)]
    variants: Vec<Variant>,
}

impl Default for Clock {
    fn default() -> Self {
        Self {
            period: None,
            start_event: receipt(),
            stop_on_rfi: false,
            deemed_outcome: nothing(),
            deemed_requires_notice: false,
            source_url: None,
            review_status: None,
            extension: Extension::default(),
            variants: Vec::new(),
        }
    }
}

impl Clock {
    /// The period of the variant, or of the type itself. `None` for a variant that is not there.
    pub(crate) fn period(&self, variant: &str) -> Option<Option<&Period>> {
        if variant.is_empty() {
            return Some(self.period.as_ref());
        }
        self.variants.iter().find(|held| held.code == variant).map(|held| Some(&held.period))
    }

    /// A requirement names one of the variants, or none.
    pub(crate) fn has(&self, variant: &str) -> bool {
        variant.is_empty() || self.variants.iter().any(|held| held.code == variant)
    }
}

#[derive(Deserialize)]
pub(crate) struct Validity {
    pub lapse_if_not_started: Option<Period>,
    pub lapse_if_paused: Option<Period>,
    pub extension_per_request: Option<Period>,
    pub review_status: Option<String>,
}

/// A type that has to be there first, and how far.
#[derive(Deserialize, Serialize)]
pub(crate) struct Needs {
    pub code: String,
    pub on: String,
}

#[derive(Deserialize)]
pub(crate) struct Type {
    pub code: String,
    pub category: String,
    #[serde(default)]
    pub name_key: String,
    #[serde(default)]
    pub scope: String,
    #[serde(default)]
    pub revocable: bool,
    #[serde(default)]
    pub security_possible: bool,
    #[serde(default)]
    pub enables: Vec<String>,
    pub default_applicant_role: String,
    pub requires: Vec<Needs>,
    pub triggered_by_route: Vec<String>,
    #[serde(default)]
    pub clock: Clock,
    pub validity: Option<Validity>,
}

#[derive(Deserialize)]
struct Catalogue {
    extends: Option<String>,
    permit_types: Vec<Type>,
}

/// The chain of catalogues, the pinned one first.
pub(crate) struct Types(Vec<Arc<Catalogue>>);

impl Types {
    pub(crate) fn get(&self, code: &str) -> Option<&Type> {
        self.0.iter().find_map(|catalogue| catalogue.permit_types.iter().find(|held| held.code == code))
    }

    /// Every type in the order of `merged`: one that replaces another stands in its place.
    pub(crate) fn all(&self) -> Vec<&Type> {
        let mut all: Vec<&Type> = Vec::new();
        for kind in self.0.iter().rev().flat_map(|catalogue| &catalogue.permit_types) {
            match all.iter().position(|held| held.code == kind.code) {
                Some(at) => all[at] = kind,
                None => all.push(kind),
            }
        }
        all
    }
}

/// `_types` of the roadmap. `None` for a project without one.
pub(crate) async fn types(ctx: &Ctx) -> Result<Option<Types>, Stop> {
    let pin = catalogues::pin(ctx, "oe_permits_roadmap").await?;
    pin.map(|pin| pinned(ctx, pin)).transpose()
}

pub(crate) fn pinned(ctx: &Ctx, pin: Pin) -> Result<Types, Stop> {
    if pin.catalogue_source != "shipped" {
        return Err(Stop::Forward("a catalogue that does not come with the code"));
    }
    let (mut next, mut version) = (Some(pin.catalogue_id), Some(pin.catalogue_version.into()));
    let mut chain: Vec<Arc<Catalogue>> = Vec::new();
    while let Some(id) = next.filter(|id| !id.is_empty()) {
        if chain.len() > 8 || catalogues::body(ctx, KIND, &id, version.take())?.is_none() {
            return Err(UNSURE);
        }
        let catalogue: Arc<Catalogue> = ctx.registry(format!("tables/catalogues/{KIND}/{id}.json"))?;
        next = catalogue.extends.clone();
        chain.push(catalogue);
    }
    Ok(Types(chain))
}

#[cfg(test)]
mod tests {
    use oe_core::text::day;

    use super::*;

    #[test]
    fn periods_end_on_the_same_day_of_the_month() {
        let after = |period, unit: &str, start: &str| {
            let period = Period { period, unit: unit.to_owned() };
            period.after(day(start).expect("a day")).ok().map(|day| day.to_string())
        };
        let ends = |text: &str| Some(text.to_owned());
        assert_eq!(after(7, "months", "2026-03-15"), ends("2026-10-15"));
        assert_eq!(after(1, "months", "2026-01-31"), ends("2026-02-28"));
        assert_eq!(after(1, "years", "2024-02-29"), ends("2025-02-28"));
        assert_eq!(after(12, "months", "2026-12-01"), ends("2027-12-01"));
        assert_eq!(after(8, "weeks", "2026-01-01"), ends("2026-02-26"));
        assert_eq!(after(5, "working_days", "2026-01-01"), None);
    }
}
