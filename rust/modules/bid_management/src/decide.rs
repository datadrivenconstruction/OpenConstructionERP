//! The decisions of a tender: bids opened, a bid recorded, a bidder disqualified or rejected, an
//! award taken back and a scorecard kept. Every refusal but a state of the package is Python's.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Event, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Written,
    body::{amount, decimal, id, record, stripped},
    json, new_id,
    num::Num,
    text,
};
use serde_json::{Map, Value, json};

use crate::write::{
    Held, MISSING, OF_AWARD, OF_BIDDER, OF_REJECTION, REJECTION, Rejection, conflict, done, held, holding, names, now,
    written_as,
};
use crate::{packages, records};

const NAME: &str = "bid_management";

pub(crate) fn routes(module: Module) -> Module {
    let of = |permission| Access::NoProject {
        permission: Some(permission),
        reason: "the handler checks the project of the package",
    };
    macro_rules! path {
        ($rest:literal) => {
            concat!("/api/v1/bid-management/", $rest)
        };
    }
    module
        .write(
            "open_bids",
            Method::POST,
            path!("bid-packages/{package_id}/open-bids"),
            of("bid_management.open_bids"),
            State::On,
            open_bids,
        )
        .write_body(
            "record_scorecard",
            Method::POST,
            path!("bid-packages/{package_id}/scorecards"),
            of("bid_management.record_scorecard"),
            State::On,
            record_scorecard,
        )
        .write_body(
            "disqualify_bidder",
            Method::POST,
            path!("bidders/{bidder_id}/disqualify"),
            of("bid_management.disqualify_bidder"),
            State::On,
            disqualify_bidder,
        )
        .write_body(
            "create_submission",
            Method::POST,
            path!("submissions/"),
            of("bid_management.create"),
            State::On,
            create_submission,
        )
        .write_body(
            "create_rejection",
            Method::POST,
            path!("rejections/"),
            of("bid_management.create"),
            State::On,
            create_rejection,
        )
        .write(
            "notify_rejection",
            Method::POST,
            path!("rejections/{rejection_id}/notify"),
            of("bid_management.update"),
            State::On,
            notify_rejection,
        )
        .write(
            "delete_award",
            Method::DELETE,
            path!("awards/{award_id}"),
            of("bid_management.delete"),
            State::On,
            delete_award,
        )
}

/// A change that one event tells.
fn told(change: Change, reply: Reply, name: &'static str, package: &str, data: Value) -> Written {
    let event = Event { name, source_module: NAME, object: format!("bid_package:{package}"), data };
    change.done(reply, History::Silent("Python keeps none"), Events::Send(vec![event]))
}

// ── Opening the bids ─────────────────────────────────────────────────────────

/// A stored number, an empty one being nothing.
fn number(stored: Option<&str>) -> Result<Num, Stop> {
    const UNREAD: Stop = Stop::Forward("a stored number of another shape");
    let stored = stored.filter(|stored| !stored.is_empty()).unwrap_or("0");
    Num::read(stored)?.ok_or(UNREAD)
}

fn positive(stored: Option<&str>) -> Result<bool, Stop> {
    Ok(number(stored)?.compare(number(None)?)?.is_gt())
}

/// `part` of `whole` in percent, to two places and half even.
fn share(part: usize, whole: usize) -> String {
    let (scaled, whole) = (part * 10_000, whole.max(1));
    let (mut cents, rest) = (scaled / whole, scaled % whole);
    if 2 * rest > whole || 2 * rest == whole && cents % 2 == 1 {
        cents += 1;
    }
    format!("{}.{:02}", cents / 100, cents % 100)
}

/// Whether `$1`, a deadline, and `$2`, when a bid came in, are written in a form read here; whether the
/// bid is late; and whether the deadline has passed. A date alone runs to the end of its day.
const TIMES: &str = "SELECT bool_and(v IS NULL OR v = '' OR v ~ \
     '^\\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\\d|3[01])([T ]([01]\\d|2[0-3]):[0-5]\\d(:[0-5]\\d(\\.\\d{1,6})?)?\
(Z|[+-]([01]\\d):[0-5]\\d)?)?$') FROM unnest(ARRAY[$1::text, $2::text]) v";
const LATE: &str = "SELECT coalesce(s > d, false), coalesce(clock_timestamp() > d, false) FROM (SELECT \
     (CASE WHEN length($1::text) = 10 THEN $1 || 'T23:59:59.999999+00:00' \
      WHEN $1 ~ '(Z|[+-]\\d\\d:\\d\\d)$' THEN $1 ELSE nullif($1, '') || '+00:00' END)::timestamptz AS d, \
     (CASE WHEN length($2::text) = 10 THEN $2 || 'T00:00:00+00:00' \
      WHEN $2 ~ '(Z|[+-]\\d\\d:\\d\\d)$' THEN $2 ELSE nullif($2, '') || '+00:00' END)::timestamptz AS s) t";

async fn times(change: &mut Change, deadline: Option<&str>, submitted: Option<&str>) -> Result<(bool, bool), Stop> {
    let read: bool = sqlx::query_scalar(TIMES).bind(deadline).bind(submitted).fetch_one(change.db()).await?;
    if !read {
        return Err(Stop::Forward("a moment written in another form"));
    }
    Ok(sqlx::query_as(LATE).bind(deadline).bind(submitted).fetch_one(change.db()).await?)
}

#[derive(sqlx::FromRow)]
struct Bid {
    id: String,
    submitted_at: Option<String>,
    currency: String,
}

#[derive(sqlx::FromRow)]
struct Priced {
    line_item_id: Option<String>,
    unit_price: Option<String>,
    quantity_priced: Option<String>,
    total_price: Option<String>,
}

async fn open_bids(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let package = ctx.id("package_id")?.to_owned();
    let held = held(&ctx, &user, &mut change, &package).await?;
    let code = text::py_strip(&held.currency).to_uppercase();
    if code.is_empty() {
        return Err(conflict(json!({
            "code": "bid_package_currency_required",
            "message": "Set the bid package currency first.",
        })));
    }
    match held.status.as_str() {
        "published" => {
            sqlx::query(
                "UPDATE oe_bid_management_package SET status = 'open', updated_at = clock_timestamp() WHERE id = $1",
            )
            .bind(&package)
            .execute(change.db())
            .await?;
        }
        "open" => {}
        other => {
            let detail = format!("Cannot open bids from status '{other}'");
            return Err(conflict(detail));
        }
    }
    let cutoff = now(&mut change).await?;
    let deadline: Option<String> =
        sqlx::query_scalar("SELECT submission_deadline FROM oe_bid_management_package WHERE id = $1")
            .bind(&package)
            .fetch_one(change.db())
            .await?;
    let mandatory: Vec<String> =
        sqlx::query_scalar("SELECT id FROM oe_bid_management_line_item WHERE package_id = $1 AND is_mandatory")
            .bind(&package)
            .fetch_all(change.db())
            .await?;
    let invitations: Vec<(String, String)> = sqlx::query_as(
        "SELECT id, status FROM oe_bid_management_invitation WHERE package_id = $1 ORDER BY id FOR UPDATE",
    )
    .bind(&package)
    .fetch_all(change.db())
    .await?;
    for (invitation, status) in &invitations {
        let bid: Option<Bid> = sqlx::query_as(
            "SELECT id, submitted_at, currency FROM oe_bid_management_submission WHERE invitation_id = $1 FOR UPDATE",
        )
        .bind(invitation)
        .fetch_optional(change.db())
        .await?;
        let next = if let Some(bid) = bid {
            let prices: Vec<Priced> = sqlx::query_as(
                "SELECT line_item_id, unit_price, quantity_priced, total_price \
                 FROM oe_bid_management_submission_line WHERE submission_id = $1",
            )
            .bind(&bid.id)
            .fetch_all(change.db())
            .await?;
            let (late, _) = times(&mut change, deadline.as_deref(), bid.submitted_at.as_deref()).await?;
            let mut priced: Vec<&str> = Vec::new();
            let mut total = number(None)?;
            for price in &prices {
                total = total
                    .plus(number(price.unit_price.as_deref())?.times(number(price.quantity_priced.as_deref())?)?)?;
                if (positive(price.unit_price.as_deref())? || positive(price.total_price.as_deref())?)
                    && let Some(line) = &price.line_item_id
                {
                    priced.push(line);
                }
            }
            let matched = mandatory.iter().filter(|line| priced.contains(&line.as_str())).count();
            let offered = text::py_strip(&bid.currency).to_uppercase();
            let valid = !late
                && offered == code
                && matched == mandatory.len()
                && total.round_even(2)?.compare(number(None)?)?.is_gt();
            let complete = if mandatory.is_empty() { "100.00".to_owned() } else { share(matched, mandatory.len()) };
            sqlx::query(
                "UPDATE oe_bid_management_submission SET is_valid = $2, open_after_deadline = $3, \
                 completeness_score = $4, updated_at = clock_timestamp() WHERE id = $1 \
                 AND (is_valid, open_after_deadline, completeness_score) IS DISTINCT FROM ($2, $3, $4)",
            )
            .bind(&bid.id)
            .bind(valid)
            .bind(late)
            .bind(complete)
            .execute(change.db())
            .await?;
            matches!(status.as_str(), "sent" | "opened").then_some("submitted")
        } else {
            let (_, passed) = times(&mut change, deadline.as_deref(), None).await?;
            (passed && !matches!(status.as_str(), "submitted" | "declined" | "expired")).then_some("expired")
        };
        if let Some(next) = next {
            sqlx::query(
                "UPDATE oe_bid_management_invitation SET status = $2, updated_at = clock_timestamp() WHERE id = $1",
            )
            .bind(invitation)
            .bind(next)
            .execute(change.db())
            .await?;
        }
    }
    let reply = packages::reread(change.db(), &package).await?;
    let data = json!({
        "package_id": package,
        "project_id": text::id(held.project_id)?,
        "invitation_count": invitations.len(),
        "opened_at": cutoff,
    });
    Ok(told(change, reply, "bid_management.bids.opened", &package, data))
}

// ── A scorecard ──────────────────────────────────────────────────────────────

struct Scorecard {
    bidder: String,
    scores: [Num; 4],
    notes: String,
}

impl Input for Scorecard {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let from_nothing = |value: &Value| amount(value).filter(|score| !score.is_negative());
        let narrow = |value: &Value| decimal(8, 4)(value).filter(|score| !score.is_negative());
        let nothing = number(None)?;
        Ok(Self {
            bidder: fields.get("bidder_id", id)?.required()?,
            scores: [
                fields.get("on_time_score", from_nothing)?.or(nothing)?,
                fields.get("quality_score", from_nothing)?.or(nothing)?,
                fields.get("safety_score", from_nothing)?.or(nothing)?,
                fields.get("commercial_score", narrow)?.or(nothing)?,
            ],
            notes: fields.get("notes", stripped(0, usize::MAX))?.or(String::new())?,
        })
    }
}

async fn record_scorecard(ctx: Ctx, user: Principal, new: Scorecard, mut change: Change) -> Result<Written, Stop> {
    let package = ctx.id("package_id")?.to_owned();
    let held: Held = held(&ctx, &user, &mut change, &package).await?;
    bidder_of(&mut change, &new.bidder, &package).await?;
    let hundred = number(Some("100"))?;
    let mut scores = [number(None)?; 4];
    for (kept, score) in scores.iter_mut().zip(new.scores) {
        *kept = if score.compare(hundred)?.is_gt() { hundred } else { score.round_even(2)? };
    }
    let [on_time, quality, safety, commercial] = scores;
    let composite =
        on_time.plus(quality)?.plus(safety)?.plus(commercial)?.times(number(Some("0.25"))?)?.round_even(2)?;
    let mut metadata = json::record(&held.metadata)?;
    let mut cards = match metadata.get("scorecards") {
        None | Some(Value::Null) => Vec::new(),
        Some(Value::Array(cards)) => cards.clone(),
        Some(_) => return Err(Stop::Forward("scorecards of another shape")),
    };
    let mut card = Map::new();
    for (name, value) in [
        ("bidder_id", new.bidder.clone()),
        ("on_time_score", on_time.to_string()),
        ("quality_score", quality.to_string()),
        ("safety_score", safety.to_string()),
        ("commercial_score", commercial.to_string()),
        ("composite_score", composite.to_string()),
        ("notes", new.notes),
        ("recorded_at", now(&mut change).await?),
    ] {
        card.insert(name.to_owned(), Value::String(value));
    }
    cards.push(Value::Object(card.clone()));
    metadata.insert("scorecards".to_owned(), Value::Array(cards));
    sqlx::query(
        "UPDATE oe_bid_management_package SET metadata = $2::text::json, updated_at = clock_timestamp() \
         WHERE id = $1",
    )
    .bind(&package)
    .bind(json::dumps(&Value::Object(metadata)))
    .execute(change.db())
    .await?;
    let mut data = Map::new();
    data.insert("package_id".to_owned(), Value::String(package.clone()));
    for name in ["bidder_id", "composite_score", "on_time_score", "quality_score", "safety_score", "commercial_score"] {
        data.insert(name.to_owned(), card.get(name).cloned().unwrap_or_default());
    }
    let reply = Reply::json(&card)?.created();
    Ok(told(change, reply, "bid_management.subcontractor.scored", &package, Value::Object(data)))
}

// ── Bidders ──────────────────────────────────────────────────────────────────

/// A bidder of another package is not found.
async fn bidder_of(change: &mut Change, bidder: &str, package: &str) -> Result<(), Stop> {
    let found: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM oe_bid_management_bidder WHERE id = $1 AND package_id = $2 FOR UPDATE")
            .bind(bidder)
            .bind(package)
            .fetch_optional(change.db())
            .await?;
    found.ok_or(MISSING)?;
    Ok(())
}

struct Reason(String);

impl Input for Reason {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("reason", stripped(1, usize::MAX))?.required()?))
    }
}

async fn disqualify_bidder(ctx: Ctx, user: Principal, new: Reason, mut change: Change) -> Result<Written, Stop> {
    let bidder = ctx.id("bidder_id")?.to_owned();
    let held = holding(&ctx, &user, &mut change, OF_BIDDER, &bidder).await?;
    held.undecided("bidders", "changed")?;
    let company: String = sqlx::query_scalar(
        "UPDATE oe_bid_management_bidder SET status = 'disqualified', disqualification_reason = $2, \
         updated_at = clock_timestamp() WHERE id = $1 RETURNING company_name",
    )
    .bind(&bidder)
    .bind(&new.0)
    .fetch_one(change.db())
    .await?;
    let reply = records::bidder(change.db(), &bidder).await?;
    let data = json!({
        "package_id": held.id,
        "bidder_id": bidder,
        "company_name": company,
        "reason": new.0,
    });
    Ok(told(change, reply, "bid_management.bidder.disqualified", &held.id, data))
}

// ── A new bid ────────────────────────────────────────────────────────────────

struct NewBid {
    invitation: String,
    bidder: String,
    submitted: Option<String>,
    total: Option<Num>,
    currency: String,
    notes: String,
    exclusions: Vec<String>,
    qualifications: Vec<String>,
    envelope: Map<String, Value>,
}

impl Input for NewBid {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            invitation: fields.get("invitation_id", id)?.required()?,
            bidder: fields.get("bidder_id", id)?.required()?,
            submitted: fields.get("submitted_at", stripped(0, 40))?.optional(),
            total: fields.get("total_amount", decimal(18, 2))?.sent().map(|sent| sent.ok_or(MISSING)).transpose()?,
            currency: fields.get("currency", stripped(0, 10))?.or(String::new())?,
            notes: fields.get("notes_to_owner", stripped(0, usize::MAX))?.or(String::new())?,
            exclusions: fields.get("exclusions", names)?.or(Vec::new())?,
            qualifications: fields.get("qualifications", names)?.or(Vec::new())?,
            envelope: fields.get("envelope_payload", record)?.or(Map::new())?,
        })
    }
}

async fn create_submission(ctx: Ctx, user: Principal, new: NewBid, mut change: Change) -> Result<Written, Stop> {
    let query = "SELECT package_id FROM oe_bid_management_invitation WHERE id = $1";
    let held = holding(&ctx, &user, &mut change, query, &new.invitation).await?;
    let taken: bool =
        sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_bid_management_submission WHERE invitation_id = $1)")
            .bind(&new.invitation)
            .fetch_one(change.db())
            .await?;
    if taken || !matches!(held.status.as_str(), "published" | "open") {
        return Err(MISSING);
    }
    bidder_of(&mut change, &new.bidder, &held.id).await?;
    let at = match new.submitted.filter(|sent| !sent.is_empty()) {
        Some(at) => at,
        None => now(&mut change).await?,
    };
    let total = new.total.map_or_else(|| "0".to_owned(), |total| total.to_string());
    let bid = new_id();
    sqlx::query(
        "INSERT INTO oe_bid_management_submission (id, created_at, updated_at, invitation_id, bidder_id, \
         submitted_at, total_amount, currency, completeness_score, notes_to_owner, exclusions, qualifications, \
         is_valid, open_after_deadline, envelope_payload) SELECT $1, t, t, $2, $3, $4, $5, $6, '0', $7, \
         $8::text::json, $9::text::json, false, false, $10::text::json FROM clock_timestamp() t",
    )
    .bind(&bid)
    .bind(&new.invitation)
    .bind(&new.bidder)
    .bind(&at)
    .bind(&total)
    .bind(&new.currency)
    .bind(&new.notes)
    .bind(written_as(new.exclusions))
    .bind(written_as(new.qualifications))
    .bind(json::dumps(&Value::Object(new.envelope)))
    .execute(change.db())
    .await?;
    sqlx::query(
        "UPDATE oe_bid_management_invitation SET submission_received_at = $2, \
         status = CASE WHEN status IN ('sent', 'opened') THEN 'submitted' ELSE status END, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&new.invitation)
    .bind(&at)
    .execute(change.db())
    .await?;
    let reply = records::submission(change.db(), &bid).await?.created();
    let data = json!({
        "package_id": held.id,
        "invitation_id": new.invitation,
        "submission_id": bid,
        "bidder_id": new.bidder,
        "total_amount": total,
        "currency": new.currency,
    });
    Ok(told(change, reply, "bid_management.submission.received", &held.id, data))
}

// ── Rejections ───────────────────────────────────────────────────────────────

struct NewRejection {
    package: String,
    bidder: String,
    code: String,
    reason: String,
}

impl Input for NewRejection {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let codes = |value: &Value| {
            stripped(0, usize::MAX)(value)
                .filter(|code| ["price", "scope", "completeness", "qualification", "other"].contains(&code.as_str()))
        };
        Ok(Self {
            package: fields.get("package_id", id)?.required()?,
            bidder: fields.get("bidder_id", id)?.required()?,
            code: fields.get("rejection_code", codes)?.or("other".to_owned())?,
            reason: fields.get("rejection_reason", stripped(0, usize::MAX))?.or(String::new())?,
        })
    }
}

async fn create_rejection(ctx: Ctx, user: Principal, new: NewRejection, mut change: Change) -> Result<Written, Stop> {
    held(&ctx, &user, &mut change, &new.package).await?;
    bidder_of(&mut change, &new.bidder, &new.package).await?;
    let rejection = new_id();
    sqlx::query(
        "INSERT INTO oe_bid_management_rejection (id, created_at, updated_at, package_id, bidder_id, \
         rejection_code, rejection_reason) SELECT $1, t, t, $2, $3, $4, $5 FROM clock_timestamp() t",
    )
    .bind(&rejection)
    .bind(&new.package)
    .bind(&new.bidder)
    .bind(&new.code)
    .bind(&new.reason)
    .execute(change.db())
    .await?;
    let row: Rejection = sqlx::query_as(REJECTION).bind(&rejection).fetch_one(change.db()).await?;
    let reply = Reply::json(&row)?.created();
    let data = json!({
        "package_id": new.package,
        "bidder_id": new.bidder,
        "rejection_code": new.code,
        "reason": new.reason,
    });
    Ok(told(change, reply, "bid_management.package.rejected", &new.package, data))
}

async fn notify_rejection(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let rejection = ctx.id("rejection_id")?.to_owned();
    let held = holding(&ctx, &user, &mut change, OF_REJECTION, &rejection).await?;
    let at = now(&mut change).await?;
    let (bidder, code, reason): (String, String, String) = sqlx::query_as(
        "UPDATE oe_bid_management_rejection SET notified_at = $2, updated_at = clock_timestamp() \
         WHERE id = $1 RETURNING bidder_id, rejection_code, rejection_reason",
    )
    .bind(&rejection)
    .bind(&at)
    .fetch_one(change.db())
    .await?;
    let row: Rejection = sqlx::query_as(REJECTION).bind(&rejection).fetch_one(change.db()).await?;
    let reply = Reply::json(&row)?;
    let data = json!({
        "package_id": held.id,
        "bidder_id": text::id(bidder)?,
        "rejection_id": rejection,
        "rejection_code": code,
        "reason": reason,
        "notified_at": at,
    });
    Ok(told(change, reply, "bid_management.bidder.rejected", &held.id, data))
}

// ── An award taken back ──────────────────────────────────────────────────────

async fn delete_award(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    let award = ctx.id("award_id")?.to_owned();
    let held = holding(&ctx, &user, &mut change, OF_AWARD, &award).await?;
    let ordered: bool = sqlx::query_scalar(
        "SELECT EXISTS (SELECT 1 FROM oe_procurement_po WHERE project_id = $1 \
         AND metadata::jsonb ->> 'bid_package_id' = $2 AND status <> 'cancelled')",
    )
    .bind(&held.project_id)
    .bind(&held.id)
    .fetch_one(change.db())
    .await?;
    if ordered {
        return Err(Stop::Forward("a purchase order stands on this award"));
    }
    sqlx::query("DELETE FROM oe_bid_management_award WHERE id = $1").bind(&award).execute(change.db()).await?;
    if held.status != "awarded" {
        return Ok(done(change, Reply::nothing()));
    }
    sqlx::query(
        "UPDATE oe_bid_management_package SET status = 'closed', awarded_at = NULL, \
         updated_at = clock_timestamp() WHERE id = $1",
    )
    .bind(&held.id)
    .execute(change.db())
    .await?;
    let data = json!({ "package_id": held.id, "award_id": award, "reverted_to": "closed" });
    Ok(told(change, Reply::nothing(), "bid_management.award.deleted", &held.id, data))
}
