//! Takes the error texts from the Python module, so that there is no second copy.

use std::{env, fs, path::Path};

use serde_json::{Map, Value};

fn main() {
    let messages = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../backend/app/modules/site_logistics/messages");
    println!("cargo:rerun-if-changed={}", messages.display());
    let mut texts = Map::new();
    for file in fs::read_dir(&messages).expect("the messages are readable") {
        let path = file.expect("the messages are readable").path();
        if path.extension().is_none_or(|extension| extension != "json") {
            continue;
        }
        let text = fs::read_to_string(&path).expect("a message file is readable");
        let bundle: Value = serde_json::from_str(&text).expect("a message file is JSON");
        if let Some(errors) = bundle.pointer("/site_logistics/errors") {
            let language = path.file_stem().expect("a file name").to_string_lossy().into_owned();
            texts.insert(language, errors.clone());
        }
    }
    assert!(texts.contains_key("en"), "there are no English error texts");
    let out = Path::new(&env::var("OUT_DIR").expect("cargo sets OUT_DIR")).join("errors.json");
    fs::write(out, Value::Object(texts).to_string()).expect("the texts can be written");
}
