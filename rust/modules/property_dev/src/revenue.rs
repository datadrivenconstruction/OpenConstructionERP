//! What the buyers of a development pay: the board of the sale by status, and the revenue with the
//! deposits, in the currency of the development.
//!
//! An amount in a currency without a rate is in no total. It is named beside it.

use std::collections::{BTreeMap, BTreeSet};

use oe_core::{
    Access, Ctx, Module, Money, Outcome, Principal, Reply, State, Stop,
    stored::{Id, failed},
    text::py_strip,
};
use rust_decimal::Decimal;
use serde::Serialize;
use serde_json::Value;
use sqlx::FromRow;

use crate::{READ, allowed, fetch, of, record, screens::InOrder, under};

include!(concat!(env!("OUT_DIR"), "/minor_units.rs"));

const SETTING: &str = "SELECT d.currency, p.currency AS project_currency, p.fx_rates::text AS rates, \
     (SELECT count(*) FROM oe_property_dev_warranty_claim w JOIN oe_property_dev_plot l ON l.id = w.plot_id \
       WHERE l.development_id = d.id AND w.status IN ('raised', 'under_review', 'accepted')) AS open_claims, \
     (SELECT count(*) FROM oe_property_dev_snag s JOIN oe_property_dev_handover h ON h.id = s.handover_id \
       JOIN oe_property_dev_plot l ON l.id = h.plot_id \
       WHERE l.development_id = d.id AND s.status IN ('open', 'in_progress')) AS open_snags \
     FROM oe_property_dev_development d LEFT JOIN oe_projects_project p ON p.id = d.project_id WHERE d.id = $1";
const BUYERS: &str = "SELECT b.id AS buyer_id, b.full_name, b.email, b.plot_id, l.plot_number, b.status, \
     b.contract_value, b.currency, b.contract_signed_at, b.freeze_deadline, b.deposit_amount, b.deposit_forfeited, \
     l.status AS plot_status FROM oe_property_dev_buyer b LEFT JOIN oe_property_dev_plot l ON l.id = b.plot_id \
     WHERE b.development_id = $1 ORDER BY b.status, b.created_at, b.id";
const STATUSES: [&str; 5] = ["lead", "reserved", "contracted", "completed", "cancelled"];

pub fn declare(module: Module) -> Module {
    let read: Access = record(READ);
    module.get("sales_kanban", "/api/v1/property-dev/developments/{dev_id}/sales-kanban", read, State::On, kanban).get(
        "development_pnl",
        "/api/v1/property-dev/developments/{dev_id}/pnl",
        read,
        State::On,
        pnl,
    )
}

#[derive(FromRow)]
struct Setting {
    currency: String,
    project_currency: Option<String>,
    rates: Option<String>,
    open_claims: i64,
    open_snags: i64,
}

#[derive(FromRow, Serialize)]
struct Buyer {
    buyer_id: Id,
    full_name: String,
    email: String,
    plot_id: Option<Id>,
    plot_number: Option<String>,
    status: String,
    contract_value: Money,
    currency: String,
    contract_signed_at: Option<String>,
    freeze_deadline: Option<String>,
    #[serde(skip)]
    deposit_amount: Money,
    #[serde(skip)]
    deposit_forfeited: Money,
    #[serde(skip)]
    plot_status: Option<String>,
}

fn code(currency: &str) -> String {
    py_strip(currency).to_uppercase()
}

type Sums = BTreeMap<String, Decimal>;

/// A zero makes no entry, so that no currency is named that nobody pays in.
fn add(sums: &mut Sums, currency: &str, amount: Money) {
    if !amount.0.is_zero() {
        *sums.entry(currency.to_owned()).or_default() += amount.0;
    }
}

fn mixed<'a>(codes: impl IntoIterator<Item = &'a String>) -> bool {
    codes.into_iter().filter(|code| !code.is_empty()).collect::<BTreeSet<_>>().len() > 1
}

/// Each amount with the decimals of its own currency.
fn written(sums: &Sums) -> InOrder<Money> {
    InOrder(sums.iter().map(|(code, sum)| (code.clone(), Money(*sum).round(listed(code)))).collect())
}

/// A rate as it is stored: a text or a number, `None` when there is none.
fn rate(stored: Option<&Value>) -> Result<Option<Decimal>, Stop> {
    const ODD: Stop = Stop::Forward("an exchange rate of another shape");
    let text = match stored {
        None | Some(Value::Null) => return Ok(None),
        Some(Value::String(text)) => text.clone(),
        Some(Value::Number(number)) => number.to_string(),
        Some(_) => return Err(ODD),
    };
    if text.is_empty() || !text.bytes().all(|byte| byte.is_ascii_digit() || byte == b'.') {
        return Err(ODD);
    }
    Decimal::from_str_exact(&text).map(Some).map_err(|_| ODD)
}

/// The currency the totals are in, and what one unit of another is worth in it.
#[derive(Debug, Default)]
struct Base {
    code: String,
    rates: BTreeMap<String, Decimal>,
}

impl Base {
    /// The currency of the development, else of its project, else the one all buyers pay in.
    fn new(setting: &Setting, seen: &[String]) -> Result<Self, Stop> {
        const ODD: Stop = Stop::Forward("exchange rates of another shape");
        let mut rates = BTreeMap::new();
        if let Some(Value::Array(entries)) =
            setting.rates.as_deref().map(serde_json::from_str).transpose().map_err(|_| ODD)?
        {
            for entry in entries.iter().filter_map(Value::as_object) {
                let code = match entry.get("code") {
                    None | Some(Value::Null) => continue,
                    Some(Value::String(text)) => code(text),
                    Some(_) => return Err(ODD),
                };
                if let Some(rate) = rate(entry.get("rate"))?.filter(|rate| !rate.is_zero() && !code.is_empty()) {
                    rates.insert(code, rate);
                }
            }
        }
        let mut base = code(&setting.currency);
        if base.is_empty() {
            base = code(setting.project_currency.as_deref().unwrap_or_default());
        }
        if base.is_empty() && !mixed(seen) {
            base = seen.iter().find(|code| !code.is_empty()).cloned().unwrap_or_default();
        }
        Ok(Self { code: base, rates })
    }

    /// The total in this currency and what has no rate into it.
    fn fold(&self, sums: &Sums) -> Result<(Decimal, Sums), Stop> {
        const LARGE: Stop = Stop::Forward("amounts beyond the exact range");
        let (mut total, mut left) = (Decimal::ZERO, Sums::new());
        for (code, sum) in sums {
            let share = if code.is_empty() || *code == self.code {
                *sum
            } else if let Some(rate) = self.rates.get(code).filter(|_| !self.code.is_empty()) {
                sum.checked_mul(*rate).ok_or(LARGE)?
            } else {
                left.insert(code.clone(), *sum);
                continue;
            };
            total = total.checked_add(share).ok_or(LARGE)?;
        }
        Ok((total, left))
    }

    /// The smallest step of the currency, but never finer than the columns keep.
    fn round(&self, amount: Decimal) -> Money {
        Money(amount).round(listed(&self.code).min(2))
    }
}

async fn read(ctx: &Ctx, user: &Principal, id: &str) -> Result<(Setting, Vec<Buyer>, Vec<String>, Base), Stop> {
    allowed(ctx, user, of::DEVELOPMENT, id).await?;
    let setting: Setting = fetch(ctx, SETTING, id).await?;
    let buyers: Vec<Buyer> = under(ctx, BUYERS, id).await?;
    let codes: Vec<String> = buyers.iter().map(|buyer| code(&buyer.currency)).collect();
    let base = Base::new(&setting, &codes)?;
    Ok((setting, buyers, codes, base))
}

#[derive(Serialize)]
struct Column {
    status: String,
    buyers: Vec<Buyer>,
    count: usize,
    total_value: Money,
    mixed_currency: bool,
    total_by_currency: InOrder<Money>,
    unconverted_by_currency: InOrder<Money>,
}

#[derive(Serialize)]
struct Board<'a> {
    development_id: &'a str,
    currency: &'a str,
    mixed_currency: bool,
    columns: Vec<Column>,
}

async fn kanban(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("dev_id")?;
    let (_, buyers, codes, base) = read(&ctx, &user, id).await?;
    let mut columns: Vec<(String, Vec<Buyer>, Sums)> =
        STATUSES.iter().map(|status| ((*status).to_owned(), Vec::new(), Sums::new())).collect();
    for (mut buyer, code) in buyers.into_iter().zip(&codes) {
        if buyer.contract_value.0.is_zero() {
            buyer.contract_value = Money(Decimal::ZERO);
        }
        let at = columns.iter().position(|(status, _, _)| *status == buyer.status).unwrap_or_else(|| {
            columns.push((buyer.status.clone(), Vec::new(), Sums::new()));
            columns.len() - 1
        });
        add(&mut columns[at].2, code, buyer.contract_value);
        columns[at].1.push(buyer);
    }
    let columns = columns
        .into_iter()
        .map(|(status, buyers, sums)| {
            let (total, left) = base.fold(&sums)?;
            let total = Money(total).round(2);
            if total.0.abs() >= Decimal::from(10_000_000_000_000_i64) {
                return Err(Stop::Forward("a total Python refuses to write"));
            }
            Ok(Column {
                status,
                count: buyers.len(),
                buyers,
                total_value: total,
                mixed_currency: mixed(sums.keys()),
                total_by_currency: written(&sums),
                unconverted_by_currency: written(&left),
            })
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&Board { development_id: id, currency: &base.code, mixed_currency: mixed(&codes), columns })
}

#[derive(Serialize)]
struct Revenue<'a> {
    development_id: &'a str,
    currency: &'a str,
    mixed_currency: bool,
    revenue_contracted: Money,
    revenue_completed: Money,
    deposits_held: Money,
    deposits_forfeited: Money,
    plot_count_sold: usize,
    plot_count_handed_over: usize,
    avg_sale_price: Money,
    open_warranty_count: i64,
    open_snag_count: i64,
    revenue_contracted_by_currency: InOrder<Money>,
    revenue_contracted_unconverted_by_currency: InOrder<Money>,
    revenue_completed_by_currency: InOrder<Money>,
    revenue_completed_unconverted_by_currency: InOrder<Money>,
    deposits_held_by_currency: InOrder<Money>,
    deposits_held_unconverted_by_currency: InOrder<Money>,
    deposits_forfeited_by_currency: InOrder<Money>,
    deposits_forfeited_unconverted_by_currency: InOrder<Money>,
}

async fn pnl(ctx: Ctx, user: Principal) -> Outcome {
    let id = ctx.id("dev_id")?;
    let (setting, buyers, codes, base) = read(&ctx, &user, id).await?;
    let (mut contracted, mut completed, mut held, mut forfeited) = (Sums::new(), Sums::new(), Sums::new(), Sums::new());
    let (mut agreed, mut agreements) = (Sums::new(), BTreeMap::<&str, u32>::new());
    for (buyer, code) in buyers.iter().zip(&codes) {
        let status = buyer.status.as_str();
        match status {
            "contracted" => add(&mut contracted, code, buyer.contract_value),
            "completed" => add(&mut completed, code, buyer.contract_value),
            _ => {}
        }
        if matches!(status, "contracted" | "completed") && buyer.contract_value.0 > Decimal::ZERO {
            add(&mut agreed, code, buyer.contract_value);
            *agreements.entry(code).or_default() += 1;
        }
        if matches!(status, "reserved" | "contracted") {
            add(&mut held, code, buyer.deposit_amount);
        }
        add(&mut forfeited, code, buyer.deposit_forfeited);
    }
    let (contracted_total, contracted_left) = base.fold(&contracted)?;
    let (completed_total, completed_left) = base.fold(&completed)?;
    let (held_total, held_left) = base.fold(&held)?;
    let (forfeited_total, forfeited_left) = base.fold(&forfeited)?;
    let (agreed_total, agreed_left) = base.fold(&agreed)?;
    // Buyers whose money is in no total are not in the average either.
    let counted: u32 = agreements.iter().filter(|(code, _)| !agreed_left.contains_key(**code)).map(|(_, n)| n).sum();
    let average = if counted == 0 { Money(Decimal::ZERO) } else { base.round(agreed_total / Decimal::from(counted)) };
    let plots = |status: &str| buyers.iter().filter(|buyer| buyer.plot_status.as_deref() == Some(status)).count();
    Reply::json(&Revenue {
        development_id: id,
        currency: &base.code,
        mixed_currency: mixed(&codes),
        revenue_contracted: base.round(contracted_total),
        revenue_completed: base.round(completed_total),
        deposits_held: base.round(held_total),
        deposits_forfeited: base.round(forfeited_total),
        plot_count_sold: plots("sold"),
        plot_count_handed_over: plots("handed_over"),
        avg_sale_price: average,
        open_warranty_count: setting.open_claims,
        open_snag_count: setting.open_snags,
        revenue_contracted_by_currency: written(&contracted),
        revenue_contracted_unconverted_by_currency: written(&contracted_left),
        revenue_completed_by_currency: written(&completed),
        revenue_completed_unconverted_by_currency: written(&completed_left),
        deposits_held_by_currency: written(&held),
        deposits_held_unconverted_by_currency: written(&held_left),
        deposits_forfeited_by_currency: written(&forfeited),
        deposits_forfeited_unconverted_by_currency: written(&forfeited_left),
    })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn setting(own: &str, project: Option<&str>, rates: &Value) -> Setting {
        Setting {
            currency: own.to_owned(),
            project_currency: project.map(str::to_owned),
            rates: Some(rates.to_string()),
            open_claims: 0,
            open_snags: 0,
        }
    }

    #[test]
    fn the_currency_of_the_totals() {
        let seen = |codes: &[&str]| codes.iter().map(|code| (*code).to_owned()).collect::<Vec<_>>();
        let base =
            |own, project, codes: &[&str]| Base::new(&setting(own, project, &json!([])), &seen(codes)).unwrap().code;
        assert_eq!(base(" eur ", Some("USD"), &["GBP"]), "EUR");
        assert_eq!(base("", Some("usd"), &["GBP"]), "USD");
        assert_eq!(base("", None, &["", "GBP", "GBP"]), "GBP");
        assert_eq!(base("", Some(" "), &["GBP", "EUR"]), "");
    }

    #[test]
    fn what_has_no_rate_is_left_out() {
        let rates = json!([{"code": "usd", "rate": "0.5"}, {"code": "GBP", "rate": 0}, {"rate": "x"}, 5]);
        let base = Base::new(&setting("EUR", None, &rates), &[]).unwrap();
        let sums = Sums::from([
            (String::new(), Decimal::new(100, 2)),
            ("GBP".to_owned(), Decimal::new(700, 2)),
            ("USD".to_owned(), Decimal::new(301, 2)),
        ]);
        let (total, left) = base.fold(&sums).unwrap();
        assert_eq!(base.round(total).to_string(), "2.51");
        assert_eq!(left.keys().collect::<Vec<_>>(), ["GBP"]);
        for odd in [json!([{"code": "USD", "rate": "1e3"}]), json!([{"code": 5, "rate": "1"}])] {
            assert!(Base::new(&setting("EUR", None, &odd), &[]).is_err(), "{odd}");
        }
    }

    #[test]
    fn decimals_of_each_currency() {
        let sums = Sums::from([("HUF".to_owned(), Decimal::new(25, 1)), ("KWD".to_owned(), Decimal::new(25, 1))]);
        assert_eq!(serde_json::to_string(&written(&sums)).unwrap(), r#"{"HUF":"3","KWD":"2.500"}"#);
        let dinar = Base { code: "KWD".to_owned(), rates: BTreeMap::new() };
        assert_eq!(dinar.round(Decimal::new(25, 1)).to_string(), "2.50");
    }
}
