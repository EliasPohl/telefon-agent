"""Schluessel-Adapter.

RoflSchluessel: holt Schluessel aus rofl-appd (Unix-Socket, nur in der Enklave).
Der Schluessel wird im TEE aus der App-Identitaet abgeleitet und bleibt gleich,
solange die App-ID gleich bleibt. Weder Betreiber noch Eigentuemer sehen ihn.

LokalSchluessel: nur fuer Entwicklung und Tests auf dem eigenen Rechner.
"""

from __future__ import annotations

import hashlib
import hmac

import httpx

from ..tunnel.protokoll import EnklavenSchluessel

ROFL_SOCKET = "/run/rofl-appd.sock"


class RoflSchluessel:
    def __init__(self, socket: str = ROFL_SOCKET):
        self._client = httpx.Client(transport=httpx.HTTPTransport(uds=socket), base_url="http://localhost", timeout=10)

    def faehigkeiten(self) -> set[str]:
        return {"tee", "app-identitaet"}

    def app_id(self) -> str:
        return self._client.get("/rofl/v1/app/id").text.strip()

    def datenschluessel(self, zweck: str) -> bytes:
        antwort = self._client.post("/rofl/v1/keys/generate", json={"key_id": f"telefon-agent/{zweck}", "kind": "raw-256"})
        antwort.raise_for_status()
        schluessel = bytes.fromhex(antwort.json()["key"].removeprefix("0x"))
        if len(schluessel) != 32:
            raise RuntimeError("rofl-appd lieferte keinen 256-Bit-Schluessel")
        return schluessel

    def metadaten_setzen(self, werte: dict[str, str]) -> None:
        # Landet als net.oasis.app.<name> in der Registrierung auf der Chain
        self._client.post("/rofl/v1/metadata", json=werte).raise_for_status()


class LokalSchluessel:
    def __init__(self, geheimnis_hex: str):
        if len(geheimnis_hex) < 64:
            raise ValueError("LOKALER_SCHLUESSEL_HEX braucht mindestens 32 Byte (64 Hex-Zeichen)")
        self._geheimnis = bytes.fromhex(geheimnis_hex)

    def faehigkeiten(self) -> set[str]:
        return {"lokal"}

    def datenschluessel(self, zweck: str) -> bytes:
        return hmac.new(self._geheimnis, f"telefon-agent/{zweck}".encode(), hashlib.sha256).digest()

    def metadaten_setzen(self, werte: dict[str, str]) -> None:
        self.metadaten = dict(werte)  # lokal: nur merken (fuer Tests)


def tunnel_schluessel(schluessel) -> EnklavenSchluessel:
    """Feste Tunnel-Schluessel aus dem Schluessel-Port (in ROFL: nur in der Enklave)."""
    return EnklavenSchluessel.aus_saatgut(
        schluessel.datenschluessel("tunnel-x25519"),
        schluessel.datenschluessel("tunnel-mlkem-1") + schluessel.datenschluessel("tunnel-mlkem-2"),
    )
