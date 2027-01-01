//! A reader of plain XML, as far as survey files use it.
//!
//! It reads what Python's parser certainly reads the same way. Whatever is broken or unusual, such
//! as a document type, a section of raw text or a prefixed element, is left to Python.

use oe_core::Stop;

const OTHER: Stop = Stop::Forward("a file for the XML parser of Python");
const DEEPEST: usize = 200;

#[derive(Debug, Default)]
pub struct Node {
    /// The name without its namespace.
    pub tag: String,
    /// The attributes without a prefix.
    attributes: Vec<(String, String)>,
    /// The text before the first child.
    pub text: String,
    pub children: Vec<Node>,
}

impl Node {
    #[must_use]
    pub fn get(&self, name: &str) -> Option<&str> {
        self.attributes.iter().find(|(known, _)| known == name).map(|(_, value)| value.as_str())
    }

    pub fn of<'a>(&'a self, tag: &'a str) -> impl Iterator<Item = &'a Node> {
        self.children.iter().filter(move |child| child.tag == tag)
    }
}

/// The root of a file.
pub fn read(text: &str) -> Result<Node, Stop> {
    let allowed = |c: char| (c >= ' ' || matches!(c, '\t' | '\n' | '\r')) && !matches!(c, '\u{fffe}' | '\u{ffff}');
    if !text.chars().all(allowed) {
        return Err(OTHER);
    }
    let mut reader = Reader { rest: declaration(text)?, prefixes: Vec::new() };
    reader.between()?;
    let root = reader.element()?;
    reader.between()?;
    if reader.rest.is_empty() { Ok(root) } else { Err(OTHER) }
}

/// What follows `<?xml … ?>`. Python is given text, so the encoding named there has no meaning.
fn declaration(text: &str) -> Result<&str, Stop> {
    let Some(rest) = text.strip_prefix("<?xml") else { return Ok(text) };
    let (inside, rest) = rest.split_once("?>").ok_or(OTHER)?;
    let mut words = inside.split_ascii_whitespace().peekable();
    let is = |word: &str, name: &str, values: &[&str]| {
        let value = word.strip_prefix(name).and_then(|rest| rest.strip_prefix('='));
        let bare = |quote: char| value.and_then(|value| value.strip_prefix(quote)?.strip_suffix(quote));
        bare('"').or_else(|| bare('\'')).is_some_and(|value| values.contains(&value))
    };
    let version = words.next().is_some_and(|word| is(word, "version", &["1.0"]));
    words.next_if(|word| is(word, "encoding", &["UTF-8", "utf-8"]));
    words.next_if(|word| is(word, "standalone", &["yes", "no"]));
    if version && words.next().is_none() && inside.starts_with(SPACES) { Ok(rest) } else { Err(OTHER) }
}

struct Reader<'a> {
    rest: &'a str,
    /// The prefixes declared on the open elements.
    prefixes: Vec<&'a str>,
}

struct Open<'a> {
    name: &'a str,
    node: Node,
    /// How many prefixes were known outside of it.
    outside: usize,
}

const SPACES: [char; 4] = [' ', '\t', '\n', '\r'];

impl<'a> Reader<'a> {
    fn eat(&mut self, token: &str) -> bool {
        match self.rest.strip_prefix(token) {
            Some(rest) => {
                self.rest = rest;
                true
            }
            None => false,
        }
    }

    fn spaces(&mut self) -> bool {
        let rest = self.rest.trim_start_matches(SPACES);
        let some = rest.len() < self.rest.len();
        self.rest = rest;
        some
    }

    fn until(&mut self, token: &str) -> Result<&'a str, Stop> {
        let (before, after) = self.rest.split_once(token).ok_or(OTHER)?;
        self.rest = after;
        Ok(before)
    }

    /// The comment whose start has been read.
    fn comment(&mut self) -> Result<(), Stop> {
        self.until("--")?;
        if self.eat(">") { Ok(()) } else { Err(OTHER) }
    }

    /// Spaces and comments around the root.
    fn between(&mut self) -> Result<(), Stop> {
        loop {
            self.spaces();
            if !self.eat("<!--") {
                return Ok(());
            }
            self.comment()?;
        }
    }

    fn name(&mut self) -> Result<&'a str, Stop> {
        let inner = |c: char| c.is_ascii_alphanumeric() || matches!(c, '_' | '-' | '.');
        let end = self.rest.find(|c: char| !inner(c)).ok_or(OTHER)?;
        let (name, rest) = self.rest.split_at(end);
        if !name.starts_with(|c: char| c.is_ascii_alphabetic() || c == '_') {
            return Err(OTHER);
        }
        self.rest = rest;
        Ok(name)
    }

    /// An element and all in it, without a call for each level.
    fn element(&mut self) -> Result<Node, Stop> {
        let mut open: Vec<Open<'a>> = Vec::new();
        loop {
            // A start tag stands here.
            if !self.eat("<") || open.len() >= DEEPEST {
                return Err(OTHER);
            }
            let (started, empty) = self.start()?;
            open.push(started);
            let mut closing = empty;
            loop {
                if closing {
                    let Some(done) = open.pop() else { return Err(OTHER) };
                    self.prefixes.truncate(done.outside);
                    let Some(parent) = open.last_mut() else { return Ok(done.node) };
                    parent.node.children.push(done.node);
                    closing = false;
                }
                let Some(current) = open.last_mut() else { return Err(OTHER) };
                let end = self.rest.find('<').ok_or(OTHER)?;
                let (text, rest) = self.rest.split_at(end);
                let text = resolved(text)?;
                if current.node.children.is_empty() {
                    current.node.text.push_str(&text);
                }
                self.rest = rest;
                if self.eat("<!--") {
                    self.comment()?;
                } else if self.eat("</") {
                    if self.name()? != current.name {
                        return Err(OTHER);
                    }
                    self.spaces();
                    if !self.eat(">") {
                        return Err(OTHER);
                    }
                    closing = true;
                } else {
                    break;
                }
            }
        }
    }

    /// A start tag behind its `<`, and whether the element ends with it.
    fn start(&mut self) -> Result<(Open<'a>, bool), Stop> {
        let name = self.name()?;
        let outside = self.prefixes.len();
        let mut node = Node { tag: name.to_owned(), ..Node::default() };
        let mut prefixed: Vec<(&str, &str)> = Vec::new();
        let empty = loop {
            let spaced = self.spaces();
            if self.eat("/>") {
                break true;
            }
            if self.eat(">") {
                break false;
            }
            if !spaced {
                return Err(OTHER);
            }
            let first = self.name()?;
            let second = if self.eat(":") { Some(self.name()?) } else { None };
            self.spaces();
            if !self.eat("=") {
                return Err(OTHER);
            }
            self.spaces();
            let quote = if self.eat("\"") {
                "\""
            } else if self.eat("'") {
                "'"
            } else {
                return Err(OTHER);
            };
            let value = self.until(quote)?;
            if value.contains(['<', '\r']) {
                return Err(OTHER);
            }
            let value = resolved(&value.replace(['\t', '\n'], " "))?;
            let space = first == "xmlns";
            let reserved = ["http://www.w3.org/XML/", "http://www.w3.org/2000/xmlns"];
            if space && (value.is_empty() || value.contains('}') || reserved.iter().any(|name| value.starts_with(name)))
            {
                return Err(OTHER);
            }
            match second {
                Some(prefix) if space => {
                    if prefix.to_ascii_lowercase().starts_with("xml") || self.prefixes[outside..].contains(&prefix) {
                        return Err(OTHER);
                    }
                    self.prefixes.push(prefix);
                }
                Some(local) => {
                    // Two prefixes may stand for one namespace.
                    if prefixed.iter().any(|(_, known)| *known == local) {
                        return Err(OTHER);
                    }
                    prefixed.push((first, local));
                }
                None => {
                    if node.get(first).is_some() {
                        return Err(OTHER);
                    }
                    node.attributes.push((first.to_owned(), value));
                }
            }
        };
        if prefixed.iter().any(|(prefix, _)| !self.prefixes.contains(prefix)) {
            return Err(OTHER);
        }
        Ok((Open { name, node, outside }, empty))
    }
}

/// Text with its references resolved.
fn resolved(text: &str) -> Result<String, Stop> {
    if text.contains("]]>") {
        return Err(OTHER);
    }
    let mut pieces = text.split('&');
    let mut whole = pieces.next().unwrap_or_default().to_owned();
    for piece in pieces {
        let (name, rest) = piece.split_once(';').ok_or(OTHER)?;
        whole.push(match name {
            "amp" => '&',
            "lt" => '<',
            "gt" => '>',
            "quot" => '"',
            "apos" => '\'',
            _ => return Err(OTHER),
        });
        whole.push_str(rest);
    }
    Ok(whole)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_plain_files() {
        let text = "<?xml version='1.0' encoding=\"UTF-8\"?>\n<!-- a -->\n<A xmlns=\"u\" xmlns:x=\"v\" x:k=\"1\" k = 'a&amp;b'>\n \
                    1 <!-- b -->2<B/>3<C>c</C ></A>\n";
        let root = read(text).ok().unwrap();
        assert_eq!((root.tag.as_str(), root.get("k"), root.get("x")), ("A", Some("a&b"), None));
        assert_eq!(root.text.split_whitespace().collect::<Vec<_>>(), ["1", "2"]);
        assert_eq!(root.of("C").map(|node| node.text.as_str()).collect::<Vec<_>>(), ["c"]);
        assert_eq!(root.children.len(), 2);
    }

    #[test]
    fn leaves_the_rest_to_python() {
        for text in [
            "",
            "a",
            "<A>",
            "<A></B>",
            "<A/><B/>",
            "<A b='1' b='2'/>",
            "<A b=1/>",
            "<A b='1'c='2'/>",
            "<A x:b='1'/>",
            "<x:A xmlns:x='u'/>",
            "<A>&#65;</A>",
            "<A>&x;</A>",
            "<A>]]></A>",
            "<A><![CDATA[a]]></A>",
            "<!DOCTYPE A><A/>",
            "<A><!-- a -- b --></A>",
            "<?xml version='1.0' encoding='UTF-16'?><A/>",
            "<?pi?><A/>",
        ] {
            assert!(read(text).is_err(), "{text}");
        }
    }
}
