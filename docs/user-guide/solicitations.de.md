# Ausschreibungen, Angebote und Bietungsbürgschaften

Ein Datensatz je Ausschreibung, bevor es ein Projekt gibt: die Entscheidung zu bieten, die Angebote, die Zuschläge je Los, Ihre Vorkalkulation, die Bietungsbürgschaften und die dadurch belegte Bürgschaftskapazität.

Öffnen Sie **Kaufmännisches**, **Ausschreibungen** (`/tendering/solicitations`). Der Menüeintrag erscheint im erweiterten Modus.

## Ausschreibung erfassen

1. **Titel**, **Auftraggeber** und **Währung** eingeben, dann **Neue Ausschreibung**.
2. Mit **Kalkulation freigeben** erlauben Sie Kalkulationsaufwand. Das ist noch keine Entscheidung zu bieten.
3. **Bieten** oder **Nicht bieten** wählen. **Nicht bieten** verlangt einen **Grund**.
4. **Unser Ergebnis** eintragen, sobald es feststeht.

## Angebote und Zuschläge

Im Reiter **Angebote** **Bieter**, **Betrag** und **Rang** eintragen, beim eigenen Angebot **Unser Angebot** ankreuzen und **Speichern**. Ist der Betrag unbekannt, lassen Sie das Feld leer. Die Seite zeigt das niedrigste Angebot. Unter **Zuschläge je Los** Los und Auftragnehmer eintragen; erneutes Speichern desselben Loses ersetzt den Eintrag.

## Vorkalkulation

1. Nach der Freigabe im Reiter **Kalkulation** auf **Neue Revision** klicken.
2. Positionen mit Typ, Beschreibung, Einheit, Menge und Kosten je Einheit oder mit einem Betrag hinzufügen. Positionen ohne Preis werden als **Positionen ohne Preis** gezählt.
3. **Genehmigen**, dann ein Projekt wählen und **In Projekt übernehmen**: Aus der Revision entsteht ein Leistungsverzeichnis.

## Bietungsbürgschaften und Bürgschaftskapazität

Im Reiter **Bietungsbürgschaften**:

1. Bürgschaftsrahmen erfassen: **Bürge**, **Gesamtlimit**, **Limit je Auftrag**, **Rahmen bestätigt am**, dann **Bürgschaftsrahmen hinzufügen**. Eine Bestätigung, die älter als 90 Tage ist, wird als **Bestätigung ist veraltet** markiert.
2. Bürgschaft erfassen: Referenz, Bürge (gleiche Währung wie die Ausschreibung), Beträge, **Avalprämie**, **Reserviert**, Ablaufdatum, dann **Bietungsbürgschaft erfassen**. Der reservierte Betrag belegt den Rahmen; ohne ihn zählt die Bürgschaftssumme.
3. Kann die Bürgschaft zurückgegeben werden, **Freigabe beantragen**. Die Kapazität wird erst nach **Bürge hat Freigabe bestätigt** wieder frei. Hinweise markieren abgelaufene Bürgschaften, solche, die vor der Angebotsbindefrist enden, und Freigaben, die zu prüfen sind.

## Berechtigungen

Betrachter lesen. Bearbeiter und höher legen an und ändern. Ausschreibungen gehören zur Organisation, nicht zu einem Projekt; die Projektmitgliedschaft schränkt sie nicht ein.

## Grenzen

- Ein Überschreiten des Gesamtlimits wird nicht gesperrt: **Verfügbar** wird negativ.
- Die Seite warnt nicht, wenn eine Bürgschaft das Limit je Auftrag übersteigt. Prüfen Sie das selbst.
- Betrachter sehen die Formulare, das Speichern wird aber abgelehnt.
