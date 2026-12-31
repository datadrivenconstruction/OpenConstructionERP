//! The lists under a package: scope lines, bidders, invitations, submissions and questions.

use oe_core::{
    Ctx, Money, Outcome, Principal, Reply, Stop, ask,
    json::{list, record},
    moment,
    text::id,
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::PgConnection;

use crate::{asked, opened};

#[derive(sqlx::FromRow, Serialize)]
pub(crate) struct Line {
    pub id: String,
    package_id: String,
    pub code: String,
    pub description: String,
    pub unit: String,
    pub quantity: Money,
    alternative_allowed: bool,
    order_index: i32,
    parent_line_id: Option<String>,
    spec_attachment_url: Option<String>,
    pub is_mandatory: bool,
    boq_position_id: Option<String>,
    cost_line_id: Option<String>,
    created_at: String,
    updated_at: String,
}

macro_rules! lined {
    ($rest:literal) => {
        concat!(
            "SELECT l.id, l.package_id, l.code, l.description, l.unit, l.quantity, l.alternative_allowed, ",
            "l.order_index, l.parent_line_id, l.spec_attachment_url, l.is_mandatory, l.boq_position_id, ",
            "l.cost_line_id, ",
            moment!("l.created_at"),
            " AS created_at, ",
            moment!("l.updated_at"),
            " AS updated_at FROM oe_bid_management_line_item l WHERE ",
            $rest
        )
    };
}

const LINES: &str = lined!("l.package_id = $1 ORDER BY l.order_index, l.code");
pub(crate) const TENDER_LINES: &str = lined!("l.package_id = $1 ORDER BY l.order_index, l.id");

/// One line as the transaction of a write has left it.
pub(crate) async fn line(db: &mut PgConnection, line: &str) -> Result<Value, Stop> {
    let row: Line = sqlx::query_as(lined!("l.id = $1")).bind(line).fetch_one(db).await?;
    value(&row)
}

fn value(row: &impl Serialize) -> Result<Value, Stop> {
    serde_json::to_value(row).map_err(|_| Stop::Forward("a record that cannot be written"))
}

pub(crate) async fn lines_of(ctx: &Ctx, package: &str) -> Result<Vec<Line>, Stop> {
    Ok(sqlx::query_as(LINES).bind(package).fetch_all(&ctx.pool).await?)
}

pub(crate) async fn lines(ctx: Ctx, user: Principal) -> Outcome {
    let package = asked(&ctx, "package_id")?;
    opened(&ctx, &user, package).await?;
    Reply::json(&lines_of(&ctx, package).await?)
}

#[derive(sqlx::FromRow, Serialize)]
pub(crate) struct Bidder {
    pub id: String,
    package_id: String,
    pub company_name: String,
    contact_name: String,
    contact_email: String,
    contact_phone: String,
    country: String,
    pub status: String,
    disqualification_reason: Option<String>,
    notes: String,
    subcontractor_id: Option<String>,
    contact_id: Option<String>,
    withdrawn_at: Option<String>,
    withdrawn_reason: Option<String>,
    created_at: String,
    updated_at: String,
}

macro_rules! invitees {
    ($rest:literal) => {
        concat!(
            "SELECT b.id, b.package_id, b.company_name, b.contact_name, b.contact_email, b.contact_phone, ",
            "b.country, b.status, b.disqualification_reason, b.notes, b.subcontractor_id, b.contact_id, ",
            "b.withdrawn_at, b.withdrawn_reason, ",
            moment!("b.created_at"),
            " AS created_at, ",
            moment!("b.updated_at"),
            " AS updated_at FROM oe_bid_management_bidder b WHERE ",
            $rest
        )
    };
}

const BIDDERS: &str = invitees!("b.package_id = $1");
pub(crate) const TENDER_BIDDERS: &str = invitees!("b.package_id = $1 ORDER BY b.created_at");

pub(crate) async fn bidder(db: &mut PgConnection, bidder: &str) -> Outcome {
    let row: Bidder = sqlx::query_as(invitees!("b.id = $1")).bind(bidder).fetch_one(db).await?;
    Reply::json(&row)
}

pub(crate) async fn bidders_of(ctx: &Ctx, package: &str) -> Result<Vec<Bidder>, Stop> {
    Ok(sqlx::query_as(BIDDERS).bind(package).fetch_all(&ctx.pool).await?)
}

pub(crate) async fn bidders(ctx: Ctx, user: Principal) -> Outcome {
    let package = asked(&ctx, "package_id")?;
    opened(&ctx, &user, package).await?;
    Reply::json(&bidders_of(&ctx, package).await?)
}

/// The token of the bidder's link and the draft behind it stay in the database.
#[derive(sqlx::FromRow, Serialize)]
pub(crate) struct Invitation {
    pub id: String,
    package_id: String,
    bidder_ref_id: Option<String>,
    invitee_email: String,
    invitee_company_name: String,
    sent_at: Option<String>,
    opened_at: Option<String>,
    submission_received_at: Option<String>,
    declined_at: Option<String>,
    decline_reason: Option<String>,
    status: String,
    expires_at: Option<String>,
    revoked_at: Option<String>,
    draft_saved_at: Option<String>,
    created_at: String,
    updated_at: String,
}

macro_rules! invited {
    ($rest:literal) => {
        concat!(
            "SELECT i.id, i.package_id, i.bidder_ref_id, i.invitee_email, i.invitee_company_name, i.sent_at, ",
            "i.opened_at, i.submission_received_at, i.declined_at, i.decline_reason, i.status, i.expires_at, ",
            "i.revoked_at, i.draft_saved_at, ",
            moment!("i.created_at"),
            " AS created_at, ",
            moment!("i.updated_at"),
            " AS updated_at FROM oe_bid_management_invitation i WHERE ",
            $rest
        )
    };
}

const INVITATIONS: &str = invited!("i.package_id = $1 AND ($2::text IS NULL OR i.status = $2)");
const INVITATION: &str = invited!("i.id = $1");
pub(crate) const TENDER_INVITATIONS: &str = invited!("i.package_id = $1 ORDER BY i.created_at");

/// One invitation as the transaction of a write has left it.
pub(crate) async fn invitation(db: &mut PgConnection, invitation: &str) -> Outcome {
    let row: Invitation = sqlx::query_as(INVITATION).bind(invitation).fetch_one(db).await?;
    Reply::json(&row)
}

pub(crate) async fn invitations(ctx: Ctx, user: Principal) -> Outcome {
    let package = asked(&ctx, "package_id")?;
    let status = ctx.query("status");
    if status.is_some_and(|status| status.contains('\0')) {
        return Err(Stop::Forward("a filter that the database refuses"));
    }
    opened(&ctx, &user, package).await?;
    let rows: Vec<Invitation> = sqlx::query_as(INVITATIONS).bind(package).bind(status).fetch_all(&ctx.pool).await?;
    Reply::json(&rows)
}

#[derive(sqlx::FromRow)]
pub(crate) struct SubmissionRow {
    id: String,
    invitation_id: String,
    bidder_id: String,
    submitted_at: Option<String>,
    total_amount: Money,
    currency: String,
    completeness_score: Money,
    notes_to_owner: String,
    exclusions: String,
    qualifications: String,
    is_valid: bool,
    open_after_deadline: bool,
    envelope_payload: String,
    validity_days: Option<i32>,
    exchange_rate: Option<Money>,
    exchange_rate_date: Option<String>,
    exchange_rate_source: Option<String>,
    admitted_by: Option<String>,
    admitted_at: Option<String>,
    admission_reason: Option<String>,
    late_reason: Option<String>,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
pub(crate) struct Submission {
    pub id: String,
    invitation_id: String,
    bidder_id: String,
    submitted_at: Option<String>,
    total_amount: Money,
    currency: String,
    completeness_score: Money,
    notes_to_owner: String,
    exclusions: Vec<Value>,
    qualifications: Vec<Value>,
    is_valid: bool,
    open_after_deadline: bool,
    envelope_payload: Map<String, Value>,
    validity_days: Option<i32>,
    exchange_rate: Option<Money>,
    exchange_rate_date: Option<String>,
    exchange_rate_source: Option<String>,
    admitted_by: Option<String>,
    admitted_at: Option<String>,
    admission_reason: Option<String>,
    late_reason: Option<String>,
    created_at: String,
    updated_at: String,
}

impl Submission {
    pub(crate) fn new(row: SubmissionRow) -> Result<Self, Stop> {
        Ok(Self {
            id: id(row.id)?,
            invitation_id: id(row.invitation_id)?,
            bidder_id: id(row.bidder_id)?,
            submitted_at: row.submitted_at,
            total_amount: row.total_amount,
            currency: row.currency,
            completeness_score: row.completeness_score,
            notes_to_owner: row.notes_to_owner,
            exclusions: list(&row.exclusions)?,
            qualifications: list(&row.qualifications)?,
            is_valid: row.is_valid,
            open_after_deadline: row.open_after_deadline,
            envelope_payload: record(&row.envelope_payload)?,
            validity_days: row.validity_days,
            exchange_rate: row.exchange_rate,
            exchange_rate_date: row.exchange_rate_date,
            exchange_rate_source: row.exchange_rate_source,
            admitted_by: row.admitted_by,
            admitted_at: row.admitted_at,
            admission_reason: row.admission_reason,
            late_reason: row.late_reason,
            created_at: row.created_at,
            updated_at: row.updated_at,
        })
    }
}

macro_rules! submitted {
    ($rest:literal) => {
        concat!(
            "SELECT s.id, s.invitation_id, s.bidder_id, s.submitted_at, s.total_amount, s.currency, ",
            "s.completeness_score, s.notes_to_owner, s.exclusions::text AS exclusions, ",
            "s.qualifications::text AS qualifications, s.is_valid, s.open_after_deadline, ",
            "s.envelope_payload::text AS envelope_payload, s.validity_days, s.exchange_rate, ",
            "s.exchange_rate_date, s.exchange_rate_source, s.admitted_by, s.admitted_at, s.admission_reason, ",
            "s.late_reason, ",
            moment!("s.created_at"),
            " AS created_at, ",
            moment!("s.updated_at"),
            " AS updated_at FROM oe_bid_management_submission s ",
            $rest
        )
    };
}

const SUBMISSIONS: &str =
    submitted!("JOIN oe_bid_management_invitation i ON i.id = s.invitation_id WHERE i.package_id = $1");
pub(crate) const OF_INVITATIONS: &str = submitted!("WHERE s.invitation_id = ANY($1) ORDER BY s.created_at");

pub(crate) async fn submission(db: &mut PgConnection, submission: &str) -> Outcome {
    let row: SubmissionRow = sqlx::query_as(submitted!("WHERE s.id = $1")).bind(submission).fetch_one(db).await?;
    Reply::json(&Submission::new(row)?)
}

pub(crate) async fn submissions(ctx: Ctx, user: Principal) -> Outcome {
    let package = asked(&ctx, "package_id")?;
    opened(&ctx, &user, package).await?;
    let rows: Vec<SubmissionRow> = sqlx::query_as(SUBMISSIONS).bind(package).fetch_all(&ctx.pool).await?;
    Reply::json(&rows.into_iter().map(Submission::new).collect::<Result<Vec<_>, _>>()?)
}

#[derive(sqlx::FromRow, Serialize)]
pub(crate) struct SubmissionLine {
    id: String,
    pub submission_id: String,
    pub line_item_id: Option<String>,
    description: Option<String>,
    unit: Option<String>,
    unit_conversion_factor: Option<Money>,
    pub unit_price: Money,
    pub quantity_priced: Money,
    pub total_price: Money,
    pub alternative_offered: bool,
    alternative_description: String,
    pub comment: String,
    pub inclusion_status: String,
    pub prevailing_wage_applicable: bool,
    created_at: String,
    updated_at: String,
}

macro_rules! priced {
    ($rest:literal) => {
        concat!(
            "SELECT l.id, l.submission_id, l.line_item_id, l.description, l.unit, l.unit_conversion_factor, ",
            "l.unit_price, l.quantity_priced, l.total_price, l.alternative_offered, l.alternative_description, ",
            "l.comment, l.inclusion_status, l.prevailing_wage_applicable, ",
            moment!("l.created_at"),
            " AS created_at, ",
            moment!("l.updated_at"),
            " AS updated_at FROM oe_bid_management_submission_line l WHERE ",
            $rest
        )
    };
}

const OF_SUBMISSION: &str = priced!("l.submission_id = $1");

pub(crate) async fn submission_line(db: &mut PgConnection, line: &str) -> Result<Value, Stop> {
    let row: SubmissionLine = sqlx::query_as(priced!("l.id = $1")).bind(line).fetch_one(db).await?;
    value(&row)
}
pub(crate) const OF_SUBMISSIONS: &str = priced!("l.submission_id = ANY($1)");

pub(crate) async fn submission_lines(ctx: Ctx, user: Principal) -> Outcome {
    let submission = asked(&ctx, "submission_id")?;
    let package: Option<String> = sqlx::query_scalar(
        "SELECT i.package_id FROM oe_bid_management_submission s \
         JOIN oe_bid_management_invitation i ON i.id = s.invitation_id \
         JOIN oe_bid_management_package p ON p.id = i.package_id AND p.legacy_source IS NULL WHERE s.id = $1",
    )
    .bind(submission)
    .fetch_optional(&ctx.pool)
    .await?;
    // Python writes this refusal in the language of the request.
    let package = package.ok_or(Stop::Forward("an unknown submission"))?;
    opened(&ctx, &user, &package).await?;
    let rows: Vec<SubmissionLine> = sqlx::query_as(OF_SUBMISSION).bind(submission).fetch_all(&ctx.pool).await?;
    Reply::json(&rows)
}

#[derive(sqlx::FromRow)]
pub(crate) struct QuestionRow {
    id: String,
    package_id: String,
    bidder_id: Option<String>,
    question: String,
    asked_at: Option<String>,
    asked_by_email: String,
    answer: String,
    answered_at: Option<String>,
    answered_by: Option<String>,
    is_public: bool,
    visible_to_bidder_ids: String,
    created_at: String,
    updated_at: String,
}

#[derive(Serialize)]
pub(crate) struct Question {
    id: String,
    package_id: String,
    bidder_id: Option<String>,
    question: String,
    asked_at: Option<String>,
    asked_by_email: String,
    answer: String,
    answered_at: Option<String>,
    answered_by: Option<String>,
    is_public: bool,
    visible_to_bidder_ids: Vec<Value>,
    created_at: String,
    updated_at: String,
}

macro_rules! asked_of {
    ($rest:literal) => {
        concat!(
            "SELECT q.id, q.package_id, q.bidder_id, q.question, q.asked_at, q.asked_by_email, q.answer, ",
            "q.answered_at, q.answered_by, q.is_public, q.visible_to_bidder_ids::text AS visible_to_bidder_ids, ",
            moment!("q.created_at"),
            " AS created_at, ",
            moment!("q.updated_at"),
            " AS updated_at FROM oe_bid_management_qa q WHERE ",
            $rest
        )
    };
}

const QUESTIONS: &str = asked_of!("q.package_id = $1 ORDER BY q.created_at");
const QUESTION: &str = asked_of!("q.id = $1");
pub(crate) const TENDER_QUESTIONS: &str = asked_of!("q.package_id = $1 ORDER BY q.asked_at, q.id");

/// One question as the transaction of a write has left it.
pub(crate) async fn question(db: &mut PgConnection, question: &str) -> Outcome {
    let row: QuestionRow = sqlx::query_as(QUESTION).bind(question).fetch_one(db).await?;
    Reply::json(&Question::new(row)?)
}

impl Question {
    pub(crate) fn new(row: QuestionRow) -> Result<Self, Stop> {
        Ok(Self {
            id: id(row.id)?,
            package_id: id(row.package_id)?,
            bidder_id: row.bidder_id.map(id).transpose()?,
            question: row.question,
            asked_at: row.asked_at,
            asked_by_email: row.asked_by_email,
            answer: row.answer,
            answered_at: row.answered_at,
            answered_by: row.answered_by,
            is_public: row.is_public,
            visible_to_bidder_ids: list(&row.visible_to_bidder_ids)?,
            created_at: row.created_at,
            updated_at: row.updated_at,
        })
    }
}

async fn questions_of(ctx: &Ctx, package: &str) -> Result<Vec<QuestionRow>, Stop> {
    Ok(sqlx::query_as(QUESTIONS).bind(package).fetch_all(&ctx.pool).await?)
}

pub(crate) async fn questions(ctx: Ctx, user: Principal) -> Outcome {
    let package = asked(&ctx, "package_id")?;
    opened(&ctx, &user, package).await?;
    let entries = questions_of(&ctx, package).await?.into_iter().map(Question::new);
    Reply::json(&entries.collect::<Result<Vec<_>, Stop>>()?)
}

#[derive(Serialize)]
struct Board {
    package_id: String,
    bidder_id: Option<String>,
    entries: Vec<Entry>,
}

#[derive(Serialize)]
struct Entry {
    id: String,
    question: String,
    answer: String,
    asked_at: Option<String>,
    answered_at: Option<String>,
    is_public: bool,
}

/// Whether one bidder may see a question that is not public.
fn shown_to(bidder: &str, asked_by: Option<&str>, listed: &[Value]) -> Result<bool, Stop> {
    if asked_by == Some(bidder) {
        return Ok(true);
    }
    let mut found = false;
    for entry in listed {
        // Python compares the text of each entry, whatever it is.
        found |= entry.as_str().ok_or(Stop::Forward("a bidder list of another shape"))? == bidder;
    }
    Ok(found)
}

pub(crate) async fn board(ctx: Ctx, user: Principal) -> Outcome {
    let package = ctx.id("package_id")?;
    let bidder = ask::id(&ctx, "bidder_id")?;
    opened(&ctx, &user, package).await?;
    let mut entries = Vec::new();
    for row in questions_of(&ctx, package).await? {
        if let Some(bidder) = bidder
            && !row.is_public
            && !shown_to(bidder, row.bidder_id.as_deref(), &list(&row.visible_to_bidder_ids)?)?
        {
            continue;
        }
        entries.push(Entry {
            id: id(row.id)?,
            question: row.question,
            answer: row.answer,
            asked_at: row.asked_at,
            answered_at: row.answered_at,
            is_public: row.is_public,
        });
    }
    Reply::json(&Board { package_id: package.to_owned(), bidder_id: bidder.map(str::to_owned), entries })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn who_sees_a_private_question() {
        let listed = [json!("b")];
        assert!(shown_to("a", Some("a"), &[]).unwrap());
        assert!(shown_to("b", Some("a"), &listed).unwrap());
        assert!(!shown_to("c", Some("a"), &listed).unwrap());
        assert!(!shown_to("c", None, &[]).unwrap());
        assert!(shown_to("c", None, &[json!(1)]).is_err());
    }
}
