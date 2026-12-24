# Projekt exportieren und importieren

Ein Projektpaket (`.ocep`) bringt ein Projekt auf eine andere Installation oder bewahrt eine Kopie.

## Export

Öffnen Sie **Projektdateien**, **Exportieren**, wählen Sie den Umfang (**Nur Metadaten**, **Dokumente**, **BIM-Modelle**, **DWG-Zeichnungen** oder **Gesamtprojekt**), dann **Vorschau** und **Paket herunterladen**. Sie müssen Eigentümer des Projekts oder Administrator sein.

## Import

**Importieren** wählen, Datei auswählen und Modus festlegen:

- **Neues Projekt anlegen**: die sicherste Variante. Vorhandenes bleibt unverändert.
- **In bestehendes Projekt zusammenführen**: ergänzt Datensätze, vorhandene werden übersprungen.
- **Bestehendes Projekt ersetzen**: löscht die vom Paket verwalteten Datensätze des Zielprojekts und importiert dann. Unwiderruflich.

Zusammenführen und Ersetzen verlangen das Eigentum am Zielprojekt (oder die Rolle Administrator). Ein neues Projekt anlegen verlangt mindestens die Rolle Bearbeiter.

## Hinweis für Administratoren: nach dem Update auf 21.1.0 neu exportieren

Pakete früherer Versionen **enthalten keine LV-Positionen, Zuschläge, Terminplanvorgänge und Metadaten**, obwohl der Export Erfolg meldete. Sicherungen früherer Versionen enthalten die Metadaten ebenfalls nicht.

Nach dem Update:

1. Jedes als Paket aufbewahrte Projekt erneut exportieren.
2. Eine neue Sicherung erstellen.
3. Alte Dateien nur als letzte Rückfallebene behalten.

Beim Import eines alten Pakets wird gemeldet, was fehlt. **Bestehendes Projekt ersetzen** wird abgelehnt, wenn dabei Positionen, Zuschläge oder Vorgänge gelöscht würden, die das alte Paket nicht wiederherstellen kann. Importieren Sie es dann als neues Projekt.
