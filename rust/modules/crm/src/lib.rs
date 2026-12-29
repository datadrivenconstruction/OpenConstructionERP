//! Customers: accounts, deals, the touches on them, and why deals are won or lost.
//!
//! Lists end their order in the id: equal names or times would else change places between pages.

use oe_core::{Ctx, Module, Outcome, Principal, Reply, Stop, ask::Select, stored::failed};

mod generated;

use generated::{
    AccountResponse, ActivityResponse, ListAccounts, ListActivities, ListOpportunities, OpportunityResponse,
    WinLossReasonResponse, account_response, activity_response, opportunity_response, win_loss_reason_response,
};

#[must_use]
pub fn module() -> Module {
    generated::declare(Module::new("crm"))
}

const ACCOUNTS: &str = concat!("SELECT ", account_response!(), "FROM oe_crm_account t");
const ACCOUNT: &str = concat!("SELECT ", account_response!(), "FROM oe_crm_account t WHERE t.id = $1");
const ACTIVITIES: &str = concat!("SELECT ", activity_response!(), "FROM oe_crm_activity t");
const OPPORTUNITIES: &str = concat!("SELECT ", opportunity_response!(), "FROM oe_crm_opportunity t");
const REASONS: &str =
    concat!("SELECT ", win_loss_reason_response!(), "FROM oe_crm_win_loss_reason t ORDER BY t.code, t.id");

async fn list_accounts(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListAccounts::read(&ctx)?;
    let rows: Vec<AccountResponse> = Select::new(ACCOUNTS)
        .only("t.industry =", asked.industry)
        .only("t.owner_user_id =", asked.owner_user_id)
        .only("t.status =", asked.status)
        .page("t.name, t.id", asked.limit, asked.offset)
        .build_query_as()
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn get_account(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<AccountResponse> =
        sqlx::query_as(ACCOUNT).bind(ctx.id("account_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such account, which Python says in the user's language"))?)
}

async fn list_activities(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListActivities::read(&ctx)?;
    let rows: Vec<ActivityResponse> = Select::new(ACTIVITIES)
        .only("t.owner_user_id =", asked.owner_user_id)
        .only("t.opportunity_id =", asked.opportunity_id)
        .only("t.account_id =", asked.account_id)
        .only("t.lead_id =", asked.lead_id)
        .only("t.kind =", asked.kind)
        .only("t.due_at <=", asked.due_before)
        .page("t.created_at DESC, t.id", asked.limit, asked.offset)
        .build_query_as()
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn list_opportunities(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ListOpportunities::read(&ctx)?;
    let rows: Vec<OpportunityResponse> = Select::new(OPPORTUNITIES)
        .only("t.owner_user_id =", asked.owner_user_id)
        .only("t.stage_id =", asked.stage_id)
        .only("t.status =", asked.status)
        .only("t.account_id =", asked.account_id)
        .page("t.created_at DESC, t.id", asked.limit, asked.offset)
        .build_query_as()
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&rows)
}

async fn list_reasons(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<WinLossReasonResponse> = sqlx::query_as(REASONS).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}
