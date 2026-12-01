# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Digest wording per language.

The backend locale files carry no digest section, so the strings live here,
keyed ``digest.*``. A language without an entry reads English, key by key.
To add a language, add one dict to ``_CATALOGUE``; every key below must be
present in English.

Keys: ``subject_user`` ``subject_project`` ``no_project`` ``more`` ``overdue``
``due_on`` ``waiting`` ``ai_label`` ``unsubscribe`` ``test`` ``empty_test``
and ``cat.<category>`` for each digest category.
"""

from __future__ import annotations

_EN: dict[str, str] = {
    "subject_user": "Your digest: {count} items",
    "subject_project": "Project digest: {project} ({count} items)",
    "no_project": "No project",
    "more": "... and {count} more",
    "overdue": "{days} d overdue",
    "due_on": "due {date}",
    "waiting": "waiting {days} d",
    "ai_label": "AI summary (a suggestion, check it against the list below)",
    "unsubscribe": "Unsubscribe from this digest",
    "test": "Test digest",
    "empty_test": "Nothing to report right now. This is a test of your digest settings.",
    "cat.approval_waiting": "Approvals waiting for you",
    "cat.issue_overdue": "Overdue items assigned to you",
    "cat.issue_new": "New items assigned to you",
    "cat.ncr_due": "Non-conformance reports due",
    "cat.instruction_due": "Instructions due",
    "cat.opening_request": "Openings requests",
    "cat.meeting_action_due": "Meeting action items due",
    "cat.document_published": "Documents published",
}

_CATALOGUE: dict[str, dict[str, str]] = {
    "en": _EN,
    "de": {
        "subject_user": "Ihre Zusammenfassung: {count} Einträge",
        "subject_project": "Projekt-Zusammenfassung: {project} ({count} Einträge)",
        "no_project": "Ohne Projekt",
        "more": "... und {count} weitere",
        "overdue": "{days} T überfällig",
        "due_on": "fällig {date}",
        "waiting": "wartet seit {days} T",
        "ai_label": "KI-Zusammenfassung (ein Vorschlag, bitte mit der Liste unten abgleichen)",
        "unsubscribe": "Diese Zusammenfassung abbestellen",
        "test": "Test-Zusammenfassung",
        "empty_test": "Aktuell gibt es nichts zu melden. Dies ist ein Test Ihrer Einstellungen.",
        "cat.approval_waiting": "Freigaben, die auf Sie warten",
        "cat.issue_overdue": "Überfällige Aufgaben für Sie",
        "cat.issue_new": "Neue Aufgaben für Sie",
        "cat.ncr_due": "Fällige Abweichungsberichte",
        "cat.instruction_due": "Fällige Anweisungen",
        "cat.opening_request": "Anfragen zu Öffnungen",
        "cat.meeting_action_due": "Fällige Besprechungsaufgaben",
        "cat.document_published": "Veröffentlichte Dokumente",
    },
    "ru": {
        "subject_user": "Ваша сводка: {count} записей",
        "subject_project": "Сводка по проекту: {project} ({count} записей)",
        "no_project": "Без проекта",
        "more": "... и ещё {count}",
        "overdue": "просрочено на {days} дн.",
        "due_on": "срок {date}",
        "waiting": "ждёт {days} дн.",
        "ai_label": "Сводка ИИ (предложение, сверьте со списком ниже)",
        "unsubscribe": "Отписаться от этой сводки",
        "test": "Тестовая сводка",
        "empty_test": "Сейчас сообщить нечего. Это проверка настроек сводки.",
        "cat.approval_waiting": "Согласования, ожидающие вас",
        "cat.issue_overdue": "Просроченные задачи на вас",
        "cat.issue_new": "Новые задачи на вас",
        "cat.ncr_due": "Акты о несоответствии со сроком",
        "cat.instruction_due": "Предписания со сроком",
        "cat.opening_request": "Запросы на проёмы",
        "cat.meeting_action_due": "Поручения совещаний со сроком",
        "cat.document_published": "Опубликованные документы",
    },
    "fr": {
        "subject_user": "Votre récapitulatif : {count} éléments",
        "subject_project": "Récapitulatif du projet : {project} ({count} éléments)",
        "no_project": "Sans projet",
        "more": "... et {count} de plus",
        "overdue": "en retard de {days} j",
        "due_on": "échéance {date}",
        "waiting": "en attente depuis {days} j",
        "ai_label": "Résumé IA (une suggestion, à vérifier avec la liste ci-dessous)",
        "unsubscribe": "Se désabonner de ce récapitulatif",
        "test": "Récapitulatif de test",
        "empty_test": "Rien à signaler pour le moment. Ceci teste vos réglages.",
        "cat.approval_waiting": "Validations qui vous attendent",
        "cat.issue_overdue": "Éléments en retard qui vous sont assignés",
        "cat.issue_new": "Nouveaux éléments qui vous sont assignés",
        "cat.ncr_due": "Non-conformités à échéance",
        "cat.instruction_due": "Instructions à échéance",
        "cat.opening_request": "Demandes de réservations",
        "cat.meeting_action_due": "Actions de réunion à échéance",
        "cat.document_published": "Documents publiés",
    },
    "es": {
        "subject_user": "Su resumen: {count} elementos",
        "subject_project": "Resumen del proyecto: {project} ({count} elementos)",
        "no_project": "Sin proyecto",
        "more": "... y {count} más",
        "overdue": "{days} d de retraso",
        "due_on": "vence {date}",
        "waiting": "espera {days} d",
        "ai_label": "Resumen de IA (una sugerencia, compárelo con la lista de abajo)",
        "unsubscribe": "Cancelar la suscripción a este resumen",
        "test": "Resumen de prueba",
        "empty_test": "No hay nada que informar ahora. Es una prueba de sus ajustes.",
        "cat.approval_waiting": "Aprobaciones pendientes de usted",
        "cat.issue_overdue": "Elementos vencidos asignados a usted",
        "cat.issue_new": "Elementos nuevos asignados a usted",
        "cat.ncr_due": "No conformidades con vencimiento",
        "cat.instruction_due": "Instrucciones con vencimiento",
        "cat.opening_request": "Solicitudes de huecos",
        "cat.meeting_action_due": "Acciones de reunión con vencimiento",
        "cat.document_published": "Documentos publicados",
    },
}


def digest_locales() -> tuple[str, ...]:
    """Languages that have digest wording of their own."""
    return tuple(_CATALOGUE)


def dt(key: str, locale: str | None, **params: object) -> str:
    """Digest wording for ``key`` in ``locale``, English for a missing language or key."""
    base = (locale or "en").replace("_", "-").split("-")[0].lower()
    template = _CATALOGUE.get(base, {}).get(key) or _EN.get(key) or key
    try:
        return template.format(**params) if params else template
    except (KeyError, IndexError, ValueError):
        return template
