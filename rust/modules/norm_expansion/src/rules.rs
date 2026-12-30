//! The checks of the rule set `norm_expansion`, `validators.py` of the module. All of them only warn,
//! and their words are in the code of Python, in English.

use std::collections::HashSet;

use oe_core::{Fail, Found, RuleSet, num::Num, text::py_strip};

/// A norm as its rules see it.
pub struct Subject {
    pub work_key: String,
    pub labor_hours: Num,
    pub machine_hours: Num,
    pub materials: Vec<Line>,
}

pub struct Line {
    pub name: String,
    pub unit: String,
    pub quantity: Num,
}

pub static RULES: RuleSet<Subject> = RuleSet {
    name: "norm_expansion",
    checks: &[
        ("norm_expansion.norm_has_demand", norm_has_demand),
        ("norm_expansion.material_qty_positive", material_qty_positive),
        ("norm_expansion.no_duplicate_material", no_duplicate_material),
    ],
};

fn norm_has_demand(norm: &Subject) -> Found {
    let demand = norm.labor_hours.is_positive()
        || norm.machine_hours.is_positive()
        || norm.materials.iter().any(|line| line.quantity.is_positive());
    let key = &norm.work_key;
    let fail = || Fail::said(format!("Norm {key} expands into no labour, plant or material"), key);
    Ok(if demand { Vec::new() } else { vec![fail()] })
}

fn material_qty_positive(norm: &Subject) -> Found {
    let nothing = norm.materials.iter().filter(|line| !line.quantity.is_positive());
    let names: Vec<String> = nothing.map(|line| line.name.clone()).collect();
    if names.is_empty() {
        return Ok(Vec::new());
    }
    let message = format!("Norm {} has materials with no quantity: {}", norm.work_key, names.join(", "));
    Ok(vec![Fail::said(message, &norm.work_key).with_list("materials", &names)])
}

fn no_duplicate_material(norm: &Subject) -> Found {
    let same = |text: &str| py_strip(text).to_lowercase();
    let mut seen = HashSet::new();
    let again: Vec<&str> = norm
        .materials
        .iter()
        .filter(|line| {
            let name = same(&line.name);
            let named = !name.is_empty();
            !seen.insert((name, same(&line.unit))) && named
        })
        .map(|line| line.name.as_str())
        .collect();
    if again.is_empty() {
        return Ok(Vec::new());
    }
    let message = format!("Norm {} lists a material twice: {}", norm.work_key, again.join(", "));
    Ok(vec![Fail::said(message, &norm.work_key)])
}

#[cfg(test)]
mod tests {
    use super::*;

    fn norm(labour: &str, materials: &[(&str, &str, i128)]) -> Subject {
        let line = |(name, unit, quantity): &(&str, &str, i128)| Line {
            name: (*name).to_owned(),
            unit: (*unit).to_owned(),
            quantity: Num::read(&quantity.to_string()).unwrap().unwrap(),
        };
        Subject {
            work_key: "plaster".into(),
            labor_hours: Num::read(labour).unwrap().unwrap(),
            machine_hours: Num::read("0").unwrap().unwrap(),
            materials: materials.iter().map(line).collect(),
        }
    }

    #[test]
    fn an_empty_norm_warns_and_a_real_one_passes() {
        let words = "Norm plaster expands into no labour, plant or material";
        assert_eq!(norm_has_demand(&norm("0", &[])).unwrap(), [Fail::said(words.to_owned(), "plaster")]);
        assert_eq!(norm_has_demand(&norm("0.4", &[])).unwrap(), []);
    }

    #[test]
    fn a_material_without_a_quantity_warns() {
        let message = "Norm plaster has materials with no quantity: Gypsum".to_owned();
        let expected = Fail::said(message, "plaster").with_list("materials", &["Gypsum".to_owned()]);
        assert_eq!(material_qty_positive(&norm("0.4", &[("Gypsum", "kg", 0)])).unwrap(), [expected]);
        assert_eq!(material_qty_positive(&norm("0.4", &[("Gypsum", "kg", 1)])).unwrap(), []);
    }

    #[test]
    fn the_same_material_twice_warns_but_in_another_unit_does_not() {
        let twice = norm("0.4", &[("Sand", "t", 1), ("sand ", "t", 2)]);
        let expected = Fail::said("Norm plaster lists a material twice: sand ".to_owned(), "plaster");
        assert_eq!(no_duplicate_material(&twice).unwrap(), [expected]);
        assert_eq!(no_duplicate_material(&norm("0.4", &[("Sand", "t", 1), ("Sand", "m3", 2)])).unwrap(), []);
    }
}
