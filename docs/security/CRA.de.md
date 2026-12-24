# Vorbereitung auf den Cyber Resilience Act

Sprachen: [English](CRA.md) | Deutsch | [Русский](CRA.ru.md)

Diese Seite beschreibt, wie OpenConstructionERP die Produktpflichten der
Verordnung (EU) 2024/2847 (Cyber Resilience Act, CRA) für die kommerzielle
Edition erfüllt. Der Meldeprozess für Schwachstellen steht in
[SECURITY.md](../../SECURITY.md).

## Was das Produkt ist

OpenConstructionERP ist Software für Kalkulation und Kostensteuerung im Bauwesen.
Sie wird aus einer Codebasis in drei Formen ausgeliefert:

- als Python-Paket (`pip install openconstructionerp`) und Container-Image, das
  Sie auf eigenen Servern mit PostgreSQL betreiben;
- als Desktop-Anwendung für Windows, Linux und macOS (Tauri-Hülle um dasselbe
  Backend);
- als Web-Oberfläche, die beide ausliefern.

Hersteller ist DataDrivenConstruction. Kontakt für Produktfragen:
info@datadrivenconstruction.io. Sicherheitsmeldungen nehmen wir nur über die
private Meldefunktion von GitHub an (siehe unten).

## Software-Stückliste (SBOM)

Jedes GitHub-Release enthält die Stücklisten seiner drei Bauteile. Die
Release-Pipeline erzeugt sie aus dem getaggten Quellstand:

| Datei am Release               | Inhalt                                                  | Format          |
|--------------------------------|---------------------------------------------------------|-----------------|
| `sbom-backend.cdx.json`        | Python-Pakete, die das Wheel installiert                | CycloneDX 1.6   |
| `sbom-frontend.cdx.json`       | npm-Produktionsabhängigkeiten aus `package-lock.json`   | CycloneDX 1.6   |
| `sbom-desktop.cdx.json`        | Rust-Crates aus der `Cargo.lock` der Desktop-Anwendung  | CycloneDX 1.6   |
| `sbom-*.spdx.json`             | Dieselben drei, abgeleitet                              | SPDX 2.3        |

Jede Datei nennt Produkt, Version, Hersteller und Kontaktadresse. Komponenten
tragen Name, Version, Package-URL und, soweit die Paketquelle sie liefert,
Lizenzen, Hashes und Lieferant. Liefert die Quelle keinen Wert, bleibt das Feld
leer und wird nicht geraten. Die Release-Dateien sind in `SHA256SUMS` aufgeführt,
das mit Sigstore signiert ist (`SHA256SUMS.sig`, `SHA256SUMS.pem`).

Dieselben Dateien erzeugen Sie selbst mit `scripts/sbom_generate.sh`.

## Updates

- Sicherheitskorrekturen erscheinen als Patch-Releases der aktuellen
  Release-Linie. Sie sind für jede unterstützte Version kostenlos.
- Desktop- und Server-Installationen prüfen auf neue Versionen und zeigen die
  Release Notes. Container-Nutzer ziehen das neue Tag, Python-Nutzer führen
  `pip install --upgrade openconstructionerp` aus.
- Jede Sicherheitsmeldung nennt die korrigierte Version. Wir veröffentlichen sie
  als GitHub Security Advisory mit CVE, damit Scanner sie finden.
- Ein täglicher Scan der Abhängigkeiten auf dem Hauptzweig läuft in der CI und
  berichtet in der Job-Zusammenfassung. Dependabot hält die Abhängigkeiten aktuell.

## Supportzeitraum

Das Produkt wird fünf Jahre ab dem Inverkehrbringen unterstützt, oder länger,
wenn ein Kundenvertrag das vorsieht. Sicherheitskorrekturen erscheinen kostenlos
in der aktuellen Version; Upgrades innerhalb des Produkts sind kostenlos und
behalten alle Daten, Kunden bleiben also durch Aktualisieren abgesichert.
Kritische Korrekturen werden zusätzlich sechs Monate lang in die vorherige
Nebenversion übernommen. Das Ende des Supportzeitraums wird mindestens sechs
Monate vorher in den Versionshinweisen angekündigt.

## Schwachstellen melden

Eröffnen Sie ein
[privates Advisory auf GitHub](https://github.com/datadrivenconstruction/OpenConstructionERP/security/advisories/new). Wir bestätigen den Eingang innerhalb von 24 Stunden. Bei
aktiv ausgenutzten Schwachstellen melden wir über die zentrale Meldeplattform an
CSIRT und ENISA: Frühwarnung innerhalb von 24 Stunden, Meldung innerhalb von
72 Stunden, Abschlussbericht binnen 14 Tagen nach Verfügbarkeit einer Korrektur.
Einzelheiten: [SECURITY.md](../../SECURITY.md).
