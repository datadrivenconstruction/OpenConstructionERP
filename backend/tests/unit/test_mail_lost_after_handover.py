# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A connection that breaks after the message was handed over is not a mail that was not sent.

Talks to a small server on this machine, because the difference is only visible on the wire.
"""

from __future__ import annotations

import socket
import threading

import pytest

from app.config import Settings
from app.core.email.base import EmailMessage
from app.core.email.smtp import SmtpEmailBackend


def _serve(listener: socket.socket, hang_up: str) -> None:
    conn, _ = listener.accept()
    with conn, conn.makefile("rb") as lines:
        conn.sendall(b"220 ready\r\n")
        while line := lines.readline():
            verb = line[:4].upper().strip()
            if verb == b"DATA":
                if hang_up == "before":
                    return
                conn.sendall(b"354 go on\r\n")
                while lines.readline() not in (b".\r\n", b""):
                    pass
                if hang_up == "after":
                    return
                conn.sendall(b"554 no thanks\r\n" if hang_up == "refuse" else b"250 taken\r\n")
            elif verb == b"QUIT":
                conn.sendall(b"221 bye\r\n")
                return
            else:
                conn.sendall(b"250 ok\r\n")


@pytest.mark.parametrize(
    ("hang_up", "ok", "uncertain", "code"),
    [
        ("never", True, False, ""),
        ("before", False, False, "unreachable"),
        ("after", False, True, "unreachable"),
        ("refuse", False, False, "refused"),
    ],
)
async def test_only_a_break_after_the_handover_is_uncertain(hang_up: str, ok: bool, uncertain: bool, code: str) -> None:
    with socket.create_server(("127.0.0.1", 0)) as listener:
        thread = threading.Thread(target=_serve, args=(listener, hang_up), daemon=True)
        thread.start()
        settings = Settings(smtp_host="127.0.0.1", smtp_port=listener.getsockname()[1], smtp_tls=False, smtp_user="")
        message = EmailMessage(to="a@muster-bau.de", subject="s", html_body="<p>x</p>")
        result = await SmtpEmailBackend(settings).send(message)
        thread.join(5)
    assert (result.ok, result.uncertain, result.code) == (ok, uncertain, code)
