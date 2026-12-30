//! The five rules of `supplier_catalogs/validators.py` over one price list. Their messages are
//! English in Python whatever the reader's language.

use std::collections::BTreeMap;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;

use crate::{CountedList, ENTRIES, LIST, Line, Terms, expired, shown, today};

const ERROR: &str = "error";
const NET: &str = "supplier_catalogs.net_not_above_gross";
const DISCOUNT: &str = "supplier_catalogs.discount_in_range";
const PRICE_LIST: &str = "supplier_catalogs.no_expired_price_list_on_po";
const SKU: &str = "supplier_catalogs.no_duplicate_sku_in_price_list";
const URL: &str = "supplier_catalogs.product_url_safe";
const MAX_URL_LENGTH: usize = 1000;

const OUT_OF_RANGE: &str = "SELECT name, discount_pct::text FROM oe_supplier_catalogs_discount_agreement \
    WHERE vendor_id = $1 AND (discount_pct < 0 OR discount_pct > 100) ORDER BY created_at, ctid";

#[derive(Serialize)]
struct Finding {
    rule_id: &'static str,
    severity: &'static str,
    passed: bool,
    message: String,
    element_ref: Option<String>,
}

#[derive(Serialize)]
struct Report {
    price_list_id: Id,
    expired: bool,
    passed: bool,
    results: Vec<Finding>,
}

fn fail(rule_id: &'static str, message: String, element_ref: Option<String>) -> Finding {
    Finding { rule_id, severity: ERROR, passed: false, message, element_ref }
}

/// The findings of one rule, or the line that says it passed.
fn add(results: &mut Vec<Finding>, found: Vec<Finding>, rule_id: &'static str, passed: &str) {
    if found.is_empty() {
        results.push(Finding { rule_id, severity: ERROR, passed: true, message: passed.to_owned(), element_ref: None });
    } else {
        results.extend(found);
    }
}

/// `urlsplit`, as far as the scheme and whether there is a host. `None` is a safe link.
fn url_problem(url: &str) -> Result<Option<&'static str>, Stop> {
    if url.chars().count() > MAX_URL_LENGTH {
        return Ok(Some("length"));
    }
    if url.chars().any(|c| c.is_whitespace() || u32::from(c) < 32) {
        return Ok(Some("whitespace"));
    }
    let (scheme, rest) = url
        .split_once(':')
        .filter(|(scheme, _)| {
            scheme.starts_with(|c: char| c.is_ascii_alphabetic())
                && scheme.bytes().all(|b| b.is_ascii_alphanumeric() || b"+-.".contains(&b))
        })
        .unwrap_or(("", url));
    let netloc = rest.strip_prefix("//").map_or("", |after| after.split(['/', '?', '#']).next().unwrap_or_default());
    // Python checks bracketed and non-ASCII hosts further than this does.
    if netloc.contains(['[', ']']) || !netloc.is_ascii() {
        return Err(Stop::Forward("a host that Python checks itself"));
    }
    if !scheme.eq_ignore_ascii_case("http") && !scheme.eq_ignore_ascii_case("https") {
        return Ok(Some("scheme"));
    }
    let host = netloc.rsplit_once('@').map_or(netloc, |(_, host)| host);
    let host = host.split(':').next().unwrap_or_default();
    Ok(host.is_empty().then_some("host"))
}

pub(crate) async fn validate_price_list(ctx: Ctx, _: Principal) -> Outcome {
    let id = ctx.id("price_list_id")?;
    let found: Option<CountedList> = sqlx::query_as(LIST).bind(id).fetch_optional(&ctx.pool).await.map_err(failed)?;
    let list = found.ok_or(Stop::Forward("no such record, which Python says"))?.list;
    let lines: Vec<Line> = sqlx::query_as(ENTRIES)
        .bind(id)
        .bind(None::<String>)
        .bind(i64::MAX)
        .bind(0_i64)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
    let on = today();
    let vendor = list.vendor_id.0.clone();
    let terms = Terms::read(&ctx, std::slice::from_ref(&vendor), on).await?;

    let mut above = Vec::new();
    let mut skus: BTreeMap<String, usize> = BTreeMap::new();
    let mut links = Vec::new();
    for line in &lines {
        let price = terms.price(&line.entry, &vendor, id)?;
        shown(price.discount_pct)?;
        let (gross, net) = (price.gross, price.net);
        if net.compare(gross)?.is_gt() {
            let message = format!("Net {net} is above list price {gross}.");
            above.push(fail(NET, message, Some(line.sku.clone())));
        }
        if let Some(sku) = line.entry.vendor_sku.as_deref().map(py_strip).filter(|sku| !sku.is_empty()) {
            *skus.entry(sku.to_uppercase()).or_default() += 1;
        }
        let Some(url) = line.product_url.as_deref().filter(|url| !url.is_empty()) else { continue };
        let head: String = url.chars().take(80).collect();
        if let Some(problem) = url_problem(url)? {
            links.push(fail(URL, format!("Unsafe link ({problem}): {head}"), Some(line.sku.clone())));
        } else if url.get(..5).is_some_and(|start| start.eq_ignore_ascii_case("http:")) {
            let message = format!("Link is not encrypted (http): {head}");
            links.push(Finding { severity: "warning", ..fail(URL, message, Some(line.sku.clone())) });
        }
    }

    let discounts: Vec<(String, String)> =
        sqlx::query_as(OUT_OF_RANGE).bind(&vendor).fetch_all(&ctx.pool).await.map_err(failed)?;
    let outside = discounts
        .into_iter()
        .map(|(name, pct)| fail(DISCOUNT, format!("Discount {pct} % is outside 0-100 %."), Some(name)))
        .collect();
    let repeated: Vec<String> = skus.into_iter().filter(|(_, count)| *count > 1).map(|(sku, _)| sku).collect();
    let repeated = if repeated.is_empty() {
        Vec::new()
    } else {
        let named = repeated[..repeated.len().min(10)].join(", ");
        vec![fail(SKU, format!("Repeated vendor SKU: {named}."), None)]
    };

    let mut results = Vec::new();
    add(&mut results, above, NET, "Every net price is at or below its list price.");
    add(&mut results, outside, DISCOUNT, "Every discount lies between 0 and 100 %.");
    add(&mut results, Vec::new(), PRICE_LIST, "Every order price comes from a price list in force.");
    add(&mut results, repeated, SKU, "No vendor SKU repeats in the price list.");
    add(&mut results, links, URL, "Every product link is an https address.");
    let expired = expired(list.valid_to.as_deref(), on)?;
    let passed = results.iter().all(|finding| finding.passed);
    Reply::json(&Report { price_list_id: list.id, expired, passed, results })
}
