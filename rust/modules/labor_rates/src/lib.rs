//! Labour rates: the templates of a user with the rate they add up to, and one crew.
mod write_more;

mod compute;
mod write;

use std::collections::HashMap;

use http::{Method, StatusCode};
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Refusal, Reply, State, Stop, moment,
    num::{Num, Plain},
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;

include!(concat!(env!("OUT_DIR"), "/minor_units.rs"));

const READ: &str = "labor_rates.read";

#[must_use]
pub fn module() -> Module {
    let owned = Access::NoProject { permission: Some(READ), reason: "only the rows of the user are read" };
    write_more::declare(Module::new("labor_rates"))
        .write_body(
            "compute_rate",
            Method::POST,
            "/api/v1/labor-rates/compute",
            Access::NoProject { permission: Some(READ), reason: "nothing is read or kept" },
            State::On,
            compute::compute,
        )
        .get("list_templates", "/api/v1/labor-rates/templates/", Access::Permission(READ), State::On, list_templates)
        .get("get_template", "/api/v1/labor-rates/templates/{template_id}", owned, State::On, get_template)
        .get("get_crew", "/api/v1/labor-rates/crews/{crew_id}", owned, State::On, get_crew)
        .write(
            "delete_crew",
            Method::DELETE,
            "/api/v1/labor-rates/crews/{crew_id}",
            Access::NoProject { permission: Some("labor_rates.delete"), reason: "only the rows of the user go" },
            State::On,
            write::delete_crew,
        )
}

fn places(currency: &str) -> u32 {
    listed(&py_strip(currency).to_uppercase())
}

fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored rate that is no number"))
}

#[derive(sqlx::FromRow)]
struct ComponentRow {
    id: Id,
    template_id: Id,
    label: String,
    kind: String,
    value: String,
    sort_order: i32,
}

#[derive(Serialize)]
struct Component {
    id: Id,
    template_id: Id,
    label: String,
    kind: String,
    value: Plain,
    sort_order: i32,
}

#[derive(sqlx::FromRow)]
struct TemplateRow {
    id: Id,
    owner_id: Option<Id>,
    name: String,
    base_wage: String,
    currency: String,
    description: String,
    created: String,
    updated: String,
}

#[derive(Serialize)]
struct Template {
    id: Id,
    owner_id: Option<Id>,
    name: String,
    base_wage: Plain,
    currency: String,
    description: String,
    components: Vec<Component>,
    all_in_rate: Plain,
    created_at: String,
    updated_at: String,
    /// Only a write reports findings.
    warnings: [(); 0],
}

/// The wage with every on-cost, each rounded to the decimals of the currency.
fn all_in_rate(wage: Num, components: &[Component], places: u32) -> Result<Num, Stop> {
    let base = wage.round(places)?;
    let mut sum = base;
    for component in components {
        let value = component.value.0;
        let amount = match component.kind.as_str() {
            "percentage" => base.times(value)?.over(Num::HUNDRED)?,
            "fixed" => value,
            _ => return Err(Stop::Forward("an on-cost of another kind")),
        };
        sum = sum.plus(amount.round(places)?)?;
    }
    sum.round(places)
}

fn template(row: TemplateRow, components: Vec<Component>) -> Result<Template, Stop> {
    let wage = number(&row.base_wage)?;
    Ok(Template {
        all_in_rate: Plain(all_in_rate(wage, &components, places(&row.currency))?),
        id: row.id,
        owner_id: row.owner_id,
        name: row.name,
        base_wage: Plain(wage),
        currency: row.currency,
        description: row.description,
        components,
        created_at: row.created,
        updated_at: row.updated,
        warnings: [],
    })
}

/// Everything for an administrator, else the rows of the user.
macro_rules! owned {
    () => {
        "($2::bool OR t.owner_id = $1)"
    };
}
macro_rules! templates {
    () => {
        concat!(
            "SELECT t.id, t.owner_id, t.name, t.base_wage::text AS base_wage, t.currency, t.description, ",
            moment!("t.created_at"),
            " AS created, ",
            moment!("t.updated_at"),
            " AS updated FROM oe_labor_rates_template t WHERE ",
            owned!()
        )
    };
}

const LIST: &str = concat!(templates!(), " ORDER BY t.created_at DESC, t.ctid");
const ONE: &str = concat!(templates!(), " AND t.id = $3");
const COMPONENTS: &str = "SELECT c.id, c.template_id, c.label, c.kind, c.value::text AS value, c.sort_order \
     FROM oe_labor_rates_oncost c WHERE c.template_id = ANY($1) ORDER BY c.sort_order, c.ctid";

/// The components of the templates, in their order.
async fn components(ctx: &Ctx, templates: &[TemplateRow]) -> Result<HashMap<String, Vec<Component>>, Stop> {
    let ids: Vec<&str> = templates.iter().map(|template| template.id.0.as_str()).collect();
    let rows: Vec<ComponentRow> = sqlx::query_as(COMPONENTS).bind(ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut by_template: HashMap<String, Vec<Component>> = HashMap::new();
    for row in rows {
        by_template.entry(row.template_id.0.clone()).or_default().push(Component {
            value: Plain(number(&row.value)?),
            id: row.id,
            template_id: row.template_id,
            label: row.label,
            kind: row.kind,
            sort_order: row.sort_order,
        });
    }
    Ok(by_template)
}

async fn list_templates(ctx: Ctx, user: Principal) -> Outcome {
    let rows: Vec<TemplateRow> =
        sqlx::query_as(LIST).bind(&user.id).bind(user.is_admin()).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut components = components(&ctx, &rows).await?;
    let one = |row: TemplateRow| {
        let own = components.remove(&row.id.0).unwrap_or_default();
        template(row, own)
    };
    Reply::json(&rows.into_iter().map(one).collect::<Result<Vec<_>, _>>()?)
}

async fn get_template(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<TemplateRow> = sqlx::query_as(ONE)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(ctx.id("template_id")?)
        .fetch_optional(&ctx.pool)
        .await
        .map_err(failed)?;
    let row = row.ok_or_else(|| Refusal::new(StatusCode::NOT_FOUND, "Template not found"))?;
    let rows = [row];
    let own = components(&ctx, &rows).await?.into_values().next().unwrap_or_default();
    let [row] = rows;
    Reply::json(&template(row, own)?)
}

#[derive(sqlx::FromRow)]
struct MemberRow {
    id: Id,
    crew_id: Id,
    trade: String,
    count: i32,
    all_in_rate: String,
    currency: String,
    sort_order: i32,
    created: String,
    updated: String,
}

#[derive(Serialize)]
struct Member {
    id: Id,
    crew_id: Id,
    trade: String,
    count: i32,
    all_in_rate: Plain,
    currency: String,
    sort_order: i32,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
struct Crew<'a> {
    crew_id: &'a str,
    currency: String,
    headcount: u64,
    total_cost_per_hour: Plain,
    blended_hourly_rate: Plain,
    members: Vec<Member>,
    warnings: [(); 0],
}

const MEMBERS: &str = concat!(
    "SELECT t.id, t.crew_id, t.trade, t.count, t.all_in_rate::text AS all_in_rate, t.currency, t.sort_order, ",
    moment!("t.created_at"),
    " AS created, ",
    moment!("t.updated_at"),
    " AS updated FROM oe_labor_rates_crew_member t WHERE ",
    owned!(),
    " AND t.crew_id = $3 ORDER BY t.sort_order, t.ctid"
);

/// Headcount, cost per hour and the mean rate of a head.
fn blend(members: &[Member], places: u32) -> Result<(u64, Num, Num), Stop> {
    let (mut heads, mut total) = (0, Num::ZERO);
    for member in members {
        let count = u64::try_from(member.count).unwrap_or(0);
        total = total.plus(member.all_in_rate.0.round(places)?.times(Num::new(count.into(), 0))?.round(places)?)?;
        heads += count;
    }
    let total = total.round(places)?;
    // Without heads Python answers with two decimals in every currency.
    let blended = if heads == 0 { Num::new(0, 2) } else { total.over(Num::new(heads.into(), 0))?.round(places)? };
    Ok((heads, total, blended))
}

async fn get_crew(ctx: Ctx, user: Principal) -> Outcome {
    let crew_id = ctx.id("crew_id")?;
    let rows: Vec<MemberRow> = sqlx::query_as(MEMBERS)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(crew_id)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let member = |row: MemberRow| {
        Ok(Member {
            all_in_rate: Plain(number(&row.all_in_rate)?),
            id: row.id,
            crew_id: row.crew_id,
            trade: row.trade,
            count: row.count,
            currency: row.currency,
            sort_order: row.sort_order,
            created_at: row.created,
            updated_at: row.updated,
        })
    };
    let members = rows.into_iter().map(member).collect::<Result<Vec<_>, Stop>>()?;
    let currency = members.iter().map(|member| &member.currency).find(|text| !text.is_empty());
    let currency = currency.cloned().unwrap_or_default();
    let (headcount, total, blended) = blend(&members, places(&currency))?;
    Reply::json(&Crew {
        crew_id,
        currency,
        headcount,
        total_cost_per_hour: Plain(total),
        blended_hourly_rate: Plain(blended),
        members,
        warnings: [],
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn component(kind: &str, value: &str) -> Component {
        Component {
            id: Id::default(),
            template_id: Id::default(),
            label: String::new(),
            kind: kind.into(),
            value: Plain(number(value).unwrap()),
            sort_order: 0,
        }
    }

    #[test]
    fn a_rate_adds_up() {
        let parts = [component("percentage", "33.3330"), component("fixed", "1.0050")];
        let rate = |wage, places| all_in_rate(number(wage).unwrap(), &parts, places).unwrap().to_string();
        assert_eq!(rate("20.0050", 2), "27.69");
        assert_eq!(rate("2000.5000", 0), "2669");
        assert!(all_in_rate(Num::ZERO, &[component("other", "1")], 2).is_err());
    }

    #[test]
    fn a_crew_without_heads() {
        let (heads, total, blended) = blend(&[], 0).unwrap();
        assert_eq!((heads, total.to_string(), blended.to_string()), (0, "0".into(), "0.00".into()));
    }
}
