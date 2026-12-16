# Kostendaten: Herkunft, Lizenz, Genauigkeit und ein eigenes Länderpaket

Was ein Preis in der Kostendatenbank ist, woher er stammt, unter welchen Bedingungen Sie ihn nutzen dürfen,
wie weit man ihm trauen kann und wie Sie eine Datenbank für ein Land veröffentlichen, das wir nicht
mitliefern. Zum Laden und Importieren siehe [Eigene Kostendatenbank importieren](./cost-database-import.md);
zu den Entscheidungen beim Aufbau siehe [Regionale Kostendatenbank aufbauen](./US_COST_DATABASE_METHODOLOGY.md).

## Woher ein Preis kommt

Jede Zeile der Kostendatenbank trägt ihre Herkunft, sodass sich eine Zahl in einem Leistungsverzeichnis
immer zurückverfolgen lässt.

| Feld | Bedeutung |
|---|---|
| `source` | `cwicr` für die veröffentlichten Regionalbasen, `commercial` für eine lizenzierte Fremdbasis, `benchmark` für Referenzwerte, `custom` für Preise, die Sie oder Ihr Unternehmen erfasst haben |
| `region` | Die Region, für die der Preis gilt (Liste über `GET /api/v1/costs/regions/`) |
| `currency` | Die Währung des Preises; ein LV rechnet sie mit der eingefrorenen Wechselkurstabelle des Projekts um |
| `classification` | Die Klassifikationscodes der Zeile (zum Beispiel DIN 276 oder MasterFormat) |

Regionale Preisfaktoren und Ressourcenpreise führen einen `source`-Text und ein `effective_date`. Ein
neuerer Faktor wird angehängt, nie überschrieben; das Preisniveau einer alten Kalkulation bleibt daher
reproduzierbar. Die veröffentlichten Regionen listet `GET /api/v1/costs/available-databases/`.

## Lizenz

Drei Ebenen mit jeweils eigenen Bedingungen:

1. **Der Plattform-Code** steht unter AGPL-3.0, siehe `LICENSE`. Für Einsatzfälle, die AGPL nicht abdeckt,
   gibt es eine kommerzielle Lizenz, siehe `docs/legal/COMMERCIAL-LICENSE.md`.
2. **Die veröffentlichten Regionalbasen** werden aus den DataDrivenConstruction-Datensätzen auf Hugging Face
   geladen. Es gelten die Bedingungen auf der Datensatzseite; lesen Sie sie, bevor Sie Preise außerhalb
   Ihrer Organisation weitergeben.
3. **Preise, die Sie importieren oder eintippen**, bleiben Ihre. Sie liegen in Ihrer eigenen Datenbank und
   werden von der Plattform nirgendwohin gesendet.

Ein von Ihnen veröffentlichtes Paket trägt seine eigene Lizenz in der `pyproject.toml`; die Plattform schreibt
für Paketdaten nichts vor außer der AGPL-Co-Branding-Regel im [Partnerpaket-Leitfaden](./partner-packs/README.md).

## Genauigkeit

Ein Preis ist ein Richtwert, kein Angebot.

- Veröffentlichte Preise sind regionale Mittelwerte für eine Standardausführung. Zufahrt, Menge, Jahreszeit,
  Marktlage und die eigene Kostenbasis des Unternehmens verschieben einen echten Preis oft stärker als der
  Unterschied zwischen zwei Regionen.
- Prüfen Sie das `effective_date` des gültigen Faktors und schreiben Sie ältere Preise mit einem
  Regionalfaktor fort, bevor Sie sich darauf verlassen.
- Ressourcenbasierte Zeilen (mit Komponenten) werden aus der Ressourcenpreisliste der Region neu bepreist,
  Pauschalzeilen nicht. Eine Zeile ohne Komponenten kann ihre Zahl nicht erklären.
- Führen Sie vor der Ausgabe eines LV die Validierungsregeln aus; sie gehören zum Standard-Workflow.
- Ersetzen Sie für eine Ausschreibung die wichtigsten Preise durch Lieferantenangebote. Der ABC-Bericht eines
  LV (`GET /api/v1/boq/boqs/{boq_id}/abc-report/`) zeigt, welche Positionen etwa 80 Prozent der Kosten tragen.

## Eigenes Länderpaket bauen

Ein Paket bündelt Onboarding, Klassifikation, Vergabeprofil, Validierungsregeln und Branding eines Landes.
Preise sind getrennte Daten und werden über die Kosten-Routen geladen.

1. Erfassen Sie Preise nach den Entscheidungen der [Methodik](./US_COST_DATABASE_METHODOLOGY.md): Einheitensystem,
   Klassifikation, Währung, ein Preis je Ressource und Region, Quelle und Datum je Zeile.
2. Laden Sie sie als Katalog: eine Tabelle über die Importseite oder `POST /api/v1/costs/import/file/`, ein
   System über `POST /api/v1/costs/bulk/`. Setzen Sie `region` und `currency`.
3. Erzeugen Sie das Paket, füllen Sie das Manifest und installieren Sie es lokal gemäß
   [Eigenes Paket erstellen und installieren](./partner-packs/README.md#3a-creating-and-installing-your-own-pack)
   und der [Manifest-Referenz](./partner-packs/MANIFEST_REFERENCE.md).
4. Landesrecht, Normen und Vertragsformen gehören ins Paket, nie in den Plattformkern. Ein Ordner
   `packs/<land>*` neben den vorhandenen zeigt den Aufbau.
5. Veröffentlichen Sie es wie im Partnerpaket-Leitfaden beschrieben auf PyPI, mit eigener Lizenz sowie Quelle
   und Datum der Preise in der Paket-README.

## API-Zugriff

Die Kosten-Routen liegen unter `/api/v1/costs/`. Holen Sie ein Bearer-Token über `POST /api/v1/users/auth/login/`
und senden Sie `Authorization: Bearer <token>`. Ein API-Schlüssel (`X-API-Key`) wird nur auf den wenigen Routen
des [API-Leitfadens](./api/README.md#api-keys-headless-and-machine-to-machine-access) akzeptiert; die
Kosten-Routen gehören nicht dazu, ein geplanter Job meldet sich daher mit einem Dienstbenutzer an. Lesen
erfordert `costs.read`, das Schreiben von Preisen `costs.create`.
