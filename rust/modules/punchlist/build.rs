//! Takes the texts of the photo rules from the catalogue of the Python server, so that there is no
//! second copy.

use std::{env, fs, path::Path};

use serde_json::{Map, Value};

fn main() {
    let locales = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../backend/locales");
    println!("cargo:rerun-if-changed={}", locales.display());
    let mut texts = Map::new();
    for file in fs::read_dir(&locales).expect("the catalogue is readable") {
        let path = file.expect("the catalogue is readable").path();
        if path.extension().is_none_or(|extension| extension != "json") {
            continue;
        }
        let text = fs::read_to_string(&path).expect("a catalogue file is readable");
        let bundle: Value = serde_json::from_str(&text).expect("a catalogue file is JSON");
        if let Some(own) = bundle.get("field_evidence") {
            let language = path.file_stem().expect("a file name").to_string_lossy().into_owned();
            texts.insert(language, own.clone());
        }
    }
    assert!(texts.contains_key("en"), "there are no English texts");
    let out = Path::new(&env::var("OUT_DIR").expect("cargo sets OUT_DIR")).join("field_evidence.json");
    fs::write(out, Value::Object(texts).to_string()).expect("the texts can be written");
}
