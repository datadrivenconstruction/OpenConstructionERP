//! An estimate by the resource-index method: `resource_index_math.py` and the mapping of a bill in
//! `resource_index_service.py`, without a database.

use std::collections::{BTreeMap, BTreeSet, HashMap};

use http::StatusCode;
use oe_core::{
    Refusal, Stop,
    bill::{Line as BillLine, Object, shown, text_of},
    json::truthy,
    num::{Num, Plain},
    stored::{Id, Stored},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Map, Value, json};
use sqlx::FromRow;

const ZERO: Num = Num::new(0, 2);
pub const CURRENCY: &str = "RUB";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Labor,
    Machine,
    Operator,
    Material,
}

impl Kind {
    pub fn read(name: &str) -> Option<Self> {
        Some(match name {
            "labor" => Self::Labor,
            "machine" => Self::Machine,
            "operator" => Self::Operator,
            "material" => Self::Material,
            _ => return None,
        })
    }

    /// The type of a resource on a bill.
    fn of_type(name: &str) -> Option<Self> {
        match name {
            "labour" => Some(Self::Labor),
            "equipment" => Some(Self::Machine),
            _ => Self::read(name),
        }
    }

    const fn name(self) -> &'static str {
        match self {
            Self::Labor => "labor",
            Self::Machine => "machine",
            Self::Operator => "operator",
            Self::Material => "material",
        }
    }

    /// The index that prices it. An operator counts as machine operation.
    const fn group(self) -> &'static str {
        match self {
            Self::Labor => "labor",
            Self::Machine | Self::Operator => "machine",
            Self::Material => "material",
        }
    }
}

const WAGES: &str = "operator_wages";

pub struct Resource {
    pub code: String,
    pub name: String,
    pub unit: String,
    pub kind: Kind,
    pub quantity: Num,
    pub price: Num,
}

pub struct Position {
    pub reference: String,
    pub ordinal: String,
    pub description: String,
    pub unit: String,
    pub quantity: Num,
    pub work_type: String,
    pub source: &'static str,
    pub resources: Vec<Resource>,
}

#[derive(FromRow)]
pub struct Index {
    pub resource_group: String,
    pub value: Num,
    pub source: String,
    pub is_sample: bool,
}

#[derive(FromRow)]
pub struct Norm {
    pub code: String,
    pub label: String,
    pub nr: Num,
    pub sp: Num,
    pub source: String,
    pub is_sample: bool,
}

pub struct Vat {
    pub rate: Num,
    pub name: String,
}

#[derive(Serialize)]
struct LineOut {
    code: String,
    name: String,
    unit: String,
    kind: &'static str,
    quantity: Plain,
    base_unit_price: Plain,
    position_quantity: Plain,
    base_amount: Plain,
    index_group: &'static str,
    index: Plain,
    current_amount: Plain,
    operator_wage_index: Option<Plain>,
    operator_wage_current: Option<Plain>,
}

/// The figures a position and the whole estimate have in common.
#[derive(Serialize, Clone, Copy)]
struct Direct {
    base_ot: Plain,
    base_em: Plain,
    base_otm: Plain,
    base_m: Plain,
    base_direct: Plain,
    ot: Plain,
    em: Plain,
    otm: Plain,
    m: Plain,
    direct: Plain,
    fot: Plain,
}

impl Direct {
    const NOTHING: Self = Self {
        base_ot: Plain(ZERO),
        base_em: Plain(ZERO),
        base_otm: Plain(ZERO),
        base_m: Plain(ZERO),
        base_direct: Plain(ZERO),
        ot: Plain(ZERO),
        em: Plain(ZERO),
        otm: Plain(ZERO),
        m: Plain(ZERO),
        direct: Plain(ZERO),
        fot: Plain(ZERO),
    };

    fn add(&mut self, other: &Self) -> Result<(), Stop> {
        for (sum, more) in [
            (&mut self.base_ot, other.base_ot),
            (&mut self.base_em, other.base_em),
            (&mut self.base_otm, other.base_otm),
            (&mut self.base_m, other.base_m),
            (&mut self.base_direct, other.base_direct),
            (&mut self.ot, other.ot),
            (&mut self.em, other.em),
            (&mut self.otm, other.otm),
            (&mut self.m, other.m),
            (&mut self.direct, other.direct),
            (&mut self.fot, other.fot),
        ] {
            grow(sum, more)?;
        }
        Ok(())
    }
}

fn grow(sum: &mut Plain, more: Plain) -> Result<(), Stop> {
    sum.0 = sum.0.plus(more.0)?;
    Ok(())
}

#[derive(Serialize)]
struct PositionOut {
    #[serde(rename = "ref")]
    reference: String,
    ordinal: String,
    description: String,
    unit: String,
    quantity: Plain,
    work_type: String,
    work_type_source: &'static str,
    lines: Vec<LineOut>,
    #[serde(flatten)]
    direct: Direct,
    nr_pct: Plain,
    nr: Plain,
    sp_pct: Plain,
    sp: Plain,
    total: Plain,
}

#[derive(Serialize)]
struct WorkType {
    work_type: String,
    label: String,
    nr_pct: Plain,
    sp_pct: Plain,
    fot: Plain,
    nr: Plain,
    sp: Plain,
}

#[derive(Serialize)]
struct Totals {
    #[serde(flatten)]
    direct: Direct,
    nr: Plain,
    sp: Plain,
    total: Plain,
    vat_rate_pct: Plain,
    vat: Plain,
    total_with_vat: Plain,
}

#[derive(Serialize)]
struct IndexUsed {
    resource_group: &'static str,
    index_value: Plain,
    source: String,
    is_sample: bool,
}

#[derive(Serialize)]
struct NormUsed {
    work_type_code: String,
    label: String,
    nr_pct: Plain,
    sp_pct: Plain,
    source: String,
    is_sample: bool,
}

#[derive(Debug, Serialize)]
pub struct Excluded {
    position_id: String,
    ordinal: String,
    description: String,
    reason: &'static str,
    detail: String,
}

/// What the answer says about the bill, nothing for positions that were sent.
#[derive(Default)]
pub struct Bill {
    pub id: Option<Id>,
    pub name: Option<String>,
    pub project: Option<Id>,
    pub excluded: Vec<Excluded>,
}

pub struct Frame {
    pub region: String,
    pub quarter: String,
    pub day: String,
    pub currency: String,
}

#[derive(Serialize)]
pub struct Estimate {
    region_code: String,
    quarter: String,
    on_date: String,
    currency: String,
    vat_rate_pct: Plain,
    vat_tax_name: String,
    indices_used: Vec<IndexUsed>,
    norms_used: Vec<NormUsed>,
    uses_sample_data: bool,
    positions: Vec<PositionOut>,
    by_work_type: Vec<WorkType>,
    totals: Totals,
    excluded: Vec<Excluded>,
    priced_count: usize,
    excluded_count: usize,
    is_complete: bool,
    boq_id: Option<Id>,
    boq_name: Option<String>,
    project_id: Option<Id>,
}

/// A 422 whose detail has the message, the code and the facts.
pub fn refuse(message: &str, code: &str, facts: Value) -> Stop {
    let mut detail = Map::new();
    detail.insert("message".into(), message.into());
    detail.insert("code".into(), code.into());
    if let Value::Object(facts) = facts {
        detail.extend(facts);
    }
    Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, Value::Object(detail)).into()
}

/// `repr(text)` where nothing in it needs care.
fn repr(text: &str) -> Result<String, Stop> {
    let plain = |c: char| (c.is_ascii_graphic() && c != '\'' && c != '\\') || c == ' ' || c.is_alphabetic();
    if text.chars().all(plain) {
        Ok(format!("'{text}'"))
    } else {
        Err(Stop::Forward("a text Python spells in its own way"))
    }
}

fn lacks_operator(mut kinds: impl Iterator<Item = Kind> + Clone) -> bool {
    kinds.clone().any(|kind| kind == Kind::Machine) && !kinds.any(|kind| kind == Kind::Operator)
}

fn money(value: Num) -> Result<Num, Stop> {
    value.round(2)
}

fn share(amount: Num, percent: Num) -> Result<Num, Stop> {
    money(amount.times(percent)?.over(Num::HUNDRED)?)
}

fn label(position: &Position) -> String {
    let name = if position.ordinal.is_empty() { &position.reference } else { &position.ordinal };
    name.clone()
}

type Needed = BTreeMap<&'static str, Num>;

/// The index of every group that has a line.
fn needed(frame: &Frame, positions: &[Position], indices: &HashMap<String, Index>) -> Result<Needed, Stop> {
    let mut groups = BTreeSet::new();
    for line in positions.iter().flat_map(|position| &position.resources) {
        groups.insert(line.kind.group());
        if line.kind == Kind::Operator {
            groups.insert(WAGES);
        }
    }
    let missing: Vec<&str> = groups.iter().copied().filter(|group| !indices.contains_key(*group)).collect();
    if !missing.is_empty() {
        let (region, quarter) = (repr(&frame.region)?, repr(&frame.quarter)?);
        let message = format!("no index for {} in region {region}, quarter {quarter}", missing.join(", "));
        let facts = json!({"groups": missing, "region_code": frame.region, "quarter": frame.quarter});
        return Err(refuse(&message, "missing_index", facts));
    }
    let mut needed = Needed::new();
    for group in groups {
        let value = indices[group].value;
        if !value.is_positive() {
            let message = format!("index for '{group}' must be positive, got {value}");
            return Err(refuse(&message, "invalid_index", json!({"group": group})));
        }
        needed.insert(group, value);
    }
    Ok(needed)
}

fn check_norms(positions: &[Position], norms: &HashMap<String, Norm>) -> Result<BTreeSet<String>, Stop> {
    let used: BTreeSet<String> = positions.iter().map(|position| position.work_type.clone()).collect();
    let missing: Vec<&str> = used.iter().map(String::as_str).filter(|code| !norms.contains_key(*code)).collect();
    if !missing.is_empty() {
        let message = format!("no overhead and profit norm for work type(s) {}", missing.join(", "));
        return Err(refuse(&message, "missing_overhead_norm", json!({"work_types": missing})));
    }
    for code in &used {
        if norms[code].nr.is_negative() || norms[code].sp.is_negative() {
            let message = format!("NR and SP percentages for {} cannot be negative", repr(code)?);
            return Err(refuse(&message, "invalid_input", Value::Null));
        }
    }
    Ok(used)
}

fn price_line(line: Resource, quantity: Num, indices: &Needed) -> Result<LineOut, Stop> {
    let group = line.kind.group();
    let index = indices[group];
    let base = money(quantity.times(line.quantity)?.times(line.price)?)?;
    let wages = if line.kind == Kind::Operator { Some(indices[WAGES]) } else { None };
    Ok(LineOut {
        code: line.code,
        name: line.name,
        unit: line.unit,
        kind: line.kind.name(),
        quantity: Plain(line.quantity),
        base_unit_price: Plain(line.price),
        position_quantity: Plain(quantity),
        base_amount: Plain(base),
        index_group: group,
        index: Plain(index),
        current_amount: Plain(money(base.times(index)?)?),
        operator_wage_index: wages.map(Plain),
        operator_wage_current: wages.map(|index| money(base.times(index)?).map(Plain)).transpose()?,
    })
}

fn price(position: Position, indices: &Needed, norm: &Norm) -> Result<PositionOut, Stop> {
    let mut sums = Direct::NOTHING;
    let mut lines = Vec::with_capacity(position.resources.len());
    for line in position.resources {
        let kind = line.kind;
        let line = price_line(line, position.quantity, indices)?;
        let (base, current) = match kind {
            Kind::Labor => (&mut sums.base_ot, &mut sums.ot),
            Kind::Machine | Kind::Operator => (&mut sums.base_em, &mut sums.em),
            Kind::Material => (&mut sums.base_m, &mut sums.m),
        };
        grow(base, line.base_amount)?;
        grow(current, line.current_amount)?;
        if let Some(wages) = line.operator_wage_current {
            grow(&mut sums.base_otm, line.base_amount)?;
            grow(&mut sums.otm, wages)?;
        }
        lines.push(line);
    }
    sums.base_direct.0 = sums.base_ot.0.plus(sums.base_em.0)?.plus(sums.base_m.0)?;
    sums.direct.0 = sums.ot.0.plus(sums.em.0)?.plus(sums.m.0)?;
    sums.fot.0 = sums.ot.0.plus(sums.otm.0)?;
    let (nr, sp) = (share(sums.fot.0, norm.nr)?, share(sums.fot.0, norm.sp)?);
    Ok(PositionOut {
        reference: position.reference,
        ordinal: position.ordinal,
        description: position.description,
        unit: position.unit,
        quantity: Plain(position.quantity),
        work_type: position.work_type,
        work_type_source: position.source,
        lines,
        nr_pct: Plain(norm.nr),
        nr: Plain(nr),
        sp_pct: Plain(norm.sp),
        sp: Plain(sp),
        total: Plain(sums.direct.0.plus(nr)?.plus(sp)?),
        direct: sums,
    })
}

/// `compute_resource_index_estimate` with the answer built from it.
pub fn estimate(
    frame: Frame,
    positions: Vec<Position>,
    indices: &HashMap<String, Index>,
    norms: &HashMap<String, Norm>,
    vat: Vat,
    bill: Bill,
) -> Result<Estimate, Stop> {
    let silent: Vec<String> = positions
        .iter()
        .filter(|position| lacks_operator(position.resources.iter().map(|line| line.kind)))
        .map(label)
        .collect();
    if !silent.is_empty() {
        let message = format!(
            "position(s) {} have machine lines but no operator line; split the operators' wages out of the machine \
             price into an operator line (zero if the machine has no operator)",
            silent.join(", ")
        );
        return Err(refuse(&message, "missing_operator_wages", json!({"positions": silent})));
    }
    let needed = needed(&frame, &positions, indices)?;
    let used = check_norms(&positions, norms)?;

    let mut by_work_type: BTreeMap<String, WorkType> = BTreeMap::new();
    let mut sums = Direct::NOTHING;
    let (mut nr, mut sp, mut total) = (Plain(ZERO), Plain(ZERO), Plain(ZERO));
    let mut priced = Vec::with_capacity(positions.len());
    for position in positions {
        let norm = &norms[&position.work_type];
        let position = price(position, &needed, norm)?;
        let row = by_work_type.entry(position.work_type.clone()).or_insert_with(|| WorkType {
            work_type: norm.code.clone(),
            label: norm.label.clone(),
            nr_pct: Plain(norm.nr),
            sp_pct: Plain(norm.sp),
            fot: Plain(ZERO),
            nr: Plain(ZERO),
            sp: Plain(ZERO),
        });
        grow(&mut row.fot, position.direct.fot)?;
        grow(&mut row.nr, position.nr)?;
        grow(&mut row.sp, position.sp)?;
        sums.add(&position.direct)?;
        grow(&mut nr, position.nr)?;
        grow(&mut sp, position.sp)?;
        grow(&mut total, position.total)?;
        priced.push(position);
    }
    let tax = share(total.0, vat.rate)?;
    let indices_used: Vec<IndexUsed> = needed
        .iter()
        .map(|(group, value)| IndexUsed {
            resource_group: group,
            index_value: Plain(*value),
            source: indices[*group].source.clone(),
            is_sample: indices[*group].is_sample,
        })
        .collect();
    let norms_used: Vec<NormUsed> = used
        .iter()
        .map(|code| &norms[code])
        .map(|norm| NormUsed {
            work_type_code: norm.code.clone(),
            label: norm.label.clone(),
            nr_pct: Plain(norm.nr),
            sp_pct: Plain(norm.sp),
            source: norm.source.clone(),
            is_sample: norm.is_sample,
        })
        .collect();
    Ok(Estimate {
        region_code: frame.region,
        quarter: frame.quarter,
        on_date: frame.day,
        currency: frame.currency,
        vat_rate_pct: Plain(vat.rate),
        vat_tax_name: vat.name,
        uses_sample_data: indices_used.iter().any(|index| index.is_sample)
            || norms_used.iter().any(|norm| norm.is_sample),
        indices_used,
        norms_used,
        by_work_type: by_work_type.into_values().collect(),
        totals: Totals {
            direct: sums,
            nr,
            sp,
            total,
            vat_rate_pct: Plain(vat.rate),
            vat: Plain(tax),
            total_with_vat: Plain(total.0.plus(tax)?),
        },
        priced_count: priced.len(),
        positions: priced,
        excluded_count: bill.excluded.len(),
        is_complete: bill.excluded.is_empty(),
        excluded: bill.excluded,
        boq_id: bill.id,
        boq_name: bill.name,
        project_id: bill.project,
    })
}

// ── The positions of a bill ─────────────────────────────────────────────────

#[derive(FromRow)]
pub struct Row {
    pub id: Id,
    pub ordinal: String,
    pub description: String,
    pub unit: String,
    pub quantity: String,
    pub unit_rate: String,
    pub price_basis: Option<String>,
    pub metadata: Option<Stored<Value>>,
}

/// What a person has chosen for the bill.
pub struct Choices {
    pub region: String,
    pub quarter: String,
    pub default_work_type: String,
    pub work_types: Map<String, Value>,
    pub at_base_prices: bool,
}

type Why = (&'static str, String);

/// `_dec`: a stored number, or what Python says about it.
fn number(value: &Value) -> Result<Result<Num, String>, Stop> {
    if matches!(value, Value::Null | Value::Bool(_)) {
        return Ok(Err("not a number".into()));
    }
    let text = shown(value)?;
    let bare = py_strip(&text);
    if bare.is_empty() {
        return Ok(Ok(Num::ZERO));
    }
    if let Some(number) = Num::read(bare)? {
        if number.is_zero() && bare.starts_with('-') {
            return Err(Stop::Forward("a zero below zero"));
        }
        return Ok(Ok(number));
    }
    let word = bare.trim_start_matches(['+', '-']).to_ascii_lowercase();
    if ["inf", "infinity"].contains(&word.as_str()) || word.starts_with("nan") || word.starts_with("snan") {
        return Err(Stop::Forward("a number without an end"));
    }
    Ok(Err(format!("cannot read {} as a number", repr(&text)?)))
}

/// The distinct texts in order, joined.
fn listed(texts: impl Iterator<Item = String>) -> Option<String> {
    let texts: BTreeSet<String> = texts.collect();
    (!texts.is_empty()).then(|| texts.into_iter().collect::<Vec<_>>().join(", "))
}

fn lines(resources: &[&Object], kinds: &[Kind]) -> Result<Result<Vec<Resource>, String>, Stop> {
    let nothing = Value::from(0);
    let mut lines = Vec::with_capacity(resources.len());
    for (resource, kind) in resources.iter().zip(kinds) {
        let (code, name, unit) = (text_of(resource, "code")?, text_of(resource, "name")?, text_of(resource, "unit")?);
        let quantity = match number(resource.get("quantity").unwrap_or(&nothing))? {
            Ok(number) => number,
            Err(why) => return Ok(Err(why)),
        };
        let price = match number(resource.get("unit_rate").unwrap_or(&nothing))? {
            Ok(number) => number,
            Err(why) => return Ok(Err(why)),
        };
        let (code, name, unit) = (code.into_owned(), name.into_owned(), unit.into_owned());
        lines.push(Resource { code, name, unit, kind: *kind, quantity, price });
    }
    Ok(Ok(lines))
}

fn map_row(row: &Row, meta: &Object, currency: &str, choices: &Choices) -> Result<Result<Position, Why>, Stop> {
    let why = |reason, detail: &str| Ok(Err((reason, detail.to_owned())));
    let basis = py_strip(row.price_basis.as_deref().unwrap_or_default()).to_lowercase();
    if ["invoice", "quotation", "contract_rate", "historic"].contains(&basis.as_str()) {
        return why("not_base_prices", &basis);
    }
    let resources: Vec<&Object> = match meta.get("resources").filter(|value| truthy(value)) {
        Some(Value::Array(items)) => items.iter().filter_map(Value::as_object).collect(),
        // Python goes through the letters or the keys and finds no record among them.
        None | Some(Value::String(_) | Value::Object(_)) => Vec::new(),
        Some(_) => return Err(Stop::Forward("resources that are no list")),
    };
    if resources.is_empty() {
        return why("no_resources", "");
    }
    if resources.iter().any(|resource| resource.get("estimated").is_some_and(truthy)) {
        return why("estimated_resources", "");
    }
    if basis != "norm" && !choices.at_base_prices {
        return why("base_prices_unconfirmed", &basis);
    }
    let mut kinds = Vec::with_capacity(resources.len());
    let mut unmapped = Vec::new();
    let mut foreign = Vec::new();
    for resource in &resources {
        let kind = py_strip(&text_of(resource, "type")?).to_lowercase();
        match Kind::of_type(&kind) {
            Some(kind) => kinds.push(kind),
            None => unmapped.push(if kind.is_empty() { "(blank)".to_owned() } else { kind }),
        }
        let code = py_strip(&text_of(resource, "currency")?).to_uppercase();
        if !code.is_empty() && code != currency {
            foreign.push(code);
        }
    }
    if let Some(unmapped) = listed(unmapped.into_iter()) {
        return why("unmapped_resource_type", &unmapped);
    }
    if let Some(foreign) = listed(foreign.into_iter()) {
        return why("foreign_currency", &foreign);
    }
    if lacks_operator(kinds.iter().copied()) {
        return why("machine_without_operator_wages", "");
    }
    let chosen = choices.work_types.get(&row.id.0).and_then(Value::as_str);
    let (work_type, source) = match chosen {
        Some(code) => (code, "chosen"),
        None if !choices.default_work_type.is_empty() => (choices.default_work_type.as_str(), "default"),
        None => return why("no_work_type", ""),
    };
    let quantity = match number(&Value::from(row.quantity.as_str()))? {
        Ok(number) => number,
        Err(detail) => return why("bad_number", &detail),
    };
    let lines = match lines(&resources, &kinds)? {
        Ok(lines) => lines,
        Err(detail) => return why("bad_number", &detail),
    };
    if quantity.is_negative() || lines.iter().any(|line| line.quantity.is_negative() || line.price.is_negative()) {
        return why("bad_number", "negative quantity or price");
    }
    Ok(Ok(Position {
        reference: row.id.0.clone(),
        ordinal: row.ordinal.clone(),
        description: row.description.clone(),
        unit: row.unit.clone(),
        quantity,
        work_type: work_type.to_owned(),
        source,
        resources: lines,
    }))
}

fn left_out(id: &str, ordinal: &str, description: &str, (reason, detail): Why) -> Excluded {
    Excluded {
        position_id: id.to_owned(),
        ordinal: ordinal.to_owned(),
        description: description.chars().take(500).collect(),
        reason,
        detail,
    }
}

/// `map_boq_positions`, and what follows it for a bill in another currency than the method's.
pub fn map_bill(rows: &[Row], currency: &str, choices: &Choices) -> Result<(Vec<Position>, Vec<Excluded>), Stop> {
    let (mut mapped, mut excluded) = (Vec::new(), Vec::new());
    let none = Object::new();
    for row in rows {
        let meta = row.metadata.as_ref().and_then(|stored| stored.0.as_object()).unwrap_or(&none);
        let line = BillLine {
            unit: &row.unit,
            description: &row.description,
            quantity: &row.quantity,
            unit_rate: &row.unit_rate,
            total: "0",
            metadata: meta,
        };
        if line.is_section()? || line.is_empty()? {
            continue;
        }
        match map_row(row, meta, currency, choices)? {
            Ok(position) => mapped.push(position),
            Err(why) => excluded.push(left_out(&row.id.0, &row.ordinal, &row.description, why)),
        }
    }
    if currency != CURRENCY {
        for position in mapped.drain(..) {
            let why = ("foreign_currency", currency.to_owned());
            excluded.push(left_out(&position.reference, &position.ordinal, &position.description, why));
        }
    }
    Ok((mapped, excluded))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    fn resource(kind: Kind, quantity: &str, price: &str) -> Resource {
        let (code, name, unit) = (String::new(), String::new(), String::new());
        Resource { code, name, unit, kind, quantity: num(quantity), price: num(price) }
    }

    fn position(resources: Vec<Resource>) -> Position {
        Position {
            reference: "r".into(),
            ordinal: "1".into(),
            description: String::new(),
            unit: "m3".into(),
            quantity: num("10"),
            work_type: "earth".into(),
            source: "explicit",
            resources,
        }
    }

    fn run(positions: Vec<Position>, indices: &[(&str, &str)]) -> Result<Value, Stop> {
        let indices = indices.iter().map(|(group, value)| {
            let index =
                Index { resource_group: (*group).into(), value: num(value), source: "s".into(), is_sample: false };
            ((*group).to_owned(), index)
        });
        let norm = Norm {
            code: "earth".into(),
            label: "Earth".into(),
            nr: num("92.0000"),
            sp: num("46"),
            source: String::new(),
            is_sample: true,
        };
        let frame = Frame {
            region: "RU-MOW".into(),
            quarter: "2026-Q1".into(),
            day: "2026-02-01".into(),
            currency: CURRENCY.into(),
        };
        let vat = Vat { rate: num("22"), name: "VAT".into() };
        let norms = HashMap::from([("earth".to_owned(), norm)]);
        let answer = estimate(frame, positions, &indices.collect(), &norms, vat, Bill::default())?;
        Ok(serde_json::to_value(answer).unwrap())
    }

    const INDICES: [(&str, &str); 4] = [("labor", "30"), ("machine", "10"), (WAGES, "31.5"), ("material", "8.123456")];

    #[test]
    fn operators_count_once_in_direct_cost_and_again_in_the_wage_fund() {
        let lines = vec![
            resource(Kind::Labor, "2", "9.5"),
            resource(Kind::Machine, "0.5", "100"),
            resource(Kind::Operator, "0.5", "12"),
            resource(Kind::Material, "1.02", "50.01"),
        ];
        let answer = run(vec![position(lines)], &INDICES).unwrap();
        let totals = &answer["totals"];
        for (name, amount) in [
            ("base_ot", "190.00"),
            ("base_em", "560.00"),
            ("base_otm", "60.00"),
            ("base_m", "510.10"),
            ("ot", "5700.00"),
            ("em", "5600.00"),
            ("otm", "1890.00"),
            ("m", "4143.77"),
            ("direct", "15443.77"),
            ("fot", "7590.00"),
            ("nr", "6982.80"),
            ("sp", "3491.40"),
            ("total", "25917.97"),
            ("vat", "5701.95"),
            ("total_with_vat", "31619.92"),
        ] {
            assert_eq!(totals[name], amount, "{name}");
        }
        assert_eq!(answer["positions"][0]["total"], "25917.97");
        assert_eq!(answer["by_work_type"][0]["label"], "Earth");
        assert_eq!(answer["uses_sample_data"], true);
    }

    fn refused(answer: Result<Value, Stop>) -> Value {
        match answer {
            Err(Stop::Refuse(refusal)) => refusal.detail,
            _ => panic!("no refusal"),
        }
    }

    #[test]
    fn what_is_missing_is_named() {
        let wages = vec![resource(Kind::Operator, "1", "1"), resource(Kind::Labor, "1", "1")];
        let detail = refused(run(vec![position(wages)], &[("labor", "0")]));
        assert_eq!(detail["groups"], json!(["machine", WAGES]));
        assert_eq!(detail["message"], "no index for machine, operator_wages in region 'RU-MOW', quarter '2026-Q1'");
        let zero = refused(run(vec![position(vec![resource(Kind::Labor, "1", "1")])], &[("labor", "0.000000")]));
        assert_eq!(zero["message"], "index for 'labor' must be positive, got 0.000000");
        let machine = refused(run(vec![position(vec![resource(Kind::Machine, "1", "1")])], &INDICES));
        assert_eq!(machine["positions"], json!(["1"]));
        assert_eq!(run(Vec::new(), &[]).unwrap()["totals"]["total_with_vat"], "0.00");
    }

    fn row(basis: Option<&str>, quantity: &str, resources: Value) -> Row {
        Row {
            id: Id("p".into()),
            ordinal: "1".into(),
            description: "wall".into(),
            unit: "m3".into(),
            quantity: quantity.into(),
            unit_rate: "1".into(),
            price_basis: basis.map(str::to_owned),
            metadata: Some(Stored(json!({ "resources": resources }))),
        }
    }

    fn why(row: Row) -> (&'static str, String) {
        let choices = Choices {
            region: "X".into(),
            quarter: "2026-Q1".into(),
            default_work_type: "earth".into(),
            work_types: Map::new(),
            at_base_prices: false,
        };
        let (mapped, mut excluded) = map_bill(&[row], CURRENCY, &choices).unwrap();
        match excluded.pop() {
            Some(excluded) => (excluded.reason, excluded.detail),
            None => (mapped[0].source, String::new()),
        }
    }

    #[test]
    fn a_position_is_priced_or_says_why_not() {
        let labor = json!([{"type": "Labour", "quantity": 1.5, "unit_rate": "10"}]);
        assert_eq!(why(row(Some("norm"), "2", labor.clone())).0, "default");
        assert_eq!(why(row(None, "2", labor.clone())).0, "base_prices_unconfirmed");
        assert_eq!(why(row(Some(" Invoice "), "2", labor.clone())), ("not_base_prices", "invoice".into()));
        assert_eq!(why(row(Some("norm"), "-2", labor.clone())).1, "negative quantity or price");
        assert_eq!(why(row(Some("norm"), "x y", labor)).1, "cannot read 'x y' as a number");
        let detail = |resources| why(row(Some("norm"), "2", resources));
        assert_eq!(detail(json!([1, "a"])).0, "no_resources");
        assert_eq!(detail(json!([{"type": "labor", "estimated": true}])).0, "estimated_resources");
        assert_eq!(detail(json!([{"type": "tool"}, {"type": " "}])).1, "(blank), tool");
        assert_eq!(detail(json!([{"type": "labor", "currency": "eur"}])), ("foreign_currency", "EUR".into()));
        assert_eq!(detail(json!([{"type": "equipment"}])).0, "machine_without_operator_wages");
        assert_eq!(detail(json!([{"type": "labor", "quantity": null}])).1, "not a number");
    }
}
