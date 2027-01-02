//! How a payment certificate reads: the print model of `hakedis.py` and `regional_format.py`.

use std::collections::HashMap;

use oe_core::{
    Stop,
    num::{Num, Plain},
    text::{day, py_strip},
};
use serde::{Deserialize, Serialize};
use time::Date;

use super::{
    calc::{Certificate, Input, Notes, Status, SummaryLine, WorkRow, totals},
    layout::{Column, LineDef, ODD, Settings, Words},
};

/// The separators and the grouping of a printed number.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
struct Style {
    group: String,
    decimal: String,
    /// The Indian way: three digits, then pairs.
    pairs: bool,
}

#[derive(Debug, Deserialize)]
struct Country {
    style: Option<Style>,
    date: String,
    digits: Option<String>,
}

/// How every country, and every currency without one, writes numbers and dates.
#[derive(Debug, Deserialize)]
pub struct Formats {
    countries: HashMap<String, Country>,
    currencies: HashMap<String, Style>,
    default: Style,
    date: String,
}

impl Formats {
    pub const FILE: &'static str = "tables/country_formats.json";

    /// The format of one document.
    pub fn of(&self, country: &str, currency: &str, places: u32) -> Result<Format, Stop> {
        let clean = |code: &str| py_strip(code).to_uppercase();
        let country = self.countries.get(&clean(country));
        if country.and_then(|country| country.digits.as_deref()).is_some_and(|digits| digits != "latn") {
            return Err(Stop::Forward("a country that writes its numbers with digits of its own"));
        }
        let style = country.and_then(|country| country.style.as_ref());
        let style = style.or_else(|| self.currencies.get(&clean(currency))).unwrap_or(&self.default);
        let date = country.map_or(&self.date, |country| &country.date);
        Ok(Format { style: style.clone(), date: date.clone(), places })
    }
}

/// The numbers and dates of one document.
#[derive(Debug, Clone)]
pub struct Format {
    style: Style,
    date: String,
    places: u32,
}

/// How many decimals a number carries, between two bounds.
fn carried(value: Num, least: u32, most: u32) -> u32 {
    let text = Plain(value).to_string();
    let decimals = text.split_once('.').map_or(0, |(_, decimals)| decimals.trim_end_matches('0').len());
    u32::try_from(decimals).unwrap_or(most).max(least).min(most)
}

impl Format {
    fn number(&self, value: Num, places: u32) -> Result<String, Stop> {
        let rounded = value.round(places)?;
        let plain = Plain(rounded.abs()).to_string();
        let (whole, fraction) = plain.split_once('.').unwrap_or((plain.as_str(), ""));
        let size = if self.style.pairs { 2 } else { 3 };
        let mut text = String::with_capacity(plain.len() * 2);
        if rounded.is_negative() {
            text.push('-');
        }
        for (at, digit) in whole.char_indices() {
            let left = whole.len() - at;
            if at > 0 && left >= 3 && (left - 3) % size == 0 {
                text.push_str(&self.style.group);
            }
            text.push(digit);
        }
        if !fraction.is_empty() {
            text.push_str(&self.style.decimal);
            text.push_str(fraction);
        }
        Ok(text)
    }

    pub fn money(&self, value: Num) -> Result<String, Stop> {
        self.number(value, self.places)
    }

    fn rate(&self, text: &str) -> Result<String, Stop> {
        let value = Num::read(text)?.ok_or(Stop::Forward("a rate that is no number"))?;
        self.number(value, carried(value, 0, 4))
    }

    #[must_use]
    pub fn day(&self, value: Date) -> String {
        self.date
            .replace("YYYY", &format!("{:04}", value.year()))
            .replace("MM", &format!("{:02}", u8::from(value.month())))
            .replace("DD", &format!("{:02}", value.day()))
    }
}

/// A certificate with the words and the format it is printed in.
pub struct Printer<'a> {
    pub certificate: &'a Certificate,
    pub settings: &'a Settings,
    pub words: Words<'a>,
    pub format: Format,
}

/// One summary line as it is printed, with one entry per language of the document.
pub struct PrintedLine {
    pub labels: Vec<String>,
    pub formulas: Vec<String>,
    pub details: Vec<String>,
    pub text: String,
    pub notes: Vec<usize>,
    pub emphasis: bool,
}

#[derive(Debug, Serialize)]
pub struct HeaderRow {
    pub labels: Vec<String>,
    pub value: String,
}

/// One row of the works list: a group title, a line, a subtotal or the total.
#[derive(Debug, Serialize)]
pub struct PrintedRow {
    pub kind: &'static str,
    pub title: String,
    pub cells: Vec<String>,
    pub values: Vec<Option<String>>,
    pub flagged: bool,
    pub held: bool,
}

/// The formula the form prints after a label, such as `( C - D )` or `( E x %20 )`.
fn formula(line: &LineDef, layout: &[LineDef], basis: &Notes, language: &str, format: &Format) -> Result<String, Stop> {
    // Of two equal keys the later one counts, but a checked layout has none.
    let letter =
        |key: &String| layout.iter().find(|item| item.key == *key).map_or("", |item| item.letter.as_str()).to_owned();
    let letters: Vec<String> = line.operands.iter().map(letter).collect();
    if line.op == "input" || letters.is_empty() || letters.iter().any(String::is_empty) {
        return Ok(String::new());
    }
    let few = letters.len() <= 3;
    match line.op.as_str() {
        "sum" if few && letters.len() >= 2 => return Ok(format!("( {} )", letters.join(" + "))),
        "difference" if few => return Ok(format!("( {} )", letters.join(" - "))),
        "sum" | "difference" => return Ok(String::new()),
        _ => {}
    }
    let (numerator, denominator) = (basis.get("numerator"), basis.get("denominator"));
    let rate = basis.get("rate_pct");
    let turkish = language == "tr";
    let factor = if !numerator.is_empty() && !denominator.is_empty() {
        format!("{numerator}/{denominator}")
    } else if !rate.is_empty() {
        let rate = format.rate(rate)?;
        if turkish { format!("%{rate}") } else { format!("{rate}%") }
    } else if line.op == "manual" {
        return Ok(String::new());
    } else {
        String::from(if turkish { "%.." } else { "..%" })
    };
    Ok(format!("( {} x {factor} )", letters.join(" - ")))
}

impl Printer<'_> {
    fn input(&self) -> &Input {
        &self.certificate.input
    }

    /// The sentence for one reason, its amounts and days in the format of the document.
    pub fn reason(&self, reason: &str, params: &Notes, language: &str) -> Result<String, Stop> {
        const MONEY: [&str; 9] =
            ["base", "expected", "work_value", "threshold", "measured", "cap", "computed", "stored", "stated"];
        let mut shown = params.clone();
        for (name, value) in &mut shown.0 {
            if MONEY.contains(&name.as_str()) {
                if let Some(amount) = Num::read(value)? {
                    *value = self.format.money(amount)?;
                }
            } else if name == "on"
                && let Some(on) = day(value)
            {
                *value = self.format.day(on);
            }
        }
        let key = format!("reason.{reason}");
        if self.words.has(&key, language) {
            self.words.filled(&key, language, &shown.pairs())
        } else {
            self.words.filled("reason.other", language, &[("reason", reason)])
        }
    }

    fn details(&self, line: &SummaryLine, languages: &[&str]) -> Result<Vec<String>, Stop> {
        let mut all = Vec::with_capacity(languages.len());
        for (at, language) in languages.iter().enumerate() {
            let mut parts = Vec::new();
            // What a person wrote is in one language and is printed once.
            for (name, once) in [("code", false), ("legal_reference", false), ("note", true), ("conditions", true)] {
                let said = line.basis.get(name);
                if !said.is_empty() && (at == 0 || !once) {
                    parts.push(format!("{}: {said}", self.words.label(&format!("basis.{name}"), language)));
                }
            }
            let remark = line.basis.get("remark");
            if !remark.is_empty() {
                parts.push(self.reason(remark, &line.basis.under("remark."), language)?);
            }
            all.push(parts.join(", "));
        }
        Ok(all)
    }

    /// The summary lines with their labels, formulas and amounts.
    pub fn summary(&self, languages: &[&str]) -> Result<Vec<PrintedLine>, Stop> {
        let layout = &self.input().layout;
        let notes = self.certificate.notes();
        let mut printed = Vec::with_capacity(self.certificate.summary.len());
        for line in &self.certificate.summary {
            let defn = layout.iter().find(|defn| defn.key == line.key).ok_or(ODD)?;
            let text = match (line.status, line.amount) {
                (Status::Value, Some(amount)) => self.format.money(amount)?,
                (Status::NotApplicable, _) => "-".to_owned(),
                _ => self.words.parts("status.held", languages).join(" / "),
            };
            let formulas = languages
                .iter()
                .map(|language| formula(defn, layout, &line.basis, language, &self.format))
                .collect::<Result<_, _>>()?;
            printed.push(PrintedLine {
                labels: self.words.parts(&format!("line.{}", line.key), languages),
                formulas,
                details: self.details(line, languages)?,
                text,
                notes: notes.iter().filter(|note| note.line_key == line.key).map(|note| note.number).collect(),
                emphasis: defn.section == "result" || (defn.op == "sum" && defn.section != "deductions"),
            });
        }
        Ok(printed)
    }

    /// The header in two halves: the job and the certificate, then the two parties.
    #[must_use]
    pub fn header(&self, languages: &[&str], issued: Option<Date>) -> (Vec<HeaderRow>, Vec<HeaderRow>) {
        let input = self.input();
        let parts = |key: &str| self.words.parts(key, languages);
        let kind = parts(if input.is_final { "title.final" } else { "title.interim" }).join(" / ");
        let period = format!("{} - {}", self.format.day(input.period_start), self.format.day(input.period_end));
        let general = [
            ("header.project", input.project_name.clone()),
            ("header.contract", input.contract_title.clone()),
            ("header.contract_number", input.contract_number.clone()),
            ("header.certificate_number", format!("{} ({kind})", input.number)),
            ("header.period", period),
            ("header.issue_date", issued.map_or_else(String::new, |issued| self.format.day(issued))),
            ("header.currency", input.currency.clone()),
        ]
        .into_iter()
        .filter(|(_, value)| !value.is_empty())
        .map(|(key, value)| HeaderRow { labels: parts(key), value })
        .collect();
        let mut parties = Vec::new();
        for (role, party) in [("header.employer", &input.employer), ("header.contractor", &input.contractor)] {
            let role = parts(role);
            let of = |key: &str| -> Vec<String> {
                role.iter().zip(parts(key)).map(|(role, part)| format!("{role} - {part}")).collect()
            };
            for (labels, value) in [
                (role.clone(), &party.name),
                (of("header.tax_number"), &party.tax_number),
                (of("header.tax_office"), &party.tax_office),
                (of("header.address"), &party.address),
            ] {
                if !value.is_empty() {
                    parties.push(HeaderRow { labels, value: value.clone() });
                }
            }
        }
        (general, parties)
    }

    /// The columns of the works list, in printed order.
    pub fn columns(&self) -> Result<Vec<&Column>, Stop> {
        let (flavour, table) = (&self.input().flavour, self.words.table);
        let chosen = self.settings.columns.get(flavour).filter(|keys| !keys.is_empty());
        let chosen = chosen.or_else(|| table.default_columns.get(flavour)).ok_or(ODD)?;
        let known = table.columns.get(flavour).ok_or(ODD)?;
        chosen.iter().map(|key| known.iter().find(|column| column.key == *key).ok_or(ODD)).collect()
    }

    fn cell(&self, row: &WorkRow, column: &Column) -> Result<(String, Option<String>), Stop> {
        let line = &row.line;
        let number = match column.key.as_str() {
            "seq" => return Ok((row.index.to_string(), Some(row.index.to_string()))),
            "code" => return Ok((line.code.clone(), None)),
            "description" => return Ok((line.description.clone(), None)),
            "unit" => return Ok((line.unit.clone(), None)),
            "contract_quantity" => line.contract_quantity,
            "unit_price" => line.unit_price,
            "weight_pct" => line.weight_pct,
            "contract_amount" => row.contract_amount,
            "cumulative_quantity" => row.cumulative_quantity,
            "previous_quantity" => row.previous_quantity,
            "period_quantity" => row.period_quantity,
            "cumulative_pct" => row.cumulative_pct,
            "previous_pct" => row.previous_pct,
            "period_pct" => row.period_pct,
            "cumulative_amount" => row.cumulative_amount,
            "previous_amount" => row.previous_amount,
            "period_amount" => row.period_amount,
            _ => return Err(ODD),
        };
        let Some(number) = number else { return Ok((String::new(), None)) };
        let places = match column.kind.as_str() {
            "money" => self.format.places,
            "percent" => carried(number, 2, 6),
            "unit_price" => carried(number, self.format.places, 4),
            _ => carried(number, 2, 4),
        };
        Ok((self.format.number(number, places)?, Some(Plain(number).to_string())))
    }

    fn total<'r>(
        &self,
        kind: &'static str,
        title: String,
        rows: impl IntoIterator<Item = &'r WorkRow>,
        columns: &[&Column],
    ) -> Result<PrintedRow, Stop> {
        let totals = totals(rows)?;
        let (mut cells, mut values) = (Vec::with_capacity(columns.len()), Vec::with_capacity(columns.len()));
        for column in columns {
            let amount = match column.key.as_str() {
                "previous_amount" => Some(totals.previous_amount),
                "period_amount" => Some(totals.period_amount),
                "cumulative_amount" => Some(totals.cumulative_amount),
                "contract_amount" => totals.contract_amount,
                _ => None,
            };
            cells.push(amount.map(|amount| self.format.money(amount)).transpose()?.unwrap_or_default());
            values.push(amount.map(|amount| Plain(amount).to_string()));
        }
        Ok(PrintedRow { kind, title, cells, values, flagged: false, held: false })
    }

    /// The works list by section in order of appearance, with subtotals where there are sections.
    pub fn works(&self, languages: &[&str], columns: &[&Column]) -> Result<Vec<PrintedRow>, Stop> {
        let rows = &self.certificate.rows;
        let mut sections: Vec<(&str, Vec<&WorkRow>)> = Vec::new();
        for row in rows {
            let name = row.line.section.as_str();
            match sections.iter_mut().find(|(known, _)| *known == name) {
                Some((_, members)) => members.push(row),
                None => sections.push((name, vec![row])),
            }
        }
        let grouped = sections.len() > 1 || sections.iter().any(|(name, _)| !name.is_empty());
        let mut printed = Vec::with_capacity(rows.len() + 1);
        for (section, members) in sections {
            if grouped {
                printed.push(PrintedRow {
                    kind: "section",
                    title: section.to_owned(),
                    cells: vec![String::new(); columns.len()],
                    values: vec![None; columns.len()],
                    flagged: false,
                    held: false,
                });
            }
            for row in &members {
                let pairs = columns.iter().map(|column| self.cell(row, column)).collect::<Result<Vec<_>, _>>()?;
                let (cells, values) = pairs.into_iter().unzip();
                printed.push(PrintedRow {
                    kind: "line",
                    title: String::new(),
                    cells,
                    values,
                    flagged: row.over_measured,
                    held: row.held,
                });
            }
            if grouped {
                let title = self.words.parts("works.subtotal", languages).join(" / ");
                let title = if section.is_empty() { title } else { format!("{section} - {title}") };
                printed.push(self.total("subtotal", title, members, columns)?);
            }
        }
        let title = self.words.parts("works.total", languages).join(" / ");
        printed.push(self.total("total", title, rows, columns)?);
        Ok(printed)
    }
}

#[cfg(test)]
mod tests {
    use serde_json::{Value, json};

    use super::{
        super::{
            calc::{compute, tests::input},
            layout::{
                Labels,
                tests::{settings, table},
            },
        },
        *,
    };

    fn formats() -> Formats {
        serde_json::from_value(json!({
            "countries": {
                "TR": {"style": {"group": ".", "decimal": ",", "pairs": false}, "date": "DD.MM.YYYY", "digits": null},
                "IN": {"style": {"group": ",", "decimal": ".", "pairs": true}, "date": "DD-MM-YYYY", "digits": "latn"},
                "EG": {"style": null, "date": "DD/MM/YYYY", "digits": "arab"}
            },
            "currencies": {"EUR": {"group": ".", "decimal": ",", "pairs": false}},
            "default": {"group": ",", "decimal": ".", "pairs": false}, "date": "DD.MM.YYYY"
        }))
        .unwrap()
    }

    fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    #[test]
    fn a_country_writes_numbers_and_days_its_own_way() {
        let formats = formats();
        let of = |country: &str, currency: &str| formats.of(country, currency, 2).unwrap();
        assert_eq!(of(" tr", "USD").money(num("-1234567.895")).unwrap(), "-1.234.567,90");
        assert_eq!(of("IN", "INR").money(num("1234567")).unwrap(), "12,34,567.00");
        assert_eq!(of("", "EUR").money(num("-0.004")).unwrap(), "0,00");
        assert_eq!(of("", "USD").day(day("2026-03-05").unwrap()), "05.03.2026");
        assert!(formats.of("EG", "EGP", 2).is_err());
        assert_eq!(
            [carried(num("2.5000"), 0, 4), carried(num("2.1234567"), 2, 6), carried(num("100"), 2, 4)],
            [1, 6, 2]
        );
    }

    #[test]
    fn the_works_list_ends_in_its_total() {
        let (table, own, settings) = (table(), Labels::new(), settings(&Value::Null).unwrap());
        let mut given = input(&Value::Null);
        given.lines[0].section = "Earth".into();
        let certificate = compute(given).unwrap();
        let printer = Printer {
            certificate: &certificate,
            settings: &settings,
            words: Words { table: &table, own: &own },
            format: formats().of("TR", "TRY", 2).unwrap(),
        };
        let rows = printer.works(&["en"], &printer.columns().unwrap()).unwrap();
        let kinds: Vec<_> = rows.iter().map(|row| format!("{} {}", row.kind, row.title)).collect();
        assert_eq!(
            kinds,
            ["section Earth", "line ", "subtotal Earth - Sum", "section ", "line ", "subtotal Sum", "total TOTAL"]
        );
        assert_eq!(rows[1].cells, ["1", "1", "10,50", "105,05"]);
        assert_eq!(rows[1].values[2].as_deref(), Some("10.5"));
        assert_eq!(rows[6].cells[3], "205,05");
        let summary = printer.summary(&["tr", "en"]).unwrap();
        assert_eq!(summary[2].formulas, ["( A - B )", "( A - B )"]);
        assert_eq!(summary[3].formulas, ["( C x %.. )", "( C x ..% )"]);
        assert_eq!(summary[5].formulas, ["( C x %5 )", "( C x 5% )"]);
        assert_eq!((summary[6].text.as_str(), summary[6].emphasis), ("held / held", true));
        let (general, parties) = printer.header(&["en"], None);
        assert_eq!((general.len(), parties.len()), (5, 1));
        assert_eq!(general[3].value, "01.03.2026 - 31.03.2026");
    }
}
