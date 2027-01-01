//! The read-only copy of a tender package among the bid packages, which every write of a tender
//! refreshes before it commits. What Python could not copy either it notes down itself.

use std::collections::{HashMap, HashSet};

use oe_core::{
    Stop,
    json::{dumps, truthy},
    moment, new_id,
    num::{Num, Plain},
    stored::failed,
    text::py_strip,
};
use serde_json::{Map, Value, json};
use sha1::{Digest, Sha1};
use sqlx::{FromRow, PgConnection};

use crate::packages::object;

const SOURCE: &str = "oe_tendering_package";
const PACKAGE: &str = "oe_bid_management_package";
const NAMESPACE: &str = "6f1c4b7e-2a8d-5e3f-9b10-7c4d2e8a1f60";
const ODD: Stop = Stop::Forward("a tender the copy among the bid packages cannot be read from");

/// `INSERT` of rows given as one JSON list, each column in its own type.
macro_rules! insert {
    ($table:literal, $columns:literal) => {
        concat!(
            "INSERT INTO ",
            $table,
            " (id, created_at, updated_at, ",
            $columns,
            ") SELECT id, coalesce(created_at, clock_timestamp()), clock_timestamp(), ",
            $columns,
            " FROM jsonb_populate_recordset(NULL::",
            $table,
            ", $1::text::jsonb)"
        )
    };
}

const NEW_PACKAGE: &str = insert!(
    "oe_bid_management_package",
    "project_id, code, title, scope_description, instructions_to_bidders, submission_deadline, currency, \
     total_budget_estimate, status, confidentiality_level, package_type, published_at, closed_at, awarded_at, \
     created_by, metadata, legacy_source, boq_id, legal_entity_id"
);
const KNOWN_PACKAGE: &str = "UPDATE oe_bid_management_package p SET project_id = r.project_id, title = r.title, \
    scope_description = r.scope_description, submission_deadline = r.submission_deadline, currency = r.currency, \
    status = r.status, package_type = r.package_type, published_at = r.published_at, closed_at = r.closed_at, \
    awarded_at = r.awarded_at, created_by = r.created_by, metadata = r.metadata, legacy_source = r.legacy_source, \
    boq_id = r.boq_id, legal_entity_id = r.legal_entity_id, updated_at = clock_timestamp() \
    FROM jsonb_populate_recordset(NULL::oe_bid_management_package, $1::text::jsonb) r WHERE p.id = r.id";
const LINES: &str = insert!(
    "oe_bid_management_line_item",
    "package_id, code, description, unit, quantity, alternative_allowed, order_index, is_mandatory, boq_position_id"
);
const BIDDERS: &str = insert!(
    "oe_bid_management_bidder",
    "package_id, company_name, contact_name, contact_email, contact_phone, country, subcontractor_id, contact_id, \
     status, notes"
);
const INVITATIONS: &str = insert!(
    "oe_bid_management_invitation",
    "package_id, bidder_ref_id, invitee_email, invitee_company_name, sent_at, opened_at, submission_received_at, \
     declined_at, decline_reason, status, token_hash, expires_at, revoked_at, draft_saved_at, draft"
);
const SUBMISSIONS: &str = insert!(
    "oe_bid_management_submission",
    "invitation_id, bidder_id, submitted_at, total_amount, currency, completeness_score, notes_to_owner, exclusions, \
     qualifications, is_valid, open_after_deadline, envelope_payload"
);
const PRICES: &str = insert!(
    "oe_bid_management_submission_line",
    "submission_id, line_item_id, description, unit, unit_price, quantity_priced, total_price, alternative_offered, \
     alternative_description, comment, inclusion_status, prevailing_wage_applicable"
);
const ANSWERS: &str = insert!(
    "oe_bid_management_qa",
    "package_id, question, asked_at, asked_by_email, answer, answered_at, answered_by, is_public, \
     visible_to_bidder_ids"
);
const AWARDS: &str = insert!(
    "oe_bid_management_award",
    "package_id, awarded_bidder_id, awarded_amount, currency, decision_summary, decision_signed_by, \
     decision_signed_at, contract_template_ref"
);
const REJECTIONS: &str =
    insert!("oe_bid_management_rejection", "package_id, bidder_id, rejection_code, rejection_reason");

macro_rules! submissions {
    () => {
        "(SELECT s.id FROM oe_bid_management_submission s JOIN oe_bid_management_invitation i \
           ON i.id = s.invitation_id WHERE i.package_id = $1)"
    };
}
macro_rules! comparisons {
    () => {
        "(SELECT id FROM oe_bid_management_comparison WHERE package_id = $1)"
    };
}
/// Everything below a copied package, in the order the references allow.
const CLEAR: [&str; 13] = [
    concat!("DELETE FROM oe_bid_management_submission_line WHERE submission_id IN ", submissions!()),
    concat!("DELETE FROM oe_bid_management_submission_adjustment WHERE submission_id IN ", submissions!()),
    concat!("DELETE FROM oe_bid_management_leveling_plug WHERE comparison_id IN ", comparisons!()),
    concat!("DELETE FROM oe_bid_management_leveling WHERE comparison_id IN ", comparisons!()),
    concat!("DELETE FROM oe_bid_management_submission WHERE id IN ", submissions!()),
    "DELETE FROM oe_bid_management_award WHERE package_id = $1",
    "DELETE FROM oe_bid_management_rejection WHERE package_id = $1",
    "DELETE FROM oe_bid_management_comparison WHERE package_id = $1",
    "DELETE FROM oe_bid_management_qa WHERE package_id = $1",
    "DELETE FROM oe_bid_management_invitation WHERE package_id = $1",
    "DELETE FROM oe_bid_management_bidder WHERE package_id = $1",
    "UPDATE oe_bid_management_line_item SET parent_line_id = NULL WHERE package_id = $1",
    "DELETE FROM oe_bid_management_line_item WHERE package_id = $1",
];

macro_rules! mapped {
    () => {
        "jsonb_to_recordset($1::text::jsonb) \
          AS r(id text, source_table text, source_id text, target_table text, target_id text)"
    };
}
const MAP_KNOWN: &str = concat!(
    "UPDATE oe_tender_legacy_map m SET target_id = r.target_id, target_table = r.target_table, package_id = $2, \
     updated_at = clock_timestamp() FROM ",
    mapped!(),
    " WHERE m.source_table = r.source_table AND m.source_id = r.source_id"
);
const MAP_NEW: &str = concat!(
    "INSERT INTO oe_tender_legacy_map (id, created_at, updated_at, source_table, source_id, target_table, target_id, \
     package_id, copied_at) SELECT r.id, t, t, r.source_table, r.source_id, r.target_table, r.target_id, $2, \
     replace(",
    moment!("t"),
    ", 'Z', '+00:00') FROM clock_timestamp() t, ",
    mapped!(),
    " WHERE NOT EXISTS (SELECT 1 FROM oe_tender_legacy_map m \
       WHERE m.source_table = r.source_table AND m.source_id = r.source_id)"
);
const MAP_GONE: &str = concat!(
    "DELETE FROM oe_tender_legacy_map m WHERE m.package_id = $2 AND NOT EXISTS (SELECT 1 FROM ",
    mapped!(),
    " WHERE m.source_table = r.source_table AND m.source_id = r.source_id)"
);

// ── What Python reads from a stored value ──

fn cut(text: &str, most: usize) -> String {
    text.chars().take(most).collect()
}

/// `str(value or "")`
fn word(value: Option<&Value>) -> Result<String, Stop> {
    match value {
        Some(Value::String(text)) => Ok(text.clone()),
        Some(value) if truthy(value) => Err(ODD),
        _ => Ok(String::new()),
    }
}

/// `_fit`
fn fit(value: Option<&Value>, most: usize) -> Result<Option<String>, Stop> {
    match value {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(cut(text, most))),
        Some(_) => Err(ODD),
    }
}

/// `_uuid`: an id in any spelling `uuid.UUID` reads.
fn id(value: Option<&Value>) -> Option<String> {
    let text = value?.as_str()?.replace("urn:", "").replace("uuid:", "");
    let hex = text.trim_matches(['{', '}']).replace('-', "").to_lowercase();
    (hex.len() == 32 && hex.bytes().all(|digit| digit.is_ascii_hexdigit())).then(|| hyphenated(&hex))
}

fn hyphenated(hex: &str) -> String {
    format!("{}-{}-{}-{}-{}", &hex[..8], &hex[8..12], &hex[12..16], &hex[16..20], &hex[20..])
}

/// `uuid5(namespace, name)`
fn uuid5(namespace: &str, name: &str) -> Result<String, Stop> {
    let hex = namespace.replace('-', "");
    let space = u128::from_str_radix(&hex, 16).map_err(|_| ODD)?;
    let digest = Sha1::new().chain_update(space.to_be_bytes()).chain_update(name.as_bytes()).finalize();
    let mut bytes = [0_u8; 16];
    bytes.copy_from_slice(&digest[..16]);
    bytes[6] = (bytes[6] & 0x0f) | 0x50;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    Ok(hyphenated(&format!("{:032x}", u128::from_be_bytes(bytes))))
}

/// `_num`: half up, and zero for what is no number or does not fit below ten to the power `whole`.
fn amount(value: Option<&Value>, places: u32, whole: u32) -> Result<String, Stop> {
    let read = match value {
        Some(Value::String(text)) => Num::read(&py_strip(text).replace([',', ' ', '\u{a0}'], ""))?,
        Some(Value::Number(number)) if number.is_f64() => Some(Num::of_float(number.as_f64().ok_or(ODD)?)?),
        Some(Value::Number(number)) => Num::read(&number.to_string())?,
        _ => None,
    };
    let Some(read) = read else { return Ok("0".to_owned()) };
    let rounded = read.round(places)?;
    let fits = rounded.abs().compare(Num::new(10_u128.pow(whole), 0))?.is_lt();
    Ok(if fits { Plain(rounded).to_string() } else { "0".to_owned() })
}

/// `tender_status`
fn status(of: &str, awarded: bool) -> &'static str {
    match py_strip(of).to_lowercase().as_str() {
        "draft" => "draft",
        "issued" => "published",
        "collecting" => "open",
        "awarded" => "awarded",
        "closed" if awarded => "awarded",
        "closed" => "cancelled",
        _ => "closed",
    }
}

/// The lines of a list that are priced or can be: no heading of the template, nothing but objects.
fn is_line(item: &Map<String, Value>) -> Result<bool, Stop> {
    if item.get("kind").and_then(Value::as_str) == Some("section") {
        return Ok(false);
    }
    let unit = word(item.get("unit"))?;
    Ok(!["", "section"].contains(&py_strip(&unit).to_lowercase().as_str()))
}

fn iso(moment: Option<&String>) -> Option<String> {
    moment.map(|text| text.replace('Z', "+00:00"))
}

// ── The tender as it is stored ──

#[derive(FromRow)]
struct Tender {
    project_id: String,
    boq_id: Option<String>,
    legal_entity_id: Option<String>,
    name: String,
    description: String,
    status: String,
    deadline: Option<String>,
    metadata: Option<String>,
    plan: String,
    created: String,
}

const TENDER: &str = "SELECT project_id, boq_id, legal_entity_id, name, description, status, deadline, \
    metadata::text AS metadata, created_at::text AS created, \
    jsonb_strip_nulls(jsonb_build_object('trade', trade, 'cost_line_id', cost_line_id, \
      'issue_date', to_char(issue_date, 'YYYY-MM-DD'), 'questions_until', to_char(questions_until, 'YYYY-MM-DD'), \
      'bids_due', to_char(bids_due, 'YYYY-MM-DD'), 'award_planned', to_char(award_planned, 'YYYY-MM-DD'), \
      'buyer_id', buyer_id, 'estimator_id', estimator_id, 'site_manager_id', site_manager_id, \
      'approver_id', approver_id))::text AS plan \
    FROM oe_tendering_package WHERE id = $1";

#[derive(FromRow)]
struct Bid {
    id: String,
    company_name: String,
    contact_email: String,
    total_amount: String,
    currency: String,
    submitted_at: Option<String>,
    status: String,
    notes: String,
    contact_id: Option<String>,
    line_items: Option<String>,
    metadata: Option<String>,
    created: String,
}

const BIDS: &str = "SELECT id, company_name, contact_email, total_amount, currency, submitted_at, status, notes, \
    contact_id, line_items::text AS line_items, metadata::text AS metadata, created_at::text AS created \
    FROM oe_tendering_bid WHERE package_id = $1 ORDER BY created_at, id";

#[derive(FromRow)]
struct Invited {
    id: String,
    company_name: String,
    email: String,
    token_hash: String,
    bid_id: Option<String>,
    contact_id: Option<String>,
    decline_reason: Option<String>,
    draft: String,
    sent: Option<String>,
    expires: Option<String>,
    revoked: Option<String>,
    opened: Option<String>,
    saved: Option<String>,
    submitted: Option<String>,
    declined: Option<String>,
    created: String,
}

const INVITED: &str = concat!(
    "SELECT id, company_name, email, token_hash, bid_id, contact_id, decline_reason, draft::text AS draft, ",
    moment!("created_at"),
    " AS sent, ",
    moment!("expires_at"),
    " AS expires, ",
    moment!("revoked_at"),
    " AS revoked, ",
    moment!("opened_at"),
    " AS opened, ",
    moment!("draft_saved_at"),
    " AS saved, ",
    moment!("submitted_at"),
    " AS submitted, ",
    moment!("declined_at"),
    " AS declined, created_at::text AS created \
      FROM oe_tendering_bid_invitation WHERE package_id = $1 ORDER BY created_at, id"
);

#[derive(FromRow)]
struct Asked {
    id: String,
    question: String,
    asked_by_email: String,
    answer: String,
    answered_by: Option<String>,
    asked: Option<String>,
    answered: Option<String>,
    public: bool,
}

const ASKED: &str = concat!(
    "SELECT id, question, asked_by_email, answer, answered_by, ",
    moment!("asked_at"),
    " AS asked, ",
    moment!("answered_at"),
    " AS answered, published_at IS NOT NULL AS public \
      FROM oe_tendering_clarification WHERE package_id = $1 ORDER BY number, created_at, id"
);

fn parsed(text: Option<&str>) -> Result<Value, Stop> {
    text.map_or(Ok(Value::Null), |text| serde_json::from_str(text).map_err(|_| ODD))
}

/// The priced lines of a bid.
fn items(text: Option<&str>) -> Result<Vec<Value>, Stop> {
    match parsed(text)? {
        Value::Array(items) => Ok(items),
        value if truthy(&value) => Err(ODD),
        _ => Ok(Vec::new()),
    }
}

// ── The copy ──

/// The id each record of the tender has in the copy, the one it had before or a new one.
struct Ids {
    known: HashMap<(String, String), String>,
    used: Vec<Value>,
}

impl Ids {
    fn of(&mut self, source: &str, id: &str, target: &str) -> String {
        let before = self.known.get(&(source.to_owned(), id.to_owned())).cloned();
        let now = before.unwrap_or_else(new_id);
        self.used.push(pair(source, id, target, &now));
        now
    }
}

fn pair(source: &str, id: &str, target: &str, now: &str) -> Value {
    json!({"id": new_id(), "source_table": source, "source_id": id, "target_table": target, "target_id": now})
}

async fn put(db: &mut PgConnection, package: &str, pairs: &str) -> Result<(), Stop> {
    sqlx::query(MAP_KNOWN).bind(pairs).bind(package).execute(&mut *db).await?;
    sqlx::query(MAP_NEW).bind(pairs).bind(package).execute(db).await?;
    Ok(())
}

async fn add(db: &mut PgConnection, into: &'static str, rows: Vec<Value>) -> Result<(), Stop> {
    if !rows.is_empty() {
        sqlx::query(into).bind(dumps(&Value::Array(rows))).execute(db).await?;
    }
    Ok(())
}

async fn clear(db: &mut PgConnection, package: &str) -> Result<(), Stop> {
    for statement in CLEAR {
        sqlx::query(statement).bind(package).execute(&mut *db).await?;
    }
    Ok(())
}

/// The one subcontractor of this name.
async fn firm(db: &mut PgConnection, company: &str) -> Result<Option<String>, Stop> {
    let name = py_strip(company).to_lowercase();
    if name.is_empty() {
        return Ok(None);
    }
    let found: Vec<String> =
        sqlx::query_scalar("SELECT id FROM oe_subcontractors_subcontractor WHERE lower(legal_name) = $1 LIMIT 2")
            .bind(name)
            .fetch_all(db)
            .await?;
    Ok(<[String; 1]>::try_from(found).ok().map(|[id]| id))
}

/// Bring the copy of a tender package up to date. Call it after the last change of the tender.
pub(crate) async fn refresh(db: &mut PgConnection, source: &str) -> Result<(), Stop> {
    let tender: Tender = sqlx::query_as(TENDER).bind(source).fetch_one(&mut *db).await.map_err(failed)?;
    let placed: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_projects_project WHERE id = $1)")
        .bind(&tender.project_id)
        .fetch_one(&mut *db)
        .await?;
    if !placed {
        return Ok(());
    }
    let before: Option<String> =
        sqlx::query_scalar("SELECT target_id FROM oe_tender_legacy_map WHERE source_table = $1 AND source_id = $2")
            .bind(SOURCE)
            .bind(source)
            .fetch_optional(&mut *db)
            .await?;
    let linked: Option<String> = sqlx::query_scalar(
        "SELECT id FROM oe_bid_management_package WHERE tender_id = $1 AND legacy_source IS NULL \
          ORDER BY created_at LIMIT 1",
    )
    .bind(source)
    .fetch_optional(&mut *db)
    .await?;
    if let Some(linked) = linked.filter(|id| before.as_ref().is_none_or(|before| before == id)) {
        let own = Value::Array(vec![pair(SOURCE, source, PACKAGE, &linked)]);
        return put(db, &linked, &dumps(&own)).await;
    }

    let bids: Vec<Bid> = sqlx::query_as(BIDS).bind(source).fetch_all(&mut *db).await.map_err(failed)?;
    let invited: Vec<Invited> = sqlx::query_as(INVITED).bind(source).fetch_all(&mut *db).await.map_err(failed)?;
    let asked: Vec<Asked> = sqlx::query_as(ASKED).bind(source).fetch_all(&mut *db).await.map_err(failed)?;
    let priced = bids.iter().map(|bid| items(bid.line_items.as_deref())).collect::<Result<Vec<_>, _>>()?;
    let mut metadata = match parsed(tender.metadata.as_deref())? {
        Value::Null => Map::new(),
        _ => object(tender.metadata.as_deref().unwrap_or("{}"))?,
    };
    let awarded = id(metadata.get("awarded_bid_id"));

    // The package itself.
    let mut currency = word(metadata.get("currency"))?;
    if currency.is_empty() {
        currency = bids.first().map(|bid| bid.currency.clone()).unwrap_or_default();
    }
    let currency = cut(&currency, 10);
    let issued = metadata.get("issued_at").filter(|at| truthy(at)).or(metadata.get("published_at"));
    let supply = metadata.get("package_type").and_then(Value::as_str) == Some("supply");
    let mut row = json!({
        "project_id": tender.project_id,
        "title": cut(&tender.name, 500),
        "scope_description": tender.description,
        "instructions_to_bidders": "",
        "submission_deadline": tender.deadline.as_deref().map(|text| cut(text, 40)),
        "currency": currency,
        "total_budget_estimate": 0,
        "status": status(&tender.status, awarded.is_some()),
        "confidentiality_level": "limited",
        "package_type": if supply { "supply" } else { "subcontract" },
        "published_at": fit(issued, 40)?,
        "closed_at": fit(metadata.get("closed_at"), 40)?,
        "awarded_at": if awarded.is_some() { fit(metadata.get("awarded_at"), 40)? } else { None },
        "created_by": fit(metadata.get("created_by"), 36)?,
        "legacy_source": "tendering",
        "boq_id": tender.boq_id,
        "legal_entity_id": tender.legal_entity_id,
        "created_at": tender.created,
    });
    let reason = word(metadata.get("award_reason"))?;
    let signed = (fit(metadata.get("awarded_by"), 36)?, fit(metadata.get("awarded_at"), 40)?);
    let template = match metadata.get("line_item_template") {
        Some(Value::Array(items)) => items.clone(),
        Some(value) if truthy(value) => return Err(ODD),
        _ => Vec::new(),
    };
    let mut legacy = object(&tender.plan)?;
    legacy.insert("source_table".into(), SOURCE.into());
    legacy.insert("source_id".into(), source.into());
    legacy.insert("status".into(), tender.status.into());
    legacy.insert("deadline".into(), tender.deadline.into());
    metadata.insert("legacy".into(), legacy.into());
    row["metadata"] = metadata.into();

    let package = before.unwrap_or_else(new_id);
    row["id"] = package.as_str().into();
    let exists: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_bid_management_package WHERE id = $1)")
        .bind(&package)
        .fetch_one(&mut *db)
        .await?;
    if exists {
        add(db, KNOWN_PACKAGE, vec![row]).await?;
        clear(db, &package).await?;
    } else {
        let next: i64 = sqlx::query_scalar(
            "SELECT coalesce(max(substring(code FROM '^TND-([0-9]+)$')::bigint), 0) + 1 FROM oe_bid_management_package",
        )
        .fetch_one(&mut *db)
        .await?;
        row["code"] = format!("TND-{next:04}").into();
        add(db, NEW_PACKAGE, vec![row]).await?;
    }

    // Its lines: those of the template, then what else a bid prices.
    let mut scope: Vec<(String, String, &Map<String, Value>)> = Vec::new();
    let mut of_template = Vec::new();
    for item in template.iter().filter_map(Value::as_object) {
        if is_line(item)? {
            of_template.push(item);
        }
    }
    let mut seen: HashSet<String> = HashSet::new();
    for item in of_template.into_iter().chain(priced.iter().flatten().filter_map(Value::as_object)) {
        let Some(position) = id(item.get("position_id")).filter(|position| seen.insert(position.clone())) else {
            continue;
        };
        let key = uuid5(NAMESPACE, &format!("oe_tendering_package.position|{source}|{position}"))?;
        scope.push((position, key, item));
    }

    let mut wanted: Vec<&str> = vec![source];
    wanted.extend(scope.iter().map(|(_, key, _)| key.as_str()));
    wanted.extend(bids.iter().map(|bid| bid.id.as_str()));
    wanted.extend(invited.iter().map(|one| one.id.as_str()));
    wanted.extend(asked.iter().map(|one| one.id.as_str()));
    let known: Vec<(String, String, String)> =
        sqlx::query_as("SELECT source_table, source_id, target_id FROM oe_tender_legacy_map WHERE source_id = ANY($1)")
            .bind(&wanted)
            .fetch_all(&mut *db)
            .await?;
    let known = known.into_iter().map(|(table, id, target)| ((table, id), target)).collect();
    let mut ids = Ids { known, used: Vec::new() };

    let mut lines = Vec::new();
    let mut line_of: HashMap<&str, String> = HashMap::new();
    for (at, (position, key, item)) in scope.iter().enumerate() {
        let line = ids.of("oe_tendering_package.position", key, "oe_bid_management_line_item");
        lines.push(json!({
            "id": line,
            "package_id": package,
            "code": "",
            "description": word(item.get("description"))?,
            "unit": cut(&word(item.get("unit"))?, 20),
            "quantity": amount(item.get("quantity"), 4, 14)?,
            "alternative_allowed": false,
            "order_index": at,
            "is_mandatory": true,
            "boq_position_id": position,
        }));
        line_of.insert(position, line);
    }

    let mut invitations = Vec::new();
    let mut invitation_of: HashMap<&str, String> = HashMap::new();
    for one in &invited {
        let invitation = ids.of("oe_tendering_bid_invitation", &one.id, "oe_bid_management_invitation");
        if let Some(bid) = &one.bid_id {
            invitation_of.entry(bid).or_insert_with(|| invitation.clone());
        }
        let state = [
            (one.revoked.is_some(), "expired"),
            (one.submitted.is_some() || one.bid_id.is_some(), "submitted"),
            (one.declined.is_some(), "declined"),
            (one.opened.is_some(), "opened"),
        ];
        invitations.push(json!({
            "id": invitation,
            "package_id": package,
            "bidder_ref_id": one.contact_id,
            "invitee_email": cut(&one.email, 255),
            "invitee_company_name": cut(&one.company_name, 255),
            "sent_at": iso(one.sent.as_ref()),
            "opened_at": iso(one.opened.as_ref()),
            "submission_received_at": iso(one.submitted.as_ref()),
            "declined_at": iso(one.declined.as_ref()),
            "decline_reason": one.decline_reason,
            "status": state.into_iter().find_map(|(holds, name)| holds.then_some(name)).unwrap_or("sent"),
            "token_hash": one.token_hash,
            "expires_at": iso(one.expires.as_ref()),
            "revoked_at": iso(one.revoked.as_ref()),
            "draft_saved_at": iso(one.saved.as_ref()),
            "draft": parsed(Some(&one.draft))?,
            "created_at": one.created,
        }));
    }

    let (mut bidders, mut submissions, mut prices) = (Vec::new(), Vec::new(), Vec::new());
    let (mut awards, mut rejections) = (Vec::new(), Vec::new());
    for (bid, items) in bids.iter().zip(priced.iter()) {
        let bidder = ids.of("oe_tendering_bid.bidder", &bid.id, "oe_bid_management_bidder");
        let submitted = bid.submitted_at.as_deref().map(|text| cut(text, 40));
        bidders.push(json!({
            "id": bidder,
            "package_id": package,
            "company_name": cut(&bid.company_name, 255),
            "contact_name": "",
            "contact_email": cut(&bid.contact_email, 255),
            "contact_phone": "",
            "country": "",
            "subcontractor_id": firm(db, &bid.company_name).await?,
            "contact_id": bid.contact_id,
            "status": "active",
            "notes": bid.notes,
            "created_at": bid.created,
        }));
        let invitation = if let Some(invitation) = invitation_of.get(bid.id.as_str()) {
            invitation.clone()
        } else {
            let invitation = ids.of("oe_tendering_bid.invitation", &bid.id, "oe_bid_management_invitation");
            invitations.push(json!({
                "id": invitation,
                "package_id": package,
                "bidder_ref_id": bid.contact_id,
                "invitee_email": cut(&bid.contact_email, 255),
                "invitee_company_name": cut(&bid.company_name, 255),
                "submission_received_at": submitted,
                "status": "submitted",
                "created_at": bid.created,
            }));
            invitation
        };
        let submission = ids.of("oe_tendering_bid", &bid.id, "oe_bid_management_submission");
        let total = Value::String(bid.total_amount.clone());
        let held = match parsed(bid.metadata.as_deref())? {
            Value::Null => json!({}),
            held => held,
        };
        submissions.push(json!({
            "id": submission,
            "invitation_id": invitation,
            "bidder_id": bidder,
            "submitted_at": submitted,
            "total_amount": amount(Some(&total), 2, 16)?,
            "currency": cut(&bid.currency, 10),
            "completeness_score": 0,
            "notes_to_owner": "",
            "exclusions": [],
            "qualifications": [],
            "is_valid": matches!(bid.status.as_str(), "submitted" | "accepted"),
            "open_after_deadline": false,
            "envelope_payload": {
                "legacy_status": bid.status,
                "legacy_total": bid.total_amount,
                "legacy_line_items": items,
                "legacy_metadata": held,
            },
            "created_at": bid.created,
        }));
        for (at, item) in items.iter().enumerate() {
            let Some(item) = item.as_object() else { continue };
            let line = id(item.get("position_id")).and_then(|position| line_of.get(position.as_str()));
            let own = |text: String| line.is_none().then_some(text);
            prices.push(json!({
                "id": uuid5(&submission, &at.to_string())?,
                "submission_id": submission,
                "line_item_id": line,
                "description": own(word(item.get("description"))?),
                "unit": own(cut(&word(item.get("unit"))?, 20)),
                "unit_price": amount(item.get("unit_rate"), 4, 14)?,
                "quantity_priced": amount(item.get("quantity"), 4, 14)?,
                "total_price": amount(item.get("total"), 2, 16)?,
                "alternative_offered": false,
                "alternative_description": "",
                "comment": "",
                "inclusion_status": "included",
                "prevailing_wage_applicable": false,
            }));
        }
        if bid.status == "rejected" && awarded.is_some() {
            rejections.push(json!({
                "id": ids.of("oe_tendering_bid.rejection", &bid.id, "oe_bid_management_rejection"),
                "package_id": package,
                "bidder_id": bidder,
                "rejection_code": "other",
                "rejection_reason": "",
            }));
        }
        if awarded.as_deref() == Some(bid.id.as_str()) {
            awards.push(json!({
                "id": ids.of("oe_tendering_package.award", source, "oe_bid_management_award"),
                "package_id": package,
                "awarded_bidder_id": bidder,
                "awarded_amount": amount(Some(&total), 2, 16)?,
                "currency": cut(if bid.currency.is_empty() { &currency } else { &bid.currency }, 10),
                "decision_summary": reason,
                "decision_signed_by": signed.0,
                "decision_signed_at": signed.1,
                "contract_template_ref": "",
            }));
        }
    }
    let answers = asked.iter().map(|one| {
        json!({
            "id": ids.of("oe_tendering_clarification", &one.id, "oe_bid_management_qa"),
            "package_id": package,
            "question": one.question,
            "asked_at": iso(one.asked.as_ref()),
            "asked_by_email": cut(&one.asked_by_email, 255),
            "answer": one.answer,
            "answered_at": iso(one.answered.as_ref()),
            "answered_by": one.answered_by.as_deref().map(|text| cut(text, 36)),
            "is_public": one.public,
            "visible_to_bidder_ids": [],
        })
    });
    let answers = answers.collect();

    for (into, rows) in [
        (LINES, lines),
        (BIDDERS, bidders),
        (INVITATIONS, invitations),
        (SUBMISSIONS, submissions),
        (PRICES, prices),
        (ANSWERS, answers),
        (AWARDS, awards),
        (REJECTIONS, rejections),
    ] {
        add(db, into, rows).await?;
    }
    let pairs = dumps(&Value::Array(ids.used));
    put(db, &package, &pairs).await?;
    // The pair of the package is not among them: Python drops it here and writes it anew.
    sqlx::query(MAP_GONE).bind(&pairs).bind(&package).execute(&mut *db).await?;
    put(db, &package, &dumps(&Value::Array(vec![pair(SOURCE, source, PACKAGE, &package)]))).await?;
    sqlx::query("DELETE FROM oe_tender_legacy_map WHERE source_table = $1 AND source_id = $2")
        .bind(format!("failed:{SOURCE}"))
        .bind(source)
        .execute(db)
        .await?;
    Ok(())
}

/// Drop the copy of a tender package that was deleted.
pub(crate) async fn remove(db: &mut PgConnection, source: &str) -> Result<(), Stop> {
    let copy: Option<(String, Option<String>)> = sqlx::query_as(
        "SELECT m.target_id, p.legacy_source FROM oe_tender_legacy_map m \
           LEFT JOIN oe_bid_management_package p ON p.id = m.target_id WHERE m.source_table = $1 AND m.source_id = $2",
    )
    .bind(SOURCE)
    .bind(source)
    .fetch_optional(&mut *db)
    .await?;
    let Some((package, owner)) = copy else { return Ok(()) };
    if owner.as_deref() == Some("tendering") {
        clear(db, &package).await?;
        for statement in [
            "DELETE FROM oe_bid_management_package WHERE id = $1",
            "DELETE FROM oe_tender_legacy_map WHERE package_id = $1",
        ] {
            sqlx::query(statement).bind(&package).execute(&mut *db).await?;
        }
    }
    sqlx::query("DELETE FROM oe_tender_legacy_map WHERE source_table IN ($1, $2) AND source_id = $3")
        .bind(SOURCE)
        .bind(format!("failed:{SOURCE}"))
        .bind(source)
        .execute(db)
        .await?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ids_as_python_makes_them() {
        let space = "6ba7b810-9dad-11d1-80b4-00c04fd430c8";
        assert_eq!(uuid5(space, "python.org").unwrap(), "886313e1-3b8a-5372-9b90-0c9aee199e5d");
        let plain = "6a2c0000-0000-4000-8000-000000000001";
        for spelling in [plain, "{6A2C0000-0000-4000-8000-000000000001}", "6a2c0000000040008000000000000001"] {
            assert_eq!(id(Some(&json!(spelling))).as_deref(), Some(plain));
        }
        assert_eq!(id(Some(&json!("p1"))), None);
        assert_eq!(id(Some(&json!(7))), None);
    }

    #[test]
    fn amounts_of_any_shape() {
        let read = |value: Value| amount(Some(&value), 2, 16).unwrap();
        assert_eq!(read(json!("1, 234.565")), "1234.57");
        assert_eq!(read(json!(0.125)), "0.13");
        assert_eq!(read(json!(3)), "3.00");
        assert_eq!(read(json!("on request")), "0");
        assert_eq!(read(json!(true)), "0");
        assert_eq!(read(json!("10000000000000000")), "0");
        assert_eq!(amount(None, 4, 14).unwrap(), "0");
    }

    #[test]
    fn states_of_the_copy() {
        assert_eq!((status("closed", true), status("closed", false)), ("awarded", "cancelled"));
        assert_eq!((status(" Issued ", false), status("withdrawn", false)), ("published", "closed"));
    }

    #[test]
    fn headings_are_no_lines() {
        let line = |value: Value| is_line(value.as_object().unwrap()).unwrap();
        assert!(line(json!({"unit": "m2"})));
        assert!(!line(json!({"unit": "Section"})));
        assert!(!line(json!({"unit": "m2", "kind": "section"})));
        assert!(!line(json!({})));
    }
}
