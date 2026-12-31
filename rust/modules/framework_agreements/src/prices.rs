//! The price list of an agreement and its rate periods, with the factor each applies today.
//! A factor that needs an index is worked out in Python.

use std::collections::HashMap;

use oe_core::{Ctx, Outcome, Principal, Stop, num::Num, num::Plain, stored::alike};
use serde_json::{Value, json};
use sqlx::FromRow;

use crate::{agreement, decimal, figure, page};

pub(crate) const TODAY: &str = "SELECT ((now() AT TIME ZONE 'utc')::date)::text";

#[derive(FromRow)]
pub(crate) struct Period {
    id: String,
    label: String,
    effective_from: String,
    effective_to: Option<String>,
    method: String,
    template_code: Option<String>,
    base_period: Option<String>,
    fixed_price_until: Option<String>,
    fixed_part: Option<String>,
    fixed_factor: Option<String>,
    series_refs: Option<String>,
    rate_overrides: Option<String>,
    status: String,
}

pub(crate) const PERIODS: &str = "SELECT id, label, effective_from::text AS effective_from, effective_to::text AS effective_to, \
     method, template_code, base_period, fixed_price_until::text AS fixed_price_until, fixed_part::text AS fixed_part, \
     fixed_factor::text AS fixed_factor, series_refs::text AS series_refs, rate_overrides::text AS rate_overrides, \
     status FROM oe_framework_rate_period WHERE agreement_id = $1 ORDER BY effective_from";

/// The factor of a period, or that it names no base month.
enum Factor {
    Is(Num),
    NoBase,
}

impl Period {
    /// The one in force on `day`, the latest to start.
    pub(crate) fn in_force<'a>(periods: &'a [Self], day: &str) -> Option<&'a Self> {
        let mut found: Option<&Self> = None;
        for period in periods.iter().filter(|period| period.covers(day)) {
            if found.is_none_or(|held| period.effective_from > held.effective_from) {
                found = Some(period);
            }
        }
        found
    }

    /// `RatePeriodOut` of the detail of an agreement, which states no factor.
    pub(crate) fn plain(&self) -> Result<Value, Stop> {
        let refs = stored(Some(self.series_refs.as_deref().ok_or(ODD)?), Value::Null)?;
        if !refs.as_array().is_some_and(|refs| refs.iter().all(Value::is_object)) || self.rate_overrides.is_none() {
            return Err(ODD);
        }
        Ok(json!({
            "id": self.id,
            "label": self.label,
            "effective_from": self.effective_from,
            "effective_to": self.effective_to,
            "method": self.method,
            "template_code": self.template_code,
            "base_period": self.base_period,
            "fixed_price_until": self.fixed_price_until,
            "fixed_part": self.fixed_part,
            "fixed_factor": self.fixed_factor,
            "series_refs": refs,
            "rate_overrides": self.overrides()?,
            "status": self.status,
            "factor_today": null,
            "factor_error": null,
        }))
    }

    fn factor(&self, day: &str) -> Result<Factor, Stop> {
        let fixed = self.fixed_price_until.as_deref().is_some_and(|until| day <= until);
        let stated = match self.method.as_str() {
            _ if fixed => None,
            "none" => None,
            "fixed_table" => self.fixed_factor.as_deref(),
            _ if self.base_period.as_deref().is_none_or(str::is_empty) => return Ok(Factor::NoBase),
            _ => return Err(Stop::Forward("a factor that needs an index")),
        };
        Ok(Factor::Is(stated.map(decimal).transpose()?.unwrap_or(Num::ONE).round(6)?))
    }

    fn covers(&self, day: &str) -> bool {
        self.status == "active"
            && self.effective_from.as_str() <= day
            && self.effective_to.as_deref().is_none_or(|end| day <= end)
    }

    /// The rates this period states for single items.
    fn overrides(&self) -> Result<Value, Stop> {
        let stored = stored(self.rate_overrides.as_deref(), json!({}))?;
        if stored.is_object() { Ok(stored) } else { Err(ODD) }
    }
}

const ODD: Stop = Stop::Forward("a stored price list value of another shape");

/// A stored JSON value that both sides write alike.
fn stored(text: Option<&str>, empty: Value) -> Result<Value, Stop> {
    let value: Value = text.map(serde_json::from_str).transpose().map_err(|_| ODD)?.unwrap_or_default();
    if value.is_null() {
        Ok(empty)
    } else if alike(&value) {
        Ok(value)
    } else {
        Err(ODD)
    }
}

/// Today's date and the periods of the agreement by their start.
async fn found(ctx: &Ctx, agreement: &str) -> Result<(String, Vec<Period>), Stop> {
    let today = sqlx::query_scalar(TODAY).fetch_one(&ctx.pool).await?;
    Ok((today, sqlx::query_as(PERIODS).bind(agreement).fetch_all(&ctx.pool).await?))
}

pub(crate) async fn periods(ctx: Ctx, user: Principal) -> Outcome {
    let row = agreement(&ctx, &user).await?;
    let (today, found) = found(&ctx, &row.id).await?;
    let items = found
        .iter()
        .map(|period| {
            // Null where the schema wants a list or an object is a fault Python reports.
            let refs = stored(Some(period.series_refs.as_deref().ok_or(ODD)?), Value::Null)?;
            if !refs.as_array().is_some_and(|refs| refs.iter().all(Value::is_object)) || period.rate_overrides.is_none()
            {
                return Err(ODD);
            }
            let last = period.effective_to.as_deref().unwrap_or(&today);
            let day = today.as_str().max(&period.effective_from).min(last);
            let (factor, error) = match period.factor(day)? {
                Factor::Is(factor) => (Some(Plain(factor).to_string()), None),
                Factor::NoBase => (None, Some("@")),
            };
            Ok(json!({
                "id": period.id,
                "label": period.label,
                "effective_from": period.effective_from,
                "effective_to": period.effective_to,
                "method": period.method,
                "template_code": period.template_code,
                "base_period": period.base_period,
                "fixed_price_until": period.fixed_price_until,
                "fixed_part": period.fixed_part,
                "fixed_factor": period.fixed_factor,
                "series_refs": refs,
                "rate_overrides": period.overrides()?,
                "status": period.status,
                "factor_today": factor,
                "factor_error": error,
            }))
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    page(items)
}

#[derive(FromRow)]
struct Item {
    id: String,
    code: String,
    description: String,
    unit: String,
    base_rate: String,
    classification: Option<String>,
    max_qty: Option<String>,
    estimated_qty: Option<String>,
    surcharge_flags: String,
    escalation_group: Option<String>,
    is_active: bool,
    source: String,
}

/// The rate of an item: what the period states for its code, else its own.
fn base(item: &Item, overrides: &Value) -> Result<Num, Stop> {
    match overrides.get(&item.code) {
        None => decimal(&item.base_rate),
        Some(Value::Null) => Ok(Num::ZERO),
        Some(Value::String(text)) if text.is_empty() => Ok(Num::ZERO),
        Some(Value::String(text)) => decimal(text),
        Some(Value::Number(whole)) if whole.is_i64() => decimal(&whole.to_string()),
        Some(_) => Err(ODD),
    }
}

pub(crate) async fn items(ctx: Ctx, user: Principal) -> Outcome {
    let row = agreement(&ctx, &user).await?;
    let (today, periods) = found(&ctx, &row.id).await?;
    let mut live: Option<&Period> = None;
    for period in periods.iter().filter(|period| period.covers(&today)) {
        if live.is_none_or(|best| period.effective_from > best.effective_from) {
            live = Some(period);
        }
    }
    let overrides = live.map(Period::overrides).transpose()?.unwrap_or_default();
    let factor = match live.map(|period| period.factor(&today)).transpose()? {
        Some(Factor::Is(factor)) => Some(factor),
        _ => None,
    };
    let ordered: Vec<(Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT split_part(l.source_key, '@', 1) AS key, \
         sum(CASE WHEN c.status IN ('active', 'suspended', 'completed') THEN l.quantity ELSE 0 END)::text \
         FROM oe_contracts_contract_line l JOIN oe_contracts_contract c ON c.id = l.contract_id \
         WHERE c.contract_type = 'call_off' AND c.parent_contract_id = $1 AND l.origin = 'framework_item' GROUP BY key",
    )
    .bind(&row.id)
    .fetch_all(&ctx.pool)
    .await?;
    let ordered: HashMap<String, Option<String>> =
        ordered.into_iter().filter_map(|(key, sum)| Some((key?, sum))).collect();
    let found: Vec<Item> = sqlx::query_as(
        "SELECT id, code, description, unit, base_rate::text AS base_rate, classification, max_qty::text AS max_qty, \
         estimated_qty::text AS estimated_qty, surcharge_flags::text AS surcharge_flags, escalation_group, is_active, \
         source FROM oe_framework_rate_item WHERE agreement_id = $1 ORDER BY sort_order, code",
    )
    .bind(&row.id)
    .fetch_all(&ctx.pool)
    .await?;
    let items = found
        .iter()
        .map(|item| {
            let flags: Vec<String> = serde_json::from_str(&item.surcharge_flags).map_err(|_| ODD)?;
            let base = base(item, &overrides)?;
            let effective = factor.map(|factor| base.times(factor)?.round(2)).transpose()?;
            let cited = ordered.get(&format!("{}{}", crate::PREFIX, item.id));
            Ok(json!({
                "id": item.id,
                "code": item.code,
                "description": item.description,
                "unit": item.unit,
                "base_rate": Plain(base).to_string(),
                "effective_rate": effective.map(|rate| Plain(rate).to_string()),
                "classification": item.classification,
                "max_qty": item.max_qty,
                "estimated_qty": item.estimated_qty,
                "ordered_qty": Plain(figure(cited.and_then(Option::as_deref))?).to_string(),
                "surcharge_flags": flags,
                "escalation_group": item.escalation_group,
                "is_active": item.is_active,
                "cited": cited.is_some(),
                "source": item.source,
            }))
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    page(items)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn period(method: &str) -> Period {
        Period {
            id: String::new(),
            label: String::new(),
            effective_from: "2026-01-01".into(),
            effective_to: Some("2026-06-30".into()),
            method: method.into(),
            template_code: None,
            base_period: None,
            fixed_price_until: Some("2026-03-31".into()),
            fixed_part: None,
            fixed_factor: Some("1.045000".into()),
            series_refs: None,
            rate_overrides: Some(r#"{"R1": "13.5", "R2": ""}"#.into()),
            status: "active".into(),
        }
    }

    fn text(factor: Result<Factor, Stop>) -> Option<String> {
        match factor {
            Ok(Factor::Is(factor)) => Some(factor.to_string()),
            _ => None,
        }
    }

    #[test]
    fn factors() {
        assert_eq!(text(period("none").factor("2026-05-01")).as_deref(), Some("1.000000"));
        assert_eq!(text(period("fixed_table").factor("2026-05-01")).as_deref(), Some("1.045000"));
        assert_eq!(text(period("formula").factor("2026-03-31")).as_deref(), Some("1.000000"));
        assert!(matches!(period("formula").factor("2026-04-01"), Ok(Factor::NoBase)));
        let mut indexed = period("index_ratio");
        indexed.base_period = Some("2025-12".into());
        assert!(indexed.factor("2026-04-01").is_err());
    }

    #[test]
    fn windows() {
        assert!(period("none").covers("2026-06-30") && !period("none").covers("2026-07-01"));
        assert!(stored(Some("null"), json!({})).unwrap().is_object());
    }
}
