//! Reading one bid outcome, recording, changing and removing. An entry a rule finds something on goes
//! to Python, which words the finding.
//! What Python refuses is left to Python, which words the refusal.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Outcome, Principal, Reply, Rule, State, Stop, Update,
    Written, body, new_id,
    num::{Num, Plain},
    projects,
    text::py_strip,
};
use serde_json::Value;

use super::{Entry, Row, columns, entry};

const REFUSED: Stop = Stop::Forward("Python words this refusal");

pub(crate) fn routes(module: Module) -> Module {
    let of = Access::NoProject {
        permission: Some("win_loss.delete"),
        reason: "the handler checks the project of the record",
    };
    let checked = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the record",
    };
    let named = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project the body names",
    };
    module
        .get("get_entry", "/api/v1/win-loss/{entry_id}", checked("win_loss.read"), State::On, get)
        .write_body("create_entry", Method::POST, "/api/v1/win-loss/", named("win_loss.create"), State::On, create)
        .write_body(
            "update_entry",
            Method::PATCH,
            "/api/v1/win-loss/{entry_id}",
            checked("win_loss.update"),
            State::On,
            update,
        )
        .write("delete_entry", Method::DELETE, "/api/v1/win-loss/{entry_id}", of, State::On, delete)
}

const ONE: &str = concat!(columns!(), "WHERE t.id = $1");

impl Entry {
    /// Whether one of the rules of `bid_outcome` fails, `win_loss/validators.py`.
    fn found(&self) -> Result<bool, Stop> {
        let (won, lost) = (self.outcome == "won", self.outcome == "lost");
        if lost && !self.winning_price.is_some_and(Num::is_positive) {
            return Ok(true);
        }
        if let Some(winning) = self.winning_price {
            if won && !winning.compare(self.our_price)?.is_eq() {
                return Ok(true);
            }
            if let Some(second) = self.second_price
                && second.compare(winning)?.is_lt()
            {
                return Ok(true);
            }
        }
        let unnamed = (won || lost) && self.competitor_count.unwrap_or(0) < 1;
        Ok(unnamed || lost && self.lost_reason.as_deref().is_none_or(str::is_empty))
    }
}

fn answered(ctx: &Ctx, row: Row) -> Result<Entry, Stop> {
    ctx.state.runs_as_shipped("bid_outcome")?;
    let entry = entry(row)?;
    if entry.found()? { Err(Stop::Forward("Python words the finding")) } else { Ok(entry) }
}

/// The project an entry belongs to, after the check of it.
async fn may_open(ctx: &Ctx, user: &Principal, project: Option<&str>) -> Result<(), Stop> {
    if let Some(project) = project {
        projects::check(&ctx.pool, project, user, Rule::Shared).await?;
    }
    Ok(())
}

async fn get(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("entry_id")?;
    let row: Option<Row> = sqlx::query_as(ONE).bind(id).fetch_optional(&ctx.pool).await?;
    let row = row.ok_or(REFUSED)?;
    may_open(&ctx, &user, row.project_id.as_ref().map(|id| id.0.as_str())).await?;
    Reply::json(&answered(&ctx, row)?)
}

/// The fields of `BidOutcomeCreate` and `BidOutcomeUpdate`. In a change the outer `Option` says whether
/// the field was sent.
struct Sent {
    title: Option<String>,
    client_name: Option<String>,
    trade: Option<String>,
    project_id: Option<Option<String>>,
    tender_id: Option<Option<String>>,
    submitted_on: Option<Option<String>>,
    outcome: Option<String>,
    currency: Option<String>,
    our_price: Option<Num>,
    winning_price: Option<Option<Num>>,
    second_price: Option<Option<Num>>,
    competitor_count: Option<Option<i64>>,
    lost_reason: Option<Option<String>>,
    notes: Option<String>,
    version: Option<i64>,
}

const OUTCOMES: [&str; 5] = ["pending", "won", "lost", "withdrawn", "no_decision"];
const LOST_REASONS: [&str; 6] = ["price", "scope", "schedule", "relationship", "capacity", "other"];

impl Input for Sent {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let price = |value: &Value| body::decimal(20, 4)(value);
        let positive = |name| -> Result<Option<Option<Num>>, Stop> {
            let sent = fields.get(name, price)?.sent();
            if sent.flatten().is_some_and(|price| !price.is_positive()) {
                return Err(REFUSED);
            }
            Ok(sent)
        };
        let day = |value: &Value| body::day(value).map(|day| day.to_string());
        let our_price = fields.get("our_price", price)?.optional();
        if our_price.is_some_and(|price| price.is_negative() && !price.is_zero()) {
            return Err(REFUSED);
        }
        Ok(Self {
            title: fields.get("title", body::text(1, 255))?.optional(),
            client_name: fields.get("client_name", body::text(0, 255))?.optional(),
            trade: fields.get("trade", body::text(0, 100))?.optional(),
            project_id: fields.get("project_id", body::id)?.sent(),
            tender_id: fields.get("tender_id", body::id)?.sent(),
            submitted_on: fields.get("submitted_on", day)?.sent(),
            outcome: fields.get("outcome", body::one_of(&OUTCOMES))?.optional(),
            currency: fields.get("currency", body::text(0, 10))?.optional().map(|code| py_strip(&code).to_uppercase()),
            our_price,
            winning_price: positive("winning_price")?,
            second_price: positive("second_price")?,
            competitor_count: fields.get("competitor_count", body::whole(0, 500))?.sent(),
            lost_reason: fields.get("lost_reason", body::one_of(&LOST_REASONS))?.sent(),
            notes: fields.get("notes", body::text(0, usize::MAX))?.optional(),
            version: fields.get("version", body::whole(i64::MIN, i64::MAX))?.optional(),
        })
    }
}

/// Whether another entry holds the outcome of this tender already.
const TAKEN: &str = "SELECT EXISTS (SELECT 1 FROM oe_win_loss_entry WHERE tender_id = $1 AND id <> $2)";

async fn create(ctx: Ctx, user: Principal, sent: Sent, mut change: Change) -> Result<Written, Stop> {
    let (title, price) = (sent.title.ok_or(REFUSED)?, sent.our_price.ok_or(REFUSED)?);
    let (project, tender) = (sent.project_id.flatten(), sent.tender_id.flatten());
    may_open(&ctx, &user, project.as_deref()).await?;
    let id = new_id();
    if let Some(tender) = &tender {
        let taken: bool = sqlx::query_scalar(TAKEN).bind(tender).bind(&id).fetch_one(change.db()).await?;
        if taken {
            return Err(REFUSED);
        }
    }
    let text = |value: Option<Num>| value.map(|value| Plain(value).to_string());
    sqlx::query(
        "INSERT INTO oe_win_loss_entry (id, created_at, updated_at, title, client_name, trade, project_id, \
         tender_id, submitted_on, outcome, currency, our_price, winning_price, second_price, competitor_count, \
         lost_reason, notes, version, created_by, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, $7::text::date, $8, $9, $10::text::numeric, $11::text::numeric, \
         $12::text::numeric, $13::bigint, $14, $15, 1, $16, '{}' FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(title)
    .bind(sent.client_name.unwrap_or_default())
    .bind(sent.trade.unwrap_or_default())
    .bind(project)
    .bind(tender)
    .bind(sent.submitted_on.flatten())
    .bind(sent.outcome.unwrap_or_else(|| "pending".to_owned()))
    .bind(sent.currency.unwrap_or_default())
    .bind(Plain(price).to_string())
    .bind(text(sent.winning_price.flatten()))
    .bind(text(sent.second_price.flatten()))
    .bind(sent.competitor_count.flatten())
    .bind(sent.lost_reason.flatten())
    .bind(sent.notes.unwrap_or_default())
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let row: Row = sqlx::query_as(ONE).bind(&id).fetch_one(change.db()).await?;
    let reply = Reply::json(&answered(&ctx, row)?)?.created();
    let history = History::Silent("Python keeps no history of this");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

async fn update(ctx: Ctx, user: Principal, sent: Sent, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("entry_id")?;
    let found: Option<(Option<String>, Option<String>, i32)> =
        sqlx::query_as("SELECT project_id, solicitation_id, version FROM oe_win_loss_entry WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, solicitation, version) = found.ok_or(REFUSED)?;
    may_open(&ctx, &user, project.as_deref()).await?;
    may_open(&ctx, &user, sent.project_id.as_ref().and_then(Option::as_deref)).await?;
    if solicitation.is_some() {
        return Err(Stop::Forward("a solicitation fills fields of this entry"));
    }
    if sent.version.is_some_and(|expected| expected != i64::from(version)) {
        return Err(REFUSED);
    }
    if let Some(Some(tender)) = &sent.tender_id {
        let taken: bool = sqlx::query_scalar(TAKEN).bind(tender).bind(id).fetch_one(change.db()).await?;
        if taken {
            return Err(REFUSED);
        }
    }
    let mut update = Update::new("oe_win_loss_entry");
    let texts = [
        ("title", sent.title),
        ("client_name", sent.client_name),
        ("trade", sent.trade),
        ("outcome", sent.outcome),
        ("currency", sent.currency),
        ("notes", sent.notes),
    ];
    for (column, value) in texts {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    for (column, value) in [("project_id", sent.project_id), ("tender_id", sent.tender_id)] {
        if let Some(value) = value {
            update.put(column, value, "");
        }
    }
    if let Some(value) = sent.submitted_on {
        update.put("submitted_on", value, "::text::date");
    }
    if let Some(value) = sent.our_price {
        update.put("our_price", Plain(value).to_string(), "::text::numeric");
    }
    for (column, value) in [("winning_price", sent.winning_price), ("second_price", sent.second_price)] {
        if let Some(value) = value {
            update.put(column, value.map(|value| Plain(value).to_string()), "::text::numeric");
        }
    }
    if let Some(value) = sent.competitor_count {
        update.put("competitor_count", value, "::bigint");
    }
    if let Some(value) = sent.lost_reason {
        update.put("lost_reason", value, "");
    }
    update.put("version", i64::from(version) + 1, "::bigint");
    update.run(id, change.db()).await?;
    let row: Row = sqlx::query_as(ONE).bind(id).fetch_one(change.db()).await?;
    let reply = Reply::json(&answered(&ctx, row)?)?;
    let history = History::Silent("Python keeps no history of this");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}

async fn delete(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("entry_id")?;
    let found: Option<(Option<String>, Option<String>)> =
        sqlx::query_as("SELECT project_id, solicitation_id FROM oe_win_loss_entry WHERE id = $1 FOR UPDATE")
            .bind(id)
            .fetch_optional(change.db())
            .await?;
    let (project, solicitation) = found.ok_or(REFUSED)?;
    if let Some(project) = project {
        projects::check(&ctx.pool, &project, &user, Rule::Shared).await?;
    }
    if solicitation.is_some() {
        return Err(REFUSED);
    }
    sqlx::query("DELETE FROM oe_win_loss_entry WHERE id = $1").bind(id).execute(change.db()).await?;
    let history = History::Silent("Python keeps no history of this");
    Ok(change.done(Reply::nothing(), history, Events::Silent("nor does it publish an event")))
}
