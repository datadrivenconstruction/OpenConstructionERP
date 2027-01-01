//! The `cost_match` rules over one line or a whole batch, `validators.py`. Their words are in the code there.

use std::collections::{BTreeMap, BTreeSet};

use oe_core::{
    Change, Ctx, Events, History, Principal, Reply, Severity, Stop, Written,
    num::Num,
    stored::{Id, failed},
    tally::{Broken, Report, Tally},
    text::py_strip,
};
use serde_json::json;
use sqlx::FromRow;
use unicode_normalization::{UnicodeNormalization, char::canonical_combining_class};

/// Below it the matcher itself says there is no match.
const FLOOR: Num = Num::new(45, 2);

#[derive(FromRow)]
struct Line {
    id: Id,
    line_no: i32,
    source_ref: String,
    source_description: String,
    source_unit: String,
    quantity: Option<String>,
    confidence: String,
    tie: bool,
    suggested_code: String,
    decision_state: String,
    others: i32,
    decided_by: Option<String>,
    cost_item_id: Option<String>,
    code: Option<String>,
    unit: Option<String>,
    rate: Option<String>,
    currency: Option<String>,
    confidence_then: Option<String>,
}

macro_rules! lines {
    ($rest:literal) => {
        concat!(
            "SELECT t.id, t.line_no, t.source_ref, t.source_description, t.source_unit, \
             t.source_quantity::text AS quantity, t.confidence::text AS confidence, t.tie, t.suggested_code, \
             t.decision_state, jsonb_array_length(CASE jsonb_typeof(t.alternatives::jsonb) WHEN 'array' \
             THEN t.alternatives::jsonb ELSE '[]'::jsonb END) AS others, d.decided_by::text AS decided_by, \
             d.decided_cost_item_id::text AS cost_item_id, d.decided_code AS code, d.decided_unit AS unit, \
             d.decided_rate::text AS rate, d.decided_currency AS currency, \
             d.confidence_at_decision::text AS confidence_then FROM oe_cost_match_result t \
             LEFT JOIN LATERAL (SELECT * FROM oe_cost_match_decision d WHERE d.result_id = t.id \
             ORDER BY d.seq DESC LIMIT 1) d ON true ",
            $rest
        )
    };
}

impl Line {
    /// A rejection adopts nothing, and neither does a line that waits.
    fn adopts(&self) -> bool {
        matches!(self.decision_state.as_str(), "confirmed" | "overridden")
    }

    fn waits(&self) -> bool {
        matches!(self.decision_state.as_str(), "" | "pending")
    }

    fn code(&self) -> &str {
        self.code.as_deref().unwrap_or_default()
    }

    fn label(&self) -> String {
        let text = py_strip(&self.source_description);
        let text = if text.chars().count() > 60 {
            format!("{}...", text.chars().take(57).collect::<String>())
        } else {
            text.to_owned()
        };
        match (self.line_no, text.is_empty()) {
            (0, true) => "line".to_owned(),
            (0, false) => text,
            (number, true) => format!("line {number}"),
            (number, false) => format!("line {number} '{text}'"),
        }
    }
}

fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("an amount Rust does not read"))
}

/// `fold_accents(text).lower()`.
fn fold(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for letter in text.chars() {
        let plain = match letter {
            'ß' | 'ẞ' => "ss",
            'ø' | 'Ø' => "o",
            'đ' | 'Đ' | 'ð' => "d",
            'ł' | 'Ł' => "l",
            'æ' | 'Æ' => "ae",
            'œ' | 'Œ' => "oe",
            'þ' => "th",
            _ => {
                let before = out.len();
                out.extend(letter.nfkd().filter(|part| canonical_combining_class(*part) == 0));
                if out.len() == before {
                    out.push(letter);
                }
                continue;
            }
        };
        out.push_str(plain);
    }
    out.to_lowercase()
}

/// `normalize_text`. Which marks belong to a word is certain only in the scripts named here.
fn normal(text: &str) -> Result<String, Stop> {
    let folded = fold(text);
    let known = |letter: char| {
        letter.is_ascii()
            || !letter.is_alphanumeric()
            || matches!(u32::from(letter), 0xAA..=0x52F | 0x1100..=0x11FF | 0x3041..=0x30FF | 0x4E00..=0x9FFF)
    };
    if !folded.chars().all(known) {
        return Err(Stop::Forward("a script whose words Rust may cut in another way"));
    }
    let words = folded.split(|letter: char| !letter.is_alphanumeric() && letter != '_').filter(|word| !word.is_empty());
    Ok(words.collect::<Vec<_>>().join(" "))
}

/// `normalize_unit`: what the unit measures, nothing for one that is not known.
fn measures(unit: &str) -> Option<&'static str> {
    let space = |letter: char| letter.is_whitespace() || matches!(letter, '\x1c'..='\x1f' | '.' | '-' | '/');
    let key: String = fold(unit).chars().filter(|letter| !space(*letter)).collect();
    Some(match key.as_str() {
        "mm" | "cm" | "dm" | "m" | "km" | "lm" | "lfm" | "rm" | "in" | "inch" | "ft" | "foot" | "feet" | "yd"
        | "yard" | "mi" | "mile" => "length",
        "m2" | "sqm" | "qm" | "quadratmeter" | "ha" | "are" | "sf" | "sqft" | "ft2" | "yd2" | "sqyd" => "area",
        "m3" | "cbm" | "kubikmeter" | "cum" | "cf" | "cuft" | "ft3" | "yd3" | "cuyd" | "l" | "liter" | "litre"
        | "gal" | "gallon" => "volume",
        "kg" | "g" | "mg" | "t" | "to" | "ton" | "tonne" | "lb" | "lbs" | "pound" | "oz" | "cwt" => "mass",
        "pcs" | "pc" | "pce" | "piece" | "stk" | "stuck" | "st" | "ea" | "each" | "nr" | "no" | "un" | "u" | "pz"
        | "stuk" | "шт" => "count",
        "h" | "hr" | "hour" | "std" | "stunde" | "day" | "tag" | "jour" => "time",
        "ls" | "lumpsum" | "psch" | "pauschal" | "forfait" | "global" => "sum",
        _ => return None,
    })
}

fn judge_source(line: &Line, found: &mut Tally) {
    let broken = py_strip(&line.source_description).is_empty().then(|| {
        let message = format!(
            "Line {} was submitted with no description, so nothing could be matched against the cost base.",
            line.line_no
        );
        let advice = "Remove the empty row from the pasted bill, or type the scope it stands for.";
        (message, advice.to_owned(), json!({ "line_no": line.line_no, "source_ref": line.source_ref }))
    });
    found.tell("source_description_present", Severity::Error, "completeness", broken);

    let broken = py_strip(&line.source_unit).is_empty().then(|| {
        let message = format!(
            "{} carries no unit, so the match could not be checked against \
             the unit of the cost item it was priced from.",
            line.label()
        );
        let advice = "Add the unit from the subcontractor's bill so the dimension check can run.";
        (message, advice.to_owned(), json!({ "line_no": line.line_no }))
    });
    found.tell("source_unit_present", Severity::Warning, "completeness", broken);
}

fn judge_adopted(line: &Line, found: &mut Tally) -> Result<(), Stop> {
    let (code, unit) = (line.code(), line.unit.as_deref().unwrap_or_default());
    let apart = matches!((measures(&line.source_unit), measures(unit)), (Some(a), Some(b)) if a != b);
    let broken = apart.then(|| {
        let message = format!(
            "{} is measured in '{}' but was priced from cost item '{code}' quoted per '{unit}'. Those are different \
             physical quantities, so the money on this line is wrong by whatever the two units differ by.",
            line.label(),
            line.source_unit
        );
        let advice = "Override onto an item quoted in the line's own unit, or restate the quantity in the item's unit.";
        let context = json!({
            "source_unit": line.source_unit,
            "adopted_unit": unit,
            "adopted_code": code,
            "decision_state": line.decision_state,
        });
        (message, advice.to_owned(), context)
    });
    found.tell("unit_dimension_matches", Severity::Error, "consistency", broken);

    let priced = line.rate.as_deref().map(number).transpose()?.is_some_and(|rate| rate.is_positive());
    let broken = (!priced).then(|| {
        let message = format!(
            "{} was priced from cost item '{code}', which carries {}. \
             The line reads as resolved but contributes nothing to the bill.",
            line.label(),
            if line.rate.is_none() { "no unit rate at all" } else { "a unit rate of zero" }
        );
        let advice = "Pick a priced item from the alternatives, or set the rate on the cost item first.";
        let currency = line.currency.as_deref().unwrap_or_default();
        (message, advice.to_owned(), json!({ "adopted_code": code, "rate": line.rate, "currency": currency }))
    });
    found.tell("rate_present", Severity::Error, "completeness", broken);
    Ok(())
}

fn judge_confirmed(line: &Line, found: &mut Tally) -> Result<(), Stop> {
    let score = line.confidence_then.as_deref().unwrap_or(&line.confidence);
    let broken = number(score)?.compare(FLOOR)?.is_lt().then(|| {
        let message = format!(
            "{} was confirmed as it stands at a confidence of {score}, below \
             the {FLOOR} floor at which the matcher stops claiming a match at all.",
            line.label()
        );
        let advice = "Search the base for the right item and override, or reject the line so it is not priced.";
        (message, advice.to_owned(), json!({ "confidence": score, "floor": FLOOR }))
    });
    found.tell("confidence_above_floor", Severity::Warning, "quality", broken);

    if line.tie {
        let message = format!(
            "{} had two cost items scoring identically. The one that was confirmed \
             won on input order alone, so the choice between them has not actually been made.",
            line.label()
        );
        let advice = "Compare the tied alternatives and override onto the intended one, even if it is the same item.";
        let context = json!({
            "confidence": line.confidence,
            "alternative_count": line.others,
            "suggested_code": line.suggested_code,
        });
        let broken = Some((message, advice.to_owned(), context));
        found.tell("tie_resolved_by_reviewer", Severity::Warning, "quality", broken);
    }
    Ok(())
}

fn judge(line: &Line, found: &mut Tally) -> Result<(), Stop> {
    found.element = Some(line.id.0.clone());
    judge_source(line, found);
    if line.adopts() {
        judge_adopted(line, found)?;
    }
    if !line.waits() {
        let state = &line.decision_state;
        let broken = line.decided_by.is_none().then(|| {
            let message = format!(
                "{} is recorded as '{state}' but carries no reviewer. A machine \
                 suggestion that reached that state without a person behind it must not be priced.",
                line.label()
            );
            let advice = "Re-open the line and let a reviewer rule on it so the decision is attributable.";
            (message, advice.to_owned(), json!({ "decision_state": state }))
        });
        found.tell("decision_has_reviewer", Severity::Error, "structure", broken);
    }
    if line.decision_state == "confirmed" {
        judge_confirmed(line, found)?;
    }
    let counted = line.quantity.as_deref().map(number).transpose()?.is_some_and(|quantity| quantity.is_positive());
    let broken = (!counted).then(|| {
        let message = format!(
            "{} has no quantity, so whatever rate is adopted for it contributes nothing to the bill total.",
            line.label()
        );
        let advice = "Carry the quantity across from the subcontractor's bill, or drop the line.";
        (message, advice.to_owned(), json!({ "quantity": line.quantity }))
    });
    found.tell("quantity_present", Severity::Info, "completeness", broken);
    Ok(())
}

fn one_currency(lines: &[Line]) -> Broken {
    let adopted = || lines.iter().filter(|line| line.adopts());
    let named = adopted().filter_map(|line| line.currency.as_deref()).filter(|currency| !currency.is_empty());
    let currencies: BTreeSet<String> = named.map(|currency| py_strip(currency).to_uppercase()).collect();
    (currencies.len() > 1).then(|| {
        let codes: Vec<&str> = currencies.iter().map(String::as_str).collect();
        let message = format!(
            "This run has adopted rates in {} currencies ({}). Totalling the matched bill would add unlike units.",
            codes.len(),
            codes.join(", ")
        );
        let advice = "Match the whole bill against one regional base, or convert before the rates reach the bill.";
        (message, advice.to_owned(), json!({ "currencies": codes, "decided_count": adopted().count() }))
    })
}

fn priced_alike(lines: &[Line]) -> Result<Broken, Stop> {
    let mut groups: BTreeMap<String, (BTreeSet<&str>, Vec<i32>)> = BTreeMap::new();
    for line in lines.iter().filter(|line| line.adopts()) {
        let text = normal(&line.source_description)?;
        if !text.is_empty() {
            let (items, numbers) = groups.entry(text).or_default();
            items.insert(line.cost_item_id.as_deref().unwrap_or(line.code()));
            numbers.push(line.line_no);
        }
    }
    groups.retain(|_, (items, _)| items.len() > 1);
    Ok((!groups.is_empty()).then(|| {
        let message = format!(
            "{} description(s) appear more than once in this run and were priced from \
             different cost items. The same scope is carrying two different rates.",
            groups.len()
        );
        let examples: Vec<_> = groups
            .iter()
            .take(8)
            .map(|(text, (_, numbers))| json!({ "description": text, "line_numbers": numbers }))
            .collect();
        let advice = "Open the repeated lines together and settle on one cost item for them.";
        (message, advice.to_owned(), json!({ "conflict_count": groups.len(), "examples": examples }))
    }))
}

fn queue_cleared(lines: &[Line]) -> Broken {
    let waiting: Vec<i32> = lines.iter().filter(|line| line.waits()).map(|line| line.line_no).collect();
    (!waiting.is_empty()).then(|| {
        let message = format!(
            "{} of {} line(s) in this run are still waiting for a reviewer. \
             Nothing is applied until a person rules on them.",
            waiting.len(),
            lines.len()
        );
        let advice = "Work the needs-review queue, then confirm, override or reject each remaining line.";
        let context = json!({
            "pending": waiting.len(),
            "total": lines.len(),
            "rejected": lines.iter().filter(|line| line.decision_state == "rejected").count(),
            "pending_line_numbers": waiting[..waiting.len().min(16)],
        });
        (message, advice.to_owned(), context)
    })
}

/// The rules over the batch, then those over each of its lines.
fn judge_run<'a>(id: &'a str, lines: &[Line]) -> Result<Report<'a>, Stop> {
    let mut found = Tally::new("cost_match");
    found.tell("currency_consistent", Severity::Error, "consistency", one_currency(lines));
    if !lines.is_empty() {
        found.tell("duplicate_lines_agree", Severity::Warning, "consistency", priced_alike(lines)?);
        found.element = Some(id.to_owned());
        found.tell("review_queue_cleared", Severity::Warning, "completeness", queue_cleared(lines));
    }
    for line in lines {
        judge(line, &mut found)?;
    }
    found.report("cost_match_run", id)
}

fn done(change: Change, report: &Report<'_>) -> Result<Written, Stop> {
    let reply = Reply::json(report)?;
    Ok(change.done(reply, History::Silent("a check saves nothing"), Events::Silent("a check saves nothing")))
}

pub async fn run(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let id = ctx.id("run_id")?;
    super::open(&ctx, &user, "SELECT project_id FROM oe_cost_match_run WHERE id = $1", id).await?;
    ctx.state.runs_as_shipped("cost_match")?;
    let lines: Vec<Line> = sqlx::query_as(lines!("WHERE t.run_id = $1 ORDER BY t.line_no, t.id"))
        .bind(id)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    done(change, &judge_run(id, &lines)?)
}

pub async fn result(ctx: Ctx, user: Principal, change: Change) -> Result<Written, Stop> {
    let id = ctx.id("result_id")?;
    super::open(&ctx, &user, "SELECT project_id FROM oe_cost_match_result WHERE id = $1", id).await?;
    ctx.state.runs_as_shipped("cost_match")?;
    let line: Line = sqlx::query_as(lines!("WHERE t.id = $1")).bind(id).fetch_one(&ctx.pool).await.map_err(failed)?;
    let mut found = Tally::new("cost_match");
    judge(&line, &mut found)?;
    done(change, &found.report("cost_match_result", &line.id.0)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn texts_that_say_the_same() {
        assert_eq!(normal(" Béton  C30/37 [*+] straße").unwrap(), "beton c30 37 strasse");
        assert_eq!(normal("Бетон, Ось_1").unwrap(), "бетон ось_1");
        assert!(normal("คอนกรีต").is_err());
    }

    #[test]
    fn what_units_measure() {
        for (unit, of) in
            [("m²", Some("area")), ("SQ M", Some("area")), ("cu.yd", Some("volume")), ("Stück", Some("count"))]
        {
            assert_eq!(measures(unit), of, "{unit}");
        }
        assert_eq!((measures("Шт."), measures("sack"), measures("")), (Some("count"), None, None));
    }
}
