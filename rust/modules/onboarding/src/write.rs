//! The state of several jobs at once: a POST that changes nothing.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Written, body::list,
    text::is_id,
};
use serde_json::Value;

use crate::{Jobs, Row, job};

pub(crate) fn routes(module: Module) -> Module {
    let path = "/api/v1/onboarding/status";
    module.write_body("job_status", Method::POST, path, Access::SignedIn, State::On, status)
}

struct Asked(Vec<String>);

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let text = |value: &Value| value.as_str().map(str::to_owned);
        let ids = fields.get("ids", list(0, 2000, text))?.or(Vec::new())?;
        // `uuid.UUID` also reads other spellings of an id; Python sorts those out itself.
        if !ids.iter().all(|id| is_id(id)) {
            return Err(Stop::Forward("an id in another spelling"));
        }
        Ok(Self(ids))
    }
}

async fn status(_: Ctx, user: Principal, asked: Asked, mut change: Change) -> Result<Written, Stop> {
    let rows: Vec<Row> = sqlx::query_as(owned!("AND j.id::text = ANY(SELECT lower(unnest($2::text[])))"))
        .bind(&user.id)
        .bind(&asked.0)
        .fetch_all(change.db())
        .await?;
    let reply = Reply::json(&Jobs { jobs: rows.into_iter().map(job).collect::<Result<_, _>>()? })?;
    let history = History::Silent("nothing changes");
    Ok(change.done(reply, history, Events::Silent("nothing changes")))
}
