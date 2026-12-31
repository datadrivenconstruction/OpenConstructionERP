//! South Africa pack: what the pack declares, and the value added tax of an amount.

use std::{collections::HashMap, sync::Arc};

mod pppfa;

use http::{Method, StatusCode};
use oe_core::{Access, Ctx, Module, Outcome, Principal, Refusal, Reply, State, Stop, ask, num::Num};
use serde::Serialize;

#[must_use]
pub fn module() -> Module {
    Module::new("sa_pack")
        .shipped("cidb_grades", "/api/v1/sa-pack/cidb/grades/", Access::SignedIn)
        .shipped("get_config", "/api/v1/sa-pack/config/", Access::SignedIn)
        .shipped("list_provinces", "/api/v1/sa-pack/provinces/", Access::SignedIn)
        .shipped("pppfa_reference", "/api/v1/sa-pack/procurement/pppfa/", Access::SignedIn)
        .get("vat_calculate", "/api/v1/sa-pack/vat/calculate/", Access::SignedIn, State::On, vat)
        .write("pppfa_score", Method::POST, "/api/v1/sa-pack/pppfa/score/", Access::SignedIn, State::On, pppfa::score)
}

const COUNTRY: &str = "ZA";

#[derive(Serialize)]
struct Vat<'a> {
    country: &'static str,
    kind: &'a str,
    vat_rate: &'a str,
    exclusive: Num,
    vat: Num,
    inclusive: Num,
}

/// The tax on an amount without it, to the cent.
async fn vat(ctx: Ctx, _: Principal) -> Outcome {
    let text = ask::required(ctx.query("amount"))?;
    let amount = Num::read(text)?.ok_or(Stop::Forward("an amount Python words the refusal of"))?;
    if amount.is_negative() {
        return Err(Refusal::new(StatusCode::UNPROCESSABLE_ENTITY, "amount cannot be negative.").into());
    }
    if text.contains('-') {
        return Err(Stop::Forward("a zero with a sign, or an exponent"));
    }
    let kind = ctx.query("kind").unwrap_or("standard");
    let rates: Arc<HashMap<String, HashMap<String, String>>> = ctx.registry("tables/vat_rates.json")?;
    let rate = rates.get(COUNTRY).and_then(|kinds| kinds.get(kind));
    let vat_rate = rate.ok_or(Stop::Forward("a kind without a rate"))?;
    let rate = Num::read(vat_rate)?.ok_or(Stop::Forward("a rate that is no number"))?;
    let exclusive = amount.round_even(2)?;
    let vat = amount.times(rate)?.round_even(2)?;
    let inclusive = exclusive.plus(vat)?.round_even(2)?;
    Reply::json(&Vat { country: COUNTRY, kind, vat_rate, exclusive, vat, inclusive })
}
