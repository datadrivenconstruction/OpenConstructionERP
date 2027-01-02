//! The test calculator of the authority schedules: which tier a type and amount need.

use std::collections::BTreeSet;

use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Money, Principal, Reply, Stop, Written,
    body::{list, one_of, text, whole},
    catalogues,
};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::SCHEDULE;

const SOURCES: &[&str] = &["shipped", "tenant", "pack"];
const UNREAD: &str = "Python reads a schedule written this way";

pub struct Asked {
    source: String,
    id: String,
    version: Option<i64>,
    kind: String,
    amount: Money,
    flags: Vec<String>,
}

/// A plain decimal string. Numbers and the other forms Python takes stay with it.
fn amount(value: &Value) -> Option<Money> {
    let sent = value.as_str()?;
    let digits = sent.strip_prefix('-').unwrap_or(sent);
    let (whole, part) = digits.split_once('.').unwrap_or((digits, "0"));
    let plain = |half: &str| !half.is_empty() && half.bytes().all(|byte| byte.is_ascii_digit());
    (plain(whole) && plain(part) && sent.len() <= 20).then(|| sent.parse().ok().map(Money))?
}

impl Input for Asked {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            source: fields.get("schedule_source", one_of(SOURCES))?.or("shipped".to_owned())?,
            id: fields.get("schedule_id", text(0, 64))?.required()?,
            version: fields.get("schedule_version", whole(1, i64::MAX))?.optional(),
            kind: fields.get("commitment_type", text(0, 40))?.required()?,
            amount: fields.get("amount", amount)?.required()?,
            flags: fields.get("flags", list(0, 20, |flag| flag.as_str().map(str::to_owned)))?.or(Vec::new())?,
        })
    }
}

#[derive(Deserialize)]
struct Schedule {
    currency: Option<String>,
    commitment_types: Vec<Coded>,
    tiers: Vec<Tier>,
    bands: Vec<Band>,
    #[serde(default)]
    novelty_flags: Vec<Novelty>,
}

#[derive(Deserialize)]
struct Coded {
    code: String,
}

#[derive(Deserialize)]
struct Tier {
    code: String,
    approver: Approver,
}

#[derive(Clone, Deserialize, Serialize)]
struct Approver {
    kind: String,
    #[serde(rename = "ref")]
    named: String,
}

#[derive(Deserialize)]
struct Band {
    code: String,
    commitment_type: String,
    max_amount: Option<String>,
    tier: String,
}

#[derive(Deserialize)]
struct Novelty {
    code: String,
    min_tier: String,
}

#[derive(Serialize)]
struct Needed {
    required_tier: Option<String>,
    escalate_outside: bool,
    band_code: Option<String>,
    raised_by: Vec<String>,
    currency: Option<String>,
    approver: Option<Approver>,
}

/// `required_tier` of the evaluator: the lowest tier that covers the amount, raised by novelty flags.
fn required(schedule: Schedule, asked: &Asked) -> Result<Needed, Stop> {
    if !schedule.commitment_types.iter().any(|kind| kind.code == asked.kind) {
        return Err(Stop::Forward("a commitment type the schedule does not have"));
    }
    let order = |code: &str| schedule.tiers.iter().position(|tier| tier.code == code).ok_or(Stop::Forward(UNREAD));
    // The bands of the type win over those for any type.
    let own = schedule.bands.iter().any(|band| band.commitment_type == asked.kind);
    let wanted = if own { asked.kind.as_str() } else { "*" };
    let mut bands = Vec::new();
    for band in schedule.bands.iter().filter(|band| band.commitment_type == wanted) {
        bands.push((order(&band.tier)?, band));
    }
    bands.sort_by_key(|(rank, _)| *rank);
    let mut found = None;
    for (rank, band) in bands {
        let covers = match &band.max_amount {
            None => true,
            Some(most) => Money(most.parse().map_err(|_| Stop::Forward(UNREAD))?) >= asked.amount,
        };
        if covers {
            found = Some((rank, band));
            break;
        }
    }
    let mut needed = Needed {
        required_tier: None,
        escalate_outside: true,
        band_code: None,
        raised_by: Vec::new(),
        currency: schedule.currency.clone(),
        approver: None,
    };
    let Some((rank, band)) = found else { return Ok(needed) };
    let active: BTreeSet<&str> = asked.flags.iter().map(String::as_str).chain([asked.kind.as_str()]).collect();
    let mut highest = rank;
    for flag in schedule.novelty_flags.iter().filter(|flag| active.contains(flag.code.as_str())) {
        let least = order(&flag.min_tier)?;
        if least > rank {
            needed.raised_by.push(flag.code.clone());
            highest = highest.max(least);
        }
    }
    needed.raised_by.sort();
    let tier = &schedule.tiers[highest];
    needed.required_tier = Some(tier.code.clone());
    needed.escalate_outside = false;
    needed.band_code = Some(band.code.clone());
    needed.approver = Some(tier.approver.clone());
    Ok(needed)
}

pub async fn evaluate_schedule(ctx: Ctx, _: Principal, asked: Asked, change: Change) -> Result<Written, Stop> {
    if asked.source != "shipped" {
        return Err(Stop::Forward("a catalogue that does not come with the code"));
    }
    let body = catalogues::body(&ctx, SCHEDULE, &asked.id, asked.version)?
        .ok_or(Stop::Forward("a schedule Python has to refuse"))?;
    let schedule: Schedule =
        serde_json::to_value(&*body).and_then(serde_json::from_value).map_err(|_| Stop::Forward(UNREAD))?;
    let reply = Reply::json(&required(schedule, &asked)?)?;
    let history = History::Silent("a question keeps no history");
    Ok(change.done(reply, history, Events::Silent("nor does it publish an event")))
}
