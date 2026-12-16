"""Kosten je Dienst: eigene Zaehlung je Gespraech + echte Zahlen der Anbieter + feste Gebuehren.

Reine Rechnung ohne Netz. Die Anbieterzahlen kommen aus adapter/abrechnung.py,
die Gespraeche aus dem Kostenbuch (kosten.jsonl), feste Gebuehren aus konten.json.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

KONTEN_DATEI = Path(__file__).resolve().parent.parent / "konten.json"


def konten_laden(datei: Path = KONTEN_DATEI) -> dict:
    return json.loads(datei.read_text(encoding="utf-8"))


def _teil_passt(muster: str, teil: str, eintrag: dict) -> bool:
    """'llm' passt immer auf den Teil llm; 'telefonie:twilio' nur, wenn das Gespraech ueber Twilio lief."""
    name, _, wert = muster.partition(":")
    if name != teil:
        return False
    if not wert:
        return True
    return eintrag.get(name) == wert


def dienst_der_teile(konten: dict, eintrag: dict) -> dict[str, float]:
    """Verteilt die Teilkosten eines Gespraechs (llm, stt, tts, telefonie) auf die Dienste."""
    ergebnis: dict[str, float] = {}
    for teil, betrag in eintrag.get("kosten", {}).items():
        if teil == "summe" or not betrag:
            continue
        for kennung, d in konten["dienste"].items():
            if any(_teil_passt(m, teil, eintrag) for m in d.get("teile", [])):
                ergebnis[kennung] = ergebnis.get(kennung, 0.0) + betrag
                break
        else:
            ergebnis["sonstiges"] = ergebnis.get("sonstiges", 0.0) + betrag
    return ergebnis


def gespraech_je_dienst(konten: dict, eintrag: dict) -> dict:
    """Ein Gespraech fuer die Anzeige: Zeit, Dauer, Summe und Betrag je Dienst (nur Zahlen)."""
    return {
        "zeit": eintrag["zeit"],
        "dauer_s": eintrag.get("dauer_s", 0),
        "summe": eintrag.get("kosten", {}).get("summe", 0),
        "dienste": {k: round(v, 6) for k, v in dienst_der_teile(konten, eintrag).items()},
    }


def fixkosten(d: dict, umgebung: dict) -> list[dict]:
    """Feste Gebuehren, die gerade gelten (Netz, Nummer vorhanden)."""
    aus = []
    for f in d.get("fix", []):
        if "netz" in f and f["netz"] != umgebung.get("rofl_netz", "testnet"):
            continue
        if f.get("nur_wenn") == "nummer" and not umgebung.get("twilio_nummer"):
            continue
        aus.append({k: f[k] for k in ("betrag", "waehrung", "je", "was", "ab") if k in f})
    return aus


def uebersicht(eintraege: list[dict], anbieter: dict[str, dict], konten: dict, umgebung: dict | None = None,
               jetzt: float | None = None, letzte: int = 10) -> dict:
    umgebung = umgebung or {}
    t = time.localtime(jetzt or time.time())
    heute, monat = time.strftime("%Y-%m-%d", t), time.strftime("%Y-%m", t)
    tag = lambda e: time.strftime("%Y-%m-%d", time.localtime(e["zeit"]))  # noqa: E731

    gezaehlt: dict[str, dict[str, float]] = {}
    for e in eintraege:
        for kennung, betrag in dienst_der_teile(konten, e).items():
            g = gezaehlt.setdefault(kennung, {"heute": 0.0, "monat": 0.0, "gesamt": 0.0, "gespraeche": 0})
            g["gesamt"] += betrag
            g["gespraeche"] += 1
            if tag(e).startswith(monat):
                g["monat"] += betrag
            if tag(e) == heute:
                g["heute"] += betrag

    dienste = []
    for kennung, d in konten["dienste"].items():
        g = gezaehlt.get(kennung, {"heute": 0.0, "monat": 0.0, "gesamt": 0.0, "gespraeche": 0})
        dienste.append({
            "kennung": kennung,
            "name": d["name"],
            "rolle": d.get("rolle", ""),
            "gezaehlt": {k: (round(v, 6) if isinstance(v, float) else v) for k, v in g.items()},
            "anbieter": anbieter.get(kennung, {"quelle": "keine_api"}),
            "fix": fixkosten(d, umgebung),
            "gratis": d.get("gratis", ""),
            "konsole": d.get("konsole", ""),
        })

    summe = {k: round(sum(g[k] for g in gezaehlt.values()), 6) for k in ("heute", "monat", "gesamt")}
    gespraeche = sorted(eintraege, key=lambda e: e["zeit"], reverse=True)[:letzte]
    return {
        "waehrung": "USD",
        "stand_konten": konten.get("stand", ""),
        "gezaehlt_summe": summe,
        "dienste": dienste,
        "gespraeche": [gespraech_je_dienst(konten, e) for e in gespraeche],
        "erklaerung": "gezaehlt = eigene Rechnung je Gespraech (Preise aus preise.json); "
                      "anbieter = echte Zahlen der Anbieter-API (ganzes Konto); fix = Grundgebuehren.",
    }
