//! An administrator records that a local specialist confirmed a tax rate.

use oe_core::{
    Audit, Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written, body::text, json,
    stored::failed, text::py_strip,
};
use serde_json::{Map, Value, json};

use crate::{TAX, Tax};

const KEY: &str = "local_confirmation";

pub(crate) struct Confirmed {
    accountant: String,
    source: String,
}

impl Input for Confirmed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            accountant: fields.get("accountant_name", text(1, 255))?.required()?,
            source: fields.get("source_reference", text(1, 1000))?.required()?,
        })
    }
}

pub(crate) async fn tax_config(
    ctx: Ctx,
    user: Principal,
    sent: Confirmed,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("config_id")?;
    let stored: Option<String> =
        sqlx::query_scalar("SELECT metadata::text FROM oe_i18n_tax_config WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let stored = stored.ok_or(Stop::Forward("Python translates this refusal"))?;
    let mut metadata: Map<String, Value> =
        serde_json::from_str(&stored).map_err(|_| Stop::Forward("metadata of another shape"))?;
    let asked = metadata.get(KEY).and_then(Value::as_object).and_then(|block| block.get("required"));
    if !asked.is_some_and(json::truthy) {
        return Err(Stop::Forward("a rate that waits for no confirmation, which Python words"));
    }
    let (accountant, source) = (py_strip(&sent.accountant), py_strip(&sent.source));
    let confirmation = json!({
        "required": true,
        "status": "confirmed",
        "accountant_name": accountant,
        "source_reference": source,
        "confirmed_by": user.id,
        "confirmed_at": change.now().await?.replace('Z', "+00:00"),
    });
    metadata.insert(KEY.to_owned(), confirmation);
    let metadata = Value::Object(metadata);
    sqlx::query(
        "UPDATE oe_i18n_tax_config SET metadata = $2::text::json, updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(id)
    .bind(json::dumps(&metadata))
    .execute(change.db())
    .await?;
    let row: Tax = sqlx::query_as(TAX).bind(id).fetch_one(change.db()).await.map_err(failed)?;
    let details = json!({
        "country_code": row.country_code,
        "subdivision_code": row.subdivision_code,
        "tax_code": row.tax_code,
        "rate_pct": row.rate_pct,
        "effective_from": row.effective_from,
        "accountant_name": accountant,
        "source_reference": source,
    });
    change
        .audit(&Audit {
            action: "confirm",
            entity_type: "tax_config",
            entity_id: Some(id.to_owned()),
            user_id: Some(user.id.clone()),
            ip_address: None,
            details: details.as_object().cloned().unwrap_or_default(),
        })
        .await?;
    let reply = Reply::json(&row)?.ordered_as(&metadata)?;
    let history = History::Silent("the audit entry is its history");
    Ok(change.done(reply, history, Events::Silent("Python publishes none")))
}
