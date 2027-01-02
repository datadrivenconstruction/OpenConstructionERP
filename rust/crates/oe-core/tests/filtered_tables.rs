//! Python adds a condition of its own to every query on some tables, so a statement here has to
//! carry it as well. Reads the sources of the modules; a statement that leaves the condition to
//! another place is counted below with the reason.

use std::{collections::BTreeMap, fs, path::Path};

struct Filtered {
    tables: &'static [&'static str],
    /// Any of these words in the statement counts as the condition.
    marks: &'static [&'static str],
    /// File below `rust/modules`, statements without the condition, and why they may be.
    without: &'static [(&'static str, usize, &'static str)],
}

const RULES: [Filtered; 2] = [
    Filtered {
        tables: &["oe_costs_item"],
        marks: &["visible_costs!", "catalog_id"],
        without: &[
            ("costs/src/browse.rs", 1, "`read!` takes the condition as an argument"),
            ("costs/src/lib.rs", 1, "`counts!` takes the condition as an argument"),
            ("costs/src/rates.rs", 1, "`USE` and `USES` add the condition to `uses!`"),
            ("costs/src/saved.rs", 1, "a code is taken whoever may read the item that holds it"),
            ("match_elements/src/groups.rs", 2, "writes an item without a catalogue, or the one just read without one"),
            ("labor_rates/src/write_more.rs", 1, "an item found only hands the request to Python"),
        ],
    },
    Filtered {
        tables: &[
            "oe_bid_management_package",
            "oe_bid_management_line_item",
            "oe_bid_management_invitation",
            "oe_bid_management_bidder",
            "oe_bid_management_qa",
            "oe_bid_management_comparison",
            "oe_bid_management_award",
            "oe_bid_management_rejection",
            "oe_bid_management_submission",
        ],
        marks: &["legacy_source"],
        without: &[
            ("bid_management/src/decide.rs", 18, "`held` locks the package with the condition first"),
            (
                "bid_management/src/leveling.rs",
                2,
                "the comparison or its package is looked up with the condition first",
            ),
            ("bid_management/src/packages.rs", 1, "the package is looked up with the condition first"),
            ("bid_management/src/parity.rs", 1, "the package is looked up with the condition first"),
            ("bid_management/src/reconcile.rs", 2, "compares the copies themselves"),
            ("bid_management/src/records.rs", 6, "the package is looked up with the condition first"),
            ("bid_management/src/tenders.rs", 5, "the tenders show the copies, chosen by their source"),
            ("bid_management/src/write.rs", 28, "`held` locks the package with the condition first"),
            (
                "bid_management/src/write_more.rs",
                18,
                "`held` locks the package with the condition first; a line named in a body only has to be on file",
            ),
            ("tendering/src/mirror.rs", 22, "writes the copies themselves, found by the tender they belong to"),
        ],
    },
];

/// Whether the text names the table and not one whose name only starts the same.
fn names(text: &str, table: &str) -> bool {
    text.match_indices(table).any(|(at, _)| {
        let next = text[at + table.len()..].bytes().next();
        !next.is_some_and(|byte| byte.is_ascii_alphanumeric() || byte == b'_')
    })
}

/// The statements that name one of the tables and carry none of the marks.
fn unmarked(source: &str, rule: &Filtered) -> usize {
    let code: Vec<&str> = source.lines().filter(|line| !line.trim_start().starts_with("//")).collect();
    code.join("\n")
        .split(";\n")
        .filter(|text| rule.tables.iter().any(|table| names(text, table)))
        .filter(|text| !rule.marks.iter().any(|mark| text.contains(mark)))
        .count()
}

fn sources(folder: &Path, found: &mut BTreeMap<String, String>, root: &Path) {
    for entry in fs::read_dir(folder).unwrap() {
        let path = entry.unwrap().path();
        if path.is_dir() {
            sources(&path, found, root);
        } else if path.extension().is_some_and(|kind| kind == "rs") {
            let name = path.strip_prefix(root).unwrap().to_string_lossy().replace('\\', "/");
            found.insert(name, fs::read_to_string(&path).unwrap().replace("\r\n", "\n"));
        }
    }
}

#[test]
fn every_statement_carries_the_condition_of_its_table() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../modules");
    let mut files = BTreeMap::new();
    sources(&root, &mut files, &root);
    assert!(files.len() > 100, "the modules were not found");
    let mut wrong = Vec::new();
    for rule in &RULES {
        for (name, source) in &files {
            let excused = rule.without.iter().find(|(file, ..)| file == name).map_or(0, |(_, count, _)| *count);
            let count = unmarked(source, rule);
            if count != excused {
                wrong.push(format!(
                    "{name}: {count} statements on {} without {}, {excused} are explained",
                    rule.tables[0],
                    rule.marks.join(" or ")
                ));
            }
        }
        for (file, ..) in rule.without {
            assert!(files.contains_key(*file), "{file} is explained and does not exist");
        }
    }
    assert!(wrong.is_empty(), "{}", wrong.join("\n"));
}

#[test]
fn notices_a_missing_condition() {
    let rule = &RULES[1];
    let open = "const A: &str = \"SELECT id FROM oe_bid_management_package t\";\n";
    assert_eq!(unmarked(open, rule), 1);
    assert_eq!(unmarked(&open.replace(" t\"", " t WHERE t.legacy_source IS NULL\""), rule), 0);
    assert_eq!(unmarked(&open.replace("package", "package_note"), rule), 0);
    assert_eq!(unmarked(&format!("// {open}"), rule), 0);
}
