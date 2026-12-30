//! Document assistant: the answers a user has saved in a project.

use oe_core::{Ctx, Module, Outcome, Principal, Reply, stored::failed};

mod generated;

use generated::{ListSaved, SavedAnswerListResponse, SavedAnswerOut, saved_answer_out};

#[must_use]
pub fn module() -> Module {
    generated::declare(Module::new("doc_assistant"))
}

const SAVED: &str = concat!(
    "SELECT ",
    saved_answer_out!(),
    "FROM oe_doc_assistant_answer t WHERE t.project_id = $1 AND t.user_id = $2 \
     ORDER BY t.created_at DESC, t.id LIMIT $3 OFFSET $4"
);
const SAVED_COUNT: &str = "SELECT count(*) FROM oe_doc_assistant_answer t WHERE t.project_id = $1 AND t.user_id = $2";

async fn list_saved(ctx: Ctx, user: Principal) -> Outcome {
    let asked = ListSaved::read(&ctx)?;
    let project = ctx.project()?;
    let total: i64 = sqlx::query_scalar(SAVED_COUNT).bind(project).bind(&user.id).fetch_one(&ctx.pool).await?;
    let items: Vec<SavedAnswerOut> = sqlx::query_as(SAVED)
        .bind(project)
        .bind(&user.id)
        .bind(asked.limit)
        .bind(asked.offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    Reply::json(&SavedAnswerListResponse { items, total, offset: asked.offset, limit: asked.limit })
}
