// E-invoice strings; they overlay the shared locale bundle of the same language.
export default {
  translation: {
    "einvoice.profile.zugferd": "ZUGFeRD 2.4",
    "einvoice.profile.facturx": "Factur-X 1.08",
    "data_paths.why.einvoice": "Библиотека электронных счетов по EN 16931 с отдельным API валидации и генерации. Поддерживает синтаксисы CII (ZUGFeRD 2.4, Factur-X 1.08, XRechnung 3.0) и UBL (Peppol BIS Billing 3.0). Финансовый модуль использует библиотеку для отображения сохранённых счетов; этот модуль предоставляет те же возможности как самостоятельный API для интеграций и пробной проверки.",
    "howto.finance.tip.2": "Электронные счета: действие «e-счёт» в строке счёта формирует XRechnung или ZUGFeRD 2.4 и заранее проверяет его; к нему можно приложить обмер GAEB X31. В Германии компании с оборотом выше 800 000 EUR обязаны выставлять e-счета с 1 января 2027 - см. руководство docs/e-invoicing-germany-2027.md.",
  },
};
