"""Telefonie-Adapter fuer Twilio Media Streams (Audio per WebSocket, kein UDP).

- Prueft die Signatur jedes Webhooks (X-Twilio-Signature, HMAC-SHA1 mit dem Auth-Token).
- Antwortet mit TwiML <Connect><Stream>, die WebSocket-Adresse enthaelt ein
  Einmal-Token, damit sich niemand sonst auf den Medienkanal schalten kann.
- Startet ausgehende Anrufe und stellt laufende Anrufe zum Eigentuemer durch.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from xml.sax.saxutils import escape, quoteattr

import httpx

API = "https://api.twilio.com/2010-04-01"


def signatur(auth_token: str, url: str, parameter: dict[str, str]) -> str:
    daten = url + "".join(k + parameter[k] for k in sorted(parameter))
    mac = hmac.new(auth_token.encode(), daten.encode(), hashlib.sha1).digest()
    return base64.b64encode(mac).decode()


def signatur_gueltig(auth_token: str, url: str, parameter: dict[str, str], erhalten: str) -> bool:
    if not auth_token or not erhalten:
        return False
    return hmac.compare_digest(signatur(auth_token, url, parameter), erhalten)


def twiml_stream(ws_url: str, parameter: dict[str, str]) -> str:
    teile = "".join(f"<Parameter name={quoteattr(k)} value={quoteattr(v)}/>" for k, v in parameter.items())
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f"<Response><Connect><Stream url={quoteattr(ws_url)}>{teile}</Stream></Connect></Response>"
    )


def twiml_ansage(text: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<Response><Say language="de-DE">{escape(text)}</Say><Hangup/></Response>'
    )


def twiml_durchstellen(ziel: str, absender: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f"<Response><Dial callerId={quoteattr(absender)} timeout=\"25\"><Number>{escape(ziel)}</Number></Dial></Response>"
    )


class TwilioTelefonie:
    def __init__(self, account_sid: str, auth_token: str, nummer: str):
        self._sid = account_sid
        self._token = auth_token
        self.nummer = nummer

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(auth=(self._sid, self._token), timeout=15)

    def anruf_antwort(self, parameter: dict[str, str], ws_url: str) -> str:
        return twiml_stream(ws_url, parameter)

    async def anruf_starten(self, ziel: str, ws_url: str, anlass: str) -> str:
        twiml = twiml_stream(ws_url, {"richtung": "ausgehend"})
        async with self._client() as c:
            r = await c.post(
                f"{API}/Accounts/{self._sid}/Calls.json",
                data={"To": ziel, "From": self.nummer, "Twiml": twiml, "TimeLimit": "600"},
            )
            r.raise_for_status()
            return r.json()["sid"]

    async def durchstellen(self, call_sid: str, ziel: str) -> bool:
        async with self._client() as c:
            r = await c.post(
                f"{API}/Accounts/{self._sid}/Calls/{call_sid}.json",
                data={"Twiml": twiml_durchstellen(ziel, self.nummer)},
            )
            return r.status_code < 300
