//! The ledger of bid outcomes: its entries and the summary of one currency.

use std::collections::{BTreeMap, HashMap};

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask,
    num::Num,
    stored::{Id, Stored, failed},
    text::py_strip,
};
use serde::Serialize;

include!(concat!(env!("OUT_DIR"), "/minor_units.rs"));

const READ: Access = Access::Permission("win_loss.read");

mod write;

#[must_use]
pub fn module() -> Module {
    let module = Module::new("win_loss").get("summary", "/api/v1/win-loss/summary", READ, State::On, summary).get(
        "list_entries",
        "/api/v1/win-loss/",
        READ,
        State::On,
        list_entries,
    );
    write::routes(module)
}

fn places(currency: &str) -> u32 {
    listed(&py_strip(currency).to_uppercase())
}

/// The prices of an entry as they are stored.
#[derive(Clone, Copy)]
struct Prices {
    ours: Num,
    winning: Option<Num>,
    second: Option<Num>,
}

fn price(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored price that is no number"))
}

impl Prices {
    fn read(ours: &str, winning: Option<&str>, second: Option<&str>) -> Result<Self, Stop> {
        Ok(Self {
            ours: price(ours)?,
            winning: winning.map(price).transpose()?,
            second: second.map(price).transpose()?,
        })
    }
}

/// The price with the decimals of its currency, or with all of them when it carries more.
fn shown(price: Num, places: u32) -> Result<Num, Stop> {
    let short = price.round(places)?;
    Ok(if short.compare(price)?.is_eq() { short } else { price })
}

const BANDS: [(&str, u128); 3] = [("small", 100_000), ("medium", 1_000_000), ("large", 10_000_000)];

fn size_band(price: Num) -> Result<&'static str, Stop> {
    for (name, bound) in BANDS {
        if price.compare(Num::new(bound, 0))?.is_lt() {
            return Ok(name);
        }
    }
    Ok("major")
}

/// An amount and its share in percent.
type Gap = Option<(Num, Num)>;

fn gap(difference: Num, base: Num, places: u32) -> Result<Gap, Stop> {
    Ok(Some((difference.round(places)?, difference.over(base)?.times(Num::HUNDRED)?.round(2)?)))
}

/// What a won bid left on the table, and how far a lost one was from the winner.
fn gaps(outcome: &str, prices: Prices, places: u32) -> Result<(Gap, Gap), Stop> {
    if !prices.ours.is_positive() {
        return Ok((None, None));
    }
    match (outcome, prices.second, prices.winning) {
        ("won", Some(second), _) => {
            let left = second.minus(prices.ours)?;
            Ok((if left.is_negative() { None } else { gap(left, prices.ours, places)? }, None))
        }
        ("lost", _, Some(winner)) if winner.is_positive() => {
            Ok((None, gap(prices.ours.minus(winner)?, winner, places)?))
        }
        _ => Ok((None, None)),
    }
}

#[derive(sqlx::FromRow)]
struct Row {
    id: Id,
    title: String,
    client_name: String,
    trade: String,
    project_id: Option<Id>,
    tender_id: Option<Id>,
    solicitation_id: Option<Id>,
    locked_fields: Stored<Option<Vec<String>>>,
    #[sqlx(rename = "submitted")]
    submitted_on: Option<String>,
    outcome: String,
    currency: String,
    our_price: String,
    winning_price: Option<String>,
    second_price: Option<String>,
    competitor_count: Option<i32>,
    lost_reason: Option<String>,
    notes: String,
    version: i32,
    created: String,
    updated: String,
}

#[derive(Serialize)]
struct Entry {
    id: Id,
    title: String,
    client_name: String,
    trade: String,
    project_id: Option<Id>,
    tender_id: Option<Id>,
    solicitation_id: Option<Id>,
    locked_fields: Vec<String>,
    submitted_on: Option<String>,
    outcome: String,
    currency: String,
    our_price: Num,
    winning_price: Option<Num>,
    second_price: Option<Num>,
    competitor_count: Option<i32>,
    lost_reason: Option<String>,
    notes: String,
    version: i32,
    size_band: &'static str,
    left_on_table: Option<Num>,
    left_on_table_pct: Option<Num>,
    gap_to_winner: Option<Num>,
    gap_to_winner_pct: Option<Num>,
    created_at: String,
    updated_at: String,
    /// Only a single entry is checked.
    warnings: [(); 0],
}

#[derive(Serialize)]
struct Page {
    items: Vec<Entry>,
    total: i64,
    offset: i64,
    limit: i64,
}

fn entry(row: Row) -> Result<Entry, Stop> {
    let prices = Prices::read(&row.our_price, row.winning_price.as_deref(), row.second_price.as_deref())?;
    let places = places(&row.currency);
    let (left, behind) = gaps(&row.outcome, prices, places)?;
    Ok(Entry {
        our_price: shown(prices.ours, places)?,
        winning_price: prices.winning.map(|price| shown(price, places)).transpose()?,
        second_price: prices.second.map(|price| shown(price, places)).transpose()?,
        size_band: size_band(prices.ours)?,
        left_on_table: left.map(|(amount, _)| amount),
        left_on_table_pct: left.map(|(_, share)| share),
        gap_to_winner: behind.map(|(amount, _)| amount),
        gap_to_winner_pct: behind.map(|(_, share)| share),
        id: row.id,
        title: row.title,
        client_name: row.client_name,
        trade: row.trade,
        project_id: row.project_id,
        tender_id: row.tender_id,
        solicitation_id: row.solicitation_id,
        locked_fields: row.locked_fields.0.unwrap_or_default(),
        submitted_on: row.submitted_on,
        outcome: row.outcome,
        currency: row.currency,
        competitor_count: row.competitor_count,
        lost_reason: row.lost_reason,
        notes: row.notes,
        version: row.version,
        created_at: row.created,
        updated_at: row.updated,
        warnings: [],
    })
}

/// The entries that name no project, or one the user may open.
macro_rules! seen {
    () => {
        "($2::bool OR t.project_id IS NULL OR t.project_id IN ( \
             SELECT j.id FROM oe_projects_project j WHERE j.owner_id = $1 \
                 OR j.id IN (SELECT m.project_id FROM (SELECT x.project_id FROM oe_teams_membership y \
                             JOIN oe_teams_team x ON x.id = y.team_id WHERE y.user_id = $1) m) \
                 OR COALESCE(j.legal_entity_id, (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1)) \
                    IN (SELECT legal_entity_id FROM oe_legal_entities_member WHERE user_id = $1))) "
    };
}
macro_rules! asked {
    () => {
        concat!(seen!(), "AND ($3::text IS NULL OR t.outcome = $3) AND ($4::text IS NULL OR t.client_name = $4) ")
    };
}
macro_rules! order {
    () => {
        "ORDER BY t.submitted_on DESC NULLS LAST, t.created_at DESC, t.id "
    };
}

const COUNT: &str = concat!("SELECT count(*) FROM oe_win_loss_entry t WHERE ", asked!());
/// An entry as `entry` reads it.
macro_rules! columns {
    () => {
        concat!(
            "SELECT t.id, t.title, t.client_name, t.trade, t.project_id, t.tender_id, t.solicitation_id, \
             coalesce(CASE WHEN t.solicitation_id IS NOT NULL THEN (t.metadata::json -> 'from_solicitation')::text END, \
                 'null') AS locked_fields, to_char(t.submitted_on, 'YYYY-MM-DD') AS submitted, t.outcome, t.currency, \
             t.our_price::text AS our_price, t.winning_price::text AS winning_price, \
             t.second_price::text AS second_price, t.competitor_count, t.lost_reason, t.notes, t.version, ",
            oe_core::moment!("t.created_at"),
            " AS created, ",
            oe_core::moment!("t.updated_at"),
            " AS updated FROM oe_win_loss_entry t "
        )
    };
}
use columns;

const LIST: &str = concat!(columns!(), "WHERE ", asked!(), order!(), "LIMIT $5 OFFSET $6");
/// As many entries as Python looks at.
const FIGURES: &str = concat!(
    "SELECT t.outcome, t.currency, t.client_name, t.trade, t.our_price::text AS our_price, \
     t.winning_price::text AS winning_price, t.second_price::text AS second_price, t.competitor_count \
     FROM oe_win_loss_entry t WHERE ",
    seen!(),
    order!(),
    "LIMIT 10000"
);

async fn list_entries(ctx: Ctx, user: Principal) -> Outcome {
    let outcome = ask::text(&ctx, "outcome", 0, 20)?.filter(|text| !text.is_empty());
    let client = ask::text(&ctx, "client", 0, 255)?.filter(|text| !text.is_empty());
    let offset = ask::whole(&ctx, "offset", 0, i64::MAX)?.unwrap_or(0);
    let limit = ask::whole(&ctx, "limit", 1, 5000)?.unwrap_or(500);
    let rows: Vec<Row> = sqlx::query_as(LIST)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(outcome)
        .bind(client)
        .bind(limit)
        .bind(offset)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let total = sqlx::query_scalar(COUNT)
        .bind(&user.id)
        .bind(user.is_admin())
        .bind(outcome)
        .bind(client)
        .fetch_one(&ctx.pool)
        .await?;
    let items = rows.into_iter().map(entry).collect::<Result<_, _>>()?;
    Reply::json(&Page { items, total, offset, limit })
}

#[derive(sqlx::FromRow)]
struct Figures {
    outcome: String,
    currency: String,
    client_name: String,
    trade: String,
    our_price: String,
    winning_price: Option<String>,
    second_price: Option<String>,
    competitor_count: Option<i32>,
}

#[derive(Serialize)]
struct Group {
    key: String,
    submitted: usize,
    won: u32,
    lost: u32,
    hit_rate_pct: Option<Num>,
    won_value: Num,
}

#[derive(Serialize)]
struct Summary {
    currency: String,
    currencies: Vec<String>,
    submitted: usize,
    won: u32,
    lost: u32,
    open: usize,
    hit_rate_pct: Option<Num>,
    won_value: Num,
    left_on_table: Num,
    left_on_table_wins: u32,
    avg_gap_to_winner_pct: Option<Num>,
    avg_competitors: Option<Num>,
    by_client: Vec<Group>,
    by_trade: Vec<Group>,
    by_size: Vec<Group>,
}

/// Won and lost bids, and the value of the won ones.
#[derive(Default)]
struct Tally {
    submitted: usize,
    won: u32,
    lost: u32,
    value: Num,
}

impl Tally {
    fn add(&mut self, outcome: &str, price: Num) -> Result<(), Stop> {
        self.submitted += 1;
        match outcome {
            "won" => {
                self.won += 1;
                // Python takes a price of zero as a bare 0.
                self.value = self.value.plus(if price.is_zero() { Num::ZERO } else { price })?;
            }
            "lost" => self.lost += 1,
            _ => {}
        }
        Ok(())
    }

    fn rate(&self) -> Result<Option<Num>, Stop> {
        let decided = self.won + self.lost;
        if decided == 0 {
            return Ok(None);
        }
        Num::new(self.won.into(), 0).over(Num::new(decided.into(), 0))?.times(Num::HUNDRED)?.round(1).map(Some)
    }
}

fn groups(tallies: BTreeMap<String, Tally>) -> Result<Vec<Group>, Stop> {
    let group = |(key, tally): (String, Tally)| {
        Ok(Group {
            key,
            submitted: tally.submitted,
            won: tally.won,
            lost: tally.lost,
            hit_rate_pct: tally.rate()?,
            won_value: tally.value,
        })
    };
    let mut groups = tallies.into_iter().map(group).collect::<Result<Vec<_>, Stop>>()?;
    groups.sort_by_key(|group| std::cmp::Reverse(group.submitted));
    Ok(groups)
}

fn average(sum: Num, count: u32) -> Result<Option<Num>, Stop> {
    if count == 0 { Ok(None) } else { sum.over(Num::new(count.into(), 0))?.round(1).map(Some) }
}

/// The currency most entries use, and of equals the first by name.
fn dominant(used: &BTreeMap<String, usize>) -> String {
    let top = used.values().max();
    used.iter().find(|(_, count)| Some(*count) == top).map(|(name, _)| name.clone()).unwrap_or_default()
}

fn summed(rows: &[Figures], currency: String, currencies: Vec<String>) -> Result<Summary, Stop> {
    let places = places(&currency);
    let mut all = Tally::default();
    let mut by: [HashMap<String, Tally>; 3] = Default::default();
    let (mut open, mut left_sum, mut left_count) = (0, Num::ZERO, 0);
    let (mut gap_sum, mut gap_count, mut rivals, mut rival_bids) = (Num::ZERO, 0, 0_u64, 0);
    for row in rows.iter().filter(|row| row.currency == currency) {
        let prices = Prices::read(&row.our_price, row.winning_price.as_deref(), row.second_price.as_deref())?;
        all.add(&row.outcome, prices.ours)?;
        let keys = [py_strip(&row.client_name), py_strip(&row.trade), size_band(prices.ours)?];
        for (tallies, key) in by.iter_mut().zip(keys) {
            tallies.entry(key.to_owned()).or_default().add(&row.outcome, prices.ours)?;
        }
        open += usize::from(row.outcome == "pending");
        let (left, behind) = gaps(&row.outcome, prices, places)?;
        if let Some((amount, _)) = left {
            left_sum = left_sum.plus(amount)?;
            left_count += 1;
        }
        if let Some((_, share)) = behind {
            gap_sum = gap_sum.plus(share)?;
            gap_count += 1;
        }
        let count = row.competitor_count.filter(|count| *count != 0 && matches!(row.outcome.as_str(), "won" | "lost"));
        if let Some(count) = count {
            rivals += u64::try_from(count).map_err(|_| Stop::Forward("a negative count"))?;
            rival_bids += 1;
        }
    }
    let [by_client, by_trade, by_size] = by.map(|tallies| groups(tallies.into_iter().collect()));
    Ok(Summary {
        currency,
        currencies,
        submitted: all.submitted,
        won: all.won,
        lost: all.lost,
        open,
        hit_rate_pct: all.rate()?,
        won_value: all.value,
        left_on_table: left_sum,
        left_on_table_wins: left_count,
        avg_gap_to_winner_pct: average(gap_sum, gap_count)?,
        avg_competitors: average(Num::new(rivals.into(), 0), rival_bids)?,
        by_client: by_client?,
        by_trade: by_trade?,
        by_size: by_size?,
    })
}

async fn summary(ctx: Ctx, user: Principal) -> Outcome {
    let currency = ask::text(&ctx, "currency", 0, 10)?;
    let rows: Vec<Figures> =
        sqlx::query_as(FIGURES).bind(&user.id).bind(user.is_admin()).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut used: BTreeMap<String, usize> = BTreeMap::new();
    for row in &rows {
        *used.entry(row.currency.clone()).or_default() += 1;
    }
    let chosen = currency.map_or_else(|| dominant(&used), str::to_uppercase);
    Reply::json(&summed(&rows, chosen, used.into_keys().collect())?)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn row(outcome: &str, ours: &str, winning: Option<&str>, second: Option<&str>) -> Figures {
        Figures {
            outcome: outcome.into(),
            currency: "EUR".into(),
            client_name: " A ".into(),
            trade: String::new(),
            our_price: ours.into(),
            winning_price: winning.map(Into::into),
            second_price: second.map(Into::into),
            competitor_count: Some(3),
        }
    }

    #[test]
    fn a_summary() {
        let rows = [
            row("won", "100.0000", None, Some("110.5000")),
            row("won", "0.0000", None, None),
            row("lost", "300.0000", Some("200.0000"), None),
            row("pending", "20000000.0000", None, None),
        ];
        let sum = summed(&rows, "EUR".into(), vec!["EUR".into()]).unwrap();
        assert_eq!((sum.submitted, sum.won, sum.lost, sum.open), (4, 2, 1, 1));
        assert_eq!(sum.hit_rate_pct.unwrap().to_string(), "66.7");
        assert_eq!(sum.won_value.to_string(), "100.0000");
        assert_eq!(sum.left_on_table.to_string(), "10.50");
        assert_eq!(sum.avg_gap_to_winner_pct.unwrap().to_string(), "50.0");
        assert_eq!(sum.avg_competitors.unwrap().to_string(), "3.0");
        assert_eq!(sum.by_client[0].key, "A");
        assert_eq!(sum.by_size.iter().map(|group| group.key.as_str()).collect::<Vec<_>>(), ["small", "major"]);
        let none = summed(&rows, "CHF".into(), Vec::new()).unwrap();
        assert_eq!(none.left_on_table.to_string(), "0");
    }

    #[test]
    fn decimals_of_the_currency() {
        assert_eq!(shown(price("5.5000").unwrap(), places(" eur")).unwrap().to_string(), "5.50");
        assert_eq!(shown(price("5.5000").unwrap(), places("JPY")).unwrap().to_string(), "5.5000");
        assert_eq!(shown(price("5.0000").unwrap(), places("JPY")).unwrap().to_string(), "5");
    }
}
