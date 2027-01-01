//! Deleting a draft request for quotation that has no mirror. Every refusal is left to Python to
//! word, and so is a line: after any change of one Python copies the request into `bid_management`.

use http::{HeaderName, HeaderValue, Method, header::LINK};
use oe_core::{Access, Change, Ctx, Events, History, Module, Principal, Reply, Rule, State, Stop, Written, projects};

const SILENT: (History, Events) = (History::Silent("Python keeps none"), Events::Silent("and publishes no event"));
const REASON: &str = "the handler checks the project of the request";

#[must_use]
pub fn module() -> Module {
    Module::new("rfq_bidding").write(
        "delete_rfq",
        Method::DELETE,
        "/api/v1/rfq-bidding/{rfq_id}",
        Access::NoProject { permission: Some("rfq.delete"), reason: REASON },
        State::On,
        delete_rfq,
    )
}

/// `deprecation_headers`: this route is an old name of the one in `Link`.
fn deprecated(id: &str) -> Result<[(HeaderName, HeaderValue); 3], Stop> {
    let link = format!("</api/v1/bid-management/tenders/rfq/{id}>; rel=\"successor-version\"");
    Ok([
        (HeaderName::from_static("deprecation"), HeaderValue::from_static("@1795132800")),
        (HeaderName::from_static("sunset"), HeaderValue::from_static("Thu, 18 Feb 2027 00:00:00 GMT")),
        (LINK, HeaderValue::try_from(link).map_err(|_| Stop::Forward("an id that fits no header"))?),
    ])
}

/// The id of the request in the path, locked, if the user may open its project and it is a draft.
async fn draft<'c>(ctx: &'c Ctx, user: &Principal, change: &mut Change) -> Result<&'c str, Stop> {
    let id = ctx.id("rfq_id")?;
    let row: Option<(String, String)> =
        sqlx::query_as("SELECT project_id, status FROM oe_rfq_rfq WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, status) = row.ok_or(Stop::Forward("no such request"))?;
    projects::check(&ctx.pool, &project, user, Rule::Shared).await?;
    if status == "draft" { Ok(id) } else { Err(Stop::Forward("a request that has gone out")) }
}

async fn delete_rfq(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = draft(&ctx, &user, &mut change).await?;
    let mirrored: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_tender_legacy_map WHERE source_table = 'oe_rfq_rfq' AND source_id = $1)",
    )
    .bind(id)
    .fetch_one(change.db())
    .await?;
    if mirrored {
        return Err(Stop::Forward("Python removes the mirror of the request with it"));
    }
    // Its lines, bids and award go with it, by their foreign keys.
    sqlx::query("DELETE FROM oe_rfq_rfq WHERE id = $1").bind(id).execute(change.db()).await?;
    let mut reply = Reply::nothing();
    reply.headers.extend(deprecated(id)?);
    Ok(change.done(reply, SILENT.0, SILENT.1))
}
