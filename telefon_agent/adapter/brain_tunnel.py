"""S3: Brain-Adapter ueber den Tunnel (Enklaven-Seite).

Das Brain zu Hause waehlt sich ein (WebSocket /brain/tunnel), der Handshake aus
``tunnel.protokoll`` laeuft, danach ruft die Enklave ueber den Kanal genau zwei
Werkzeuge auf: ``suche`` und ``notiz_ablegen``. Was das Brain davon wirklich
ausfuehrt, entscheidet zusaetzlich die Bruecke zu Hause (zweite Rechtepruefung).
Ist nichts verbunden, laeuft der Agent im Notfallbetrieb (nur Mailbox).
"""

from __future__ import annotations

import asyncio
import itertools

from fastapi import WebSocket
from loguru import logger

from ..tunnel.protokoll import EnklavenSchluessel, Kanal, ServerHandshake, TunnelFehler

ANTWORT_FRIST_SEKUNDEN = 8.0  # etwas mehr als die Fristen der Bruecke; Nami sagt vorher, dass sie nachsieht
HANDSHAKE_FRIST_SEKUNDEN = 10.0
PING_SEKUNDEN = 20.0
ERLAUBTE_WERKZEUGE = {"suche", "notiz_ablegen"}


class BrainTunnel:
    def __init__(self, schluessel: EnklavenSchluessel, brain_pubkey_hex: str):
        self._schluessel = schluessel
        self._brain_pubkey = bytes.fromhex(brain_pubkey_hex) if brain_pubkey_hex else b""
        self._ws: WebSocket | None = None
        self._kanal: Kanal | None = None
        self._offen: dict[int, asyncio.Future] = {}
        self._ids = itertools.count(1)
        self._sperre = asyncio.Lock()

    # --- Brain-Port ---------------------------------------------------------------

    def verbunden(self) -> bool:
        return self._kanal is not None

    async def suche(self, frage: str) -> str:
        antwort = await self._aufruf("suche", {"frage": frage[:500]})
        return antwort or ""

    async def notiz_ablegen(self, titel: str, text: str) -> bool:
        antwort = await self._aufruf("notiz_ablegen", {"titel": titel[:120], "text": text[:4000]})
        return antwort is not None

    # --- Verbindung ---------------------------------------------------------------

    async def bedienen(self, ws: WebSocket) -> None:
        """Laeuft fuer die Dauer einer Brain-Verbindung."""
        if not self._brain_pubkey:
            await ws.close(code=1008)
            return
        await ws.accept()
        try:
            hs = ServerHandshake(self._schluessel, self._brain_pubkey)
            await ws.send_json(hs.hallo())
            antwort = await asyncio.wait_for(ws.receive_json(), HANDSHAKE_FRIST_SEKUNDEN)
            kanal, bestaetigung = hs.antwort(antwort)
            await ws.send_text(bestaetigung)
        except (TunnelFehler, asyncio.TimeoutError, ValueError, KeyError) as fehler:
            logger.warning(f"Brain-Handshake abgelehnt: {type(fehler).__name__}")
            await ws.close(code=1008)
            return

        alt = self._ws
        self._ws, self._kanal = ws, kanal
        if alt is not None:  # Nur eine Brain-Verbindung zur Zeit; die neue gewinnt
            try:
                await alt.close()
            except Exception:
                pass
        ping = asyncio.create_task(self._pingen(ws, kanal))
        try:
            while True:
                rahmen = await ws.receive_text()
                nachricht = kanal.entpacken(rahmen)
                if nachricht.get("typ") == "ergebnis":
                    zukunft = self._offen.pop(int(nachricht.get("id", -1)), None)
                    if zukunft and not zukunft.done():
                        zukunft.set_result(nachricht)
        except Exception as fehler:
            if not isinstance(fehler, (asyncio.CancelledError,)):
                logger.warning(f"Brain-Tunnel getrennt: {type(fehler).__name__}")
        finally:
            ping.cancel()
            if self._ws is ws:
                self._ws, self._kanal = None, None
                for z in self._offen.values():
                    if not z.done():
                        z.set_result({"ok": False})
                self._offen.clear()

    async def _pingen(self, ws: WebSocket, kanal: Kanal) -> None:
        while True:
            await asyncio.sleep(PING_SEKUNDEN)
            async with self._sperre:
                await ws.send_text(kanal.verpacken({"typ": "ping"}))

    async def _aufruf(self, werkzeug: str, argumente: dict) -> str | None:
        if werkzeug not in ERLAUBTE_WERKZEUGE or self._ws is None or self._kanal is None:
            return None
        nr = next(self._ids)
        zukunft = asyncio.get_running_loop().create_future()
        self._offen[nr] = zukunft
        try:
            async with self._sperre:
                await self._ws.send_text(
                    self._kanal.verpacken({"typ": "aufruf", "id": nr, "werkzeug": werkzeug, "argumente": argumente})
                )
            ergebnis = await asyncio.wait_for(zukunft, ANTWORT_FRIST_SEKUNDEN)
        except Exception:
            return None
        finally:
            self._offen.pop(nr, None)
        if not ergebnis.get("ok"):
            return None
        return str(ergebnis.get("text", ""))
