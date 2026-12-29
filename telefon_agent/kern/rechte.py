"""Rechtetabelle: Werkzeug x Anruferklasse -> ja / nein / nur mit Bestaetigung.

Grundsatz aus dem Bericht: Die Rufnummer allein beweist nichts (sie laesst sich
faelschen). Wer von der Nummer des Eigentuemers anruft, ist erst nach der PIN (Telefontasten) "Eigentuemer".
Unbekannte koennen nur eine Nachricht hinterlassen (ein "Antrag"), nie etwas ausloesen.
"""

from __future__ import annotations

import hmac
from enum import Enum


class Klasse(str, Enum):
    EIGENTUEMER = "eigentuemer"  # PIN bestaetigt
    KONTAKT = "kontakt"  # bekannte Nummer (oder Eigentuemer-Nummer ohne Codewort)
    UNBEKANNT = "unbekannt"
    ANGERUFENER = "angerufener"  # Gegenueber bei einem ausgehenden Anruf


class Recht(str, Enum):
    JA = "ja"
    NEIN = "nein"
    BESTAETIGUNG = "bestaetigung"  # nur nach ausdruecklichem Ja im Gespraech


_J, _N, _B = Recht.JA, Recht.NEIN, Recht.BESTAETIGUNG

#                         EIGENTUEMER KONTAKT UNBEKANNT ANGERUFENER
TABELLE: dict[str, tuple[Recht, Recht, Recht, Recht]] = {
    "nachricht_hinterlassen": (_J, _J, _J, _J),
    "codewort_pruefen": (_N, _J, _J, _N),
    "an_eigentuemer_weiterleiten": (_N, _B, _N, _N),
    "brain_suche": (_J, _N, _N, _N),
    "nachrichten_vorlesen": (_J, _N, _N, _N),
    "spam_abweisen": (_N, _N, _J, _N),  # bekannte Kontakte gelten nie als Spam
    "anruf_beenden": (_J, _J, _J, _J),
}

_SPALTE = {Klasse.EIGENTUEMER: 0, Klasse.KONTAKT: 1, Klasse.UNBEKANNT: 2, Klasse.ANGERUFENER: 3}


def recht(werkzeug: str, klasse: Klasse) -> Recht:
    zeile = TABELLE.get(werkzeug)
    if zeile is None:
        return Recht.NEIN  # Unbekanntes Werkzeug: immer nein
    return zeile[_SPALTE[klasse]]


def erlaubte_werkzeuge(klasse: Klasse) -> list[str]:
    return [name for name in TABELLE if recht(name, klasse) is not Recht.NEIN]


def nummer_normal(nummer: str) -> str:
    return "".join(z for z in nummer if z.isdigit() or z == "+")


def klasse_fuer(von: str, eigentuemer: list[str], kontakte: list[str]) -> Klasse:
    n = nummer_normal(von)
    bekannte = {nummer_normal(x) for x in eigentuemer + kontakte}
    return Klasse.KONTAKT if n and n in bekannte else Klasse.UNBEKANNT


def codewort_stimmt(gesagt: str, codewort: str) -> bool:
    if not codewort:
        return False  # Ohne gesetztes Codewort gibt es keinen Eigentuemer-Zugang am Telefon

    def norm(s: str) -> str:
        return "".join(z for z in s.lower() if z.isalnum())

    return hmac.compare_digest(norm(gesagt), norm(codewort))


def pin_stimmt(eingabe: str, pin: str) -> bool:
    if not pin or not pin.isdigit():
        return False  # Ohne gesetzte PIN gibt es keinen Eigentuemer-Zugang per Tasten
    return hmac.compare_digest(eingabe, pin)
