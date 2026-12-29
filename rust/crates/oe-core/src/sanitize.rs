//! `app.core.sanitize`: names and descriptions as Python answers them.

use std::borrow::Cow;

use crate::{Stop, text::py_strip};

/// The start of a tag whose content Python removes as well, and letters that Python may take for one.
fn destructive(after: &str) -> bool {
    const TAGS: [&str; 10] = ["script", "iframe", "object", "embed", "svg", "math", "style", "link", "meta", "base"];
    let after = after.trim_start_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c));
    let word = after.split(|c: char| !c.is_alphanumeric() && c != '_').next().unwrap_or_default();
    !word.is_ascii() || TAGS.contains(&word.to_ascii_lowercase().as_str())
}

/// `sanitise_text`: plain text without tags, the common entities decoded, blanks collapsed.
pub fn sanitised(text: &str) -> Result<String, Stop> {
    let mut plain = Cow::Borrowed(text);
    if text.contains('<') {
        if text.split('<').skip(1).any(destructive) {
            return Err(Stop::Forward("a text with a tag that Python removes with its content"));
        }
        let mut kept = String::with_capacity(text.len());
        let mut rest = text;
        while let Some(at) = rest.find('<') {
            let after = &rest[at + 1..];
            let opens = after.starts_with(|c: char| c.is_ascii_alphabetic() || c == '/');
            // The first character belongs to the tag even when it is not a letter.
            match after.get(1..).filter(|_| opens).and_then(|tail| tail.find('>')) {
                Some(end) => {
                    kept.push_str(&rest[..at]);
                    rest = &after[end + 2..];
                }
                None => {
                    kept.push_str(&rest[..=at]);
                    rest = after;
                }
            }
        }
        kept.push_str(rest);
        plain = kept.into();
    }
    if plain.contains("&#") {
        return Err(Stop::Forward("a text with a numeric entity"));
    }
    if plain.contains('&') {
        plain = entities(&plain).into();
    }
    let mut clean = String::with_capacity(plain.len());
    for c in plain.chars() {
        match c {
            ' ' | '\t' if clean.ends_with([' ', '\n']) => {}
            ' ' | '\t' => clean.push(' '),
            '\n' => {
                if clean.ends_with(' ') {
                    clean.pop();
                }
                clean.push('\n');
            }
            _ => clean.push(c),
        }
    }
    Ok(py_strip(&clean).to_owned())
}

fn entities(text: &str) -> String {
    let mut decoded = String::with_capacity(text.len());
    let mut rest = text;
    while let Some(at) = rest.find('&') {
        decoded.push_str(&rest[..at]);
        let after = &rest[at + 1..];
        let name = &after[..after.bytes().take_while(u8::is_ascii_alphabetic).count()];
        let sign = match name.to_ascii_lowercase().as_str() {
            "amp" => '&',
            "lt" => '<',
            "gt" => '>',
            "quot" => '"',
            "apos" => '\'',
            "nbsp" => '\u{a0}',
            _ => '\0',
        };
        if sign != '\0' && after[name.len()..].starts_with(';') {
            decoded.push(sign);
            rest = &after[name.len() + 1..];
        } else {
            decoded.push('&');
            rest = after;
        }
    }
    decoded.push_str(rest);
    decoded
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sanitises_like_python() {
        for (text, clean) in [
            ("", ""),
            ("Beton  C25/30\t XC1 ", "Beton C25/30 XC1"),
            ("a \n  b\n\n c", "a\nb\n\nc"),
            ("beam <200mm", "beam <200mm"),
            ("a < b > c", "a < b > c"),
            ("<b>Bold</b> text", "Bold text"),
            ("<div><span>hi</span></div>", "hi"),
            ("a <b", "a <b"),
            ("</>x", "x"),
            ("<a>>", ">"),
            ("Müller & Sohn, R&D; A&amp;B &LT;b&gt;", "Müller & Sohn, R&D; A&B <b>"),
            ("&amp;lt;", "&lt;"),
            ("\u{a0}x\u{a0} y", "x\u{a0} y"),
            ("  a \t b  ", "a b"),
            (" \n x \n ", "x"),
            ("a\r\n b", "a\r\nb"),
            ("a < 5 > 3; 5 & 6; <", "a < 5 > 3; 5 & 6; <"),
        ] {
            assert_eq!(sanitised(text).unwrap(), clean, "{text}");
        }
        for text in ["<script>x</script>", "a < style", "<\u{17f}vg>", "&#65;", "&#x41;", "x <SVG/>", "x <\n svg"] {
            assert!(sanitised(text).is_err(), "{text}");
        }
    }
}
