//! The rules of `validators.py`, in the order they are registered; only what fails is answered.

use oe_core::{Money, Stop};
use rust_decimal::Decimal;
use serde::Serialize;

use crate::tickets::Ticket;

pub(crate) const CANDIDATES: [&str; 15] = [
    "ticket_number",
    "time_out",
    "time_in",
    "origin",
    "destination",
    "material_code",
    "plate",
    "driver_name",
    "haulier_name",
    "cost_code",
    "boq_position_id",
    "po_id",
    "rate",
    "receiver_name",
    "photos",
];

#[derive(Serialize)]
pub(crate) struct Finding {
    pub rule_id: &'static str,
    pub severity: &'static str,
    pub message: String,
    pub element_ref: Option<String>,
}

/// What of the project settings the rules read.
pub(crate) struct Limits {
    pub mandatory: Vec<String>,
    pub max_gross: Option<Money>,
    pub tolerance_pct: i32,
}

const UNSURE: Stop = Stop::Forward("a weight beyond counting");

/// `a + b` with the decimals of the longer side.
pub(crate) fn add(a: Decimal, b: Decimal) -> Result<Decimal, Stop> {
    let mut sum = a.checked_add(b).ok_or(UNSURE)?;
    let scale = a.scale().max(b.scale());
    sum.rescale(scale);
    if sum.scale() != scale {
        return Err(UNSURE);
    }
    if sum.is_zero() {
        sum.set_sign_positive(true);
    }
    Ok(sum)
}

fn shown(value: Option<Decimal>) -> String {
    value.map_or_else(|| "None".to_owned(), |value| Money(value).to_string())
}

/// The message when gross, tare and net do not agree.
fn weights(gross: Option<Decimal>, tare: Option<Decimal>, net: Option<Decimal>) -> Result<Option<String>, Stop> {
    let (mut g, mut t, mut n) = (gross, tare, net);
    match (g, t, n) {
        (Some(gross), Some(tare), None) => n = Some(add(gross, -tare)?),
        (Some(gross), None, Some(net)) => t = Some(add(gross, -net)?),
        (None, Some(tare), Some(net)) => g = Some(add(tare, net)?),
        _ => {}
    }
    let consistent = match (g, t, n) {
        (Some(g), Some(t), Some(n)) => {
            add(add(g, -t)?, -n)?.abs() <= Decimal::new(2, 2) && n >= Decimal::ZERO && t >= Decimal::ZERO
        }
        (_, _, Some(n)) => n >= Decimal::ZERO,
        _ => true,
    };
    Ok((!consistent).then(|| format!("Gross {} - tare {} does not give net {}.", shown(g), shown(t), shown(n))))
}

fn empty(t: &Ticket, field: &str) -> Result<bool, Stop> {
    Ok(match field {
        "ticket_number" => t.ticket_number.is_empty(),
        "time_out" => t.time_out.is_none(),
        "time_in" => t.time_in.is_none(),
        "origin" => t.origin.is_empty(),
        "destination" => t.destination.is_empty(),
        "material_code" => t.material_code.is_empty(),
        "plate" => t.plate.is_empty(),
        "driver_name" => t.driver_name.is_empty(),
        "haulier_name" => t.haulier_name.is_empty(),
        "cost_code" => t.cost_code.is_empty(),
        "boq_position_id" => t.boq_position_id.is_none(),
        "po_id" => t.po_id.is_none(),
        "rate" => t.rate.is_none(),
        "receiver_name" => t.receiver_name.is_empty(),
        "photos" => t.photo_count() == 0,
        _ => return Err(Stop::Forward("a mandatory field Python looks up by another name")),
    })
}

pub(crate) fn of(ticket: &Ticket, limits: &Limits, same_number: i64) -> Result<Vec<Finding>, Stop> {
    let mut out = Vec::new();
    if ticket.status == "rejected" {
        return Ok(out);
    }
    let mut fail = |rule_id: &'static str, severity: &'static str, message: String| {
        out.push(Finding { rule_id, severity, message, element_ref: Some(ticket.id.0.clone()) });
    };
    let number = |value: Option<Money>| value.map(|money| money.0);
    let gross = number(ticket.gross_t);

    if (ticket.net_t.is_some() || gross.is_some())
        && let Some(message) = weights(gross, number(ticket.tare_t), number(ticket.net_t))?
    {
        fail("haul_tickets.net_weight_consistent", "error", message);
    }
    let limit = [number(ticket.vehicle_max_gross_t), number(limits.max_gross)]
        .into_iter()
        .flatten()
        .filter(|value| !value.is_zero())
        .reduce(|least, value| if value < least { value } else { least });
    if let (Some(gross), Some(limit)) = (gross, limit)
        && gross > limit
    {
        let message = format!("Gross {} t exceeds the limit of {} t.", Money(gross), Money(limit));
        fail("haul_tickets.overweight", "warning", message);
    }
    if !ticket.ticket_number.is_empty() && same_number != 0 {
        let message = format!(
            "Ticket {} of {} exists {} times.",
            ticket.ticket_number,
            ticket.haulier_name,
            same_number.saturating_add(1)
        );
        fail("haul_tickets.unique_number_per_haulier", "error", message);
    }
    let delivered = ["delivered", "verified", "invoiced"].contains(&ticket.status.as_str());
    if delivered && (!ticket.has_signature || ticket.receiver_name.is_empty()) {
        fail("haul_tickets.delivered_signed", "error", "Delivered without a receiver signature.".to_owned());
    }
    if ticket.boq_position_id.is_none() && ticket.cost_code.is_empty() {
        fail("haul_tickets.cost_allocated", "warning", "No BOQ position or cost code.".to_owned());
    }
    if ticket.truck_source == "hired" && ticket.rate.is_none() {
        fail("haul_tickets.rate_present", "warning", "No haulier rate.".to_owned());
    }
    if let Some(capacity) = number(ticket.vehicle_capacity).filter(|value| !value.is_zero())
        && ticket.unit != "load"
    {
        let percent = if limits.tolerance_pct == 0 { 10 } else { limits.tolerance_pct };
        let quantity = ticket.quantity.0;
        let most = capacity
            .checked_mul(Decimal::from(100_i64.saturating_add(i64::from(percent))))
            .and_then(|most| most.checked_div(Decimal::ONE_HUNDRED))
            .ok_or(UNSURE)?;
        if quantity > most {
            let message =
                format!("{} {} is above the truck capacity of {}.", Money(quantity), ticket.unit, Money(capacity));
            fail("haul_tickets.quantity_vs_capacity", "warning", message);
        }
    }
    let mut missing = Vec::new();
    for field in &limits.mandatory {
        if empty(ticket, field)? {
            missing.push(field.as_str());
        }
    }
    if !missing.is_empty() {
        fail("haul_tickets.mandatory_fields", "error", format!("Missing: {}", missing.join(", ")));
    }
    if ticket.haul_type == "waste" && (ticket.waste_code.is_empty() || ticket.receiving_facility.is_empty()) {
        let message = "Waste code or receiving facility missing.".to_owned();
        fail("haul_tickets.waste_destination", "error", message);
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn weights_that_do_not_agree() {
        let w = |text: &str| Some(text.parse::<Decimal>().unwrap());
        assert_eq!(weights(w("10.000"), w("4.000"), w("6.010")).unwrap(), None);
        assert_eq!(weights(w("10.000"), None, None).unwrap(), None);
        assert_eq!(
            weights(None, None, w("-1.000")).unwrap().unwrap(),
            "Gross None - tare None does not give net -1.000."
        );
        assert_eq!(
            weights(w("4.000"), w("4.000"), w("1.000")).unwrap().unwrap(),
            "Gross 4.000 - tare 4.000 does not give net 1.000."
        );
    }
}
