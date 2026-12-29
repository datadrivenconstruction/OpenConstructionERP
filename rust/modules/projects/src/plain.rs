//! `app.core.sanitize.sanitise_text`, for text that carries no markup.

use oe_core::text::py_strip;

/// The text as Python answers it, or `None` when it may hold a tag or an entity to remove.
pub fn plain_text(text: &str) -> Option<String> {
    if may_hold_a_tag(text) || may_hold_an_entity(text) {
        return None;
    }
    // Runs of blanks become one space, and blanks around a line break go.
    let mut lines = Vec::new();
    for line in text.split('\n') {
        let mut out = String::with_capacity(line.len());
        for c in line.chars() {
            if !matches!(c, ' ' | '\t') {
                out.push(c);
            } else if !out.ends_with(' ') {
                out.push(' ');
            }
        }
        lines.push(out);
    }
    let last = lines.len() - 1;
    let trimmed: Vec<&str> = lines
        .iter()
        .enumerate()
        .map(|(at, line)| {
            let line = if at > 0 { line.trim_start_matches(' ') } else { line };
            if at < last { line.trim_end_matches(' ') } else { line }
        })
        .collect();
    Some(py_strip(&trimmed.join("\n")).to_owned())
}

/// Python looks for `<` and a letter or a slash, for some tags with blanks between.
fn may_hold_a_tag(text: &str) -> bool {
    text.split('<').skip(1).any(|rest| py_strip(rest).starts_with(|c: char| c == '/' || c.is_alphabetic()))
}

/// `&name;`, `&#1;` or `&#x1;`.
fn may_hold_an_entity(text: &str) -> bool {
    text.split('&').skip(1).any(|rest| {
        let end = rest.find(|c: char| c != '#' && !c.is_alphanumeric()).unwrap_or(rest.len());
        end > 0 && rest[end..].starts_with(';')
    })
}

#[cfg(test)]
mod tests {
    use super::plain_text;

    #[test]
    fn plain_texts() {
        for (stored, answered) in [
            ("", ""),
            ("Büro am Main", "Büro am Main"),
            ("  a \t b  ", "a b"),
            ("a  \n\n  b\n", "a\n\nb"),
            (" \n x \n ", "x"),
            ("beam <200mm & R&D", "beam <200mm & R&D"),
            ("a < 5 > 3; 5 & 6; <", "a < 5 > 3; 5 & 6; <"),
            ("a\r\n b", "a\r\nb"),
            ("\u{a0}x\u{a0} y", "x\u{a0} y"),
        ] {
            assert_eq!(plain_text(stored).as_deref(), Some(answered), "{stored:?}");
        }
    }

    #[test]
    fn markup_is_left_to_python() {
        for text in ["<b>x</b>", "a < script", "</p>", "x <\n svg", "a &amp; b", "&#65;", "&#x41;", "&copy;", "<ſcript"]
        {
            assert!(plain_text(text).is_none(), "{text}");
        }
    }
}
