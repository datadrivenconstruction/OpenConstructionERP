// Why a bundle import was refused; overlays the shared locale bundle.
export default {
  translation: {
    "api_errors.bundle.replace_loses_rows": "Non è stato modificato nulla. La sostituzione eliminerebbe definitivamente dati che questo archivio non può ripristinare: {{kinds}}. Importa invece l'archivio come nuovo progetto.",
    "api_errors.bundle.replace_sealed_tender": "Non è stato modificato nulla. Il progetto contiene pacchetti di gara sigillati non ancora aperti ({{kinds}}), e un archivio non contiene mai le relative offerte. Aprili prima oppure importa l'archivio come nuovo progetto.",
    "api_errors.bundle.replace_damaged_metadata": "Non è stato modificato nulla. Questo archivio è stato creato da una versione precedente che non salvava una parte dei dati ({{kinds}}), e la sostituzione li cancellerebbe. Importa invece l'archivio come nuovo progetto.",
  },
};
