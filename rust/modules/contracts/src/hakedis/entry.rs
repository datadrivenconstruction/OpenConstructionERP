//! What the routes of every certificate share: the languages asked for, what a person may send, the answer.

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Reply, Stop, Written, ask,
    body::{amount, decimal, flag, one_of, stripped},
    num::Num,
};
use serde_json::Value;

use super::{
    document::{Entered, Kit, Source, TaxEntry, view},
    layout::Choice,
};

pub fn asked(ctx: &Ctx) -> Result<(), Stop> {
    locale(ctx).map(drop)
}

/// The languages of the document: one, or both side by side.
pub fn locale(ctx: &Ctx) -> Result<&str, Stop> {
    Ok(ask::one_of(ctx, "locale", &["tr", "en", "tr-en"])?.unwrap_or("tr"))
}

/// Answer a write with the certificate as it is now.
pub async fn answer(ctx: &Ctx, kit: &Kit, mut change: Change, source: &Source) -> Result<Written, Stop> {
    let now = view(ctx, kit, change.db(), source, locale(ctx)?).await?;
    let history = History::Silent("Python logs nothing for an entry on a certificate");
    Ok(change.done(Reply::json(&now)?, history, Events::Silent("and publishes no event")))
}

/// An amount of at most 18 digits with at most 4 decimals. A finer one is refused, not rounded.
fn exact(sent: &Value) -> Option<Num> {
    let limit = Num::new(10u128.pow(14), 0);
    let fits = |amount: &Num| amount.places() <= 4 && amount.abs().compare(limit).is_ok_and(|order| order.is_lt());
    amount(sent).filter(fits)
}

pub struct NewLine(pub Entered);

impl Input for NewLine {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let rate = |pct: &Num| !pct.is_negative() && pct.compare(Num::HUNDRED).is_ok_and(|order| order.is_le());
        Ok(Self(Entered {
            state: fields.get("state", one_of(&["value", "not_applicable", "unset"]))?.required()?,
            amount: fields.get("amount", exact)?.optional(),
            pct: fields.get("pct", |sent| decimal(9, 4)(sent).filter(rate))?.optional(),
            note: fields.get("note", stripped(0, 2000))?.or(String::new())?,
        }))
    }
}

pub struct NewOptions(pub bool);

impl Input for NewOptions {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self(fields.get("is_final", flag)?.required()?))
    }
}

pub struct NewTaxes(pub TaxEntry);

/// `HakedisTaxChoice`
fn choice(sent: &Value) -> Option<Choice> {
    let fields = Fields::of(sent)?;
    let read = || -> Result<Choice, Stop> {
        Ok(Choice {
            state: fields.get("state", one_of(&["selected", "not_applicable", "unset"]))?.required()?,
            code: fields.get("code", stripped(0, 64))?.or(String::new())?,
            reason: fields.get("reason", stripped(0, 500))?.or(String::new())?,
        })
    };
    read().ok()
}

impl Input for NewTaxes {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let value = |sent: &Value| exact(sent).filter(|amount| !amount.is_negative());
        Ok(Self(TaxEntry {
            choices: [
                fields.get("vat_withholding", choice)?.optional(),
                fields.get("income_withholding", choice)?.optional(),
                fields.get("stamp_duty", choice)?.optional(),
            ],
            designated: fields.get("buyer_is_designated", flag)?.sent(),
            work_value: fields.get("work_value_incl_vat", value)?.sent(),
            work_note: fields.get("work_value_note", stripped(0, 500))?.sent(),
        }))
    }
}
