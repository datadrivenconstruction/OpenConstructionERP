# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""String catalogue for the invitation-to-tender email.

The email goes to a subcontractor outside the platform, so it is written in
the project's language (``Project.locale``) rather than in the language of
whoever pressed "send". The catalogue sits next to the module like the other
module-owned documents (``rfi/pdf_translations.py``) and resolves through the
shared :func:`app.core.document_locale.translate`, which falls back to English
key by key. A locale the catalogue does not carry reads English.

Values are plain text. The renderer escapes every value it interpolates and
adds the markup around them, so a translation never carries HTML.
"""

from __future__ import annotations

import html
from typing import TYPE_CHECKING

from app.core.document_catalogue import is_rtl, merge_missing
from app.core.document_locale import normalize_document_locale, translate

if TYPE_CHECKING:
    from app.core.letter_templates import LetterText

DEFAULT_LOCALE = "en"

_TABLES: dict[str, dict[str, str]] = {
    "en": {
        "subject": "Invitation to tender: {package}",
        "heading": "Invitation to tender",
        "greeting": "Dear {company},",
        "greeting_generic": "Dear Sir or Madam,",
        "invite": "You are invited to submit a bid for the tender package {package}.",
        "invite_project": "You are invited to submit a bid for the tender package {package} for the project {project}.",
        "deadline": "Submission deadline: {deadline}",
        "link_help": (
            "The button below opens the bill of quantities. Enter your unit prices online, "
            "save a draft whenever you like and submit before the deadline. No account is needed."
        ),
        "link_personal": "This link is personal to your company. Please do not forward it.",
        "cta": "Open the bill and enter prices",
        "no_link": "To respond, reply to this e-mail with your prices before the submission deadline.",
        "reminder": "Reminder: the submission deadline is approaching and we have not yet received your bid.",
    },
    "de": {
        "subject": "Aufforderung zur Angebotsabgabe: {package}",
        "heading": "Aufforderung zur Angebotsabgabe",
        "greeting": "Sehr geehrte Damen und Herren der Firma {company},",
        "greeting_generic": "Sehr geehrte Damen und Herren,",
        "invite": "Sie sind eingeladen, ein Angebot für das Vergabepaket {package} abzugeben.",
        "invite_project": "Sie sind eingeladen, ein Angebot für das Vergabepaket {package} im Projekt {project} abzugeben.",
        "deadline": "Angebotsfrist: {deadline}",
        "link_help": (
            "Über die Schaltfläche unten öffnen Sie das Leistungsverzeichnis. Tragen Sie Ihre "
            "Einheitspreise online ein, speichern Sie jederzeit einen Entwurf und geben Sie Ihr "
            "Angebot vor Ablauf der Frist ab. Ein Benutzerkonto ist nicht erforderlich."
        ),
        "link_personal": "Dieser Link ist nur für Ihr Unternehmen bestimmt. Bitte leiten Sie ihn nicht weiter.",
        "cta": "Leistungsverzeichnis öffnen und Preise eintragen",
        "no_link": "Antworten Sie bitte auf diese E-Mail und nennen Sie uns Ihre Preise vor Ablauf der Angebotsfrist.",
        "reminder": "Erinnerung: Die Angebotsfrist rückt näher und Ihr Angebot ist noch nicht eingegangen.",
    },
    "fr": {
        "subject": "Appel d'offres : {package}",
        "heading": "Appel d'offres",
        "greeting": "Madame, Monsieur ({company}),",
        "greeting_generic": "Madame, Monsieur,",
        "invite": "Vous êtes invité à remettre une offre pour le lot {package}.",
        "invite_project": "Vous êtes invité à remettre une offre pour le lot {package} du projet {project}.",
        "deadline": "Date limite de remise des offres : {deadline}",
        "link_help": (
            "Le bouton ci-dessous ouvre le bordereau des prix. Saisissez vos prix unitaires en ligne, "
            "enregistrez un brouillon quand vous le souhaitez et remettez votre offre avant la date "
            "limite. Aucun compte n'est nécessaire."
        ),
        "link_personal": "Ce lien est réservé à votre entreprise. Merci de ne pas le transférer.",
        "cta": "Ouvrir le bordereau et saisir les prix",
        "no_link": "Pour répondre, envoyez vos prix en réponse à cet e-mail avant la date limite de remise.",
        "reminder": "Rappel : la date limite approche et nous n'avons pas encore reçu votre offre.",
    },
    "es": {
        "subject": "Invitación a licitar: {package}",
        "heading": "Invitación a licitar",
        "greeting": "Estimados señores de {company}:",
        "greeting_generic": "Estimados señores:",
        "invite": "Les invitamos a presentar una oferta para el paquete de licitación {package}.",
        "invite_project": "Les invitamos a presentar una oferta para el paquete de licitación {package} del proyecto {project}.",
        "deadline": "Plazo de presentación: {deadline}",
        "link_help": (
            "El botón de abajo abre el presupuesto con las mediciones. Introduzca sus precios unitarios "
            "en línea, guarde un borrador cuando quiera y envíe su oferta antes del plazo. No necesita "
            "una cuenta."
        ),
        "link_personal": "Este enlace es personal para su empresa. Por favor, no lo reenvíe.",
        "cta": "Abrir el presupuesto e introducir precios",
        "no_link": "Para responder, contesten a este correo con sus precios antes de que venza el plazo de entrega.",
        "reminder": "Recordatorio: el plazo de presentación se acerca y aún no hemos recibido su oferta.",
    },
    "it": {
        "subject": "Invito a presentare offerta: {package}",
        "heading": "Invito a presentare offerta",
        "greeting": "Spettabile {company},",
        "greeting_generic": "Gentili Signori,",
        "invite": "Siete invitati a presentare un'offerta per il pacchetto di gara {package}.",
        "invite_project": "Siete invitati a presentare un'offerta per il pacchetto di gara {package} del progetto {project}.",
        "deadline": "Termine di presentazione: {deadline}",
        "link_help": (
            "Il pulsante qui sotto apre il computo. Inserite i vostri prezzi unitari online, salvate "
            "una bozza quando volete e inviate l'offerta entro il termine. Non serve un account."
        ),
        "link_personal": "Questo link è riservato alla vostra azienda. Vi preghiamo di non inoltrarlo.",
        "cta": "Apri il computo e inserisci i prezzi",
        "no_link": "Per rispondere, inviateci i vostri prezzi rispondendo a questa e-mail entro il termine di presentazione.",
        "reminder": "Promemoria: il termine di presentazione si avvicina e non abbiamo ancora ricevuto la vostra offerta.",
    },
    "nl": {
        "subject": "Uitnodiging tot inschrijving: {package}",
        "heading": "Uitnodiging tot inschrijving",
        "greeting": "Geachte heer, mevrouw van {company},",
        "greeting_generic": "Geachte heer, mevrouw,",
        "invite": "U wordt uitgenodigd een offerte in te dienen voor het aanbestedingspakket {package}.",
        "invite_project": "U wordt uitgenodigd een offerte in te dienen voor het aanbestedingspakket {package} van het project {project}.",
        "deadline": "Uiterste inschrijfdatum: {deadline}",
        "link_help": (
            "Met de knop hieronder opent u de staat van hoeveelheden. Vul uw eenheidsprijzen online in, "
            "sla een concept op wanneer u wilt en dien uw offerte voor de uiterste datum in. Een "
            "account is niet nodig."
        ),
        "link_personal": "Deze link is persoonlijk voor uw bedrijf. Stuur hem alstublieft niet door.",
        "cta": "Staat openen en prijzen invullen",
        "no_link": "Reageer door uw prijzen vóór de uiterste inzenddatum als antwoord op deze e-mail te sturen.",
        "reminder": "Herinnering: de uiterste inleverdatum nadert en wij hebben uw offerte nog niet ontvangen.",
    },
    "pl": {
        "subject": "Zaproszenie do składania ofert: {package}",
        "heading": "Zaproszenie do składania ofert",
        "greeting": "Szanowni Państwo ({company}),",
        "greeting_generic": "Szanowni Państwo,",
        "invite": "Zapraszamy do złożenia oferty na pakiet przetargowy {package}.",
        "invite_project": "Zapraszamy do złożenia oferty na pakiet przetargowy {package} w projekcie {project}.",
        "deadline": "Termin składania ofert: {deadline}",
        "link_help": (
            "Przycisk poniżej otwiera przedmiar robót. Wpisz ceny jednostkowe online, zapisuj wersję "
            "roboczą w dowolnym momencie i złóż ofertę przed terminem. Konto nie jest potrzebne."
        ),
        "link_personal": "Ten link jest przeznaczony wyłącznie dla Państwa firmy. Prosimy go nie przekazywać.",
        "cta": "Otwórz przedmiar i wpisz ceny",
        "no_link": "Aby odpowiedzieć, prosimy przesłać ceny w odpowiedzi na tę wiadomość przed upływem terminu składania ofert.",
        "reminder": "Przypomnienie: termin składania ofert się zbliża, a Państwa oferta nie wpłynęła jeszcze do nas.",
    },
    "pt": {
        "subject": "Convite para apresentação de proposta: {package}",
        "heading": "Convite para apresentação de proposta",
        "greeting": "Prezados senhores da {company},",
        "greeting_generic": "Prezados senhores,",
        "invite": "Convidamos a apresentar uma proposta para o pacote de concurso {package}.",
        "invite_project": "Convidamos a apresentar uma proposta para o pacote de concurso {package} do projeto {project}.",
        "deadline": "Prazo de entrega: {deadline}",
        "link_help": (
            "O botão abaixo abre o mapa de quantidades. Introduza os seus preços unitários online, "
            "guarde um rascunho quando quiser e submeta a proposta antes do prazo. Não é necessária "
            "uma conta."
        ),
        "link_personal": "Este link é pessoal para a sua empresa. Por favor, não o reencaminhe.",
        "cta": "Abrir o mapa e introduzir preços",
        "no_link": "Para responder, envie os seus preços em resposta a este e-mail antes do fim do prazo de entrega.",
        "reminder": "Lembrete: o prazo de entrega aproxima-se e ainda não recebemos a sua proposta.",
    },
    "cs": {
        "subject": "Výzva k podání nabídky: {package}",
        "heading": "Výzva k podání nabídky",
        "greeting": "Vážení ({company}),",
        "greeting_generic": "Vážení,",
        "invite": "Zveme vás k podání nabídky na balíček zakázky {package}.",
        "invite_project": "Zveme vás k podání nabídky na balíček zakázky {package} v projektu {project}.",
        "deadline": "Lhůta pro podání nabídek: {deadline}",
        "link_help": (
            "Tlačítko níže otevře výkaz výměr. Zadejte jednotkové ceny online, kdykoli uložte koncept "
            "a nabídku odešlete před uplynutím lhůty. Účet není potřeba."
        ),
        "link_personal": "Tento odkaz je určen pouze vaší firmě. Prosíme, nepřeposílejte jej.",
        "cta": "Otevřít výkaz a zadat ceny",
        "no_link": "Odpovězte prosím na tento e-mail a uveďte své ceny před uplynutím lhůty pro podání nabídek.",
        "reminder": "Připomínka: lhůta pro podání nabídek se blíží a vaši nabídku jsme zatím neobdrželi.",
    },
    "ru": {
        "subject": "Приглашение к участию в тендере: {package}",
        "heading": "Приглашение к участию в тендере",
        "greeting": "Уважаемые коллеги из {company}!",
        "greeting_generic": "Уважаемые коллеги!",
        "invite": "Приглашаем вас подать предложение по тендерному пакету {package}.",
        "invite_project": "Приглашаем вас подать предложение по тендерному пакету {package} проекта {project}.",
        "deadline": "Срок подачи предложений: {deadline}",
        "link_help": (
            "Кнопка ниже открывает ведомость объёмов работ. Укажите единичные расценки онлайн, "
            "сохраняйте черновик в любой момент и отправьте предложение до окончания срока. "
            "Учётная запись не нужна."
        ),
        "link_personal": "Эта ссылка предназначена только для вашей компании. Пожалуйста, не пересылайте её.",
        "cta": "Открыть ведомость и указать цены",
        "no_link": "Чтобы ответить, пришлите свои расценки ответным письмом до окончания срока подачи предложений.",
        "reminder": "Напоминание: срок подачи предложений приближается, а вашего предложения мы ещё не получили.",
    },
}

# The platform's other languages come from the locale files (``document_catalogue.tender_invite``).
merge_missing(_TABLES, "tender_invite")

#: Languages the email can be written in.
SUPPORTED_LOCALES: tuple[str, ...] = tuple(_TABLES)


def email_locale(project_locale: str | None) -> str:
    """The catalogue language for a project's locale (``pt-BR`` reads ``pt``)."""
    return normalize_document_locale(project_locale, SUPPORTED_LOCALES, DEFAULT_LOCALE)


def _t(locale: str, key: str, **params: str) -> str:
    # A regional tag (``de-AT``) must read its language, not fall to English.
    return translate(_TABLES, email_locale(locale), key, DEFAULT_LOCALE, **params)


def reminder_text(locale: str) -> str:
    """The sentence a deadline reminder adds to the invitation email."""
    return _t(locale, "reminder")


def _without_link_help(body: str) -> str:
    """``body`` without the paragraph that tells the reader to press the button.

    A saved template keeps the default paragraph in whichever language it was
    copied from, so every language's wording is matched, ignoring line breaks.
    """
    promises = {" ".join(table["link_help"].split()) for table in _TABLES.values() if "link_help" in table}
    paragraphs = body.replace("\r\n", "\n").split("\n\n")
    return "\n\n".join(p for p in paragraphs if " ".join(p.split()) not in promises)


def _template_text(locale: str, text: LetterText | None) -> LetterText:
    from app.core.letter_templates import default_text
    from app.modules.tendering.letter_texts import INVITATION_KEY, tendering_template

    return text or default_text(tendering_template(INVITATION_KEY), email_locale(locale))


def invitation_subject(
    locale: str,
    package_name: str,
    *,
    text: LetterText | None = None,
    values: dict[str, str] | None = None,
) -> str:
    """The email subject line (plain text, no escaping)."""
    from app.core.letter_templates import render

    merged = {"package": package_name, **(values or {})}
    return render(_template_text(locale, text).subject, merged) or package_name


def invitation_html(
    *,
    locale: str,
    company_name: str,
    package_name: str,
    project_name: str,
    description: str,
    deadline: str,
    custom_message: str | None,
    action_url: str,
    text: LetterText | None = None,
    sender_company: str = "",
    extra_html: str = "",
) -> str:
    """Render the invitation body through the shared email shell.

    The wording is the resolved ``tendering.invitation_email`` template (or
    its default in *locale*); the description, personal message and link
    button are fixed blocks around it. ``extra_html`` is a ready, escaped block
    placed after the description.
    """
    from app.core.email import wrap
    from app.core.letter_templates import render, split_paragraphs

    lang = email_locale(locale)
    rtl = is_rtl(lang)
    letter = _template_text(locale, text)
    values = {
        "bidder": company_name,
        "package": package_name,
        "project": project_name,
        "deadline": deadline,
        "company": sender_company,
    }
    emphasised = ("package", "project", "deadline")

    # Render with markers, escape, then splice the escaped values back, so
    # neither the template nor a package name can inject markup.
    def html_text(source: str) -> list[str]:
        marked = {k: (f"\x00{k}\x00" if (v or "").strip() and k in emphasised else v) for k, v in values.items()}
        out = []
        for para in split_paragraphs(render(source, marked)):
            chunk = html.escape(para).replace("\n", "<br/>")
            for name in emphasised:
                chunk = chunk.replace(f"\x00{name}\x00", f"<strong>{html.escape(values[name])}</strong>")
            out.append(chunk)
        return out

    # With no link there is no button, so the text must not send the reader to one.
    body = letter.body if action_url else _without_link_help(letter.body)
    parts = [f"<p>{para}</p>" for para in html_text(body)]
    first_line = (letter.body or "").strip().split("\n", 1)[0]
    if not company_name.strip() and "{bidder}" in first_line:
        # The addressed greeting dropped out with the missing name; greet generically.
        parts.insert(0, f"<p>{html.escape(_t(locale, 'greeting_generic'))}</p>")
    if description:
        parts.append(
            "<blockquote style='border-left:3px solid #0071e3; padding-left:12px; "
            f"margin:12px 0; color:#1d1d1f;'>{html.escape(description)}</blockquote>"
        )
    if extra_html:
        parts.append(extra_html)
    if custom_message:
        parts.append(
            "<blockquote style='border-left:3px solid #86868b; padding-left:12px; "
            f"margin:12px 0; color:#444;'>{html.escape(custom_message)}</blockquote>"
        )
    if action_url:
        parts.append(f"<p style='font-size:13px; color:#6e6e73;'>{html.escape(_t(locale, 'link_personal'))}</p>")
    else:
        parts.append(f"<p style='font-size:13px; color:#6e6e73;'>{html.escape(_t(locale, 'no_link'))}</p>")
    parts.extend(f"<p>{para}</p>" for para in html_text(letter.closing))
    # The shared shell interpolates title, link and label as given.
    heading = html.escape(render(letter.heading, values) or _t(locale, "heading"))
    if action_url:
        return wrap(
            heading,
            "".join(parts),
            html.escape(action_url, quote=True),
            html.escape(_t(locale, "cta")),
            lang=lang,
            rtl=rtl,
        )
    return wrap(heading, "".join(parts), lang=lang, rtl=rtl)
