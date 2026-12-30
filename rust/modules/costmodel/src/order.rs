//! The order of codes: segment by segment, digits before letters, numbers by their value.

use oe_core::{Stop, text::py_strip};

#[derive(Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Token {
    /// How many digits without the zeros in front, those digits, and how many with them.
    Number(usize, String, usize),
    Word(String),
}

pub type Key = Vec<Vec<Token>>;

/// `code_sort_key`. Letters outside ASCII are left to Python.
pub fn key(code: &str) -> Result<Key, Stop> {
    if !code.is_ascii() {
        return Err(Stop::Forward("a code whose order Python knows"));
    }
    let separates = |c: char| c.is_ascii_whitespace() || matches!(c, '\x0b' | '\x1c'..='\x1f' | '.' | '-' | '_' | '/');
    Ok(py_strip(code).split(separates).filter(|segment| !segment.is_empty()).map(tokens).collect())
}

fn tokens(segment: &str) -> Vec<Token> {
    let mut found = Vec::new();
    let mut rest = segment;
    while let Some(first) = rest.chars().next() {
        let alike = |c: char| c.is_ascii_digit() == first.is_ascii_digit() && c.is_ascii_alphanumeric();
        let end = rest.find(|c| !alike(c)).unwrap_or(rest.len()).max(1);
        let (token, after) = rest.split_at(end);
        if first.is_ascii_digit() {
            let digits = token.trim_start_matches('0');
            found.push(Token::Number(digits.len(), digits.to_owned(), token.len()));
        } else if first.is_ascii_alphabetic() {
            found.push(Token::Word(token.to_ascii_lowercase()));
        }
        rest = after;
    }
    found
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn numbers_by_value() {
        let sorted = ["", "1", "01", "2.9", "2.10", "03 10 00", "03 20 00", "300", "300.1", "1000", "A2", "a10", "b"];
        for pair in sorted.windows(2) {
            assert!(key(pair[0]).unwrap() < key(pair[1]).unwrap(), "{pair:?}");
        }
        assert_eq!(key("A-1").unwrap(), key("a 1").unwrap());
        assert_eq!(key("(1)").unwrap(), key("1").unwrap());
        assert!(key("Ä1").is_err());
    }
}
