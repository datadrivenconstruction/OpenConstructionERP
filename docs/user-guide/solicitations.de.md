# Ausschreibungen, Angebote und Bietungsbürgschaften

Ein Datensatz je Ausschreibung, bevor es ein Projekt gibt: die Entscheidung zu bieten, die Angebote, die Zuschläge je Los, Ihre Vorkalkulation, die Bietungsbürgschaften und die dadurch belegte Bürgschaftskapazität.

Öffnen Sie **Kaufmännisches**, **Ausschreibungen** (`/tendering/solicitations`). Der Menüeintrag erscheint im erweiterten Modus.

## Ausschreibung erfassen

1. **Titel**, **Auftraggeber** und **Währung** eingeben, dann **Neue Ausschreibung**.
2. Mit **Kalkulation freigeben** erlauben Sie Kalkulationsaufwand. Das ist noch keine Entscheidung zu bieten.
3. **Bieten** oder **Nicht bieten** wählen. **Nicht bieten** verlangt einen **Grund**.
4. **Unser Ergebnis** eintragen, sobald es feststeht.

Über den Reitern listet die Seite, was an einem Datensatz nicht stimmen kann, etwa ein doppelt erfasster Bieter, mehrere Angebote mit demselben Rang oder eine Bürgschaft, die vor Ablauf der Angebotsbindefrist endet. Lehnt der Server eine Aktion ab, nennt eine Meldung den Grund.

## Angebote und Zuschläge

Im Reiter **Angebote** **Bieter**, **Betrag** und **Rang** eintragen, beim eigenen Angebot **Unser Angebot** ankreuzen und **Speichern**. Ist der Betrag unbekannt, lassen Sie das Feld leer. Beträge werden nach Ihrem Zahlenformat gelesen: `1.250` ist im deutschen Format eintausendzweihundertfünfzig, im US-Format 1,25. Text, der keine Zahl ist, lässt sich nicht speichern. Die Seite zeigt das niedrigste Angebot.

Unter **Zuschläge je Los** Los und Auftragnehmer eintragen. Speichern Sie ein Los, das schon einen Zuschlag hat, fragt die Seite nach und ändert den Namen; erfasster Betrag, Datum und Notizen bleiben. Jeder Zuschlag hat die Schaltfläche **Löschen**. Vergeben wird entweder die ganze Ausschreibung (Los leer) oder einzelne Lose, nicht beides.

## Vorkalkulation

1. Nach der Freigabe im Reiter **Kalkulation** auf **Neue Revision** klicken.
2. Positionen mit Typ, Beschreibung, Einheit, Menge und Kosten je Einheit oder mit einem Betrag hinzufügen. Positionen ohne Preis werden als **Positionen ohne Preis** gezählt. Eine Position einer noch nicht genehmigten Revision lässt sich mit **Löschen** entfernen.
3. **Genehmigen**, dann ein Projekt wählen und **In Projekt übernehmen**: Aus der Revision entsteht ein Leistungsverzeichnis.

Bei der Übernahme gilt:

- Das Projekt muss die Währung der Kalkulation haben. Die Projektliste zeigt die Währung jedes Projekts.
- Haben Positionen keinen Preis, erst **Positionen ohne Preis mit null übernehmen** ankreuzen.
- Eine Position behält Menge und Kosten je Einheit. Ein Betrag, der sich daraus nicht ergibt, wird zu einer Pauschale.
- Eine Ausschreibung wird einmal übernommen. Wird das Leistungsverzeichnis gelöscht, kann eine neue Revision übernommen werden.
- Ist die Ausschreibung verloren, aufgehoben oder wurde nicht geboten, wird die Übernahme abgelehnt.

Nach der Übernahme gilt die Ausschreibung als vergeben, und **Bieten** und **Nicht bieten** lassen sich nicht mehr ändern.

## Bietungsbürgschaften und Bürgschaftskapazität

Im Reiter **Bietungsbürgschaften**:

1. Bürgschaftsrahmen erfassen: **Bürge**, **Gesamtlimit**, **Limit je Auftrag**, **Rahmen bestätigt am**, **Kreditlinie** (darunter ausgestellte Bürgschaften zählen als belegte Kapazität), dann **Bürgschaftsrahmen hinzufügen**. Eine Bestätigung, die älter als 90 Tage ist, wird als **Bestätigung ist veraltet** markiert.
2. Bürgschaft erfassen: Referenz, Bürge (gleiche Währung wie die Ausschreibung), Beträge, **Avalprämie**, **Reserviert**, Ablaufdatum, dann **Bietungsbürgschaft erfassen**. Der reservierte Betrag belegt den Rahmen; ohne ihn zählt die Bürgschaftssumme.
3. Kann die Bürgschaft zurückgegeben werden, **Freigabe beantragen**. Die Kapazität wird erst nach **Bürge hat Freigabe bestätigt** wieder frei. Hinweise markieren abgelaufene Bürgschaften, solche, die vor der Angebotsbindefrist enden, und Freigaben, die zu prüfen sind.

## Berechtigungen

- Betrachter lesen alles im Modul.
- Bearbeiter legen außerdem an und ändern: Ausschreibungen, **Kalkulation freigeben**, die Entscheidung zu bieten, **Unser Ergebnis**, Angebote, Kalkulationsrevisionen und ihre Positionen, **In Projekt übernehmen**, Bürgschaftsrahmen, Bürgschaften und **Freigabe beantragen**.
- Projektleiter und Administratoren genehmigen außerdem eine Vorkalkulation (**Genehmigen**), erfassen, ändern und löschen Zuschläge, bestätigen eine Freigabe (**Bürge hat Freigabe bestätigt**) und löschen Kalkulationspositionen. Für alle anderen sind diese Schaltflächen gesperrt und nennen, wer sie nutzen darf.

Ausschreibungen gehören zur Organisation, nicht zu einem Projekt; die Projektmitgliedschaft schränkt sie nicht ein.

## Grenzen

- Überschreitet eine Bürgschaft beim Speichern das Gesamtlimit, fragt die Seite nach. Nach **Trotzdem speichern** steht **Überzogen um** anstelle von **Verfügbar**.
- Das Limit je Auftrag wird mit der Angebotssumme (dem Auftragswert) verglichen, nicht mit der Bürgschaftssumme. Eine höhere Angebotssumme muss bestätigt werden und wird markiert; ohne Angebotssumme zeigt die Seite, dass das Limit nicht geprüft wurde.
- Betrachter sehen die Formulare, die Schaltflächen für Bürgschaften und Bürgschaftsrahmen sind aber deaktiviert und nennen den Grund.
