//! One project and the list of projects.

use oe_core::{Ctx, Outcome, PageQuery, Principal, Reply, Stop, moment};
use serde::Serialize;

use crate::{
    market,
    plain::plain_text,
    stored::{Id, Record, Stored, failed},
};

/// The fields in the order Python answers them. The last three are worked out here.
#[derive(Serialize, sqlx::FromRow)]
struct Project {
    id: Id,
    name: String,
    description: String,
    region: String,
    classification_standard: String,
    currency: String,
    locale: String,
    validation_rule_sets: Stored<Vec<String>>,
    compliance_rule_packs: Stored<Vec<String>>,
    status: String,
    owner_id: Id,
    metadata: Stored<Record>,
    created_at: String,
    updated_at: String,
    project_code: Option<String>,
    project_type: Option<String>,
    phase: Option<String>,
    client_id: Option<String>,
    parent_project_id: Option<Id>,
    address: Option<Stored<Option<Record>>>,
    country_code: Option<String>,
    subdivision_code: Option<String>,
    component_tax_enabled: bool,
    component_tax_treatment: String,
    legal_entity_id: Option<Id>,
    legal_entity_branch_id: Option<Id>,
    company_contact_id: Option<Id>,
    works: Option<String>,
    color: Option<String>,
    external_folder_url: Option<String>,
    contract_value: Option<String>,
    planned_start_date: Option<String>,
    planned_end_date: Option<String>,
    actual_start_date: Option<String>,
    actual_end_date: Option<String>,
    budget_estimate: Option<String>,
    contingency_pct: Option<String>,
    gross_floor_area: Option<String>,
    custom_fields: Option<Stored<Option<Record>>>,
    work_calendar_id: Option<String>,
    fx_rates: Stored<Vec<Record>>,
    default_vat_rate: Option<String>,
    custom_units: Stored<Vec<String>>,
    #[sqlx(skip)]
    is_aia_eligible: bool,
    #[sqlx(skip)]
    payment_forms: Vec<&'static str>,
    #[sqlx(skip)]
    is_hakedis_eligible: bool,
}

macro_rules! columns {
    () => {
        concat!(
            "SELECT p.id, p.name, p.description, p.region, p.classification_standard, p.currency, p.locale, ",
            "p.validation_rule_sets::text AS validation_rule_sets, ",
            "p.compliance_rule_packs::text AS compliance_rule_packs, p.status, p.owner_id, ",
            "p.metadata::text AS metadata, ",
            moment!("p.created_at"),
            " AS created_at, ",
            moment!("p.updated_at"),
            " AS updated_at, p.project_code, p.project_type, p.phase, p.client_id, p.parent_project_id, ",
            "p.address::text AS address, p.country_code, p.subdivision_code, p.component_tax_enabled, ",
            "p.component_tax_treatment, p.legal_entity_id, p.legal_entity_branch_id, p.company_contact_id, ",
            "p.works, p.color, p.external_folder_url, p.contract_value, p.planned_start_date, ",
            "p.planned_end_date, p.actual_start_date, p.actual_end_date, p.budget_estimate, ",
            "p.contingency_pct, p.gross_floor_area, p.custom_fields::text AS custom_fields, ",
            "p.work_calendar_id, p.fx_rates::text AS fx_rates, p.default_vat_rate, ",
            "p.custom_units::text AS custom_units FROM oe_projects_project p "
        )
    };
}

/// The projects a user sees: all for an administrator, else their own, those of their teams and
/// those of their companies. A project that names no company belongs to the default one.
/// `$3` is one status, and `$4` says whether archived projects count when none is named.
macro_rules! visible {
    () => {
        concat!(
            "WHERE ($1 OR p.owner_id = $2 ",
            "OR p.id IN (SELECT t.project_id FROM oe_teams_team t ",
            "JOIN oe_teams_membership m ON m.team_id = t.id WHERE m.user_id = $2) ",
            "OR COALESCE(p.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) ",
            "IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $2)) ",
            "AND (p.status = $3 OR ($3::text IS NULL AND ($4 OR p.status <> 'archived'))) "
        )
    };
}

const ONE: &str = concat!(columns!(), "WHERE p.id = $1");
const LIST: &str = concat!(columns!(), visible!(), "ORDER BY p.created_at DESC, p.id DESC LIMIT $5 OFFSET $6");

/// Python hides the projects of other packs while a pack is active, and only Python knows
/// whether one is. Where no visible project belongs to a pack, both answers are the same.
const OF_A_PACK: &str = concat!(
    "SELECT EXISTS (SELECT 1 FROM oe_projects_project p ",
    visible!(),
    "AND p.metadata ->> 'partner_pack' IS NOT NULL)"
);

impl Project {
    fn finish(mut self) -> Result<Self, Stop> {
        const MARKUP: Stop = Stop::Forward("a text that may hold markup");
        self.name = plain_text(&self.name).ok_or(MARKUP)?;
        self.description = plain_text(&self.description).ok_or(MARKUP)?;
        let country = self.country_code.as_deref();
        let address = self.address.as_ref().and_then(|address| address.0.as_ref());
        self.is_aia_eligible = market::uses_payment_form(country, address)?;
        self.is_hakedis_eligible = market::has_certificate(country);
        self.payment_forms = if self.is_aia_eligible { vec![market::PAYMENT_FORM] } else { Vec::new() };
        Ok(self)
    }
}

pub async fn one(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<Project> =
        sqlx::query_as(ONE).bind(ctx.project()?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("the project is gone"))?.finish()?)
}

/// The status to look for, and whether archived projects count when it is none.
fn wanted(status: Option<&str>) -> Result<(Option<&str>, bool), Stop> {
    match status {
        None => Ok((None, false)),
        Some("all") => Ok((None, true)),
        Some("active" | "archived" | "template" | "on_hold" | "finished") => Ok((status, false)),
        Some(_) => Err(Stop::Forward("a status that is none")),
    }
}

pub async fn list(ctx: Ctx, user: Principal) -> Outcome {
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 500)?;
    let (status, archived) = wanted(ctx.query("status"))?;
    let of_a_pack: bool = sqlx::query_scalar(OF_A_PACK)
        .bind(user.is_admin())
        .bind(&user.id)
        .bind(status)
        .bind(archived)
        .fetch_one(&ctx.pool)
        .await?;
    if of_a_pack {
        return Err(Stop::Forward("a project that belongs to a pack"));
    }
    let rows: Vec<Project> = sqlx::query_as(LIST)
        .bind(user.is_admin())
        .bind(&user.id)
        .bind(status)
        .bind(archived)
        .bind(page.limit)
        .bind(page.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows.into_iter().map(Project::finish).collect::<Result<Vec<_>, _>>()?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn statuses() {
        assert_eq!(wanted(None).unwrap(), (None, false));
        assert_eq!(wanted(Some("all")).unwrap(), (None, true));
        assert_eq!(wanted(Some("archived")).unwrap(), (Some("archived"), false));
        for other in ["", "Active", "deleted", "active\n"] {
            assert!(wanted(Some(other)).is_err(), "{other}");
        }
    }
}
