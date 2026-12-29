"""python -m brain_bruecke schluessel <datei>   erzeugt den Brain-Schluessel
python -m brain_bruecke pruefen <bruecke.toml>  prueft nur die Chain
python -m brain_bruecke starten <bruecke.toml>  baut den Tunnel auf und haelt ihn
python -m brain_bruecke lokal <nami-ordner>     Nami laeuft auf diesem PC (compose.zuhause.yaml)
python -m brain_bruecke frage <text>            fragt nur den Motor, zeigt Dauer und Antwort (Test)
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from pathlib import Path

from telefon_agent.tunnel.protokoll import brain_schluessel_neu


async def fragen(motor, frage: str) -> None:
    async with motor:
        for _ in range(2):  # der erste Aufruf laedt Modelle, der zweite zeigt die Dauer im Betrieb
            beginn = time.monotonic()
            try:
                antwort = await motor.aufrufen("suche", {"frage": frage})
            except Exception as fehler:
                antwort = f"Fehler: {type(fehler).__name__}"
            print(f"{time.monotonic() - beginn:.1f} s, {len(antwort)} Zeichen")
        print(antwort)


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    if len(sys.argv) != 3 or sys.argv[1] not in ("schluessel", "pruefen", "starten", "lokal", "frage"):
        print(__doc__)
        sys.exit(2)
    befehl, pfad = sys.argv[1], sys.argv[2]
    if befehl == "schluessel":
        if Path(pfad).exists():
            sys.exit(f"{pfad} gibt es schon, nicht ueberschrieben.")
        privat, oeffentlich = brain_schluessel_neu()
        Path(pfad).write_text(privat)
        print("Privater Schluessel gespeichert in", pfad, "(nie weitergeben)")
        print("Als ROFL-Secret BRAIN_SCHLUESSEL_OEFFENTLICH setzen:")
        print(oeffentlich)
        return
    from .bruecke import Einstellungen, dauerbetrieb, lokale_einstellungen, motor_standard
    from .motor import Motor

    if befehl == "lokal":
        asyncio.run(dauerbetrieb(lokale_einstellungen(pfad)))
        return
    if befehl == "frage":
        asyncio.run(fragen(Motor(*motor_standard()), pfad))
        return
    from .chain import pruefen

    e = Einstellungen.laden(pfad)
    if befehl == "pruefen":
        r = pruefen(e.oasis, e.app_id, e.netz, e.paratime, e.erwartete_enclaves)
        print("Chain in Ordnung. Tunnel-Fingerabdruecke:", ", ".join(sorted(r.fingerabdruecke)))
        return
    asyncio.run(dauerbetrieb(e))


if __name__ == "__main__":
    main()
