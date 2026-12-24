// Why a bundle import was refused; overlays the shared locale bundle.
export default {
  translation: {
    "api_errors.bundle.replace_loses_rows": "Rien n'a été modifié. Le remplacement supprimerait définitivement des données que cette archive ne peut pas restaurer : {{kinds}}. Importez plutôt l'archive comme nouveau projet.",
    "api_errors.bundle.replace_sealed_tender": "Rien n'a été modifié. Le projet contient des lots d'appel d'offres scellés qui ne sont pas encore ouverts ({{kinds}}), et une archive ne contient jamais leurs offres. Ouvrez-les d'abord ou importez l'archive comme nouveau projet.",
    "api_errors.bundle.replace_damaged_metadata": "Rien n'a été modifié. Cette archive provient d'une version antérieure qui n'enregistrait pas une partie des données ({{kinds}}), et le remplacement les effacerait. Importez plutôt l'archive comme nouveau projet.",
  },
};
