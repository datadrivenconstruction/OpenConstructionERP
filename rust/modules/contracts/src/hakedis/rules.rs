//! What has to be right before a certificate may be certified: `hakedis_rules.py`.

use std::collections::HashMap;

use oe_core::{
    Ctx, Severity, Stop, Texts,
    num::{Num, Plain},
    stored::failed,
};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use sqlx::PgConnection;

use super::{
    calc::{Status, SummaryLine, totals},
    document::{Document, Source, previous_line},
    print::Printer,
};

const SET: &str = "hakedis";
const OTHERS: Stop = Stop::Forward("a rule set with other rules than are written here");
/// What two amounts may differ by.
const EPSILON: Num = Num::new(5, 3);

#[derive(Deserialize)]
struct Rule {
    rule_id: String,
    name: String,
    severity: Severity,
    enabled: bool,
}

#[derive(Debug, Serialize)]
pub struct Finding {
    rule_id: String,
    rule_name: String,
    severity: Severity,
    message: String,
    element_ref: String,
    suggestion: String,
    details: Map<String, Value>,
    engine_error: bool,
}

impl Finding {
    /// Whether it stands in the way of certifying.
    #[must_use]
    pub fn blocks(&self) -> bool {
        self.severity == Severity::Error
    }
}

/// One thing that is wrong: the end of its text key, what it is about and the values in the text.
struct Fail {
    key: &'static str,
    element: Option<String>,
    mild: bool,
    values: Vec<(&'static str, String)>,
}

fn fail(key: &'static str, values: Vec<(&'static str, String)>) -> Fail {
    Fail { key, element: None, mild: false, values }
}

struct Judge<'a> {
    rules: &'a [Rule],
    asked: usize,
    texts: Texts,
    document: &'a str,
    found: Vec<Finding>,
}

impl Judge<'_> {
    fn check(&mut self, id: &str, fails: Vec<Fail>) -> Result<(), Stop> {
        let rule = self.rules.get(self.asked).filter(|rule| rule.enabled && rule.rule_id == id).ok_or(OTHERS)?;
        self.asked += 1;
        for fail in fails {
            let values: Vec<(&str, &str)> = fail.values.iter().map(|(name, value)| (*name, value.as_str())).collect();
            self.found.push(Finding {
                rule_id: rule.rule_id.clone(),
                rule_name: rule.name.clone(),
                severity: if fail.mild { Severity::Warning } else { rule.severity },
                message: self.texts.say(&format!("{id}.{}", fail.key), &values)?,
                element_ref: fail.element.unwrap_or_else(|| self.document.to_owned()),
                suggestion: self.texts.say(&format!("{id}.suggestion"), &[])?,
                details: fail.values.into_iter().map(|(name, value)| (name.to_owned(), value.into())).collect(),
                engine_error: false,
            });
        }
        Ok(())
    }
}

fn differs(a: Num, b: Num) -> Result<bool, Stop> {
    Ok(a.minus(b)?.abs().compare(EPSILON)?.is_gt())
}

fn exceeds(a: Num, b: Num) -> Result<bool, Stop> {
    Ok(a.minus(b)?.compare(EPSILON)?.is_gt())
}

/// A percent without the zeros at its end.
fn percent(value: Num) -> String {
    let text = Plain(value).to_string();
    if text.contains('.') { text.trim_end_matches('0').trim_end_matches('.').to_owned() } else { text }
}

/// What the certificates before this one recovered of the advance.
async fn recovered(db: &mut PgConnection, source: &Source) -> Result<Num, Stop> {
    if source.prior.is_empty() {
        return Ok(Num::ZERO);
    }
    let prior: Vec<&str> = source.prior.iter().map(|prior| prior.id.as_str()).collect();
    let amounts: Vec<Num> = sqlx::query_scalar(
        "SELECT amount::text FROM oe_contracts_certificate_line \
          WHERE source_kind = $1 AND source_id = ANY($2) AND line_key = 'advance_recovery' AND frozen \
            AND calc_status = 'value' AND amount IS NOT NULL",
    )
    .bind(source.kind)
    .bind(prior)
    .fetch_all(db)
    .await
    .map_err(failed)?;
    amounts.into_iter().try_fold(Num::ZERO, Num::plus)
}

/// The findings of the rule set, in the order of its rules. What passes is not told.
#[allow(clippy::too_many_lines)]
pub async fn findings(
    ctx: &Ctx,
    db: &mut PgConnection,
    source: &Source,
    document: &Document,
    printer: &Printer<'_>,
) -> Result<Vec<Finding>, Stop> {
    ctx.state.runs_as_shipped(SET)?;
    let rules = ctx.registry::<HashMap<String, Vec<Rule>>>("tables/validation_rules.json")?;
    let mut judge = Judge {
        rules: rules.get(SET).ok_or(OTHERS)?,
        asked: 0,
        texts: ctx.texts("modules/contracts/messages")?,
        document: &source.id,
        found: Vec::new(),
    };
    let money = |amount: Num| ctx.amounts()?.say(amount, &source.currency, None);
    let certificate = &document.certificate;
    let (summary, rows) = (&certificate.summary, &certificate.rows);
    let value = |key: &str| certificate.line(key).and_then(SummaryLine::value);
    let held = |line: &&SummaryLine| line.status == Status::Held;
    let last = source.prior.last().map_or("", |last| last.reference.as_str());
    let previous = previous_line(&document.settings.layout).and_then(|line| certificate.line(&line.key));
    let sums = totals(rows)?;
    let language = if ctx.language.to_lowercase().starts_with("tr") { "tr" } else { "en" };

    let mut fails = Vec::new();
    for line in summary.iter().filter(held) {
        const ELSEWHERE: [&str; 6] = [
            "previous_unknown",
            "previous_not_certified",
            "taxes_stale",
            "taxes_outdated",
            "operand_held",
            "base_held",
        ];
        let (reason, params) = line.reason();
        if ELSEWHERE.contains(&reason) {
            continue;
        }
        let name = printer.words.label(&format!("line.{}", line.key), language);
        let name = if line.letter.is_empty() { name } else { format!("{}. {name}", line.letter) };
        let values = vec![("line", name), ("reason", printer.reason(reason, &params, language)?)];
        fails.push(Fail { element: Some(line.key.clone()), ..fail("fail", values) });
    }
    judge.check("hakedis.lines_complete", fails)?;

    let unknown = previous.filter(held).map(|line| match line.reason().0 {
        "previous_not_certified" => fail("not_certified", vec![("reference", last.to_owned())]),
        _ => fail("fail", Vec::new()),
    });
    judge.check("hakedis.previous_unknown", unknown.into_iter().collect())?;

    let mut fails = Vec::new();
    let before = document.before.clone().unwrap_or_default();
    for (key, carried, certified) in [
        ("fail", previous.and_then(SummaryLine::value), before.total),
        ("work_fail", Some(sums.previous_amount), before.work),
    ] {
        if let (Some(carried), Some(certified)) = (carried, certified)
            && differs(carried, certified)?
        {
            let values =
                vec![("reference", last.to_owned()), ("carried", money(carried)?), ("certified", money(certified)?)];
            fails.push(fail(key, values));
        }
    }
    judge.check("hakedis.previous_matches_last_certified", fails)?;

    let mut fails = Vec::new();
    if let Some(contract) = source.contract_value.filter(|value| value.is_positive()) {
        let cumulative = sums.cumulative_amount;
        if exceeds(cumulative, contract)? {
            let over = money(cumulative.minus(contract)?)?;
            let values = vec![("cumulative", money(cumulative)?), ("contract", money(contract)?), ("over", over)];
            fails.push(fail("fail", values));
        }
    }
    judge.check("hakedis.cumulative_exceeds_contract", fails)?;

    let mut fails = Vec::new();
    let weights: Vec<Num> = rows.iter().filter_map(|row| row.line.weight_pct).collect();
    if certificate.input.flavour == "lump_sum" && !weights.is_empty() {
        let total = weights.into_iter().try_fold(Num::ZERO, Num::plus)?;
        if total.minus(Num::HUNDRED)?.abs().compare(Num::new(1, 2))?.is_gt() {
            fails.push(fail("fail", vec![("total", percent(total))]));
        }
    }
    judge.check("hakedis.weights_sum", fails)?;

    let (mut back, mut apart) = (Vec::new(), Vec::new());
    for row in rows {
        let index = row.index.to_string();
        let named = [&row.line.code, &row.line.description, &index];
        let name = named.into_iter().find(|name| !name.is_empty()).cloned().unwrap_or_default();
        let figures = [row.period_quantity, row.period_pct, row.period_amount];
        if figures.into_iter().flatten().any(Num::is_negative) {
            back.push(Fail { element: Some(index.clone()), ..fail("fail", vec![("line", name.clone())]) });
        }
        if let (Some(computed), Some(stated)) = (row.computed_cumulative_amount, row.cumulative_amount)
            && differs(computed, stated)?
        {
            let values = vec![("line", name), ("stated", money(stated)?), ("computed", money(computed)?)];
            apart.push(Fail { element: Some(index), ..fail("fail", values) });
        }
    }
    judge.check("hakedis.percent_regressed", back)?;
    judge.check("hakedis.work_value_differs", apart)?;

    let mut fails = Vec::new();
    let total = recovered(db, source).await?.plus(value("advance_recovery").unwrap_or(Num::ZERO))?;
    if exceeds(total, Num::ZERO)? {
        match document.settings.advance_amount {
            None => fails.push(Fail { mild: true, ..fail("unknown", vec![("recovered", money(total)?)]) }),
            Some(advance) if exceeds(total, advance)? => {
                fails.push(fail("fail", vec![("recovered", money(total)?), ("advance", money(advance)?)]));
            }
            Some(_) => {}
        }
    }
    judge.check("hakedis.advance_recovery_exceeds_advance", fails)?;

    let mut fails = Vec::new();
    if let (Some(line), Some(amount), Some(stored)) =
        (certificate.line("retention"), value("retention"), source.stored_retention)
        && differs(amount, stored)?
    {
        let rate = Num::read(line.basis.get("rate_pct")).ok().flatten().unwrap_or(Num::ZERO);
        let values = vec![("certificate", money(amount)?), ("stored", money(stored)?), ("percent", percent(rate))];
        fails.push(fail("fail", values));
    }
    judge.check("hakedis.retention_matches_config", fails)?;

    let mut fails = Vec::new();
    if let Some(payable) = value("payable").filter(|payable| payable.is_negative()) {
        fails.push(fail("fail", vec![("payable", money(payable)?)]));
    }
    judge.check("hakedis.net_payable_negative", fails)?;

    let taxes = &document.taxes;
    let old = |line: &SummaryLine| matches!(line.reason().0, "taxes_stale" | "taxes_outdated");
    let stale = taxes.stale || summary.iter().any(old);
    judge.check("hakedis.taxes_stale", stale.then(|| fail("fail", Vec::new())).into_iter().collect())?;

    let taxed = document.settings.layout.iter().any(|line| line.op == "tax");
    let open = taxed && taxes.stored && !taxes.stale && taxes.status != "confirmed";
    judge.check("hakedis.taxes_confirmed", open.then(|| fail("fail", Vec::new())).into_iter().collect())?;

    let mut fails = Vec::new();
    let withheld =
        taxes.choices.iter().any(|(kind, choice)| kind == "income_withholding" && choice.state == "selected");
    if let (true, Some(start), Some(end)) = (withheld, source.contract_start, source.contract_end)
        && start.year() == end.year()
    {
        fails.push(fail("fail", vec![("start", start.to_string()), ("end", end.to_string())]));
    }
    judge.check("hakedis.income_withholding_single_year", fails)?;

    if judge.asked == judge.rules.len() { Ok(judge.found) } else { Err(OTHERS) }
}
