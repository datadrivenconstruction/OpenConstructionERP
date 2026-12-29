//! Which language a request asks for. Same order as the Python middleware: `?locale=`, then
//! `Accept-Language`, then English.

/// The interface languages. A test holds this list equal to `SUPPORTED_LOCALES` in Python.
pub const SUPPORTED: &[&str] = &[
    "en", "de", "ru", "fr", "es", "pt", "it", "nl", "pl", "cs", "hu", "tr", "ar", "zh", "ja", "ko", "hi", "sv", "no",
    "da", "fi", "bg", "hr", "id", "ro", "th", "vi", "uk", "uz", "et", "ky", "bn", "kk", "fil", "ur", "fa", "he", "el",
];

fn supported(code: &str) -> Option<&'static str> {
    SUPPORTED.iter().copied().find(|known| *known == code)
}

fn is_traditional_chinese(locale: &str) -> bool {
    let normal = locale.trim().to_lowercase().replace('_', "-");
    let mut parts = normal.split('-');
    if parts.next() != Some("zh") {
        return false;
    }
    let rest: Vec<&str> = parts.collect();
    if rest.contains(&"hant") {
        return true;
    }
    !rest.contains(&"hans") && rest.iter().any(|part| matches!(*part, "hk" | "mo" | "tw"))
}

fn is_tag(tag: &str) -> bool {
    if tag == "*" {
        return true;
    }
    tag.split('-').enumerate().all(|(index, part)| {
        (1..=8).contains(&part.len())
            && part.bytes().all(|b| if index == 0 { b.is_ascii_alphabetic() } else { b.is_ascii_alphanumeric() })
    })
}

fn quality(text: &str) -> Option<f64> {
    let number = text.trim_start().strip_prefix("q=")?.trim_end();
    let (whole, fraction) = number.split_once('.').unwrap_or((number, ""));
    let ok = matches!(whole, "0" | "1") && fraction.len() <= 3 && fraction.bytes().all(|b| b.is_ascii_digit());
    ok.then(|| format!("{whole}.{fraction}0").parse::<f64>().unwrap_or(1.0).min(1.0))
}

fn from_header(header: &str) -> &'static str {
    let mut tags: Vec<(String, f64)> = header
        .split(',')
        .filter_map(|part| {
            let (tag, quality) = match part.split_once(';') {
                Some((tag, rest)) => (tag, quality(rest)?),
                None => (part, 1.0),
            };
            let tag = tag.trim();
            is_tag(tag).then(|| (tag.to_lowercase(), quality))
        })
        .collect();
    tags.sort_by(|a, b| b.1.total_cmp(&a.1));
    for (tag, _) in &tags {
        if let Some(found) = supported(tag) {
            return found;
        }
        if is_traditional_chinese(tag) {
            // A Traditional Chinese reader is never served Simplified.
            if let Some(found) = supported("zh-hk") {
                return found;
            }
            continue;
        }
        if let Some(found) = tag.split('-').next().and_then(supported) {
            return found;
        }
    }
    "en"
}

/// The language for a request with this `?locale=` value and `Accept-Language` header.
#[must_use]
pub fn resolve(query: Option<&str>, header: Option<&str>) -> &'static str {
    if let Some(query) = query.filter(|value| !value.is_empty()) {
        let wanted = crate::text::py_strip(query).to_lowercase();
        if let Some(found) = supported(&wanted) {
            return found;
        }
        let found = if is_traditional_chinese(&wanted) {
            supported("zh-hk")
        } else {
            wanted.split('-').next().and_then(supported)
        };
        if let Some(found) = found {
            return found;
        }
    }
    header.map_or("en", from_header)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn follows_the_python_order() {
        assert_eq!(resolve(None, None), "en");
        assert_eq!(resolve(None, Some("de-DE,de;q=0.9,en;q=0.7")), "de");
        assert_eq!(resolve(None, Some("en;q=0.1, fr;q=0.8")), "fr");
        assert_eq!(resolve(Some("pt-BR"), Some("de")), "pt");
        assert_eq!(resolve(Some("xx"), Some("de")), "de");
        assert_eq!(resolve(None, Some("zh-TW, ja;q=0.5")), "ja");
        assert_eq!(resolve(Some("zh-HK"), Some("ja")), "ja");
        assert_eq!(resolve(None, Some("zh-CN")), "zh");
        assert_eq!(resolve(None, Some("*, de;q=2, fr;q=0.5;x, ;;,")), "en");
    }

    #[test]
    fn list_matches_python() {
        let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../backend/app/core/i18n.py");
        let source = std::fs::read_to_string(path).unwrap().replace('\r', "");
        let list = source.split_once("SUPPORTED_LOCALES").unwrap().1;
        let list = list.split_once("[\n").unwrap().1.split_once("\n]").unwrap().0;
        let python: Vec<&str> = list
            .lines()
            .filter_map(|line| line.trim().strip_prefix('"')?.split_once('"'))
            .map(|(code, _)| code)
            .collect();
        assert_eq!(python, SUPPORTED);
    }
}
