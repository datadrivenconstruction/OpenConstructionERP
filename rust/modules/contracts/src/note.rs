//! The note a person leaves on the valuation of a claim.

use oe_core::{
    Activity, Change, Ctx, Events, Fields, History, Input, Principal, Stop, Update, Written,
    body::text,
    json,
    stored::{Record, failed},
    text::py_strip,
};
use serde_json::{Map, Value, json};

use crate::{reads, write::locked};

const CLAIMS: &str = "oe_contracts_progress_claim";

pub struct Note(String);

impl Input for Note {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let sent = fields.get("note", text(0, 2000))?.or(String::new())?;
        Ok(Self(py_strip(&sent).to_owned()))
    }
}

pub async fn set(ctx: Ctx, user: Principal, new: Note, mut change: Change) -> Result<Written, Stop> {
    let id = locked(&ctx, &user, &mut change, CLAIMS, "claim_id").await?;
    let (number, status, currency, stored): (Option<String>, String, Option<String>, Option<String>) = sqlx::query_as(
        "SELECT claim_number, status, currency, metadata::text FROM oe_contracts_progress_claim WHERE id = $1",
    )
    .bind(&id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let mut metadata: Record = match stored.as_deref().map(serde_json::from_str::<Value>) {
        Some(Ok(Value::Object(fields))) => fields,
        None | Some(Ok(Value::Null)) => Record::new(),
        _ => return Err(Stop::Forward("a metadata that is no record")),
    };
    let before = match metadata.get("valuation_note") {
        Some(Value::String(note)) => note.clone(),
        None | Some(Value::Null) => String::new(),
        Some(_) => return Err(Stop::Forward("a note that is no text")),
    };
    metadata.insert("valuation_note".to_owned(), json!(new.0));
    let mut update = Update::new(CLAIMS);
    update.put("metadata", json::dumps(&Value::Object(metadata)), "::text::json");
    update.run(&id, change.db()).await?;

    let reply = reads::grid(&ctx, &id, number, status, currency, &new.0).await?;
    let mut told = Map::new();
    told.insert("from".to_owned(), json!(before));
    told.insert("to".to_owned(), json!(new.0));
    let row = Activity {
        entity_type: "progress_claim",
        entity_id: id,
        action: "valuation_note_updated",
        module: Some("contracts"),
        metadata: told,
    };
    Ok(change.done(reply, History::Rows(vec![row]), Events::Silent("Python publishes no event of a note")))
}
