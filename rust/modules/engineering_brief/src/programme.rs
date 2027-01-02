//! A line of the space programme that is changed or removed. Another kind is a word of the pinned
//! catalogue, so Python judges it.

use std::cmp::Ordering;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    body::{amount, stripped},
    num::Num,
    stored::{Id, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::write::{audit, done, kept, open, remove};

const ENTITY: &str = "engineering_brief_programme";

pub fn declare(module: Module) -> Module {
    let edit = Access::Project { permission: Some("engineering_brief.edit"), rule: Rule::Shared };
    let line = "/api/v1/engineering-brief/projects/{project_id}/programme/{line_id}";
    module.write_body("update_programme", Method::PATCH, line, edit, State::On, update).write(
        "delete_programme",
        Method::DELETE,
        line,
        edit,
        State::On,
        delete,
    )
}

/// A quantity the column holds as it was sent.
pub(crate) fn quantity(value: &Value) -> Option<Num> {
    let number = amount(&Value::from(stripped(1, 32)(value)?))?;
    let below = number.compare(Num::new(10u128.pow(14), 0)).is_ok_and(Ordering::is_lt);
    (below && number.places() <= 4 && !number.is_zero() && !number.is_negative()).then_some(number)
}

struct Patch {
    label: Option<String>,
    unit: Option<String>,
    quantity: Option<Num>,
    basis: Option<String>,
}

impl Input for Patch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.only_known(&["kind_code", "label", "unit", "quantity", "basis"])?;
        if fields.get("kind_code", stripped(1, 64))?.sent().is_some() {
            return Err(Stop::Forward("a kind of the pinned catalogue"));
        }
        Ok(Self {
            label: kept(fields, "label", stripped(1, 255))?,
            unit: kept(fields, "unit", stripped(1, 20))?,
            quantity: kept(fields, "quantity", quantity)?,
            basis: kept(fields, "basis", stripped(0, 5000))?,
        })
    }
}

#[derive(Serialize, FromRow)]
pub(crate) struct Line {
    pub(crate) id: Id,
    pub(crate) code: String,
    pub(crate) kind_code: String,
    pub(crate) label: String,
    pub(crate) unit: String,
    pub(crate) quantity: String,
    pub(crate) basis: String,
}

/// Python answers with the quantity as it was sent, not as the column pads it.
async fn update(ctx: Ctx, _: Principal, new: Patch, mut change: Change) -> Result<Written, Stop> {
    open(&ctx, &mut change).await?;
    let row_id = ctx.id("line_id")?;
    let row: Option<Line> = sqlx::query_as(
        "SELECT id, code, kind_code, label, unit, quantity::text AS quantity, basis \
           FROM oe_engbrief_programme WHERE project_id = $1 AND id = $2 FOR UPDATE",
    )
    .bind(ctx.project()?)
    .bind(row_id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    let mut row = row.ok_or(Stop::Forward("no such line"))?;
    let mut update = Update::new("oe_engbrief_programme");
    if let Some(label) = new.label {
        update.set("label", &row.label, label.clone());
        row.label = label;
    }
    if let Some(unit) = new.unit {
        update.set("unit", &row.unit, unit.clone());
        row.unit = unit;
    }
    if let Some(sent) = new.quantity {
        let held = amount(&Value::from(row.quantity.as_str())).ok_or(Stop::Forward("a quantity that is no number"))?;
        if !held.compare(sent).is_ok_and(Ordering::is_eq) {
            update.put("quantity", sent.to_string(), "::text::numeric");
        }
        row.quantity = sent.to_string();
    }
    if let Some(basis) = new.basis {
        update.set("basis", &row.basis, basis.clone());
        row.basis = basis;
    }
    update.run(row_id, change.db()).await?;
    done(change, Reply::json(&row)?, audit(ENTITY, row_id, "programme_updated"))
}

async fn delete(ctx: Ctx, _: Principal, mut change: Change) -> Result<Written, Stop> {
    open(&ctx, &mut change).await?;
    let row_id = ctx.id("line_id")?;
    let sql = "DELETE FROM oe_engbrief_programme WHERE project_id = $1 AND id = $2";
    remove(&ctx, &mut change, sql, row_id).await?;
    done(change, Reply::empty(), audit(ENTITY, row_id, "programme_deleted"))
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::quantity;

    #[test]
    fn a_quantity_is_a_positive_number_the_column_holds() {
        let read = |value| quantity(&value).map(|number| number.to_string());
        assert_eq!(read(json!(" 12.50 ")).as_deref(), Some("12.50"));
        for refused in [json!("0"), json!("-1"), json!("1.00001"), json!("100000000000000"), json!(3), json!("1e3")] {
            assert_eq!(read(refused), None);
        }
    }
}
