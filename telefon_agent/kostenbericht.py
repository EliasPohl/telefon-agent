"""Kosten je Dienst auf der Kommandozeile, ohne laufenden Server.

  python -m telefon_agent.kostenbericht                  Tabelle, liest .env und lokal-daten/
  python -m telefon_agent.kostenbericht --json DATEI     zusaetzlich als JSON (z. B. fuers Nami-Dashboard)

Liest Schluessel aus .env (Werte werden nie ausgegeben) und fragt die Anbieter nur lesend.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

from .adapter.abrechnung import Kostenstelle, Zugaenge
from .kern.kosten import Kostenbuch

WURZEL = Path(__file__).resolve().parent.parent


def env_laden(datei: Path) -> None:
    if not datei.exists():
        return
    for zeile in datei.read_text(encoding="utf-8").splitlines():
        if "=" in zeile and not zeile.lstrip().startswith("#"):
            name, wert = zeile.split("=", 1)
            os.environ.setdefault(name.strip(), wert.strip())


def geld(betrag, waehrung: str = "USD") -> str:
    if betrag is None:
        return "–"
    zeichen = "€" if waehrung == "EUR" else "$"
    if 0 < abs(betrag) < 0.01:
        return f"{betrag * 100:.2f} ct".replace(".", ",")
    return f"{betrag:.2f} {zeichen}".replace(".", ",")


def tabelle(b: dict) -> str:
    zeilen = [f"{'Dienst':<14} {'heute':>9} {'Monat':>9} {'gesamt':>9}   Anbieter (echt)"]
    for d in b["dienste"]:
        g, a = d["gezaehlt"], d["anbieter"]
        if a.get("quelle") == "api":
            w = a.get("waehrung", "USD")
            teile = [f"{n} {geld(a[k], w)}" for n, k in (("Monat", "monat"), ("Guthaben", "guthaben"), ("Gratis-Rest", "gratis_rest")) if k in a]
            echt = ", ".join(teile)
        elif a.get("quelle") == "fehler":
            echt = f"Abruf fehlgeschlagen ({a.get('fehler')})"
        elif a.get("quelle") == "nicht_eingerichtet":
            echt = "kein Schluessel"
        else:
            echt = "keine API"
        fix = "; ".join(f"{geld(f['betrag'], f['waehrung'])}/{f['je']}" for f in d["fix"])
        zeilen.append(f"{d['name']:<14} {geld(g['heute']):>9} {geld(g['monat']):>9} {geld(g['gesamt']):>9}   {echt}"
                      + (f" | fix {fix}" if fix else ""))
    s = b["gezaehlt_summe"]
    zeilen.append(f"{'Summe':<14} {geld(s['heute']):>9} {geld(s['monat']):>9} {geld(s['gesamt']):>9}")
    return "\n".join(zeilen)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--env", default=str(WURZEL / ".env"))
    p.add_argument("--daten", default=None, help="Ordner mit kosten.jsonl (Standard: lokal-daten)")
    p.add_argument("--json", default=None, help="Bericht zusaetzlich als JSON-Datei ablegen")
    a = p.parse_args()
    env_laden(Path(a.env))
    daten = a.daten or str(WURZEL / "lokal-daten")
    bericht = Kostenstelle(Kostenbuch(daten), Zugaenge.aus_umgebung()).bericht(frisch=True)
    bericht["erstellt"] = int(time.time())
    print(tabelle(bericht))
    if a.json:
        ziel = Path(a.json)
        ziel.parent.mkdir(parents=True, exist_ok=True)
        ziel.write_text(json.dumps(bericht, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
