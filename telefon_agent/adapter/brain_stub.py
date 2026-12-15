"""Brain-Adapter fuer S0/S1: nicht verbunden.

Ab S2/S3 ersetzt durch eine MCP-Bruecke: Das Brain waehlt sich von zu Hause ueber
den ROFL-Proxy (Port 443) in die Enklave ein, prueft vorher die Attestierung
(Bindung nach dem Handshake, Protokoll P3) und gibt erst dann Werkzeuge frei.
Solange nichts verbunden ist, laeuft der Agent im Notfallbetrieb (nur Mailbox).
"""

from __future__ import annotations


class BrainNichtVerbunden:
    def verbunden(self) -> bool:
        return False

    async def suche(self, frage: str) -> str:
        return ""

    async def notiz_ablegen(self, titel: str, text: str) -> bool:
        return False
