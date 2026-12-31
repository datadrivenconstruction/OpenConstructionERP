//! The tenders of a project, the copies of older modules among them, and everything under one of them.

use std::collections::HashMap;

use oe_core::{
    Access, Ctx, Module, Money, Outcome, PageQuery, Principal, Reply, Rule, State, Stop, ask, moment, projects,
    stored::{Id, Record, Stored, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::{FromRow, Postgres, QueryBuilder};

use crate::{
    leveling::{HEADER, Header, HeaderRow},
    packages::{ANY, Package, Row},
    records::{
        Bidder, Invitation, Line, OF_INVITATIONS, OF_SUBMISSIONS, Question, QuestionRow, Submission, SubmissionLine,
        SubmissionRow, TENDER_BIDDERS, TENDER_INVITATIONS, TENDER_LINES, TENDER_QUESTIONS,
    },
};

pub(crate) fn declare(module: Module, of_project: Access, by_id: Access) -> Module {
    module
        .get("tenders", "/api/v1/bid-management/tenders/", of_project, State::On, tenders)
        .reading(|ctx| Asked::read(ctx).map(drop))
        .get("tender", "/api/v1/bid-management/tenders/{package_id}", by_id, State::On, tender)
}

struct Asked<'a> {
    page: PageQuery,
    kind: Option<&'a str>,
    source: Option<&'a str>,
    status: Option<&'a str>,
}

impl<'a> Asked<'a> {
    fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            page: PageQuery::read(ctx.query("limit"), ctx.query("offset"), 100, 500)?,
            kind: ask::one_of(ctx, "kind", &["subcontract", "supply"])?,
            source: ask::one_of(ctx, "source", &["native", "tendering", "rfq_bidding"])?,
            status: ask::text(ctx, "status", 0, 32)?.filter(|status| !status.is_empty()),
        })
    }

    fn narrow(&self, sql: &mut QueryBuilder<Postgres>, project: &str) {
        sql.push(" FROM oe_bid_management_package p WHERE p.project_id = ").push_bind(project.to_owned());
        if let Some(kind) = self.kind {
            sql.push(" AND p.package_type = ").push_bind(kind.to_owned());
        }
        match self.source {
            None => {}
            Some("native") => {
                sql.push(" AND p.legacy_source IS NULL");
            }
            Some(source) => {
                sql.push(" AND p.legacy_source = ").push_bind(source.to_owned());
            }
        }
        if let Some(status) = self.status {
            sql.push(" AND p.status = ").push_bind(status.to_owned());
        }
    }
}

/// `_source_of`: the module a copy comes from and its id there.
fn source_of(source: Option<&str>, metadata: &Record) -> Result<(String, Option<String>), Stop> {
    let Some(source) = source.filter(|source| !source.is_empty()) else { return Ok(("native".into(), None)) };
    let id = match metadata.get("legacy") {
        None | Some(Value::Null) => None,
        Some(Value::Object(legacy)) => match legacy.get("source_id") {
            None | Some(Value::Null) => None,
            Some(Value::String(id)) => Some(id.clone()),
            Some(_) => return Err(Stop::Forward("an old id that is no text")),
        },
        Some(_) => return Err(Stop::Forward("a note of the old record in another form")),
    };
    Ok((source.to_owned(), id))
}

#[derive(FromRow)]
struct Head {
    id: Id,
    project_id: Id,
    code: String,
    title: String,
    status: String,
    package_type: String,
    legacy_source: Option<String>,
    metadata: Stored<Record>,
    currency: String,
    submission_deadline: Option<String>,
}

#[derive(Serialize)]
struct Tender {
    id: Id,
    project_id: Id,
    code: String,
    title: String,
    status: String,
    kind: String,
    source: String,
    source_id: Option<String>,
    currency: String,
    submission_deadline: Option<String>,
    #[serde(flatten)]
    lowest: Lowest,
    awarded_amount: Option<Money>,
    awarded_bidder: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
struct Lowest {
    bid_count: usize,
    lowest_total: Option<Money>,
    lowest_complete: bool,
    lowest_priced_lines: Option<i64>,
    lowest_total_lines: Option<i64>,
}

/// The lowest of the bids (total, lines priced) that price every line, or of all when none does.
fn lowest(bids: &[(Money, i64)], lines: i64) -> Lowest {
    let bid_count = bids.len();
    let whole = |total| Lowest {
        bid_count,
        lowest_total: total,
        lowest_complete: true,
        lowest_priced_lines: (lines > 0 && total.is_some()).then_some(lines),
        lowest_total_lines: (lines > 0 && total.is_some()).then_some(lines),
    };
    let complete = bids.iter().filter(|(_, priced)| *priced >= lines).map(|(total, _)| *total).min();
    if complete.is_some() {
        return whole(complete);
    }
    // The first of equal bids, as `min` takes it.
    bids.iter().min_by_key(|(total, _)| *total).map_or_else(
        || whole(None),
        |(total, priced)| Lowest {
            bid_count,
            lowest_total: Some(*total),
            lowest_complete: false,
            lowest_priced_lines: Some(*priced),
            lowest_total_lines: Some(lines),
        },
    )
}

const BIDS: &str = "SELECT i.package_id, s.id, s.total_amount FROM oe_bid_management_invitation i \
     JOIN oe_bid_management_submission s ON s.invitation_id = i.id WHERE i.package_id = ANY($1)";
const LINES: &str = "SELECT package_id, count(id) FROM oe_bid_management_line_item \
     WHERE package_id = ANY($1) GROUP BY package_id";
const PRICED: &str = "SELECT submission_id, count(DISTINCT line_item_id) FROM oe_bid_management_submission_line \
     WHERE submission_id = ANY($1) AND line_item_id IS NOT NULL AND unit_price > 0 GROUP BY submission_id";
const AWARDS: &str = "SELECT a.package_id, a.awarded_amount, b.company_name FROM oe_bid_management_award a \
     JOIN oe_bid_management_bidder b ON b.id = a.awarded_bidder_id WHERE a.package_id = ANY($1)";

async fn counts(ctx: &Ctx, sql: &'static str, ids: &[String]) -> Result<HashMap<String, i64>, Stop> {
    let rows: Vec<(String, i64)> = sqlx::query_as(sql).bind(ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    Ok(rows.into_iter().collect())
}

/// The bids of each package, with the number of lines they price.
async fn bids_of(ctx: &Ctx, packages: &[String]) -> Result<HashMap<String, Vec<(Money, i64)>>, Stop> {
    let bids: Vec<(String, String, Money)> =
        sqlx::query_as(BIDS).bind(packages).fetch_all(&ctx.pool).await.map_err(failed)?;
    let ids: Vec<String> = bids.iter().map(|(_, id, _)| id.clone()).collect();
    let priced = if ids.is_empty() { HashMap::new() } else { counts(ctx, PRICED, &ids).await? };
    let mut found: HashMap<String, Vec<(Money, i64)>> = HashMap::new();
    for (package, id, total) in bids {
        found.entry(package).or_default().push((total, priced.get(&id).copied().unwrap_or(0)));
    }
    Ok(found)
}

#[derive(Serialize)]
struct Page {
    items: Vec<Tender>,
    total: i64,
    offset: i64,
    limit: i64,
}

async fn tenders(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let asked = Asked::read(&ctx)?;
    let mut count = QueryBuilder::<Postgres>::new("SELECT count(*)");
    asked.narrow(&mut count, project);
    let total: i64 = count.build_query_scalar().fetch_one(&ctx.pool).await.map_err(failed)?;
    let mut sql = QueryBuilder::<Postgres>::new(
        "SELECT p.id, p.project_id, p.code, p.title, p.status, p.package_type, p.legacy_source, \
         p.metadata::text AS metadata, p.currency, p.submission_deadline",
    );
    asked.narrow(&mut sql, project);
    sql.push(" ORDER BY p.created_at DESC, p.id OFFSET ").push_bind(asked.page.offset);
    sql.push(" LIMIT ").push_bind(asked.page.limit);
    let rows: Vec<Head> = sql.build_query_as().fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut items = Vec::with_capacity(rows.len());
    if !rows.is_empty() {
        let ids: Vec<String> = rows.iter().map(|row| row.id.0.clone()).collect();
        let bids = bids_of(&ctx, &ids).await?;
        let lines = counts(&ctx, LINES, &ids).await?;
        let awards: Vec<(String, Money, String)> =
            sqlx::query_as(AWARDS).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
        let mut awards: HashMap<String, (Money, String)> =
            awards.into_iter().map(|(package, amount, winner)| (package, (amount, winner))).collect();
        for row in rows {
            let (source, source_id) = source_of(row.legacy_source.as_deref(), &row.metadata.0)?;
            let (awarded_amount, awarded_bidder) = awards.remove(&row.id.0).unzip();
            let of_package = bids.get(&row.id.0).map_or(&[][..], Vec::as_slice);
            items.push(Tender {
                lowest: lowest(of_package, lines.get(&row.id.0).copied().unwrap_or(0)),
                id: row.id,
                project_id: row.project_id,
                code: row.code,
                title: row.title,
                status: row.status,
                kind: row.package_type,
                source,
                source_id,
                currency: row.currency,
                submission_deadline: row.submission_deadline,
                awarded_amount,
                awarded_bidder,
            });
        }
    }
    Reply::json(&Page { items, total, offset: asked.page.offset, limit: asked.page.limit })
}

#[derive(Serialize, FromRow)]
struct Award {
    id: Id,
    package_id: Id,
    awarded_bidder_id: Id,
    awarded_amount: Money,
    currency: String,
    decision_summary: String,
    decision_signed_by: Option<String>,
    decision_signed_at: Option<String>,
    contract_template_ref: String,
    notified_others_at: Option<String>,
    method: Option<String>,
    is_override: Option<bool>,
    recommended_bidder_id: Option<Id>,
    basis: Option<Stored<Option<Record>>>,
    created_at: String,
    updated_at: String,
}

const AWARD: &str = concat!(
    "SELECT a.id, a.package_id, a.awarded_bidder_id, a.awarded_amount, a.currency, a.decision_summary, ",
    "a.decision_signed_by, a.decision_signed_at, a.contract_template_ref, a.notified_others_at, a.method, ",
    "a.is_override, a.recommended_bidder_id, a.basis::text AS basis, ",
    moment!("a.created_at"),
    " AS created_at, ",
    moment!("a.updated_at"),
    " AS updated_at FROM oe_bid_management_award a WHERE a.package_id = $1"
);

#[derive(Serialize)]
struct Whole {
    package: Package,
    source: String,
    source_id: Option<String>,
    read_only: bool,
    line_items: Vec<Line>,
    invitations: Vec<Invitation>,
    bidders: Vec<Bidder>,
    submissions: Vec<Submission>,
    submission_lines: Vec<SubmissionLine>,
    award: Option<Award>,
    question_count: usize,
    questions: Vec<Question>,
    comparison: Option<Header>,
}

async fn tender(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("package_id")?;
    let row: Option<Row> = sqlx::query_as(ANY).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let package = Package::new(row.ok_or(Stop::Forward("Python words this refusal"))?)?;
    projects::check(&ctx.pool, &package.project_id, &user, Rule::Shared).await?;
    let (source, source_id) = source_of(package.legacy_source.as_deref(), &package.metadata)?;

    let db = &ctx.pool;
    let line_items = sqlx::query_as(TENDER_LINES).bind(id).fetch_all(db).await.map_err(failed)?;
    let invitations: Vec<Invitation> =
        sqlx::query_as(TENDER_INVITATIONS).bind(id).fetch_all(db).await.map_err(failed)?;
    let bidders = sqlx::query_as(TENDER_BIDDERS).bind(id).fetch_all(db).await.map_err(failed)?;
    let ids: Vec<&str> = invitations.iter().map(|invitation| invitation.id.as_str()).collect();
    let mut submissions: Vec<Submission> = Vec::new();
    if !ids.is_empty() {
        let rows: Vec<SubmissionRow> = sqlx::query_as(OF_INVITATIONS).bind(&ids).fetch_all(db).await.map_err(failed)?;
        submissions = rows.into_iter().map(Submission::new).collect::<Result<_, _>>()?;
    }
    let ids: Vec<&str> = submissions.iter().map(|submission| submission.id.as_str()).collect();
    let mut submission_lines: Vec<SubmissionLine> = Vec::new();
    if !ids.is_empty() {
        submission_lines = sqlx::query_as(OF_SUBMISSIONS).bind(&ids).fetch_all(db).await.map_err(failed)?;
    }
    let award = sqlx::query_as(AWARD).bind(id).fetch_optional(db).await.map_err(failed)?;
    let questions: Vec<QuestionRow> = sqlx::query_as(TENDER_QUESTIONS).bind(id).fetch_all(db).await.map_err(failed)?;
    let comparison: Option<HeaderRow> = sqlx::query_as(HEADER).bind(id).fetch_optional(db).await.map_err(failed)?;
    Reply::json(&Whole {
        source,
        source_id,
        read_only: package.legacy_source.is_some(),
        package,
        line_items,
        invitations,
        bidders,
        submissions,
        submission_lines,
        award,
        question_count: questions.len(),
        questions: questions.into_iter().map(Question::new).collect::<Result<_, _>>()?,
        comparison: comparison.map(Header::new).transpose()?,
    })
}

#[cfg(test)]
mod tests {
    use rust_decimal::Decimal;
    use serde_json::json;

    use super::*;

    fn bid(total: i64, priced: i64) -> (Money, i64) {
        (Money(Decimal::new(total, 2)), priced)
    }

    fn figures(bids: &[(Money, i64)], lines: i64) -> Value {
        json!(lowest(bids, lines)).as_object().unwrap().values().cloned().collect()
    }

    #[test]
    fn the_lowest_bid_prices_every_line() {
        assert_eq!(figures(&[], 3), json!([0, null, true, null, null]));
        assert_eq!(figures(&[bid(900, 1), bid(1000, 2)], 2), json!([2, "10.00", true, 2, 2]));
        assert_eq!(figures(&[bid(900, 1), bid(900, 0), bid(1000, 1)], 2), json!([3, "9.00", false, 1, 2]));
        assert_eq!(figures(&[bid(900, 0)], 0), json!([1, "9.00", true, null, null]));
    }

    #[test]
    fn a_copy_names_its_source() {
        let read = |source, metadata: Value| source_of(source, metadata.as_object().unwrap());
        assert_eq!(read(None, json!({"legacy": {"source_id": "a"}})).unwrap(), ("native".into(), None));
        assert_eq!(read(Some("tendering"), json!({})).unwrap(), ("tendering".into(), None));
        let copied = read(Some("tendering"), json!({"legacy": {"source_id": "a"}})).unwrap();
        assert_eq!(copied, ("tendering".into(), Some("a".into())));
        assert!(read(Some("tendering"), json!({"legacy": [1]})).is_err());
    }
}
