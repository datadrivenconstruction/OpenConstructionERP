//! Whether the resources of a line add up to its unit rate.

use std::cmp::Ordering;

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, json::truthy, text::py_strip};
use serde::Serialize;
use serde_json::Value;

use crate::{
    access,
    money::{Fx, minor_units, rows_total},
    num::Num,
    stored::{Fields, finite_amount_of, object, text_of},
};

const TOLERANCE: Num = Num::new(1, 2);

#[derive(sqlx::FromRow)]
struct Row {
    unit_rate: String,
    quantity: String,
    metadata: Option<String>,
    currency: Option<String>,
    fx_rates: Option<String>,
}

const ROW: &str = "\
    SELECT x.unit_rate, x.quantity, x.metadata::text AS metadata, p.currency, p.fx_rates::text AS fx_rates \
      FROM oe_boq_position x JOIN oe_boq_boq b ON b.id = x.boq_id JOIN oe_projects_project p ON p.id = b.project_id \
     WHERE x.id = $1";

#[derive(Debug, Serialize)]
struct Component {
    index: usize,
    name: String,
    unit: String,
    quantity: Num,
    unit_rate: Num,
    issues: Vec<&'static str>,
}

#[derive(Debug, Serialize)]
struct Composition {
    stored_unit_rate: Num,
    derived_unit_rate: Num,
    delta: Num,
    coherent: bool,
    fx_missing: Vec<String>,
    components: Vec<Component>,
}

fn component(index: usize, row: &Fields) -> Result<Component, Stop> {
    let quantity = finite_amount_of(row.get("quantity"))?;
    let unit_rate = finite_amount_of(row.get("unit_rate"))?;
    let (name, unit) = (text_of(row, "name")?.into_owned(), text_of(row, "unit")?.into_owned());
    let mut issues = Vec::new();
    if py_strip(&name).is_empty() {
        issues.push("missing_name");
    }
    if py_strip(&unit).is_empty() {
        issues.push("missing_unit");
    }
    if !quantity.is_positive() {
        issues.push("non_positive_quantity");
    }
    if unit_rate.is_negative() {
        issues.push("negative_rate");
    } else if unit_rate.is_zero() {
        issues.push("unpriced");
    }
    let total = row.get("total").filter(|total| !total.is_null() && *total != "");
    if total.is_some() {
        let difference = finite_amount_of(total)?.minus(quantity.times(unit_rate)?)?;
        if difference.abs().compare(TOLERANCE)? == Ordering::Greater {
            issues.push("total_mismatch");
        }
    }
    Ok(Component { index, name, unit, quantity, unit_rate, issues })
}

/// The rate the rows give, rounded as the editor stores it.
fn derived(rows: &[&Fields], metadata: &Fields, quantity: Num, fx: &Fx) -> Result<Num, Stop> {
    let whole = metadata.get("resource_quantity_basis").is_some_and(|basis| basis == "per_position");
    let rate = if whole && quantity.is_positive() {
        // The quantities were entered for the whole line; a row without one keeps its norm.
        let entered = |row: &Fields| {
            let read = match row.get("quantity_for_position") {
                Some(Value::String(text)) => Num::read(text)?,
                Some(value @ Value::Number(_)) => Some(finite_amount_of(Some(value))?),
                _ => None,
            };
            read.map_or_else(|| finite_amount_of(row.get("quantity")), Ok)
        };
        rows_total(rows.iter().copied(), fx, entered)?.over(quantity)?
    } else {
        rows_total(rows.iter().copied(), fx, |row| finite_amount_of(row.get("quantity")))?
    };
    rate.round(minor_units(&fx.base))?.round_even(4)
}

/// The currencies of the rows that the project has no rate for.
fn missing(rows: &[&Fields], fx: &Fx) -> Result<Vec<String>, Stop> {
    let mut missing = Vec::new();
    for code in rows.iter().filter_map(|row| row.get("currency")).filter_map(Value::as_str) {
        let code = py_strip(code).to_uppercase();
        if fx.factor(&code)?.is_none() && !missing.contains(&code) {
            missing.push(code);
        }
    }
    Ok(missing)
}

fn compose(unit_rate: &str, quantity: &str, metadata: &Fields, fx: &Fx) -> Result<Composition, Stop> {
    let rows: Vec<&Fields> = match metadata.get("resources") {
        Some(Value::Array(rows)) => rows.iter().filter_map(Value::as_object).collect(),
        Some(other) if truthy(other) => return Err(Stop::Forward("resources that are no list")),
        _ => Vec::new(),
    };
    let stored = finite_amount_of(Some(&Value::String(unit_rate.to_owned())))?;
    let derived = match rows.as_slice() {
        [] => stored,
        rows => derived(rows, metadata, Num::read(quantity)?.unwrap_or(Num::ZERO), fx)?,
    };
    let delta = stored.minus(derived)?;
    Ok(Composition {
        stored_unit_rate: stored,
        derived_unit_rate: derived,
        delta,
        coherent: delta.abs().compare(TOLERANCE)? != Ordering::Greater,
        fx_missing: missing(&rows, fx)?,
        components: rows.iter().enumerate().map(|(at, row)| component(at, row)).collect::<Result<_, _>>()?,
    })
}

pub async fn check(ctx: Ctx, user: Principal) -> Outcome {
    let (id, _) = access::position(&ctx, &user).await?;
    let row: Option<Row> = sqlx::query_as(ROW).bind(id).fetch_optional(&ctx.pool).await?;
    let row = row.ok_or(Stop::Forward("the line is gone"))?;
    let fx = Fx::new(row.currency.as_deref(), row.fx_rates.as_deref())?;
    Reply::json(&compose(&row.unit_rate, &row.quantity, &object(row.metadata.as_deref())?, &fx)?)
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn ask(rate: &str, quantity: &str, metadata: Value) -> Value {
        let fx = Fx::new(Some("EUR"), Some(r#"[{"code":"USD","rate":"0.5"}]"#)).unwrap();
        serde_json::to_value(compose(rate, quantity, metadata.as_object().unwrap(), &fx).unwrap()).unwrap()
    }

    #[test]
    fn rows_that_add_up() {
        let rows = json!([
            {"name": "Concrete", "unit": "m3", "quantity": 1.05, "unit_rate": "100", "total": 105},
            {"name": "Pump", "unit": "h", "quantity": "0.1", "unit_rate": 50, "currency": "usd"},
        ]);
        let answer = ask("107.50", "3", json!({"resources": rows}));
        assert_eq!(answer["derived_unit_rate"], "107.5000");
        assert_eq!((&answer["delta"], &answer["coherent"]), (&json!("0.0000"), &json!(true)));
        assert_eq!(answer["components"][1]["issues"], json!([]));
    }

    #[test]
    fn everything_wrong_with_a_row() {
        let rows = json!([
            {"name": " ", "quantity": 0, "unit_rate": -5, "total": "3", "currency": "AED"},
            {"name": 5, "unit": "m", "quantity": "2", "unit_rate": "x", "total": "", "currency": " aed"},
        ]);
        let answer = ask("10", "3", json!({"resources": rows}));
        let issues =
            json!(["missing_name", "missing_unit", "non_positive_quantity", "negative_rate", "total_mismatch"]);
        assert_eq!(answer["components"][0]["issues"], issues);
        assert_eq!(answer["components"][1]["issues"], json!(["unpriced"]));
        assert_eq!((&answer["fx_missing"], &answer["coherent"]), (&json!(["AED"]), &json!(false)));
        assert_eq!((&answer["derived_unit_rate"], &answer["delta"]), (&json!("0.0000"), &json!("10.0000")));
    }

    #[test]
    fn quantities_of_the_whole_line() {
        let rows =
            json!([{"quantity": 3.3333, "quantity_for_position": 10, "unit_rate": 3}, {"quantity": 1, "unit_rate": 6}]);
        let metadata = json!({"resources": rows, "resource_quantity_basis": "per_position"});
        assert_eq!(ask("12", "3", metadata.clone())["derived_unit_rate"], "12.0000");
        assert_eq!(ask("12", "0", metadata)["derived_unit_rate"], "16.0000");
    }

    #[test]
    fn nothing_to_compare() {
        let answer = ask("12.5", "3", json!({"resources": null}));
        assert_eq!((&answer["derived_unit_rate"], &answer["delta"]), (&json!("12.5"), &json!("0.0")));
        assert_eq!(answer["components"], json!([]));
    }
}
