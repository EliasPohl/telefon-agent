"""Prueft auf der Oasis-Chain, welcher Code laufen darf und welche Tunnel-Schluessel
die attestierten Replikas veroeffentlicht haben. Nutzt die Oasis CLI (``--format json``).
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass

METADATEN = "net.oasis.app.tunnel_fp"


class ChainFehler(Exception):
    pass


@dataclass
class Pruefergebnis:
    fingerabdruecke: set[str]
    enclaves: list[str]


def auswerten(daten: dict, erwartete_enclaves: list[str]) -> Pruefergebnis:
    app = daten.get("app") or {}
    policy = app.get("policy") or {}
    enclaves = [str(e) for e in (policy.get("enclaves") or [])]
    if not enclaves:
        raise ChainFehler("Keine Code-Fingerabdruecke in der Richtlinie")
    unbekannt = [e for e in enclaves if e not in set(erwartete_enclaves)]
    if unbekannt:
        # Jemand hat fremden Code freigegeben (z. B. mit gestohlenem Admin-Schluessel)
        raise ChainFehler(f"Richtlinie erlaubt unbekannten Code: {len(unbekannt)} Eintrag/Eintraege")
    fps = set()
    for replika in daten.get("replicas") or []:
        fp = (replika.get("metadata") or {}).get(METADATEN)
        if fp:
            fps.add(fp.lower())
    if not fps:
        raise ChainFehler("Keine laufende Replika mit Tunnel-Schluessel registriert")
    return Pruefergebnis(fps, enclaves)


def abfragen(oasis: str, app_id: str, netz: str, paratime: str) -> dict:
    befehl = [oasis, "rofl", "show", app_id, "--network", netz, "--paratime", paratime, "--format", "json"]
    try:
        ausgabe = subprocess.run(befehl, capture_output=True, text=True, timeout=60, check=True).stdout
    except (OSError, subprocess.SubprocessError) as fehler:
        raise ChainFehler(f"Oasis CLI fehlgeschlagen: {type(fehler).__name__}") from fehler
    return json.loads(ausgabe)


def pruefen(oasis: str, app_id: str, netz: str, paratime: str, erwartete_enclaves: list[str]) -> Pruefergebnis:
    return auswerten(abfragen(oasis, app_id, netz, paratime), erwartete_enclaves)
