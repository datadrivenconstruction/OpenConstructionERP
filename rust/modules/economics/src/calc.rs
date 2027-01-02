//! The arithmetic of the business case, `economics/calc.py`. Nothing is rounded but what Python rounds,
//! and each step keeps as many digits as it does there.

use std::cmp::Ordering;

use oe_core::Stop;

use crate::wide::{LONG, USUAL, Wide};

const OUT: [&str; 2] = ["investment", "operating_cost"];
/// More years than a line or a plan can have.
const YEARS: i32 = 1000;

/// A line with its amount resolved, which the cost frame may give.
#[derive(Debug)]
pub struct Flow {
    pub kind: String,
    pub mode: String,
    pub amount: Wide,
    pub year_from: i32,
    pub year_to: i32,
    pub escalation: Wide,
}

fn hundred() -> Wide {
    Wide::whole(100)
}

/// `sum(values, Decimal(0))`
pub fn total<'a>(values: impl IntoIterator<Item = &'a Wide>, precision: usize) -> Wide {
    values.into_iter().fold(Wide::default(), |sum, value| sum.plus(value, precision))
}

impl Flow {
    fn is_out(&self) -> bool {
        OUT.contains(&self.kind.as_str())
    }

    /// The positive amount of each year.
    pub fn yearly(&self) -> Result<Vec<(i32, Wide)>, Stop> {
        if self.year_to < self.year_from {
            return Ok(Vec::new());
        }
        let count = self.year_to.checked_sub(self.year_from).filter(|count| *count < YEARS);
        let last = count.ok_or(Stop::Forward("a line over more years than a plan has"))? as u32;
        let years = self.year_from..=self.year_to;
        if self.mode == "total" {
            let share = self.amount.over(&Wide::whole(last + 1), USUAL)?.round(4, true)?;
            let rest = self.amount.minus(&share.times(&Wide::whole(last), USUAL), USUAL);
            return Ok(years
                .map(|year| (year, if year == self.year_to { rest.clone() } else { share.clone() }))
                .collect());
        }
        let factor = Wide::whole(1).plus(&self.escalation.over(&hundred(), USUAL)?, USUAL);
        let grown = |index: u32| match index {
            0 => self.amount.clone(),
            _ => self.amount.times(&factor.power(index, LONG), LONG),
        };
        Ok(years.zip(0..).map(|(year, index)| (year, grown(index))).collect())
    }
}

/// What a year's amount at a rate is divided by.
fn discount(rate: &Wide, year: usize) -> Wide {
    Wide::whole(1).plus(rate, LONG).power(year as u32, LONG)
}

/// The net present value at a rate in percent.
fn npv(flows: &[Wide], rate_pct: &Wide) -> Result<Wide, Stop> {
    let rate = rate_pct.over(&hundred(), USUAL)?;
    let mut sum = Wide::default();
    for (year, flow) in flows.iter().enumerate() {
        sum = sum.plus(&flow.over(&discount(&rate, year), LONG)?, LONG);
    }
    Ok(sum)
}

fn sign(value: &Wide) -> i32 {
    i32::from(value.is_positive()) - i32::from(value.is_negative())
}

/// The internal rate of return in percent, by halving between -99 and 1000 percent.
fn irr(flows: &[Wide]) -> Result<Option<Wide>, Stop> {
    if !flows.iter().any(Wide::is_positive) || !flows.iter().any(Wide::is_negative) {
        return Ok(None);
    }
    let fixed = |text: &str| Wide::read(text).ok_or(Stop::Forward("no number"));
    let (two, least) = (Wide::whole(2), fixed("0.0000001")?);
    let (mut low, mut high) = (fixed("-0.99")?, Wide::whole(10));
    let mut at_low = sign(&npv(flows, &low.times(&hundred(), USUAL))?);
    let at_high = sign(&npv(flows, &high.times(&hundred(), USUAL))?);
    if at_low == 0 {
        return low.times(&hundred(), USUAL).round(2, false).map(Some);
    }
    if at_low * at_high > 0 {
        return Ok(None);
    }
    for _ in 0..200 {
        let middle = low.plus(&high, USUAL).over(&two, USUAL)?;
        let at_middle = sign(&npv(flows, &middle.times(&hundred(), USUAL))?);
        if at_middle == 0 || high.minus(&low, USUAL).compare(&least) == Ordering::Less {
            low = middle.clone();
            high = middle;
            break;
        }
        if at_low * at_middle < 0 {
            high = middle;
        } else {
            low = middle;
            at_low = at_middle;
        }
    }
    low.plus(&high, USUAL).over(&two, USUAL)?.times(&hundred(), USUAL).round(2, true).map(Some)
}

/// The first year after an investment in which the sum of the flows is not negative.
fn payback_year(flows: &[Wide]) -> Option<usize> {
    let mut sum = Wide::default();
    let mut spent = false;
    flows.iter().position(|flow| {
        sum = sum.plus(flow, USUAL);
        spent |= flow.is_negative();
        spent && !sum.is_negative()
    })
}

/// The figures of a business case. Nothing stands for one that cannot be computed.
#[derive(Debug)]
pub struct Figures {
    pub flows: Vec<Wide>,
    pub investment: Wide,
    pub revenue: Wide,
    pub operating_cost: Wide,
    pub residual: Wide,
    pub npv: Option<Wide>,
    pub irr_pct: Option<Wide>,
    pub payback_year: Option<usize>,
    pub benefit_cost_ratio: Option<Wide>,
    pub yield_on_cost_pct: Option<Wide>,
}

impl Figures {
    pub fn of(lines: &[Flow], horizon: i32, rate_pct: Option<&Wide>) -> Result<Self, Stop> {
        if !(0..=YEARS).contains(&horizon) {
            return Err(Stop::Forward("a horizon that no plan has"));
        }
        let mut years = Vec::with_capacity(lines.len());
        for line in lines {
            years.push((line, line.yearly()?));
        }
        let inside = |year: i32| usize::try_from(year).ok().filter(|_| year <= horizon);

        let mut flows = vec![Wide::default(); horizon as usize + 1];
        for (line, amounts) in &years {
            for (year, amount) in amounts {
                if let Some(at) = inside(*year) {
                    let signed = if line.is_out() { amount.minus_sign() } else { amount.clone() };
                    // Python multiplies by the sign first, which rounds.
                    flows[at] = flows[at].plus(&signed.times(&Wide::whole(1), USUAL), USUAL);
                }
            }
        }

        let of_kind = |kind: &str| {
            let sums: Vec<Wide> = years
                .iter()
                .filter(|(line, _)| line.kind == kind)
                .map(|(_, amounts)| total(amounts.iter().map(|(_, amount)| amount), USUAL))
                .collect();
            total(&sums, USUAL)
        };
        let investment = of_kind("investment");

        // At -100 % and below there is no discount factor.
        let floor = hundred().minus_sign();
        let rate_pct = rate_pct.filter(|rate| rate.compare(&floor) == Ordering::Greater);
        let (mut inflow, mut outflow) = (Wide::default(), Wide::default());
        if let Some(rate_pct) = rate_pct {
            let rate = rate_pct.over(&hundred(), USUAL)?;
            for (line, amounts) in &years {
                for (year, amount) in amounts {
                    let Some(at) = inside(*year) else { continue };
                    let value = amount.over(&discount(&rate, at), USUAL)?;
                    let side = if line.is_out() { &mut outflow } else { &mut inflow };
                    *side = side.plus(&value, USUAL);
                }
            }
        }

        let mut net = Wide::default();
        for (line, amounts) in &years {
            for (_, amount) in amounts.iter().filter(|(year, _)| *year == horizon) {
                match line.kind.as_str() {
                    "revenue" => net = net.plus(amount, USUAL),
                    "operating_cost" => {
                        net = net.plus(&amount.minus_sign().times(&Wide::whole(1), USUAL), USUAL);
                    }
                    _ => {}
                }
            }
        }

        Ok(Self {
            revenue: of_kind("revenue"),
            operating_cost: of_kind("operating_cost"),
            residual: of_kind("residual"),
            npv: rate_pct.map(|rate| npv(&flows, rate)).transpose()?,
            irr_pct: irr(&flows)?,
            payback_year: payback_year(&flows),
            benefit_cost_ratio: match rate_pct {
                Some(_) if outflow.is_positive() => Some(inflow.over(&outflow, USUAL)?),
                _ => None,
            },
            yield_on_cost_pct: match investment.is_positive() {
                true => Some(net.over(&investment, USUAL)?.times(&hundred(), USUAL)),
                false => None,
            },
            investment,
            flows,
        })
    }
}

/// `part` in percent of `whole`, if that is not zero.
pub fn pct_of(part: &Wide, whole: &Wide) -> Result<Option<Wide>, Stop> {
    if whole.is_zero() {
        return Ok(None);
    }
    Ok(Some(part.over(whole, USUAL)?.times(&hundred(), USUAL)))
}

/// Two places where those are exact, otherwise every place there is.
pub fn money(value: &Wide) -> Result<String, Stop> {
    let cents = value.round(2, false)?;
    Ok(if value.compare(&cents) == Ordering::Equal { cents.text() } else { value.shortest() })
}

/// A ratio or a rate with so many places, half up.
pub fn ratio(value: Option<&Wide>, places: u32) -> Result<Option<String>, Stop> {
    value.map(|value| value.round(places, true).map(|value| value.text())).transpose()
}
