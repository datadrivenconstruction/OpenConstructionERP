//! A CSV as `csv.writer` of Python writes it: `,` or another separator, `"` quoting only where needed.

use crate::Stop;

/// ```ignore
/// let mut csv = Csv::new(',', "\r\n");        // the defaults of `csv.writer`
/// csv.bom();                                  // where Python writes "\ufeff" first
/// csv.row(&["name", &neutralised(&name)])?;   // `None` is written as ""
/// Download::streamed(csv.bytes(), "text/csv").header(CONTENT_DISPOSITION, &disposition)
/// ```
pub struct Csv {
    text: String,
    separator: char,
    end: &'static str,
}

impl Csv {
    #[must_use]
    pub const fn new(separator: char, end: &'static str) -> Self {
        Self { text: String::new(), separator, end }
    }

    /// The byte order mark that makes Excel read UTF-8.
    pub fn bom(&mut self) {
        self.text.push('\u{feff}');
    }

    pub fn row(&mut self, fields: &[&str]) -> Result<(), Stop> {
        for (at, field) in fields.iter().enumerate() {
            if at > 0 {
                self.text.push(self.separator);
            }
            // With "\n" as line end the versions of Python differ on a bare "\r".
            if self.end == "\n" && field.contains('\r') {
                return Err(Stop::Forward("a carriage return in a CSV field"));
            }
            // A row of one empty field is written as `""`, so that it is not an empty line.
            let quoted = field.contains([self.separator, '"', '\r', '\n']) || (fields.len() == 1 && field.is_empty());
            if quoted {
                self.text.push('"');
                self.text.push_str(&field.replace('"', "\"\""));
                self.text.push('"');
            } else {
                self.text.push_str(field);
            }
        }
        self.text.push_str(self.end);
        Ok(())
    }

    #[must_use]
    pub fn bytes(self) -> Vec<u8> {
        self.text.into_bytes()
    }
}

/// `neutralise_formula`: a text a spreadsheet would run gets an apostrophe in front.
#[must_use]
pub fn neutralised(text: &str) -> String {
    if text.starts_with(['=', '+', '-', '@', '\t', '\r']) { format!("'{text}") } else { text.to_owned() }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn quotes_as_python_does() {
        let mut csv = Csv::new(',', "\r\n");
        csv.bom();
        csv.row(&["a", " b ", "c,d", "e\"f", "g\nh", ""]).unwrap();
        csv.row(&[""]).unwrap();
        assert_eq!(csv.bytes(), "\u{feff}a, b ,\"c,d\",\"e\"\"f\",\"g\nh\",\r\n\"\"\r\n".as_bytes());
        assert_eq!(neutralised("=1"), "'=1");
    }
}
