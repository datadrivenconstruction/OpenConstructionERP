//! Takes the decimals of each currency from the Python registry, so that there is no second copy.

use std::{env, fmt::Write, fs, path::Path};

fn main() {
    let registry = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../backend/app/core/currency_registry.py");
    println!("cargo:rerun-if-changed={}", registry.display());
    let source = fs::read_to_string(&registry).expect("currency_registry.py is readable").replace("\r\n", "\n");
    assert!(source.contains("\n_DEFAULT_MINOR_UNITS = 2\n"), "the default is no longer two decimals");
    let (_, table) = source.split_once("\nCURRENCIES: dict[str, dict[str, Any]] = {\n").expect("the table is there");
    let (table, _) = table.split_once("\n}\n").expect("the table ends");

    let mut arms = String::new();
    for line in table.lines().map(str::trim).filter(|line| !line.is_empty() && !line.starts_with('#')) {
        let read = || {
            let (code, rest) = line.strip_prefix('"')?.split_once("\": {")?;
            let (_, decimals) = rest.split_once("\"decimals\": ")?;
            let decimals: u32 = decimals.split_once('}')?.0.trim().parse().ok()?;
            (code.len() == 3 && code.bytes().all(|b| b.is_ascii_uppercase())).then_some((code, decimals))
        };
        let (code, decimals) = read().unwrap_or_else(|| panic!("currency_registry.py: cannot read the line {line}"));
        if decimals != 2 {
            writeln!(arms, "        \"{code}\" => {decimals},").expect("a string can be written");
        }
    }
    let out = Path::new(&env::var("OUT_DIR").expect("cargo sets OUT_DIR")).join("minor_units.rs");
    let text = format!("fn listed(code: &str) -> u32 {{\n    match code {{\n{arms}        _ => 2,\n    }}\n}}\n");
    fs::write(out, text).expect("the table can be written");
}
