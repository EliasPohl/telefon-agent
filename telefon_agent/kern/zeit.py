"""Ortszeit fuer Tages- und Monatssummen.

Der Container laeuft in UTC. Ohne Umrechnung zaehlen Anrufe zwischen 0 und 1 Uhr
(Winter) bzw. 0 und 2 Uhr (Sommer) zum Vortag. ZEITZONE in der .env aendert die Zone.
"""

from __future__ import annotations

import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

STANDARD_ZONE = "Europe/Berlin"


def zone() -> ZoneInfo | None:
    try:
        return ZoneInfo(os.environ.get("ZEITZONE") or STANDARD_ZONE)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def tag(sekunden: float | None = None) -> str:
    """JJJJ-MM-TT in Ortszeit."""
    s = time.time() if sekunden is None else sekunden
    z = zone()
    if z is None:
        return time.strftime("%Y-%m-%d", time.localtime(s))
    return datetime.fromtimestamp(s, z).strftime("%Y-%m-%d")
