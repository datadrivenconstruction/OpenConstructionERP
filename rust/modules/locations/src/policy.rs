//! Changing the location policy of a project. The first change saves it.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written,
    body::{flag, text},
    new_id,
};

use crate::reads::{SETTINGS, Settings, presets, unsaved};

/// A null is taken for a field that was not sent.
pub(crate) struct Policy {
    preset: Option<String>,
    evidence: Option<bool>,
    writeback: Option<bool>,
}

impl Input for Policy {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            preset: fields.get("preset", text(0, 32))?.optional(),
            evidence: fields.get("require_progress_evidence", flag)?.optional(),
            writeback: fields.get("auto_writeback", flag)?.optional(),
        })
    }
}

pub(crate) async fn update(ctx: Ctx, _: Principal, sent: Policy, mut change: Change) -> Result<Written, Stop> {
    if let Some(preset) = &sent.preset
        && !presets()?.contains_key(preset)
    {
        return Err(Stop::Forward("Python words this refusal"));
    }
    let project = ctx.project()?;
    let saved: Option<Settings> = sqlx::query_as(SETTINGS).bind(project).fetch_optional(change.db()).await?;
    let sql = if saved.is_some() {
        "UPDATE oe_locations_settings SET preset = $2, require_progress_evidence = $3, auto_writeback = $4, \
         updated_at = clock_timestamp() WHERE project_id = $1 \
         AND (preset, require_progress_evidence, auto_writeback) IS DISTINCT FROM ($2, $3, $4)"
    } else {
        "INSERT INTO oe_locations_settings (id, created_at, updated_at, project_id, preset, \
         require_progress_evidence, auto_writeback) SELECT $5, t, t, $1, $2, $3, $4 FROM clock_timestamp() t"
    };
    let fresh = saved.is_none().then(new_id);
    let mut row = match saved {
        Some(row) => row,
        None => unsaved(&ctx, project).await?,
    };
    row.preset = sent.preset.unwrap_or(row.preset);
    row.require_progress_evidence = sent.evidence.unwrap_or(row.require_progress_evidence);
    row.auto_writeback = sent.writeback.unwrap_or(row.auto_writeback);
    let mut query =
        sqlx::query(sql).bind(project).bind(&row.preset).bind(row.require_progress_evidence).bind(row.auto_writeback);
    if let Some(id) = fresh {
        query = query.bind(id);
    }
    query.execute(change.db()).await?;
    let reply = Reply::json(&row)?;
    let history = History::Silent("Python logs no activity for the location policy");
    Ok(change.done(reply, history, Events::Silent("and publishes no event")))
}
