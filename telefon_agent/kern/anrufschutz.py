"""Schutz vor Spam, Hinhalten und Kosten durch fremde Anrufer, unabhaengig vom Modell.

Das Modell erkennt Werbung und Betrug am Inhalt (Werkzeug ``spam_abweisen``). Alles, was Geld begrenzt,
steht hier im Code: Zeitlimits, Stille, Schleifen, Tagesgrenze. Kein Anrufer kann das wegreden.

Grundsatz: Im Zweifel nie sperren. Rufnummern lassen sich faelschen, deshalb fuehrt auch eine Nummer, die
schon als Spam auffiel, nur zum Kurzmodus. Jedes automatische Ende hinterlaesst eine Notiz.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from enum import Enum

from .rechte import nummer_normal

NORMAL = "normal"
SPAM_ARTEN = ("werbung", "betrug", "bandansage", "belaestigung", "hinhalten")

# Was Nami beim Auflegen sagt. Fester Text: das Modell kann hier nicht mehr in eine Diskussion gezogen werden.
ABSCHIED = {
    "werbung": "Danke, daran besteht kein Interesse. Bitte rufen Sie dafür nicht mehr an. Auf Wiederhören.",
    "betrug": "Dabei kann ich nicht helfen. Ich beende das Gespräch jetzt. Auf Wiederhören.",
    "bandansage": "Auf Wiederhören.",
    "belaestigung": "Ich beende das Gespräch jetzt. Auf Wiederhören.",
    "hinhalten": "Ich muss jetzt auflegen. Ich richte aus, dass Sie angerufen haben. Auf Wiederhören.",
    "stille": "Ich höre leider nichts und lege jetzt auf. Auf Wiederhören.",
    "zeitlimit": "Ich muss jetzt leider auflegen. Ich richte aus, dass Sie angerufen haben. Auf Wiederhören.",
}
NACHFRAGE_STILLE = "Hallo, sind Sie noch da?"

STILLE_SEKUNDEN = 12  # so lange darf nach Namis letztem Wort nichts kommen; danach einmal nachfragen, dann auflegen
MIN_WOERTER = 5  # vorher ist es zu frueh fuer ein Urteil, und es gibt noch kein Anliegen
MAX_NACHRICHTEN_FREMD = 3  # je Gespraech
WIEDERHOLUNG_WOERTER = 6  # kuerzere Saetze ("Hallo, hoeren Sie mich?") zaehlen nie als Schleife
WIEDERHOLUNG_HINWEIS, WIEDERHOLUNG_ENDE = 3, 4

SPAM_GEDAECHTNIS_TAGE = 30
SPAM_BIS_KURZMODUS = 2


@dataclass(frozen=True)
class Fristen:
    hinweis: int  # ab hier soll Nami zum Schluss kommen
    ende: int  # hier legt sie auf


FRISTEN_FREMD = Fristen(hinweis=180, ende=240)
FRISTEN_KURZ = Fristen(hinweis=60, ende=100)  # davon rund 15 s Begruessung
NACH_NACHRICHT_SEKUNDEN = 60  # die Nachricht ist notiert: genug fuer einen Nachtrag und den Abschied


class Lage(str, Enum):
    NORMAL = "normal"
    KURZ = "kurz"
    ABLEHNEN = "ablehnen"


def _normal(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


@dataclass
class Anrufschutz:
    """Zustand eines Gespraechs mit einem Fremden."""

    kurz: bool = False
    woerter: int = 0
    stille: int = 0  # Pausen in Folge
    nachricht_nach: float | None = None  # Sekunden seit Beginn, als zuletzt eine Nachricht notiert wurde
    hinweis_gegeben: bool = False
    _saetze: list[str] = field(default_factory=list)

    @property
    def fristen(self) -> Fristen:
        return FRISTEN_KURZ if self.kurz else FRISTEN_FREMD

    def aeusserung(self, text: str) -> str | None:
        """Meldet, was der Anrufer gesagt hat. Ergebnis: None, "hinweis" oder "ende" bei staendiger Wiederholung."""
        neu = _normal(text)
        if not neu:
            return None
        self.stille = 0
        anzahl = len(neu.split())
        self.woerter += anzahl
        if anzahl < WIEDERHOLUNG_WOERTER:
            return None
        gleich = 1 + sum(1 for s in self._saetze if SequenceMatcher(None, s, neu).ratio() >= 0.85)
        self._saetze.append(neu)
        if gleich >= WIEDERHOLUNG_ENDE:
            return "ende"
        return "hinweis" if gleich == WIEDERHOLUNG_HINWEIS else None

    def pause(self) -> str:
        """Stille nach Namis letztem Wort: erst "nachfragen", dann "ende"."""
        self.stille += 1
        return "nachfragen" if self.stille == 1 else "ende"

    def zeit(self, sekunden: float) -> str | None:
        """Ergebnis: None, "hinweis" (genau einmal) oder "ende"."""
        ende = self.fristen.ende
        if self.nachricht_nach is not None:
            ende = min(ende, self.nachricht_nach + NACH_NACHRICHT_SEKUNDEN)
        if sekunden >= ende:
            return "ende"
        if sekunden >= self.fristen.hinweis and not self.hinweis_gegeben:
            self.hinweis_gegeben = True
            return "hinweis"
        return None


def spam_anrufe(nachrichten: list[dict], nummer: str, jetzt: float | None = None) -> int:
    """Wie oft diese Nummer zuletzt als Spam auffiel. Quelle sind die eigenen (verschluesselten) Notizen, kein fremder Dienst."""
    n = nummer_normal(nummer)
    if not n:
        return 0  # unterdrueckte Nummern nie in einen Topf werfen: Arztpraxen rufen oft so an
    seit = (jetzt or time.time()) - SPAM_GEDAECHTNIS_TAGE * 86400
    return sum(
        1
        for e in nachrichten
        if e.get("einstufung") in SPAM_ARTEN and e.get("zeit", 0) >= seit and nummer_normal(e.get("von", "")) == n
    )


def lage_fuer(kosten_fremd_heute: float, grenze: float, spam_bisher: int) -> Lage:
    """Ab der Tagesgrenze nur noch Kurzmodus, ab dem Doppelten nimmt Nami keine Fremden mehr an. grenze 0 = aus."""
    if grenze > 0 and kosten_fremd_heute >= 2 * grenze:
        return Lage.ABLEHNEN
    if (grenze > 0 and kosten_fremd_heute >= grenze) or spam_bisher >= SPAM_BIS_KURZMODUS:
        return Lage.KURZ
    return Lage.NORMAL
