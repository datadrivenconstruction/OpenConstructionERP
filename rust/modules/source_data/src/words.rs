//! The labels of the document types and statuses, in the four languages Python has them in.

pub(crate) struct Word {
    pub code: &'static str,
    labels: [&'static str; 4],
}

const fn word(code: &'static str, en: &'static str, de: &'static str, es: &'static str, ru: &'static str) -> Word {
    Word { code, labels: [en, de, es, ru] }
}

pub(crate) const TYPES: [Word; 8] = [
    word("permit", "Permit", "Genehmigung", "Permiso", "Разрешение"),
    word("survey", "Survey", "Vermessung", "Levantamiento", "Изыскание"),
    word("geotech", "Geotechnical report", "Baugrundgutachten", "Informe geotécnico", "Геотехнический отчёт"),
    word(
        "tech_conditions",
        "Technical conditions",
        "Technische Anschlussbedingungen",
        "Condiciones técnicas",
        "Технические условия",
    ),
    word("title_deed", "Title deed", "Eigentumsnachweis", "Título de propiedad", "Право собственности"),
    word("approval", "Approval", "Freigabe", "Aprobación", "Согласование"),
    word(
        "technical_spec",
        "Technical specification",
        "Technische Spezifikation",
        "Especificación técnica",
        "Техническое задание",
    ),
    word("other", "Other", "Sonstige", "Otro", "Другое"),
];

pub(crate) const STATUSES: [Word; 6] = [
    word("requested", "Requested", "Angefordert", "Solicitado", "Запрошен"),
    word("received", "Received", "Erhalten", "Recibido", "Получен"),
    word("verified", "Verified", "Geprüft", "Verificado", "Проверен"),
    word("expiring_soon", "Expiring soon", "Läuft bald ab", "Vence pronto", "Скоро истекает"),
    word("expired", "Expired", "Abgelaufen", "Vencido", "Истёк"),
    word("superseded", "Superseded", "Ersetzt", "Reemplazado", "Заменён"),
];

impl Word {
    pub(crate) fn label(&self, language: usize) -> &'static str {
        self.labels[language]
    }
}

/// Which of the four labels a request gets. These pages read the first two letters of `?locale=`
/// or of the first language in the header, not the language of the interface.
pub(crate) fn language(query: Option<&str>, header: Option<&str>) -> usize {
    let start = |text: &str| text.trim().to_lowercase().chars().take(2).collect::<String>();
    let asked = query.map(start).filter(|code| !code.is_empty()).unwrap_or_else(|| {
        let first = header.unwrap_or("").split([',', ';', '-']).next().unwrap_or("");
        start(first)
    });
    ["en", "de", "es", "ru"].iter().position(|code| *code == asked).unwrap_or(0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn languages() {
        assert_eq!(language(None, None), 0);
        assert_eq!(language(None, Some("de-AT, en;q=0.5")), 1);
        assert_eq!(language(None, Some("fr, de")), 0);
        assert_eq!(language(Some(" RU-ru"), Some("de")), 3);
        assert_eq!(language(Some("xx"), Some("de")), 0);
        assert_eq!(language(Some(" "), Some("es;q=0.1")), 2);
    }
}
