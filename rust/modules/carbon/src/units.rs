//! The conversion of a quantity into the unit of a factor, as `service.py` does it.

use oe_core::{Stop, num::Num};

const THOUSAND: Num = Num::new(1000, 0);

/// A unit in the spelling the conversions compare.
fn canonical(unit: &str) -> String {
    let unit = unit.trim().to_lowercase();
    let known = match unit.as_str() {
        "metre" | "meter" => "m",
        "m^2" | "sqm" | "m\u{b2}" => "m2",
        "m^3" | "cbm" | "m\u{b3}" => "m3",
        "kilogram" => "kg",
        "tonne" | "ton" | "tn" => "t",
        "pc" | "piece" | "stk" => "pcs",
        _ => return unit,
    };
    known.to_owned()
}

/// The quantity in the unit of the factor, or nothing where the units do not fit.
pub fn converted(quantity: Num, from: &str, to: &str, density: Option<Num>) -> Result<Option<Num>, Stop> {
    let (from, to) = (canonical(from), canonical(to));
    if from == to {
        return Ok(Some(quantity));
    }
    let solid = density.filter(|density| !density.is_zero());
    let value = match (from.as_str(), to.as_str()) {
        ("t", "kg") => Some(quantity.times(THOUSAND)?),
        ("kg", "t") => Some(quantity.over(THOUSAND)?),
        ("m3", "kg") => density.map(|density| quantity.times(density)).transpose()?,
        ("kg", "m3") => solid.map(|density| quantity.over(density)).transpose()?,
        ("m3", "t") => density.map(|density| quantity.times(density)?.over(THOUSAND)).transpose()?,
        ("t", "m3") => solid.map(|density| quantity.times(THOUSAND)?.over(density)).transpose()?,
        _ => None,
    };
    Ok(value)
}
