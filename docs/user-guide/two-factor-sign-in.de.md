# Zwei-Faktor-Anmeldung und Passkeys

Ein zweiter Faktor schützt die Anmeldung mit Passwort: ein Code aus einer Authenticator-App oder ein Passkey auf Ihrem Gerät oder Sicherheitsschlüssel. Der Passkey ersetzt das Eintippen des Codes, nicht das Passwort. Single Sign-on verwendet stattdessen Ihren Identitätsanbieter.

## Einschalten

Öffnen Sie **Einstellungen**, Reiter **Konto**, Karte **Zwei-Faktor-Authentifizierung**.

1. **Authenticator-App.** Klicken Sie auf **Authenticator-App einrichten**, fügen Sie den Schlüssel der App hinzu, geben Sie den 6-stelligen Code ein und klicken Sie auf **Einschalten**.
2. **Passkey.** Klicken Sie auf **Passkey hinzufügen**, bestätigen Sie Ihr Passwort (und Ihren zweiten Faktor, falls schon vorhanden), vergeben Sie einen Namen und klicken Sie auf **Passkey erstellen**. Bis zu 10 Passkeys sind möglich. Eine Authenticator-App ist vorher nicht nötig.
3. **Wiederherstellungscodes** erscheinen, wenn Sie Ihren ersten Faktor einrichten. Es sind 10, jeder gilt einmal, und sie werden nicht erneut angezeigt. Bewahren Sie sie getrennt von Telefon und Rechner auf.

## Anmelden

Nach dem Passwort geben Sie den Code aus der App oder einen Wiederherstellungscode ein oder klicken auf **Passkey verwenden**. Nach 5 falschen Codes ist der zweite Faktor 15 Minuten gesperrt.

## Ändern oder entfernen

Das Entfernen eines Passkeys oder das Ausschalten der App verlangt Ihr Passwort und einen Code oder Passkey. **Neue Wiederherstellungscodes** ersetzt alle alten und verlangt Passwort und App-Code oder Passkey; ein Wiederherstellungscode wird hier nicht angenommen. Mit dem letzten Faktor verfallen auch die Wiederherstellungscodes.

## Für Administratoren

**Für Rollen verlangen.** **Einstellungen**, Reiter **Identität**, **Zwei-Faktor-Authentifizierung erforderlich machen**: Rollen ankreuzen. Wer in diesen Rollen noch keinen zweiten Faktor hat, richtet bei der nächsten Anmeldung eine Authenticator-App ein. Die Umgebungsvariable `MFA_REQUIRED_ROLES` (z. B. `admin,manager`) liefert den Startwert; die gespeicherte Auswahl hat Vorrang.

**Adresse, an die Passkeys gebunden sind.** Ein Passkey funktioniert nur unter der Adresse, für die er erstellt wurde. Setzen Sie beide Variablen auf den öffentlichen Host, den die Benutzer im Browser eingeben:

```
WEBAUTHN_RP_ID=erp.example.com
WEBAUTHN_ORIGINS=https://erp.example.com
```

- `WEBAUTHN_RP_ID` ist nur die Domain: ohne Protokoll, ohne Port.
- `WEBAUTHN_ORIGINS` enthält exakte Ursprünge, durch Komma getrennt, mit Protokoll und ggf. Port.
- Beide müssen zum öffentlichen Host passen. Der Host jedes Ursprungs muss die RP-ID oder eine Subdomain davon sein.
- Setzen Sie sie hinter einem Reverse Proxy, der den Host-Header umschreibt. Sind sie leer, leitet die Plattform sie aus der Adresse der Anfrage ab.
- `docker-compose.prod.yml` und `docker-compose.quickstart.yml` reichen beide an das Backend durch. Bei anderem Betrieb übergeben Sie sie selbst.
- Browser bieten Passkeys nur über HTTPS (oder auf `localhost`) an, nie auf einer IP-Adresse. Die Desktop-App läuft auf `127.0.0.1` und bietet daher nur die Authenticator-App an.

**Eine spätere Änderung der RP-ID macht alle gespeicherten Passkeys unbrauchbar.** Legen Sie die endgültige Domain fest, bevor Benutzer Passkeys anlegen. Muss sie doch geändert werden: mit App oder Wiederherstellungscode anmelden und einen neuen Passkey anlegen.

**Zugang verloren.** Bei verlorenem Telefon hilft ein Wiederherstellungscode. Fehlen auch diese, setzt ein Administrator den zweiten Faktor mit `POST /api/v1/users/{user_id}/mfa/reset/` zurück; eine Schaltfläche gibt es dafür noch nicht. Dabei werden App, Passkeys und Wiederherstellungscodes gelöscht. Prüfen Sie vorher die Identität der Person.
