//! Cut length, unit weight and weight of one schedule row, as `bbs.py` computes them. The shape codes
//! and their formulas are the data file of the Python module; a formula this evaluator cannot read,
//! and every shape Python refuses, leaves the request to Python.

use std::cmp::Ordering;
use std::sync::LazyLock;

use oe_core::{Stop, num::Num};
use serde_json::Value;

/// `PI / 4 * STEEL_KG_PER_MM2_M`, the factors of `unit_weight`.
const PI: Num = Num::new(314_159_265_358_979, 14);
const STEEL: Num = Num::new(785, 5);

static STANDARDS: LazyLock<Option<Value>> = LazyLock::new(|| {
    let file = include_str!("../../../../backend/app/modules/rebar_schedule/data/shape_codes.json");
    serde_json::from_str::<Value>(file).ok()?.get("standards").cloned()
});

const DATA: Stop = Stop::Forward("the shape code file has another shape");

pub(crate) fn unit_weight(diameter: Num) -> Result<Num, Stop> {
    PI.over(Num::new(4, 0))?.times(diameter.times(diameter)?)?.times(STEEL)?.round(4)
}

/// A number of the data file, with the digits it is written with there.
fn number(value: &Value) -> Result<Num, Stop> {
    Num::read(&value.to_string())?.ok_or(DATA)
}

/// The dimensions A to E.
pub(crate) type Dims = [Option<Num>; 5];

fn dimension(name: &str) -> Option<usize> {
    ["A", "B", "C", "D", "E"].iter().position(|known| *known == name)
}

/// The cut length of one bar, or `None` where Python raises `BbsError`.
pub(crate) fn cut_length(standard: &str, code: &str, diameter: Num, dims: &Dims) -> Result<Option<Num>, Stop> {
    let standards = STANDARDS.as_ref().ok_or(DATA)?;
    let Some(block) = standards.get(standard) else { return Ok(None) };
    let shapes = block.get("shapes").and_then(Value::as_array).ok_or(DATA)?;
    let Some(shape) = shapes.iter().find(|shape| shape.get("code").and_then(Value::as_str) == Some(code)) else {
        return Ok(None);
    };
    for needed in shape.get("dimensions").and_then(Value::as_array).ok_or(DATA)? {
        let at = needed.as_str().and_then(dimension).ok_or(DATA)?;
        if dims[at].is_none() {
            return Ok(None);
        }
    }
    let held = |at: usize| dims[at].unwrap_or(Num::ZERO);
    if let Some(limit) = shape.get("max_b_of_a").filter(|limit| !limit.is_null())
        && held(1).compare(held(0).times(number(limit)?)?)? == Ordering::Greater
    {
        return Ok(None);
    }
    let mut radius = Num::ZERO;
    for band in block.get("bend_radius").and_then(Value::as_array).into_iter().flatten() {
        if diameter.compare(number(&band["max_dia"])?)? != Ordering::Greater {
            radius = diameter.times(number(&band["factor"])?)?;
            break;
        }
    }
    let formula = shape.get("formula").and_then(Value::as_str).ok_or(DATA)?;
    let name = |word: &str| match word {
        "dia" => Some(diameter),
        "r" => Some(radius),
        _ => dimension(word).map(held),
    };
    let value = evaluate(formula, &name)?;
    if !value.is_positive() {
        return Ok(None);
    }
    if shape.get("entered").and_then(Value::as_bool) == Some(true) {
        return Ok(Some(value));
    }
    let step = number(block.get("round_up_mm").ok_or(DATA)?)?;
    // Rounded to the hundredth first, then up to the next whole step.
    let steps = value.round_even(2)?.over(step)?;
    let mut whole = steps.round_down(0)?;
    if steps.compare(whole)? == Ordering::Greater {
        whole = whole.plus(Num::ONE)?;
    }
    whole.times(step).map(Some)
}

/// `+ - *`, brackets, numbers and names, which is what the formulas of the data file use.
fn evaluate(formula: &str, name: &dyn Fn(&str) -> Option<Num>) -> Result<Num, Stop> {
    let mut rest = formula;
    let value = sum(&mut rest, name)?;
    if rest.trim_start().is_empty() { Ok(value) } else { Err(DATA) }
}

fn take(rest: &mut &str, sign: char) -> bool {
    let cut = rest.trim_start().strip_prefix(sign);
    cut.inspect(|cut| *rest = cut).is_some()
}

fn sum(rest: &mut &str, name: &dyn Fn(&str) -> Option<Num>) -> Result<Num, Stop> {
    let mut value = product(rest, name)?;
    loop {
        if take(rest, '+') {
            value = value.plus(product(rest, name)?)?;
        } else if take(rest, '-') {
            value = value.minus(product(rest, name)?)?;
        } else {
            return Ok(value);
        }
    }
}

fn product(rest: &mut &str, name: &dyn Fn(&str) -> Option<Num>) -> Result<Num, Stop> {
    let mut value = factor(rest, name)?;
    while take(rest, '*') {
        value = value.times(factor(rest, name)?)?;
    }
    Ok(value)
}

fn factor(rest: &mut &str, name: &dyn Fn(&str) -> Option<Num>) -> Result<Num, Stop> {
    if take(rest, '(') {
        let value = sum(rest, name)?;
        return if take(rest, ')') { Ok(value) } else { Err(DATA) };
    }
    let text = rest.trim_start();
    let end = text.find(|c: char| !c.is_ascii_alphanumeric() && c != '.').unwrap_or(text.len());
    let (word, after) = text.split_at(end);
    *rest = after;
    if word.starts_with(|c: char| c.is_ascii_digit()) {
        return Num::read(word)?.ok_or(DATA);
    }
    name(word).ok_or(DATA)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn cut(standard: &str, code: &str, diameter: &str, dims: [&str; 5]) -> Option<String> {
        let dims = dims.map(|text| Num::read(text).ok().flatten());
        let diameter = Num::read(diameter).unwrap().unwrap();
        cut_length(standard, code, diameter, &dims).unwrap().map(|length| length.to_string())
    }

    #[test]
    fn cut_lengths() {
        // 2500 kept, A + B - 0.5r - dia = 500 + 300 - 12 - 12 = 776, up to the next 1 mm.
        assert_eq!(cut("BS8666", "00", "12", ["2500", "", "", "", ""]).as_deref(), Some("2500"));
        assert_eq!(cut("BS8666", "11", "12", ["500", "300", "", "", ""]).as_deref(), Some("776"));
        // This standard rounds up to 25.
        assert_eq!(cut("IS2502", "V-A", "16", ["500", "900", "64", "", ""]).as_deref(), Some("1375"));
        assert_eq!(cut("BS8666", "99", "12", ["123.4", "", "", "", ""]).as_deref(), Some("123.4"));
        assert_eq!(cut("BS8666", "11", "12", ["500", "", "", "", ""]), None);
    }

    #[test]
    fn mass_per_metre() {
        assert_eq!(unit_weight(Num::new(12, 0)).unwrap().to_string(), "0.8878");
    }
}
