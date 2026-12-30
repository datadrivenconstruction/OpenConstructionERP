//! A submission as a person reads it, `authority_submission/service.py::render_payload`, and the
//! names of the formats and states.

use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop,
    json::truthy,
    projects,
    stored::{Record, Stored, failed},
};
use serde::Serialize;
use serde_json::{Map, Value};
use sqlx::FromRow;

const LANGUAGES: [&str; 4] = ["en", "de", "es", "ru"];

/// A code with its name in the four languages. A code without names is shown in words.
type Name = (&'static str, [&'static str; 4]);

const FORMATS: [Name; 8] = [
    (
        "minstroy_xml",
        ["Minstroy expertise XML", "Minstroy-Prüf-XML", "XML de peritaje Minstroy", "XML экспертизы Минстрой"],
    ),
    (
        "gaeb_x83",
        [
            "Tender exchange (GAEB X83)",
            "Ausschreibung (GAEB X83)",
            "Intercambio de licitación (GAEB X83)",
            "Обмен тендером (GAEB X83)",
        ],
    ),
    (
        "cobie",
        ["Asset handover (COBie)", "Anlagenübergabe (COBie)", "Entrega de activos (COBie)", "Передача активов (COBie)"],
    ),
    (
        "eplan",
        [
            "Electronic plan submission",
            "Elektronische Planeinreichung",
            "Envío de plano electrónico",
            "Электронная подача плана",
        ],
    ),
    (
        "generic_xml",
        ["Generic XML document", "Generisches XML-Dokument", "Documento XML genérico", "Универсальный XML-документ"],
    ),
    ("bauantrag_xml", ["Bauantrag Xml"; 4]),
    ("doc_package_xml", ["Doc Package Xml"; 4]),
    ("custom", ["Custom format", "Benutzerdefiniertes Format", "Formato personalizado", "Пользовательский формат"]),
];
const STATES: [Name; 6] = [
    ("draft", ["Draft", "Entwurf", "Borrador", "Черновик"]),
    ("validated", ["Validated", "Validiert", "Validado", "Проверен"]),
    ("signed_pending", ["Awaiting signature", "Signatur ausstehend", "Pendiente de firma", "Ожидает подписи"]),
    ("submitted", ["Submitted", "Eingereicht", "Enviado", "Подан"]),
    ("accepted", ["Accepted", "Angenommen", "Aceptado", "Принят"]),
    ("rejected", ["Rejected", "Abgelehnt", "Rechazado", "Отклонён"]),
];

#[derive(Serialize)]
struct Labelled {
    code: &'static str,
    label: &'static str,
}

#[derive(Serialize)]
struct Meta {
    format_keys: Vec<Labelled>,
    statuses: Vec<Labelled>,
}

/// The first two letters of `?locale=` or of the first language in the header.
fn language(query: Option<&str>, header: Option<&str>) -> usize {
    let start = |text: &str| text.trim().to_lowercase().chars().take(2).collect::<String>();
    let asked = query.map(start).filter(|code| !code.is_empty()).unwrap_or_else(|| {
        let first = header.unwrap_or_default().split([',', ';', '-']).next().unwrap_or_default();
        start(first)
    });
    LANGUAGES.iter().position(|code| *code == asked).unwrap_or(0)
}

pub(crate) async fn meta(ctx: Ctx, _: Principal) -> Outcome {
    let language = language(ctx.query("locale"), ctx.accept_language.as_deref());
    let named =
        |names: &[Name]| names.iter().map(|(code, labels)| Labelled { code: *code, label: labels[language] }).collect();
    Reply::json(&Meta { format_keys: named(&FORMATS), statuses: named(&STATES) })
}

const OTHER: Stop = Stop::Forward("a field described in another form");

/// `str.title()` of a name.
fn title(name: &str) -> Result<String, Stop> {
    if !name.is_ascii() {
        return Err(Stop::Forward("a name in another script"));
    }
    let mut inside = false;
    let words = name.chars().map(|c| {
        let shown = if inside { c.to_ascii_lowercase() } else { c.to_ascii_uppercase() };
        inside = c.is_ascii_alphabetic();
        shown
    });
    Ok(words.collect())
}

fn label(spec: &Record) -> Result<String, Stop> {
    match spec.get("label") {
        Some(Value::String(label)) if !label.is_empty() => return Ok(label.clone()),
        Some(other) if truthy(other) => return Err(OTHER),
        _ => {}
    }
    match spec.get("name") {
        None => Ok(String::new()),
        Some(Value::String(name)) => title(&name.replace('_', " ")),
        Some(_) => Err(OTHER),
    }
}

/// The parts of a record under the names people read.
fn parts(specs: &[Value], of: &Record) -> Result<Value, Stop> {
    let mut parts = Map::new();
    for spec in specs {
        let spec = spec.as_object().ok_or(OTHER)?;
        let name = spec.get("name").and_then(Value::as_str).ok_or(OTHER)?;
        parts.insert(label(spec)?, of.get(name).cloned().unwrap_or(Value::Null));
    }
    Ok(Value::Object(parts))
}

fn value(spec: &Record, kind: &str, value: &Value) -> Result<Value, Stop> {
    let fields: &[Value] = match spec.get("fields") {
        None => &[],
        Some(Value::Array(fields)) => fields,
        Some(_) => return Err(OTHER),
    };
    Ok(match (kind, value) {
        ("array", Value::Array(items)) => Value::Array(
            items
                .iter()
                .map(|item| match item {
                    Value::Object(of) if !fields.is_empty() => parts(fields, of),
                    other => Ok(other.clone()),
                })
                .collect::<Result<_, _>>()?,
        ),
        ("array", other) if truthy(other) => return Err(Stop::Forward("a list that is none")),
        ("array", _) => Value::Array(vec![]),
        ("object", Value::Object(of)) => parts(fields, of)?,
        (_, Value::Bool(yes)) => Value::from(if *yes { "Yes" } else { "No" }),
        (_, other) => other.clone(),
    })
}

/// `repr` of a text.
fn quoted(text: &str) -> Result<String, Stop> {
    let quote = if text.contains('\'') && !text.contains('"') { '"' } else { '\'' };
    let mut out = String::from(quote);
    for c in text.chars() {
        match c {
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\\' => out.push_str("\\\\"),
            c if c == quote => out.extend(['\\', c]),
            c if c == ' ' || c.is_ascii_graphic() || !c.is_ascii() && c.is_alphanumeric() => out.push(c),
            _ => return Err(Stop::Forward("a character that Python may write as a code")),
        }
    }
    out.push(quote);
    Ok(out)
}

/// `repr` of a value.
fn shown(value: &Value) -> Result<String, Stop> {
    Ok(match value {
        Value::Null => "None".to_owned(),
        Value::Bool(true) => "True".to_owned(),
        Value::Bool(false) => "False".to_owned(),
        Value::Number(number) => number.to_string(),
        Value::String(text) => quoted(text)?,
        Value::Array(items) => {
            format!("[{}]", items.iter().map(shown).collect::<Result<Vec<_>, _>>()?.join(", "))
        }
        Value::Object(fields) => {
            let pairs =
                fields.iter().map(|(name, value)| Ok::<_, Stop>(format!("{}: {}", quoted(name)?, shown(value)?)));
            format!("{{{}}}", pairs.collect::<Result<Vec<_>, Stop>>()?.join(", "))
        }
    })
}

/// `str` of a value.
fn told(value: &Value) -> Result<String, Stop> {
    if let Value::String(text) = value { Ok(text.clone()) } else { shown(value) }
}

#[derive(Serialize)]
struct Row {
    field: String,
    label: String,
    #[serde(rename = "type")]
    kind: String,
    value: Value,
}

#[derive(Serialize)]
struct Rendered {
    title: String,
    root_element: String,
    fields: Vec<Row>,
    text: String,
}

fn rendered(specs: &[Record], payload: &Record, title: String, root_element: String) -> Result<Rendered, Stop> {
    let mut fields = Vec::new();
    let mut lines = vec![title.clone(), format!("({root_element})"), String::new()];
    for spec in specs {
        let name = match spec.get("name") {
            Some(Value::String(name)) => name,
            Some(Value::Array(_) | Value::Object(_)) => return Err(OTHER),
            _ => continue,
        };
        let Some(given) = payload.get(name) else { continue };
        let kind: &str = match spec.get("type") {
            None => "string",
            Some(Value::String(kind)) => kind,
            Some(_) => return Err(OTHER),
        };
        let row =
            Row { field: name.clone(), label: label(spec)?, kind: kind.to_owned(), value: value(spec, kind, given)? };
        if let Value::Array(items) = &row.value {
            lines.push(format!("{}:", row.label));
            for (at, item) in items.iter().enumerate() {
                lines.push(format!("  {}. {}", at + 1, told(item)?));
            }
        } else {
            lines.push(format!("{}: {}", row.label, told(&row.value)?));
        }
        fields.push(row);
    }
    Ok(Rendered { title, root_element, fields, text: lines.join("\n") })
}

#[derive(FromRow)]
struct Submission {
    project_id: String,
    title: String,
    payload: Stored<Record>,
    root_element: Option<String>,
    field_spec: Option<Stored<Vec<Record>>>,
}

pub(crate) async fn read(ctx: Ctx, user: Principal) -> Outcome {
    let row: Option<Submission> = sqlx::query_as(
        "SELECT s.project_id, s.title, s.payload::text AS payload, p.root_element, p.field_spec::text AS field_spec \
           FROM oe_authority_submission_submission s \
           LEFT JOIN oe_authority_submission_profile p ON p.id = s.profile_id WHERE s.id = $1",
    )
    .bind(ctx.id("submission_id")?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let row = row.ok_or(Stop::Forward("no such submission"))?;
    projects::check(&ctx.pool, &row.project_id, &user, Rule::Shared).await?;
    let (Some(root), Some(specs)) = (row.root_element, row.field_spec) else {
        return Err(Stop::Forward("no such profile"));
    };
    Reply::json(&rendered(&specs.0, &row.payload.0, row.title, root)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn languages() {
        assert_eq!(language(None, Some("de-AT, en;q=0.5")), 1);
        assert_eq!(language(None, Some("fr, de")), 0);
        assert_eq!(language(Some(" RU-ru"), Some("de")), 3);
        assert_eq!(language(Some(" "), Some("es;q=0.1")), 2);
    }

    #[test]
    fn as_python_writes_it() {
        let value: Value = serde_json::from_str(r#"{"a":"it's","b":[null,true,1.5,"ä\n"],"c":"'\""}"#).unwrap();
        assert_eq!(shown(&value).ok().unwrap(), r#"{'a': "it's", 'b': [None, True, 1.5, 'ä\n'], 'c': '\'"'}"#);
        assert!(shown(&Value::from("\u{200b}")).is_err());
        assert_eq!(title("unit rate2x").ok().unwrap(), "Unit Rate2X");
    }
}
