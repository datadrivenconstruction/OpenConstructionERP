// Why a bundle import was refused; overlays the shared locale bundle.
export default {
  translation: {
    "api_errors.bundle.replace_loses_rows": "Nada foi alterado. A substituição excluiria definitivamente dados que este arquivo não consegue restaurar: {{kinds}}. Importe o arquivo como um novo projeto.",
    "api_errors.bundle.replace_sealed_tender": "Nada foi alterado. O projeto tem pacotes de licitação lacrados que ainda não foram abertos ({{kinds}}), e um arquivo nunca inclui as propostas deles. Abra-os primeiro ou importe o arquivo como um novo projeto.",
    "api_errors.bundle.replace_damaged_metadata": "Nada foi alterado. Este arquivo foi criado por uma versão anterior que não salvava parte dos dados ({{kinds}}), e a substituição os apagaria. Importe o arquivo como um novo projeto.",
  },
};
