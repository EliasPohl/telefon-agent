"""Verbindung zum lokalen Brain-Motor ueber MCP (stdio oder HTTP) und die zweite
Rechtepruefung: Nur diese Werkzeuge, nur diese Argumente, nur in den Eingang.

Zu einer Suche liest die Bruecke selbst die besten Treffer nach (``lies``) und gibt die passenden
Absaetze zurueck. Nami kann keine Pfade nennen; welche Stufen der Zugang sieht, entscheidet der Motor.
"""

from __future__ import annotations

import asyncio
import json
import re
import tempfile
from contextlib import AsyncExitStack

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

# Rufnummern und E-Mail-Adressen haben im Brain nichts verloren
_NUMMER = re.compile(r"\+?\d[\d \-/()]{6,}\d")
_MAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
MAX_SUCHE = 500
MAX_NOTIZ = 4000
MAX_ANTWORT = 4000
TREFFER_LESEN = 2
ZEICHEN_JE_TREFFER = 1500
FRIST_SUCHE = 5.0  # zusammen unter der Frist der Gegenseite (brain_tunnel.ANTWORT_FRIST_SEKUNDEN)
FRIST_LESEN = 2.0
NICHTS = "Dazu steht nichts im Brain."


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
        return "suche", {"frage": frage, "modus": "frage", "anzahl": 3, "format": "json"}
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


def treffer_auswaehlen(daten: dict) -> list[dict]:
    """Die besten Notizen mit Pfad und Titel, ohne solche unter Quarantaene (von aussen, ungeprueft)."""
    notizen = [n for n in daten.get("notizen") or [] if n.get("pfad") and "quarant" not in json.dumps(n, ensure_ascii=False).lower()]
    kurz = (daten.get("kurzantwort") or {}).get("pfad")
    return sorted(notizen, key=lambda n: n["pfad"] != kurz)[:TREFFER_LESEN]


def notiztext(roh: str) -> str:
    """Nur der Text der Notiz: ohne Etiketten des Motors, Kopf und den Abschnitt "Verbunden"."""
    m = re.search(r"⟦notiz [^⟧]*⟧[^\n]*\n(.*?)(?:⟦/notiz|\Z)", roh, re.S)
    text = (m.group(1) if m else roh).strip()
    text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)
    return text.split("%% brain:verbunden")[0].strip()


def passende_absaetze(text: str, frage: str, laenge: int = ZEICHEN_JE_TREFFER) -> str:
    """Absaetze mit den meisten Woertern der Frage, in der Reihenfolge der Notiz; ohne Fund der Anfang."""
    staemme = {w[:6] for w in re.findall(r"\w{4,}", frage.lower())}
    absaetze, ueberschrift = [], ""
    for a in re.split(r"\n\s*\n", text):
        a = a.strip()
        if re.fullmatch(r"#+ [^\n]*", a):
            ueberschrift = a.lstrip("# ") + ": "
        elif a:
            absaetze.append(ueberschrift + a)
    punkte = [sum(s in a.lower() for s in staemme) for a in absaetze]
    gewaehlt, rest = [], laenge
    for i in sorted(range(len(absaetze)), key=lambda i: (-punkte[i], i)):
        if rest <= 0:
            break
        gewaehlt.append((i, absaetze[i][:rest]))
        rest -= len(absaetze[i])
    return "\n".join(a for _, a in sorted(gewaehlt))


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
                command=self._befehl[0],
                args=self._befehl[1:],
                env={**os.environ, **self._umgebung},
                cwd=tempfile.gettempdir(),  # der Motor macht sonst aus dem Arbeitsordner ein Projekt
            )
            lesen, schreiben = await self._stapel.enter_async_context(stdio_client(params))
        self.sitzung = await self._stapel.enter_async_context(ClientSession(lesen, schreiben))
        await self.sitzung.initialize()
        return self

    async def __aexit__(self, *exc) -> None:
        await self._stapel.aclose()

    async def aufrufen(self, werkzeug: str, argumente: dict) -> str:
        name, args = uebersetzen(werkzeug, argumente)
        if name != "suche":
            return await self._rufen(name, args, FRIST_SUCHE)
        roh = await self._rufen(name, args, FRIST_SUCHE)
        return await self._nachlesen(args["frage"], json.loads(roh[roh.index("{") :]))

    async def _nachlesen(self, frage: str, daten: dict) -> str:
        treffer = treffer_auswaehlen(daten)
        if not treffer:
            return NICHTS
        texte = await asyncio.gather(
            *(self._rufen("lies", {"pfad": n["pfad"]}, FRIST_LESEN) for n in treffer), return_exceptions=True
        )
        teile = []
        if daten.get("kein_starker_treffer"):
            teile.append("Kein sicherer Treffer, passt vielleicht nicht zur Frage.")
        for n, text in zip(treffer, texte):
            inhalt = n.get("einzeiler") or "" if isinstance(text, BaseException) else passende_absaetze(notiztext(text), frage)
            teile.append(f"Notiz \"{n.get('titel', '')}\" vom {n.get('datum') or 'unbekannt'}:\n{inhalt}")
        return "\n\n".join(teile)[:MAX_ANTWORT]

    async def _rufen(self, name: str, args: dict, frist: float) -> str:
        assert self.sitzung is not None
        ergebnis = await self.sitzung.call_tool(name, args, read_timeout_seconds=frist)
        if getattr(ergebnis, "is_error", False) or getattr(ergebnis, "isError", False):
            raise RuntimeError("Motor meldet Fehler")
        return "\n".join(t for t in (getattr(c, "text", "") for c in ergebnis.content or []) if t)
