//! The header of a package: company, trade, cost line, dates and who holds a role.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Field, Outcome, Principal, Reply, Stop, Written,
    body::{self, Fields, Input},
    text::{id, py_strip},
};
use serde::Serialize;
use sqlx::{FromRow, PgConnection};

use crate::{
    bill_reads,
    packages::opened,
    write::{done, held, refused},
};

/// The columns of the header, dates as text.
#[derive(Clone, PartialEq, FromRow)]
struct Columns {
    project_id: String,
    legal_entity_id: Option<String>,
    trade: Option<String>,
    cost_line_id: Option<String>,
    issue_date: Option<String>,
    questions_until: Option<String>,
    bids_due: Option<String>,
    award_planned: Option<String>,
    buyer_id: Option<String>,
    estimator_id: Option<String>,
    site_manager_id: Option<String>,
    approver_id: Option<String>,
}

const COLUMNS: &str = "SELECT project_id, legal_entity_id, trade, cost_line_id, issue_date::text AS issue_date, \
    questions_until::text AS questions_until, bids_due::text AS bids_due, award_planned::text AS award_planned, \
    buyer_id, estimator_id, site_manager_id, approver_id FROM oe_tendering_package WHERE id = $1";

#[derive(Serialize, FromRow)]
struct Entity {
    id: String,
    code: String,
    name: String,
    #[sqlx(skip)]
    source: &'static str,
}

#[derive(Serialize, FromRow)]
struct CostLine {
    id: String,
    code: String,
    description: String,
    budget: String,
}

#[derive(Serialize)]
struct Header {
    package_id: String,
    legal_entity_id: Option<String>,
    trade: Option<String>,
    cost_line_id: Option<String>,
    issue_date: Option<String>,
    questions_until: Option<String>,
    bids_due: Option<String>,
    award_planned: Option<String>,
    buyer_id: Option<String>,
    estimator_id: Option<String>,
    site_manager_id: Option<String>,
    approver_id: Option<String>,
    issuing_entity: Option<Entity>,
    cost_line: Option<CostLine>,
    budget: String,
    currency: String,
    active_entity_count: i64,
    warnings: Vec<String>,
}

const ENTITY: &str = "SELECT id, code, coalesce(nullif(legal_name, ''), name) AS name \
    FROM oe_legal_entities_entity WHERE id = $1";

async fn entity(db: &mut PgConnection, wanted: Option<&str>, source: &'static str) -> Result<Option<Entity>, Stop> {
    let Some(wanted) = wanted else { return Ok(None) };
    let found: Option<Entity> = sqlx::query_as(ENTITY).bind(wanted).fetch_optional(db).await?;
    Ok(found.map(|found| Entity { source, ..found }))
}

async fn cost_line(db: &mut PgConnection, project: &str, wanted: Option<&str>) -> Result<Option<CostLine>, Stop> {
    let Some(wanted) = wanted else { return Ok(None) };
    Ok(sqlx::query_as(
        "SELECT id, code, coalesce(description, '') AS description, \
         coalesce(nullif(estimate_amount, ''), '0') AS budget FROM oe_costmodel_cost_line \
          WHERE id = $1 AND project_id = $2",
    )
    .bind(wanted)
    .bind(project)
    .fetch_optional(db)
    .await?)
}

/// Dates out of the order a tender runs through them.
fn warnings(dates: [(&str, Option<&str>); 4]) -> Vec<String> {
    let present: Vec<(&str, &str)> = dates.iter().filter_map(|(name, day)| day.map(|day| (*name, day))).collect();
    present
        .windows(2)
        .filter(|pair| pair[0].1 > pair[1].1)
        .map(|pair| format!("{}_after_{}", pair[0].0, pair[1].0))
        .collect()
}

async fn header(db: &mut PgConnection, package: &str, budget: String) -> Result<Header, Stop> {
    let row: Columns = sqlx::query_as(COLUMNS).bind(package).fetch_one(&mut *db).await?;
    let (company, currency): (Option<String>, Option<String>) =
        sqlx::query_as("SELECT legal_entity_id, currency FROM oe_projects_project WHERE id = $1")
            .bind(&row.project_id)
            .fetch_one(&mut *db)
            .await?;
    let mut issuing = entity(&mut *db, row.legal_entity_id.as_deref(), "package").await?;
    if issuing.is_none() {
        issuing = entity(&mut *db, company.as_deref(), "project").await?;
    }
    if let Some(found) = &mut issuing {
        found.id = id(std::mem::take(&mut found.id))?;
    }
    let cost_line = cost_line(&mut *db, &row.project_id, row.cost_line_id.as_deref()).await?;
    let active_entity_count =
        sqlx::query_scalar("SELECT count(*) FROM oe_legal_entities_entity WHERE is_active").fetch_one(&mut *db).await?;
    let warnings = warnings([
        ("issue_date", row.issue_date.as_deref()),
        ("questions_until", row.questions_until.as_deref()),
        ("bids_due", row.bids_due.as_deref()),
        ("award_planned", row.award_planned.as_deref()),
    ]);
    Ok(Header {
        package_id: package.to_owned(),
        legal_entity_id: row.legal_entity_id.map(id).transpose()?,
        trade: row.trade,
        cost_line_id: row.cost_line_id.map(id).transpose()?,
        issue_date: row.issue_date,
        questions_until: row.questions_until,
        bids_due: row.bids_due,
        award_planned: row.award_planned,
        buyer_id: row.buyer_id,
        estimator_id: row.estimator_id,
        site_manager_id: row.site_manager_id,
        approver_id: row.approver_id,
        issuing_entity: issuing,
        cost_line,
        budget,
        currency: currency.unwrap_or_default().to_uppercase(),
        active_entity_count,
        warnings,
    })
}

pub(crate) async fn read(ctx: Ctx, user: Principal) -> Outcome {
    opened(&ctx, &user).await?;
    let budget = bill_reads::budget(&ctx, &user).await?;
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&header(&mut db, ctx.id("package_id")?, budget).await?)
}

// ── Change ──

pub(crate) struct Changes {
    entity: Field<String>,
    trade: Field<String>,
    line: Field<String>,
    dates: [Field<String>; 4],
    people: [Field<String>; 4],
}

fn date(fields: &Fields, name: &str) -> Result<Field<String>, Stop> {
    fields.get(name, |value| body::day(value).map(|day| day.to_string()))
}

impl Input for Changes {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let person = |name: &str| fields.get(name, body::text(0, 36));
        // The length is counted as sent, then the ends are cut and a blank one is none.
        let trade = match fields.get("trade", body::text(0, 120))? {
            Field::Is(text) if py_strip(&text).is_empty() => Field::Null,
            Field::Is(text) => Field::Is(py_strip(&text).to_owned()),
            other => other,
        };
        Ok(Self {
            entity: fields.get("legal_entity_id", body::id)?,
            trade,
            line: fields.get("cost_line_id", body::id)?,
            dates: [
                date(fields, "issue_date")?,
                date(fields, "questions_until")?,
                date(fields, "bids_due")?,
                date(fields, "award_planned")?,
            ],
            people: [person("buyer_id")?, person("estimator_id")?, person("site_manager_id")?, person("approver_id")?],
        })
    }
}

/// Put a field that was sent, `null` included, and say whether it was.
fn put(into: &mut Option<String>, field: Field<String>) -> bool {
    match field.sent() {
        Some(value) => {
            *into = value;
            true
        }
        None => false,
    }
}

pub(crate) async fn change(ctx: Ctx, user: Principal, new: Changes, mut change: Change) -> Result<Written, Stop> {
    let package = held(&ctx, &user, &mut change, ctx.id("package_id")?).await?;
    let old: Columns = sqlx::query_as(COLUMNS).bind(&package.id).fetch_one(change.db()).await?;
    let mut row = old.clone();
    let mut sent = put(&mut row.legal_entity_id, new.entity);
    let entity_sent = sent;
    let line_sent = put(&mut row.cost_line_id, new.line);
    sent |= line_sent | put(&mut row.trade, new.trade);
    let [issue, questions, bids, award] = new.dates;
    for (into, field) in [
        (&mut row.issue_date, issue),
        (&mut row.questions_until, questions),
        (&mut row.bids_due, bids),
        (&mut row.award_planned, award),
    ] {
        sent |= put(into, field);
    }
    let [buyer, estimator, manager, approver] = new.people;
    for (into, field) in [
        (&mut row.buyer_id, buyer),
        (&mut row.estimator_id, estimator),
        (&mut row.site_manager_id, manager),
        (&mut row.approver_id, approver),
    ] {
        sent |= put(into, field);
    }
    if ["awarded", "closed"].contains(&package.status.as_str()) {
        let fixed: Vec<&str> = [
            ("legal_entity_id", row.legal_entity_id != old.legal_entity_id),
            ("cost_line_id", row.cost_line_id != old.cost_line_id),
        ]
        .into_iter()
        .filter_map(|(name, changed)| changed.then_some(name))
        .collect();
        if !fixed.is_empty() {
            let detail =
                format!("Package is {}; its company and cost line are fixed ({})", package.status, fixed.join(", "));
            return Err(oe_core::Refusal::new(StatusCode::CONFLICT, detail).into());
        }
    }
    if let Some(company) = row.legal_entity_id.as_deref().filter(|_| entity_sent) {
        let active: Option<bool> = sqlx::query_scalar("SELECT is_active FROM oe_legal_entities_entity WHERE id = $1")
            .bind(company)
            .fetch_optional(change.db())
            .await?;
        if active != Some(true) {
            return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "Company not found or inactive"));
        }
    }
    if line_sent && row.cost_line_id.is_some() {
        let found = cost_line(change.db(), &package.project_id, row.cost_line_id.as_deref()).await?;
        if found.is_none() {
            return Err(refused(StatusCode::UNPROCESSABLE_ENTITY, "Cost line is not on this project"));
        }
    }
    if row != old {
        sqlx::query(
            "UPDATE oe_tendering_package SET legal_entity_id = $2, trade = $3, cost_line_id = $4, \
             issue_date = $5::text::date, questions_until = $6::text::date, bids_due = $7::text::date, \
             award_planned = $8::text::date, buyer_id = $9, estimator_id = $10, site_manager_id = $11, \
             approver_id = $12, updated_at = clock_timestamp() WHERE id = $1",
        )
        .bind(&package.id)
        .bind(&row.legal_entity_id)
        .bind(&row.trade)
        .bind(&row.cost_line_id)
        .bind(&row.issue_date)
        .bind(&row.questions_until)
        .bind(&row.bids_due)
        .bind(&row.award_planned)
        .bind(&row.buyer_id)
        .bind(&row.estimator_id)
        .bind(&row.site_manager_id)
        .bind(&row.approver_id)
        .execute(change.db())
        .await?;
    }
    if sent {
        crate::mirror::refresh(change.db(), &package.id).await?;
    }
    // The bill and what narrows it are not touched here, so another connection reads them alike.
    let budget = bill_reads::budget(&ctx, &user).await?;
    let reply = Reply::json(&header(change.db(), &package.id, budget).await?)?;
    Ok(done(change, reply))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dates_out_of_order() {
        let dates = [
            ("issue_date", Some("2026-03-01")),
            ("questions_until", None),
            ("bids_due", Some("2026-02-01")),
            ("award_planned", Some("2026-02-01")),
        ];
        assert_eq!(warnings(dates), ["issue_date_after_bids_due"]);
    }
}
