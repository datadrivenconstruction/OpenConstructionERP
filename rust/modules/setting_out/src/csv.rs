//! A file of stakes as `csv.reader` and `design_io.py` of Python read it.

use std::collections::HashMap;

use oe_core::{Stop, text::py_strip};

use crate::landxml::float;

/// More rows than these are not read.
pub const MOST_ROWS: usize = 5000;
/// A longer field is an error of Python's reader.
const LONGEST: usize = 131_072;
const DEFAULT_ORDER: [&str; 5] = ["point_id", "e", "n", "z", "code"];

/// The column a heading stands for.
fn known(heading: &str) -> Option<&'static str> {
    Some(match heading {
        "point" | "point_id" | "pointid" | "id" | "name" | "p" => "point_id",
        "e" | "east" | "easting" | "x" => "e",
        "n" | "north" | "northing" | "y" => "n",
        "z" | "h" | "height" | "elevation" => "z",
        "chainage" | "station" | "ch" => "chainage",
        "offset" | "off" => "offset",
        "code" | "description" | "desc" => "code",
        "instrument" => "instrument",
        "control" | "control_ref" => "control_ref",
        "measured_by" | "by" => "measured_by",
        "note" => "note",
        _ => return None,
    })
}

/// The rows of a file that are not blank, without the headings.
pub struct Table {
    columns: HashMap<&'static str, usize>,
    rows: Vec<Vec<String>>,
    /// The number of the first row, as Python counts.
    first: usize,
}

impl Table {
    /// None for an empty file.
    pub fn read(text: &str) -> Result<Option<Self>, Stop> {
        let sample: String = text.chars().take(2000).collect();
        let separator = if sample.matches(';').count() > sample.matches(',').count() {
            ';'
        } else if sample.contains('\t') {
            '\t'
        } else {
            ','
        };
        let mut rows = split(text, separator)?;
        rows.retain(|row| row.iter().any(|cell| !py_strip(cell).is_empty()));
        let Some(headings) = rows.first() else { return Ok(None) };
        let mut columns = HashMap::new();
        for (at, cell) in headings.iter().enumerate() {
            if let Some(key) = known(&py_strip(cell).to_lowercase().replace(' ', "_")) {
                columns.entry(key).or_insert(at);
            }
        }
        let has = |key: &str| columns.contains_key(key);
        if has("point_id") && (has("e") && has("n") || has("chainage")) {
            rows.remove(0);
            return Ok(Some(Self { columns, rows, first: 2 }));
        }
        let columns = DEFAULT_ORDER.iter().enumerate().map(|(at, key)| (*key, at)).collect();
        Ok(Some(Self { columns, rows, first: 1 }))
    }

    /// The rows that are read, with their numbers.
    pub fn rows(&self) -> impl Iterator<Item = (usize, Cells<'_>)> {
        (self.first..).zip(self.rows.iter().take(MOST_ROWS).map(|row| Cells { columns: &self.columns, row }))
    }
}

pub struct Cells<'a> {
    columns: &'a HashMap<&'static str, usize>,
    row: &'a [String],
}

impl Cells<'_> {
    #[must_use]
    pub fn text(&self, key: &str) -> &str {
        self.columns.get(key).and_then(|at| self.row.get(*at)).map_or("", |cell| py_strip(cell))
    }

    /// The first characters of a text.
    #[must_use]
    pub fn start(&self, key: &str, most: usize) -> String {
        self.text(key).chars().take(most).collect()
    }

    /// A number, with a comma or a point before its decimals.
    pub fn number(&self, key: &str) -> Result<Option<f64>, Stop> {
        let text = self.text(key).replace(' ', "");
        if text.is_empty() {
            return Ok(None);
        }
        match float(&text)? {
            Some(number) => Ok(Some(number)),
            None => float(&text.replace(',', ".")),
        }
    }
}

enum At {
    Start,
    Plain,
    Quoted,
    /// Behind a quote within a quoted field.
    Quote,
}

/// The fields of every row.
fn split(text: &str, separator: char) -> Result<Vec<Vec<String>>, Stop> {
    // Python allows one only at the end of a line, and a field of text cannot hold the other.
    if text.replace("\r\n", "").contains('\r') || text.contains('\0') {
        return Err(Stop::Forward("a file with odd line ends"));
    }
    let (mut rows, mut row, mut field) = (Vec::new(), Vec::new(), String::new());
    let mut at = At::Start;
    let mut signs = text.chars().peekable();
    while let Some(sign) = signs.next() {
        if matches!(at, At::Quoted) {
            if sign == '"' {
                at = At::Quote;
            } else {
                field.push(sign);
            }
            continue;
        }
        match sign {
            '\r' => {}
            '\n' => {
                // A line without a sign has no field.
                if !(matches!(at, At::Start) && row.is_empty()) {
                    row.push(std::mem::take(&mut field));
                }
                rows.push(std::mem::take(&mut row));
                at = At::Start;
            }
            '"' if !matches!(at, At::Plain) => {
                if matches!(at, At::Quote) {
                    field.push('"');
                }
                at = At::Quoted;
            }
            sign if sign == separator => {
                row.push(std::mem::take(&mut field));
                at = At::Start;
            }
            sign => {
                field.push(sign);
                at = At::Plain;
            }
        }
    }
    if !(matches!(at, At::Start) && row.is_empty()) {
        row.push(field);
        rows.push(row);
    }
    if rows.iter().flatten().any(|field: &String| field.len() > LONGEST) {
        return Err(Stop::Forward("a very long field"));
    }
    Ok(rows)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn splits_as_python_does() {
        let rows = split("a,\"b\"\"c\nd\",\r\n\n\"x\"y,z\n,\n\"open", ',').ok().unwrap();
        let wanted: [&[&str]; 5] = [&["a", "b\"c\nd", ""], &[], &["xy", "z"], &["", ""], &["open"]];
        assert_eq!(rows, wanted);
        assert!(split("a\rb", ',').is_err());
    }

    #[test]
    fn finds_the_columns() {
        let table = Table::read("Point ID;North;East\n\nP1;1,5; 2 000\n").ok().flatten().unwrap();
        let (number, cells) = table.rows().next().unwrap();
        assert_eq!((number, cells.text("point_id"), cells.text("z")), (2, "P1", ""));
        assert_eq!((cells.number("n").ok(), cells.number("e").ok()), (Some(Some(1.5)), Some(Some(2000.0))));
        let table = Table::read("P1,1,2\nP2,x,2").ok().flatten().unwrap();
        let (number, cells) = table.rows().nth(1).unwrap();
        assert_eq!((number, cells.number("e").ok()), (2, Some(None)));
        assert!(Table::read(" \n").ok().unwrap().is_none());
    }
}
