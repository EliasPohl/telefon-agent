"""Kosten je Dienst fürs Nami-Dashboard (nur lesend, nur Beträge).

Quelle 1: der laufende Telefon-Agent, GET /verwaltung/kosten/dienste (JARVIS_TELEFON_URL/-TOKEN).
Quelle 2 (lokal, solange der Agent nicht läuft): der Telefon-Agent-Ordner auf diesem PC.
  python -m telefon_agent.kostenbericht --json lokal-daten/kosten-dienste.json
  wird höchstens alle 10 Minuten mit dessen .venv neu erzeugt. Schlüssel bleiben in dessen .env.
Ordner per JARVIS_TELEFON_AGENT_ORDNER, Standard: C:\\Brain\\telefon-agent (neben nami\\).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

ALTER_MAX = 600
JE = {"monat": "Monat", "jahr": "Jahr"}


def agent_ordner(wurzel: Path) -> Path:
    eigen = os.environ.get("JARVIS_TELEFON_AGENT_ORDNER", "")
    return Path(eigen) if eigen else wurzel.parent.parent / "telefon-agent"


def lokal(ordner: Path, jetzt: float | None = None) -> dict | None:
    datei = ordner / "lokal-daten" / "kosten-dienste.json"
    jetzt = jetzt or time.time()
    alt = not datei.exists() or jetzt - datei.stat().st_mtime > ALTER_MAX
    python = ordner / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if alt and python.exists():
        try:
            subprocess.run([str(python), "-m", "telefon_agent.kostenbericht", "--json", str(datei)], cwd=ordner,
                           capture_output=True, timeout=45, check=False)
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        return json.loads(datei.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def holen(telefon, wurzel: Path) -> dict | None:
    if telefon is not None and getattr(telefon, "eingerichtet", False):
        try:
            return telefon._aufruf("/verwaltung/kosten/dienste")
        except Exception:
            pass
    return lokal(agent_ordner(wurzel))


def geld(betrag, waehrung: str = "USD") -> str:
    if betrag is None:
        return "–"
    zeichen = "€" if str(waehrung).upper() == "EUR" else "$"
    if 0 < abs(betrag) < 0.01:
        return f"{betrag * 100:.2f} ct".replace(".", ",")
    return f"{betrag:.2f} {zeichen}".replace(".", ",")


def echt_text(a: dict) -> str:
    q = a.get("quelle")
    if q == "api":
        w = a.get("waehrung", "USD")
        teile = [f"{n} {geld(a[k], w)}" for n, k in (("Monat", "monat"), ("Guthaben", "guthaben"), ("Gratis übrig", "gratis_rest")) if k in a]
        return " · ".join(teile) or "abgefragt"
    if q == "fehler":
        return f"Abfrage fehlgeschlagen ({a.get('fehler', '?')})"
    if q == "nicht_eingerichtet":
        return "kein Schlüssel für die Abfrage"
    return "keine Abfrage möglich"


def fuer_anzeige(b: dict | None, jarvis_api: dict | None = None) -> dict | None:
    """Zeilen für die Kostenkarte. jarvis_api = api-kosten.json des Dashboards (zählt zur Claude API)."""
    if not b or not b.get("dienste"):
        return None
    zeilen, summe = [], {"heute": 0.0, "monat": 0.0, "gesamt": 0.0}
    for d in b["dienste"]:
        g = dict(d.get("gezaehlt", {}))
        notiz = ""
        if d.get("kennung") == "anthropic" and jarvis_api:
            g["monat"] = g.get("monat", 0) + float(jarvis_api.get("monat_usd", 0))
            g["gesamt"] = g.get("gesamt", 0) + float(jarvis_api.get("gesamt_usd", 0))
            if jarvis_api.get("tag") == time.strftime("%Y-%m-%d"):
                g["heute"] = g.get("heute", 0) + float(jarvis_api.get("heute_usd", 0))
            notiz = "inkl. Dashboard-Gespräche"
        for k in summe:
            summe[k] += float(g.get(k, 0) or 0)
        fix = " · ".join(f"{geld(f['betrag'], f['waehrung'])}/{JE.get(f['je'], f['je'])}" + (f" ({f['was']})" if f.get("was") else "")
                         for f in d.get("fix", []))
        zeilen.append({
            "name": d["name"], "rolle": d.get("rolle", ""),
            "heute": geld(g.get("heute", 0)), "monat": geld(g.get("monat", 0)), "gesamt": geld(g.get("gesamt", 0)),
            "echt": echt_text(d.get("anbieter", {})), "fix": fix, "gratis": d.get("gratis", ""),
            "konsole": d.get("konsole", ""), "notiz": notiz, "hinweis": d.get("anbieter", {}).get("hinweis", ""),
        })
    return {"zeilen": zeilen, "summe": {k: geld(v) for k, v in summe.items()},
            "erstellt": b.get("erstellt"), "erklaerung": b.get("erklaerung", "")}
