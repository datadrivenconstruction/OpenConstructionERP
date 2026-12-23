// E-invoice strings; they overlay the shared locale bundle of the same language.
export default {
  translation: {
    "einvoice.profile.zugferd": "ZUGFeRD 2.4",
    "einvoice.profile.facturx": "Factur-X 1.08",
    "data_paths.why.einvoice": "Biblioteca de faturação eletrónica EN 16931 com API autónoma de validation e geração. Suporta as sintaxes CII (ZUGFeRD 2.4, Factur-X 1.08, XRechnung 3.0) e UBL (Peppol BIS Billing 3.0). O módulo de finanças usa esta biblioteca para gerar as faturas guardadas; este módulo expõe as mesmas capacidades como API autónoma para integrações e validation de ensaio.",
    "howto.finance.tip.2": "Notas eletrônicas: a ação de e-fatura em uma linha de fatura emite XRechnung ou ZUGFeRD 2.4 e a verifica antes; uma medição GAEB X31 pode ir junto. Na Alemanha, empresas com faturamento acima de 800.000 EUR devem emiti-las a partir de 1º de janeiro de 2027 - veja o guia docs/e-invoicing-germany-2027.md.",
  },
};
