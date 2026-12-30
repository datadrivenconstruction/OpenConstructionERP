//! The productivity of a trade under given weather. It works out a figure and keeps nothing.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Written,
    body::{amount, stripped, whole},
    num::{Num, sure},
};
use serde::Serialize;

/// The limits of a trade: the rain that stops it in mm/h, the coldest and warmest it works in, the
/// wind that stops it in km/h and the share of a shift an hour of rain costs.
struct Limits {
    rain: f64,
    coldest: f64,
    warmest: f64,
    wind: f64,
    loss: f64,
}

const fn limits(rain: f64, coldest: f64, warmest: f64, wind: f64, loss: f64) -> Limits {
    Limits { rain, coldest, warmest, wind, loss }
}

/// `_TRADE_RULES` of `weather.py`; a trade that is not listed works as sitework.
fn of_trade(trade: &str) -> Limits {
    match trade {
        "concrete" => limits(2.0, 5.0, 35.0, 60.0, 1.0),
        "roofing" => limits(0.5, 2.0, 45.0, 40.0, 1.0),
        "waterproofing" => limits(0.5, 5.0, 45.0, 40.0, 1.0),
        "external_masonry" => limits(5.0, 2.0, 40.0, 50.0, 0.8),
        "steel_erection" => limits(5.0, -10.0, 40.0, 40.0, 0.4),
        "earthworks" => limits(10.0, -5.0, 45.0, 60.0, 0.8),
        "finishes_interior" => limits(999.0, -20.0, 50.0, 999.0, 0.3),
        "mep_roughin" => limits(999.0, -20.0, 50.0, 999.0, 0.05),
        _ => limits(15.0, -5.0, 45.0, 60.0, 0.8),
    }
}

struct Asked {
    trade: String,
    rain_hours: i64,
    precipitation: Option<f64>,
    temperature: Option<f64>,
    wind: Option<f64>,
    working_hours: i64,
}

/// A `float` field with its bounds. A value Python may write in another form is forwarded.
fn measure(body: &Fields, name: &'static str, least: f64, most: f64) -> Result<Option<f64>, Stop> {
    let within = |value: &serde_json::Value| {
        let value: Num = amount(value)?;
        value.float().ok().filter(|value| (least..=most).contains(value))
    };
    body.get(name, within)?.optional()?.map(sure).transpose()
}

impl Input for Asked {
    fn read(_: &Ctx, body: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            trade: body.get("trade", stripped(1, 64))?.required()?,
            rain_hours: body.get("rain_hours", whole(0, 24))?.or(0)?,
            precipitation: measure(body, "precipitation_mm", 0.0, 9999.0)?,
            temperature: measure(body, "temperature_c", -100.0, 100.0)?,
            wind: measure(body, "wind_speed_kmh", 0.0, 1000.0)?,
            working_hours: body.get("working_hours", whole(1, 24))?.or(8)?,
        })
    }
}

#[derive(Serialize)]
struct Factor {
    trade: String,
    factor: f64,
    stopped: bool,
    reason: String,
    lost_hours: f64,
}

/// `round(value, places)`: both languages round the exact binary value, halves to even.
fn rounded(value: f64, places: usize) -> f64 {
    format!("{value:.places$}").parse().unwrap_or(value)
}

/// `{:?}` writes the numbers `sure` lets through as Python writes a float.
fn work_out(asked: Asked) -> Factor {
    let rules = of_trade(&asked.trade);
    let (rain, hours) = (asked.rain_hours, asked.working_hours);
    let mut reasons = Vec::new();
    if let Some(t) = asked.temperature {
        if t < rules.coldest {
            reasons.push(format!("temperature {t:?}°C below threshold {:?}°C", rules.coldest));
        } else if t > rules.warmest {
            reasons.push(format!("temperature {t:?}°C above threshold {:?}°C", rules.warmest));
        }
    }
    if let Some(w) = asked.wind.filter(|w| *w > rules.wind) {
        reasons.push(format!("wind {w:?}km/h above threshold {:?}km/h", rules.wind));
    }
    let mean = asked.precipitation.filter(|_| rain > 0).map(|mm| mm / rain as f64);
    if let Some(mean) = mean.filter(|mean| *mean > rules.rain) {
        reasons.push(format!("rain {mean:.1}mm/h above threshold {:?}mm/h", rules.rain));
    }
    if !reasons.is_empty() {
        let reason = reasons.join("; ");
        return Factor { trade: asked.trade, factor: 0.0, stopped: true, reason, lost_hours: hours as f64 };
    }
    let factor = (1.0 - rules.loss * rain.min(hours) as f64 / hours as f64).max(0.0);
    let reason = if rain > 0 {
        format!("{rain}h of rain × loss-coefficient {:?}", rules.loss)
    } else {
        "no significant weather impact".to_owned()
    };
    Factor {
        trade: asked.trade,
        factor: rounded(factor, 4),
        stopped: false,
        reason,
        lost_hours: rounded(hours as f64 * (1.0 - factor), 2),
    }
}

async fn compute(_: Ctx, _: Principal, asked: Asked, change: Change) -> Result<Written, Stop> {
    let reply = Reply::json(&work_out(asked))?;
    Ok(change.done(reply, History::Silent("nothing is written"), Events::Silent("and nothing is published")))
}

pub fn add(module: Module) -> Module {
    module.write_body(
        "compute_productivity",
        Method::POST,
        "/api/v1/daily-diary/productivity/compute",
        Access::Permission("daily_diary.read"),
        State::On,
        compute,
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn wet_hours_take_their_share() {
        let asked = Asked {
            trade: "earthworks".to_owned(),
            rain_hours: 3,
            precipitation: Some(3.0),
            temperature: None,
            wind: None,
            working_hours: 8,
        };
        let got = work_out(asked);
        assert_eq!((got.factor, got.lost_hours, got.stopped), (0.7, 2.4, false));
        assert_eq!(got.reason, "3h of rain × loss-coefficient 0.8");
    }
}
