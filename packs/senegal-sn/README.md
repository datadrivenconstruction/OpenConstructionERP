# Senegal Construction Pack

Country pack for contractors in Senegal. It carries no code of its own: it composes neutral platform modules and data rows, and the data the WAEMU/UEMOA and OHADA states share sits in core country data so a neighbour's pack reuses it.

- Money: CFA franc (XOF), no minor unit, fixed parity 655.957 XOF per EUR, French interface (`fr`), number format fr-SN.
- TVA: 18 percent standard (tax seed `TVA`), 10 percent reduced for hotel and tourism services (`TVA_RED`). Construction works are taxed at the standard rate.
- Bill: rule set `senegal` (TVA line present, TVA rate known, whole CFA francs, DQE item numbering). The DQE is the platform's priced bill of quantities and the BPU is its schedule of unit rates (terms in the pack metadata `boq_terms`).
- Identifiers: NINEA (`tax_registration`) and RCCM (`company_register`) in the identifiers catalogue, and both as invoice mentions of a legal entity.
- Accounting: template `OHADA-SYSCOHADA` (SYSCOHADA revised) in the accounting chart data, offered to all 17 OHADA states.
- Shared for the neighbours (Cote d'Ivoire, Mali, Burkina Faso, Benin, Togo, Niger, Guinea-Bissau): `backend/app/core/country_data/uemoa_ohada.json`, read through `app.core.uemoa_ohada` (members, peg, VAT directive bands, SYSCOHADA classes, RCCM shape), the XOF currency row, the SYSCOHADA template and the RCCM identifier pattern. A neighbour pack adds its own VAT rate, tax identifier and procurement code.

## Sources and status

Every reference and figure is flagged `unconfirmed`: the instruments (Code general des impots, UEMOA directive 02/98, OHADA Uniform Acts, Code des marches publics, BCEAO parity) were cited from their published titles and could not be re-read against the primary text. A Senegalese accountant and a procurement specialist must review them before a tender or a filing relies on them. The NINEA shape is deliberately permissive for the same reason.

## Not shipped

- Prices. The Dakar cost base exists in the catalogue but is not published, and no public Senegalese rate schedule was found; the pack preloads none and invents none.
- Withholding at source on payments for services, retention and payment deadlines of the Code des marches publics, thresholds: no primary text was read.
- A national methodology, demo projects, public holidays and a Senegalese electronic invoice profile.

---

# Baupaket Senegal

Laenderpaket fuer Bauunternehmen im Senegal: CFA-Franc (XOF) ohne Nachkommastellen, TVA 18 Prozent als eigene Zeile, NINEA und RCCM als Kennungen, SYSCOHADA-Kontenplan, DQE und BPU als Leistungsverzeichnis mit Einheitspreisen. Die Daten, die die UEMOA- und OHADA-Staaten teilen (Parität 655,957, MwSt-Richtlinie, SYSCOHADA, RCCM), liegen in den gemeinsamen Laenderdaten und koennen von Nachbarpaketen genutzt werden. Alle Werte sind unbestaetigt, bis ein senegalesischer Fachmann sie geprueft hat. Preislisten sind nicht enthalten.

---

# Пакет для Сенегала

Страновой пакет для подрядчиков в Сенегале: франк КФА (XOF) без десятичных знаков, ТВА 18 процентов отдельной строкой, идентификаторы NINEA и RCCM, план счетов SYSCOHADA, DQE и BPU как ведомость объёмов с ценами и ведомость единичных расценок. Данные, общие для стран UEMOA и OHADA (паритет 655,957, директива по НДС, SYSCOHADA, формат RCCM), лежат в общих страновых данных и подходят пакетам соседних стран. Все значения не подтверждены до проверки сенегальским специалистом. Расценок в пакете нет.
