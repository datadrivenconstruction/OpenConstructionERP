//! The vocabularies of the module with their labels, as `intl.py` words them.

use oe_core::{Ctx, Outcome, Principal, Reply};
use serde_json::{Value, json};

type Label = [&'static str; 5];

const AUTHORITY_KINDS: [Label; 5] = [
    ["state_expertise", "State expertise", "Staatliche Prüfung", "Peritaje estatal", "Государственная экспертиза"],
    ["building_control", "Building control", "Bauaufsicht", "Control de edificación", "Строительный надзор"],
    ["ahj", "Authority having jurisdiction", "Zuständige Behörde", "Autoridad competente", "Уполномоченный орган"],
    ["technical_review", "Technical review", "Technische Prüfung", "Revisión técnica", "Технический контроль"],
    ["other", "Other", "Sonstige", "Otro", "Другое"],
];
const CYCLE_STATUSES: [Label; 9] = [
    ["draft", "Draft", "Entwurf", "Borrador", "Черновик"],
    ["submitted", "Submitted", "Eingereicht", "Enviado", "Подано"],
    ["under_review", "Under review", "In Prüfung", "En revisión", "На рассмотрении"],
    ["remarks_issued", "Remarks issued", "Anmerkungen erhalten", "Observaciones emitidas", "Замечания выданы"],
    ["responding", "Responding", "In Beantwortung", "Respondiendo", "Устранение"],
    ["resubmitted", "Resubmitted", "Erneut eingereicht", "Reenviado", "Повторно подано"],
    ["approved", "Approved", "Genehmigt", "Aprobado", "Согласовано"],
    ["rejected", "Rejected", "Abgelehnt", "Rechazado", "Отклонено"],
    ["withdrawn", "Withdrawn", "Zurückgezogen", "Retirado", "Отозвано"],
];
const REMARK_CLASSIFICATIONS: [Label; 4] = [
    [
        "has_norm_ref",
        "Norm reference cited",
        "Normbezug vorhanden",
        "Referencia normativa citada",
        "Со ссылкой на норму",
    ],
    [
        "no_norm_ref_contestable",
        "No norm reference (contestable)",
        "Kein Normbezug (anfechtbar)",
        "Sin referencia normativa (impugnable)",
        "Без ссылки на норму (оспоримо)",
    ],
    ["clarification", "Clarification", "Klarstellung", "Aclaración", "Уточнение"],
    ["defect", "Defect", "Mangel", "Defecto", "Дефект"],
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
        "authority_kinds": labelled(&AUTHORITY_KINDS, &language),
        "cycle_statuses": labelled(&CYCLE_STATUSES, &language),
        "remark_statuses": ["open", "responded", "accepted", "contested", "withdrawn"],
        "remark_classifications": labelled(&REMARK_CLASSIFICATIONS, &language),
        "remark_severities": ["blocking", "major", "minor", "info"],
        "remark_decisions": ["accepted", "contested", "withdrawn"],
    }))
}
