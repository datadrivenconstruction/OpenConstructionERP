//! The vocabularies of the module with their labels, as `intl.py` words them.

use oe_core::{Ctx, Outcome, Principal, Reply};
use serde_json::{Value, json};

type Label = [&'static str; 5];

const DISCIPLINES: [Label; 6] = [
    ["architecture", "Architecture", "Architektur", "Arquitectura", "Архитектура"],
    ["structure", "Structure", "Tragwerk", "Estructura", "Конструкции"],
    ["mep", "MEP", "TGA", "Instalaciones", "Инженерные системы"],
    ["geotech", "Geotechnical", "Geotechnik", "Geotecnia", "Геотехника"],
    ["general", "General", "Allgemein", "General", "Общий"],
    ["other", "Other", "Sonstige", "Otro", "Другое"],
];
const VISIT_STATUSES: [Label; 3] = [
    ["planned", "Planned", "Geplant", "Planificada", "Запланирован"],
    ["conducted", "Conducted", "Durchgeführt", "Realizada", "Проведён"],
    ["reported", "Reported", "Berichtet", "Informada", "Оформлен"],
];
const ENTRY_CATEGORIES: [Label; 5] = [
    ["conformance", "Conformance", "Konformität", "Conformidad", "Соответствие"],
    ["deviation", "Deviation", "Abweichung", "Desviación", "Отклонение"],
    ["hidden_works", "Hidden works", "Verdeckte Arbeiten", "Trabajos ocultos", "Скрытые работы"],
    ["instruction", "Instruction", "Anweisung", "Instrucción", "Предписание"],
    ["motivated_refusal", "Motivated refusal", "Begründete Ablehnung", "Rechazo motivado", "Мотивированный отказ"],
];
const ENTRY_STATUSES: [Label; 4] = [
    ["open", "Open", "Offen", "Abierta", "Открыта"],
    ["addressed", "Addressed", "Bearbeitet", "Atendida", "Устранена"],
    ["refused_motivated", "Refused (motivated)", "Begründet abgelehnt", "Rechazada (motivada)", "Мотивированный отказ"],
    ["closed", "Closed", "Geschlossen", "Cerrada", "Закрыта"],
];

/// `?locale=` is read by its first two letters here, not as the interface language is.
fn asked(ctx: &Ctx) -> String {
    let query = ctx.query("locale").map(|value| value.trim().to_lowercase()).filter(|value| !value.is_empty());
    query.map_or_else(|| ctx.language.to_owned(), |value| value.chars().take(2).collect())
}

fn labelled(rows: &[Label], language: &str) -> Vec<Value> {
    let at = match language {
        "de" => 2,
        "es" => 3,
        "ru" => 4,
        _ => 1,
    };
    rows.iter().map(|row| json!({ "code": row[0], "label": row[at] })).collect()
}

pub(crate) async fn get_meta(ctx: Ctx, _: Principal) -> Outcome {
    let language = asked(&ctx);
    Reply::json(&json!({
        "disciplines": labelled(&DISCIPLINES, &language),
        "visit_statuses": labelled(&VISIT_STATUSES, &language),
        "entry_categories": labelled(&ENTRY_CATEGORIES, &language),
        "entry_statuses": labelled(&ENTRY_STATUSES, &language),
    }))
}
