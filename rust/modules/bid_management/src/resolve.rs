//! Where an old tendering or request id lives now.

use oe_core::{Ctx, Outcome, Principal, Reply, Rule, Stop, ask, projects, stored::Id};
use serde::Serialize;
use sqlx::FromRow;

use crate::asked;

/// The copies of old records carry `legacy_source`; this lookup is the one that has to see them.
const PACKAGE: &str = "\
    SELECT p.id AS package_id, p.project_id, COALESCE(NULLIF(p.legacy_source, ''), 'native') AS source \
      FROM oe_tender_legacy_map m JOIN oe_bid_management_package p ON p.id = m.target_id \
     WHERE m.source_table = $1 AND m.source_id = $2";

pub(crate) struct Asked<'a> {
    table: &'a str,
    id: &'a str,
}

impl<'a> Asked<'a> {
    pub(crate) fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let table = ask::required(ask::one_of(ctx, "source_table", &["oe_tendering_package", "oe_rfq_rfq"])?)?;
        Ok(Self { table, id: asked(ctx, "source_id")? })
    }
}

#[derive(FromRow)]
struct Found {
    package_id: Id,
    project_id: String,
    source: String,
}

#[derive(Serialize)]
struct Resolved<'a> {
    source_table: &'a str,
    source_id: &'a str,
    package_id: Id,
    source: String,
}

pub(crate) async fn resolve(ctx: Ctx, user: Principal) -> Outcome {
    let wanted = Asked::read(&ctx)?;
    let found: Option<Found> =
        sqlx::query_as(PACKAGE).bind(wanted.table).bind(wanted.id).fetch_optional(&ctx.pool).await?;
    let found = found.ok_or(Stop::Forward("Python words this refusal"))?;
    projects::check(&ctx.pool, &found.project_id, &user, Rule::Shared).await?;
    Reply::json(&Resolved {
        source_table: wanted.table,
        source_id: wanted.id,
        package_id: found.package_id,
        source: found.source,
    })
}
