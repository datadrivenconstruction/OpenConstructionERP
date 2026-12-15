# Подключение ИИ-агентов через MCP

В OpenConstructionERP встроен сервер [Model Context Protocol](https://modelcontextprotocol.io). Любой
MCP-клиент может читать ваши проекты, сметы, базу расценок, графики, документы, результаты проверок, изменения
и счета, а также оставлять черновики, которые человек принимает или отклоняет.

[English](MCP.md) · [Deutsch](MCP.de.md)

## Что агент может и чего не может

- Агент действует от имени пользователя, чей API-ключ он использует. Доступ к проектам, права на папки и роли
  работают так же, как в браузере: каждый инструмент читает через тот же REST-эндпоинт, что и приложение.
- Агент ничего не меняет, не утверждает и не удаляет. Три пишущих инструмента создают только черновики с
  уверенностью (от 0 до 1) и обоснованием. Человек проверяет их в разделе Настройки, Разработчику, MCP-сервер.
- API-ключ с ограниченными правами сужает агента ещё сильнее. Ключу для MCP нужно право `mcp_server.use`, права
  чтения нужных инструментов (например `boq.read`, `costs.read`) и `mcp_server.draft` для черновиков.

## Подключение

1. Настройки, Разработчику: карточка MCP-сервер показывает **Вкл.** (переключает администратор).
2. Там же создайте API-ключ (`oe_...`).
3. Добавьте сервер в MCP-клиент.

Удалённо (Streamable HTTP), для клиентов, которые подключаются по URL:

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

Локальный процесс (stdio), для клиентов, которые запускают команду. Команда пересылает запросы на ваш сервер и
данных не хранит:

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

Если пакет установлен (`pip install openconstructionerp`), та же команда называется `openconstructionerp-mcp`.

Обнаружение: `GET /.well-known/mcp.json` отдаёт карточку сервера (эндпоинт, авторизация, инструменты). В MCP
Registry сервер записан как `io.github.datadrivenconstruction/openconstructionerp`.

## Инструменты

Чтение: `list_projects`, `get_project_summary`, `list_boqs`, `get_boq_positions`, `search_cost_database`,
`list_schedules`, `list_schedule_activities`, `list_documents`, `get_validation_results`,
`list_change_orders`, `get_invoices_summary`, `list_rfis`, `list_drafts`.

Черновики: `suggest_boq_position` (позиция сметы, попадает в смету только после принятия), `draft_rfi` (при
принятии становится запросом в статусе черновика), `draft_note` (заметка, например итог проверки сметы).

Списки постраничные: в каждом ответе есть `next_cursor`, его передают обратно как `cursor`. Деньги передаются
десятичной строкой с кодом валюты; суммы в разных валютах никогда не складываются.

Ресурсы: `oce://docs/data-model`, `oce://docs/estimate-check`. Промпты:
`check_estimate_against_cost_database`, `summarize_project_status`.

## Администрирование

- Модуль называется `oe_mcp_server`, его можно выключить в Настройки, Модули или на карточке. Выключенный
  сервер отвечает 404 на `/mcp` и на карточку.
- Транспорт без состояния: между запросами ничего не хранится. SDK загружается только при первом запросе.
- Каждый REST-вызов инструмента ограничен 20 секундами, каждый вызов инструмента 45 секундами.
- Принятие черновика создаёт запись с правами проверяющего.
