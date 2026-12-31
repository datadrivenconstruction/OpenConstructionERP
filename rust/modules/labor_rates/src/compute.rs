//! The build-up of an hourly rate and of a crew from what is sent, `rate_math.py`. Nothing is kept.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Reply, Stop, Written, body,
    num::{Num, Plain},
};
use serde::Serialize;
use serde_json::Value;

use super::places;

struct OnCost {
    label: String,
    fixed: bool,
    value: Num,
}

struct Member {
    trade: String,
    count: i64,
    rate: Num,
}

/// `ComputeRequest`
pub(crate) struct Sent {
    base_wage: Num,
    currency: String,
    components: Vec<OnCost>,
    crew: Vec<Member>,
}

/// A list of at most `most` records.
fn records<'a>(fields: &Fields<'a>, name: &str, most: usize) -> Result<Vec<Fields<'a>>, Stop> {
    const ODD: Stop = Stop::Forward("a list Python refuses");
    let sent = match fields.get(name, Value::as_array)? {
        body::Field::Absent => return Ok(Vec::new()),
        sent => sent.required()?,
    };
    if sent.len() > most {
        return Err(ODD);
    }
    sent.iter().map(|item| Fields::of(item).ok_or(ODD)).collect()
}

impl Input for Sent {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let number = body::decimal(18, 4);
        let components = records(fields, "components", 100)?
            .iter()
            .map(|item| {
                Ok(OnCost {
                    label: item.get("label", body::stripped(1, 255))?.required()?,
                    fixed: item.get("kind", body::one_of(&["percentage", "fixed"]))?.or("percentage".into())?
                        == "fixed",
                    value: item.get("value", &number)?.or(Num::ZERO)?,
                })
            })
            .collect::<Result<_, Stop>>()?;
        let crew = records(fields, "crew", 200)?
            .iter()
            .map(|item| {
                Ok(Member {
                    trade: item.get("trade", body::stripped(1, 120))?.required()?,
                    count: item.get("count", body::whole(0, 100_000))?.or(1)?,
                    rate: item.get("all_in_rate", &number)?.or(Num::ZERO)?,
                })
            })
            .collect::<Result<_, Stop>>()?;
        Ok(Self {
            base_wage: fields.get("base_wage", &number)?.or(Num::ZERO)?,
            currency: fields.get("currency", body::stripped(0, 3))?.or(String::new())?,
            components,
            crew,
        })
    }
}

#[derive(Serialize)]
struct Line {
    label: String,
    kind: &'static str,
    value: Plain,
    amount: Plain,
    subtotal: Plain,
}

#[derive(Serialize)]
struct CrewLine {
    trade: String,
    count: i64,
    all_in_rate: Plain,
    line_cost: Plain,
}

#[derive(Serialize)]
struct Crew {
    currency: String,
    headcount: i64,
    total_cost_per_hour: Plain,
    blended_hourly_rate: Plain,
    members: Vec<CrewLine>,
}

#[derive(Serialize)]
struct Breakdown {
    base_wage: Plain,
    currency: String,
    percentage_total: Plain,
    fixed_total: Plain,
    all_in_rate: Plain,
    lines: Vec<Line>,
    crew: Option<Crew>,
}

fn crew(members: Vec<Member>, currency: &str, places: u32) -> Result<Crew, Stop> {
    let (mut heads, mut total) = (0i64, Num::ZERO);
    let mut lines = Vec::with_capacity(members.len());
    for member in members {
        let rate = member.rate.round(places)?;
        let cost = rate.times(Num::new(member.count.unsigned_abs().into(), 0))?.round(places)?;
        total = total.plus(cost)?;
        heads += member.count;
        let (all_in_rate, line_cost) = (Plain(rate), Plain(cost));
        lines.push(CrewLine { trade: member.trade, count: member.count, all_in_rate, line_cost });
    }
    let total = total.round(places)?;
    // Without heads Python answers with two decimals in every currency.
    let blended = if heads == 0 {
        Num::new(0, 2)
    } else {
        total.over(Num::new(heads.unsigned_abs().into(), 0))?.round(places)?
    };
    Ok(Crew {
        currency: currency.to_owned(),
        headcount: heads,
        total_cost_per_hour: Plain(total),
        blended_hourly_rate: Plain(blended),
        members: lines,
    })
}

pub(crate) async fn compute(_: Ctx, _: Principal, sent: Sent, change: Change) -> Result<Written, Stop> {
    let places = places(&sent.currency);
    let base = sent.base_wage.round(places)?;
    let (mut lines, mut totals) = (Vec::with_capacity(sent.components.len()), [Num::ZERO, Num::ZERO]);
    // Percentages of the wage first, then the fixed amounts on top of the burdened wage.
    let mut burdened = base;
    for fixed in [false, true] {
        for component in sent.components.iter().filter(|component| component.fixed == fixed) {
            let amount = if fixed {
                component.value.round(places)?
            } else {
                base.times(component.value)?.over(Num::HUNDRED)?.round(places)?
            };
            let total = &mut totals[usize::from(fixed)];
            *total = total.plus(amount)?;
            let subtotal = if fixed { burdened.plus(*total)? } else { base.plus(*total)? };
            lines.push(Line {
                label: component.label.clone(),
                kind: if fixed { "fixed" } else { "percentage" },
                value: Plain(component.value),
                amount: Plain(amount),
                subtotal: Plain(subtotal.round(places)?),
            });
        }
        if !fixed {
            burdened = base.plus(totals[0])?;
        }
    }
    let [percentage, fixed] = totals;
    let all_in = base.plus(percentage)?.plus(fixed)?.round(places)?;
    // Python refuses its own answer from 10^14 on.
    if all_in.abs().compare(Num::new(100_000_000_000_000, 0))?.is_ge() {
        return Err(Stop::Forward("a rate too large for the answer"));
    }
    let crew = if sent.crew.is_empty() { None } else { Some(crew(sent.crew, &sent.currency, places)?) };
    let reply = Reply::json(&Breakdown {
        base_wage: Plain(base),
        currency: sent.currency,
        percentage_total: Plain(percentage.round(places)?),
        fixed_total: Plain(fixed.round(places)?),
        all_in_rate: Plain(all_in),
        lines,
        crew,
    })?;
    let history = History::Silent("a calculation keeps nothing");
    Ok(change.done(reply, history, Events::Silent("and publishes nothing")))
}
