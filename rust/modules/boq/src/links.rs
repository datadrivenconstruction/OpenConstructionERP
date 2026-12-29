//! What a line is tied to: other lines with the same code, and quantities of a model.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, moment,
    num::{Num, Plain, float_of},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::PgPool;

use crate::{
    access,
    stored::{Fields, object, reference, shown, texts},
};

#[derive(sqlx::FromRow)]
struct Member {
    id: String,
    boq_id: String,
    ordinal: String,
    description: String,
    quantity: String,
    total: String,
    link_role: Option<String>,
}

/// The lines that share a code.
pub struct Group {
    code: Option<String>,
    id: Option<String>,
    members: Vec<Member>,
}

/// The oldest line of the project with this code, the one marked as master first.
const OWNER: &str = "\
    SELECT p.link_group_id FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id \
     WHERE b.project_id = $1 AND p.reference_code = $2 \
     ORDER BY (p.link_role = 'master') IS TRUE DESC, p.created_at LIMIT 1";
const MEMBERS: &str = "\
    SELECT id, boq_id, ordinal, description, quantity, total, link_role FROM oe_boq_position \
     WHERE link_group_id = $1 ORDER BY created_at, sort_order";
const ALONE: &str = "\
    SELECT id, boq_id, ordinal, description, quantity, total, link_role FROM oe_boq_position WHERE id = $1";

impl Group {
    /// The group of a line, or the one its code belongs to when the line itself is in none.
    pub async fn read(pool: &PgPool, position: &str, project: &str) -> Result<Self, Stop> {
        let own = "SELECT reference_code, link_group_id FROM oe_boq_position WHERE id = $1";
        let (code, mut id): (Option<String>, Option<String>) =
            sqlx::query_as(own).bind(position).fetch_optional(pool).await?.ok_or(Stop::Forward("the line is gone"))?;
        let wanted = oe_core::text::py_strip(code.as_deref().unwrap_or_default());
        if id.is_none() && !wanted.is_empty() {
            let owner: Option<Option<String>> =
                sqlx::query_scalar(OWNER).bind(project).bind(wanted).fetch_optional(pool).await?;
            id = owner.flatten();
        }
        let (sql, key) = id.as_deref().map_or((ALONE, position), |id| (MEMBERS, id));
        let members = sqlx::query_as(sql).bind(key).fetch_all(pool).await?;
        Ok(Self { code, id, members })
    }

    /// How many members have this role.
    pub fn count(&self, role: &str) -> usize {
        self.members.iter().filter(|member| member.link_role.as_deref() == Some(role)).count()
    }
}

#[derive(Serialize)]
struct ShownMember<'a> {
    id: &'a str,
    boq_id: &'a str,
    ordinal: &'a str,
    description: &'a str,
    quantity: Plain,
    total: Plain,
    link_role: Option<&'a str>,
    is_master: bool,
}

#[derive(Serialize)]
struct ShownGroup<'a> {
    reference_code: Option<&'a str>,
    link_group_id: Option<&'a str>,
    linked: bool,
    master_id: Option<&'a str>,
    total_count: usize,
    instance_count: usize,
    peer_count: usize,
    members: Vec<ShownMember<'a>>,
}

/// Python takes this number through a float, so `5` becomes `5.0`.
fn through_float(text: &str) -> Result<Plain, Stop> {
    Ok(Plain(Num::of_float(float_of(text)?.unwrap_or_default())?))
}

impl Member {
    fn shown(&self, master: Option<&str>) -> Result<ShownMember<'_>, Stop> {
        Ok(ShownMember {
            id: &self.id,
            boq_id: &self.boq_id,
            ordinal: &self.ordinal,
            description: &self.description,
            quantity: through_float(&self.quantity)?,
            total: through_float(&self.total)?,
            link_role: self.link_role.as_deref(),
            is_master: master == Some(self.id.as_str()),
        })
    }
}

pub async fn same_code(ctx: Ctx, user: Principal) -> Outcome {
    let (id, project) = access::position(&ctx, &user).await?;
    let group = Group::read(&ctx.pool, id, &project).await?;
    let is_master = |member: &&Member| member.link_role.as_deref() == Some("master");
    // A line without a group has no master, whatever its role says.
    let master = group.members.iter().find(is_master).filter(|_| group.id.is_some()).map(|member| member.id.as_str());
    Reply::json(&ShownGroup {
        reference_code: group.code.as_deref(),
        link_group_id: group.id.as_deref(),
        linked: group.members.len() > 1,
        master_id: master,
        total_count: group.members.len(),
        instance_count: group.count("instance"),
        peer_count: group.count("peer"),
        members: group.members.iter().map(|member| member.shown(master)).collect::<Result<_, _>>()?,
    })
}

#[derive(sqlx::FromRow)]
struct Quantity {
    id: String,
    position_id: String,
    boq_id: String,
    model_id: String,
    element_stable_ids: Option<String>,
    quantity_field: String,
    target_field: String,
    aggregation: String,
    projection_mode: Option<String>,
    formula: Option<String>,
    element_source: Option<String>,
    variable_overrides: Option<String>,
    metadata: Option<String>,
    status: String,
    source_model_version: Option<String>,
    last_applied_quantity: Option<String>,
    last_pulled_at: Option<String>,
    last_applied_at: Option<String>,
    created: String,
    updated: String,
}

macro_rules! quantities {
    ($rest:literal) => {
        concat!(
            "SELECT id, position_id, boq_id, model_id, element_stable_ids::text AS element_stable_ids, ",
            "quantity_field, target_field, aggregation, projection_mode, formula, element_source, ",
            "variable_overrides::text AS variable_overrides, metadata::text AS metadata, status, ",
            "source_model_version, last_applied_quantity, last_pulled_at, last_applied_at, ",
            moment!("created_at"),
            " AS created, ",
            moment!("updated_at"),
            " AS updated FROM oe_boq_quantity_link ",
            $rest
        )
    };
}

#[derive(Debug, Serialize)]
struct Health {
    kept: i64,
    left_out: i64,
    missing_variables: Vec<String>,
    ancestor_position_id: Option<String>,
    ancestor_has_elements: bool,
    checked_at: Option<String>,
}

#[derive(Serialize)]
struct ShownQuantity<'a> {
    id: &'a str,
    position_id: &'a str,
    boq_id: &'a str,
    model_id: &'a str,
    element_stable_ids: Vec<String>,
    quantity_field: &'a str,
    target_field: &'a str,
    aggregation: &'a str,
    projection_mode: &'a str,
    formula: Option<&'a str>,
    element_source: &'a str,
    variable_overrides: Fields,
    health: Option<Health>,
    status: &'a str,
    source_model_version: Option<&'a str>,
    last_applied_quantity: Option<&'a str>,
    last_pulled_at: Option<&'a str>,
    last_applied_at: Option<&'a str>,
    created_at: &'a str,
    updated_at: &'a str,
}

/// What the last computation left in the record. Values of another type are Python's to convert.
fn health(metadata: &Fields) -> Result<Option<Health>, Stop> {
    const ODD: Stop = Stop::Forward("the health of a quantity link in another shape");
    let Some(Value::Object(stored)) = metadata.get("health") else { return Ok(None) };
    let count = |name| stored.get(name).map_or(Ok(0), |value| value.as_i64().ok_or(ODD));
    let text = |name| match stored.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        Some(_) => Err(ODD),
    };
    let ancestor = text("ancestor_position_id")?;
    if ancestor.is_some() && reference(stored.get("ancestor_position_id"))? != ancestor {
        return Err(ODD);
    }
    Ok(Some(Health {
        kept: count("kept")?,
        left_out: count("left_out")?,
        missing_variables: match stored.get("missing_variables") {
            None => Vec::new(),
            Some(list) => serde_json::from_value(list.clone()).map_err(|_| ODD)?,
        },
        ancestor_position_id: ancestor,
        ancestor_has_elements: stored.get("ancestor_has_elements").map_or(Ok(true), |v| v.as_bool().ok_or(ODD))?,
        checked_at: text("checked_at")?,
    }))
}

impl Quantity {
    fn shown(&self) -> Result<ShownQuantity<'_>, Stop> {
        let mut overrides = object(self.variable_overrides.as_deref())?;
        for value in overrides.values_mut() {
            *value = Value::String(shown(value)?.into_owned());
        }
        Ok(ShownQuantity {
            id: &self.id,
            position_id: &self.position_id,
            boq_id: &self.boq_id,
            model_id: &self.model_id,
            element_stable_ids: texts(self.element_stable_ids.as_deref())?,
            quantity_field: &self.quantity_field,
            target_field: &self.target_field,
            aggregation: &self.aggregation,
            projection_mode: self.projection_mode.as_deref().filter(|text| !text.is_empty()).unwrap_or("field"),
            formula: self.formula.as_deref(),
            element_source: self.element_source.as_deref().filter(|text| !text.is_empty()).unwrap_or("own"),
            variable_overrides: overrides,
            health: health(&object(self.metadata.as_deref())?)?,
            status: &self.status,
            source_model_version: self.source_model_version.as_deref(),
            last_applied_quantity: self.last_applied_quantity.as_deref(),
            last_pulled_at: self.last_pulled_at.as_deref(),
            last_applied_at: self.last_applied_at.as_deref(),
            created_at: &self.created,
            updated_at: &self.updated,
        })
    }
}

async fn quantities(pool: &PgPool, sql: &'static str, id: &str) -> Outcome {
    let rows: Vec<Quantity> = sqlx::query_as(sql).bind(id).fetch_all(pool).await?;
    Reply::json(&rows.iter().map(Quantity::shown).collect::<Result<Vec<_>, _>>()?)
}

pub async fn of_position(ctx: Ctx, user: Principal) -> Outcome {
    let (id, _) = access::position(&ctx, &user).await?;
    quantities(&ctx.pool, quantities!("WHERE position_id = $1 ORDER BY created_at"), id).await
}

pub async fn of_bill(ctx: Ctx, user: Principal) -> Outcome {
    let bill = access::bill(&ctx, &user).await?;
    quantities(&ctx.pool, quantities!("WHERE boq_id = $1 ORDER BY position_id, created_at"), bill).await
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn read(value: Value) -> Result<Option<Health>, Stop> {
        health(value.as_object().unwrap())
    }

    #[test]
    fn health_of_a_link() {
        assert!(read(json!({})).unwrap().is_none() && read(json!({"health": "x"})).unwrap().is_none());
        let empty = read(json!({"health": {}})).unwrap().unwrap();
        assert!(empty.kept == 0 && empty.ancestor_has_elements && empty.checked_at.is_none());
        let full = json!({"kept": 3, "left_out": 1, "missing_variables": ["a"], "ancestor_position_id": null,
            "ancestor_has_elements": false, "checked_at": "2026-12-01"});
        assert_eq!(serde_json::to_value(read(json!({"health": full})).unwrap()).unwrap(), full);
        for odd in [
            json!({"kept": "3"}),
            json!({"kept": 1.0}),
            json!({"missing_variables": [1]}),
            json!({"ancestor_position_id": "x"}),
            json!({"ancestor_has_elements": 1}),
            json!({"checked_at": 5}),
        ] {
            assert!(read(json!({"health": odd})).is_err(), "{odd}");
        }
    }

    #[test]
    fn quantities_go_through_a_float() {
        for (text, shown) in [("5", "5.0"), ("20500.10", "20500.1"), ("", "0.0"), ("x", "0.0"), ("0.00001", "0.00001")]
        {
            assert_eq!(through_float(text).unwrap().to_string(), shown, "{text}");
        }
    }
}
