//! Removal of a labour rate template that nothing is priced from.

use http::{Method, StatusCode};
use oe_core::{
    Access, Change, Ctx, Events, History, Module, Principal, Refusal, Reply, State, Stop, Written, stored::failed,
};

pub fn declare(module: Module) -> Module {
    let access = Access::NoProject { permission: Some("labor_rates.delete"), reason: "a template belongs to a person" };
    module.write(
        "delete_template",
        Method::DELETE,
        "/api/v1/labor-rates/templates/{template_id}",
        access,
        State::On,
        delete_template,
    )
}

/// Cost items published from the template and assemblies priced with it, among the live ones.
const HELD: &str = "SELECT EXISTS (SELECT 1 FROM oe_costs_item WHERE code LIKE $2 AND is_active) \
                    OR EXISTS (SELECT 1 FROM oe_assemblies_assembly \
                               WHERE metadata->>'labor_rate_template_id' = $1 AND is_active)";

/// The pattern of the codes of the cost items published from a template.
fn published(template: &str) -> String {
    format!("LABOR-RATE-{}-%", template.replace('-', ""))
}

/// The components of the template go with it.
async fn delete_template(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("template_id")?;
    let query = "SELECT owner_id::text FROM oe_labor_rates_template WHERE id = $1 FOR UPDATE";
    let owner: Option<Option<String>> =
        sqlx::query_scalar(query).bind(id).fetch_optional(change.db()).await.map_err(failed)?;
    // Somebody else's template is not told apart from a missing one.
    match owner {
        Some(owner) if user.is_admin() || owner.as_deref() == Some(user.id.as_str()) => {}
        _ => return Err(Refusal::new(StatusCode::NOT_FOUND, "Template not found").into()),
    }
    let held: bool =
        sqlx::query_scalar(HELD).bind(id).bind(published(id)).fetch_one(change.db()).await.map_err(failed)?;
    if held {
        return Err(Stop::Forward("Python counts and words what still uses the template"));
    }
    sqlx::query("DELETE FROM oe_labor_rates_template WHERE id = $1")
        .bind(id)
        .execute(change.db())
        .await
        .map_err(failed)?;
    let history = History::Silent("Python writes no history for this change");
    Ok(change.done(Reply::nothing(), history, Events::Silent("nor does it publish an event")))
}

#[cfg(test)]
mod tests {
    #[test]
    fn published_codes_carry_the_id_without_its_dashes() {
        assert_eq!(super::published("0a1b-2c"), "LABOR-RATE-0a1b2c-%");
    }
}
