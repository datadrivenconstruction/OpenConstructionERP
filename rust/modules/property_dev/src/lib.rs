//! Property development: the registers from a development down to its plots, buyers, contracts,
//! instalments, handovers, warranty claims, brokers, escrow and price lists, and the screens that
//! add them up.
//!
//! Only the owner of the project and the members of its teams are answered here. Every other
//! request goes to Python, which words the refusal.

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, Stop, ask, stored::failed};
use serde::Serialize;
use sqlx::{FromRow, postgres::PgRow};

/// Whether the user in the given parameter owns the project `p` or belongs to it, through a team
/// or through the company it is filed under.
macro_rules! mine {
    ($user:literal) => {
        concat!(
            "(p.owner_id = ",
            $user,
            " OR EXISTS (SELECT 1 FROM oe_teams_membership m JOIN oe_teams_team g ON g.id = m.team_id \
             WHERE g.project_id = p.id AND m.user_id = ",
            $user,
            ") OR EXISTS (SELECT 1 FROM oe_legal_entities_member c WHERE c.user_id = ",
            $user,
            " AND c.legal_entity_id = COALESCE(p.legal_entity_id, \
             (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1))))"
        )
    };
}

mod boards;
mod brokers;
mod common;
mod journey;
mod money;
mod offers;
mod pricing;
mod records;
mod registers;
mod revenue;
mod sales;
mod screens;
mod write_choices;
mod write_claims;
mod write_contracts;
mod write_events;
mod write_funnel;
mod write_handover;
mod write_house;
mod write_inventory;
mod write_ledger;
mod write_people;
mod write_sales;

/// Whether the record `$1`, which hangs off a record of a development, is of a project of the
/// user `$2`.
macro_rules! through {
    ($table:literal, $parent:literal, $key:literal) => {
        concat!(
            "SELECT EXISTS (SELECT 1 FROM ",
            $table,
            " x JOIN ",
            $parent,
            " h ON h.id = x.",
            $key,
            " JOIN oe_property_dev_development d ON d.id = h.development_id \
             JOIN oe_projects_project p ON p.id = d.project_id WHERE x.id = $1 AND ",
            mine!("$2"),
            ")"
        )
    };
}

/// Who a record belongs to, for each kind of record a request can name.
mod of {
    macro_rules! direct {
        ($table:literal) => {
            concat!(
                "SELECT EXISTS (SELECT 1 FROM ",
                $table,
                " x JOIN oe_property_dev_development d ON d.id = x.development_id \
                 JOIN oe_projects_project p ON p.id = d.project_id WHERE x.id = $1 AND ",
                mine!("$2"),
                ")"
            )
        };
    }

    /// A record of a plot, reached by the given joins up to the plot `l`.
    macro_rules! on_a_plot {
        ($from:literal) => {
            concat!(
                "SELECT EXISTS (SELECT 1 FROM ",
                $from,
                " JOIN oe_property_dev_development d ON d.id = l.development_id \
                 JOIN oe_projects_project p ON p.id = d.project_id WHERE x.id = $1 AND ",
                mine!("$2"),
                ")"
            )
        };
    }

    pub const PROJECT: &str =
        concat!("SELECT EXISTS (SELECT 1 FROM oe_projects_project p WHERE p.id = $1 AND ", mine!("$2"), ")");
    pub const DEVELOPMENT: &str = concat!(
        "SELECT EXISTS (SELECT 1 FROM oe_property_dev_development x \
         JOIN oe_projects_project p ON p.id = x.project_id WHERE x.id = $1 AND ",
        mine!("$2"),
        ")"
    );
    pub const PLOT: &str = direct!("oe_property_dev_plot");
    pub const HOUSE_TYPE: &str = direct!("oe_property_dev_house_type");
    pub const OPTION_GROUP: &str = direct!("oe_property_dev_buyer_option_group");
    pub const BUYER: &str = direct!("oe_property_dev_buyer");
    pub const PHASE: &str = direct!("oe_property_dev_phase");
    pub const LEAD: &str = direct!("oe_property_dev_lead");
    pub const ESCROW_ACCOUNT: &str = direct!("oe_property_dev_escrow_account");
    pub const PRICE_MATRIX: &str = direct!("oe_property_dev_price_matrix");
    pub const PRICE_LIST: &str = direct!("oe_property_dev_price_list");
    pub const PRICING_RULE: &str =
        through!("oe_property_dev_pricing_rule", "oe_property_dev_price_list", "price_list_id");
    pub const VARIANT: &str =
        through!("oe_property_dev_house_type_variant", "oe_property_dev_house_type", "house_type_id");
    pub const OPTION: &str = through!("oe_property_dev_buyer_option", "oe_property_dev_buyer_option_group", "group_id");
    pub const SELECTION: &str = through!("oe_property_dev_buyer_selection", "oe_property_dev_buyer", "buyer_id");
    pub const BLOCK: &str = through!("oe_property_dev_block", "oe_property_dev_phase", "phase_id");
    pub const ESCROW_TRANSACTION: &str =
        through!("oe_property_dev_escrow_transaction", "oe_property_dev_escrow_account", "escrow_account_id");
    pub const RESERVATION: &str =
        on_a_plot!("oe_property_dev_reservation x JOIN oe_property_dev_plot l ON l.id = x.plot_id");
    pub const CONTRACT: &str =
        on_a_plot!("oe_property_dev_sales_contract x JOIN oe_property_dev_plot l ON l.id = x.plot_id");
    pub const HANDOVER: &str = on_a_plot!("oe_property_dev_handover x JOIN oe_property_dev_plot l ON l.id = x.plot_id");
    pub const WARRANTY: &str =
        on_a_plot!("oe_property_dev_warranty_claim x JOIN oe_property_dev_plot l ON l.id = x.plot_id");
    pub const SCHEDULE: &str = on_a_plot!(
        "oe_property_dev_payment_schedule x JOIN oe_property_dev_sales_contract s ON s.id = x.sales_contract_id \
         JOIN oe_property_dev_plot l ON l.id = s.plot_id"
    );
    pub const INSTALMENT: &str = on_a_plot!(
        "oe_property_dev_instalment x JOIN oe_property_dev_payment_schedule i ON i.id = x.schedule_id \
         JOIN oe_property_dev_sales_contract s ON s.id = i.sales_contract_id \
         JOIN oe_property_dev_plot l ON l.id = s.plot_id"
    );
    pub const CONTRACT_PARTY: &str = on_a_plot!(
        "oe_property_dev_contract_party x JOIN oe_property_dev_sales_contract s ON s.id = x.sales_contract_id \
         JOIN oe_property_dev_plot l ON l.id = s.plot_id"
    );
    pub const HANDOVER_DOC: &str = on_a_plot!(
        "oe_property_dev_handover_doc x JOIN oe_property_dev_handover i ON i.id = x.handover_id \
         JOIN oe_property_dev_plot l ON l.id = i.plot_id"
    );
    pub const SNAG: &str = on_a_plot!(
        "oe_property_dev_snag x JOIN oe_property_dev_handover i ON i.id = x.handover_id \
         JOIN oe_property_dev_plot l ON l.id = i.plot_id"
    );
}

/// Go on only when the check says yes. A record that is not there and one of another project are
/// both Python's to refuse.
async fn allowed(ctx: &Ctx, user: &Principal, check: &'static str, id: &str) -> Result<(), Stop> {
    let yes: bool = sqlx::query_scalar(check).bind(id).bind(&user.id).fetch_one(&ctx.pool).await?;
    if yes { Ok(()) } else { Err(Stop::Forward("Python words this refusal")) }
}

/// The record `$1`, which Python answers when it is not on file.
async fn fetch<T>(ctx: &Ctx, sql: &'static str, id: &str) -> Result<T, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Send + Unpin,
{
    let row: Option<T> = sqlx::query_as(sql).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    row.ok_or(Stop::Forward("no such record, which Python says"))
}

/// The records under `$1`.
async fn under<T>(ctx: &Ctx, sql: &'static str, id: &str) -> Result<Vec<T>, Stop>
where
    T: for<'r> FromRow<'r, PgRow> + Serialize + Send + Unpin,
{
    sqlx::query_as(sql).bind(id).fetch_all(&ctx.pool).await.map_err(failed)
}

const READ: &str = "property_dev.read";

/// A route with an id in its path.
const fn record(permission: &'static str) -> Access {
    Access::NoProject { permission: Some(permission), reason: "the handler checks the project of the record" }
}

/// A route whose body names the project.
const fn named(permission: &'static str) -> Access {
    Access::NoProject { permission: Some(permission), reason: "the handler checks the project the body names" }
}

/// The id in the query that says whose records are wanted.
fn wanted<'a>(ctx: &'a Ctx, name: &str) -> Result<&'a str, Stop> {
    ask::required(ask::id(ctx, name)?)
}

/// `GET` of one record, named by the path.
async fn one<T>(ctx: Ctx, user: Principal, name: &'static str, check: &'static str, sql: &'static str) -> Outcome
where
    T: for<'r> FromRow<'r, PgRow> + Serialize + Send + Unpin,
{
    let id = ctx.id(name)?;
    allowed(&ctx, &user, check, id).await?;
    Reply::json(&fetch::<T>(&ctx, sql, id).await?)
}

/// The list of what belongs to the record named in the path.
async fn below<T>(ctx: Ctx, user: Principal, name: &'static str, check: &'static str, sql: &'static str) -> Outcome
where
    T: for<'r> FromRow<'r, PgRow> + Serialize + Send + Unpin,
{
    let id = ctx.id(name)?;
    allowed(&ctx, &user, check, id).await?;
    Reply::json(&under::<T>(&ctx, sql, id).await?)
}

/// The list of what belongs to the record named in the query.
async fn listed<T>(ctx: Ctx, user: Principal, name: &'static str, check: &'static str, sql: &'static str) -> Outcome
where
    T: for<'r> FromRow<'r, PgRow> + Serialize + Send + Unpin,
{
    let id = wanted(&ctx, name)?;
    allowed(&ctx, &user, check, id).await?;
    Reply::json(&under::<T>(&ctx, sql, id).await?)
}

/// A text of the query that Python filters by when it is there, an empty one too.
fn text<'a>(ctx: &'a Ctx, name: &str) -> Result<Option<&'a str>, Stop> {
    match ctx.query(name) {
        Some(value) if value.contains('\0') => Err(Stop::Forward("a text the database refuses")),
        value => Ok(value),
    }
}

#[must_use]
pub fn module() -> Module {
    let module = Module::new("property_dev")
        .shipped("list_jurisdictions", "/api/v1/property-dev/jurisdictions", Access::Permission("property_dev.read"))
        .shipped(
            "list_payment_schedule_templates",
            "/api/v1/property-dev/payment-schedule-templates/",
            Access::Permission("property_dev.read"),
        );
    let module = screens::declare(pricing::declare(money::declare(registers::declare(module))));
    let module = boards::declare(offers::declare(revenue::declare(sales::declare(journey::declare(module)))));
    let module = write_inventory::declare(brokers::declare(module));
    let module = write_house::declare(write_people::declare(write_choices::declare(module)));
    let module = write_ledger::declare(write_contracts::declare(module));
    write_funnel::declare(write_sales::declare(write_events::declare(write_claims::declare(write_handover::declare(
        module,
    )))))
}
