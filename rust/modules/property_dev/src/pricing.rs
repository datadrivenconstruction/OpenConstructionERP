//! Price matrices, price lists and the rules that hang off a list.

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask, text};
use serde::Serialize;
use time::OffsetDateTime;

use crate::{READ, allowed, below, listed, of, one, record, records::*, registers::all, under};

pub(crate) const MATRIX: &str = all!(price_matrix_response, "oe_property_dev_price_matrix", "WHERE t.id = $1");
const MATRICES: &str = all!(
    price_matrix_response,
    "oe_property_dev_price_matrix",
    "WHERE t.development_id = $1 ORDER BY t.effective_from DESC, t.version DESC, t.id"
);
const LISTS: &str = all!(
    price_list_response,
    "oe_property_dev_price_list",
    "WHERE t.development_id = $1 ORDER BY t.created_at DESC, t.id"
);
pub(crate) const RULES: &str = all!(
    pricing_rule_response,
    "oe_property_dev_pricing_rule",
    "WHERE t.price_list_id = $1 ORDER BY t.priority, t.name, t.id"
);

pub fn declare(module: Module) -> Module {
    module
        .get(
            "list_price_matrices",
            "/api/v1/property-dev/price-matrices/",
            Access::Permission(READ),
            State::On,
            |c, u| listed::<PriceMatrixResponse>(c, u, "development_id", of::DEVELOPMENT, MATRICES),
        )
        .get("get_price_matrix", "/api/v1/property-dev/price-matrices/{matrix_id}", record(READ), State::On, |c, u| {
            one::<PriceMatrixResponse>(c, u, "matrix_id", of::PRICE_MATRIX, MATRIX)
        })
        .get(
            "list_price_lists",
            "/api/v1/property-dev/developments/{dev_id}/price-lists/",
            record(READ),
            State::On,
            |c, u| below::<PriceListResponse>(c, u, "dev_id", of::DEVELOPMENT, LISTS),
        )
        .get(
            "list_pricing_rules",
            "/api/v1/property-dev/price-lists/{price_list_id}/rules/",
            record(READ),
            State::On,
            |c, u| below::<PricingRuleResponse>(c, u, "price_list_id", of::PRICE_LIST, RULES),
        )
        .get(
            "effective_pricing_rules",
            "/api/v1/property-dev/price-lists/{price_list_id}/rules/effective/",
            record(READ),
            State::On,
            effective_rules,
        )
}

#[derive(Serialize)]
struct Effective<'a> {
    price_list_id: &'a str,
    on_date: String,
    rules: Vec<PricingRuleResponse>,
}

/// The active rules that hold on a day and still have uses left.
async fn effective_rules(ctx: Ctx, user: Principal) -> Outcome {
    let list = ctx.id("price_list_id")?;
    let asked = ask::day(&ctx, "date")?;
    allowed(&ctx, &user, of::PRICE_LIST, list).await?;
    let on = asked.unwrap_or_else(|| OffsetDateTime::now_utc().date());
    let mut rules = Vec::new();
    for rule in under::<PricingRuleResponse>(&ctx, RULES, list).await? {
        if !rule.active || rule.max_uses.is_some_and(|most| rule.times_used >= most) {
            continue;
        }
        // Python also reads other spellings of a day, so anything else is left to it.
        let day = |value: Option<&str>| match value.filter(|value| !value.is_empty()) {
            None => Ok(None),
            Some(value) => {
                let start: String = value.chars().take(10).collect();
                text::day(&start).map(Some).ok_or(Stop::Forward("a day Python may read differently"))
            }
        };
        let starts = day(Some(rule.effective_from.as_str()))?;
        let ends = day(rule.effective_to.as_deref())?;
        if starts.is_some_and(|starts| starts > on) || ends.is_some_and(|ends| ends < on) {
            continue;
        }
        rules.push(rule);
    }
    Reply::json(&Effective { price_list_id: list, on_date: on.to_string(), rules })
}
