//! Reference data of the Mexico pack, its IVA breakdown, the unit price build-up and the
//! withholdings. None of them reads or writes a row.

mod calculate;

use std::sync::LazyLock;

use http::Method;
use oe_core::num::Num;
use oe_core::{Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask};
use serde::Serialize;
use serde_json::{Value, json};

/// `PACK_CONFIG` of `config.py`, written out; the comparison fails when the two drift apart.
static CONFIG: LazyLock<Value> =
    LazyLock::new(|| serde_json::from_str(include_str!("../config.json")).expect("valid JSON"));

#[must_use]
pub fn module() -> Module {
    Module::new("mexico_pack")
        .get("get_config", "/api/v1/mexico-pack/config/", Access::SignedIn, State::On, |_, _| async {
            Reply::json(&*CONFIG)
        })
        .get("list_states", "/api/v1/mexico-pack/states/", Access::SignedIn, State::On, |_, _| async {
            Reply::json(&json!({"states": CONFIG["states"], "note": CONFIG["states_note"]}))
        })
        .get("apu_structure", "/api/v1/mexico-pack/apu/structure/", Access::SignedIn, State::On, |_, _| part("apu"))
        .get("iva_reference", "/api/v1/mexico-pack/tax/iva/", Access::SignedIn, State::On, |_, _| part("tax"))
        .get("iva_calculate", "/api/v1/mexico-pack/iva/calculate/", Access::SignedIn, State::On, iva_calculate)
        .get("cfdi_reference", "/api/v1/mexico-pack/cfdi/", Access::SignedIn, State::On, |_, _| part("cfdi"))
        .get("social_housing_reference", "/api/v1/mexico-pack/social-housing/", Access::SignedIn, State::On, |_, _| {
            part("social_housing")
        })
        .get("safety_reference", "/api/v1/mexico-pack/safety/", Access::SignedIn, State::On, |_, _| {
            part("labor_safety")
        })
        // A POST is a write to the server, though these keep nothing.
        .write(
            "apu_integrate",
            Method::POST,
            "/api/v1/mexico-pack/apu/integrate/",
            Access::SignedIn,
            State::On,
            calculate::apu,
        )
        .write(
            "retenciones_calculate",
            Method::POST,
            "/api/v1/mexico-pack/retenciones/calculate/",
            Access::SignedIn,
            State::On,
            calculate::retenciones,
        )
}

async fn part(key: &'static str) -> Outcome {
    Reply::json(&CONFIG[key])
}

#[derive(Serialize)]
struct Iva<'a> {
    country: &'static str,
    kind: &'a str,
    iva_rate: &'static str,
    exclusive: String,
    iva: String,
    inclusive: String,
}

async fn iva_calculate(ctx: Ctx, _: Principal) -> Outcome {
    let asked = ask::required(ctx.query("amount"))?;
    let plain = !asked.is_empty() && asked.len() <= 20 && asked.bytes().all(|b| b.is_ascii_digit() || b == b'.');
    if !plain {
        return Err(Stop::Forward("an amount Python words or refuses"));
    }
    let amount = Num::read(asked)?.ok_or(Stop::Forward("an amount that is no number"))?;
    let kind = ctx.query("kind").unwrap_or("standard");
    // The MX rates of `app/core/tax.py`.
    let rate = match kind {
        "standard" => "0.16",
        "border" => "0.08",
        "zero" => "0.00",
        _ => return Err(Stop::Forward("a rate kind Python refuses")),
    };
    let exclusive = amount.round_even(2)?;
    let iva = amount.times(Num::read(rate)?.ok_or(Stop::Forward("no rate"))?)?.round_even(2)?;
    Reply::json(&Iva {
        country: "MX",
        kind,
        iva_rate: rate,
        inclusive: exclusive.plus(iva)?.round_even(2)?.to_string(),
        exclusive: exclusive.to_string(),
        iva: iva.to_string(),
    })
}
