"""python -m brain_bruecke schluessel <datei>   erzeugt den Brain-Schluessel
python -m brain_bruecke pruefen <bruecke.toml>  prueft nur die Chain
python -m brain_bruecke starten <bruecke.toml>  baut den Tunnel auf und haelt ihn
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

from telefon_agent.tunnel.protokoll import brain_schluessel_neu


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    if len(sys.argv) != 3 or sys.argv[1] not in ("schluessel", "pruefen", "starten"):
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
    from .bruecke import Einstellungen, dauerbetrieb
    from .chain import pruefen

    e = Einstellungen.laden(pfad)
    if befehl == "pruefen":
        r = pruefen(e.oasis, e.app_id, e.netz, e.paratime, e.erwartete_enclaves)
        print("Chain in Ordnung. Tunnel-Fingerabdruecke:", ", ".join(sorted(r.fingerabdruecke)))
        return
    asyncio.run(dauerbetrieb(e))


if __name__ == "__main__":
    main()
