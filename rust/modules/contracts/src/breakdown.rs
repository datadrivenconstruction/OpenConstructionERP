//! The payment breakdown of a contract as it is stored and as it would be after a change:
//! `sov_breakdown_service.load_state`, `current_plan`, `build_plan` and `view`. Nothing is written.
//! The findings are those of `SOV_BREAKDOWN_RULES` (sov_breakdown_rules.py:167), whose words are in
//! the code, in English.

use std::{
    cmp::Ordering,
    collections::{HashMap, HashSet},
};

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Outcome, Principal, Reply, Stop, Written, ask,
    bill::{Fx, Line, minor_units},
    body::{amount, id, list, one_of, text},
    json,
    num::Num,
    stored::{Id, failed},
    text::{is_id, py_strip},
};
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use sqlx::{FromRow, PgPool};

use crate::{MISSING, may_open};

const RULE_SET: &str = "contracts.sov_breakdown";
const REST: &str = "rest";
const PERCENT: &str = "percent";
const AMOUNT: &str = "amount";
const BAD: Stop = Stop::Forward("a link or a share that Python reads in its own way");

/// The rules in the order of registration: the fact each one reads, its id and its severity.
const RULES: [(&str, &str, &str); 10] = [
    ("shares", "SB-001", "error"),
    ("linked_twice", "SB-002", "warning"),
    ("no_weight", "SB-003", "error"),
    ("bad_target", "SB-004", "error"),
    ("no_value", "SB-005", "error"),
    ("changed", "SB-006", "warning"),
    ("difference", "SB-007", "warning"),
    ("billed", "SB-008", "warning"),
    ("pending", "SB-009", "info"),
    ("two_wholes", "SB-010", "error"),
];

#[derive(FromRow)]
struct Contract {
    project_id: Id,
    status: String,
    total_value: Option<Num>,
    currency: String,
}

#[derive(FromRow)]
struct LineRow {
    id: Id,
    parent_line_id: Option<Id>,
    code: Option<String>,
    description: Option<String>,
    scope_section: Option<String>,
    total_value: Option<Num>,
    metadata: Option<String>,
}

#[derive(FromRow)]
struct Stored {
    contract_line_id: Id,
    boq_position_id: Id,
    basis: String,
    share_percent: Num,
    amount: Num,
    source_total: Num,
    source_ordinal: String,
}

#[derive(FromRow)]
struct PositionRow {
    id: Id,
    boq_id: Id,
    parent_id: Option<Id>,
    ordinal: String,
    description: String,
    unit: String,
    quantity: String,
    unit_rate: String,
    total: String,
    metadata: Option<String>,
}

struct Leaf {
    id: String,
    code: String,
    description: String,
    scope_section: String,
    total_value: Option<Num>,
    metadata: Map<String, Value>,
}

#[derive(Clone)]
struct Source {
    position: String,
    basis: String,
    value: Option<Num>,
    percent: Num,
    amount: Num,
    source_total: Num,
}

impl Source {
    fn same_as(&self, other: &Self) -> Result<bool, Stop> {
        Ok(self.position == other.position
            && self.percent.compare(other.percent)? == Ordering::Equal
            && self.amount.compare(other.amount)? == Ordering::Equal
            && self.source_total.compare(other.source_total)? == Ordering::Equal)
    }
}

/// Lines and their shares, in the order the keys were first met.
#[derive(Default)]
struct Sources {
    order: Vec<(String, Vec<Source>)>,
    at: HashMap<String, usize>,
}

impl Sources {
    fn get(&self, key: &str) -> &[Source] {
        self.at.get(key).map_or(&[], |index| &self.order[*index].1)
    }

    fn push(&mut self, key: &str, source: Source) {
        let next = self.order.len();
        let index = *self.at.entry(key.to_owned()).or_insert(next);
        if index == next {
            self.order.push((key.to_owned(), Vec::new()));
        }
        self.order[index].1.push(source);
    }

    fn mapped(&self) -> HashSet<&str> {
        self.order.iter().flat_map(|(_, sources)| sources).map(|source| source.position.as_str()).collect()
    }
}

struct Position {
    row: PositionRow,
    section: bool,
    usable: bool,
    value: Num,
    quantity: Num,
}

struct State {
    contract_id: String,
    contract: Contract,
    lines: Vec<Leaf>,
    stored: HashMap<String, Vec<Stored>>,
    links: HashMap<String, String>,
    adjusts: HashMap<String, String>,
    billed: HashMap<String, Vec<String>>,
    /// Every row of the bills, in the order of the screen; a section has no value.
    rows: Vec<Position>,
    at: HashMap<String, usize>,
    boqs: Vec<(String, String)>,
    currency: String,
}

struct NewLine {
    key: String,
    code: String,
    description: String,
    scope_section: String,
    stated: Option<Num>,
    value: Option<Num>,
}

struct Plan<'a> {
    state: &'a State,
    sources: Sources,
    new_lines: Vec<NewLine>,
    manual: HashSet<String>,
    changed: HashSet<String>,
    facts: HashMap<&'static str, Vec<Vec<(&'static str, String)>>>,
    fingerprint: String,
}

/// `_dec` of a stored text: what is no finite number counts as nothing.
fn number(text: &str) -> Result<Num, Stop> {
    Ok(Num::read(text)?.unwrap_or(Num::ZERO))
}

fn sum(values: impl IntoIterator<Item = Num>) -> Result<Num, Stop> {
    values.into_iter().try_fold(Num::ZERO, Num::plus)
}

/// `value.quantize(Q4)`
fn four(value: Num) -> Result<String, Stop> {
    Ok(value.round_even(4)?.to_string())
}

/// `format(value.normalize(), "f")`
fn figure(value: Num) -> String {
    let text = oe_core::num::Plain(value).to_string();
    if text.contains('.') { text.trim_end_matches('0').trim_end_matches('.').to_owned() } else { text }
}

fn equal(a: Num, b: Num) -> Result<bool, Stop> {
    Ok(a.compare(b)? == Ordering::Equal)
}

fn short(text: &str, most: usize) -> String {
    text.chars().take(most).collect()
}

fn digest(value: &Value) -> String {
    Sha256::digest(json::dumps(value)).iter().map(|byte| format!("{byte:02x}")).collect()
}

/// An id that the metadata of a line names. Another spelling of one is Python's to read.
fn named(metadata: &Map<String, Value>, key: &str) -> Result<Option<String>, Stop> {
    match metadata.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) if text.is_empty() => Ok(None),
        Some(Value::String(text)) if is_id(text) => Ok(Some(text.clone())),
        Some(_) => Err(BAD),
    }
}

fn record(text: Option<&str>) -> Result<Map<String, Value>, Stop> {
    text.map_or_else(|| Ok(Map::new()), json::record)
}

impl State {
    fn position(&self, id: &str) -> Option<&Position> {
        self.at.get(id).map(|index| &self.rows[*index]).filter(|position| !position.section)
    }

    /// Where a position stands on the screen; nothing for a section or a row that is gone.
    fn order_of(&self, id: &str) -> Option<usize> {
        self.at.get(id).copied().filter(|index| !self.rows[*index].section)
    }

    /// The value of a position that is known to be one.
    fn value(&self, id: &str) -> Num {
        self.position(id).map_or(Num::ZERO, |position| position.value)
    }

    fn current(&self) -> Result<Sources, Stop> {
        let mut out = Sources::default();
        for line in &self.lines {
            if let Some(rows) = self.stored.get(&line.id) {
                for row in rows {
                    let value = match row.basis.as_str() {
                        REST => None,
                        PERCENT => Some(row.share_percent),
                        _ => Some(row.amount),
                    };
                    out.push(
                        &line.id,
                        Source {
                            position: row.boq_position_id.0.clone(),
                            basis: row.basis.clone(),
                            value,
                            percent: row.share_percent,
                            amount: row.amount,
                            source_total: row.source_total,
                        },
                    );
                }
            } else if let Some(position) = self.links.get(&line.id) {
                out.push(&line.id, whole_of(position, self.value(position)));
            }
        }
        Ok(out)
    }

    fn manual(&self) -> Vec<String> {
        let by_hand = |line: &&Leaf| line.metadata.get("sov_basis").and_then(Value::as_str) == Some("manual");
        let mut ids: Vec<String> = self.lines.iter().filter(by_hand).map(|line| line.id.clone()).collect();
        ids.sort();
        ids
    }

    fn mapping_hash(&self) -> Result<String, Stop> {
        let mut rows: Vec<Vec<String>> = Vec::new();
        for line in &self.lines {
            let stored = self.stored.get(&line.id);
            for row in stored.into_iter().flatten() {
                rows.push(vec![
                    line.id.clone(),
                    row.boq_position_id.0.clone(),
                    row.basis.clone(),
                    figure(row.share_percent),
                    figure(row.amount),
                ]);
            }
            if stored.is_none()
                && let Some(position) = self.links.get(&line.id)
            {
                rows.push(vec![line.id.clone(), position.clone()]);
            }
        }
        rows.sort();
        Ok(digest(&json!([rows, self.manual()])))
    }
}

fn whole_of(position: &str, total: Num) -> Source {
    Source {
        position: position.to_owned(),
        basis: REST.to_owned(),
        value: None,
        percent: Num::HUNDRED,
        amount: total,
        source_total: total,
    }
}

const CONTRACT: &str = "SELECT project_id, status, total_value::text AS total_value, currency \
    FROM oe_contracts_contract WHERE id = $1";
const LINES: &str = "SELECT id, parent_line_id, code, description, scope_section, \
    total_value::text AS total_value, metadata::text AS metadata \
    FROM oe_contracts_contract_line WHERE contract_id = $1 ORDER BY order_index, code";
const STORED: &str = "SELECT contract_line_id, boq_position_id, basis, share_percent::text AS share_percent, \
    amount::text AS amount, source_total::text AS source_total, source_ordinal \
    FROM oe_contracts_sov_allocation WHERE contract_id = $1 ORDER BY source_ordinal, boq_position_id";
const BILLED: &str = "SELECT DISTINCT l.contract_line_id, c.claim_number FROM oe_contracts_progress_claim_line l \
    JOIN oe_contracts_progress_claim c ON c.id = l.progress_claim_id WHERE l.contract_line_id = ANY($1)";
const BILLS_OF: &str = "SELECT boq_id FROM oe_boq_position WHERE id = ANY($1)";
const BOQS: &str = "SELECT id, name FROM oe_boq_boq WHERE id = ANY($1) AND project_id = $2";
const POSITIONS: &str = "SELECT id, boq_id, parent_id, ordinal, description, unit, quantity, unit_rate, total, \
    metadata::text AS metadata FROM oe_boq_position WHERE boq_id = ANY($1) ORDER BY boq_id, sort_order, ordinal, id";
const RATES: &str = "SELECT currency, fx_rates::text FROM oe_projects_project WHERE id = $1";

async fn load(pool: &PgPool, contract_id: &str, mut scope: HashSet<String>) -> Result<State, Stop> {
    let contract: Contract =
        sqlx::query_as(CONTRACT).bind(contract_id).fetch_optional(pool).await.map_err(failed)?.ok_or(MISSING)?;
    let all: Vec<LineRow> = sqlx::query_as(LINES).bind(contract_id).fetch_all(pool).await.map_err(failed)?;
    let parents: HashSet<String> =
        all.iter().filter_map(|line| line.parent_line_id.as_ref()).map(|p| p.0.clone()).collect();
    let mut lines = Vec::new();
    for row in all {
        if parents.contains(&row.id.0) {
            continue;
        }
        lines.push(Leaf {
            metadata: record(row.metadata.as_deref())?,
            id: row.id.0,
            code: row.code.unwrap_or_default(),
            description: row.description.unwrap_or_default(),
            scope_section: row.scope_section.unwrap_or_default(),
            total_value: row.total_value,
        });
    }
    let leaves: HashMap<&str, &Leaf> = lines.iter().map(|line| (line.id.as_str(), line)).collect();

    let found: Vec<Stored> = sqlx::query_as(STORED).bind(contract_id).fetch_all(pool).await.map_err(failed)?;
    let mut stored: HashMap<String, Vec<Stored>> = HashMap::new();
    for row in found {
        if leaves.contains_key(row.contract_line_id.0.as_str()) {
            stored.entry(row.contract_line_id.0.clone()).or_default().push(row);
        }
    }
    let mut links = HashMap::new();
    let mut adjusts = HashMap::new();
    for line in &lines {
        if stored.contains_key(&line.id) {
            continue;
        }
        if let Some(position) = named(&line.metadata, "boq_position_id")? {
            links.insert(line.id.clone(), position);
            continue;
        }
        // `adjusted_line_for`: a line of this contract that names no other one itself.
        let target = named(&line.metadata, "adjusts_line_id")?.and_then(|id| leaves.get(id.as_str()).copied());
        if let Some(target) = target
            && target.id != line.id
            && named(&target.metadata, "adjusts_line_id")?.is_none()
        {
            let name = if target.code.is_empty() { short(&target.id, 8) } else { target.code.clone() };
            adjusts.insert(line.id.clone(), name);
        }
    }

    let mut wanted: HashSet<&str> = links.values().map(String::as_str).collect();
    wanted.extend(stored.values().flatten().map(|row| row.boq_position_id.0.as_str()));
    if !wanted.is_empty() {
        let wanted: Vec<&str> = wanted.into_iter().collect();
        let bills: Vec<Id> = sqlx::query_scalar(BILLS_OF).bind(wanted).fetch_all(pool).await.map_err(failed)?;
        scope.extend(bills.into_iter().map(|bill| bill.0));
    }
    let mut boqs = Vec::new();
    if !scope.is_empty() {
        let scope: Vec<String> = scope.into_iter().collect();
        let found: Vec<(Id, Option<String>)> =
            sqlx::query_as(BOQS).bind(scope).bind(&contract.project_id.0).fetch_all(pool).await.map_err(failed)?;
        boqs = found.into_iter().map(|(id, name)| (id.0, name.unwrap_or_default())).collect();
    }
    let mut fx = Fx::new(None, None)?;
    let mut read: Vec<PositionRow> = Vec::new();
    if !boqs.is_empty() {
        let ids: Vec<&str> = boqs.iter().map(|(id, _)| id.as_str()).collect();
        read = sqlx::query_as(POSITIONS).bind(ids).fetch_all(pool).await.map_err(failed)?;
        let rates: Option<(Option<String>, Option<String>)> =
            sqlx::query_as(RATES).bind(&contract.project_id.0).fetch_optional(pool).await.map_err(failed)?;
        if let Some((currency, rates)) = rates {
            fx = Fx::new(currency.as_deref(), rates.as_deref())?;
        }
    }
    let mut rows = Vec::with_capacity(read.len());
    let mut at = HashMap::new();
    for row in read {
        let metadata = record(row.metadata.as_deref())?;
        let line = Line {
            unit: &row.unit,
            description: &row.description,
            quantity: &row.quantity,
            unit_rate: &row.unit_rate,
            total: &row.total,
            metadata: &metadata,
        };
        let section = line.is_section()?;
        // `is_priced_leaf`: no header and no item priced without a total.
        let kind = oe_core::bill::text_of(&metadata, "gaeb_provis")?;
        let usable = !section && py_strip(&kind).to_lowercase() != "withouttotal";
        let value = if section { Num::ZERO } else { line.cost(&fx)?.round_even(4)? };
        let quantity = number(&row.quantity)?;
        at.insert(row.id.0.clone(), rows.len());
        rows.push(Position { row, section, usable, value, quantity });
    }

    let mut billed: HashMap<String, Vec<String>> = HashMap::new();
    if !lines.is_empty() {
        let ids: Vec<&str> = lines.iter().map(|line| line.id.as_str()).collect();
        let found: Vec<(Id, Option<String>)> =
            sqlx::query_as(BILLED).bind(ids).fetch_all(pool).await.map_err(failed)?;
        for (line, claim) in found {
            billed.entry(line.0).or_default().push(claim.unwrap_or_default());
        }
        for numbers in billed.values_mut() {
            numbers.sort();
        }
    }
    let base = if fx.base.is_empty() { &contract.currency } else { &fx.base };
    let currency = base.to_uppercase();
    Ok(State {
        contract_id: contract_id.to_owned(),
        contract,
        lines,
        stored,
        links,
        adjusts,
        billed,
        rows,
        at,
        boqs,
        currency,
    })
}

impl<'a> Plan<'a> {
    fn new(state: &'a State, sources: Sources, new_lines: Vec<NewLine>) -> Self {
        Self {
            state,
            sources,
            new_lines,
            manual: HashSet::new(),
            changed: HashSet::new(),
            facts: HashMap::new(),
            fingerprint: String::new(),
        }
    }

    fn fact(&mut self, key: &'static str, params: Vec<(&'static str, String)>) {
        self.facts.entry(key).or_default().push(params);
    }

    fn names(&self) -> HashMap<String, String> {
        let name = |line: &Leaf| {
            let text = short(&line.description, 40);
            match (line.code.is_empty(), text.is_empty()) {
                (false, _) => line.code.clone(),
                (true, false) => text,
                (true, true) => short(&line.id, 8),
            }
        };
        let mut names: HashMap<String, String> =
            self.state.lines.iter().map(|line| (line.id.clone(), name(line))).collect();
        names.extend(self.new_lines.iter().map(|line| (line.key.clone(), line.code.clone())));
        names
    }

    fn scheduled(&self) -> Result<Num, Stop> {
        let stored = sum(self.state.lines.iter().map(|line| line.total_value.unwrap_or(Num::ZERO)))?;
        stored.plus(sum(self.new_lines.iter().map(|line| line.value.unwrap_or(Num::ZERO)))?)
    }

    fn pending(&self) -> Vec<&str> {
        let billed = self.state.lines.iter().filter(|line| !self.state.adjusts.contains_key(&line.id));
        let keys = billed.map(|line| line.id.as_str()).chain(self.new_lines.iter().map(|line| line.key.as_str()));
        keys.filter(|key| self.sources.get(key).is_empty() && !self.manual.contains(*key)).collect()
    }

    fn common(&mut self) -> Result<(), Stop> {
        let names = self.names();
        let mut unweighted = Vec::new();
        for (key, sources) in &self.sources.order {
            if sources.len() > 1 && sources.iter().all(|source| source.amount.is_zero()) {
                unweighted.push(names.get(key).unwrap_or(key).clone());
            }
        }
        for line in unweighted {
            self.fact("no_weight", vec![("line", line)]);
        }
        let scheduled = self.scheduled()?;
        let contract_sum = self.state.contract.total_value.unwrap_or(Num::ZERO);
        let empty = self.state.lines.is_empty() && self.new_lines.is_empty();
        if !equal(scheduled, contract_sum)? && !empty {
            let difference = contract_sum.minus(scheduled)?;
            self.fact(
                "difference",
                vec![
                    ("scheduled", scheduled.to_string()),
                    ("contract_sum", contract_sum.to_string()),
                    ("difference", difference.to_string()),
                ],
            );
        }
        let pending = self.pending().len();
        let mapped = self.sources.mapped();
        let open = self.state.rows.iter().filter(|p| p.usable && !mapped.contains(p.row.id.0.as_str())).count();
        if pending > 0 || open > 0 {
            self.fact("pending", vec![("lines", pending.to_string()), ("positions", open.to_string())]);
        }
        Ok(())
    }
}

/// The mapping as it is stored, with what stands out on it.
fn current(state: &State) -> Result<Plan<'_>, Stop> {
    let mut plan = Plan::new(state, state.current()?, Vec::new());
    plan.manual = state.manual().into_iter().collect();
    let names = plan.names();
    let mut on: Vec<(String, Vec<String>)> = Vec::new();
    let mut at: HashMap<String, usize> = HashMap::new();
    for (key, sources) in &plan.sources.order {
        for source in sources {
            let next = on.len();
            let index = *at.entry(source.position.clone()).or_insert(next);
            if index == next {
                on.push((source.position.clone(), Vec::new()));
            }
            on[index].1.push(key.clone());
        }
    }
    for (pid, keys) in on {
        let shares: Vec<&Source> =
            keys.iter().flat_map(|key| plan.sources.get(key)).filter(|source| source.position == pid).collect();
        let stored: Vec<&Stored> = keys
            .iter()
            .filter_map(|key| state.stored.get(key))
            .flatten()
            .filter(|row| row.boq_position_id.0 == pid)
            .collect();
        let lines = keys.iter().filter_map(|key| names.get(key)).cloned().collect::<Vec<_>>().join(", ");
        let Some(position) = state.position(&pid) else {
            let ordinal = stored.first().map_or_else(|| short(&pid, 8), |row| row.source_ordinal.clone());
            plan.fact("bad_target", vec![("ordinal", ordinal), ("line", lines)]);
            continue;
        };
        let ordinal = position.row.ordinal.clone();
        let mut double = keys.len() > 1;
        for share in &shares {
            double = double && equal(share.percent, Num::HUNDRED)?;
        }
        let Some(total) = shares.first().map(|share| share.source_total) else { continue };
        let whole = if total.is_zero() {
            equal(sum(shares.iter().map(|share| share.percent))?, Num::HUNDRED)?
        } else {
            equal(sum(shares.iter().map(|share| share.amount))?, total)?
        };
        let now = position.value;
        let mut moved = false;
        for row in &stored {
            moved = moved || !equal(row.source_total, now)?;
        }
        let unstored = stored.is_empty();
        if double {
            plan.fact("linked_twice", vec![("ordinal", ordinal.clone()), ("lines", lines.clone())]);
        }
        if unstored {
            continue;
        }
        if !whole && !double {
            plan.fact("shares", vec![("ordinal", ordinal.clone()), ("lines", lines)]);
        }
        if moved {
            let params = vec![("ordinal", ordinal), ("before", total.to_string()), ("after", now.to_string())];
            plan.fact("changed", params);
        }
    }
    plan.common()?;
    Ok(plan)
}

/// `allocate_exact`: parts by weight that add up to `total`, each rounded down to the quantum, the
/// steps left over to the parts that lost most.
fn allocate(total: Num, weights: &[Num], places: u32) -> Result<Vec<Num>, Stop> {
    let whole = sum(weights.iter().copied())?;
    if !whole.is_positive() || weights.iter().any(|weight| weight.is_negative()) {
        return Err(Stop::Forward("weights that Python refuses"));
    }
    let quantum = Num::new(1, places);
    let sign = Num::ZERO.minus(Num::ONE)?;
    let size = total.abs();
    let mut exact = Vec::with_capacity(weights.len());
    let mut parts = Vec::with_capacity(weights.len());
    for weight in weights {
        let share = size.times(*weight)?.over(whole)?;
        exact.push(share);
        parts.push(share.over(quantum)?.round_down(0)?.times(quantum)?);
    }
    let left = size.minus(sum(parts.iter().copied())?)?;
    let steps: usize = left.over(quantum)?.round_down(0)?.to_string().parse().map_err(|_| BAD)?;
    let lost = parts.iter().zip(&exact).map(|(part, share)| part.minus(*share)).collect::<Result<Vec<_>, _>>()?;
    let mut order: Vec<usize> = (0..parts.len()).collect();
    // Stable, so that the first of two equal ones comes first.
    order.sort_by(|a, b| lost[*a].compare(lost[*b]).unwrap_or(Ordering::Equal));
    for index in order.into_iter().take(steps) {
        parts[index] = parts[index].plus(quantum)?;
    }
    let tail = size.minus(sum(parts.iter().copied())?)?;
    if !tail.is_zero() {
        let mut heaviest = 0;
        for index in 1..weights.len() {
            if weights[index].compare(weights[heaviest])? == Ordering::Greater {
                heaviest = index;
            }
        }
        parts[heaviest] = parts[heaviest].plus(tail)?;
    }
    if total.is_negative() {
        return parts.into_iter().map(|part| part.times(sign)).collect();
    }
    Ok(parts)
}

/// The amounts and the percents of the shares.
type Shares = (Vec<Num>, Vec<Num>);

/// `split_position`: the amounts and percents of the shares of one position, or `None` where they
/// cannot be split as stated.
fn split(value: Num, shares: &[(&str, Num)], places: u32) -> Result<Option<Shares>, Stop> {
    if shares.iter().filter(|(basis, _)| *basis == REST).count() > 1 {
        return Ok(None);
    }
    let size = value.abs();
    let mut stated = Vec::with_capacity(shares.len());
    for (basis, share) in shares {
        if *basis == REST {
            stated.push(None);
            continue;
        }
        let given =
            if *basis == AMOUNT && value.is_negative() { share.times(Num::ZERO.minus(Num::ONE)?)? } else { *share };
        if !given.is_positive() || (*basis == AMOUNT && size.is_zero()) {
            return Ok(None);
        }
        stated.push(Some(if *basis == AMOUNT || size.is_zero() {
            given
        } else {
            size.times(given)?.over(Num::HUNDRED)?
        }));
    }
    let whole = if size.is_zero() { Num::HUNDRED } else { size };
    let taken = sum(stated.iter().flatten().copied())?;
    let has_rest = stated.iter().any(Option::is_none);
    let against = taken.compare(whole)?;
    if against == Ordering::Greater || (has_rest && against == Ordering::Equal) {
        return Ok(None);
    }
    let remainder = whole.minus(taken)?;
    let sizes: Vec<Num> = stated.into_iter().map(|x| x.unwrap_or(remainder)).collect();
    if !equal(sum(sizes.iter().copied())?, whole)? {
        return Ok(None);
    }
    if size.is_zero() {
        let percents = sizes.iter().map(|x| x.round_even(6)).collect::<Result<Vec<_>, _>>()?;
        return Ok(Some((vec![Num::ZERO; sizes.len()], percents)));
    }
    let open: Vec<usize> = (0..shares.len()).filter(|index| shares[*index].0 != AMOUNT).collect();
    let mut amounts: Vec<Num> =
        shares.iter().zip(&sizes).map(|((basis, _), x)| if *basis == AMOUNT { *x } else { Num::ZERO }).collect();
    if !open.is_empty() {
        let weights: Vec<Num> = open.iter().map(|index| sizes[*index]).collect();
        let parts = allocate(size.minus(sum(amounts.iter().copied())?)?, &weights, places)?;
        for (index, part) in open.iter().zip(parts) {
            amounts[*index] = part;
        }
    }
    let percents = shares
        .iter()
        .zip(&amounts)
        .map(|((basis, share), amount)| {
            if *basis == PERCENT { share.round_even(6) } else { amount.times(Num::HUNDRED)?.over(size)?.round_even(6) }
        })
        .collect::<Result<Vec<_>, _>>()?;
    if value.is_negative() {
        let sign = Num::ZERO.minus(Num::ONE)?;
        amounts = amounts.into_iter().map(|amount| amount.times(sign)).collect::<Result<Vec<_>, _>>()?;
    }
    Ok(Some((amounts, percents)))
}

/// Work out the mapping the body asks for.
fn build<'a>(state: &'a State, asked: Asked) -> Result<Plan<'a>, Stop> {
    let mut plan = Plan::new(state, Sources::default(), asked.new_lines);
    let mut order: HashMap<String, usize> = HashMap::new();
    for (index, line) in state.lines.iter().enumerate() {
        if !state.adjusts.contains_key(&line.id) {
            order.insert(line.id.clone(), index);
        }
    }
    for (index, line) in plan.new_lines.iter().enumerate() {
        order.insert(line.key.clone(), state.lines.len() + index);
    }
    let names = plan.names();
    let places = minor_units(&state.currency);
    let before = state.current()?;

    let mut by_position: Vec<(String, Vec<Share>)> = Vec::new();
    let mut at: HashMap<String, usize> = HashMap::new();
    let mut seen: HashSet<(String, String)> = HashSet::new();
    for row in asked.rows {
        let position = state.position(&row.position);
        let known = position.is_some_and(|position| position.usable);
        let pair = (row.line.clone(), row.position.clone());
        if !order.contains_key(&row.line) || !known || seen.contains(&pair) {
            let ordinal = position.map_or_else(|| short(&row.position, 8), |position| position.row.ordinal.clone());
            let line = names.get(&row.line).unwrap_or(&row.line).clone();
            plan.fact("bad_target", vec![("ordinal", ordinal), ("line", line)]);
            continue;
        }
        seen.insert(pair);
        let next = by_position.len();
        let index = *at.entry(row.position.clone()).or_insert(next);
        if index == next {
            by_position.push((row.position.clone(), Vec::new()));
        }
        by_position[index].1.push(row);
    }
    for (pid, mut entries) in by_position {
        entries.sort_by_key(|row| order.get(&row.line).copied());
        let total = state.value(&pid);
        let ordinal = state.position(&pid).map(|position| position.row.ordinal.clone()).unwrap_or_default();
        let lines = entries.iter().filter_map(|row| names.get(&row.line)).cloned().collect::<Vec<_>>().join(", ");
        let mut all_whole = entries.len() > 1;
        for row in &entries {
            all_whole = all_whole
                && (row.basis == REST
                    || (row.basis == PERCENT && equal(row.value.unwrap_or(Num::ZERO), Num::HUNDRED)?));
        }
        if all_whole {
            // Doubles stored before the split existed stay as they are, so other lines can be saved.
            let mut stored_so = true;
            for row in &entries {
                let mut held = false;
                for source in before.get(&row.line) {
                    held = held || (source.position == pid && equal(source.percent, Num::HUNDRED)?);
                }
                stored_so = stored_so && held;
            }
            let key = if stored_so { "linked_twice" } else { "two_wholes" };
            plan.fact(key, vec![("ordinal", ordinal), ("lines", lines)]);
            if stored_so {
                for row in &entries {
                    plan.sources.push(&row.line, whole_of(&pid, total));
                }
            }
            continue;
        }
        let shares: Vec<(&str, Num)> =
            entries.iter().map(|row| (row.basis.as_str(), row.value.unwrap_or(Num::ZERO))).collect();
        let Some((amounts, percents)) = split(total, &shares, places)? else {
            plan.fact("shares", vec![("ordinal", ordinal), ("lines", lines)]);
            continue;
        };
        for ((row, amount), percent) in entries.iter().zip(amounts).zip(percents) {
            let value = if row.basis == REST { None } else { Some(row.value.unwrap_or(Num::ZERO)) };
            plan.sources.push(
                &row.line,
                Source { position: pid.clone(), basis: row.basis.clone(), value, percent, amount, source_total: total },
            );
        }
    }
    for (_, sources) in &mut plan.sources.order {
        sources.sort_by_key(|source| state.order_of(&source.position));
    }
    plan.manual = asked
        .manual_lines
        .into_iter()
        .filter(|key| order.contains_key(key) && plan.sources.get(key).is_empty())
        .collect();

    value_new_lines(&mut plan, &asked.new_line_values, places)?;
    for line in &state.lines {
        let mut old: Vec<&Source> = before.get(&line.id).iter().collect();
        old.sort_by_key(|source| state.order_of(&source.position));
        let new = plan.sources.get(&line.id);
        let mut same = old.len() == new.len();
        if same {
            for (a, b) in old.iter().zip(new) {
                same = same && a.same_as(b)?;
            }
        }
        if same {
            continue;
        }
        plan.changed.insert(line.id.clone());
        if let Some(claims) = state.billed.get(&line.id) {
            let claims: Vec<&str> = claims.iter().map(String::as_str).filter(|n| !n.is_empty()).collect();
            let name = names.get(&line.id).cloned().unwrap_or_default();
            plan.fact("billed", vec![("line", name), ("claims", claims.join(", "))]);
        }
    }
    plan.common()?;
    plan.fingerprint = fingerprint(&plan)?;
    Ok(plan)
}

/// New lines take the value they state, the total of their positions, or a share of the contract sum.
fn value_new_lines(plan: &mut Plan<'_>, basis: &str, places: u32) -> Result<(), Stop> {
    let state = plan.state;
    let mapped = plan
        .new_lines
        .iter()
        .map(|line| sum(plan.sources.get(&line.key).iter().map(|source| source.amount)))
        .collect::<Result<Vec<_>, _>>()?;
    let mut open = Vec::new();
    for (index, line) in plan.new_lines.iter_mut().enumerate() {
        // A line worth nothing bills nothing, so a stated zero is a value nobody gave.
        match line.stated.filter(|value| !value.is_zero()) {
            Some(stated) => line.value = Some(stated.round_even(4)?),
            None => open.push(index),
        }
    }
    let contract = &state.contract;
    let own = if contract.currency.is_empty() { &state.currency } else { &contract.currency };
    if basis == "contract_sum" && !open.is_empty() {
        let left = contract.total_value.unwrap_or(Num::ZERO).minus(plan.scheduled()?)?;
        let weights: Vec<Num> = open.iter().map(|index| mapped[*index]).collect();
        if left.is_positive() && weights.iter().all(|weight| weight.is_positive()) {
            for (index, value) in open.iter().zip(allocate(left, &weights, places)?) {
                plan.new_lines[*index].value = Some(value);
            }
        }
    } else if own.to_uppercase() == state.currency {
        // Bill money is in the project currency; a contract in another one states its values.
        for index in open {
            plan.new_lines[index].value = Some(mapped[index]).filter(|value| !value.is_zero());
        }
    }
    let unvalued: Vec<String> =
        plan.new_lines.iter().filter(|line| line.value.is_none()).map(|line| line.code.clone()).collect();
    for line in unvalued {
        plan.fact("no_value", vec![("line", line)]);
    }
    Ok(())
}

/// What the preview showed: the contract, its mapping before, and the mapping after. The keys are
/// in the order of `sort_keys`.
fn fingerprint(plan: &Plan<'_>) -> Result<String, Stop> {
    let state = plan.state;
    let optional = |value: Option<Num>| value.map(figure).unwrap_or_default();
    let shares = |sources: &Sources| {
        let mut rows: Vec<[String; 6]> = sources
            .order
            .iter()
            .flat_map(|(key, items)| {
                items.iter().map(|s| {
                    [
                        key.clone(),
                        s.position.clone(),
                        s.basis.clone(),
                        figure(s.percent),
                        figure(s.amount),
                        figure(s.source_total),
                    ]
                })
            })
            .collect();
        rows.sort();
        rows
    };
    let lines: Vec<[String; 2]> =
        state.lines.iter().map(|line| [line.id.clone(), optional(line.total_value)]).collect();
    let mut billed: Vec<Vec<&String>> =
        state.billed.iter().map(|(line, claims)| std::iter::once(line).chain(claims).collect()).collect();
    billed.sort();
    let mut manual: Vec<&String> = plan.manual.iter().collect();
    manual.sort();
    let new: Vec<[String; 5]> = plan
        .new_lines
        .iter()
        .map(|n| [n.key.clone(), n.code.clone(), n.description.clone(), n.scope_section.clone(), optional(n.value)])
        .collect();
    Ok(digest(&json!({
        "after": shares(&plan.sources),
        "before": shares(&state.current()?),
        "billed": billed,
        "contract": [optional(state.contract.total_value), state.contract.status],
        "lines": lines,
        "manual": [state.manual(), manual],
        "new": new,
    })))
}

/// `rule.message.format(**fact)`
fn said(fact: &str, params: &[(&'static str, String)]) -> String {
    let of = |name: &str| params.iter().find(|(key, _)| *key == name).map_or("", |(_, value)| value.as_str());
    match fact {
        "shares" => {
            format!("Position {}: its shares on {} do not make up the whole position.", of("ordinal"), of("lines"))
        }
        "linked_twice" | "two_wholes" => format!(
            "Position {} is on more than one line in full ({}). State how it is split.",
            of("ordinal"),
            of("lines")
        ),
        "no_weight" => {
            format!("Line {} covers several positions without a value, so its progress cannot be weighted.", of("line"))
        }
        "bad_target" => {
            format!("A share on line {} names a position or line that cannot be used: {}.", of("line"), of("ordinal"))
        }
        "no_value" => format!("New line {} has no value. State one, or map priced positions to it.", of("line")),
        "changed" => {
            format!("Position {} was {} when it was mapped and is {} now.", of("ordinal"), of("before"), of("after"))
        }
        "difference" => format!(
            "The schedule of values is {}, the contract sum {}: difference {}.",
            of("scheduled"),
            of("contract_sum"),
            of("difference")
        ),
        "billed" => format!(
            "Line {} is already billed on {}. Those claims stay as they are; the next one uses the new mapping.",
            of("line"),
            of("claims")
        ),
        _ => format!("Not mapped yet: {} payment lines, {} positions.", of("lines"), of("positions")),
    }
}

/// `evaluate`: the errors first, then the warnings, each in the order of the rules.
fn findings(plan: &Plan<'_>) -> Vec<Value> {
    let mut out = Vec::new();
    for wanted in ["error", "warning", "info"] {
        for (fact, rule, severity) in RULES.iter().filter(|rule| rule.2 == wanted) {
            for params in plan.facts.get(fact).into_iter().flatten() {
                let values: Map<String, Value> =
                    params.iter().map(|(name, value)| ((*name).to_owned(), json!(value))).collect();
                out.push(json!({
                    "rule_id": rule,
                    "severity": severity,
                    "message": said(fact, params),
                    "key": fact,
                    "params": values,
                }));
            }
        }
    }
    out
}

fn view(plan: &Plan<'_>, with_positions: bool) -> Result<Value, Stop> {
    let state = plan.state;
    let contract = &state.contract;
    let stored_ordinal: HashMap<&str, &str> = state
        .stored
        .values()
        .flatten()
        .map(|row| (row.boq_position_id.0.as_str(), row.source_ordinal.as_str()))
        .collect();
    let source_row = |s: &Source| -> Result<Value, Stop> {
        let position = state.position(&s.position);
        let ordinal = position.map_or_else(
            || stored_ordinal.get(s.position.as_str()).copied().unwrap_or_default(),
            |position| position.row.ordinal.as_str(),
        );
        Ok(json!({
            "boq_position_id": s.position,
            "ordinal": ordinal,
            "description": position.map_or("", |position| position.row.description.as_str()),
            "missing": position.is_none(),
            "basis": s.basis,
            "value": s.value.map(figure),
            "percent": s.percent.to_string(),
            "amount": four(s.amount)?,
        }))
    };
    let line_row =
        |key: &str, code: &str, text: &str, section: &str, value: Option<Num>, is_new: bool| -> Result<Value, Stop> {
            let sources = plan.sources.get(key);
            let billed: Vec<&String> =
                state.billed.get(key).into_iter().flatten().filter(|claim| !claim.is_empty()).collect();
            Ok(json!({
                "id": key,
                "code": code,
                "description": text,
                "scope_section": section,
                "total_value": value.map(four).transpose()?,
                "mapped_amount": four(sum(sources.iter().map(|source| source.amount))?)?,
                "manual": plan.manual.contains(key),
                "changed": is_new || plan.changed.contains(key),
                "is_new": is_new,
                "billed_on": billed,
                "adjusts": state.adjusts.get(key).map_or("", String::as_str),
                "in_breakdown": state.stored.contains_key(key),
                "sources": sources.iter().map(&source_row).collect::<Result<Vec<_>, _>>()?,
            }))
        };
    let mut lines = Vec::new();
    for line in &state.lines {
        let value = Some(line.total_value.unwrap_or(Num::ZERO));
        lines.push(line_row(&line.id, &line.code, &line.description, &line.scope_section, value, false)?);
    }
    for new in &plan.new_lines {
        lines.push(line_row(&new.key, &new.code, &new.description, &new.scope_section, new.value, true)?);
    }
    let findings = findings(plan);
    let blocked = findings.iter().any(|finding| finding["severity"] == "error");
    let scheduled = plan.scheduled()?;
    let contract_sum = contract.total_value.unwrap_or(Num::ZERO);
    let mapped = plan.sources.mapped();
    let in_play: Vec<&Position> =
        state.rows.iter().filter(|p| !p.section && (p.usable || mapped.contains(p.row.id.0.as_str()))).collect();
    let unmapped: Vec<&&Position> = in_play.iter().filter(|p| !mapped.contains(p.row.id.0.as_str())).collect();
    let manual_moved = {
        let before: HashSet<String> = state.manual().into_iter().collect();
        plan.manual != before
    };
    let line_count = lines.len();
    let changed = plan.changed.len() + plan.new_lines.len();
    let mut out = json!({
        "contract_id": state.contract_id,
        "contract_status": contract.status,
        "currency": contract.currency,
        "bill_currency": state.currency,
        "can_edit": matches!(contract.status.as_str(), "draft" | "active" | "suspended"),
        "can_add_lines": contract.status == "draft",
        "contract_sum": four(contract_sum)?,
        "scheduled_total": four(scheduled)?,
        "difference": four(contract_sum.minus(scheduled)?)?,
        "bill_total": four(sum(in_play.iter().map(|p| p.value))?)?,
        "bill_unmapped": four(sum(unmapped.iter().map(|p| p.value))?)?,
        "line_count": line_count,
        "pending_lines": plan.pending().len(),
        "position_count": in_play.len(),
        "pending_positions": unmapped.len(),
        "boqs": state.boqs.iter().map(|(id, name)| json!({"id": id, "name": name})).collect::<Vec<_>>(),
        "lines": lines,
        "findings": findings,
        "changed_lines": changed,
        "can_apply": !plan.fingerprint.is_empty()
            && (!plan.changed.is_empty() || !plan.new_lines.is_empty() || manual_moved)
            && !blocked,
        "fingerprint": plan.fingerprint,
        "mapping_hash": state.mapping_hash()?,
    });
    if with_positions {
        let rows: Vec<Value> = in_play
            .iter()
            .map(|p| {
                // `_section_of`: the row right above, whatever it is.
                let above = p.row.parent_id.as_ref().and_then(|parent| state.at.get(&parent.0));
                let section = above.map_or("", |index| {
                    let row = &state.rows[*index].row;
                    if row.description.is_empty() { row.ordinal.as_str() } else { row.description.as_str() }
                });
                json!({
                    "id": p.row.id.0,
                    "boq_id": p.row.boq_id.0,
                    "ordinal": p.row.ordinal,
                    "description": p.row.description,
                    "section": section,
                    "unit": p.row.unit,
                    "quantity": p.quantity.to_string(),
                    "total": p.value.to_string(),
                })
            })
            .collect();
        out["positions"] = Value::Array(rows);
    }
    Ok(out)
}

pub(crate) async fn get(ctx: Ctx, user: Principal) -> Outcome {
    let contract = ctx.id("contract_id")?;
    let bill = ask::id(&ctx, "boq_id")?;
    let with_positions = ask::flag(&ctx, "positions")?.unwrap_or(true);
    ctx.state.runs_as_shipped(RULE_SET)?;
    may_open(&ctx, &user, contract).await?;
    let scope = bill.map(str::to_owned).into_iter().collect();
    let state = load(&ctx.pool, contract, scope).await?;
    Reply::json(&view(&current(&state)?, with_positions)?)
}

struct Share {
    line: String,
    position: String,
    basis: String,
    value: Option<Num>,
}

/// `BreakdownPayload`
pub struct Asked {
    rows: Vec<Share>,
    new_lines: Vec<NewLine>,
    manual_lines: Vec<String>,
    new_line_values: String,
    boq_ids: Vec<String>,
}

fn share(value: &Value) -> Option<Share> {
    let fields = Fields::of(value)?;
    let basis = fields.get("basis", one_of(&[PERCENT, AMOUNT, REST])).ok()?.or(REST.to_owned()).ok()?;
    Some(Share {
        line: fields.get("line", text(1, 100)).ok()?.required().ok()?,
        position: fields.get("boq_position_id", id).ok()?.required().ok()?,
        basis,
        value: fields.get("value", amount).ok()?.optional(),
    })
}

fn new_line(value: &Value) -> Option<NewLine> {
    let fields = Fields::of(value)?;
    let key = fields.get("key", text(0, 100)).ok()?.required().ok()?;
    let code = fields.get("code", text(1, 80)).ok()?.required().ok()?;
    let description = fields.get("description", text(0, 5000)).ok()?.or(String::new()).ok()?;
    let section = fields.get("scope_section", text(0, 255)).ok()?.or(String::new()).ok()?;
    let stated = fields.get("value", amount).ok()?.optional();
    key.starts_with("new:").then(|| NewLine {
        key,
        code: py_strip(&code).to_owned(),
        description: py_strip(&description).to_owned(),
        scope_section: py_strip(&section).to_owned(),
        stated,
        value: None,
    })
}

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let key = |value: &Value| value.as_str().map(str::to_owned);
        // Only apply needs it; a preview checks its length and nothing else.
        fields.get("mapping_hash", text(0, 64))?.or(String::new())?;
        Ok(Self {
            rows: fields.get("rows", list(0, 20_000, share))?.or(Vec::new())?,
            new_lines: fields.get("new_lines", list(0, 2_000, new_line))?.or(Vec::new())?,
            manual_lines: fields.get("manual_lines", list(0, 20_000, key))?.or(Vec::new())?,
            new_line_values: fields.get("new_line_values", one_of(&["mapped", "contract_sum"]))?.or("mapped".into())?,
            boq_ids: fields.get("boq_ids", list(0, 50, id))?.or(Vec::new())?,
        })
    }
}

/// A POST that changes nothing.
pub async fn preview(ctx: Ctx, user: Principal, asked: Asked, change: Change) -> Result<Written, Stop> {
    let contract = ctx.id("contract_id")?.to_owned();
    ctx.state.runs_as_shipped(RULE_SET)?;
    may_open(&ctx, &user, &contract).await?;
    let mut scope: HashSet<String> = asked.boq_ids.iter().cloned().collect();
    if !asked.rows.is_empty() {
        let named: Vec<&str> = asked.rows.iter().map(|row| row.position.as_str()).collect();
        let bills: Vec<Id> = sqlx::query_scalar(BILLS_OF).bind(named).fetch_all(&ctx.pool).await.map_err(failed)?;
        scope.extend(bills.into_iter().map(|bill| bill.0));
    }
    let state = load(&ctx.pool, &contract, scope).await?;
    let reply = Reply::json(&view(&build(&state, asked)?, false)?)?;
    Ok(change.done(reply, History::Silent("Python writes nothing here"), Events::Silent("and publishes nothing")))
}
