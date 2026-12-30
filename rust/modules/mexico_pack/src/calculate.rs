//! The unit price build-up and the withholdings of `service.py`. Whatever Python refuses or words
//! is passed on to it.

use oe_core::{Change, Ctx, Events, History, Principal, Reply, Stop, Written, ask, num::Num};
use serde::Serialize;

const SILENT: (History, Events) =
    (History::Silent("a calculation keeps nothing"), Events::Silent("and publishes nothing"));

/// A number written with digits and at most one point, as `iva_calculate` takes it.
fn number(ctx: &Ctx, name: &str) -> Result<Option<Num>, Stop> {
    let Some(asked) = ctx.query(name) else { return Ok(None) };
    let plain = !asked.is_empty() && asked.len() <= 20 && asked.bytes().all(|b| b.is_ascii_digit() || b == b'.');
    if !plain {
        return Err(Stop::Forward("a number Python words or refuses"));
    }
    Num::read(asked)?.ok_or(Stop::Forward("a parameter that is no number")).map(Some)
}

fn percent(value: Num) -> Result<Num, Stop> {
    if value.compare(Num::new(100, 0))?.is_gt() {
        return Err(Stop::Forward("a percentage above 100"));
    }
    Ok(value)
}

fn cents(value: Num) -> Result<Num, Stop> {
    value.round_even(2)
}

/// `(base * rate / 100)` to the cent.
fn share(base: Num, rate: Num) -> Result<Num, Stop> {
    cents(base.times(rate)?.times(Num::new(1, 2))?)
}

#[derive(Serialize)]
struct Apu {
    materiales: Num,
    mano_de_obra: Num,
    maquinaria: Num,
    costo_directo: Num,
    indirectos_pct: Num,
    indirectos: Num,
    financiamiento_pct: Num,
    financiamiento: Num,
    utilidad_pct: Num,
    utilidad: Num,
    cargos_adicionales_pct: Num,
    cargos_adicionales: Num,
    precio_unitario: Num,
}

pub async fn apu(ctx: Ctx, _: Principal, change: Change) -> Result<Written, Stop> {
    let materiales = ask::required(number(&ctx, "materiales")?)?;
    let mano_de_obra = ask::required(number(&ctx, "mano_de_obra")?)?;
    let maquinaria = number(&ctx, "maquinaria")?.unwrap_or(Num::ZERO);
    let indirectos_pct = percent(ask::required(number(&ctx, "indirectos_pct")?)?)?;
    let financiamiento_pct = percent(number(&ctx, "financiamiento_pct")?.unwrap_or(Num::ZERO))?;
    let utilidad_pct = percent(ask::required(number(&ctx, "utilidad_pct")?)?)?;
    // `CINCO_AL_MILLAR_PCT` of `config.py`.
    let cargos_pct = percent(number(&ctx, "cargos_adicionales_pct")?.unwrap_or(Num::new(5, 1)))?;
    let costo_directo = cents(materiales.plus(mano_de_obra)?.plus(maquinaria)?)?;
    let indirectos = share(costo_directo, indirectos_pct)?;
    let base_financiamiento = costo_directo.plus(indirectos)?;
    let financiamiento = share(base_financiamiento, financiamiento_pct)?;
    let base_utilidad = base_financiamiento.plus(financiamiento)?;
    let utilidad = share(base_utilidad, utilidad_pct)?;
    let base_cargos = base_utilidad.plus(utilidad)?;
    let cargos_adicionales = share(base_cargos, cargos_pct)?;
    let reply = Reply::json(&Apu {
        materiales: cents(materiales)?,
        mano_de_obra: cents(mano_de_obra)?,
        maquinaria: cents(maquinaria)?,
        costo_directo,
        indirectos_pct,
        indirectos,
        financiamiento_pct,
        financiamiento,
        utilidad_pct,
        utilidad,
        cargos_adicionales_pct: cargos_pct,
        cargos_adicionales,
        precio_unitario: cents(base_cargos.plus(cargos_adicionales)?)?,
    })?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}

#[derive(Serialize)]
struct Retenciones {
    country: &'static str,
    subtotal: Num,
    iva_charged: Num,
    retencion_iva_pct: Num,
    retencion_iva: Num,
    retencion_isr_pct: Num,
    retencion_isr: Num,
    net_payable: Num,
}

pub async fn retenciones(ctx: Ctx, _: Principal, change: Change) -> Result<Written, Stop> {
    let subtotal = ask::required(number(&ctx, "subtotal")?)?;
    let retener_iva = ask::flag(&ctx, "retener_iva")?.unwrap_or(true);
    let retener_isr = ask::flag(&ctx, "retener_isr")?.unwrap_or(false);
    let iva_asked = number(&ctx, "iva_retention_pct")?;
    let isr_asked = number(&ctx, "isr_retention_pct")?;
    // `DEFAULT_RETENCION_IVA_PCT` of `config.py`; a rate that is not withheld is not looked at.
    let iva_pct = if retener_iva { percent(iva_asked.unwrap_or(Num::new(6, 0)))? } else { Num::ZERO };
    let isr_pct = if retener_isr { percent(isr_asked.unwrap_or(Num::ZERO))? } else { Num::ZERO };
    let subtotal_q = cents(subtotal)?;
    // The standard MX rate of `app/core/tax.py`.
    let iva_charged = cents(subtotal.times(Num::new(16, 2))?)?;
    let retencion_iva = share(subtotal, iva_pct)?;
    let retencion_isr = share(subtotal, isr_pct)?;
    let net_payable = cents(subtotal_q.plus(iva_charged)?.minus(retencion_iva)?.minus(retencion_isr)?)?;
    let reply = Reply::json(&Retenciones {
        country: "MX",
        subtotal: subtotal_q,
        iva_charged,
        retencion_iva_pct: iva_pct,
        retencion_iva,
        retencion_isr_pct: isr_pct,
        retencion_isr,
        net_payable,
    })?;
    Ok(change.done(reply, SILENT.0, SILENT.1))
}
