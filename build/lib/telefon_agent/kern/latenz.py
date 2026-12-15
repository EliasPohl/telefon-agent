"""S1: Antwortzeit je Gespraechsrunde messen (nur Zahlen, keine Inhalte).

Ziel aus dem Bericht: Median unter 800 ms, 95. Perzentil unter 1400 ms, gemessen
vom Ende der Aeusserung des Anrufers bis zum ersten Ton der Antwort.
"""

from __future__ import annotations

import json
import statistics
import time
from pathlib import Path

ZIEL_MEDIAN_MS = 800
ZIEL_P95_MS = 1400


def perzentil(werte: list[float], p: float) -> float:
    if not werte:
        return 0.0
    s = sorted(werte)
    i = min(len(s) - 1, max(0, round(p / 100 * (len(s) - 1))))
    return s[i]


class Latenzbuch:
    def __init__(self, verzeichnis: str):
        self._datei = Path(verzeichnis) / "latenz.jsonl"
        self._datei.parent.mkdir(parents=True, exist_ok=True)

    def anruf_ablegen(self, runden_ms: list[float], erste_antwort_ms: float | None) -> None:
        if not runden_ms and erste_antwort_ms is None:
            return
        eintrag = {"zeit": int(time.time()), "runden_ms": [round(x) for x in runden_ms], "erste_antwort_ms": erste_antwort_ms}
        with self._datei.open("a", encoding="utf-8") as f:
            f.write(json.dumps(eintrag) + "\n")

    def auswertung(self) -> dict:
        werte: list[float] = []
        anrufe = 0
        if self._datei.exists():
            for zeile in self._datei.read_text(encoding="utf-8").splitlines():
                werte += json.loads(zeile)["runden_ms"]
                anrufe += 1
        median = statistics.median(werte) if werte else 0.0
        p95 = perzentil(werte, 95)
        return {
            "anrufe": anrufe,
            "runden": len(werte),
            "median_ms": round(median),
            "p95_ms": round(p95),
            "ziel_erreicht": bool(werte) and median < ZIEL_MEDIAN_MS and p95 < ZIEL_P95_MS,
        }
