"""Verbindung zum lokalen Brain-Motor ueber MCP (stdio oder HTTP) und die zweite
Rechtepruefung: Nur diese Werkzeuge, nur diese Argumente, nur in den Eingang.
"""

from __future__ import annotations

import re
from contextlib import AsyncExitStack

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

# Rufnummern und E-Mail-Adressen haben im Brain nichts verloren
_NUMMER = re.compile(r"\+?\d[\d \-/()]{6,}\d")
_MAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
MAX_SUCHE = 500
MAX_NOTIZ = 4000


def bereinigen(text: str, laenge: int) -> str:
    text = _NUMMER.sub("[Nummer entfernt]", text)
    text = _MAIL.sub("[Adresse entfernt]", text)
    return text[:laenge]


def uebersetzen(werkzeug: str, argumente: dict) -> tuple[str, dict]:
    """Enklaven-Aufruf -> Motor-Aufruf. Alles andere wird abgelehnt."""
    if werkzeug == "suche":
        frage = bereinigen(str(argumente.get("frage", "")), MAX_SUCHE)
        if not frage.strip():
            raise PermissionError("leere Suche")
        return "suche", {"frage": frage, "modus": "frage", "anzahl": 3}
    if werkzeug == "notiz_ablegen":
        titel = bereinigen(str(argumente.get("titel", "Anruf")), 120)
        text = bereinigen(str(argumente.get("text", "")), MAX_NOTIZ)
        return "notiz_ablegen", {
            "text": f"{titel}\n\n{text}\n\nQuelle: Telefon-Agent",
            "art": "notiz",
            "zusammenfassung": titel,
            "hinweise": ["Telefon-Agent"],
            # absichtlich kein "projekt": sonst sortiert der Motor die Notiz in Projekte/
        }
    raise PermissionError(f"Werkzeug nicht freigegeben: {werkzeug}")


class Motor:
    def __init__(self, befehl: list[str] | None = None, umgebung: dict[str, str] | None = None, url: str = ""):
        if not befehl and not url:
            raise ValueError("motor.befehl oder motor.url angeben")
        self._befehl, self._umgebung, self._url = befehl or [], umgebung or {}, url
        self._stapel = AsyncExitStack()
        self.sitzung: ClientSession | None = None

    async def __aenter__(self) -> "Motor":
        if self._url:
            lesen, schreiben = (await self._stapel.enter_async_context(streamable_http_client(self._url)))[:2]
        else:
            import os

            params = StdioServerParameters(
                command=self._befehl[0], args=self._befehl[1:], env={**os.environ, **self._umgebung}
            )
            lesen, schreiben = await self._stapel.enter_async_context(stdio_client(params))
        self.sitzung = await self._stapel.enter_async_context(ClientSession(lesen, schreiben))
        await self.sitzung.initialize()
        return self

    async def __aexit__(self, *exc) -> None:
        await self._stapel.aclose()

    async def aufrufen(self, werkzeug: str, argumente: dict) -> str:
        name, args = uebersetzen(werkzeug, argumente)
        assert self.sitzung is not None
        ergebnis = await self.sitzung.call_tool(name, args, read_timeout_seconds=2.5)
        if getattr(ergebnis, "is_error", False) or getattr(ergebnis, "isError", False):
            raise RuntimeError("Motor meldet Fehler")
        teile = [getattr(c, "text", "") for c in getattr(ergebnis, "content", []) or []]
        return "\n".join(t for t in teile if t)[:2000]
