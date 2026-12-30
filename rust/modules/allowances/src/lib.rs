//! Allowances: what a project's register holds, what was drawn, what remains.

mod register;
mod rules;
mod write;

use http::Method;
use std::collections::BTreeMap;

use oe_core::{Access, Ctx, Module, Money, Outcome, Principal, Reply, Rule, State};
use rust_decimal::Decimal;
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    let permission = Some("allowances.read");
    let of_project = Access::Project { permission, rule: Rule::Shared };
    let by_row = Access::NoProject { permission, reason: "the handler checks the project of the row" };
    let permission = Some("allowances.write");
    let new = Access::Project { permission, rule: Rule::Shared };
    let change = Access::NoProject { permission, reason: "the handler checks the project of the record" };
    Module::new("allowances")
        .get("summary", "/api/v1/allowances/projects/{project_id}/summary", of_project, State::On, summary)
        .get("list_allowances", "/api/v1/allowances/projects/{project_id}", of_project, State::On, register::listed)
        .get("get_allowance", "/api/v1/allowances/items/{allowance_id}", by_row, State::On, register::one)
        .get(
            "list_drawdowns",
            "/api/v1/allowances/items/{allowance_id}/drawdowns",
            by_row,
            State::On,
            register::drawdowns,
        )
        .write(
            "delete_allowance",
            Method::DELETE,
            "/api/v1/allowances/items/{allowance_id}",
            change,
            State::On,
            write::delete,
        )
        .write(
            "delete_drawdown",
            Method::DELETE,
            "/api/v1/allowances/drawdowns/{drawdown_id}",
            change,
            State::On,
            write::delete_drawdown,
        )
        .write_body(
            "create_allowance",
            Method::POST,
            "/api/v1/allowances/projects/{project_id}",
            new,
            State::On,
            write::create_allowance,
        )
        .write_body(
            "update_allowance",
            Method::PATCH,
            "/api/v1/allowances/items/{allowance_id}",
            change,
            State::On,
            write::update_allowance,
        )
        .write_body(
            "create_drawdown",
            Method::POST,
            "/api/v1/allowances/items/{allowance_id}/drawdowns",
            change,
            State::On,
            write::create_drawdown,
        )
}

/// The known types in the order they are shown. Any other type follows, by name.
const TYPES: [&str; 3] = ["provisional_sum", "pc_sum", "contingency"];

#[derive(sqlx::FromRow)]
struct Row {
    currency: String,
    allowance_type: String,
    count: i64,
    held: Money,
    drawn: Money,
}

/// A release counts against what was drawn.
const REGISTER: &str = "\
    SELECT a.currency, a.allowance_type, count(*) AS count, \
           sum(COALESCE(a.held_amount, 0)) AS held, sum(COALESCE(d.drawn, 0)) AS drawn \
      FROM oe_allowances_allowance a \
      LEFT JOIN LATERAL (SELECT sum(CASE WHEN kind = 'release' THEN -amount ELSE amount END) AS drawn \
                           FROM oe_allowances_drawdown WHERE allowance_id = a.id) d ON true \
     WHERE a.project_id = $1 GROUP BY a.currency, a.allowance_type";

#[derive(Serialize)]
struct Position {
    held: Money,
    drawn: Money,
    remaining: Money,
    count: i64,
    overdrawn: bool,
}

impl Position {
    /// Rounded only here, after the exact sums.
    fn new(held: Decimal, drawn: Decimal, count: i64) -> Self {
        let cents = |amount| Money(amount).round(2);
        Self { held: cents(held), drawn: cents(drawn), remaining: cents(held - drawn), count, overdrawn: drawn > held }
    }
}

#[derive(Serialize)]
struct OfType {
    allowance_type: String,
    #[serde(flatten)]
    position: Position,
}

#[derive(Serialize)]
struct OfCurrency {
    currency: String,
    #[serde(flatten)]
    position: Position,
    by_type: Vec<OfType>,
}

#[derive(Serialize)]
struct Summary<'a> {
    project_id: &'a str,
    by_currency: Vec<OfCurrency>,
    primary_currency: String,
    allowance_count: i64,
}

fn roll_up(rows: Vec<Row>) -> Vec<OfCurrency> {
    let mut currencies: BTreeMap<String, Vec<Row>> = BTreeMap::new();
    for row in rows {
        currencies.entry(row.currency.clone()).or_default().push(row);
    }
    let mut all: Vec<OfCurrency> = currencies
        .into_iter()
        .map(|(currency, mut rows)| {
            let place = |row: &Row| TYPES.iter().position(|known| *known == row.allowance_type).unwrap_or(TYPES.len());
            rows.sort_by(|a, b| (place(a), &a.allowance_type).cmp(&(place(b), &b.allowance_type)));
            let held = rows.iter().map(|row| row.held.0).sum();
            let drawn = rows.iter().map(|row| row.drawn.0).sum();
            let position = Position::new(held, drawn, rows.iter().map(|row| row.count).sum());
            let of_type = |row: Row| OfType {
                allowance_type: row.allowance_type,
                position: Position::new(row.held.0, row.drawn.0, row.count),
            };
            OfCurrency { currency, position, by_type: rows.into_iter().map(of_type).collect() }
        })
        .collect();
    // The sort is stable, so equal amounts stay in the order of the currency code.
    all.sort_by_key(|row| std::cmp::Reverse(row.position.held));
    all
}

async fn summary(ctx: Ctx, _: Principal) -> Outcome {
    let project_id = ctx.project()?;
    let rows: Vec<Row> = sqlx::query_as(REGISTER).bind(project_id).fetch_all(&ctx.pool).await?;
    let by_currency = roll_up(rows);
    Reply::json(&Summary {
        project_id,
        primary_currency: by_currency.first().map(|row| row.currency.clone()).unwrap_or_default(),
        allowance_count: by_currency.iter().map(|row| row.position.count).sum(),
        by_currency,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn row(currency: &str, allowance_type: &str, held: &str, drawn: &str) -> Row {
        let money = |text: &str| Money(text.parse().unwrap());
        Row {
            currency: currency.into(),
            allowance_type: allowance_type.into(),
            count: 1,
            held: money(held),
            drawn: money(drawn),
        }
    }

    #[test]
    fn orders_and_rounds_like_python() {
        let all = roll_up(vec![
            row("USD", "pc_sum", "5.0000", "0"),
            row("EUR", "zeta", "1.0050", "0"),
            row("EUR", "alpha", "1.0050", "0"),
            row("EUR", "contingency", "2.9900", "2.9910"),
            row("AED", "provisional_sum", "5.0000", "9.0000"),
        ]);
        let currencies: Vec<&str> = all.iter().map(|row| row.currency.as_str()).collect();
        assert_eq!(currencies, ["AED", "EUR", "USD"]);
        assert!(all[0].position.overdrawn);
        let types: Vec<&str> = all[1].by_type.iter().map(|row| row.allowance_type.as_str()).collect();
        assert_eq!(types, ["contingency", "alpha", "zeta"]);
        assert_eq!(all[1].by_type[0].position.remaining.to_string(), "-0.00");
        assert_eq!(all[1].position.held.to_string(), "5.00");
        assert_eq!(all[1].by_type[1].position.held.to_string(), "1.01");
    }
}
