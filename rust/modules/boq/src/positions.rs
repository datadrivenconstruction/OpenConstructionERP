//! The lines of a bill as the API writes them, and the reads of one line.

use oe_core::{
    Ctx, Db, Outcome, Principal, Reply, Stop, moment,
    num::{Num, Plain, float_of, sure},
    rows,
    sanitize::sanitised,
};
use serde::Serialize;

use crate::{
    access, links,
    money::Line,
    stored::{Fields, object, reference, texts},
};

#[derive(sqlx::FromRow)]
pub struct Row {
    pub id: String,
    pub boq_id: String,
    pub parent_id: Option<String>,
    pub ordinal: String,
    pub(crate) description: String,
    pub unit: String,
    pub quantity: String,
    net_quantity: Option<String>,
    quantity_factor: Option<String>,
    quantity_factor_note: Option<String>,
    pub unit_rate: String,
    pub total: String,
    net_cost_rate: Option<String>,
    target_rate: Option<String>,
    sale_rate: Option<String>,
    classification: Option<String>,
    pub source: String,
    confidence: Option<String>,
    risk_dispersion: Option<String>,
    price_basis: Option<String>,
    cad_element_ids: Option<String>,
    cad_model_id: Option<String>,
    validation_status: String,
    metadata: Option<String>,
    sort_order: i32,
    created: String,
    updated: String,
    wbs_id: Option<String>,
    cost_code_id: Option<String>,
    version: i32,
    pub(crate) reference_code: Option<String>,
    link_role: Option<String>,
    link_group_id: Option<String>,
    norm_id: Option<String>,
    norm_work_key: Option<String>,
    image_document_id: Option<String>,
}

macro_rules! rows {
    ($rest:literal) => {
        concat!(
            "SELECT id, boq_id, parent_id, ordinal, description, unit, quantity, net_quantity, quantity_factor, ",
            "quantity_factor_note, unit_rate, total, net_cost_rate, target_rate, sale_rate, ",
            "classification::text AS classification, source, confidence, risk_dispersion, price_basis, ",
            "cad_element_ids::text AS cad_element_ids, cad_model_id, validation_status, ",
            "metadata::text AS metadata, sort_order, ",
            moment!("created_at"),
            " AS created, ",
            moment!("updated_at"),
            " AS updated, wbs_id, cost_code_id, version, reference_code, link_role, link_group_id, norm_id, ",
            "norm_work_key, image_document_id FROM oe_boq_position ",
            $rest
        )
    };
}

/// One line, read on the connection of a write.
pub(crate) async fn read(db: &mut sqlx::PgConnection, id: &str) -> Result<Position, Stop> {
    let row = sqlx::query_as::<_, Row>(rows!("WHERE id = $1")).bind(id).fetch_one(db).await?;
    Position::new(row)
}

/// Hand over every line of a bill in its order. No line is kept here.
pub async fn each(pool: &Db, bill: &str, mut take: impl FnMut(Position) -> Result<(), Stop>) -> Result<(), Stop> {
    let rows = sqlx::query_as::<_, Row>(rows!("WHERE boq_id = $1 ORDER BY sort_order, ordinal")).bind(bill).fetch(pool);
    rows::each(rows, |row| take(Position::new(row)?)).await
}

/// One line as the API writes it.
#[derive(Serialize)]
pub struct Shown<'a> {
    id: &'a str,
    boq_id: &'a str,
    parent_id: Option<&'a str>,
    ordinal: &'a str,
    description: String,
    unit: &'a str,
    quantity: Plain,
    net_quantity: Option<Plain>,
    quantity_factor: Option<Plain>,
    quantity_factor_note: Option<&'a str>,
    unit_rate: Plain,
    total: Plain,
    net_cost_rate: Option<Num>,
    target_rate: Option<Num>,
    sale_rate: Option<Num>,
    classification: &'a Fields,
    source: &'a str,
    confidence: Option<f64>,
    risk_dispersion: Option<f64>,
    price_basis: Option<&'a str>,
    cad_element_ids: Vec<String>,
    cad_model_id: Option<&'a str>,
    validation_status: &'a str,
    metadata: &'a Fields,
    sort_order: i32,
    created_at: &'a str,
    updated_at: &'a str,
    wbs_id: Option<&'a str>,
    cost_code_id: Option<&'a str>,
    cost_item_id: Option<String>,
    version: i32,
    reference_code: Option<&'a str>,
    link_role: Option<&'a str>,
    link_group_id: Option<&'a str>,
    linked_instance_count: Option<usize>,
    norm_id: Option<&'a str>,
    norm_work_key: Option<&'a str>,
    image_document_id: Option<&'a str>,
}

/// A line with its records read.
pub struct Position {
    pub row: Row,
    pub metadata: Fields,
    pub classification: Fields,
}

fn amount(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a line with an unreadable number"))
}

fn optional(text: Option<&str>) -> Result<Option<Num>, Stop> {
    text.map(amount).transpose()
}

/// Early imports stored a word in the place of the number.
fn confidence(stored: Option<&str>) -> Result<Option<f64>, Stop> {
    let text = oe_core::text::py_strip(stored.unwrap_or_default()).to_lowercase();
    match text.as_str() {
        "high" => Ok(Some(0.9)),
        "medium" | "med" => Ok(Some(0.6)),
        "low" => Ok(Some(0.3)),
        text => float_of(text)?.map(sure).transpose(),
    }
}

impl Position {
    pub fn new(row: Row) -> Result<Self, Stop> {
        let metadata = object(row.metadata.as_deref())?;
        let classification = object(row.classification.as_deref())?;
        Ok(Self { row, metadata, classification })
    }

    pub fn line(&self) -> Line<'_> {
        Line {
            unit: &self.row.unit,
            description: &self.row.description,
            quantity: &self.row.quantity,
            unit_rate: &self.row.unit_rate,
            total: &self.row.total,
            metadata: &self.metadata,
        }
    }

    pub fn description(&self) -> Result<String, Stop> {
        sanitised(&self.row.description)
    }

    pub fn shown(&self) -> Result<Shown<'_>, Stop> {
        let row = &self.row;
        let dispersion = |text: &str| sure(float_of(text)?.unwrap_or_default());
        Ok(Shown {
            id: &row.id,
            boq_id: &row.boq_id,
            parent_id: row.parent_id.as_deref(),
            ordinal: &row.ordinal,
            description: self.description()?,
            unit: &row.unit,
            quantity: Plain(amount(&row.quantity)?),
            net_quantity: optional(row.net_quantity.as_deref())?.map(Plain),
            quantity_factor: optional(row.quantity_factor.as_deref())?.map(Plain),
            quantity_factor_note: row.quantity_factor_note.as_deref(),
            unit_rate: Plain(amount(&row.unit_rate)?),
            total: Plain(amount(&row.total)?),
            net_cost_rate: optional(row.net_cost_rate.as_deref())?,
            target_rate: optional(row.target_rate.as_deref())?,
            sale_rate: optional(row.sale_rate.as_deref())?,
            classification: &self.classification,
            source: &row.source,
            confidence: confidence(row.confidence.as_deref())?,
            risk_dispersion: row.risk_dispersion.as_deref().map(dispersion).transpose()?,
            price_basis: row.price_basis.as_deref(),
            cad_element_ids: texts(row.cad_element_ids.as_deref())?,
            cad_model_id: row.cad_model_id.as_deref(),
            validation_status: &row.validation_status,
            metadata: &self.metadata,
            sort_order: row.sort_order,
            created_at: &row.created,
            updated_at: &row.updated,
            wbs_id: row.wbs_id.as_deref(),
            cost_code_id: row.cost_code_id.as_deref(),
            cost_item_id: reference(self.metadata.get("cost_item_id"))?,
            version: row.version,
            reference_code: row.reference_code.as_deref(),
            link_role: row.link_role.as_deref(),
            link_group_id: row.link_group_id.as_deref(),
            linked_instance_count: None,
            norm_id: row.norm_id.as_deref(),
            norm_work_key: row.norm_work_key.as_deref(),
            image_document_id: row.image_document_id.as_deref(),
        })
    }
}

/// One line. Only this read says how many other lines follow it.
pub async fn detail(ctx: Ctx, user: Principal) -> Outcome {
    let (id, project) = access::position(&ctx, &user).await?;
    let row: Option<Row> = sqlx::query_as(rows!("WHERE id = $1")).bind(id).fetch_optional(&ctx.pool).await?;
    let position = Position::new(row.ok_or(Stop::Forward("the line is gone"))?)?;
    let mut shown = position.shown()?;
    let role = position.row.link_role.as_deref();
    if matches!(role, Some("master" | "peer")) {
        let group = links::Group::read(&ctx.pool, id, &project).await?;
        shown.linked_instance_count = Some(match role {
            Some("master") => group.count("instance"),
            _ => group.count("peer").saturating_sub(1),
        });
    }
    Reply::json(&shown)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn words_for_confidence() {
        for (stored, value) in [
            (None, None),
            (Some(""), None),
            (Some(" High "), Some(0.9)),
            (Some("med"), Some(0.6)),
            (Some("LOW"), Some(0.3)),
            (Some("0.85"), Some(0.85)),
            (Some("nan"), None),
            (Some("sure"), None),
        ] {
            assert_eq!(confidence(stored).unwrap(), value, "{stored:?}");
        }
    }
}
