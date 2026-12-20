# E-invoicing in Germany from 1 January 2027

English | [Deutsch](#deutsch) | [Русский](#русский)

## English

### What changes on 1 January 2027

- Since 1 January 2025 every German business must be able to **receive** a structured e-invoice for a domestic B2B supply. A PDF by email no longer counts as an invoice for the receiver.
- From **1 January 2027** companies with a prior-year turnover above 800,000 EUR must also **issue** structured e-invoices for domestic B2B supplies. Smaller companies follow on 1 January 2028.
- A structured e-invoice follows EN 16931: **XRechnung** (XML, CII or UBL) or **ZUGFeRD / Factur-X** at the EN 16931 profile or higher (a PDF with the XML embedded). A plain PDF is not an e-invoice.
- Partial (Abschlag) and final (Schluss) invoices, credit notes and reverse-charged construction services (section 13b UStG) are all covered.
- Tax advice and the exact thresholds are your accountant's call. This page describes what the platform does.

### Issue an invoice

1. Open **Finance > Invoices**, pick a receivable invoice and click the e-invoice action on its row.
2. Choose the format. **XRechnung 3.0** (CII) is the default. Other choices: XRechnung (UBL), ZUGFeRD 2.4 and Factur-X (XML, or a hybrid PDF with the XML inside), plain EN 16931 and Peppol.
3. The check runs at once and lists what is missing before you issue. Red items block the export, yellow ones are advice.
4. Click **Download XML** (or **Download PDF** for the hybrid). Send the XML to your customer by email, upload it to the customer's portal (public bodies use ZRE or OZG-RE with a Leitweg-ID) or send it over Peppol.

What the check looks for:

| Field | Where you set it |
| --- | --- |
| Seller name, address, VAT id or tax number | E-invoice settings |
| Seller contact person, phone and email | E-invoice settings |
| Seller bank account (IBAN) | E-invoice settings |
| Buyer address and electronic address (email) | The contact the invoice bills |
| Buyer reference, the Leitweg-ID for public bodies | The invoice, field "Buyer reference" |
| Delivery date or performance period | The invoice e-invoice data (`delivery_date`, `period_start`, `period_end`) |
| Document type | `type_code`: 380 invoice, 326 partial, 875 partial construction, 876 partial final construction, 877 final construction, 381 credit note |
| Earlier invoices deducted by a final invoice | `preceding_invoices`: number, date and `deducted_amount` (gross) per earlier invoice |
| Reverse charge, section 13b | Line VAT category `AE` plus the exemption reason on the invoice |

A final invoice states the whole performance, then deducts the earlier partial invoices as the paid amount. The earlier invoice numbers go into the document (BG-3), so the receiver can match them.

### Attach the quantity take-off (GAEB X31)

A construction invoice is often checked against its take-off. Add it under `supporting_documents` in the invoice e-invoice data: `id` (file name), `description`, `mime_code` and `content_base64`.

- A **GAEB X31** is XML. EN 16931 lets an invoice embed only PDF, PNG, JPEG, CSV, XLSX and ODS (rule BR-CL-24), and XRechnung allows XML only in its Extension. So the X31 is **named** in the invoice XML (BG-24), and the **hybrid PDF** (ZUGFeRD / Factur-X) carries the file itself as an additional attachment.
- For XML-only XRechnung, send the X31 beside the invoice (same email or portal upload); the invoice names it so the receiver can match them.
- A PDF take-off sheet (Aufmaßblatt) is embedded in the XML itself.

### Send over Peppol

Peppol needs a contract with a certified Access Point provider. The platform is prepared for one (a provider-neutral connector) but does not include a provider; your administrator chooses one (comparison: `docs/peppol-access-points.md`). Until then, send the XML by email or upload it to the customer's portal.

### How the files are checked

Every change to the e-invoice code runs the official **KoSIT validator** (XRechnung 3.0.2 rules) over sample construction invoices in five formats (XRechnung CII and UBL, ZUGFeRD, Factur-X, EN 16931): retention, advance, partial, final with deductions, reverse charge, credit note and an X31 attachment, in CII and UBL. Factur-X, ZUGFeRD and plain EN 16931 files go through the KoSIT EN 16931 rules, and the hybrid PDFs and their XML through the **Factur-X** EN 16931 schema (the factur-x 7.10 library ships Factur-X 1.09, which reads every ZUGFeRD 2.4 / Factur-X 1.08 file). A rule that only warns, such as BR-DE-17 on an advance invoice (386), does not stop a file.

### Receive an invoice

Supplier invoices are captured in **Finance > Invoice inbox**. Upload an XRechnung or ZUGFeRD file (XML or PDF with embedded XML). The platform reads the number, date, parties, net, VAT and total, and shows them as a draft that a person reviews and confirms. Nothing is posted automatically.

### Checking a file yourself

`scripts/kosit_validate.py` runs the official XRechnung rules (schema plus EN 16931 and XRechnung schematron) without Java. Set `XRECHNUNG_VALIDATOR_DIR` to the unpacked KoSIT configuration bundle and install `saxonche` and `lxml`.

## Deutsch

### Was sich zum 1. Januar 2027 ändert

- Seit dem 1. Januar 2025 muss jedes deutsche Unternehmen eine strukturierte E-Rechnung für inländische B2B-Umsätze **empfangen** können. Ein PDF per E-Mail gilt für den Empfänger nicht mehr als Rechnung.
- Ab dem **1. Januar 2027** müssen Unternehmen mit einem Vorjahresumsatz über 800.000 EUR strukturierte E-Rechnungen für inländische B2B-Umsätze auch **ausstellen**. Kleinere Unternehmen folgen am 1. Januar 2028.
- Eine strukturierte E-Rechnung folgt der EN 16931: **XRechnung** (XML, CII oder UBL) oder **ZUGFeRD / Factur-X** im Profil EN 16931 oder höher (ein PDF mit eingebettetem XML). Ein reines PDF ist keine E-Rechnung.
- Abschlags- und Schlussrechnungen, Gutschriften und Bauleistungen mit Steuerschuldnerschaft des Leistungsempfängers (§ 13b UStG) sind eingeschlossen.
- Steuerliche Beratung und genaue Schwellen sind Sache Ihres Steuerberaters. Diese Seite beschreibt, was die Plattform tut.

### Rechnung ausstellen

1. Öffnen Sie **Finanzen > Rechnungen**, wählen Sie eine Ausgangsrechnung und klicken Sie in der Zeile auf die E-Rechnungs-Aktion.
2. Wählen Sie das Format. **XRechnung 3.0** (CII) ist voreingestellt. Weitere: XRechnung (UBL), ZUGFeRD 2.4 und Factur-X (XML oder Hybrid-PDF mit eingebettetem XML), reines EN 16931 und Peppol.
3. Die Prüfung läuft sofort und zeigt vor dem Ausstellen, was fehlt. Rote Punkte sperren den Export, gelbe sind Hinweise.
4. Klicken Sie auf **XML herunterladen** (oder **PDF herunterladen** für das Hybrid-PDF). Senden Sie das XML per E-Mail, laden Sie es im Portal des Kunden hoch (öffentliche Auftraggeber: ZRE oder OZG-RE mit Leitweg-ID) oder übertragen Sie es über Peppol.

Was die Prüfung verlangt:

| Feld | Wo Sie es setzen |
| --- | --- |
| Name, Adresse, USt-IdNr. oder Steuernummer des Verkäufers | E-Rechnungs-Einstellungen |
| Ansprechpartner, Telefon und E-Mail des Verkäufers | E-Rechnungs-Einstellungen |
| Bankverbindung (IBAN) des Verkäufers | E-Rechnungs-Einstellungen |
| Adresse und elektronische Adresse (E-Mail) des Käufers | Der Kontakt, an den die Rechnung geht |
| Käuferreferenz, bei öffentlichen Auftraggebern die Leitweg-ID | Die Rechnung, Feld "Käuferreferenz" |
| Lieferdatum oder Leistungszeitraum | E-Rechnungsdaten der Rechnung (`delivery_date`, `period_start`, `period_end`) |
| Dokumenttyp | `type_code`: 380 Rechnung, 326 Teilrechnung, 875 Abschlagsrechnung Bau, 876 Teilschlussrechnung Bau, 877 Schlussrechnung Bau, 381 Gutschrift |
| Von der Schlussrechnung abgezogene Rechnungen | `preceding_invoices`: Nummer, Datum und `deducted_amount` (brutto) je Rechnung |
| Reverse Charge, § 13b | USt-Kategorie `AE` je Position plus Befreiungsgrund auf der Rechnung |

Die Schlussrechnung nennt die Gesamtleistung und zieht die früheren Abschlagsrechnungen als bezahlten Betrag ab. Die Nummern der früheren Rechnungen stehen im Dokument (BG-3), damit der Empfänger sie zuordnen kann.

### Aufmaß anhängen (GAEB X31)

Eine Bauleistungsrechnung wird oft gegen das Aufmaß geprüft. Hinterlegen Sie es in den E-Rechnungsdaten der Rechnung unter `supporting_documents`: `id` (Dateiname), `description`, `mime_code` und `content_base64`.

- Ein **GAEB X31** ist XML. EN 16931 erlaubt eingebettet nur PDF, PNG, JPEG, CSV, XLSX und ODS (Regel BR-CL-24), XRechnung erlaubt XML nur in der Extension. Deshalb wird das X31 im Rechnungs-XML **benannt** (BG-24), und das **Hybrid-PDF** (ZUGFeRD / Factur-X) trägt die Datei selbst als zusätzlichen Anhang.
- Bei reiner XRechnung senden Sie das X31 neben der Rechnung (gleiche E-Mail oder Portal-Upload); die Rechnung nennt die Datei, damit der Empfänger sie zuordnen kann.
- Ein Aufmaßblatt als PDF wird direkt in das XML eingebettet.

### Über Peppol senden

Für Peppol brauchen Sie einen Vertrag mit einem zertifizierten Access-Point-Anbieter. Die Plattform ist dafür vorbereitet (anbieterneutrale Schnittstelle), bringt aber keinen Anbieter mit; Ihr Administrator wählt einen aus (Vergleich: `docs/peppol-access-points.md`). Bis dahin senden Sie das XML per E-Mail oder laden es im Portal des Kunden hoch.

### Wie die Dateien geprüft werden

Jede Änderung am E-Rechnungs-Code läuft durch den offiziellen **KoSIT-Validator** (Regeln XRechnung 3.0.2) mit Musterrechnungen aus dem Bau in fünf Formaten (XRechnung CII und UBL, ZUGFeRD, Factur-X, EN 16931): Einbehalt, Anzahlung, Abschlag, Schlussrechnung mit Abzügen, §13b, Gutschrift und X31-Anhang, jeweils in CII und UBL. Factur-X-, ZUGFeRD- und reine EN-16931-Dateien laufen durch die KoSIT-Regeln für EN 16931, die Hybrid-PDFs und ihr XML durch das EN-16931-Schema von **Factur-X** (die Bibliothek factur-x 7.10 enthält Factur-X 1.09, das jede Datei nach ZUGFeRD 2.4 / Factur-X 1.08 liest). Eine Regel, die nur warnt, etwa BR-DE-17 bei einer Anzahlungsrechnung (386), hält eine Datei nicht auf.

### Rechnung empfangen

Eingangsrechnungen erfassen Sie unter **Finanzen > Rechnungseingang**. Laden Sie eine XRechnung- oder ZUGFeRD-Datei hoch (XML oder PDF mit eingebettetem XML). Die Plattform liest Nummer, Datum, Parteien, Netto, USt und Summe und zeigt sie als Entwurf, den eine Person prüft und bestätigt. Es wird nichts automatisch gebucht.

### Eine Datei selbst prüfen

`scripts/kosit_validate.py` führt die offiziellen XRechnung-Regeln (Schema sowie EN-16931- und XRechnung-Schematron) ohne Java aus. Setzen Sie `XRECHNUNG_VALIDATOR_DIR` auf das entpackte KoSIT-Konfigurationspaket und installieren Sie `saxonche` und `lxml`.

## Русский

### Что меняется с 1 января 2027

- С 1 января 2025 каждая немецкая компания обязана уметь **получать** структурированный электронный счёт по внутренним B2B-поставкам. PDF по почте для получателя счётом больше не считается.
- С **1 января 2027** компании с оборотом за предыдущий год выше 800 000 EUR обязаны также **выставлять** структурированные электронные счета по внутренним B2B-поставкам. Более мелкие компании переходят 1 января 2028.
- Структурированный счёт соответствует EN 16931: **XRechnung** (XML, CII или UBL) или **ZUGFeRD / Factur-X** в профиле EN 16931 и выше (PDF со встроенным XML). Обычный PDF электронным счётом не является.
- Авансовые и итоговые счета, кредит-ноты и строительные услуги с обратным начислением НДС (§ 13b UStG) охвачены.
- Налоговые консультации и точные пороги остаются за вашим налоговым консультантом. Здесь описано, что делает платформа.

### Как выставить счёт

1. Откройте **Финансы > Счета**, выберите исходящий счёт и нажмите действие электронного счёта в его строке.
2. Выберите формат. По умолчанию **XRechnung 3.0** (CII). Также: XRechnung (UBL), ZUGFeRD 2.4 и Factur-X (XML или гибридный PDF со встроенным XML), чистый EN 16931 и Peppol.
3. Проверка запускается сразу и до выставления показывает, чего не хватает. Красные пункты блокируют экспорт, жёлтые это рекомендации.
4. Нажмите **Скачать XML** (или **Скачать PDF** для гибридного PDF). Отправьте XML клиенту по почте, загрузите в его портал (госзаказчики: ZRE или OZG-RE с Leitweg-ID) или передайте через Peppol.

Что проверяется:

| Поле | Где задаётся |
| --- | --- |
| Название, адрес, USt-IdNr. или налоговый номер продавца | Настройки электронного счёта |
| Контактное лицо, телефон и почта продавца | Настройки электронного счёта |
| Банковский счёт продавца (IBAN) | Настройки электронного счёта |
| Адрес и электронный адрес (почта) покупателя | Контакт, которому выставлен счёт |
| Ссылка покупателя, для госзаказчиков Leitweg-ID | Счёт, поле "Ссылка покупателя" |
| Дата поставки или период выполнения | Данные электронного счёта (`delivery_date`, `period_start`, `period_end`) |
| Тип документа | `type_code`: 380 счёт, 326 частичный, 875 авансовый строительный, 876 частично-итоговый строительный, 877 итоговый строительный, 381 кредит-нота |
| Счета, вычитаемые из итогового | `preceding_invoices`: номер, дата и `deducted_amount` (брутто) для каждого |
| Обратное начисление, § 13b | Категория НДС `AE` в строках и основание освобождения в счёте |

Итоговый счёт показывает всю выполненную работу и вычитает прежние авансовые счета как оплаченную сумму. Номера прежних счетов попадают в документ (BG-3), чтобы получатель мог их сопоставить.

### Приложить обмер (GAEB X31)

Строительный счёт часто проверяют по обмеру. Добавьте его в e-данные счёта в `supporting_documents`: `id` (имя файла), `description`, `mime_code` и `content_base64`.

- **GAEB X31** — это XML. EN 16931 разрешает встраивать только PDF, PNG, JPEG, CSV, XLSX и ODS (правило BR-CL-24), XRechnung допускает XML только в Extension. Поэтому X31 **упоминается** в XML счёта (BG-24), а сам файл несёт **гибридный PDF** (ZUGFeRD / Factur-X) как дополнительное вложение.
- Для XRechnung без PDF отправьте X31 вместе со счётом (то же письмо или загрузка в портал); счёт называет файл, чтобы получатель их сопоставил.
- PDF-лист обмера встраивается прямо в XML.

### Отправка через Peppol

Для Peppol нужен договор с сертифицированным провайдером Access Point. Платформа готова к подключению (нейтральный интерфейс), но провайдера не включает; его выбирает администратор (сравнение: `docs/peppol-access-points.md`). До этого отправляйте XML по почте или через портал клиента.

### Как проверяются файлы

Каждое изменение кода e-счетов прогоняется через официальный **валидатор KoSIT** (правила XRechnung 3.0.2) на образцах строительных счетов в пяти форматах (XRechnung CII и UBL, ZUGFeRD, Factur-X, EN 16931): удержание, аванс, промежуточный, окончательный с вычетами, §13b, кредит-нота и вложение X31, в CII и UBL. Файлы Factur-X, ZUGFeRD и чистого EN 16931 проходят правила KoSIT для EN 16931, а гибридные PDF и их XML — схему EN 16931 **Factur-X** (библиотека factur-x 7.10 содержит Factur-X 1.09, которая читает любой файл ZUGFeRD 2.4 / Factur-X 1.08). Правило-предупреждение, например BR-DE-17 для авансового счёта (386), файл не останавливает.

### Как получить счёт

Счета поставщиков принимаются в **Финансы > Входящие счета**. Загрузите файл XRechnung или ZUGFeRD (XML или PDF со встроенным XML). Платформа считывает номер, дату, стороны, нетто, НДС и итог и показывает черновик, который человек проверяет и подтверждает. Автоматически ничего не проводится.

### Проверить файл самостоятельно

`scripts/kosit_validate.py` запускает официальные правила XRechnung (схема, а также schematron EN 16931 и XRechnung) без Java. Укажите в `XRECHNUNG_VALIDATOR_DIR` распакованный пакет конфигурации KoSIT и установите `saxonche` и `lxml`.
