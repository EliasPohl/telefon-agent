"""Kosten je Gespraech: nur Mengen und Betraege, nie Inhalte.

Preise stehen mit Quelle und Datum in telefon_agent/preise.json.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path

PREISE_DATEI = Path(__file__).resolve().parent.parent / "preise.json"


@dataclass
class Mengen:
    eingabe_tokens: int = 0
    ausgabe_tokens: int = 0
    cache_lesen_tokens: int = 0
    cache_schreiben_tokens: int = 0
    stt_sekunden: float = 0.0
    tts_zeichen: int = 0


def preise_laden(datei: Path = PREISE_DATEI) -> dict:
    return json.loads(datei.read_text(encoding="utf-8"))


def kosten_berechnen(m: Mengen, preise: dict, modell: str, tts: str, telefonie: str, dauer_s: float) -> dict:
    llm = preise["llm"].get(modell, {})
    teile = {
        "llm": (
            m.eingabe_tokens * llm.get("eingabe_je_mtok", 0)
            + m.ausgabe_tokens * llm.get("ausgabe_je_mtok", 0)
            + m.cache_lesen_tokens * llm.get("cache_lesen_je_mtok", 0)
            + m.cache_schreiben_tokens * llm.get("cache_schreiben_je_mtok", 0)
        ) / 1_000_000,
        "stt": m.stt_sekunden / 60 * preise["stt"]["nova-3"]["je_minute"],
        "tts": m.tts_zeichen / 1000 * preise["tts"].get(tts, {}).get("je_1000_zeichen", 0),
        "telefonie": dauer_s / 60 * preise["telefonie_je_minute"].get(telefonie, {}).get("preis", 0),
    }
    teile = {k: round(v, 6) for k, v in teile.items()}
    return {**teile, "summe": round(sum(teile.values()), 6)}


class Kostenbuch:
    def __init__(self, verzeichnis: str, preise: dict | None = None):
        self._datei = Path(verzeichnis) / "kosten.jsonl"
        self._datei.parent.mkdir(parents=True, exist_ok=True)
        self.preise = preise or preise_laden()

    def gespraech_ablegen(self, m: Mengen, modell: str, tts: str, telefonie: str, dauer_s: float, jetzt: float | None = None, fremd: bool = False) -> dict:
        eintrag = {
            "zeit": int(jetzt or time.time()),
            "dauer_s": round(dauer_s, 1),
            "telefonie": telefonie,
            "fremd": fremd,
            "tts": tts,
            "mengen": asdict(m),
            "kosten": kosten_berechnen(m, self.preise, modell, tts, telefonie, dauer_s),
        }
        with self._datei.open("a", encoding="utf-8") as f:
            f.write(json.dumps(eintrag) + "\n")
        return eintrag

    def eintraege(self) -> list[dict]:
        if not self._datei.exists():
            return []
        return [json.loads(z) for z in self._datei.read_text(encoding="utf-8").splitlines() if z.strip()]

    def fremd_heute(self, jetzt: float | None = None) -> float:
        """Was unbekannte Anrufer heute gekostet haben (fuer die Tagesgrenze)."""
        heute = time.strftime("%Y-%m-%d", time.localtime(jetzt or time.time()))
        return sum(
            e["kosten"]["summe"]
            for e in self.eintraege()
            if e.get("fremd") and time.strftime("%Y-%m-%d", time.localtime(e["zeit"])) == heute
        )

    def auswertung(self, jetzt: float | None = None, letzte: int = 10) -> dict:
        eintraege = self.eintraege()
        t = time.localtime(jetzt or time.time())
        heute = time.strftime("%Y-%m-%d", t)
        monat = time.strftime("%Y-%m", t)

        def summe(auswahl) -> float:
            return round(sum(e["kosten"]["summe"] for e in auswahl), 6)

        tag = lambda e: time.strftime("%Y-%m-%d", time.localtime(e["zeit"]))  # noqa: E731
        return {
            "waehrung": self.preise.get("waehrung", "USD"),
            "preise_stand": self.preise.get("stand", ""),
            "heute": summe(e for e in eintraege if tag(e) == heute),
            "heute_fremd": summe(e for e in eintraege if tag(e) == heute and e.get("fremd")),
            "monat": summe(e for e in eintraege if tag(e).startswith(monat)),
            "gesamt": summe(eintraege),
            "gespraeche": len(eintraege),
            "letzte": sorted(eintraege, key=lambda e: e["zeit"], reverse=True)[:letzte],
        }
