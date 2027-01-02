//! The changes to a package and to what hangs under it.
//!
//! A record that is not on file, or that belongs to a copied package, is left to Python, which words
//! that refusal in the language of the request. No route keeps a history, and only publishing tells
//! anybody.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Event, Events, Field, Fields, History, Input, Outcome, Principal, Refusal, Reply, Rule, Stop, Update,
    Written,
    body::{decimal, flag, id, list, one_of, record, stripped, whole},
    json, new_id,
    num::Num,
    projects, text,
};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::{leveling, packages, records};

const NAME: &str = "bid_management";
const PACKAGES: &str = "oe_bid_management_package";
const INVITATIONS: &str = "oe_bid_management_invitation";
const QUESTIONS: &str = "oe_bid_management_qa";
const COMPARISONS: &str = "oe_bid_management_comparison";
const AWARDS: &str = "oe_bid_management_award";
const REJECTIONS: &str = "oe_bid_management_rejection";

/// The time as `datetime.isoformat` writes it, which is what the text columns of this module hold.
pub(crate) const NOW: &str = "SELECT replace(to_char(clock_timestamp() AT TIME ZONE 'UTC', \
    'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"'), '.000000+', '+')";

pub(crate) const MISSING: Stop = Stop::Forward("Python words this refusal");

pub(crate) async fn now(change: &mut Change) -> Result<String, Stop> {
    Ok(sqlx::query_scalar(NOW).fetch_one(change.db()).await?)
}

pub(crate) fn conflict(detail: impl Into<Value>) -> Stop {
    Refusal::new(StatusCode::CONFLICT, detail).into()
}

/// Nothing tells the history or a subscriber.
pub(crate) fn done(change: Change, reply: Reply) -> Written {
    change.done(reply, History::Silent("Python keeps none"), Events::Silent("nor publishes an event"))
}

/// The package of a change, locked until the change is done.
#[derive(sqlx::FromRow)]
pub(crate) struct Held {
    pub(crate) id: String,
    pub(crate) project_id: String,
    pub(crate) code: String,
    pub(crate) status: String,
    pub(crate) currency: String,
    pub(crate) metadata: String,
}

impl Held {
    /// What a decision was taken on stays as it was.
    pub(crate) fn undecided(&self, what: &str, verb: &str) -> Result<(), Stop> {
        if matches!(self.status.as_str(), "awarded" | "cancelled") {
            let detail = format!("Package is '{}' and its {what} can no longer be {verb}", self.status);
            return Err(conflict(detail));
        }
        Ok(())
    }
}

/// The package, if the caller may open its project.
pub(crate) async fn held(ctx: &Ctx, user: &Principal, change: &mut Change, package: &str) -> Result<Held, Stop> {
    let held: Held = sqlx::query_as(
        "SELECT id, project_id, code, status, currency, metadata::text AS metadata \
         FROM oe_bid_management_package WHERE id = $1 AND legacy_source IS NULL FOR UPDATE",
    )
    .bind(package)
    .fetch_optional(change.db())
    .await?
    .ok_or(MISSING)?;
    projects::check(&ctx.pool, &held.project_id, user, Rule::Shared).await?;
    Ok(held)
}

/// The package of the record that `query` finds, the package locked before the record is touched.
pub(crate) async fn holding(
    ctx: &Ctx,
    user: &Principal,
    change: &mut Change,
    query: &'static str,
    record: &str,
) -> Result<Held, Stop> {
    let package: String = sqlx::query_scalar(query).bind(record).fetch_optional(change.db()).await?.ok_or(MISSING)?;
    held(ctx, user, change, &package).await
}

pub(crate) const OF_LINE: &str = "SELECT package_id FROM oe_bid_management_line_item WHERE id = $1";
pub(crate) const OF_BIDDER: &str = "SELECT package_id FROM oe_bid_management_bidder WHERE id = $1";
pub(crate) const OF_INVITATION: &str = "SELECT package_id FROM oe_bid_management_invitation WHERE id = $1";
const OF_QUESTION: &str = "SELECT package_id FROM oe_bid_management_qa WHERE id = $1";
pub(crate) const OF_COMPARISON: &str = "SELECT package_id FROM oe_bid_management_comparison WHERE id = $1";
pub(crate) const OF_AWARD: &str = "SELECT package_id FROM oe_bid_management_award WHERE id = $1";
pub(crate) const OF_REJECTION: &str = "SELECT package_id FROM oe_bid_management_rejection WHERE id = $1";

/// Take one row away. What hangs on it goes with it, as the database is told to.
pub(crate) async fn remove(mut change: Change, statement: &'static str, record: &str) -> Result<Written, Stop> {
    if sqlx::query(statement).bind(record).execute(change.db()).await?.rows_affected() == 0 {
        return Err(MISSING);
    }
    Ok(done(change, Reply::nothing()))
}

pub(crate) async fn delete_package(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let package = ctx.id("package_id")?;
    let held = held(&ctx, &user, &mut change, package).await?;
    if matches!(held.status.as_str(), "awarded" | "cancelled") {
        return Err(conflict(format!("Package is '{}' and can no longer be deleted", held.status)));
    }
    // The rows Python removes itself, in statements of their own: what the database then clears in the
    // rows that stay a moment longer is part of the change.
    for statement in [
        "DELETE FROM oe_bid_management_line_item WHERE package_id = $1",
        "DELETE FROM oe_bid_management_invitation WHERE package_id = $1",
        "DELETE FROM oe_bid_management_bidder WHERE package_id = $1",
    ] {
        sqlx::query(statement).bind(package).execute(change.db()).await?;
    }
    remove(change, "DELETE FROM oe_bid_management_package WHERE id = $1", package).await
}

/// The states a package may move to.
fn may_become(from: &str, to: &str) -> Result<(), Stop> {
    let allowed: &[&str] = match from {
        "draft" => &["published", "cancelled"],
        "published" => &["open", "cancelled"],
        "open" => &["closed", "cancelled"],
        "closed" => &["awarded", "cancelled"],
        _ => &[],
    };
    if allowed.contains(&to) { Ok(()) } else { Err(conflict(format!("Illegal transition: {from} -> {to}"))) }
}

/// Set one column of a package. Python saves the state and what goes with it one after the other.
async fn save(
    change: &mut Change,
    package: &str,
    column: &'static str,
    value: String,
    cast: &'static str,
) -> Result<(), Stop> {
    let mut update = Update::new(PACKAGES);
    update.put(column, value, cast);
    update.run(package, change.db()).await?;
    Ok(())
}

/// Move the package to another state.
async fn move_to(change: &mut Change, held: &Held, to: &str) -> Result<(), Stop> {
    may_become(&held.status, to)?;
    save(change, &held.id, "status", to.to_owned(), "").await
}

pub(crate) async fn publish_package(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let package = ctx.id("package_id")?;
    let held = held(&ctx, &user, &mut change, package).await?;
    if text::py_strip(&held.currency).is_empty() {
        return Err(conflict(json!({
            "code": "bid_package_currency_required",
            "message": "Set the bid package currency first.",
        })));
    }
    move_to(&mut change, &held, "published").await?;
    let at = now(&mut change).await?;
    save(&mut change, package, "published_at", at, "").await?;
    let reply = packages::reread(change.db(), package).await?;
    let event = Event {
        name: "bid_management.package.published",
        source_module: NAME,
        object: format!("bid_package:{package}"),
        data: json!({
            "package_id": package,
            "project_id": text::id(held.project_id)?,
            "code": held.code,
            "user_id": user.id,
        }),
    };
    Ok(change.done(reply, History::Silent("Python keeps none"), Events::Send(vec![event])))
}

pub(crate) async fn close_package(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let package = ctx.id("package_id")?;
    let held = held(&ctx, &user, &mut change, package).await?;
    move_to(&mut change, &held, "closed").await?;
    let at = now(&mut change).await?;
    save(&mut change, package, "closed_at", at, "").await?;
    let reply = packages::reread(change.db(), package).await?;
    Ok(done(change, reply))
}

/// A text of the query that goes into the database.
fn said(ctx: &Ctx) -> Result<String, Stop> {
    let reason = ctx.query("reason").unwrap_or_default();
    if reason.contains('\0') {
        return Err(Stop::Forward("a reason that the database refuses"));
    }
    Ok(reason.to_owned())
}

pub(crate) async fn cancel_package(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let package = ctx.id("package_id")?;
    let reason = said(&ctx)?;
    let held = held(&ctx, &user, &mut change, package).await?;
    move_to(&mut change, &held, "cancelled").await?;
    if !reason.is_empty() {
        let mut metadata = json::record(&held.metadata)?;
        let reason = Value::String(reason);
        if metadata.get("cancel_reason") != Some(&reason) {
            metadata.insert("cancel_reason".to_owned(), reason);
            let metadata = json::dumps(&Value::Object(metadata));
            save(&mut change, package, "metadata", metadata, "::text::json").await?;
        }
    }
    let reply = packages::reread(change.db(), package).await?;
    Ok(done(change, reply))
}

pub(crate) async fn delete_line_item(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let line = ctx.id("line_id")?;
    holding(&ctx, &user, &mut change, OF_LINE, line).await?.undecided("line items", "deleted")?;
    remove(change, "DELETE FROM oe_bid_management_line_item WHERE id = $1", line).await
}

pub(crate) async fn delete_bidder(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let bidder = ctx.id("bidder_id")?;
    holding(&ctx, &user, &mut change, OF_BIDDER, bidder).await?.undecided("bidders", "deleted")?;
    remove(change, "DELETE FROM oe_bid_management_bidder WHERE id = $1", bidder).await
}

pub(crate) async fn delete_invitation(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let invitation = ctx.id("invitation_id")?;
    holding(&ctx, &user, &mut change, OF_INVITATION, invitation).await?.undecided("invitations", "deleted")?;
    remove(change, "DELETE FROM oe_bid_management_invitation WHERE id = $1", invitation).await
}

pub(crate) async fn delete_qa(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let question = ctx.id("qa_id")?;
    holding(&ctx, &user, &mut change, OF_QUESTION, question).await?;
    remove(change, "DELETE FROM oe_bid_management_qa WHERE id = $1", question).await
}

pub(crate) async fn delete_comparison(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let comparison = ctx.id("comparison_id")?;
    holding(&ctx, &user, &mut change, OF_COMPARISON, comparison).await?;
    remove(change, "DELETE FROM oe_bid_management_comparison WHERE id = $1", comparison).await
}

pub(crate) async fn delete_rejection(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let rejection = ctx.id("rejection_id")?;
    holding(&ctx, &user, &mut change, OF_REJECTION, rejection).await?;
    remove(change, "DELETE FROM oe_bid_management_rejection WHERE id = $1", rejection).await
}

/// The state of an invitation, locked, after its package.
async fn invited(ctx: &Ctx, user: &Principal, change: &mut Change, invitation: &str) -> Result<String, Stop> {
    holding(ctx, user, change, OF_INVITATION, invitation).await?;
    sqlx::query_scalar("SELECT status FROM oe_bid_management_invitation WHERE id = $1 FOR UPDATE")
        .bind(invitation)
        .fetch_optional(change.db())
        .await?
        .ok_or(MISSING)
}

pub(crate) async fn answer_with_invitation(
    mut change: Change,
    update: Update,
    invitation: &str,
) -> Result<Written, Stop> {
    update.run(invitation, change.db()).await?;
    let reply = records::invitation(change.db(), invitation).await?;
    Ok(done(change, reply))
}

pub(crate) async fn resend_invitation(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let invitation = ctx.id("invitation_id")?;
    let status = invited(&ctx, &user, &mut change, invitation).await?;
    let mut update = Update::new(INVITATIONS);
    update.put("sent_at", now(&mut change).await?, "");
    if status == "pending" {
        update.put("status", "sent", "");
    }
    answer_with_invitation(change, update, invitation).await
}

pub(crate) async fn mark_invitation_opened(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let invitation = ctx.id("invitation_id")?;
    let status = invited(&ctx, &user, &mut change, invitation).await?;
    let mut update = Update::new(INVITATIONS);
    // Only a sent invitation can be opened. Any other is answered as it is.
    if status == "sent" {
        update.put("status", "opened", "");
        update.put("opened_at", now(&mut change).await?, "");
    }
    answer_with_invitation(change, update, invitation).await
}

pub(crate) async fn decline_invitation(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let invitation = ctx.id("invitation_id")?;
    let reason = said(&ctx)?;
    let status = invited(&ctx, &user, &mut change, invitation).await?;
    if !matches!(status.as_str(), "sent" | "opened") {
        return Err(conflict(format!("Cannot decline from '{status}'")));
    }
    let mut update = Update::new(INVITATIONS);
    update.put("status", "declined", "");
    update.put("declined_at", now(&mut change).await?, "");
    update.put("decline_reason", reason, "");
    answer_with_invitation(change, update, invitation).await
}

pub(crate) struct Invite {
    package: String,
    bidder: Option<String>,
    email: String,
    company: String,
    status: String,
}

impl Input for Invite {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let states = one_of(&["pending", "sent", "opened", "submitted", "declined", "expired"]);
        Ok(Self {
            package: fields.get("package_id", id)?.required()?,
            bidder: fields.get("bidder_ref_id", id)?.optional(),
            email: fields.get("invitee_email", stripped(1, 255))?.required()?,
            company: fields.get("invitee_company_name", stripped(0, 255))?.or(String::new())?,
            status: fields.get("status", states)?.or("pending".to_owned())?,
        })
    }
}

pub(crate) async fn create_invitation(
    ctx: Ctx,
    user: Principal,
    new: Invite,
    mut change: Change,
) -> Result<Written, Stop> {
    held(&ctx, &user, &mut change, &new.package).await?.undecided("invitations", "changed")?;
    let invitation = new_id();
    sqlx::query(
        "INSERT INTO oe_bid_management_invitation (id, created_at, updated_at, package_id, bidder_ref_id, \
         invitee_email, invitee_company_name, status) \
         SELECT $1, t, t, $2, $3, $4, $5, $6 FROM clock_timestamp() t",
    )
    .bind(&invitation)
    .bind(&new.package)
    .bind(&new.bidder)
    .bind(&new.email)
    .bind(&new.company)
    .bind(&new.status)
    .execute(change.db())
    .await?;
    let reply = records::invitation(change.db(), &invitation).await?.created();
    Ok(done(change, reply))
}

/// `list[str]` of a schema that strips its texts.
pub(crate) fn names(value: &Value) -> Option<Vec<String>> {
    list(0, usize::MAX, stripped(0, usize::MAX))(value)
}

pub(crate) fn written_as(names: Vec<String>) -> String {
    json::dumps(&Value::Array(names.into_iter().map(Value::String).collect()))
}

/// A field that may be left out but whose column takes no `null`.
pub(crate) fn kept<T>(field: Field<T>) -> Result<Option<T>, Stop> {
    match field {
        Field::Absent => Ok(None),
        Field::Is(value) => Ok(Some(value)),
        Field::Null => Err(Stop::Forward("a null for a column that takes none")),
    }
}

pub(crate) struct Question {
    package: String,
    bidder: Option<String>,
    question: String,
    asked_at: Option<String>,
    asked_by: String,
    public: bool,
    visible: Vec<String>,
}

impl Input for Question {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            package: fields.get("package_id", id)?.required()?,
            bidder: fields.get("bidder_id", id)?.optional(),
            question: fields.get("question", stripped(1, usize::MAX))?.required()?,
            asked_at: fields.get("asked_at", stripped(0, 40))?.optional(),
            asked_by: fields.get("asked_by_email", stripped(0, 255))?.or(String::new())?,
            public: fields.get("is_public", flag)?.or(false)?,
            visible: fields.get("visible_to_bidder_ids", names)?.or(Vec::new())?,
        })
    }
}

pub(crate) async fn create_qa(ctx: Ctx, user: Principal, new: Question, mut change: Change) -> Result<Written, Stop> {
    held(&ctx, &user, &mut change, &new.package).await?;
    if let Some(bidder) = &new.bidder {
        let package: Option<String> = sqlx::query_scalar(OF_BIDDER).bind(bidder).fetch_optional(change.db()).await?;
        if package.as_ref() != Some(&new.package) {
            return Err(Refusal::new(StatusCode::NOT_FOUND, "Bidder not found for this package").into());
        }
    }
    let asked_at = match new.asked_at.filter(|at| !at.is_empty()) {
        Some(at) => at,
        None => now(&mut change).await?,
    };
    let question = new_id();
    sqlx::query(
        "INSERT INTO oe_bid_management_qa (id, created_at, updated_at, package_id, bidder_id, question, asked_at, \
         asked_by_email, answer, is_public, visible_to_bidder_ids) \
         SELECT $1, t, t, $2, $3, $4, $5, $6, '', $7, $8::text::json FROM clock_timestamp() t",
    )
    .bind(&question)
    .bind(&new.package)
    .bind(&new.bidder)
    .bind(&new.question)
    .bind(&asked_at)
    .bind(&new.asked_by)
    .bind(new.public)
    .bind(written_as(new.visible))
    .execute(change.db())
    .await?;
    let reply = records::question(change.db(), &question).await?.created();
    Ok(done(change, reply))
}

async fn answer_with_question(mut change: Change, update: Update, question: &str) -> Result<Written, Stop> {
    update.run(question, change.db()).await?;
    let reply = records::question(change.db(), question).await?;
    Ok(done(change, reply))
}

pub(crate) struct QuestionChange {
    question: Option<String>,
    answer: Option<String>,
    public: Option<bool>,
    visible: Option<Vec<String>>,
}

impl Input for QuestionChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            question: kept(fields.get("question", stripped(0, usize::MAX))?)?,
            answer: kept(fields.get("answer", stripped(0, usize::MAX))?)?,
            public: kept(fields.get("is_public", flag)?)?,
            visible: kept(fields.get("visible_to_bidder_ids", names)?)?,
        })
    }
}

pub(crate) async fn update_qa(
    ctx: Ctx,
    user: Principal,
    new: QuestionChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let question = ctx.id("qa_id")?;
    holding(&ctx, &user, &mut change, OF_QUESTION, question).await?;
    // Python updates by statement, so a value that is the same still moves `updated_at`.
    let mut update = Update::new(QUESTIONS);
    if let Some(text) = new.question {
        update.put("question", text, "");
    }
    if let Some(text) = new.answer {
        update.put("answer", text, "");
    }
    if let Some(public) = new.public {
        update.put("is_public", public, "");
    }
    if let Some(visible) = new.visible {
        update.put("visible_to_bidder_ids", written_as(visible), "::text::json");
    }
    answer_with_question(change, update, question).await
}

pub(crate) struct Answer {
    answer: String,
    by: Option<String>,
    public: Option<bool>,
    visible: Option<Vec<String>>,
}

impl Input for Answer {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            answer: fields.get("answer", stripped(1, usize::MAX))?.required()?,
            by: fields.get("answered_by", stripped(0, 36))?.optional(),
            public: fields.get("is_public", flag)?.optional(),
            visible: fields.get("visible_to_bidder_ids", names)?.optional(),
        })
    }
}

pub(crate) async fn answer_qa(ctx: Ctx, user: Principal, new: Answer, mut change: Change) -> Result<Written, Stop> {
    let question = ctx.id("qa_id")?;
    holding(&ctx, &user, &mut change, OF_QUESTION, question).await?;
    let listed: String =
        sqlx::query_scalar("SELECT visible_to_bidder_ids::text FROM oe_bid_management_qa WHERE id = $1 FOR UPDATE")
            .bind(question)
            .fetch_optional(change.db())
            .await?
            .ok_or(MISSING)?;
    let mut update = Update::new(QUESTIONS);
    update.put("answer", new.answer, "");
    update.put("answered_by", new.by, "");
    update.put("answered_at", now(&mut change).await?, "");
    if let Some(public) = new.public {
        update.put("is_public", public, "");
    }
    if let Some(visible) = new.visible {
        // Python leaves a list that is the same as it is stored.
        let same = json::list(&listed)?.iter().map(Value::as_str).eq(visible.iter().map(|name| Some(name.as_str())));
        if !same {
            update.put("visible_to_bidder_ids", written_as(visible), "::text::json");
        }
    }
    answer_with_question(change, update, question).await
}

#[derive(sqlx::FromRow)]
struct Weights {
    commercial_weight_pct: i32,
    technical_weight_pct: i32,
}

pub(crate) struct ComparisonChange {
    rule: Option<Map<String, Value>>,
    commercial: Option<i64>,
    technical: Option<i64>,
    recommended: Option<Option<String>>,
    reason: Option<String>,
}

impl Input for ComparisonChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let new = Self {
            rule: kept(fields.get("technical_scoring_rule", record)?)?,
            commercial: kept(fields.get("commercial_weight_pct", whole(0, 100))?)?,
            technical: kept(fields.get("technical_weight_pct", whole(0, 100))?)?,
            recommended: fields.get("recommended_bidder_id", id)?.sent(),
            reason: kept(fields.get("recommended_reason", stripped(0, usize::MAX))?)?,
        };
        if let (Some(commercial), Some(technical)) = (new.commercial, new.technical)
            && commercial + technical != 100
        {
            return Err(Stop::Forward("weights that the schema refuses"));
        }
        Ok(new)
    }
}

pub(crate) async fn update_comparison(
    ctx: Ctx,
    user: Principal,
    new: ComparisonChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let comparison = ctx.id("comparison_id")?;
    let held = holding(&ctx, &user, &mut change, OF_COMPARISON, comparison).await?;
    let stored: Weights = sqlx::query_as(
        "SELECT commercial_weight_pct, technical_weight_pct FROM oe_bid_management_comparison \
         WHERE id = $1 FOR UPDATE",
    )
    .bind(comparison)
    .fetch_optional(change.db())
    .await?
    .ok_or(MISSING)?;
    if new.commercial.is_some() || new.technical.is_some() {
        let total = new.commercial.unwrap_or(stored.commercial_weight_pct.into())
            + new.technical.unwrap_or(stored.technical_weight_pct.into());
        if total != 100 {
            let detail = format!("commercial_weight_pct + technical_weight_pct must equal 100 (got {total})");
            return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, detail).into());
        }
    }
    let mut update = Update::new(COMPARISONS);
    if let Some(rule) = new.rule {
        update.put("technical_scoring_rule", json::dumps(&Value::Object(rule)), "::text::json");
    }
    if let Some(weight) = new.commercial {
        update.put("commercial_weight_pct", weight, "");
    }
    if let Some(weight) = new.technical {
        update.put("technical_weight_pct", weight, "");
    }
    if let Some(bidder) = new.recommended {
        if let Some(id) = &bidder {
            let known: Option<String> = sqlx::query_scalar(OF_BIDDER).bind(id).fetch_optional(change.db()).await?;
            if known.is_none() {
                return Err(Stop::Forward("a bidder that the database refuses"));
            }
        }
        update.put("recommended_bidder_id", bidder, "");
    }
    if let Some(reason) = new.reason {
        update.put("recommended_reason", reason, "");
    }
    update.run(comparison, change.db()).await?;
    // There is one comparison to a package.
    let reply = leveling::reread(change.db(), &held.id).await?;
    Ok(done(change, reply))
}

pub(crate) struct AwardChange {
    amount: Option<Num>,
    currency: Option<String>,
    summary: Option<String>,
    signed_by: Option<Option<String>>,
    signed_at: Option<Option<String>>,
    template: Option<String>,
    notified_at: Option<Option<String>>,
}

impl Input for AwardChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            amount: kept(fields.get("awarded_amount", decimal(18, 2))?)?,
            currency: kept(fields.get("currency", stripped(0, 10))?)?,
            summary: kept(fields.get("decision_summary", stripped(0, usize::MAX))?)?,
            signed_by: fields.get("decision_signed_by", stripped(0, 36))?.sent(),
            signed_at: fields.get("decision_signed_at", stripped(0, 40))?.sent(),
            template: kept(fields.get("contract_template_ref", stripped(0, 255))?)?,
            notified_at: fields.get("notified_others_at", stripped(0, 40))?.sent(),
        })
    }
}

/// An award as the API writes it.
#[derive(sqlx::FromRow, Serialize)]
struct Award {
    id: String,
    package_id: String,
    awarded_bidder_id: String,
    awarded_amount: oe_core::Money,
    currency: String,
    decision_summary: String,
    decision_signed_by: Option<String>,
    decision_signed_at: Option<String>,
    contract_template_ref: String,
    notified_others_at: Option<String>,
    method: Option<String>,
    is_override: Option<bool>,
    recommended_bidder_id: Option<String>,
    #[serde(skip)]
    stored_basis: Option<String>,
    #[sqlx(skip)]
    basis: Option<Map<String, Value>>,
    created_at: String,
    updated_at: String,
}

const AWARD: &str = concat!(
    "SELECT a.id, a.package_id, a.awarded_bidder_id, a.awarded_amount, a.currency, a.decision_summary, ",
    "a.decision_signed_by, a.decision_signed_at, a.contract_template_ref, a.notified_others_at, a.method, ",
    "a.is_override, a.recommended_bidder_id, a.basis::text AS stored_basis, ",
    oe_core::moment!("a.created_at"),
    " AS created_at, ",
    oe_core::moment!("a.updated_at"),
    " AS updated_at FROM oe_bid_management_award a WHERE a.id = $1"
);

async fn award(change: &mut Change, award: &str) -> Outcome {
    let mut row: Award = sqlx::query_as(AWARD).bind(award).fetch_one(change.db()).await?;
    row.basis = match row.stored_basis.as_deref() {
        None | Some("null") => None,
        Some(text) => Some(json::record(text)?),
    };
    Reply::json(&row)
}

pub(crate) async fn update_award(
    ctx: Ctx,
    user: Principal,
    new: AwardChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("award_id")?;
    holding(&ctx, &user, &mut change, OF_AWARD, id).await?;
    let mut update = Update::new(AWARDS);
    if let Some(amount) = new.amount {
        update.put("awarded_amount", amount.to_string(), "::text::numeric");
    }
    if let Some(currency) = new.currency {
        update.put("currency", currency, "");
    }
    if let Some(summary) = new.summary {
        update.put("decision_summary", summary, "");
    }
    if let Some(by) = new.signed_by {
        update.put("decision_signed_by", by, "");
    }
    if let Some(at) = new.signed_at {
        update.put("decision_signed_at", at, "");
    }
    if let Some(template) = new.template {
        update.put("contract_template_ref", template, "");
    }
    if let Some(at) = new.notified_at {
        update.put("notified_others_at", at, "");
    }
    update.run(id, change.db()).await?;
    let reply = award(&mut change, id).await?;
    Ok(done(change, reply))
}

pub(crate) struct RejectionChange {
    code: Option<String>,
    reason: Option<String>,
    notified_at: Option<Option<String>>,
}

impl Input for RejectionChange {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let codes = one_of(&["price", "scope", "completeness", "qualification", "other"]);
        Ok(Self {
            code: kept(fields.get("rejection_code", codes)?)?,
            reason: kept(fields.get("rejection_reason", stripped(0, usize::MAX))?)?,
            notified_at: fields.get("notified_at", stripped(0, 40))?.sent(),
        })
    }
}

#[derive(sqlx::FromRow, Serialize)]
pub(crate) struct Rejection {
    id: String,
    package_id: String,
    bidder_id: String,
    rejection_code: String,
    rejection_reason: String,
    notified_at: Option<String>,
    created_at: String,
    updated_at: String,
}

pub(crate) const REJECTION: &str = concat!(
    "SELECT r.id, r.package_id, r.bidder_id, r.rejection_code, r.rejection_reason, r.notified_at, ",
    oe_core::moment!("r.created_at"),
    " AS created_at, ",
    oe_core::moment!("r.updated_at"),
    " AS updated_at FROM oe_bid_management_rejection r WHERE r.id = $1"
);

pub(crate) async fn update_rejection(
    ctx: Ctx,
    user: Principal,
    new: RejectionChange,
    mut change: Change,
) -> Result<Written, Stop> {
    let id = ctx.id("rejection_id")?;
    holding(&ctx, &user, &mut change, OF_REJECTION, id).await?;
    let mut update = Update::new(REJECTIONS);
    if let Some(code) = new.code {
        update.put("rejection_code", code, "");
    }
    if let Some(reason) = new.reason {
        update.put("rejection_reason", reason, "");
    }
    if let Some(at) = new.notified_at {
        update.put("notified_at", at, "");
    }
    update.run(id, change.db()).await?;
    let row: Rejection = sqlx::query_as(REJECTION).bind(id).fetch_one(change.db()).await?;
    let reply = Reply::json(&row)?;
    Ok(done(change, reply))
}
