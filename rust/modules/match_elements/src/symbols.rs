//! Suggested symbols for a described element: `symbol_signature.py` and `signature_match_service.py`,
//! a fixed scoring over the description sent. A description taken from a stored group stays with Python.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, State, Stop, Written, body,
};
use serde::Serialize;
use serde_json::{Map, Value};

pub(crate) fn routes(module: Module) -> Module {
    let described = Access::NoProject { permission: None, reason: "only the description sent is read" };
    module.write_body(
        "suggest_symbols",
        Method::POST,
        "/api/v1/match-elements/suggest-symbols",
        described,
        State::On,
        suggest_symbols,
    )
}

const EPS: f64 = 1e-9;

const ALIASES: [(&str, &[&str]); 6] = [
    ("length", &["length_m", "length", "len", "l"]),
    ("width", &["width_m", "width", "thickness_m", "thickness", "w"]),
    ("height", &["height_m", "height", "depth_m", "depth", "h"]),
    ("area", &["area_m2", "area", "a"]),
    ("volume", &["volume_m3", "volume", "v"]),
    ("diameter", &["diameter_m", "diameter", "dia", "nominal_size_mm", "d"]),
];

const FINGERPRINT: [&str; 9] = [
    "material",
    "material_class",
    "is_external",
    "is_loadbearing",
    "is_structural",
    "fire_rating",
    "system_type",
    "ifc_class",
    "ifc_predefined_type",
];

/// A range of one ratio: name, low, high, tolerance, weight.
type Range = (&'static str, f64, f64, f64, f64);

struct Archetype {
    symbol: &'static str,
    /// Sorted, as a factor spells them out.
    categories: &'static [&'static str],
    ranges: &'static [Range],
    /// Sorted, the order in which their factors come.
    hints: &'static [&'static str],
}

const LIBRARY: [Archetype; 8] = [
    Archetype {
        symbol: "door",
        categories: &["door", "dver", "ifcdoor", "porte", "tur"],
        ranges: &[("aspect", 1.6, 3.2, 1.2, 1.0), ("slenderness", 1.5, 3.5, 1.5, 0.8)],
        hints: &["ifc_class=ifcdoor"],
    },
    Archetype {
        symbol: "window",
        categories: &["fenetre", "fenster", "ifcwindow", "okno", "window"],
        ranges: &[("aspect", 0.6, 2.0, 1.0, 1.0), ("slenderness", 0.4, 1.6, 1.0, 0.8)],
        hints: &["ifc_class=ifcwindow", "is_external=true"],
    },
    Archetype {
        symbol: "column",
        categories: &["column", "ifccolumn", "kolonna", "pilier", "stutze"],
        ranges: &[("slenderness", 3.0, 40.0, 8.0, 1.0), ("aspect", 1.0, 2.5, 1.5, 0.4)],
        hints: &["ifc_class=ifccolumn", "is_loadbearing=true"],
    },
    Archetype {
        symbol: "beam",
        categories: &["balka", "beam", "ifcbeam", "poutre", "trager"],
        ranges: &[("aspect", 4.0, 60.0, 12.0, 1.0), ("slenderness", 0.0, 0.6, 0.6, 0.6)],
        hints: &["ifc_class=ifcbeam", "is_structural=true"],
    },
    Archetype {
        symbol: "wall",
        categories: &["ifcwall", "ifcwallstandardcase", "mur", "stena", "wall", "wand"],
        ranges: &[("aspect", 2.0, 80.0, 15.0, 0.6), ("planarity", 3.0, 200.0, 40.0, 1.0)],
        hints: &["ifc_class=ifcwall", "is_loadbearing=true"],
    },
    Archetype {
        symbol: "pipe",
        categories: &["ifcpipe", "ifcpipesegment", "pipe", "rohr", "truba", "tuyau"],
        ranges: &[("roundness", 1.0, 1.0, 0.0, 0.7), ("slenderness", 5.0, 500.0, 50.0, 1.0)],
        hints: &["ifc_class=ifcpipesegment", "system_type=pipe"],
    },
    Archetype {
        symbol: "duct",
        categories: &["duct", "gaine", "ifcduct", "ifcductsegment", "kanal", "vozduhovod"],
        ranges: &[("aspect", 1.0, 4.0, 2.0, 0.5), ("slenderness", 4.0, 400.0, 40.0, 1.0)],
        hints: &["ifc_class=ifcductsegment", "system_type=duct"],
    },
    Archetype {
        symbol: "fixture",
        categories: &[
            "armatur",
            "fixture",
            "fixturefitting",
            "furniture",
            "ifcfurnishingelement",
            "ifcsanitaryterminal",
        ],
        ranges: &[("aspect", 1.0, 2.5, 1.5, 0.6), ("slenderness", 0.3, 2.0, 1.2, 0.6)],
        hints: &["ifc_class=ifcsanitaryterminal"],
    },
];

// ── Signature ────────────────────────────────────────────────────────────────

/// A text this server folds as Python does: ASCII without unusual control characters.
fn plain(text: &str) -> Result<&str, Stop> {
    let known = |b: u8| b.is_ascii() && (!b.is_ascii_control() || matches!(b, b'\t' | b'\n' | b'\r'));
    if text.bytes().all(known) { Ok(text) } else { Err(Stop::Forward("letters which Python folds its own way")) }
}

/// `_normalize_token`.
fn token(text: &str) -> Result<String, Stop> {
    Ok(plain(text)?.to_ascii_lowercase().split_ascii_whitespace().collect::<Vec<_>>().join(" "))
}

/// The number a text begins with, `[-+]?\d*\.?\d+`.
fn leading_number(text: &str) -> Option<f64> {
    let bytes = text.as_bytes();
    let digits = |from: usize| bytes.iter().skip(from).take_while(|b| b.is_ascii_digit()).count();
    let sign = usize::from(matches!(bytes.first(), Some(b'-' | b'+')));
    let whole = digits(sign);
    let mut end = sign + whole;
    let fraction = if bytes.get(end) == Some(&b'.') { digits(end + 1) } else { 0 };
    if fraction > 0 {
        end += 1 + fraction;
    } else if whole == 0 {
        return None;
    }
    text[..end].parse().ok()
}

/// `_coerce_float`.
fn number(value: &Value) -> Result<Option<f64>, Stop> {
    let read = match value {
        Value::Number(number) => number.as_f64(),
        Value::String(text) => leading_number(plain(text)?.trim()),
        _ => None,
    };
    Ok(read.filter(|number| number.is_finite()))
}

/// A float both servers spell the same way.
fn spelled(value: f64) -> Result<f64, Stop> {
    if value == 0.0 || (1e-4..1e16).contains(&value.abs()) {
        Ok(value)
    } else {
        Err(Stop::Forward("a number Python writes with an exponent"))
    }
}

/// `round(value, 4)`.
fn four(value: f64) -> Result<f64, Stop> {
    format!("{value:.4}").parse().map_err(|_| Stop::Forward("a number that is none"))
}

#[derive(Serialize)]
struct Signature {
    category: String,
    ratios: Map<String, Value>,
    property_fingerprint: Vec<String>,
    raw_dimensions: Map<String, Value>,
}

/// `compute_signature`.
fn signature(
    category: &str,
    quantities: &Map<String, Value>,
    properties: &Map<String, Value>,
) -> Result<Signature, Stop> {
    let category = token(category)?.chars().filter(char::is_ascii_alphanumeric).collect();
    let mut dimensions: Vec<(&str, f64)> = Vec::new();
    for (name, keys) in ALIASES {
        for key in keys {
            let Some(sent) = quantities.get(*key) else { continue };
            let Some(value) = number(sent)?.filter(|value| *value > EPS) else { continue };
            dimensions.push((name, if *key == "nominal_size_mm" { value / 1000.0 } else { value }));
            break;
        }
    }
    let of = |wanted: &str| dimensions.iter().find(|(name, _)| *name == wanted).map(|(_, value)| *value);
    let ratio = |over: f64, under: f64| (under.abs() > EPS).then(|| over / under);

    let mut ratios = Map::new();
    let mut put = |name: &str, value: f64| -> Result<(), Stop> {
        ratios.insert(name.to_owned(), Value::from(spelled(four(value)?)?));
        Ok(())
    };
    let mut linear: Vec<f64> = ["length", "width", "height"].into_iter().filter_map(of).collect();
    linear.sort_by(|a, b| b.total_cmp(a));
    if let [longest, next, ..] = linear[..]
        && let Some(aspect) = ratio(longest, next)
    {
        put("aspect", aspect)?;
    }
    if let Some(height) = of("height") {
        let plan = ["length", "width", "diameter"].into_iter().map(|k| of(k).unwrap_or(0.0)).fold(0.0, f64::max);
        if let Some(slenderness) = ratio(height, plan) {
            put("slenderness", slenderness)?;
        }
    }
    if let (Some(area), Some(volume)) = (of("area"), of("volume"))
        && let Some(planarity) = ratio(area, volume)
    {
        put("planarity", planarity)?;
    }
    if of("diameter").is_some() {
        put("roundness", 1.0)?;
    }

    let mut fingerprint = Vec::new();
    for key in FINGERPRINT {
        let text = match properties.get(key) {
            None | Some(Value::Null) => continue,
            Some(Value::String(text)) if text.trim().is_empty() => continue,
            Some(Value::String(text)) => token(text)?,
            Some(Value::Bool(flag)) => flag.to_string(),
            Some(Value::Number(number)) if number.is_i64() || number.is_u64() => number.to_string(),
            Some(_) => return Err(Stop::Forward("a property Python writes its own way")),
        };
        fingerprint.push(format!("{key}={text}"));
    }
    fingerprint.sort();

    let mut raw_dimensions = Map::new();
    for (name, value) in dimensions {
        raw_dimensions.insert(name.to_owned(), Value::from(spelled(value)?));
    }
    Ok(Signature { category, ratios, property_fingerprint: fingerprint, raw_dimensions })
}

// ── Ranking ──────────────────────────────────────────────────────────────────

/// `format(value, "g")` where it needs no exponent.
fn g(value: f64) -> Result<String, Stop> {
    let unsure = || Stop::Forward("a number Python writes with an exponent");
    if value == 0.0 {
        return Ok("0".to_owned());
    }
    let scientific = format!("{value:.5e}");
    let exponent: i32 = scientific.split_once('e').and_then(|(_, e)| e.parse().ok()).ok_or_else(unsure)?;
    if !(-4..6).contains(&exponent) {
        return Err(unsure());
    }
    let places = usize::try_from(5 - exponent).map_err(|_| unsure())?;
    let fixed = format!("{value:.places$}");
    Ok(if fixed.contains('.') { fixed.trim_end_matches('0').trim_end_matches('.').to_owned() } else { fixed })
}

#[derive(Serialize)]
struct Factor {
    name: String,
    weight: f64,
    contribution: f64,
    detail: String,
}

#[derive(Serialize)]
struct Suggestion {
    symbol: &'static str,
    confidence: f64,
    confidence_band: &'static str,
    factors: Vec<Factor>,
    rank: usize,
}

/// `RatioRange.fit`.
fn fit(value: f64, low: f64, high: f64, tolerance: f64) -> f64 {
    if (low..=high).contains(&value) {
        return 1.0;
    }
    if tolerance <= EPS {
        return 0.0;
    }
    let gap = if value < low { low - value } else { value - high };
    f64::max(0.0, 1.0 - gap / tolerance)
}

fn scored(signature: &Signature, archetype: &Archetype) -> Result<Suggestion, Stop> {
    let category = signature.category.as_str();
    let cat = if category.is_empty() {
        0.0
    } else if archetype.categories.contains(&category) {
        1.0
    } else if archetype.categories.iter().any(|known| known.contains(category) || category.contains(known)) {
        0.5
    } else {
        0.0
    };
    let mut factors = Vec::new();
    if cat > 0.0 {
        let known: Vec<String> = archetype.categories.iter().map(|known| format!("'{known}'")).collect();
        let detail = format!("category '{category}' vs [{}]", known.join(", "));
        factors.push(Factor { name: "category".to_owned(), weight: 0.55, contribution: cat, detail });
    }
    let (mut total, mut weighted) = (0.0, 0.0);
    for &(name, low, high, tolerance, weight) in archetype.ranges {
        let Some(value) = signature.ratios.get(name).and_then(Value::as_f64) else { continue };
        let fitted = fit(value, low, high, tolerance);
        total += weight;
        weighted += weight * fitted;
        let detail =
            format!("{name}={} vs [{}, {}] (±{}) -> fit {fitted:.2}", g(value)?, g(low)?, g(high)?, g(tolerance)?);
        factors.push(Factor { name: format!("ratio:{name}"), weight, contribution: four(fitted)?, detail });
    }
    let ratio = if total <= 0.0 { 0.0 } else { weighted / total };
    let mut hits = 0_u32;
    for &hint in archetype.hints {
        if signature.property_fingerprint.iter().any(|token| token.contains(hint)) {
            hits += 1;
            let detail = format!("property hint '{hint}' present");
            factors.push(Factor { name: format!("keyword:{hint}"), weight: 1.0, contribution: 1.0, detail });
        }
    }
    let keyword = match u32::try_from(archetype.hints.len()) {
        Ok(of @ 1..) => f64::from(hits) / f64::from(of),
        _ => 0.0,
    };
    let confidence = (0.55 * cat + 0.30 * ratio + 0.15 * keyword).clamp(0.0, 1.0);
    // The band is read off the sum before it is rounded.
    let confidence_band = if confidence >= 0.70 {
        "high"
    } else if confidence >= 0.40 {
        "medium"
    } else {
        "low"
    };
    Ok(Suggestion { symbol: archetype.symbol, confidence: four(confidence)?, confidence_band, factors, rank: 0 })
}

/// `SignatureMatchService.suggest`.
fn ranked(signature: &Signature, top: usize, least: f64) -> Result<Vec<Suggestion>, Stop> {
    let mut all = LIBRARY.iter().map(|archetype| scored(signature, archetype)).collect::<Result<Vec<_>, _>>()?;
    all.sort_by(|a, b| b.confidence.total_cmp(&a.confidence).then(a.symbol.cmp(b.symbol)));
    all.retain(|suggestion| suggestion.confidence >= least);
    all.truncate(top);
    for (rank, suggestion) in all.iter_mut().enumerate() {
        suggestion.rank = rank;
    }
    Ok(all)
}

// ── The request ──────────────────────────────────────────────────────────────

struct Described {
    category: String,
    quantities: Map<String, Value>,
    properties: Map<String, Value>,
    top: usize,
    least: f64,
}

fn short(most: usize) -> impl Fn(&Value) -> Option<String> {
    move |value| value.as_str().filter(|text| text.chars().count() <= most).map(str::to_owned)
}

impl Input for Described {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let category = fields.get("category", short(128))?.optional().unwrap_or_default();
        let dictionary = |value: &Value| value.as_object().cloned();
        let quantities = fields.get("quantities", dictionary)?.or(Map::new())?;
        let properties = fields.get("properties", dictionary)?.or(Map::new())?;
        let session = fields.get("session_id", body::id)?.optional();
        let group = fields.get("group_key", short(500))?.optional();
        if session.is_some() && group.is_some() {
            return Err(Stop::Forward("a stored group, whose session Python authorises"));
        }
        let top = fields.get("top_k", |v| v.as_u64().filter(|top| (1..=20).contains(top)))?.or(5)?;
        let least =
            fields.get("min_confidence", |v| v.as_f64().filter(|least| (0.0..=1.0).contains(least)))?.or(0.0)?;
        let top = usize::try_from(top).map_err(|_| Stop::Forward("a count beyond counting"))?;
        Ok(Self { category, quantities, properties, top, least })
    }
}

#[derive(Serialize)]
struct Answer {
    signature: Signature,
    suggestions: Vec<Suggestion>,
    note: &'static str,
}

async fn suggest_symbols(_: Ctx, _: Principal, sent: Described, change: Change) -> Result<Written, Stop> {
    let signature = signature(&sent.category, &sent.quantities, &sent.properties)?;
    let suggestions = ranked(&signature, sent.top, sent.least)?;
    let note = "Deterministic shape-signature heuristic over structured geometry/properties. Raster computer-vision \
                symbol detection is the separate cv-pipeline service (roadmap Phase 3).";
    let reply = Reply::json(&Answer { signature, suggestions, note })?;
    Ok(change.done(reply, History::Silent("nothing is written"), Events::Silent("nothing changes")))
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn object(value: Value) -> Map<String, Value> {
        value.as_object().cloned().unwrap_or_default()
    }

    /// The factors spell out the categories as `sorted()` does.
    #[test]
    fn the_library_is_sorted() {
        for archetype in &LIBRARY {
            assert!(archetype.categories.is_sorted(), "{}", archetype.symbol);
            assert!(archetype.hints.is_sorted(), "{}", archetype.symbol);
        }
    }

    /// Values of `SignatureMatchService().suggest` for the same description.
    #[test]
    fn ranks_a_door() {
        let quantities = object(json!({"height_m": 2.1, "width": "0.9 m"}));
        let properties = object(json!({"ifc_class": "IfcDoor"}));
        let Ok(signature) = signature("Door", &quantities, &properties) else { panic!("forwarded") };
        let Ok(all) = ranked(&signature, 3, 0.0) else { panic!("forwarded") };
        let order: Vec<_> = all.iter().map(|s| (s.symbol, s.confidence)).collect();
        assert_eq!(order, [("door", 1.0), ("wall", 0.3), ("duct", 0.2917)]);
    }
}
