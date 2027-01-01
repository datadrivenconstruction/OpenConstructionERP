//! What a payroll puts on the budget: its own cost, and off it the site estimate for the days it pays.
//! `CostSpineService.post_actual_to_budget_line` and `LabourActualsService.supersede_with_payroll`.

use std::collections::HashSet;

use oe_core::{
    Event, Stop, Update,
    finance::{
        json_of,
        settle::{Posting, post},
    },
    new_id,
    num::Num,
    text::py_strip,
};
use serde_json::{Map, Value, json};
use sqlx::PgConnection;

/// What marks the budget line that the hours of the site are costed on.
const SITE_LINE: &str = "labour_actuals_auto";

/// One day a payroll pays: the worker, if it is known, and the hours.
pub struct Day {
    pub worker: Option<String>,
    pub date: String,
    pub hours: String,
}

/// The cost of a batch or a period.
pub struct Cost<'a> {
    pub project: &'a str,
    pub amount: Num,
    pub currency: &'a str,
    pub kind: &'a str,
    pub source: &'a str,
    pub key: String,
    /// What the claims on the days name as their source.
    pub payer: &'a str,
}

/// Post the cost and take the estimate of the same days off. Returns the budget line.
pub async fn settle(
    db: &mut PgConnection,
    cost: Cost<'_>,
    days: &[Day],
    events: &mut Vec<Event>,
) -> Result<String, Stop> {
    let base: Option<Option<String>> = sqlx::query_scalar("SELECT currency FROM oe_projects_project WHERE id = $1")
        .bind(cost.project)
        .fetch_optional(&mut *db)
        .await?;
    let base = base.flatten().unwrap_or_default();
    let posting = Posting {
        project: cost.project,
        cost_line: None,
        category: "labor",
        amount: cost.amount,
        currency: cost.currency,
        kind: cost.kind,
        source: cost.source.to_owned(),
        key: cost.key,
    };
    let posted = post(&mut *db, &base, posting).await?;
    let (line, event) = posted.ok_or(Stop::Forward("a project without a currency, which Python says"))?;
    events.extend(event);
    supersede(db, cost.project, &base, cost.payer, days).await?;
    Ok(line)
}

/// `_to_decimal`: a stored figure, nothing for what is none or below zero.
fn figure(value: Option<&Value>) -> Result<Num, Stop> {
    let read = match value {
        Some(Value::String(text)) => Num::read(text)?,
        Some(Value::Number(number)) => Num::read(&number.to_string())?,
        _ => None,
    };
    Ok(read.filter(|number| !number.is_negative()).unwrap_or(Num::ZERO))
}

fn object(metadata: &Map<String, Value>, key: &str) -> Map<String, Value> {
    metadata.get(key).and_then(Value::as_object).cloned().unwrap_or_default()
}

/// What the site documents put on the budget line, and how much of it payroll takes back.
#[derive(Default)]
struct Estimate {
    /// By document.
    amounts: Map<String, Value>,
    /// By document: its day, the share of each worker and that of the unnamed hours.
    rows: Map<String, Value>,
    credit: Num,
}

impl Estimate {
    fn of(metadata: &Map<String, Value>) -> Self {
        let mut rows = object(metadata, "applied_rows");
        rows.retain(|_, row| row.is_object());
        Self { amounts: object(metadata, "applied_amounts"), rows, credit: Num::ZERO }
    }

    fn take(&mut self, document: &str, share: Num) -> Result<(), Stop> {
        let left = figure(self.amounts.get(document))?.minus(share)?;
        let left = if left.is_negative() { Num::ZERO } else { left };
        self.amounts.insert(document.to_owned(), left.to_string().into());
        Ok(())
    }

    /// Take back what the document that claimed the day put on the line for this worker. `false` when
    /// it kept no split by workers.
    fn named(&mut self, claimed_by: &str, worker: &str, date: &str) -> Result<bool, Stop> {
        let prefix = format!("{claimed_by}:");
        let mut shares = Vec::new();
        for (document, row) in self.rows.iter_mut().filter(|(document, _)| document.starts_with(&prefix)) {
            if row["date"] != date {
                continue;
            }
            let share = figure(row["workers"].get(worker))?;
            if share.is_positive() {
                row["workers"][worker] = "0".into();
                shares.push((document.clone(), share));
            }
        }
        for (document, share) in &shares {
            self.credit = self.credit.plus(*share)?;
            self.take(document, *share)?;
        }
        Ok(!shares.is_empty())
    }

    /// The same for a document without a split, whose share is worked out again.
    fn whole(&mut self, claimed_by: &str, share: Num) -> Result<(), Stop> {
        self.credit = self.credit.plus(share)?;
        let prefix = format!("{claimed_by}:");
        let documents: Vec<String> = self.amounts.keys().filter(|key| key.starts_with(&prefix)).cloned().collect();
        documents.iter().try_for_each(|document| self.take(document, share))
    }

    /// Take back what was costed on these days for people nobody named.
    fn unnamed(&mut self, dates: &HashSet<&str>) -> Result<(), Stop> {
        let mut shares = Vec::new();
        for (document, row) in &mut self.rows {
            if !row["date"].as_str().is_some_and(|date| dates.contains(date)) {
                continue;
            }
            let share = figure(row.get("unnamed"))?;
            if share.is_positive() {
                row["unnamed"] = "0".into();
                shares.push((document.clone(), share));
            }
        }
        for (document, share) in shares {
            self.credit = self.credit.plus(share)?;
            self.take(&document, share)?;
        }
        Ok(())
    }
}

/// The hours of a day at the present rate of the worker, in the currency of the project.
async fn recosted(db: &mut PgConnection, base: &str, worker: &str, hours: &str) -> Result<Num, Stop> {
    let found: Option<(String, String)> =
        sqlx::query_as("SELECT default_cost_rate::text, currency FROM oe_resources_resource WHERE id = $1")
            .bind(worker)
            .fetch_optional(db)
            .await?;
    let Some((rate, currency)) = found else { return Ok(Num::ZERO) };
    let (rate, hours) = (figure(Some(&rate.into()))?, figure(Some(&hours.into()))?);
    if !rate.is_positive() || !hours.is_positive() {
        return Ok(Num::ZERO);
    }
    let currency = py_strip(&currency).to_uppercase();
    if !currency.is_empty() && !py_strip(base).is_empty() && currency != py_strip(base).to_uppercase() {
        return Err(Stop::Forward("a rate in a currency that has to be converted"));
    }
    hours.times(rate)
}

async fn supersede(db: &mut PgConnection, project: &str, base: &str, payer: &str, days: &[Day]) -> Result<(), Stop> {
    // Locked like a posting, so that neither loses what the other took off.
    let line: Option<(String, Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT id, actual_amount, metadata::text FROM oe_costmodel_budget_line \
         WHERE project_id = $1 AND category = 'labor' AND metadata->>'kind' = $2 \
         ORDER BY created_at LIMIT 1 FOR UPDATE",
    )
    .bind(project)
    .bind(SITE_LINE)
    .fetch_optional(&mut *db)
    .await?;
    let mut metadata = match &line {
        Some((_, _, stored)) => match json_of(stored.as_deref())? {
            Value::Object(fields) => fields,
            _ => Map::new(),
        },
        None => Map::new(),
    };
    let mut applied = metadata.get("applied_events").and_then(Value::as_array).cloned().unwrap_or_default();
    let event = format!("payroll:{payer}");
    if applied.iter().any(|held| held == event.as_str()) {
        return Ok(());
    }
    let mut estimate = Estimate::of(&metadata);
    let mut unnamed = HashSet::new();
    for day in days {
        let date = py_strip(&day.date);
        if date.is_empty() {
            continue;
        }
        let Some(worker) = day.worker.as_deref() else {
            unnamed.insert(date);
            continue;
        };
        let hours = figure(Some(&day.hours.as_str().into()))?;
        let claim: Option<(String, String, String, String)> = sqlx::query_as(
            "SELECT id, source_module, source_ref, hours::text FROM oe_costmodel_labour_worker_day \
             WHERE project_id = $1 AND work_date = $2 AND resource_id = $3 FOR UPDATE",
        )
        .bind(project)
        .bind(date)
        .bind(worker)
        .fetch_optional(&mut *db)
        .await?;
        let Some((id, module, claimed_by, claimed)) = claim else {
            sqlx::query(
                "INSERT INTO oe_costmodel_labour_worker_day (id, project_id, work_date, resource_id, source_module, \
                 source_ref, hours) VALUES ($1, $2, $3, $4, 'payroll', $5, $6::text::numeric)",
            )
            .bind(new_id())
            .bind(project)
            .bind(date)
            .bind(worker)
            .bind(payer)
            .bind(hours.to_string())
            .execute(&mut *db)
            .await?;
            continue;
        };
        if module == "payroll" {
            continue;
        }
        if !estimate.named(&claimed_by, worker, date)? {
            estimate.whole(&claimed_by, recosted(&mut *db, base, worker, &claimed).await?)?;
        }
        let mut update = Update::new("oe_costmodel_labour_worker_day");
        update.put("source_module", "payroll", "");
        update.put("source_ref", payer.to_owned(), "");
        if hours.is_positive() {
            update.put("hours", hours.to_string(), "::text::numeric");
        }
        update.run(&id, &mut *db).await?;
    }
    estimate.unnamed(&unnamed)?;

    let Some((id, actual, _)) = line else { return Ok(()) };
    let prior = figure(Some(&actual.unwrap_or_default().into()))?;
    let credit = if estimate.credit.compare(prior)?.is_gt() { prior } else { estimate.credit };
    applied.push(event.into());
    metadata.insert("applied_events".to_owned(), applied.into());
    metadata.insert("applied_amounts".to_owned(), estimate.amounts.into());
    metadata.insert("applied_rows".to_owned(), estimate.rows.into());
    let mut update = Update::new("oe_costmodel_budget_line");
    update.put("actual_amount", prior.minus(credit)?.round_even(2)?.to_string(), "");
    update.put("metadata", json!(metadata).to_string(), "::text::json");
    update.run(&id, db).await?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn estimate() -> Estimate {
        let stored = json!({
            "applied_amounts": {"r1:approved": "240.00", "r2:approved": "50"},
            "applied_rows": {
                "r1:approved": {"date": "2026-03-02", "workers": {"ada": "160.00"}, "unnamed": "80.00"},
                "r2:approved": {"date": "2026-03-03", "workers": {}, "unnamed": "50"},
                "odd": 1,
            },
        });
        Estimate::of(stored.as_object().unwrap())
    }

    #[test]
    fn a_named_day_is_taken_back_once() {
        let mut estimate = estimate();
        assert!(estimate.named("r1", "ada", "2026-03-02").unwrap());
        assert!(!estimate.named("r1", "ada", "2026-03-02").unwrap());
        assert!(!estimate.named("r1", "ada", "2026-03-03").unwrap());
        assert_eq!(estimate.credit.to_string(), "160.00");
        assert_eq!(estimate.amounts["r1:approved"], "80.00");
        assert_eq!(estimate.rows["r1:approved"]["workers"], json!({"ada": "0"}));
        assert!(!estimate.rows.contains_key("odd"));
    }

    #[test]
    fn a_document_without_a_split_loses_no_more_than_it_holds() {
        let mut estimate = estimate();
        estimate.whole("r2", Num::new(60, 0)).unwrap();
        assert_eq!(estimate.amounts["r2:approved"], "0");
        assert_eq!(estimate.credit.to_string(), "60");
    }

    #[test]
    fn unnamed_hours_go_by_their_day() {
        let mut estimate = estimate();
        estimate.unnamed(&HashSet::from(["2026-03-02"])).unwrap();
        assert_eq!(estimate.credit.to_string(), "80.00");
        assert_eq!(estimate.rows["r1:approved"]["unnamed"], "0");
        assert_eq!(estimate.rows["r2:approved"]["unnamed"], "50");
    }
}
