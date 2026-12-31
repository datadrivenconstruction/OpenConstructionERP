//! On time and in full: how each supplier of a project delivered against the promised dates.

use std::{cmp::Ordering, collections::HashMap};

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, num::Num, stored::failed, text};
use serde::Serialize;
use sqlx::FromRow;
use time::Date;

use crate::{orders::vendor_names, rollups::stored};

#[derive(FromRow)]
struct Receipt {
    id: String,
    supplier: Option<String>,
    promised: Option<String>,
    received: String,
}

#[derive(FromRow)]
struct Delivered {
    receipt_id: String,
    ordered: Option<String>,
    received: Option<String>,
    rejected: Option<String>,
}

#[derive(Default, Serialize)]
struct Performance {
    supplier_contact_id: Option<String>,
    supplier_name: Option<String>,
    total_receipts: i64,
    scheduled_receipts: i64,
    unscheduled_receipts: i64,
    on_time_count: i64,
    late_count: i64,
    in_full_count: i64,
    otif_count: i64,
    on_time_rate: Option<Num>,
    in_full_rate: Option<Num>,
    otif_rate: Option<Num>,
    avg_days_late: Option<Num>,
    #[serde(skip)]
    days_late: i64,
}

impl Performance {
    fn add(&mut self, late_by: Option<i64>, in_full: bool) {
        self.total_receipts += 1;
        match late_by {
            None => self.unscheduled_receipts += 1,
            Some(days) => {
                self.scheduled_receipts += 1;
                if days > 0 {
                    self.late_count += 1;
                    self.days_late += days;
                } else {
                    self.on_time_count += 1;
                    self.otif_count += i64::from(in_full);
                }
            }
        }
        self.in_full_count += i64::from(in_full);
    }

    fn rated(mut self) -> Result<Self, Stop> {
        self.on_time_rate = ratio(self.on_time_count, self.scheduled_receipts, 4)?;
        self.in_full_rate = ratio(self.in_full_count, self.total_receipts, 4)?;
        self.otif_rate = ratio(self.otif_count, self.scheduled_receipts, 4)?;
        self.avg_days_late = ratio(self.days_late, self.late_count, 2)?;
        Ok(self)
    }
}

fn ratio(over: i64, under: i64, places: u32) -> Result<Option<Num>, Stop> {
    if under <= 0 {
        return Ok(None);
    }
    let count = |value: i64| Num::new(u128::from(value.unsigned_abs()), 0);
    Ok(Some(count(over).over(count(under))?.round(places)?))
}

/// A stored day. Nothing is no day; another spelling than `YYYY-MM-DD` is Python's to read.
fn day(text: Option<&str>) -> Result<Option<Date>, Stop> {
    match text.filter(|text| !text.is_empty()) {
        None => Ok(None),
        Some(text) => text::day(text).map(Some).ok_or(Stop::Forward("a stored day in another spelling")),
    }
}

#[derive(Serialize)]
struct Report<'a> {
    project_id: &'a str,
    overall: Performance,
    suppliers: Vec<Performance>,
}

pub(crate) async fn delivery(ctx: Ctx, _: Principal) -> Outcome {
    let project = ctx.project()?;
    let receipts: Vec<Receipt> = sqlx::query_as(
        "SELECT g.id, p.vendor_contact_id AS supplier, p.delivery_date AS promised, g.receipt_date AS received \
         FROM oe_procurement_goods_receipt g JOIN oe_procurement_po p ON p.id = g.po_id \
         WHERE p.project_id = $1 AND g.status = 'confirmed'",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let ids: Vec<&str> = receipts.iter().map(|receipt| receipt.id.as_str()).collect();
    let items: Vec<Delivered> = sqlx::query_as(
        "SELECT receipt_id, quantity_ordered AS ordered, quantity_received AS received, \
         quantity_rejected AS rejected FROM oe_procurement_gr_item WHERE receipt_id = ANY($1)",
    )
    .bind(&ids)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let mut quantities: HashMap<&str, (Num, Num)> = HashMap::new();
    for item in &items {
        let number = |text: &Option<String>| stored(text.as_deref().unwrap_or(""));
        let kept = number(&item.received)?.minus(number(&item.rejected)?)?;
        let entry = quantities.entry(&item.receipt_id).or_insert((Num::ZERO, Num::ZERO));
        entry.0 = entry.0.plus(number(&item.ordered)?)?;
        entry.1 = entry.1.plus(if kept.is_positive() { kept } else { Num::ZERO })?;
    }
    let mut overall = Performance::default();
    let mut suppliers: Vec<Performance> = Vec::new();
    for receipt in &receipts {
        let Some(received) = day(Some(&receipt.received))? else { continue };
        let late_by = day(receipt.promised.as_deref())?.map(|promised| (received - promised).whole_days().max(0));
        let (ordered, kept) = quantities.get(receipt.id.as_str()).copied().unwrap_or((Num::ZERO, Num::ZERO));
        let in_full = kept.compare(ordered)? != Ordering::Less;
        let at = match suppliers.iter().position(|group| group.supplier_contact_id == receipt.supplier) {
            Some(at) => at,
            None => {
                suppliers.push(Performance { supplier_contact_id: receipt.supplier.clone(), ..Performance::default() });
                suppliers.len() - 1
            }
        };
        overall.add(late_by, in_full);
        suppliers[at].add(late_by, in_full);
    }
    // No supplier comes last; the others in the order of their ids.
    suppliers.sort_by(|a, b| {
        let key = |group: &Performance| (group.supplier_contact_id.is_none(), group.supplier_contact_id.clone());
        key(a).cmp(&key(b))
    });
    let named = suppliers.iter().filter_map(|group| group.supplier_contact_id.as_deref()).filter(|id| !id.is_empty());
    let names = vendor_names(&ctx.pool, named.collect()).await?;
    let suppliers = suppliers
        .into_iter()
        .map(|mut group| {
            group.supplier_name = group.supplier_contact_id.as_ref().and_then(|id| names.get(id).cloned());
            group.rated()
        })
        .collect::<Result<Vec<_>, Stop>>()?;
    Reply::json(&Report { project_id: project, overall: overall.rated()?, suppliers })
}
