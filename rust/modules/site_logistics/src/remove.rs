//! Deleting a single record of the plan. Each delete leaves one history row.

use http::StatusCode;
use oe_core::{Activity, Change, Ctx, Events, History, Principal, Reply, Stop, Written};
use serde_json::Map;

use crate::{NAME, planned};

/// A record of the plan and what its removal is called.
struct Kind {
    param: &'static str,
    /// Locks the row and reads what the refusal or the history needs.
    find: &'static str,
    missing: &'static str,
    /// The states that keep the record, or with `only` the states that let it go.
    states: &'static [&'static str],
    only: bool,
    refusal: &'static str,
    delete: &'static str,
    entity: &'static str,
    action: &'static str,
}

macro_rules! kind {
    ($param:literal, $table:literal, $told:literal, $state:literal, $($rest:tt)*) => {
        Kind {
            param: $param,
            find: concat!("SELECT ", $told, ", ", $state, " FROM ", $table,
                " WHERE id = $1 AND project_id = $2 FOR UPDATE"),
            delete: concat!("DELETE FROM ", $table, " WHERE id = $1"),
            $($rest)*
        }
    };
}

const DEMAND: Kind = kind!(
    "demand_id", "oe_site_logistics_media_demand", "media_connection_id", "''",
    missing: "demand_not_found", states: &[], only: false, refusal: "",
    entity: "logistics_media", action: "demand_deleted",
);
const TRANSPORT: Kind = kind!(
    "transport_id", "oe_site_logistics_transport", "id", "state",
    missing: "transport_not_found", states: &["in_transit", "arrived", "closed"], only: false,
    refusal: "transport_under_way", entity: "logistics_transport", action: "transport_deleted",
);
const PERMIT: Kind = kind!(
    "permit_id", "oe_site_logistics_transport_permit", "id", "state",
    missing: "permit_not_found", states: &["granted"], only: false, refusal: "permit_frozen",
    entity: "logistics_permit", action: "permit_deleted",
);
const CUSTOMS: Kind = kind!(
    "case_id", "oe_site_logistics_customs_case", "id", "state",
    missing: "customs_not_found", states: &["open", "documents_complete"], only: true,
    refusal: "customs_declared", entity: "logistics_customs", action: "customs_deleted",
);
const COMPLAINT: Kind = kind!(
    "issue_id", "oe_site_logistics_neighbour_issue", "id", "''",
    missing: "complaint_not_found", states: &[], only: false, refusal: "",
    entity: "logistics_complaint", action: "complaint_deleted",
);
const COORDINATION: Kind = kind!(
    "entry_id", "oe_site_logistics_coordination", "id", "''",
    missing: "entry_not_found", states: &[], only: false, refusal: "",
    entity: "logistics_coordination", action: "coordination_deleted",
);

async fn remove(kind: &Kind, ctx: Ctx, mut change: Change) -> Result<Written, Stop> {
    let (project, id) = (ctx.project()?, ctx.id(kind.param)?);
    let row: Option<(Option<String>, String)> =
        sqlx::query_as(kind.find).bind(id).bind(project).fetch_optional(change.db()).await?;
    let Some((told, state)) = row else {
        return Err(planned(StatusCode::NOT_FOUND, kind.missing, ctx.language));
    };
    if !kind.states.is_empty() && kind.states.contains(&state.as_str()) != kind.only {
        return Err(planned(StatusCode::CONFLICT, kind.refusal, ctx.language));
    }
    let Some(entity_id) = told else {
        return Err(Stop::Forward("a history row without an id"));
    };
    // The gate slots of a transport stay and lose the link, which no foreign key does.
    if kind.param == TRANSPORT.param {
        sqlx::query(
            "UPDATE oe_site_logistics_delivery SET transport_id = NULL, updated_at = clock_timestamp() \
             WHERE project_id = $1 AND transport_id = $2",
        )
        .bind(project)
        .bind(id)
        .execute(change.db())
        .await?;
    }
    sqlx::query(kind.delete).bind(id).execute(change.db()).await?;
    let history = History::Rows(vec![Activity {
        entity_type: kind.entity,
        entity_id,
        action: kind.action,
        module: Some(NAME),
        metadata: Map::new(),
    }]);
    Ok(change.done(Reply::empty(), history, Events::Silent("a removed record publishes no event")))
}

macro_rules! handler {
    ($name:ident, $kind:ident) => {
        pub async fn $name(ctx: Ctx, _: Principal, change: Change) -> Result<Written, Stop> {
            remove(&$kind, ctx, change).await
        }
    };
}

handler!(demand, DEMAND);
handler!(transport, TRANSPORT);
handler!(permit, PERMIT);
handler!(customs, CUSTOMS);
handler!(complaint, COMPLAINT);
handler!(coordination, COORDINATION);
