// Why a bundle import was refused; overlays the shared locale bundle.
export default {
  translation: {
    "api_errors.bundle.replace_loses_rows": "Es wurde nichts geändert. Das Ersetzen würde Daten endgültig löschen, die dieses Archiv nicht wiederherstellen kann: {{kinds}}. Importieren Sie das Archiv stattdessen als neues Projekt.",
    "api_errors.bundle.replace_sealed_tender": "Es wurde nichts geändert. Das Projekt enthält versiegelte Vergabepakete, die noch nicht geöffnet sind ({{kinds}}), und ein Archiv enthält deren Angebote nie. Öffnen Sie sie zuerst oder importieren Sie das Archiv als neues Projekt.",
    "api_errors.bundle.replace_damaged_metadata": "Es wurde nichts geändert. Dieses Archiv stammt aus einer früheren Version, die einen Teil der Daten nicht gespeichert hat ({{kinds}}), und das Ersetzen würde sie löschen. Importieren Sie das Archiv stattdessen als neues Projekt.",
  },
};
