//! Text rules that differ between Python and Rust.

fn is_python_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `str.strip()`: Python also strips the four ASCII separators that Rust keeps.
#[must_use]
pub fn py_strip(value: &str) -> &str {
    value.trim_matches(is_python_space)
}

#[cfg(test)]
mod tests {
    use super::py_strip;

    #[test]
    fn strips_what_python_strips() {
        assert_eq!(py_strip(" \u{1c}\u{a0}a b\u{1f}\n"), "a b");
    }
}
