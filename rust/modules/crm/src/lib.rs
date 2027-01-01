//! Customers: accounts, deals, the touches on them, and why deals are won or lost.
//!
//! Lists end their order in the id: equal names or times would else change places between pages.

use http::Method;
use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop,
    ask::Select,
    moment,
    stored::{Id, failed},
};
use serde::Serialize;

mod accounts;
mod deals;
mod generated;
mod leads;
mod pipeline;
mod samples;
mod views;
mod write;

use accounts::{account_contacts, account_tree};

use generated::{
    AccountResponse, ActivityResponse, ListAccounts, ListActivities, ListOpportunities, OpportunityResponse,
    WinLossReasonResponse, account_response, activity_response, opportunity_response, win_loss_reason_response,
};

#[must_use]
pub fn module() -> Module {
    let record = Access::NoProject { permission: Some("crm.read"), reason: "the record belongs to no project" };
    let all = Access::Permission("crm.read");
    pipeline::routes(write::routes(generated::declare(Module::new("crm"))))
        .get("get_activity", "/api/v1/crm/activities/{activity_id}", record, State::On, get_activity)
        .get("get_opportunity", "/api/v1/crm/opportunities/{opportunity_id}", record, State::On, get_opportunity)
        .get(
            "opportunity_history",
            "/api/v1/crm/opportunities/{opportunity_id}/history",
            record,
            State::On,
            opportunity_history,
        )
        .get("list_account_contacts", "/api/v1/crm/accounts/{account_id}/contacts", record, State::On, account_contacts)
        .get("account_tree", "/api/v1/crm/accounts/tree", all, State::On, account_tree)
        .get("list_leads", "/api/v1/crm/leads/", all, State::On, leads::list)
        .get("get_lead", "/api/v1/crm/leads/{lead_id}", record, State::On, leads::one)
        .get("list_stages", "/api/v1/crm/pipeline-stages/", all, State::On, views::stages)
        .get("pipeline_kanban", "/api/v1/crm/pipeline/kanban", all, State::On, views::kanban)
        .get("pipeline_metrics", "/api/v1/crm/pipeline/metrics", all, State::On, views::metrics)
        .get("stage_weighted_forecast", "/api/v1/crm/pipeline/stage-forecast", all, State::On, views::stage_forecast)
        .get("win_loss_analytics", "/api/v1/crm/analytics/win-loss", all, State::On, views::win_loss)
        .get("crm_dashboard", "/api/v1/crm/dashboard", all, State::On, views::dashboard)
        .get("revenue_by_month", "/api/v1/crm/opportunities/revenue-by-month", all, State::On, views::revenue_by_month)
        .get("activity_timeline", "/api/v1/crm/activities/timeline", all, State::On, views::timeline)
        .get("activity_summary", "/api/v1/crm/activities/summary", all, State::On, views::summary)
        .get(
            "get_forecast",
            "/api/v1/crm/forecasts/{period}",
            Access::NoProject { permission: Some("crm.read"), reason: "a forecast belongs to no project" },
            State::On,
            deals::forecast,
        )
        .get("count_sample_accounts", "/api/v1/crm/accounts/samples/", Access::Admin, State::On, samples::count)
        .write_body(
            "win_opportunity",
            Method::POST,
            "/api/v1/crm/opportunities/{opportunity_id}/win",
            Access::NoProject {
                permission: Some("crm.win_opportunity"),
                reason: "a deal belongs to a customer, and its project is only named",
            },
            State::On,
            deals::win,
        )
}

const ACCOUNTS: &str = concat!("SELECT ", account_response!(), "FROM oe_crm_account t");
const ACCOUNT: &str = concat!("SELECT ", account_response!(), "FROM oe_crm_account t WHERE t.id = $1");
const ACTIVITIES: &str = concat!("SELECT ", activity_response!(), "FROM oe_crm_activity t");
const OPPORTUNITIES: &str = concat!("SELECT ", opportunity_response!(), "FROM oe_crm_opportunity t");
const ACTIVITY: &str = concat!("SELECT ", activity_response!(), "FROM oe_crm_activity t WHERE t.id = $1");
const OPPORTUNITY: &str = concat!("SELECT ", opportunity_response!(), "FROM oe_crm_opportunity t WHERE t.id = $1");
const HISTORY: &str = concat!(
    "SELECT t.id, t.opportunity_id, t.from_stage_id, t.to_stage_id, t.changed_at, t.changed_by, \
     t.duration_in_previous_seconds, ",
    moment!("t.created_at"),
    " AS created_at FROM oe_crm_opportunity_stage_history t WHERE t.opportunity_id = $1 ORDER BY t.created_at"
);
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

#[derive(Serialize, sqlx::FromRow)]
struct StageChange {
    id: Id,
    opportunity_id: Id,
    from_stage_id: Option<Id>,
    to_stage_id: Id,
    changed_at: Option<String>,
    changed_by: Option<Id>,
    duration_in_previous_seconds: Option<i32>,
    created_at: String,
}

async fn get_activity(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<ActivityResponse> =
        sqlx::query_as(ACTIVITY).bind(ctx.id("activity_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such activity"))?)
}

async fn get_opportunity(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<OpportunityResponse> =
        sqlx::query_as(OPPORTUNITY).bind(ctx.id("opportunity_id")?).fetch_optional(&ctx.pool).await.map_err(failed)?;
    Reply::json(&row.ok_or(Stop::Forward("no such deal"))?)
}

async fn opportunity_history(ctx: Ctx, _: Principal) -> Outcome {
    let rows: Vec<StageChange> =
        sqlx::query_as(HISTORY).bind(ctx.id("opportunity_id")?).fetch_all(&ctx.pool).await.map_err(failed)?;
    Reply::json(&rows)
}
