//! What a session matches, as the adapters under `sources/` read it, and how it is put into groups.
//! Read here are the sources whose elements stand in the session or in an extracted drawing.

use std::{borrow::Cow, collections::HashSet};

use oe_core::{
    Stop,
    bill::shown,
    json::truthy,
    num::{float_of, sure},
    text::py_strip,
};
use serde_json::{Map, Value};
use sha1::{Digest, Sha1};
use sqlx::PgConnection;
use unicode_normalization::{UnicodeNormalization, char::canonical_combining_class};

use crate::labels::is_space;

type Object = Map<String, Value>;
/// The sums of a group by their names, in the order they came up.
pub type Quantities = Vec<(&'static str, f64)>;

pub struct Element {
    pub id: String,
    pub attributes: Object,
    pub quantities: Quantities,
}

/// What the elements of a session are read from.
#[derive(sqlx::FromRow)]
pub struct Origin {
    pub project_id: String,
    bim_model_id: Option<String>,
    pub source: String,
    pub group_by: String,
    pub filters: String,
    pub excluded: String,
    pub metadata: String,
}

impl Origin {
    pub const fn of_model(&self) -> bool {
        self.bim_model_id.is_some()
    }
}

macro_rules! origin {
    ($rest:literal) => {
        concat!(
            "SELECT t.project_id, t.bim_model_id, t.source, ",
            "COALESCE(NULLIF(t.group_by::text, 'null'), '[]') AS group_by, ",
            "COALESCE(NULLIF(t.filters::text, 'null'), '{}') AS filters, ",
            "COALESCE(NULLIF(t.excluded_categories::text, 'null'), '[]') AS excluded, ",
            "COALESCE(t.metadata::text, 'null') AS metadata ",
            "FROM oe_match_elements_session t WHERE t.id = $1",
            $rest
        )
    };
}

pub const ORIGIN: &str = origin!("");
pub const ORIGIN_HELD: &str = origin!(" FOR UPDATE");

#[derive(Clone, Copy, PartialEq, Eq)]
enum Kind {
    Bill,
    Pdf,
    Text,
    Drawing,
}

/// The rows of a source, before anything is filtered.
pub struct Rows {
    kind: Kind,
    /// What goes before the number of a row without an id of its own.
    prefix: String,
    rows: Vec<Object>,
    /// The numbers the rows have in what is stored.
    numbers: Vec<usize>,
    /// Whether there is anything to read in.
    found: bool,
}

const ODD: Stop = Stop::Forward("a stored row of another shape");

/// `a or b or ...` over the fields of a row.
fn first<'a>(row: &'a Object, names: &[&str]) -> Option<&'a Value> {
    names.iter().find_map(|name| row.get(*name).filter(|value| truthy(value)))
}

/// `str(a or b or ... or "")`
fn said<'a>(row: &'a Object, names: &[&str]) -> Result<Cow<'a, str>, Stop> {
    first(row, names).map_or(Ok(Cow::Borrowed("")), shown)
}

impl Rows {
    pub async fn read(origin: &Origin, db: &mut PgConnection) -> Result<Self, Stop> {
        let (kind, field) = match origin.source.as_str() {
            "boq" => (Kind::Bill, "boq_rows"),
            "pdf" => (Kind::Pdf, "pdf_rows"),
            "text" => (Kind::Text, "text_inputs"),
            "dwg" => return Self::drawing(&origin.project_id, db).await,
            _ => return Err(Stop::Forward("a source that is read by AI, from a model or from a package")),
        };
        let metadata: Value = serde_json::from_str(&origin.metadata).map_err(|_| ODD)?;
        let stored = match metadata {
            Value::Object(mut metadata) => metadata.remove(field),
            Value::Null => None,
            _ => return Err(ODD),
        };
        let Some(Value::Array(stored)) = stored else { return Self::new(kind, String::new(), Vec::new()) };
        if kind != Kind::Text {
            let prefix = if kind == Kind::Bill { "boq:" } else { "pdf:" };
            return Self::new(kind, prefix.to_owned(), stored.into_iter().filter(Value::is_object).collect());
        }
        let mut lines = Vec::new();
        for line in stored {
            lines.extend(text_line(&line)?.map(Value::Object));
        }
        Self::new(kind, "text:".to_owned(), lines)
    }

    /// The last drawing that was extracted for the project.
    async fn drawing(project: &str, db: &mut PgConnection) -> Result<Self, Stop> {
        let found: Option<(String, String)> = sqlx::query_as(
            "SELECT id, elements_data::text FROM oe_takeoff_cad_session WHERE project_id IN ($1, $2) \
             ORDER BY created_at DESC LIMIT 1",
        )
        .bind(project)
        .bind(project.replace('-', ""))
        .fetch_optional(db)
        .await?;
        let Some((id, elements)) = found else { return Self::new(Kind::Drawing, String::new(), Vec::new()) };
        let elements = match serde_json::from_str(&elements) {
            Ok(Value::Array(elements)) => elements,
            Ok(Value::Null) => Vec::new(),
            _ => return Err(ODD),
        };
        Self::new(Kind::Drawing, format!("{id}:"), elements)
    }

    fn new(kind: Kind, prefix: String, stored: Vec<Value>) -> Result<Self, Stop> {
        let found = !stored.is_empty();
        let (mut rows, mut numbers) = (Vec::new(), Vec::new());
        for (number, row) in stored.into_iter().enumerate() {
            let Value::Object(row) = row else { continue };
            // Such a field tells Python how to group.
            if row.keys().any(|key| py_strip(key).starts_with('_')) {
                return Err(ODD);
            }
            rows.push(row);
            numbers.push(number);
        }
        Ok(Self { kind, prefix, rows, numbers, found })
    }

    const fn blank(&self) -> &'static str {
        match self.kind {
            Kind::Bill => "BoQ",
            Kind::Pdf => "PDF",
            Kind::Text => "Text",
            Kind::Drawing => "Unknown",
        }
    }

    fn category(&self, row: &Object) -> Result<String, Stop> {
        let names: &[&str] = match self.kind {
            Kind::Bill | Kind::Pdf => &["category", "section"],
            Kind::Text => &["category"],
            Kind::Drawing => &["category", "element type"],
        };
        first(row, names).map_or_else(|| Ok(self.blank().to_owned()), |value| shown(value).map(Cow::into_owned))
    }

    /// `list_attribute_keys`
    pub fn attribute_keys(&self) -> Vec<String> {
        const DRAWING: &[&str] =
            &["ifc_class", "category", "type_name", "layer", "block_name", "level", "material", "entity_type", "color"];
        let (order, always): (&[&str], &[&str]) = match self.kind {
            Kind::Bill => (
                &["category", "section", "ifc_class", "description", "unit", "source_lang"],
                &["category", "ifc_class", "description", "unit"],
            ),
            Kind::Pdf => (
                &["category", "section", "page", "ifc_class", "description", "unit", "source_lang"],
                &["category", "description", "unit"],
            ),
            Kind::Text => (
                &["category", "ifc_class", "raw_text", "project_country", "stage"],
                &["category", "ifc_class", "raw_text"],
            ),
            Kind::Drawing if !self.found => return Vec::new(),
            Kind::Drawing => (DRAWING, &["ifc_class", "category"]),
        };
        let mut keys: HashSet<String> = always.iter().map(|key| (*key).to_owned()).collect();
        if self.kind == Kind::Drawing {
            let read = self.rows.iter().zip(&self.numbers).take_while(|(_, number)| **number < 200);
            keys.extend(
                read.flat_map(|(row, _)| row.keys()).filter_map(|key| drawn(key)).filter(|key| !key.is_empty()),
            );
        } else {
            keys.extend(self.rows.iter().flat_map(Object::keys).cloned());
            for amount in ["qty", "quantity", "Qty", "Quantity"] {
                keys.remove(amount);
            }
        }
        let mut found: Vec<String> = order.iter().filter_map(|key| keys.take(*key)).collect();
        let mut others: Vec<String> = keys.into_iter().collect();
        others.sort_unstable();
        found.append(&mut others);
        found
    }

    /// `list_categories`: the most frequent first, those alike as they came up.
    pub fn categories(&self) -> Result<Vec<(String, usize)>, Stop> {
        let mut found: Vec<(String, usize)> = Vec::new();
        for row in &self.rows {
            let category = self.category(row)?;
            match found.iter_mut().find(|(name, _)| *name == category) {
                Some((_, count)) => *count += 1,
                None => found.push((category, 1)),
            }
        }
        found.sort_by_key(|(_, count)| std::cmp::Reverse(*count));
        Ok(found)
    }

    /// `iter_elements`
    pub fn elements(&self, origin: &Origin) -> Result<Vec<Element>, Stop> {
        let excluded: HashSet<String> = oe_core::json::texts(&origin.excluded)?.into_iter().collect();
        let filters: Value = serde_json::from_str(&origin.filters).map_err(|_| ODD)?;
        let mut wanted: Vec<(&String, HashSet<Cow<'_, str>>)> = Vec::new();
        for (name, values) in filters.as_object().into_iter().flatten() {
            let values = values.as_array().ok_or(ODD)?;
            if !values.is_empty() {
                wanted.push((name, values.iter().map(shown).collect::<Result<_, _>>()?));
            }
        }
        let mut found = Vec::new();
        for (row, number) in self.rows.iter().zip(&self.numbers) {
            let (category, attributes) = self.attributes(row)?;
            if !category.is_empty() && excluded.contains(&category) {
                continue;
            }
            let mut fits = true;
            for (name, values) in &wanted {
                fits = match attributes.get(*name).filter(|value| !value.is_null()) {
                    Some(value) => values.contains(&shown(value)?),
                    None => false,
                };
                if !fits {
                    break;
                }
            }
            if !fits {
                continue;
            }
            let id = match self.kind {
                Kind::Text => None,
                Kind::Bill | Kind::Pdf => first(row, &["id", "row_id", "ordinal"]),
                // The last one counts even when it is empty.
                Kind::Drawing => first(row, &["id", "Id", "element id", "elementid"])
                    .or_else(|| row.get("guid").filter(|value| !value.is_null())),
            };
            let id = match id {
                Some(id) => shown(id)?.into_owned(),
                None => format!("{}{number}", self.prefix),
            };
            found.push(Element { id, attributes, quantities: self.quantities(row)? });
        }
        Ok(found)
    }

    /// The category of a row and all it can be grouped by.
    fn attributes(&self, row: &Object) -> Result<(String, Object), Stop> {
        if self.kind == Kind::Drawing {
            let mut found = Object::new();
            for (key, value) in row {
                if let Some(key) = drawn(key).filter(|_| !value.is_null()) {
                    found.entry(key).or_insert_with(|| value.clone());
                }
            }
            if let Some(category) = found.get("category").cloned() {
                found.entry("ifc_class").or_insert(category);
            }
            let category = first(&found, &["category"]).map_or(Ok(Cow::Borrowed("Unknown")), shown)?.into_owned();
            return Ok((category, found));
        }
        let category = self.category(row)?;
        let mut found = row.clone();
        let mut otherwise = |key: &str, value: &str| {
            found.entry(key).or_insert_with(|| value.into());
        };
        otherwise("category", &category);
        if self.kind == Kind::Text {
            otherwise("ifc_class", &category);
            return Ok((category, found));
        }
        otherwise("description", py_strip(&said(row, &["description", "name", "text"])?));
        otherwise("unit", py_strip(&said(row, &["unit", "uom"])?));
        if !found.get("ifc_class").and_then(Value::as_str).is_some_and(|class| class.starts_with("Ifc")) {
            found.shift_remove("ifc_class");
        }
        if let Some(code) = first(row, &["code", "rate_code"]) {
            found.insert("exact_code".to_owned(), py_strip(&shown(code)?).into());
        }
        Ok((category, found))
    }

    fn quantities(&self, row: &Object) -> Result<Quantities, Stop> {
        let mut found: Quantities = Vec::new();
        match self.kind {
            Kind::Text => found.push(("count", 1.0)),
            Kind::Drawing => {
                for (key, value) in row {
                    if let (Some(name), Some(amount)) = (drawn_amount(key), loose(Some(value))?) {
                        add(&mut found, name, amount);
                    }
                }
                if !found.iter().any(|(name, _)| *name == "count") {
                    found.push(("count", 1.0));
                }
            }
            Kind::Bill | Kind::Pdf => {
                found.push(("count", 1.0));
                let amount =
                    loose(first(row, &["qty", "quantity", "Qty", "Quantity"]))?.filter(|amount| *amount != 0.0);
                let unit = said(row, &["unit", "uom"])?;
                let unit = py_strip(&unit).to_lowercase().replace(' ', "");
                match (amount, billed(&unit)) {
                    (Some(amount), Some("count")) => found[0].1 = amount,
                    (Some(amount), Some("mass_t")) => found.push(("mass_kg", amount * 1000.0)),
                    (Some(amount), Some(name)) => found.push((name, amount)),
                    _ => {}
                }
            }
        }
        Ok(found)
    }
}

fn add(sums: &mut Quantities, name: &'static str, amount: f64) {
    match sums.iter_mut().find(|(known, _)| *known == name) {
        Some((_, sum)) => *sum += amount,
        None => sums.push((name, 0.0 + amount)),
    }
}

/// `_coerce_text_input`
fn text_line(line: &Value) -> Result<Option<Object>, Stop> {
    let (text, line) = match line {
        Value::String(text) => (Cow::Borrowed(text.as_str()), None),
        Value::Object(line) => (said(line, &["raw_text", "text"])?, Some(line)),
        _ => return Ok(None),
    };
    let text = py_strip(&text);
    if text.is_empty() {
        return Ok(None);
    }
    let mut found = Object::new();
    found.insert("raw_text".to_owned(), text.into());
    for key in ["project_country", "stage", "category", "ifc_class"] {
        if let Some(value) = line.and_then(|line| first(line, &[key])) {
            found.insert(key.to_owned(), shown(value)?.into());
        }
    }
    Ok(Some(found))
}

/// `_UNIT_TO_QTY_KEY` of `boq_adapter.py`
fn billed(unit: &str) -> Option<&'static str> {
    Some(match unit {
        "m3" | "m\u{b3}" | "\u{43c}3" | "\u{43c}\u{b3}" | "cbm" | "cum" => "volume_m3",
        "m2" | "m\u{b2}" | "\u{43c}2" | "\u{43c}\u{b2}" | "sqm" | "sm" => "area_m2",
        "m" | "\u{43c}" | "lm" | "rm" | "lfm" => "length_m",
        "kg" | "\u{43a}\u{433}" | "lb" => "mass_kg",
        "t" | "ton" | "tonne" | "\u{442}" | "to" => "mass_t",
        "pcs" | "\u{448}\u{442}" | "ea" | "stk" | "stck" | "nr" | "no" | "u" => "count",
        _ => return None,
    })
}

/// `_QUANTITY_ALIASES` of `dwg_adapter.py`
fn drawn_amount(heading: &str) -> Option<&'static str> {
    Some(match py_strip(heading).to_lowercase().as_str() {
        "volume" | "volume (m3)" | "volume_m3" | "gross volume" => "volume_m3",
        "area" | "area (m2)" | "area_m2" | "gross area" => "area_m2",
        "length" | "length (m)" | "length_m" => "length_m",
        "perimeter" => "perimeter_m",
        "count" => "count",
        _ => return None,
    })
}

/// The attribute a heading of a drawing stands for; None for a quantity.
fn drawn(heading: &str) -> Option<String> {
    if drawn_amount(heading).is_some() {
        return None;
    }
    let heading = py_strip(heading).to_lowercase();
    Some(match heading.as_str() {
        "element type" => "category".to_owned(),
        "type name" | "type" | "family" => "type_name".to_owned(),
        "block name" | "block" | "blockname" => "block_name".to_owned(),
        "colour" => "color".to_owned(),
        "entity type" => "entity_type".to_owned(),
        "storey" => "level".to_owned(),
        _ => heading,
    })
}

/// `_to_float`: the first number in a cell, with a comma or a point before its decimals.
fn loose(value: Option<&Value>) -> Result<Option<f64>, Stop> {
    let text = match value {
        None | Some(Value::Null) => return Ok(None),
        Some(Value::Bool(value)) => return Ok(Some(f64::from(u8::from(*value)))),
        Some(Value::Number(number)) => return number.as_f64().map(Some).ok_or(ODD),
        Some(value) => shown(value)?,
    };
    let (mut number, mut point) = (String::new(), false);
    for sign in text.chars() {
        let sign = if sign == ',' { '.' } else { sign };
        if sign.is_ascii_digit() || (sign == '-' && number.is_empty()) {
            number.push(sign);
        } else if sign == '.' && !point {
            number.push(sign);
            point = true;
        } else if !sign.is_ascii() && sign.is_numeric() {
            return Err(Stop::Forward("digits of another script"));
        } else if !number.is_empty() {
            break;
        }
    }
    match number.parse::<f64>() {
        Ok(number) if !number.is_finite() => Err(ODD),
        number => Ok(number.ok()),
    }
}

// Groups.

/// `_aggregate_quantities`
pub fn total<'a>(members: impl Iterator<Item = &'a Element>) -> Result<Quantities, Stop> {
    let mut sums = Quantities::new();
    for (name, amount) in members.flat_map(|member| &member.quantities) {
        add(&mut sums, *name, *amount);
    }
    for (_, sum) in &sums {
        sure(*sum)?;
    }
    Ok(sums)
}

/// `derive_group_key`
pub fn group_key(fields: &[String], attributes: &Object) -> Result<String, Stop> {
    let mut pieces = Vec::new();
    for field in fields {
        let value = attributes.get(field).filter(|value| !value.is_null()).map(shown).transpose()?;
        let text = value.as_deref().map(py_strip).filter(|text| !text.is_empty());
        pieces.push(match text {
            Some(text) => format!("{field}:{}", py_strip(&without_units(text))),
            None => format!("{field}:\u{2205}"),
        });
    }
    Ok(pieces.join("|"))
}

/// `_UNIT_SUFFIX_RE`: the units that stand behind a digit are taken out.
fn without_units(text: &str) -> String {
    const UNITS: [&str; 9] = ["mm", "cm", "m", "m2", "m3", "kg", "t", "stk", "pcs"];
    let in_word = |sign: char| sign.is_alphanumeric() || sign == '_';
    let (mut kept, mut rest) = (String::new(), text);
    let mut after_digit = false;
    while let Some(sign) = rest.chars().next() {
        if after_digit {
            let word = rest.trim_start_matches(is_space);
            let unit = UNITS.iter().find(|unit| {
                word.get(..unit.len()).is_some_and(|start| start.eq_ignore_ascii_case(unit))
                    && !word[unit.len()..].chars().next().is_some_and(in_word)
            });
            if let Some(unit) = unit {
                rest = &word[unit.len()..];
                after_digit = unit.ends_with(|last: char| last.is_ascii_digit());
                continue;
            }
        }
        kept.push(sign);
        after_digit = sign.is_numeric();
        rest = &rest[sign.len_utf8()..];
    }
    kept
}

/// `_normalize_value`
fn plain(text: &str) -> String {
    let bare: String = py_strip(text).nfkd().filter(|sign| canonical_combining_class(*sign) == 0).collect();
    let mut found = String::with_capacity(bare.len());
    let mut space = false;
    for sign in bare.to_lowercase().chars() {
        if !is_space(sign) {
            found.push(sign);
        } else if !space {
            found.push(' ');
        }
        space = is_space(sign);
    }
    found
}

/// The digest of `normalize_signature`
pub fn signature(fields: &[String], attributes: Option<&Object>) -> Result<String, Stop> {
    let mut parts = Vec::new();
    for field in fields {
        let value = attributes.and_then(|attributes| attributes.get(field)).filter(|value| !value.is_null());
        let value = value.map(shown).transpose()?.map(|value| plain(&value)).unwrap_or_default();
        if !value.is_empty() {
            parts.push(format!("{}={value}", field.to_lowercase()));
        }
    }
    if parts.is_empty() {
        return Ok(String::new());
    }
    parts.sort_unstable();
    Ok(Sha1::digest(parts.join("|").as_bytes()).iter().map(|byte| format!("{byte:02x}")).collect())
}

/// `_ifc_class_from_group_key`
pub fn class_in(key: &str) -> Option<&str> {
    key.split('|')
        .filter_map(|chunk| chunk.split_once(':'))
        .find(|(name, _)| py_strip(name) == "ifc_class")
        .map(|(_, class)| py_strip(class))
}

/// `_ifc_natural_unit`
fn natural_unit(class: Option<&str>) -> Option<&'static str> {
    let of = |class: &str| {
        Some(match class {
            "IfcWall" | "IfcFooting" => "m3",
            "IfcSlab" | "IfcRoof" | "IfcCovering" | "IfcCeiling" | "IfcCurtainWall" | "IfcSpace" | "IfcPlate"
            | "IfcRamp" | "IfcStairFlight" => "m2",
            "IfcBeam"
            | "IfcColumn"
            | "IfcMember"
            | "IfcPile"
            | "IfcRailing"
            | "IfcPipeSegment"
            | "IfcDuctSegment"
            | "IfcCableSegment"
            | "IfcCableCarrierSegment" => "m",
            "IfcStair"
            | "IfcDoor"
            | "IfcWindow"
            | "IfcOpeningElement"
            | "IfcFurniture"
            | "IfcFurnishingElement"
            | "IfcChimney" => "pcs",
            "IfcReinforcingBar" => "kg",
            _ => return None,
        })
    };
    let class = class?;
    of(class).or_else(|| {
        ["StandardCase", "ElementedCase", "BaseQuantities", "Type"]
            .iter()
            .filter_map(|ending| class.strip_suffix(ending))
            .find_map(of)
    })
}

/// `_pick_unit`
pub fn unit_for(amount: impl Fn(&str) -> f64, key: &str) -> &'static str {
    let natural = natural_unit(class_in(key));
    let measured = [("m3", "volume_m3"), ("m2", "area_m2"), ("m", "length_m"), ("kg", "mass_kg")];
    measured.iter().find(|(_, name)| amount(name) > 0.0).map_or_else(|| natural.unwrap_or("pcs"), |(unit, _)| *unit)
}

/// The number in a text column, `_to_decimal`.
pub fn number_in(text: Option<&str>) -> Result<f64, Stop> {
    text.map_or(Ok(0.0), |text| Ok(float_of(text)?.unwrap_or(0.0)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn takes_units_out() {
        for (text, kept) in [
            ("240mm", "240"),
            ("240 MM thick", "240 thick"),
            ("C30/37 12m2 x", "C30/37 12 x"),
            ("3 tons", "3 tons"),
            ("IfcElement", "IfcElement"),
            ("5m_", "5m_"),
        ] {
            assert_eq!(without_units(text), kept, "{text}");
        }
    }

    #[test]
    fn signs_as_python_does() {
        let attributes = serde_json::json!({"A": " \u{d6}l  Wand ", "b": 2.5});
        let fields = ["b".to_owned(), "A".to_owned(), "none".to_owned()];
        // sha1("a=ol wand|b=2.5")
        assert_eq!(signature(&fields, attributes.as_object()).ok().unwrap(), SIGNED);
        assert_eq!(signature(&fields, None).ok().unwrap(), "");
    }

    const SIGNED: &str = "0d5f483c9d919a33ecce1cc5d8957516b154a476";

    #[test]
    fn finds_the_number_in_a_cell() {
        for (text, number) in
            [("12,3 m\u{b3}", Some(12.3)), ("ca 5", Some(5.0)), ("ca. 5", None), ("-4 x 7", Some(-4.0)), ("-", None)]
        {
            assert_eq!(loose(Some(&text.into())).ok().unwrap(), number, "{text}");
        }
    }
}
