"""Telefonie ueber einen beliebigen SIP-Anbieter (z. B. sipload), ohne Twilio und ohne Asterisk.

Nami registriert sich selbst per SIP (Pipecat-SIP-Transport auf baresip) ausgehend beim Anbieter.
Eingehende Anrufe kommen ueber dieselbe Registrierung, Ton per RTP mit STUN fuer NAT, Tasten per
RFC 4733 (telephone-event). Ein Anruf zur Zeit; ein zweiter bekommt "besetzt".
"""

from __future__ import annotations

import asyncio
import re
from typing import Awaitable, Callable

from loguru import logger

from ..konfig import Konfig

LANDESVORWAHL = "+49"  # shortcut: nationale Nummern gelten als deutsch, fuer andere Laender konfigurierbar machen


def sip_nummer(adresse: str) -> str:
    """Rufnummer aus einer SIP-Adresse ("sip:030123@host", "<sip:+49...@host>") im Format +49..."""
    teil = re.sub(r"^.*?sips?:", "", adresse or "").split("@")[0].split(";")[0]
    ziffern = "".join(z for z in teil if z.isdigit() or z == "+")
    if ziffern.startswith("00"):
        return "+" + ziffern[2:]
    if ziffern.startswith("0"):
        return LANDESVORWAHL + ziffern[1:]
    return ziffern


def ziel_uri(nummer: str, server: str) -> str:
    return f"sip:{nummer}@{server}"


def stun_parameter(stun: str) -> tuple[str, ...]:
    """baresip-Kontoparameter fuer NAT: Medienadresse per STUN; leer = ohne STUN (nur ohne NAT, z. B. lokaler Test)."""
    if not stun:
        return ()
    return ("medianat=stun", f"stunserver=stun:{stun.removeprefix('stun:')}")


# Ein Gespraech: bekommt Transport, Anrufdaten und den Rueckruf zum Annehmen bzw. Waehlen, wenn die Pipeline laeuft
Gespraech = Callable[[object, dict, Callable[[], Awaitable[None]]], Awaitable[None]]


class SipTelefonie:
    def __init__(self, k: Konfig):
        self.k = k
        self.registriert = False
        self.fehler = ""  # nur die Fehlerart, nie Inhalte
        self._waechter = None
        self.domain = k.sip_server if k.sip_port == 5060 else f"{k.sip_server}:{k.sip_port}"

    def _verbindung(self, eingehend: bool = True):
        from pipecat.transports.sip.connection import SIPConnection

        return SIPConnection(
            user=self.k.sip_benutzer,
            domain=self.domain,
            password=self.k.sip_passwort,
            transport=self.k.sip_transport,
            media_encryption="srtp" if self.k.sip_srtp else "none",  # SRTP-Schluessel (SDES) nur ueber TLS privat
            dtmf_mode="rtpevent",  # RFC 4733, damit die PIN ueber Tasten ankommt
            extra_params=stun_parameter(self.k.sip_stun) or None,
            rtp_timeout=30,  # kein Ton mehr = aufgelegt, auch wenn das BYE verloren geht
            route_inbound=eingehend,
        )

    def _transport(self, verbindung):
        from pipecat.transports.sip.transport import SIPParams, SIPTransport

        return SIPTransport(verbindung, SIPParams(audio_in_enabled=True, audio_out_enabled=True, auto_answer=False))

    async def bereitschaft(self, gespraech: Gespraech) -> None:
        """Haelt die Registrierung und nimmt eingehende Anrufe nacheinander an. Laeuft bis zum Abbruch."""
        try:
            # Haelt die Registrierung zwischen den Anrufen, bekommt selbst keine Anrufe
            self._waechter = self._verbindung(eingehend=False)

            @self._waechter.event_handler("registered")
            async def registriert(_v, _aor):
                self.registriert = True

            await self._waechter.connect()
        except Exception as fehler:
            self.registriert = False
            self.fehler = type(fehler).__name__
            logger.warning(f"SIP-Registrierung fehlgeschlagen: {self.fehler}")
            return
        while True:
            verbindung = self._verbindung()
            transport = self._transport(verbindung)
            angekommen: asyncio.Future = asyncio.get_running_loop().create_future()

            @verbindung.event_handler("incoming")
            async def eingang(_v, daten):
                if not angekommen.done():
                    angekommen.set_result(daten)

            await verbindung.connect()
            daten = await angekommen
            try:
                await gespraech(transport, daten, verbindung.answer)
            except Exception as fehler:  # Nur Fehlerart loggen, nie Inhalte
                logger.warning(f"SIP-Anruf abgebrochen: {type(fehler).__name__}")
            finally:
                await verbindung.disconnect()

    async def anruf_starten(self, ziel: str, gespraech: Gespraech) -> None:
        """Ruft an (Ziel ist schon gegen die Freigabeliste geprueft) und fuehrt das Gespraech."""
        verbindung = self._verbindung(eingehend=False)
        transport = self._transport(verbindung)

        async def waehlen() -> None:
            _sid, fehler = await transport.start_dialout({"sipUri": ziel_uri(ziel, self.domain)})
            if fehler:
                raise RuntimeError("Waehlen fehlgeschlagen")

        try:
            await gespraech(transport, {"sipTo": ziel, "direction": "out"}, waehlen)
        finally:
            await verbindung.disconnect()

    async def weiterleiten(self, transport, nummer: str) -> bool:
        # REFER: klappt nur, wenn der Anbieter Weiterleitungen per REFER annimmt
        fehler = await transport.sip_refer({"toEndPoint": ziel_uri(nummer, self.domain)})
        return fehler is None
