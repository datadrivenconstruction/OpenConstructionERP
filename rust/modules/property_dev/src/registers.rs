//! The registers of a development: its units, the choices on offer, the people who buy and what
//! happens after the sale.

use oe_core::{
    Access, Ctx, Module, Outcome, PageQuery, Principal, Reply, State, Stop, ask::Select, stored::failed, text as words,
};
use serde::Serialize;
use sqlx::{FromRow, postgres::PgRow};
use time::{Date, Month};

use crate::{READ, allowed, fetch, listed, of, one, record, records::*, text, under, wanted};

macro_rules! all {
    ($columns:ident, $table:literal, $rest:literal) => {
        concat!("SELECT ", $columns!(), "FROM ", $table, " t ", $rest)
    };
}
pub(crate) use all;

pub(crate) const DEVELOPMENT: &str = all!(development_response, "oe_property_dev_development", "WHERE t.id = $1");
pub(crate) const PLOT: &str = all!(plot_response, "oe_property_dev_plot", "WHERE t.id = $1");
const PLOTS: &str = all!(plot_response, "oe_property_dev_plot", "");
pub(crate) const HOUSE_TYPE: &str = all!(house_type_response, "oe_property_dev_house_type", "WHERE t.id = $1");
const HOUSE_TYPES: &str =
    all!(house_type_response, "oe_property_dev_house_type", "WHERE t.development_id = $1 ORDER BY t.code, t.id");
pub(crate) const VARIANT: &str =
    all!(house_type_variant_response, "oe_property_dev_house_type_variant", "WHERE t.id = $1");
const VARIANTS: &str = all!(
    house_type_variant_response,
    "oe_property_dev_house_type_variant",
    "WHERE t.house_type_id = $1 ORDER BY t.code, t.id"
);
pub(crate) const GROUP: &str =
    all!(buyer_option_group_response, "oe_property_dev_buyer_option_group", "WHERE t.id = $1");
pub(crate) const GROUPS: &str = all!(
    buyer_option_group_response,
    "oe_property_dev_buyer_option_group",
    "WHERE t.development_id = $1 ORDER BY t.display_order, t.code, t.id"
);
pub(crate) const OPTION: &str = all!(buyer_option_response, "oe_property_dev_buyer_option", "WHERE t.id = $1");
const OPTIONS: &str =
    all!(buyer_option_response, "oe_property_dev_buyer_option", "WHERE t.group_id = $1 ORDER BY t.code, t.id");
pub(crate) const ACTIVE_OPTIONS: &str = all!(
    buyer_option_response,
    "oe_property_dev_buyer_option",
    "WHERE t.group_id = $1 AND t.is_active ORDER BY t.code, t.id"
);
pub(crate) const BUYER: &str = all!(buyer_response, "oe_property_dev_buyer", "WHERE t.id = $1");
const BUYERS: &str = all!(buyer_response, "oe_property_dev_buyer", "");
pub(crate) const SELECTION: &str = all!(buyer_selection_response, "oe_property_dev_buyer_selection", "WHERE t.id = $1");
const SELECTIONS: &str = all!(
    buyer_selection_response,
    "oe_property_dev_buyer_selection",
    "WHERE t.buyer_id = $1 ORDER BY t.created_at DESC, t.id"
);
pub(crate) const HANDOVER: &str = all!(handover_response, "oe_property_dev_handover", "WHERE t.id = $1");
const HANDOVERS: &str =
    all!(handover_response, "oe_property_dev_handover", "WHERE t.plot_id = $1 ORDER BY t.created_at DESC, t.id");
const DOCS: &str = all!(
    handover_doc_response,
    "oe_property_dev_handover_doc",
    "WHERE t.handover_id = $1 ORDER BY t.doc_type, t.created_at, t.id"
);
pub(crate) const SNAG: &str = all!(snag_response, "oe_property_dev_snag", "WHERE t.id = $1");
const SNAGS: &str = all!(snag_response, "oe_property_dev_snag", "");
pub(crate) const CLAIM: &str = all!(warranty_claim_response, "oe_property_dev_warranty_claim", "WHERE t.id = $1");
const PHASE: &str = all!(phase_response, "oe_property_dev_phase", "WHERE t.id = $1");
const PHASES: &str =
    all!(phase_response, "oe_property_dev_phase", "WHERE t.development_id = $1 ORDER BY t.sequence, t.code, t.id");
const BLOCK: &str = all!(block_response, "oe_property_dev_block", "WHERE t.id = $1");
const BLOCKS: &str = all!(block_response, "oe_property_dev_block", "WHERE t.phase_id = $1 ORDER BY t.code, t.id");
pub(crate) const LEAD: &str = all!(lead_response, "oe_property_dev_lead", "WHERE t.id = $1");
const LEADS: &str = all!(lead_response, "oe_property_dev_lead", "");
pub(crate) const CATALOGUE_ENTRY: &str =
    all!(property_dev_house_type_response, "oe_property_dev_house_type_catalogue", "WHERE t.id = $1");
const CATALOGUE: &str = all!(
    property_dev_house_type_response,
    "oe_property_dev_house_type_catalogue",
    "WHERE ((t.project_id IS NULL AND t.is_preset) OR t.project_id = $1) \
     AND ($2::text IS NULL OR t.country_code = $2 OR t.country_code IS NULL) ORDER BY t.created_at, t.id"
);

const ALL_DEVELOPMENTS: &str =
    all!(development_response, "oe_property_dev_development", "ORDER BY t.created_at DESC, t.id LIMIT $1 OFFSET $2");

/// The developments of the live projects the user owns or belongs to.
const OWN_DEVELOPMENTS: &str = concat!(
    "SELECT ",
    development_response!(),
    "FROM oe_property_dev_development t WHERE t.project_id IN (SELECT p.id FROM oe_projects_project p \
     WHERE p.status <> 'archived' AND ",
    mine!("$1"),
    ") ORDER BY t.created_at DESC, t.id LIMIT $2 OFFSET $3"
);

pub fn declare(module: Module) -> Module {
    let lead = "property_dev.lead.read";
    let list = Access::Permission(READ);
    module
        .get("list_developments", "/api/v1/property-dev/developments/", list, State::On, list_developments)
        .get("get_development", "/api/v1/property-dev/developments/{dev_id}", record(READ), State::On, |c, u| {
            one::<DevelopmentResponse>(c, u, "dev_id", of::DEVELOPMENT, DEVELOPMENT)
        })
        .get("list_plots", "/api/v1/property-dev/plots/", list, State::On, list_plots)
        .get("get_plot", "/api/v1/property-dev/plots/{plot_id}", record(READ), State::On, |c, u| {
            one::<PlotResponse>(c, u, "plot_id", of::PLOT, PLOT)
        })
        .get("list_house_types", "/api/v1/property-dev/house-types/", list, State::On, |c, u| {
            listed::<HouseTypeResponse>(c, u, "development_id", of::DEVELOPMENT, HOUSE_TYPES)
        })
        .get("get_house_type", "/api/v1/property-dev/house-types/{ht_id}", record(READ), State::On, |c, u| {
            one::<HouseTypeResponse>(c, u, "ht_id", of::HOUSE_TYPE, HOUSE_TYPE)
        })
        .get(
            "list_house_type_catalogue",
            "/api/v1/property-dev/house-type-catalogue/",
            record(READ),
            State::On,
            list_house_type_catalogue,
        )
        .get(
            "get_house_type_catalogue_entry",
            "/api/v1/property-dev/house-type-catalogue/{entry_id}",
            record(READ),
            State::On,
            get_house_type_catalogue_entry,
        )
        .get("list_variants", "/api/v1/property-dev/house-type-variants/", list, State::On, |c, u| {
            listed::<HouseTypeVariantResponse>(c, u, "house_type_id", of::HOUSE_TYPE, VARIANTS)
        })
        .get("get_variant", "/api/v1/property-dev/house-type-variants/{v_id}", record(READ), State::On, |c, u| {
            one::<HouseTypeVariantResponse>(c, u, "v_id", of::VARIANT, VARIANT)
        })
        .get("list_option_groups", "/api/v1/property-dev/option-groups/", list, State::On, |c, u| {
            listed::<BuyerOptionGroupResponse>(c, u, "development_id", of::DEVELOPMENT, GROUPS)
        })
        .get("get_option_group", "/api/v1/property-dev/option-groups/{g_id}", record(READ), State::On, |c, u| {
            one::<BuyerOptionGroupResponse>(c, u, "g_id", of::OPTION_GROUP, GROUP)
        })
        .get("list_options", "/api/v1/property-dev/options/", list, State::On, list_options)
        .get("get_option", "/api/v1/property-dev/options/{o_id}", record(READ), State::On, |c, u| {
            one::<BuyerOptionResponse>(c, u, "o_id", of::OPTION, OPTION)
        })
        .get("list_buyers", "/api/v1/property-dev/buyers/", list, State::On, list_buyers)
        .get("get_buyer", "/api/v1/property-dev/buyers/{b_id}", record(READ), State::On, |c, u| {
            one::<BuyerResponse>(c, u, "b_id", of::BUYER, BUYER)
        })
        .get("get_buyer_contact", "/api/v1/property-dev/buyers/{b_id}/contact", record(READ), State::On, |c, u| {
            contact(c, u, "b_id", of::BUYER, "SELECT contact_id FROM oe_property_dev_buyer WHERE id = $1")
        })
        .get("list_selections", "/api/v1/property-dev/selections/", list, State::On, |c, u| {
            listed::<BuyerSelectionResponse>(c, u, "buyer_id", of::BUYER, SELECTIONS)
        })
        .get("get_selection", "/api/v1/property-dev/selections/{s_id}", record(READ), State::On, |c, u| {
            one::<BuyerSelectionResponse>(c, u, "s_id", of::SELECTION, SELECTION)
        })
        .get("list_handovers", "/api/v1/property-dev/handovers/", list, State::On, |c, u| {
            listed::<HandoverResponse>(c, u, "plot_id", of::PLOT, HANDOVERS)
        })
        .get("get_handover", "/api/v1/property-dev/handovers/{h_id}", record(READ), State::On, |c, u| {
            one::<HandoverResponse>(c, u, "h_id", of::HANDOVER, HANDOVER)
        })
        .get("get_handover_bundle", "/api/v1/property-dev/handovers/{h_id}/docs", record(READ), State::On, bundle)
        .get("list_snags", "/api/v1/property-dev/snags/", list, State::On, list_snags)
        .get("get_snag", "/api/v1/property-dev/snags/{s_id}", record(READ), State::On, |c, u| {
            one::<SnagResponse>(c, u, "s_id", of::SNAG, SNAG)
        })
        .get(
            "list_warranty_claims",
            "/api/v1/property-dev/warranty-claims/",
            record(READ),
            State::On,
            list_warranty_claims,
        )
        .get(
            "get_warranty_claim",
            "/api/v1/property-dev/warranty-claims/{w_id}",
            record(READ),
            State::On,
            get_warranty_claim,
        )
        .get("list_phases", "/api/v1/property-dev/phases/", list, State::On, |c, u| {
            listed::<PhaseResponse>(c, u, "development_id", of::DEVELOPMENT, PHASES)
        })
        .get("get_phase", "/api/v1/property-dev/phases/{phase_id}", record(READ), State::On, |c, u| {
            one::<PhaseResponse>(c, u, "phase_id", of::PHASE, PHASE)
        })
        .get("list_blocks", "/api/v1/property-dev/blocks/", list, State::On, |c, u| {
            listed::<BlockResponse>(c, u, "phase_id", of::PHASE, BLOCKS)
        })
        .get("get_block", "/api/v1/property-dev/blocks/{block_id}", record(READ), State::On, |c, u| {
            one::<BlockResponse>(c, u, "block_id", of::BLOCK, BLOCK)
        })
        .get("list_leads", "/api/v1/property-dev/leads/", Access::Permission(lead), State::On, list_leads)
        .get("get_lead", "/api/v1/property-dev/leads/{lead_id}", record(lead), State::On, |c, u| {
            one::<LeadResponse>(c, u, "lead_id", of::LEAD, LEAD)
        })
        .get("get_lead_contact", "/api/v1/property-dev/leads/{lead_id}/contact", record(lead), State::On, |c, u| {
            contact(c, u, "lead_id", of::LEAD, "SELECT contact_id FROM oe_property_dev_lead WHERE id = $1")
        })
}

/// An administrator is shown the developments of everybody.
async fn list_developments(ctx: Ctx, user: Principal) -> Outcome {
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 50, 200)?;
    let query = if user.is_admin() {
        sqlx::query_as(ALL_DEVELOPMENTS)
    } else {
        sqlx::query_as(OWN_DEVELOPMENTS).bind(&user.id)
    };
    let rows: Vec<DevelopmentResponse> =
        query.bind(page.limit).bind(page.offset).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

/// A page of the records of one development, narrowed by status.
async fn of_a_development<T>(ctx: Ctx, user: Principal, sql: &'static str, order: &str) -> Outcome
where
    T: for<'r> FromRow<'r, PgRow> + Serialize + Send + Unpin,
{
    let development = wanted(&ctx, "development_id")?;
    let status = text(&ctx, "status")?;
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 100, 500)?;
    allowed(&ctx, &user, of::DEVELOPMENT, development).await?;
    let rows: Vec<T> = Select::new(sql)
        .only("t.development_id =", Some(development))
        .only("t.status =", status)
        .page(order, page.limit, page.offset)
        .build_query_as()
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn list_plots(ctx: Ctx, user: Principal) -> Outcome {
    of_a_development::<PlotResponse>(ctx, user, PLOTS, "t.plot_number, t.id").await
}

async fn list_buyers(ctx: Ctx, user: Principal) -> Outcome {
    of_a_development::<BuyerResponse>(ctx, user, BUYERS, "t.created_at DESC, t.id").await
}

async fn list_options(ctx: Ctx, user: Principal) -> Outcome {
    let group = wanted(&ctx, "group_id")?;
    let active = oe_core::ask::flag(&ctx, "active_only")?.unwrap_or(true);
    allowed(&ctx, &user, of::OPTION_GROUP, group).await?;
    let sql = if active { ACTIVE_OPTIONS } else { OPTIONS };
    Reply::json(&under::<BuyerOptionResponse>(&ctx, sql, group).await?)
}

async fn list_snags(ctx: Ctx, user: Principal) -> Outcome {
    let handover = wanted(&ctx, "handover_id")?;
    let status = text(&ctx, "status")?;
    allowed(&ctx, &user, of::HANDOVER, handover).await?;
    let mut query = Select::new(SNAGS).only("t.handover_id =", Some(handover)).only("t.status =", status).page(
        "t.created_at, t.id",
        i64::MAX,
        0,
    );
    let rows: Vec<SnagResponse> = query.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}

/// The leads of one development. Without one Python answers.
async fn list_leads(ctx: Ctx, user: Principal) -> Outcome {
    let development = wanted(&ctx, "development_id")?;
    let status = text(&ctx, "status")?;
    let source = text(&ctx, "source")?;
    let agent = oe_core::ask::id(&ctx, "assigned_agent_user_id")?;
    let page = PageQuery::read(ctx.query("limit"), ctx.query("offset"), 100, 500)?;
    allowed(&ctx, &user, of::DEVELOPMENT, development).await?;
    let rows: Vec<LeadResponse> = Select::new(LEADS)
        .only("t.development_id =", Some(development))
        .only("t.status =", status)
        .only("t.source =", source)
        .only("t.assigned_agent_user_id =", agent)
        .page("t.created_at DESC, t.id", page.limit, page.offset)
        .build_query_as()
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

#[derive(Serialize, FromRow)]
struct Contact {
    id: oe_core::stored::Id,
    contact_type: String,
    first_name: Option<String>,
    last_name: Option<String>,
    company_name: Option<String>,
    primary_email: Option<String>,
    primary_phone: Option<String>,
    country_code: Option<String>,
    #[serde(serialize_with = "or_empty")]
    module_tags: Option<oe_core::stored::Stored<Option<Vec<serde_json::Value>>>>,
}

/// `list(tags or [])`.
fn or_empty<S: serde::Serializer>(
    tags: &Option<oe_core::stored::Stored<Option<Vec<serde_json::Value>>>>,
    serializer: S,
) -> Result<S::Ok, S::Error> {
    tags.as_ref().and_then(|stored| stored.0.as_deref()).unwrap_or_default().serialize(serializer)
}

/// The contact a buyer or a lead is linked to.
async fn contact(ctx: Ctx, user: Principal, name: &'static str, check: &'static str, link: &'static str) -> Outcome {
    let id = ctx.id(name)?;
    allowed(&ctx, &user, check, id).await?;
    let linked: Option<Option<String>> = sqlx::query_scalar(link).bind(id).fetch_optional(&ctx.pool).await?;
    let linked = linked.flatten().ok_or(Stop::Forward("no linked contact, which Python says"))?;
    let found: Contact = fetch(
        &ctx,
        "SELECT id, contact_type, first_name, last_name, company_name, primary_email, primary_phone, \
         country_code, module_tags::text AS module_tags FROM oe_contacts_contact WHERE id = $1",
        &linked,
    )
    .await?;
    Reply::json(&found)
}

#[derive(Serialize)]
struct Bundle<'a> {
    handover_id: &'a str,
    docs: Vec<HandoverDocResponse>,
    delivered_count: usize,
    required_count: usize,
    missing_required: Vec<String>,
    ready_for_handover: bool,
}

async fn bundle(ctx: Ctx, user: Principal) -> Outcome {
    let handover = ctx.id("h_id")?;
    allowed(&ctx, &user, of::HANDOVER, handover).await?;
    let docs: Vec<HandoverDocResponse> = under(&ctx, DOCS, handover).await?;
    let missing: Vec<String> =
        docs.iter().filter(|doc| doc.is_required && !doc.is_delivered).map(|doc| doc.doc_type.clone()).collect();
    Reply::json(&Bundle {
        handover_id: handover,
        delivered_count: docs.iter().filter(|doc| doc.is_delivered).count(),
        required_count: docs.iter().filter(|doc| doc.is_required).count(),
        ready_for_handover: missing.is_empty(),
        missing_required: missing,
        docs,
    })
}

/// Whether the claim was raised within the warranty of its handover: ten years for structure and
/// building services, one for everything else.
pub(crate) fn in_warranty(claim: &WarrantyClaimResponse) -> Result<bool, Stop> {
    let linked = claim.handover_id.is_some();
    let (Some(raised), Some(completed)) = (claim.raised_at.as_deref(), claim.completed_at.as_deref()) else {
        return Ok(false);
    };
    if !linked || raised.is_empty() || completed.is_empty() {
        return Ok(false);
    }
    // Python also reads other spellings of a day, so anything else is left to it.
    let day = |text: &str| {
        let start: String = text.chars().take(10).collect();
        words::day(&start).ok_or(Stop::Forward("a day Python may read differently"))
    };
    let years = if matches!(claim.category.as_str(), "structural" | "mep") { 10 } else { 1 };
    Ok(day(raised)? <= years_after(day(completed)?, years)?)
}

/// The same day that many years on, the 28th where there is no 29th of February.
fn years_after(day: Date, years: i32) -> Result<Date, Stop> {
    let year = day.year() + years;
    Date::from_calendar_date(year, day.month(), day.day())
        .or_else(|_| Date::from_calendar_date(year, Month::February, 28))
        .map_err(|_| Stop::Forward("a warranty that ends after the last year"))
}

async fn get_warranty_claim(ctx: Ctx, user: Principal) -> Outcome {
    let claim = ctx.id("w_id")?;
    allowed(&ctx, &user, of::WARRANTY, claim).await?;
    let mut row: WarrantyClaimResponse = fetch(&ctx, CLAIM, claim).await?;
    row.is_in_warranty = in_warranty(&row)?;
    Reply::json(&row)
}

/// The claims of a buyer, a plot, a development or a project, in this order of precedence.
async fn list_warranty_claims(ctx: Ctx, user: Principal) -> Outcome {
    let buyer = oe_core::ask::id(&ctx, "buyer_id")?;
    let plot = oe_core::ask::id(&ctx, "plot_id")?;
    let development = oe_core::ask::id(&ctx, "development_id")?;
    let project = oe_core::ask::id(&ctx, "project_id")?;
    let status = text(&ctx, "status")?;
    let category = text(&ctx, "category")?;
    let severity = text(&ctx, "severity")?;
    let columns = concat!("SELECT ", warranty_claim_response!(), "FROM oe_property_dev_warranty_claim t");
    let on_plots = concat!(
        "SELECT ",
        warranty_claim_response!(),
        "FROM oe_property_dev_warranty_claim t JOIN oe_property_dev_plot l ON l.id = t.plot_id \
         JOIN oe_property_dev_development d ON d.id = l.development_id"
    );
    let (mut query, limited) = if let Some(buyer) = buyer {
        allowed(&ctx, &user, of::BUYER, buyer).await?;
        (Select::new(columns).only("t.buyer_id =", Some(buyer)), false)
    } else if let Some(plot) = plot {
        allowed(&ctx, &user, of::PLOT, plot).await?;
        (Select::new(columns).only("t.plot_id =", Some(plot)), false)
    } else if let Some(development) = development {
        allowed(&ctx, &user, of::DEVELOPMENT, development).await?;
        let query = Select::new(on_plots)
            .only("l.development_id =", Some(development))
            .only("t.category =", category)
            .only("t.severity =", severity);
        (query, true)
    } else if let Some(project) = project {
        allowed(&ctx, &user, of::PROJECT, project).await?;
        (Select::new(on_plots).only("d.project_id =", Some(project)), true)
    } else {
        return Reply::json(&Vec::<WarrantyClaimResponse>::new());
    };
    query = query.only("t.status =", status);
    let order = "t.created_at DESC, t.id";
    let mut built = query.page(order, if limited { 500 } else { i64::MAX }, 0);
    let mut rows: Vec<WarrantyClaimResponse> = built.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    for row in &mut rows {
        row.is_in_warranty = in_warranty(row)?;
    }
    Reply::json(&rows)
}

async fn list_house_type_catalogue(ctx: Ctx, user: Principal) -> Outcome {
    let project = oe_core::ask::id(&ctx, "project_id")?;
    let country = text(&ctx, "country_code")?;
    if country.is_some_and(|code| !code.is_ascii() || code.len() > 2) {
        return Err(Stop::Forward("a country code Python may refuse"));
    }
    let country = country.filter(|code| !code.is_empty()).map(str::to_ascii_uppercase);
    if let Some(project) = project {
        allowed(&ctx, &user, of::PROJECT, project).await?;
    }
    let rows: Vec<PropertyDevHouseTypeResponse> =
        sqlx::query_as(CATALOGUE).bind(project).bind(country).fetch_all(&ctx.pool).await.map_err(failed)?;
    // An entry of the project replaces the preset of the same country and code.
    let (presets, own): (Vec<_>, Vec<_>) = rows.into_iter().partition(|row| row.project_id.is_none());
    let mut by_key = std::collections::BTreeMap::new();
    for row in presets.into_iter().chain(own) {
        let country = row.country_code.clone().unwrap_or_default();
        by_key.insert((country, row.code.clone()), row);
    }
    Reply::json(&by_key.into_values().collect::<Vec<_>>())
}

async fn get_house_type_catalogue_entry(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("entry_id")?;
    let entry: PropertyDevHouseTypeResponse = fetch(&ctx, CATALOGUE_ENTRY, id).await?;
    if let Some(project) = &entry.project_id {
        allowed(&ctx, &user, of::PROJECT, &project.0).await?;
    }
    Reply::json(&entry)
}

#[cfg(test)]
mod tests {
    use time::Month;

    use super::*;

    #[test]
    fn a_leap_day_ends_on_the_28th() {
        let day = |year, month, day| Date::from_calendar_date(year, month, day).unwrap();
        let after = |from, years| years_after(from, years).ok().unwrap();
        assert_eq!(after(day(2024, Month::February, 29), 1), day(2025, Month::February, 28));
        assert_eq!(after(day(2024, Month::February, 29), 4), day(2028, Month::February, 29));
        assert_eq!(after(day(2026, Month::March, 1), 10), day(2036, Month::March, 1));
    }
}
