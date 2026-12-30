//! A back-charge is changed and split between parties, with the rules of the module.

use http::StatusCode;
use oe_core::{
    Change, Ctx, Events, Fields, History, Input, Principal, Refusal, Reply, Stop, Update, Written,
    body::{amount, decimal, id, list, one_of, text},
    new_id,
    num::Num,
    stored::{Id, failed},
    text::py_strip,
};
use serde_json::Value;

use crate::{
    Apportionment, BackCharge, SHARES, Share, back_charges,
    rules::{Charge, RULES, Share as Part, Subject},
};

const SILENT: (History, Events) =
    (History::Silent("Python writes no history for this change"), Events::Silent("nor does it publish an event"));
const STATUSES: [&str; 5] = ["proposed", "agreed", "disputed", "recovered", "waived"];
const CLOSED: [&str; 2] = ["recovered", "waived"];
/// By how much the shares may miss the whole.
const SLACK: Num = Num::new(1, 4);

/// `FiniteDecimal`: every digit is kept.
fn money(value: &Value) -> Option<Num> {
    let limit = Num::new(10u128.pow(22), 0);
    amount(value).filter(|amount| amount.abs().compare(limit).is_ok_and(std::cmp::Ordering::is_lt))
}

fn stored(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("a stored amount that is no number"))
}

/// What of the gross amount is charged, no less than nothing and no more than all.
fn chargeable(gross: Num, part: Num) -> Result<Num, Stop> {
    let part = if part.is_negative() {
        Num::ZERO
    } else if part.compare(Num::ONE)?.is_gt() {
        Num::ONE
    } else {
        part
    };
    gross.times(part)?.round(2)
}

/// The charge, locked. A user who may not see the project does not get here.
async fn opened(ctx: &Ctx, change: &mut Change) -> Result<BackCharge, Stop> {
    let row: Option<BackCharge> = sqlx::query_as(back_charges!("AND s.id = $2 FOR UPDATE"))
        .bind(ctx.project()?)
        .bind(ctx.id("back_charge_id")?)
        .fetch_optional(change.db())
        .await
        .map_err(failed)?;
    let mut row = row.ok_or_else(|| Stop::from(Refusal::new(StatusCode::NOT_FOUND, "Back-charge not found")))?;
    row.read_band()?;
    Ok(row)
}

fn charge(row: &BackCharge) -> Result<Charge, Stop> {
    Ok(Charge {
        id: row.id.0.clone(),
        party: row.responsible_party.clone(),
        gross: stored(&row.gross_amount)?,
        part: stored(&row.chargeable_pct)?,
        recovered: stored(&row.recovered_amount)?,
        currency: row.currency.clone(),
        status: row.status.clone(),
        previous: Some(row.status.clone()),
    })
}

// ── A change ──

pub struct ChargePatch {
    responsible_party: Option<String>,
    description: Option<String>,
    basis: Option<String>,
    gross_amount: Option<Num>,
    chargeable_pct: Option<Num>,
    status: Option<String>,
    recovered_amount: Option<Num>,
}

/// A value for a column that takes no null. Python fails on one, so the request is left to it.
fn given<T>(fields: &Fields, name: &str, read: impl FnOnce(&Value) -> Option<T>) -> Result<Option<T>, Stop> {
    match fields.get(name, read)?.sent() {
        Some(None) => Err(Stop::Forward("a null for a column that takes none")),
        sent => Ok(sent.flatten()),
    }
}

impl Input for ChargePatch {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        for link in ["subcontractor_id", "contact_id"] {
            if fields.get(link, id)?.sent().is_some() {
                return Err(Stop::Forward("a link to a party, which Python looks up"));
            }
        }
        Ok(Self {
            responsible_party: given(fields, "responsible_party", text(0, 255))?,
            description: given(fields, "description", text(0, usize::MAX))?,
            basis: given(fields, "basis", text(0, 120))?,
            gross_amount: given(fields, "gross_amount", money)?,
            chargeable_pct: given(fields, "chargeable_pct", decimal(6, 4))?,
            status: given(fields, "status", one_of(&STATUSES))?,
            recovered_amount: given(fields, "recovered_amount", money)?,
        })
    }
}

pub async fn update_back_charge(
    ctx: Ctx,
    _: Principal,
    patch: ChargePatch,
    mut change: Change,
) -> Result<Written, Stop> {
    let mut row = opened(&ctx, &mut change).await?;
    let shares: Vec<Share> =
        sqlx::query_as(SHARES).bind(ctx.project()?).bind(&row.id.0).fetch_all(change.db()).await.map_err(failed)?;
    let part = |share: Share| -> Result<Part, Stop> {
        Ok(Part {
            id: share.id.0,
            party: share.party,
            part: stored(&share.share_pct)?,
            amount: stored(&share.share_amount)?,
            currency: share.currency,
        })
    };
    let before = Subject { charge: charge(&row)?, shares: shares.into_iter().map(part).collect::<Result<_, Stop>>()? };
    let mut after = before.clone();
    let new = &mut after.charge;
    if let Some(party) = &patch.responsible_party {
        new.party.clone_from(party);
    }
    if let Some(status) = &patch.status {
        new.status.clone_from(status);
    }
    new.gross = patch.gross_amount.unwrap_or(new.gross);
    new.part = patch.chargeable_pct.unwrap_or(new.part);
    new.recovered = patch.recovered_amount.unwrap_or(new.recovered);
    row.validation_warnings = RULES.gate_money(&ctx, "update", &after, Some(&before))?;

    let mut update = Update::new("oe_cost_recovery_back_charge");
    let (old, new) = (before.charge, after.charge);
    // The answer has the numbers as they were sent, not as the columns keep them.
    for (column, kept, old, new) in [
        ("gross_amount", &mut row.gross_amount, old.gross, new.gross),
        ("chargeable_pct", &mut row.chargeable_pct, old.part, new.part),
        ("recovered_amount", &mut row.recovered_amount, old.recovered, new.recovered),
    ] {
        *kept = new.to_string();
        if new.compare(old)?.is_ne() {
            update.put(column, new.to_string(), "::text::numeric");
        }
    }
    let stamp = match patch.status.as_deref() {
        Some("agreed") => Some(("agreed_at", &mut row.agreed_at)),
        Some("recovered") => Some(("recovered_at", &mut row.recovered_at)),
        _ => None,
    };
    if let Some((column, moment)) = stamp
        && moment.as_ref().is_none_or(String::is_empty)
    {
        // `datetime.now(UTC).isoformat()`
        let now = change.now().await?.replace('Z', "+00:00");
        update.put(column, now.clone(), "");
        *moment = Some(now);
    }
    for (column, kept, new) in [
        ("responsible_party", &mut row.responsible_party, patch.responsible_party),
        ("description", &mut row.description, patch.description),
        ("basis", &mut row.basis, patch.basis),
        ("status", &mut row.status, patch.status),
    ] {
        if let Some(new) = new {
            update.set(column, kept, new.clone());
            *kept = new;
        }
    }
    update.run(&row.id.0, change.db()).await?;

    let charged = chargeable(new.gross, new.part)?;
    row.is_open = !CLOSED.contains(&row.status.as_str());
    let left = charged.minus(new.recovered)?;
    let left = if row.is_open && !left.is_negative() { left } else { Num::ZERO };
    row.outstanding = left.round(2)?.to_string();
    row.chargeable_amount = charged.to_string();
    let reply = Reply::json(&row)?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

// ── A split ──

#[derive(Debug, Clone)]
struct Asked {
    party: String,
    part: Num,
    basis: String,
}

/// The parties in the order they are named first, each once.
pub struct Split(Vec<Asked>);

fn asked(value: &Value) -> Option<Asked> {
    let fields = Fields::of(value)?;
    let words = |name| fields.get(name, text(0, usize::MAX)).ok()?.or(String::new()).ok();
    let party = words("party")?;
    let party = py_strip(&party);
    Some(Asked {
        party: if party.is_empty() { "unassigned" } else { party }.to_owned(),
        part: fields.get("share_pct", decimal(6, 4)).ok()?.or(Num::ZERO).ok()?,
        basis: py_strip(&words("basis")?).to_owned(),
    })
}

/// The parts of a party are added up, and the first basis it is given stays.
fn merged(asked: Vec<Asked>) -> Result<Vec<Asked>, Stop> {
    let mut parties: Vec<Asked> = Vec::new();
    for share in asked {
        if let Some(known) = parties.iter_mut().find(|known| known.party == share.party) {
            known.part = known.part.plus(share.part)?;
            if known.basis.is_empty() {
                known.basis = share.basis;
            }
        } else {
            parties.push(share);
        }
    }
    Ok(parties)
}

/// Whether the parts make a whole. Python words what is wrong with others.
fn whole(parties: &[Asked]) -> Result<bool, Stop> {
    let mut total = Num::ZERO;
    for share in parties {
        if share.part.is_negative() {
            return Ok(false);
        }
        total = total.plus(share.part)?;
    }
    Ok(!parties.is_empty() && total.minus(Num::ONE)?.abs().compare(SLACK)?.is_le())
}

/// The amount of each party in cents. What rounding leaves over goes to the first of the largest parts.
fn distributed(whole: Num, parties: &[Asked]) -> Result<Vec<Num>, Stop> {
    let mut amounts = Vec::with_capacity(parties.len());
    let mut left = whole;
    let mut largest = 0;
    for (at, share) in parties.iter().enumerate() {
        let amount = whole.times(share.part)?.round(2)?;
        left = left.minus(amount)?;
        amounts.push(amount);
        if share.part.compare(parties[largest].part)?.is_gt() {
            largest = at;
        }
    }
    if let Some(amount) = amounts.get_mut(largest) {
        *amount = amount.plus(left)?;
    }
    Ok(amounts)
}

impl Input for Split {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let parties = merged(fields.get("shares", list(0, usize::MAX, asked))?.required()?)?;
        let fits = |share: &Asked| share.party.chars().count() <= 255 && share.basis.chars().count() <= 120;
        if !whole(&parties)? || !parties.iter().all(fits) {
            return Err(Stop::Forward("a split Python refuses"));
        }
        Ok(Self(parties))
    }
}

pub async fn apportion_back_charge(
    ctx: Ctx,
    user: Principal,
    split: Split,
    mut change: Change,
) -> Result<Written, Stop> {
    let row = opened(&ctx, &mut change).await?;
    // The status is not up for a change here, so its rule has nothing to say.
    let charge = Charge { previous: None, ..charge(&row)? };
    let charged = chargeable(charge.gross, charge.part)?;
    let amounts = distributed(charged, &split.0)?;
    let part = |(share, amount): (&Asked, &Num)| Part {
        id: share.party.clone(),
        party: share.party.clone(),
        part: share.part,
        amount: *amount,
        currency: row.currency.clone(),
    };
    let subject = Subject { charge, shares: split.0.iter().zip(&amounts).map(part).collect() };
    RULES.gate_money(&ctx, "apportion", &subject, None)?;

    let project = ctx.project()?;
    sqlx::query("DELETE FROM oe_cost_recovery_apportionment WHERE project_id = $1 AND back_charge_id = $2")
        .bind(project)
        .bind(&row.id.0)
        .execute(change.db())
        .await?;
    let mut shares = Vec::with_capacity(amounts.len());
    let mut total = Num::ZERO.round(2)?;
    for (asked, amount) in split.0.into_iter().zip(amounts) {
        let id = new_id();
        sqlx::query(
            "INSERT INTO oe_cost_recovery_apportionment (id, created_at, updated_at, back_charge_id, project_id, \
             party, basis, share_pct, share_amount, currency, created_by, metadata) \
             SELECT $1, t, t, $2, $3, $4, $5, $6::text::numeric, $7::text::numeric, $8, $9, '{}'::json \
             FROM clock_timestamp() t",
        )
        .bind(&id)
        .bind(&row.id.0)
        .bind(project)
        .bind(&asked.party)
        .bind(&asked.basis)
        .bind(asked.part.to_string())
        .bind(amount.to_string())
        .bind(&row.currency)
        .bind(&user.id)
        .execute(change.db())
        .await?;
        total = total.plus(amount)?;
        shares.push(Share {
            id: Id(id),
            back_charge_id: Id(row.id.0.clone()),
            project_id: Id(row.project_id.0.clone()),
            party: asked.party,
            basis: asked.basis,
            share_pct: asked.part.to_string(),
            share_amount: amount.to_string(),
            currency: row.currency.clone(),
        });
    }
    let reply = Reply::json(&Apportionment {
        back_charge_id: row.id,
        project_id: row.project_id,
        currency: row.currency,
        chargeable_amount: charged.to_string(),
        share_total: total.to_string(),
        is_apportioned: true,
        shares,
    })?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn num(text: &str) -> Num {
        Num::read(text).unwrap().unwrap()
    }

    fn split(shares: &[(&str, &str)]) -> Vec<Asked> {
        let row = |(party, part): &(&str, &str)| serde_json::json!({"party": party, "share_pct": part});
        merged(shares.iter().map(|share| asked(&row(share)).unwrap()).collect()).unwrap()
    }

    fn amounts(whole: &str, shares: &[(&str, &str)]) -> Vec<String> {
        distributed(num(whole), &split(shares)).unwrap().iter().map(Num::to_string).collect()
    }

    #[test]
    fn what_rounding_leaves_goes_to_the_largest_part() {
        assert_eq!(
            amounts("100.00", &[("A", "0.3333"), ("B", "0.3333"), ("C", "0.3334")]),
            ["33.33", "33.33", "33.34"]
        );
        assert_eq!(
            amounts("999.99", &[("A", "0.3333"), ("B", "0.3333"), ("C", "0.3333")]),
            ["333.39", "333.30", "333.30"]
        );
        assert_eq!(amounts("0.01", &[("A", "0.5"), ("B", "0.5")]), ["0.00", "0.01"]);
        assert_eq!(amounts("-10.00", &[("A", "0.4"), ("B", "0.6")]), ["-4.00", "-6.00"]);
    }

    #[test]
    fn a_party_named_twice_has_one_share() {
        let parties = split(&[(" A ", "0.3"), ("", "0.4"), ("A", "0.3")]);
        let shown: Vec<_> = parties.iter().map(|share| (share.party.as_str(), share.part.to_string())).collect();
        assert_eq!(shown, [("A", "0.6".to_owned()), ("unassigned", "0.4".to_owned())]);
    }

    #[test]
    fn the_parts_make_a_whole() {
        let check = |shares: &[(&str, &str)]| whole(&split(shares)).unwrap();
        assert!(check(&[("A", "0.6"), ("B", "0.4")]));
        assert!(check(&[("A", "0.9999")]));
        assert!(!check(&[("A", "0.9998")]));
        assert!(!check(&[("A", "1.5"), ("B", "-0.5")]));
        assert!(!check(&[]));
    }
}
