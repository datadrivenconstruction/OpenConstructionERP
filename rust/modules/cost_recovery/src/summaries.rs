//! What is owed, what came back and what a subcontractor still has to be charged. The database
//! adds the `numeric` amounts; its rounding is half away from zero, as Python rounds here.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    num::Num,
    stored::{Record, failed},
};
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

/// What Python's `str.strip` takes off, as far as a stored name can carry it.
macro_rules! blank {
    () => {
        "E' \\t\\n\\r\\f\\x0b'"
    };
}

macro_rules! charge {
    () => {
        "round(s.gross_amount * LEAST(GREATEST(s.chargeable_pct, 0), 1), 2)"
    };
}

const LEDGER: &str = concat!(
    "WITH item AS (SELECT COALESCE(NULLIF(btrim(s.responsible_party, ",
    blank!(),
    "), ''), 'unassigned') AS party, s.currency, s.gross_amount AS gross, ",
    charge!(),
    " AS chargeable, LEAST(GREATEST(s.recovered_amount, 0), ",
    charge!(),
    ") AS recovered, CASE WHEN s.status IN ('recovered', 'waived') THEN 0.00 ELSE GREATEST(",
    charge!(),
    " - s.recovered_amount, 0) END AS outstanding, s.status NOT IN ('recovered', 'waived') AS is_open \
     FROM oe_cost_recovery_back_charge s WHERE s.project_id = $1) \
     SELECT GROUPING(party) = 1 AS whole, party, currency, count(*) AS item_count, \
       count(*) FILTER (WHERE is_open) AS open_count, round(sum(gross), 2)::text AS gross_total, \
       round(sum(chargeable), 2)::text AS chargeable_total, round(sum(recovered), 2)::text AS recovered_total, \
       round(sum(outstanding), 2)::text AS outstanding_total \
     FROM item GROUP BY GROUPING SETS ((party, currency), (currency)) \
     ORDER BY CASE WHEN GROUPING(party) = 1 THEN round(sum(chargeable), 2) ELSE round(sum(outstanding), 2) END DESC, \
       party COLLATE \"C\", currency COLLATE \"C\""
);

#[derive(FromRow)]
struct Sum {
    whole: bool,
    party: Option<String>,
    currency: String,
    item_count: i64,
    open_count: i64,
    gross_total: String,
    chargeable_total: String,
    recovered_total: String,
    outstanding_total: String,
}

#[derive(Serialize)]
struct PartyRow {
    party: String,
    currency: String,
    item_count: i64,
    open_count: i64,
    gross_total: String,
    chargeable_total: String,
    recovered_total: String,
    outstanding_total: String,
}

#[derive(Serialize)]
struct CurrencyRow {
    currency: String,
    item_count: i64,
    chargeable_total: String,
    recovered_total: String,
    outstanding_total: String,
}

#[derive(Serialize)]
struct Ledger<'a> {
    project_id: &'a str,
    item_count: i64,
    open_count: i64,
    primary_currency: String,
    primary_outstanding: String,
    by_party: Vec<PartyRow>,
    by_currency: Vec<CurrencyRow>,
}

pub(crate) async fn ledger(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let sums: Vec<Sum> = sqlx::query_as(LEDGER).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut ledger = Ledger {
        project_id: project,
        item_count: 0,
        open_count: 0,
        primary_currency: String::new(),
        primary_outstanding: "0.00".to_owned(),
        by_party: Vec::new(),
        by_currency: Vec::new(),
    };
    for sum in sums {
        if sum.whole {
            if ledger.by_currency.is_empty() {
                ledger.primary_currency.clone_from(&sum.currency);
                ledger.primary_outstanding.clone_from(&sum.outstanding_total);
            }
            ledger.item_count += sum.item_count;
            ledger.open_count += sum.open_count;
            ledger.by_currency.push(CurrencyRow {
                currency: sum.currency,
                item_count: sum.item_count,
                chargeable_total: sum.chargeable_total,
                recovered_total: sum.recovered_total,
                outstanding_total: sum.outstanding_total,
            });
        } else {
            ledger.by_party.push(PartyRow {
                party: sum.party.unwrap_or_default(),
                currency: sum.currency,
                item_count: sum.item_count,
                open_count: sum.open_count,
                gross_total: sum.gross_total,
                chargeable_total: sum.chargeable_total,
                recovered_total: sum.recovered_total,
                outstanding_total: sum.outstanding_total,
            });
        }
    }
    Reply::json(&ledger)
}

/// `$1` the project, or nothing for the portfolio of the caller `$2`, `$3` whether an
/// administrator, live projects only, as `accessible_project_ids` decides.
const PERFORMANCE: &str = concat!(
    "WITH charge AS (SELECT s.currency, s.status, GREATEST(",
    charge!(),
    ", 0) AS chargeable, s.recovered_amount AS back, lower(btrim(COALESCE(s.metadata::json ->> \
     'traceability_band', ''), ",
    blank!(),
    ")) AS said FROM oe_cost_recovery_back_charge s WHERE CASE WHEN $1::text IS NOT NULL THEN s.project_id = $1 \
     ELSE s.project_id IN (SELECT j.id FROM oe_projects_project j WHERE j.status <> 'archived' AND ($3::bool \
       OR j.owner_id = $2 \
       OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                   WHERE m.user_id = $2) \
       OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
          IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $2))) END), \
     item AS (SELECT currency, chargeable, LEAST(GREATEST(back, 0), chargeable) AS recovered, \
       status, CASE WHEN said IN ('strong', 'moderate') THEN said ELSE 'weak' END AS band FROM charge), \
     full_item AS (SELECT currency, band, CASE WHEN band = 'strong' THEN 'high' ELSE 'low' END AS cohort, \
       chargeable, recovered, \
       CASE WHEN status IN ('recovered', 'waived', 'absorbed') THEN 0 \
            ELSE GREATEST(chargeable - recovered, 0) END AS outstanding, \
       CASE WHEN status IN ('waived', 'absorbed') THEN GREATEST(chargeable - recovered, 0) ELSE 0 END AS absorbed \
       FROM item) \
     SELECT currency, cohort, band, count(*) AS item_count, round(sum(chargeable), 2)::text AS chargeable_total, \
       round(sum(recovered), 2)::text AS recovered_total, round(sum(outstanding), 2)::text AS outstanding_total, \
       round(sum(absorbed), 2)::text AS absorbed_total, \
       CASE WHEN sum(chargeable) > 0 \
            THEN round(LEAST(GREATEST(sum(recovered) / sum(chargeable), 0), 1), 4)::text END AS rate \
     FROM full_item GROUP BY GROUPING SETS ((currency), (currency, cohort), (currency, band)) \
     ORDER BY round(sum(chargeable), 2) DESC, currency COLLATE \"C\""
);

#[derive(FromRow)]
struct Group {
    currency: String,
    cohort: Option<String>,
    band: Option<String>,
    item_count: i64,
    chargeable_total: String,
    recovered_total: String,
    outstanding_total: String,
    absorbed_total: String,
    rate: Option<String>,
}

#[derive(Serialize)]
struct Cohort {
    cohort: String,
    currency: String,
    item_count: i64,
    chargeable_total: String,
    recovered_total: String,
    outstanding_total: String,
    absorbed_total: String,
    rate: Option<String>,
}

#[derive(Serialize)]
struct Currency {
    currency: String,
    item_count: i64,
    chargeable_total: String,
    recovered_total: String,
    outstanding_total: String,
    absorbed_total: String,
    rate: Option<String>,
    by_cohort: Vec<Cohort>,
    by_band: Vec<Cohort>,
}

#[derive(Serialize)]
struct Performance<'a> {
    project_id: Option<&'a str>,
    item_count: i64,
    primary_currency: String,
    primary_rate: Option<String>,
    by_currency: Vec<Currency>,
}

/// The groups of one currency that carry one of the names, in the order of the names.
fn cohorts(groups: &[Group], currency: &str, names: &[&str], of: fn(&Group) -> Option<&str>) -> Vec<Cohort> {
    let named = |name: &str| groups.iter().find(|group| group.currency == currency && of(group) == Some(name));
    names
        .iter()
        .filter_map(|name| {
            named(name).map(|group| Cohort {
                cohort: (*name).to_owned(),
                currency: currency.to_owned(),
                item_count: group.item_count,
                chargeable_total: group.chargeable_total.clone(),
                recovered_total: group.recovered_total.clone(),
                outstanding_total: group.outstanding_total.clone(),
                absorbed_total: group.absorbed_total.clone(),
                rate: group.rate.clone(),
            })
        })
        .collect()
}

async fn performance_of(ctx: &Ctx, user: &Principal, project: Option<&str>) -> Outcome {
    let groups: Vec<Group> = sqlx::query_as(PERFORMANCE)
        .bind(project)
        .bind(&user.id)
        .bind(user.is_admin())
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let by_currency: Vec<Currency> = groups
        .iter()
        .filter(|group| group.cohort.is_none() && group.band.is_none())
        .map(|group| Currency {
            currency: group.currency.clone(),
            item_count: group.item_count,
            chargeable_total: group.chargeable_total.clone(),
            recovered_total: group.recovered_total.clone(),
            outstanding_total: group.outstanding_total.clone(),
            absorbed_total: group.absorbed_total.clone(),
            rate: group.rate.clone(),
            by_cohort: cohorts(&groups, &group.currency, &["high", "low"], |group| group.cohort.as_deref()),
            by_band: cohorts(&groups, &group.currency, &["strong", "moderate", "weak"], |group| group.band.as_deref()),
        })
        .collect();
    Reply::json(&Performance {
        project_id: project,
        item_count: by_currency.iter().map(|row| row.item_count).sum(),
        primary_currency: by_currency.first().map(|row| row.currency.clone()).unwrap_or_default(),
        primary_rate: by_currency.first().and_then(|row| row.rate.clone()),
        by_currency,
    })
}

pub(crate) async fn performance(ctx: Ctx, user: Principal) -> Outcome {
    performance_of(&ctx, &user, Some(ctx.project()?)).await
}

pub(crate) async fn portfolio(ctx: Ctx, user: Principal) -> Outcome {
    performance_of(&ctx, &user, None).await
}

/// The agreed charges of one subcontractor, oldest first.
const AGREED: &str = concat!(
    "SELECT s.id, s.project_id, s.source_ref, s.responsible_party, s.description, s.currency, ",
    charge!(),
    "::text AS chargeable, round(GREATEST(",
    charge!(),
    " - s.recovered_amount, 0), 2)::text AS outstanding FROM oe_cost_recovery_back_charge s \
     WHERE s.subcontractor_id = $1 AND s.status = 'agreed' AND s.project_id = $2 ORDER BY s.created_at"
);

#[derive(FromRow)]
struct Agreed {
    id: String,
    project_id: String,
    source_ref: String,
    responsible_party: String,
    description: String,
    currency: String,
    chargeable: String,
    outstanding: String,
}

#[derive(FromRow)]
struct Share {
    back_charge_id: String,
    party: String,
    share_amount: String,
}

#[derive(Serialize)]
struct Pending {
    back_charge_id: String,
    project_id: String,
    source_ref: String,
    description: String,
    currency: String,
    amount: Num,
    apportioned: bool,
}

#[derive(Serialize)]
struct PendingList<'a> {
    subcontractor_id: &'a str,
    items: Vec<Pending>,
    totals: Record,
}

fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored amount that is no number"))
}

/// A name as the shares are matched by.
fn folded(name: &str) -> String {
    name.trim().to_lowercase()
}

pub(crate) async fn pending(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let subcontractor = ask::required(ask::id(&ctx, "subcontractor_id")?)?;
    let rows: Vec<Agreed> =
        sqlx::query_as(AGREED).bind(subcontractor).bind(project).fetch_all(&ctx.pool).await.map_err(failed)?;
    let ids: Vec<&str> = rows.iter().map(|row| row.id.as_str()).collect();
    let shares: Vec<Share> = sqlx::query_as(
        "SELECT back_charge_id, party, share_amount::text AS share_amount \
         FROM oe_cost_recovery_apportionment WHERE back_charge_id = ANY($1)",
    )
    .bind(&ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let known: Vec<Option<String>> = sqlx::query_scalar(
        "SELECT unnest(ARRAY[legal_name, trade_name]) FROM oe_subcontractors_subcontractor WHERE id = $1",
    )
    .bind(subcontractor)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut names: Vec<String> = known.iter().flatten().map(|name| folded(name)).collect();
    names.push(subcontractor.to_lowercase());

    let mut items = Vec::new();
    let mut totals: Vec<(String, Num)> = Vec::new();
    for row in &rows {
        let outstanding = number(&row.outstanding)?;
        let of_row: Vec<&Share> = shares.iter().filter(|share| share.back_charge_id == row.id).collect();
        let apportioned = !of_row.is_empty();
        let amount = if apportioned {
            let own = folded(&row.responsible_party);
            let mut mine = Num::ZERO;
            for share in of_row {
                let party = folded(&share.party);
                if names.contains(&party) || (!own.is_empty() && party == own) {
                    mine = mine.plus(number(&share.share_amount)?)?;
                }
            }
            let chargeable = number(&row.chargeable)?;
            if chargeable.is_positive() {
                mine.times(outstanding)?.over(chargeable)?.round(2)?
            } else {
                Num::ZERO.round(2)?
            }
        } else {
            outstanding
        };
        if !amount.is_positive() {
            continue;
        }
        match totals.iter_mut().find(|(currency, _)| *currency == row.currency) {
            Some((_, total)) => *total = total.plus(amount)?,
            None => totals.push((row.currency.clone(), amount)),
        }
        items.push(Pending {
            back_charge_id: row.id.clone(),
            project_id: row.project_id.clone(),
            source_ref: row.source_ref.clone(),
            description: row.description.clone(),
            currency: row.currency.clone(),
            amount,
            apportioned,
        });
    }
    let totals = totals
        .into_iter()
        .map(|(currency, total)| Ok((currency, Value::String(total.round(2)?.to_string()))))
        .collect::<Result<Record, Stop>>()?;
    Reply::json(&PendingList { subcontractor_id: subcontractor, items, totals })
}
