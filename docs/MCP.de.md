# KI-Agenten über MCP anbinden

OpenConstructionERP enthält einen [Model Context Protocol](https://modelcontextprotocol.io)-Server. Jeder
MCP-Client kann Ihre Projekte, Leistungsverzeichnisse, die Kostendatenbank, Terminpläne, Dokumente,
Prüfergebnisse, Nachträge und Rechnungen lesen und Entwürfe hinterlassen, die eine Person annimmt oder ablehnt.

[English](MCP.md) · [Русский](MCP.ru.md)

## Was ein Agent darf und was nicht

- Er handelt als der Benutzer, dessen API-Schlüssel er verwendet. Projektzugriff, Ordnerrechte und Rollen
  gelten genau wie im Browser, denn jedes Werkzeug liest über denselben REST-Endpunkt wie die App.
- Er kann nichts ändern, freigeben oder löschen. Die drei schreibenden Werkzeuge legen nur Entwürfe mit einer
  Konfidenz (0 bis 1) und einer Begründung an. Eine Person prüft sie unter Einstellungen, Entwickler,
  MCP-Server.
- Ein API-Schlüssel mit Berechtigungen schränkt den Agenten weiter ein. Für MCP braucht der Schlüssel
  `mcp_server.use`, dazu die Leserechte der gewünschten Werkzeuge (zum Beispiel `boq.read`, `costs.read`) und
  `mcp_server.draft` für Entwürfe.

## Verbinden

1. Einstellungen, Entwickler: Die Karte MCP-Server zeigt **An** (ein Administrator kann sie umschalten).
2. Im selben Bereich einen API-Schlüssel (`oe_...`) erstellen.
3. Den Server im MCP-Client eintragen.

Entfernt (Streamable HTTP), für Clients, die sich mit einer URL verbinden:

```json
{
  "mcpServers": {
    "openconstructionerp": {
      "type": "http",
      "url": "https://erp.example.com/mcp",
      "headers": { "Authorization": "Bearer oe_YOUR_API_KEY" }
    }
  }
}
```

Lokaler Prozess (stdio), für Clients, die einen Befehl starten. Der Befehl leitet an Ihre Instanz weiter und hält
keine Daten:

```json
{
  "mcpServers": {
    "openconstructionerp": {
      "command": "uvx",
      "args": ["openconstructionerp", "mcp"],
      "env": {
        "OPENCONSTRUCTIONERP_URL": "https://erp.example.com",
        "OPENCONSTRUCTIONERP_TOKEN": "oe_YOUR_API_KEY"
      }
    }
  }
}
```

Mit installiertem Paket (`pip install openconstructionerp`) heißt derselbe Befehl `openconstructionerp-mcp`.

Erkennung: `GET /.well-known/mcp.json` liefert die Serverbeschreibung (Endpunkt, Anmeldung, Werkzeuge). Im
MCP Registry ist der Server als `io.github.datadrivenconstruction/openconstructionerp` eingetragen.

## Werkzeuge

Lesen: `list_projects`, `get_project_summary`, `list_boqs`, `get_boq_positions`, `search_cost_database`,
`list_schedules`, `list_schedule_activities`, `list_documents`, `get_validation_results`,
`list_change_orders`, `get_invoices_summary`, `list_rfis`, `list_drafts`.

Entwürfe: `suggest_boq_position` (LV-Position, erst nach Annahme im LV), `draft_rfi` (wird bei Annahme eine
Anfrage im Status Entwurf), `draft_note` (Notiz, etwa das Ergebnis einer Kalkulationsprüfung).

Listen sind seitenweise: Jede Antwort hat `next_cursor`, der als `cursor` zurückgegeben wird. Geldbeträge sind
Dezimalzeichenketten mit Währungscode; Beträge in verschiedenen Währungen werden nie addiert.

Ressourcen: `oce://docs/data-model`, `oce://docs/estimate-check`. Prompts:
`check_estimate_against_cost_database`, `summarize_project_status`.

## Betrieb

- Das Modul heißt `oe_mcp_server` und lässt sich unter Einstellungen, Module oder über die Karte abschalten.
  Abgeschaltet antworten `/mcp` und die Serverbeschreibung mit 404.
- Der Transport ist zustandslos; zwischen Anfragen bleibt nichts im Speicher. Das SDK wird erst bei der ersten
  Anfrage geladen.
- Jeder REST-Aufruf eines Werkzeugs bricht nach 20 Sekunden ab, jeder Werkzeugaufruf nach 45 Sekunden.
- Die Annahme eines Entwurfs legt den Datensatz mit den Rechten der prüfenden Person an.
