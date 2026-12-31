//! Number and total of the bids of every package of the two older modules, against its copy.

use std::{cmp::Ordering, collections::HashMap};

use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, num::Num, stored::failed, text::py_strip};
use serde::Serialize;

pub(crate) fn declare(module: Module) -> Module {
    module.get(
        "reconcile_copy",
        "/api/v1/bid-management/tenders/reconcile/",
        Access::Permission("bid_management.delete"),
        State::On,
        reconcile,
    )
}

/// Python goes on without a table that is missing.
const COMPLETE: &str = "\
    SELECT bool_and(to_regclass(name) IS NOT NULL) FROM unnest(ARRAY['oe_tendering_package', 'oe_tendering_bid', \
           'oe_rfq_rfq', 'oe_rfq_bid', 'oe_tender_legacy_map', 'oe_bid_management_package', \
           'oe_bid_management_invitation', 'oe_bid_management_submission']) AS name";

macro_rules! packages {
    ($table:literal) => {
        concat!(
            "SELECT t.id, m.target_id, p.legacy_source FROM ",
            $table,
            " t LEFT JOIN oe_tender_legacy_map m ON m.source_id = t.id AND m.source_table = '",
            $table,
            "' LEFT JOIN oe_bid_management_package p ON p.id = m.target_id ORDER BY t.created_at, t.id"
        )
    };
}

/// An older module: its table, the name its copies carry, its packages and its bids.
const OLDER: [(&str, &str, &str, &str); 2] = [
    (
        "oe_tendering_package",
        "tendering",
        packages!("oe_tendering_package"),
        "SELECT package_id, total_amount FROM oe_tendering_bid",
    ),
    ("oe_rfq_rfq", "rfq_bidding", packages!("oe_rfq_rfq"), "SELECT rfq_id, bid_amount FROM oe_rfq_bid"),
];

const COPIES: &str = "\
    SELECT i.package_id, s.total_amount::text FROM oe_bid_management_submission s \
      JOIN oe_bid_management_invitation i ON i.id = s.invitation_id \
     WHERE i.package_id IN (SELECT target_id FROM oe_tender_legacy_map)";

/// The most lines Python shows.
const MOST: usize = 200;
const NOTHING: Num = Num::new(0, 2);

/// `money_2`: two decimals, and nothing for a text that is no amount or too large for the column.
fn cents(text: &str) -> Result<Num, Stop> {
    let bare: String = py_strip(text).chars().filter(|c| !matches!(c, ',' | ' ' | '\u{a0}')).collect();
    if !bare.chars().any(char::is_numeric) {
        return Ok(NOTHING);
    }
    let digits = |part: &str| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit());
    let number = bare.strip_prefix('-').unwrap_or(&bare);
    let (whole, part) = number.split_once('.').unwrap_or((number, "0"));
    if !digits(whole) || !digits(part) {
        return Err(Stop::Forward("an amount in another form"));
    }
    let amount = Num::read(&bare)?.ok_or(Stop::Forward("an amount in another form"))?.round(2)?;
    let fits = amount.abs().compare(Num::new(10_000_000_000_000_000, 0))? == Ordering::Less;
    Ok(if fits { amount } else { NOTHING })
}

/// How many bids a package has, and their total.
type Sums = HashMap<String, (usize, Num)>;

async fn sums(ctx: &Ctx, sql: &'static str) -> Result<Sums, Stop> {
    let rows: Vec<(String, Option<String>)> = sqlx::query_as(sql).fetch_all(&ctx.pool).await.map_err(failed)?;
    let mut sums = Sums::new();
    for (package, amount) in rows {
        let sum = sums.entry(package).or_insert((0, NOTHING));
        *sum = (sum.0 + 1, sum.1.plus(cents(amount.as_deref().unwrap_or_default())?)?);
    }
    Ok(sums)
}

#[derive(Serialize)]
struct Report {
    ok: bool,
    packages: usize,
    mismatched: Vec<String>,
}

fn line(outcome: &str, table: &str, id: &str, target: Option<&str>, here: (usize, Num), there: (usize, Num)) -> String {
    let target = target.unwrap_or("-");
    let (bids, total) = here;
    let (copied, copied_total) = there;
    format!("MISMATCH {outcome:<10} {table}:{id} -> {target} bids {bids}/{copied} total {total}/{copied_total}")
}

async fn reconcile(ctx: Ctx, _: Principal) -> Outcome {
    if !sqlx::query_scalar::<_, bool>(COMPLETE).fetch_one(&ctx.pool).await? {
        return Err(Stop::Forward("a table of an older module is gone"));
    }
    let copies = sums(&ctx, COPIES).await?;
    let none = (0, NOTHING);
    let mut report = Report { ok: true, packages: 0, mismatched: Vec::new() };
    for (table, module, packages, bids) in OLDER {
        let bids = sums(&ctx, bids).await?;
        let rows: Vec<(String, Option<String>, Option<String>)> =
            sqlx::query_as(packages).fetch_all(&ctx.pool).await.map_err(failed)?;
        report.packages += rows.len();
        for (id, target, source) in rows {
            let here = bids.get(&id).copied().unwrap_or(none);
            let wrong = match target.as_deref() {
                None => line("missing", table, &id, None, here, none),
                // The package was not made by the copy, so there is nothing to compare.
                Some(_) if source.as_deref() != Some(module) => continue,
                Some(target) => {
                    let there = copies.get(target).copied().unwrap_or(none);
                    if here.0 == there.0 && here.1.compare(there.1)? == Ordering::Equal {
                        continue;
                    }
                    line("mapped", table, &id, Some(target), here, there)
                }
            };
            report.ok = false;
            if report.mismatched.len() < MOST {
                report.mismatched.push(wrong);
            }
        }
    }
    Reply::json(&report)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn amounts_as_they_were_typed() {
        for (typed, kept) in [
            ("1,234.565", "1234.57"),
            (" 12 000 ", "12000.00"),
            ("-0.5", "-0.50"),
            ("", "0.00"),
            ("on request", "0.00"),
            ("nan", "0.00"),
            ("10000000000000000", "0.00"),
        ] {
            assert_eq!(cents(typed).unwrap().to_string(), kept, "{typed}");
        }
        for other in ["1e5", "12 EUR", ".5", "+1", "\u{661}"] {
            assert!(cents(other).is_err(), "{other}");
        }
    }

    #[test]
    fn a_line() {
        assert_eq!(
            line("missing", "oe_rfq_rfq", "a", None, (2, Num::new(150, 2)), (0, NOTHING)),
            "MISMATCH missing    oe_rfq_rfq:a -> - bids 2/0 total 1.50/0.00"
        );
    }
}
