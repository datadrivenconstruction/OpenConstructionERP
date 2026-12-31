//! The reads that work something out: estimates, price benchmarks, the checklist, the history,
//! the results of the offers and the findings of the validation rules.

use std::collections::BTreeMap;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, moment,
    page::PageQuery,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;
use sqlx::FromRow;

use crate::{
    BY_SOLICITATION, Listed, READ, paging, visible,
    write::{BY_ESTIMATE, Estimate, LineOut, totals},
    write_more::{Item, item_rows},
};

pub(crate) fn routes(module: Module) -> Module {
    let of = |param, project| Access::Filed { permission: READ, param, project };
    let pursuit = of("solicitation_id", BY_SOLICITATION);
    module
        .get(
            "get_estimate",
            "/api/v1/solicitations/estimates/{estimate_id}/",
            of("estimate_id", BY_ESTIMATE),
            State::On,
            estimate,
        )
        .get("list_estimates", "/api/v1/solicitations/{solicitation_id}/estimates/", pursuit, State::On, estimates)
        .get("rate_benchmarks", "/api/v1/solicitations/rate-benchmarks/", Access::Permission(READ), State::On, rates)
        .get(
            "list_requirements",
            "/api/v1/solicitations/{solicitation_id}/requirements/",
            pursuit,
            State::On,
            requirements,
        )
        .get("history", "/api/v1/solicitations/{solicitation_id}/history/", pursuit, State::On, history)
        .get("results", "/api/v1/solicitations/{solicitation_id}/results/", pursuit, State::On, results)
        .get("validation", "/api/v1/solicitations/{solicitation_id}/validation/", pursuit, State::On, validation)
}

/// The page of a list that was worked out as a whole.
fn page<T>(items: Vec<T>, offset: i64, limit: i64) -> Result<Listed<T>, Stop> {
    let total = i64::try_from(items.len()).map_err(|_| Stop::Forward("a list too long"))?;
    let skipped = usize::try_from(offset).map_err(|_| Stop::Forward("an offset Python refuses"))?;
    let kept = usize::try_from(limit).map_err(|_| Stop::Forward("a limit Python refuses"))?;
    let items = items.into_iter().skip(skipped).take(kept).collect();
    Ok(Listed { items, total, offset, limit })
}

// ── Estimates ────────────────────────────────────────────────────────────────

macro_rules! estimate_rows {
    ($tail:literal) => {
        concat!(
            "SELECT id, solicitation_id, revision_no, method, status, currency, assumptions, notes, ",
            "approved_at::text AS approved_at, promoted_boq_id FROM oe_solicitation_estimate ",
            $tail
        )
    };
}

async fn estimate(ctx: Ctx, _: Principal) -> Outcome {
    let id = ctx.id("estimate_id")?;
    let mut db = ctx.pool.acquire().await?;
    let row: Option<Estimate> =
        sqlx::query_as(estimate_rows!("WHERE id = $1")).bind(id).fetch_optional(&mut *db).await.map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such estimate, which Python says"))?;
    let sums = totals(id, &row.currency, &mut db).await?;
    let places = crate::write::places(&row.currency)?;
    let lines: Vec<LineOut> = sqlx::query_as(
        "SELECT kind, description, unit, quantity::text AS quantity, unit_cost::text AS unit_cost, \
         amount::text AS amount, assumptions, attachments::text AS attachments, wbs_code, schedule_ref, \
         baseline_ref, id, estimate_id, line_no, \
         coalesce(amount, round(quantity * unit_cost, $2))::text AS computed_amount \
         FROM oe_solicitation_estimate_line WHERE estimate_id = $1 ORDER BY line_no",
    )
    .bind(id)
    .bind(places)
    .fetch_all(&mut *db)
    .await
    .map_err(failed)?;
    #[derive(Serialize)]
    struct View {
        estimate: Estimate,
        lines: Vec<LineOut>,
        totals: crate::write::Totals,
    }
    Reply::json(&View { estimate: row, lines, totals: sums })
}

async fn estimates(ctx: Ctx, _: Principal) -> Outcome {
    let PageQuery { limit, offset } = paging(&ctx, 200, 1000)?;
    let mut db = ctx.pool.acquire().await?;
    let mut rows: Vec<Estimate> = sqlx::query_as(estimate_rows!("WHERE solicitation_id = $1 ORDER BY revision_no"))
        .bind(ctx.id("solicitation_id")?)
        .fetch_all(&mut *db)
        .await
        .map_err(failed)?;
    for row in &mut rows {
        row.totals = Some(totals(&row.id.0, &row.currency, &mut db).await?);
    }
    Reply::json(&page(rows, offset, limit)?)
}

// ── Price benchmarks ─────────────────────────────────────────────────────────

#[derive(FromRow)]
struct Priced {
    description: String,
    unit: String,
    unit_price: String,
    currency: String,
    price_kind: String,
    solicitation_title: String,
    proponent_name: String,
    source_record_id: Option<Id>,
    source_page: Option<i32>,
}

#[derive(Serialize)]
struct Benchmark {
    kind: &'static str,
    substitute_for_quote: bool,
    description: String,
    unit: String,
    unit_price: String,
    currency: String,
    price_kind: String,
    solicitation_title: String,
    proponent_name: String,
    source_record_id: Option<Id>,
    source_page: Option<i32>,
}

/// `str.casefold` of a text in the Latin alphabets, where it is the small letters. `ß` and a few
/// other letters fold into something else.
pub(crate) fn folded(text: &str) -> Result<String, Stop> {
    let plain = |c: char| {
        c.is_ascii() || ('\u{a0}'..='\u{24f}').contains(&c) && !matches!(c, 'µ' | 'ß' | 'İ' | 'ŉ' | 'ſ' | 'ǰ')
    };
    if text.chars().all(plain) {
        Ok(text.to_lowercase())
    } else {
        Err(Stop::Forward("letters Python folds by rules of its own"))
    }
}

fn sized<'a>(ctx: &'a Ctx, name: &str, least: usize, most: usize) -> Result<&'a str, Stop> {
    ctx.query(name)
        .filter(|text| (least..=most).contains(&text.chars().count()) && !text.contains('\0'))
        .ok_or(Stop::Forward("a value Python refuses"))
}

async fn rates(ctx: Ctx, user: Principal) -> Outcome {
    let PageQuery { limit, offset } = paging(&ctx, 200, 1000)?;
    let description = folded(py_strip(sized(&ctx, "description", 1, 500)?))?;
    let unit = folded(py_strip(sized(&ctx, "unit", 1, 20)?))?;
    let currency = sized(&ctx, "currency", 3, 3)?;
    if !currency.is_ascii() {
        return Err(Stop::Forward("capitals of another alphabet, which Python writes"));
    }
    // Python reads these in the order the database gives them, so no order is asked for here either.
    let lines: Vec<Priced> = sqlx::query_as(concat!(
        "SELECT l.description, l.unit, l.unit_price::text AS unit_price, l.currency, l.price_kind, \
         s.title AS solicitation_title, o.proponent_name, l.source_record_id, l.source_page \
         FROM oe_solicitation_offer_line l JOIN oe_solicitation_offer o ON o.id = l.offer_id \
         JOIN oe_solicitation s ON s.id = o.solicitation_id \
         WHERE l.verification = 'verified' AND l.unit_price IS NOT NULL AND l.currency = $3 AND ",
        visible!("s.project_id")
    ))
    .bind(user.is_admin())
    .bind(&user.id)
    .bind(currency.to_ascii_uppercase())
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut found = Vec::new();
    for line in lines {
        if folded(py_strip(&line.description))? != description || folded(py_strip(&line.unit))? != unit {
            continue;
        }
        found.push(Benchmark {
            kind: "benchmark",
            substitute_for_quote: false,
            description: line.description,
            unit: line.unit,
            unit_price: line.unit_price,
            currency: line.currency,
            price_kind: line.price_kind,
            solicitation_title: line.solicitation_title,
            proponent_name: line.proponent_name,
            source_record_id: line.source_record_id,
            source_page: line.source_page,
        });
    }
    Reply::json(&page(found, offset, limit)?)
}

// ── Checklist ────────────────────────────────────────────────────────────────

#[derive(Serialize)]
struct Summary {
    mandatory_total: usize,
    mandatory_checked: usize,
    mandatory_left: usize,
    mandatory_overdue: usize,
}

async fn requirements(ctx: Ctx, _: Principal) -> Outcome {
    let PageQuery { limit, offset } = paging(&ctx, 500, 2000)?;
    let items: Vec<Item> = sqlx::query_as(item_rows!(" WHERE r.solicitation_id = $1 ORDER BY r.created_at, r.id"))
        .bind(ctx.id("solicitation_id")?)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let counted = || items.iter().filter(|item| item.mandatory && item.status != "not_applicable");
    let total = counted().count();
    let checked = counted().filter(|item| item.status == "checked").count();
    let summary = Summary {
        mandatory_total: total,
        mandatory_checked: checked,
        mandatory_left: total - checked,
        mandatory_overdue: counted().filter(|item| item.overdue).count(),
    };
    #[derive(Serialize)]
    struct Checklist {
        #[serde(flatten)]
        page: Listed<Item>,
        summary: Summary,
    }
    Reply::json(&Checklist { page: page(items, offset, limit)?, summary })
}

// ── History ──────────────────────────────────────────────────────────────────

#[derive(Serialize, FromRow)]
struct Entry {
    kind: String,
    subject: String,
    from_value: String,
    to_value: String,
    reason: String,
    user_name: String,
    recorded_at: Option<String>,
    decided_on: Option<String>,
    before_history: bool,
}

const EVENTS: &str = concat!(
    "SELECT kind, subject, from_value, to_value, reason, user_name, CASE WHEN before_history THEN NULL ELSE ",
    moment!("created_at"),
    " END AS recorded_at, decided_on::text AS decided_on, before_history FROM oe_solicitation_event \
     WHERE solicitation_id = $1 ORDER BY created_at, id"
);

/// What was recorded on the rows themselves before there was a history, in Python's order.
const EARLIER: &str = "SELECT e.kind, e.subject, '' AS from_value, e.to_value, e.reason, \
     COALESCE(NULLIF(u.full_name, ''), u.email, '') AS user_name, NULL::text AS recorded_at, \
     e.on_day::text AS decided_on, true AS before_history FROM (\
     SELECT 1 AS place, 0 AS turn, 'estimating_approved' AS kind, '' AS subject, '' AS to_value, '' AS reason, \
     estimating_approved_by AS by_whom, estimating_approved_at AS on_day FROM oe_solicitation \
     WHERE id = $1 AND estimating_approved_at IS NOT NULL \
     UNION ALL SELECT 2, 0, 'bid_decision', '', bid_decision, COALESCE(bid_decision_reason, ''), bid_decided_by, \
     bid_decided_at FROM oe_solicitation WHERE id = $1 AND bid_decision <> 'pending' \
     UNION ALL SELECT 3, revision_no, 'estimate_approved', revision_no::text, '', '', approved_by, approved_at \
     FROM oe_solicitation_estimate WHERE solicitation_id = $1 AND approved_at IS NOT NULL \
     UNION ALL SELECT 4, 0, 'our_result', '', our_result, COALESCE(our_result_reason, ''), NULL, NULL::date \
     FROM oe_solicitation WHERE id = $1 AND our_result <> 'pending') e \
     LEFT JOIN oe_users_user u ON u.id::text = e.by_whom ORDER BY e.place, e.turn";

async fn history(ctx: Ctx, _: Principal) -> Outcome {
    let PageQuery { limit, offset } = paging(&ctx, 500, 2000)?;
    let id = ctx.id("solicitation_id")?;
    let events: Vec<Entry> = sqlx::query_as(EVENTS).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let derived: Vec<Entry> = sqlx::query_as(EARLIER).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let key = |entry: &Entry| {
        let subject = if entry.kind == "estimate_approved" { entry.subject.clone() } else { String::new() };
        (entry.kind.clone(), subject)
    };
    let known: Vec<(String, String)> = events.iter().map(key).collect();
    let (mut old, new): (Vec<Entry>, Vec<Entry>) = events.into_iter().partition(|entry| entry.before_history);
    // Python asks for the pair with the subject as it is, which only an estimate has.
    old.extend(derived.into_iter().filter(|entry| !known.contains(&(entry.kind.clone(), entry.subject.clone()))));
    // A day that is not known comes first, and equal days keep their order.
    old.sort_by(|a, b| a.decided_on.cmp(&b.decided_on));
    old.extend(new);
    Reply::json(&page(old, offset, limit)?)
}

// ── Offers, awards and what the rules find ───────────────────────────────────

#[derive(FromRow)]
struct Offered {
    id: String,
    parent: Option<String>,
    proponent_name: String,
    amount: Option<String>,
    priced: bool,
    status: String,
    published_rank: Option<i32>,
    is_ours: bool,
}

const OFFERED: &str = "SELECT id::text AS id, parent_offer_id::text AS parent, proponent_name, amount::text AS amount, \
     COALESCE(amount <> 0, false) AS priced, status, published_rank, is_ours \
     FROM oe_solicitation_offer WHERE solicitation_id = $1 ORDER BY created_at";

#[derive(Serialize, FromRow)]
struct Awarded {
    id: String,
    lot_code: String,
    offer_id: Option<String>,
    awardee_name: String,
    amount: Option<String>,
    currency: String,
    awarded_on: Option<String>,
    #[sqlx(default)]
    review_flags: Vec<String>,
}

const AWARDED: &str = "SELECT id::text AS id, lot_code, offer_id::text AS offer_id, awardee_name, \
     amount::text AS amount, currency, awarded_on::text AS awarded_on FROM oe_solicitation_award \
     WHERE solicitation_id = $1 ORDER BY lot_code";

/// `logic.superseded_offer_ids`.
fn revised(offers: &[Offered]) -> Vec<&str> {
    offers.iter().filter(|o| o.status != "withdrawn").filter_map(|o| o.parent.as_deref()).collect()
}

/// The lowest offer of each currency, the first of equal ones.
const LOWEST: &str = "SELECT DISTINCT ON (o.currency COLLATE \"C\") o.id::text AS offer_id, o.proponent_name, \
     o.amount::text AS amount, o.currency FROM oe_solicitation_offer o \
     WHERE o.solicitation_id = $1 AND o.amount IS NOT NULL AND o.status <> 'withdrawn' \
     AND NOT EXISTS (SELECT 1 FROM oe_solicitation_offer r WHERE r.solicitation_id = $1 \
     AND r.status <> 'withdrawn' AND r.parent_offer_id = o.id) \
     AND (NOT $2::bool OR (o.status <> 'disqualified' AND o.responsiveness <> 'non_responsive')) \
     ORDER BY o.currency COLLATE \"C\", o.amount, o.created_at";

#[derive(Serialize, FromRow)]
struct Lowest {
    offer_id: String,
    proponent_name: String,
    amount: String,
    currency: String,
}

#[derive(Serialize)]
struct Ranked<'a> {
    rank: i32,
    offer_id: &'a str,
    proponent_name: &'a str,
}

async fn results(ctx: Ctx, _: Principal) -> Outcome {
    let id = ctx.id("solicitation_id")?;
    let our_result: Option<String> = sqlx::query_scalar("SELECT our_result FROM oe_solicitation WHERE id = $1")
        .bind(id)
        .fetch_optional(&ctx.pool)
        .await?;
    let our_result = our_result.ok_or(Stop::Forward("Python words this refusal"))?;
    let offers: Vec<Offered> = sqlx::query_as(OFFERED).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut awards: Vec<Awarded> = sqlx::query_as(AWARDED).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    for award in &mut awards {
        let state = offers.iter().find(|o| Some(&o.id) == award.offer_id.as_ref()).map(|o| o.status.as_str());
        award.review_flags = state
            .filter(|state| matches!(*state, "withdrawn" | "disqualified"))
            .map(|state| vec![format!("offer_{state}")])
            .unwrap_or_default();
    }
    let lowest_submitted: Vec<Lowest> =
        sqlx::query_as(LOWEST).bind(id).bind(false).fetch_all(&ctx.pool).await.map_err(failed)?;
    let lowest_responsive: Vec<Lowest> =
        sqlx::query_as(LOWEST).bind(id).bind(true).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut ranking: Vec<Ranked<'_>> = offers
        .iter()
        .filter_map(|o| {
            o.published_rank.map(|rank| Ranked { rank, offer_id: &o.id, proponent_name: &o.proponent_name })
        })
        .collect();
    ranking.sort_by_key(|ranked| ranked.rank);
    #[derive(Serialize)]
    struct Results<'a> {
        offer_count: usize,
        unknown_amount_count: usize,
        lowest_submitted: Vec<Lowest>,
        lowest_responsive: Vec<Lowest>,
        published_ranking: Vec<Ranked<'a>>,
        awards: Vec<Awarded>,
        our_result: String,
        our_offer_ids: Vec<&'a str>,
    }
    Reply::json(&Results {
        offer_count: offers.len(),
        unknown_amount_count: offers.iter().filter(|o| o.amount.is_none()).count(),
        lowest_submitted,
        lowest_responsive,
        published_ranking: ranking,
        awards,
        our_result,
        our_offer_ids: offers.iter().filter(|o| o.is_ours).map(|o| o.id.as_str()).collect(),
    })
}

#[derive(FromRow)]
struct Pursued {
    currency: String,
    bid_due_date: Option<String>,
    bid_validity_until: Option<String>,
    status: String,
    our_result: String,
}

#[derive(FromRow)]
struct Bonded {
    reference: Option<String>,
    expiry_date: Option<String>,
    bid_validity_until: Option<String>,
    released: bool,
    soon: bool,
    noticed: bool,
}

#[derive(FromRow)]
struct Checked {
    title: String,
    mandatory: bool,
    status: String,
    overdue: bool,
    after_bid: bool,
    self_checked: bool,
}

const BONDED: &str = "SELECT b.reference, b.expiry_date::text AS expiry_date, \
     b.bid_validity_until::text AS bid_validity_until, b.release_status = 'released_confirmed' AS released, \
     COALESCE(b.expiry_date BETWEEN t.day AND t.day + s.bond_notice_days AND s.bond_notice_days <> 0, false) AS soon, \
     COALESCE(s.bond_notice_days <> 0, false) AS noticed \
     FROM oe_solicitation_bond b JOIN oe_solicitation s ON s.id = b.solicitation_id, \
     (SELECT (now() AT TIME ZONE 'UTC')::date AS day) t WHERE b.solicitation_id = $1 ORDER BY b.created_at DESC";

const CHECKED: &str = "SELECT r.title, r.mandatory, r.status, \
     COALESCE(r.status IN ('open', 'ready') AND CASE WHEN r.due_at IS NOT NULL THEN r.due_at < now() \
     ELSE now() >= ((s.bid_due_date + 1) + time '12:00') AT TIME ZONE 'UTC' END, false) AS overdue, \
     COALESCE((r.due_at AT TIME ZONE COALESCE(NULLIF(r.due_timezone, ''), 'UTC'))::date > s.bid_due_date \
     AND r.status <> 'not_applicable', false) AS after_bid, \
     COALESCE(r.status = 'checked' AND r.checked_by <> '' AND r.checked_by = r.prepared_by, false) AS self_checked \
     FROM oe_solicitation_requirement r JOIN oe_solicitation s ON s.id = r.solicitation_id \
     WHERE r.solicitation_id = $1 ORDER BY r.created_at, r.id";

#[derive(Serialize)]
struct Flagged {
    rule_id: &'static str,
    severity: &'static str,
    message: String,
    element_ref: Option<String>,
}

#[derive(Default)]
struct Findings(Vec<Flagged>);

impl Findings {
    fn warn(&mut self, rule_id: &'static str, message: String, element_ref: Option<String>) {
        self.0.push(Flagged { rule_id, severity: "warning", message, element_ref });
    }
}

/// `" ".join(name.split())`.
fn spaced(name: &str) -> String {
    name.split(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
        .filter(|part| !part.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

/// The rules of `validators.py`, in the order they are registered in.
fn findings(
    row: &Pursued,
    offers: &[Offered],
    awards: &[Awarded],
    bonds: &[Bonded],
    items: &[Checked],
) -> Result<Vec<Flagged>, Stop> {
    let mut found = Findings::default();
    let due = row.bid_due_date.as_deref();
    if let (Some(due), Some(validity)) = (due, row.bid_validity_until.as_deref())
        && validity < due
    {
        found.0.push(Flagged {
            rule_id: "solicitations.validity_after_due",
            severity: "error",
            message: format!("The bid validity ends on {validity}, before the due date {due}."),
            element_ref: None,
        });
    }
    if row.currency.chars().count() != 3 {
        found.warn("solicitations.currency_set", "The solicitation has no currency.".to_owned(), None);
    }
    let gone = revised(offers);
    let live = |o: &&Offered| o.status != "withdrawn" && !gone.contains(&o.id.as_str());
    let mut bidders: Vec<(String, Vec<String>)> = Vec::new();
    for offer in offers.iter().filter(live) {
        let name = spaced(&offer.proponent_name);
        let key = folded(&name)?;
        match bidders.iter_mut().find(|(known, _)| *known == key) {
            Some((_, names)) => names.push(name),
            None => bidders.push((key, vec![name])),
        }
    }
    for (_, names) in bidders.iter().filter(|(_, names)| names.len() > 1) {
        let message = format!("{} has {} separate offers.", names[0], names.len());
        found.warn("solicitations.proponent_once", message, Some(names[0].clone()));
    }
    let mut ranks: BTreeMap<i32, usize> = BTreeMap::new();
    for rank in offers.iter().filter_map(|o| o.published_rank) {
        *ranks.entry(rank).or_default() += 1;
    }
    for (rank, count) in ranks.into_iter().filter(|(_, count)| *count > 1) {
        let message = format!("{count} offers have rank {rank}.");
        found.warn("solicitations.rank_once", message, Some(rank.to_string()));
    }
    for award in awards {
        let state = offers.iter().find(|o| Some(&o.id) == award.offer_id.as_ref()).map(|o| o.status.as_str());
        if let Some(state @ ("withdrawn" | "disqualified")) = state {
            let name = [&award.lot_code, &award.awardee_name].into_iter().find(|text| !text.is_empty()).cloned();
            found.warn("solicitations.award_offer_live", format!("The awarded offer is {state}."), name);
        }
    }
    let decided = matches!(row.our_result.as_str(), "won" | "lost");
    if decided && !awards.is_empty() && offers.iter().any(|o| o.is_ours) {
        let mut ours = false;
        for award in awards {
            ours |= match award.offer_id.as_deref().filter(|id| !id.is_empty()) {
                Some(id) => offers.iter().any(|o| o.is_ours && o.id == id),
                None => {
                    let winner = folded(&spaced(&award.awardee_name))?;
                    let mut same = false;
                    for offer in offers.iter().filter(|o| o.is_ours) {
                        same |= folded(&spaced(&offer.proponent_name))? == winner;
                    }
                    same
                }
            };
        }
        if ours != (row.our_result == "won") {
            let message =
                if ours { "The award is recorded for us." } else { "The award is recorded for another bidder." };
            found.warn("solicitations.result_matches_award", message.to_owned(), None);
        }
    }
    if decided && !offers.iter().filter(live).filter(|o| o.is_ours).next_back().is_some_and(|o| o.priced) {
        found.warn("solicitations.own_offer_missing", "Our own offer has no amount.".to_owned(), None);
    }
    for bond in bonds {
        if let (Some(expiry), Some(validity)) = (&bond.expiry_date, &bond.bid_validity_until)
            && expiry < validity
        {
            let message = format!("The bond expires on {expiry}, before the bid validity ends on {validity}.");
            found.warn("solicitations.bond_expiry_covers_validity", message, bond.reference.clone());
        }
    }
    for bond in bonds.iter().filter(|bond| bond.noticed && bond.soon && !bond.released) {
        let message = format!("The bond expires on {}.", bond.expiry_date.as_deref().unwrap_or("None"));
        found.warn("solicitations.bond_expiring_soon", message, bond.reference.clone());
    }
    let sent = row.status == "submitted";
    for item in items.iter().filter(|item| item.mandatory && matches!(item.status.as_str(), "open" | "ready")) {
        let late = item.overdue || sent;
        let message =
            if late { "The mandatory item is still not checked." } else { "The mandatory item is not checked yet." };
        found.0.push(Flagged {
            rule_id: "solicitations.mandatory_item_open",
            severity: if late { "error" } else { "warning" },
            message: message.to_owned(),
            element_ref: Some(item.title.clone()),
        });
    }
    for item in items.iter().filter(|item| item.after_bid) {
        let message = format!("The bid is due on {}.", due.unwrap_or("None"));
        found.warn("solicitations.item_due_after_bid", message, Some(item.title.clone()));
    }
    for item in items.iter().filter(|item| item.self_checked) {
        let message = "The same person prepared and checked this item.".to_owned();
        found.warn("solicitations.item_self_checked", message, Some(item.title.clone()));
    }
    Ok(found.0)
}

async fn validation(ctx: Ctx, _: Principal) -> Outcome {
    // A pack or the company may have added to the rules or switched one off.
    ctx.state.runs_as_shipped("solicitations")?;
    let id = ctx.id("solicitation_id")?;
    let row: Option<Pursued> = sqlx::query_as(
        "SELECT currency, bid_due_date::text AS bid_due_date, bid_validity_until::text AS bid_validity_until, \
         status, our_result FROM oe_solicitation WHERE id = $1",
    )
    .bind(id)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let row = row.ok_or(Stop::Forward("Python words this refusal"))?;
    let offers: Vec<Offered> = sqlx::query_as(OFFERED).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let awards: Vec<Awarded> = sqlx::query_as(AWARDED).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let bonds: Vec<Bonded> = sqlx::query_as(BONDED).bind(id).fetch_all(&ctx.pool).await.map_err(failed)?;
    let live =
        !matches!(row.status.as_str(), "no_bid" | "awarded" | "lost" | "cancelled") && row.our_result == "pending";
    let items: Vec<Checked> =
        if live { sqlx::query_as(CHECKED).bind(id).fetch_all(&ctx.pool).await.map_err(failed)? } else { Vec::new() };
    let found = findings(&row, &offers, &awards, &bonds, &items)?;
    #[derive(Serialize)]
    struct Report<'a> {
        solicitation_id: &'a str,
        findings: Vec<Flagged>,
    }
    Reply::json(&Report { solicitation_id: id, findings: found })
}
