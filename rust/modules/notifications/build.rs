//! Takes the message texts and icons from the Python sources, so that there is no second copy.

use std::{env, fs, path::Path};

use serde_json::{Map, Value, json};

/// The entries of `_TYPE_TO_ICON`. Any line of another form stops the build.
fn icons(source: &str) -> Map<String, Value> {
    let (_, table) = source.split_once("_TYPE_TO_ICON: dict[str, str] = {\n").expect("the icon table is there");
    let (table, _) = table.split_once("\n}\n").expect("the icon table ends");
    let entries = table.lines().map(str::trim).filter(|line| !line.is_empty() && !line.starts_with('#'));
    entries
        .map(|line| {
            let entry: Map<String, Value> = serde_json::from_str(&format!("{{{}}}", line.trim_end_matches(',')))
                .unwrap_or_else(|_| panic!("templates.py: cannot read the icon line {line}"));
            assert!(entry.len() == 1 && entry.values().all(Value::is_string), "templates.py: {line}");
            entry.into_iter().next().expect("one entry")
        })
        .collect()
}

fn main() {
    let backend = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../backend");
    let templates = backend.join("app/modules/notifications/templates.py");
    let locales = backend.join("locales");
    println!("cargo:rerun-if-changed={}", templates.display());
    println!("cargo:rerun-if-changed={}", locales.display());

    let mut texts = Map::new();
    for file in fs::read_dir(&locales).expect("backend/locales is readable") {
        let path = file.expect("backend/locales is readable").path();
        if path.extension().is_none_or(|extension| extension != "json") {
            continue;
        }
        let text = fs::read_to_string(&path).expect("a locale file is readable");
        let locale: Value = serde_json::from_str(&text).expect("a locale file is JSON");
        if let Some(section) = locale.pointer("/document_catalogue/notification_templates") {
            let section = section.as_object().expect("notification_templates is an object");
            assert!(section.values().all(Value::is_string), "{}: a text is not a string", path.display());
            let name = path.file_stem().expect("a file name").to_string_lossy().into_owned();
            texts.insert(name, Value::Object(section.clone()));
        }
    }
    assert!(texts.contains_key("en"), "backend/locales/en.json has no notification texts");
    let icons = icons(&fs::read_to_string(&templates).expect("templates.py is readable").replace("\r\n", "\n"));
    let out = Path::new(&env::var("OUT_DIR").expect("cargo sets OUT_DIR")).join("catalogue.json");
    fs::write(out, json!({"texts": texts, "icons": icons}).to_string()).expect("the catalogue can be written");
}
