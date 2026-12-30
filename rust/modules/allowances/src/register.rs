//! The allowances of a register, each with what was drawn from it.

use oe_core::{
    Ctx, Finding, Money, Outcome, Principal, Reply, Rule, Stop, moment, projects,
    stored::{Id, failed},
};
use serde::Serialize;
use sqlx::FromRow;

#[derive(FromRow)]
pub struct Stored {
    id: Id,
    project_id: Id,
    label: String,
    allowance_type: String,
    held_amount: Money,
    currency: String,
    notes: Option<String>,
    drawn: Money,
    rest: Money,
    drawdown_count: i64,
    created_by: Option<String>,
    created: String,
    updated: String,
}

/// A release counts against what was drawn. The sums stay exact until they are rounded.
macro_rules! allowances {
    () => {
        concat!(
            "SELECT a.id, a.project_id, a.label, a.allowance_type, a.held_amount, a.currency, a.notes, d.drawn, \
             a.held_amount - d.drawn AS rest, d.drawdown_count, a.created_by, ",
            oe_core::moment!("a.created_at"),
            " AS created, ",
            oe_core::moment!("a.updated_at"),
            " AS updated FROM oe_allowances_allowance a \
             LEFT JOIN LATERAL (SELECT COALESCE(sum(CASE WHEN kind = 'release' THEN -amount ELSE amount END), 0) \
                                       AS drawn, count(*) AS drawdown_count \
                                  FROM oe_allowances_drawdown WHERE allowance_id = a.id) d ON true "
        )
    };
}
pub(crate) use allowances;

#[derive(Serialize)]
pub struct Allowance {
    id: Id,
    project_id: Id,
    label: String,
    allowance_type: String,
    pub held_amount: Money,
    currency: String,
    notes: Option<String>,
    drawn: Money,
    remaining: Money,
    overdrawn: bool,
    drawdown_count: i64,
    created_by: Option<String>,
    created_at: String,
    updated_at: String,
    /// Only a write has some.
    pub validation_warnings: Vec<Finding>,
}

impl From<Stored> for Allowance {
    fn from(row: Stored) -> Self {
        let drawn = row.drawn.round(2);
        Self {
            id: row.id,
            project_id: row.project_id,
            label: row.label,
            allowance_type: row.allowance_type,
            overdrawn: drawn.0 > row.held_amount.0,
            held_amount: row.held_amount,
            currency: row.currency,
            notes: row.notes,
            drawn,
            remaining: row.rest.round(2),
            drawdown_count: row.drawdown_count,
            created_by: row.created_by,
            created_at: row.created,
            updated_at: row.updated,
            validation_warnings: Vec::new(),
        }
    }
}

pub async fn listed(ctx: Ctx, _: Principal) -> Outcome {
    let sql = concat!(allowances!(), "WHERE a.project_id = $1 ORDER BY a.allowance_type, a.created_at");
    let rows: Vec<Stored> = sqlx::query_as(sql).bind(ctx.project()?).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows.into_iter().map(Allowance::from).collect::<Vec<_>>())
}

/// The allowance named in the path, of a project the reader may see.
async fn found(ctx: &Ctx, user: &Principal) -> Result<Stored, Stop> {
    let row: Stored = sqlx::query_as(concat!(allowances!(), "WHERE a.id = $1"))
        .bind(ctx.id("allowance_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?
        .ok_or(Stop::Forward("Python says what was not found"))?;
    projects::check(&ctx.pool, &row.project_id.0, user, Rule::Shared).await?;
    Ok(row)
}

pub async fn one(ctx: Ctx, user: Principal) -> Outcome {
    Reply::json(&Allowance::from(found(&ctx, &user).await?))
}

#[derive(Serialize, FromRow)]
pub struct Drawdown {
    id: Id,
    allowance_id: Id,
    amount: Money,
    note: Option<String>,
    kind: String,
    created_by: Option<String>,
    #[sqlx(rename = "created")]
    created_at: String,
    #[sqlx(skip)]
    pub validation_warnings: Vec<Finding>,
}

const DRAWDOWNS: &str = concat!(
    "SELECT d.id, d.allowance_id, d.amount, d.note, d.kind, d.created_by, ",
    moment!("d.created_at"),
    " AS created FROM oe_allowances_drawdown d WHERE d.allowance_id = $1 ORDER BY d.created_at"
);

pub async fn drawdowns(ctx: Ctx, user: Principal) -> Outcome {
    let allowance = found(&ctx, &user).await?;
    let rows: Vec<Drawdown> =
        sqlx::query_as(DRAWDOWNS).bind(&allowance.id.0).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}
