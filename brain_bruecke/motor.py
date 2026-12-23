"""Verbindung zum lokalen Brain-Motor ueber MCP (stdio oder HTTP) und die zweite
Rechtepruefung: Nur diese Werkzeuge, nur diese Argumente, nur in den Eingang.

Zu einer Suche liest die Bruecke selbst die besten Treffer nach (``lies``) und gibt die passenden
Absaetze zurueck. Nami kann keine Pfade nennen; welche Stufen der Zugang sieht, entscheidet der Motor.
"""

from __future__ import annotations

import asyncio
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
TREFFER_LESEN = 3
ZEICHEN_JE_TREFFER = 1200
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
        # Stichwort statt Bedeutung: auf dem PC unter 0,1 s statt ueber 5 s, solange das Suchmodell kaum Speicher hat
        return "suche", {"frage": frage, "modus": "stichwort", "anzahl": 5}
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


def treffer_auswaehlen(antwort: str) -> list[dict]:
    """Trefferzeilen "- **Titel** · Stufe · Datum · [Status] · `Pfad`"; alles andere (Hinweise des Motors) faellt weg.

    Ohne Notizen unter Quarantaene (von aussen, ungeprueft)."""
    treffer = []
    for zeile in antwort.splitlines():
        m = re.match(r"- \*\*(.+?)\*\* · .*`([^`]+)`", zeile)
        if m and "quarant" not in zeile.lower():
            datum = re.search(r" · (\d{4}-\d\d-\d\d) · ", zeile)
            treffer.append({"titel": m[1], "pfad": m[2], "datum": datum[1] if datum else "unbekannt"})
    return treffer[:TREFFER_LESEN]


def notiztext(roh: str) -> str:
    """Nur der Text der Notiz: ohne Etiketten des Motors, Kopf und den Abschnitt "Verbunden"."""
    m = re.search(r"⟦notiz [^⟧]*⟧[^\n]*\n(.*?)(?:⟦/notiz|\Z)", roh, re.S)
    text = (m.group(1) if m else roh).strip()
    text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)
    return text.split("%% brain:verbunden")[0].strip()


def suchstaemme(frage: str) -> set[str]:
    """Wortanfaenge der tragenden Woerter: grossgeschriebene (Nomen, Namen), sonst alle ab vier Buchstaben."""
    woerter = re.findall(r"\w+", frage)
    nomen = {w for w in woerter[1:] if len(w) >= 3 and w[0].isupper()}
    return {w.lower()[:6] for w in nomen or {w for w in woerter if len(w) >= 4}}


def passende_absaetze(text: str, frage: str, laenge: int = ZEICHEN_JE_TREFFER) -> str:
    """Absaetze mit den meisten tragenden Woertern der Frage, in der Reihenfolge der Notiz. Ohne Fund leer."""
    staemme = suchstaemme(frage)
    if not any(s in text.lower() for s in staemme):
        return ""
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
        a = absaetze[i]
        gewaehlt.append((i, a if len(a) <= rest else a[:rest].rsplit(" ", 1)[0] + " …"))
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
        return await self._nachlesen(args["frage"], await self._rufen(name, args, FRIST_SUCHE))

    async def _nachlesen(self, frage: str, antwort: str) -> str:
        treffer = treffer_auswaehlen(antwort)
        if not treffer:
            return NICHTS
        texte = await asyncio.gather(
            *(self._rufen("lies", {"pfad": n["pfad"]}, FRIST_LESEN) for n in treffer), return_exceptions=True
        )
        gelesen = [(n, t) for n, t in zip(treffer, texte) if not isinstance(t, BaseException)]
        if not gelesen:
            raise RuntimeError("Treffer nicht lesbar")
        teile = []
        for n, text in gelesen:
            inhalt = passende_absaetze(f"{n['titel']}\n\n{notiztext(text)}", frage)
            if inhalt:
                teile.append(f"Notiz \"{n['titel']}\" vom {n['datum']}:\n{inhalt}")
        if not teile:
            return NICHTS
        teile.insert(0, "Treffer einer Stichwortsuche, vielleicht passt keiner zur Frage:")
        return "\n\n".join(teile)[:MAX_ANTWORT]

    async def _rufen(self, name: str, args: dict, frist: float) -> str:
        assert self.sitzung is not None
        ergebnis = await self.sitzung.call_tool(name, args, read_timeout_seconds=frist)
        if getattr(ergebnis, "is_error", False) or getattr(ergebnis, "isError", False):
            raise RuntimeError("Motor meldet Fehler")
        return "\n".join(t for t in (getattr(c, "text", "") for c in ergebnis.content or []) if t)
