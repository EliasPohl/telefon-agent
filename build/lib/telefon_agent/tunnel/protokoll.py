"""S2: Hybrider, post-quanten-fester Tunnel zwischen Brain (zu Hause) und Enklave.

Ablauf (Protokoll "P3": Bindung an die Attestierung nach dem Handshake, nicht im TLS):

1. Die Enklave leitet beim Start feste Schluessel aus rofl-appd ab (X25519 + ML-KEM-768)
   und veroeffentlicht nur deren Fingerabdruck als Replika-Metadatum ``tunnel_fp``.
   Die Chain nimmt eine Replika nur an, wenn ihr TDX-Nachweis zur Code-Richtlinie passt.
   Wer den Fingerabdruck von der Chain liest, weiss also: dieser Schluessel lebt nur in
   genau diesem gepruefen Code.
2. Das Brain waehlt sich ueber den ROFL-Proxy ein (wss, Port 443), bekommt die
   oeffentlichen Schluessel plus einen frischen X25519-Schluessel der Enklave und prueft
   den Fingerabdruck gegen die Chain.
3. Das Brain kapselt ein ML-KEM-Geheimnis, rechnet zwei X25519-Geheimnisse und signiert
   das Protokoll mit seinem Ed25519-Schluessel (die Enklave kennt nur diesen einen).
4. Beide leiten per HKDF-SHA256 je einen Schluessel pro Richtung ab. Ab dann ist jede
   Nachricht AES-256-GCM mit strengem Zaehler (keine Wiederholung, keine Umsortierung).

Ein Angreifer braucht sowohl X25519 als auch ML-KEM gebrochen, um mitzulesen. Der
fluechtige Schluessel der Enklave sorgt fuer Vorwaertssicherheit.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import struct
from dataclasses import dataclass

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import mlkem
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

VERSION = "telefon-agent-tunnel-v1"
METADATEN_SCHLUESSEL = "tunnel_fp"


class TunnelFehler(Exception):
    pass


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def _unb64(s: str) -> bytes:
    return base64.b64decode(s, validate=True)


def _hash(*teile: bytes) -> bytes:
    h = hashlib.sha256()
    for t in teile:
        h.update(struct.pack(">I", len(t)))
        h.update(t)
    return h.digest()


# --- Schluessel der Enklave -------------------------------------------------------


@dataclass
class EnklavenSchluessel:
    x25519: X25519PrivateKey
    mlkem: mlkem.MLKEM768PrivateKey

    @classmethod
    def aus_saatgut(cls, saat_x: bytes, saat_kem: bytes) -> "EnklavenSchluessel":
        """Deterministisch aus rofl-appd-Schluesseln (bleibt ueber Neustarts gleich)."""
        if len(saat_x) != 32 or len(saat_kem) < 64:
            raise ValueError("Saatgut: 32 Byte (X25519) und 64 Byte (ML-KEM) noetig")
        return cls(
            X25519PrivateKey.from_private_bytes(saat_x),
            mlkem.MLKEM768PrivateKey.from_seed_bytes(saat_kem[:64]),
        )

    @classmethod
    def neu(cls) -> "EnklavenSchluessel":
        return cls(X25519PrivateKey.generate(), mlkem.MLKEM768PrivateKey.generate())

    def oeffentlich(self) -> tuple[bytes, bytes]:
        return self.x25519.public_key().public_bytes_raw(), self.mlkem.public_key().public_bytes_raw()

    def fingerabdruck(self) -> str:
        return fingerabdruck(*self.oeffentlich())


def fingerabdruck(pk_x: bytes, ek: bytes) -> str:
    return _hash(VERSION.encode(), pk_x, ek).hex()


# --- Sitzungsschluessel und Rahmen ---------------------------------------------------


class Kanal:
    """Verschluesselte Nachrichten mit strengem Zaehler je Richtung."""

    def __init__(self, k_senden: bytes, k_empfangen: bytes):
        self._senden = AESGCM(k_senden)
        self._empfangen = AESGCM(k_empfangen)
        self._n_senden = 0
        self._n_empfangen = 0

    def verpacken(self, nachricht: dict) -> str:
        nonce = struct.pack(">4xQ", self._n_senden)
        self._n_senden += 1
        daten = json.dumps(nachricht, ensure_ascii=False).encode()
        return _b64(self._senden.encrypt(nonce, daten, VERSION.encode()))

    def entpacken(self, rahmen: str) -> dict:
        nonce = struct.pack(">4xQ", self._n_empfangen)
        try:
            klar = self._empfangen.decrypt(nonce, _unb64(rahmen), VERSION.encode())
        except Exception as fehler:
            raise TunnelFehler("Rahmen ungueltig, wiederholt oder vertauscht") from fehler
        self._n_empfangen += 1
        return json.loads(klar)


def _schluessel_ableiten(geheimnisse: bytes, protokoll: bytes) -> tuple[bytes, bytes]:
    okm = HKDF(algorithm=hashes.SHA256(), length=64, salt=protokoll, info=VERSION.encode()).derive(geheimnisse)
    return okm[:32], okm[32:]  # (Brain -> Enklave, Enklave -> Brain)


# --- Enklaven-Seite (Server) ---------------------------------------------------------


class ServerHandshake:
    def __init__(self, schluessel: EnklavenSchluessel, brain_pubkey: bytes):
        self._s = schluessel
        self._brain = Ed25519PublicKey.from_public_bytes(brain_pubkey)
        self._fluechtig = X25519PrivateKey.generate()
        self._hallo: dict | None = None

    def hallo(self) -> dict:
        pk_x, ek = self._s.oeffentlich()
        self._hallo = {
            "v": VERSION,
            "pk_x": _b64(pk_x),
            "ek": _b64(ek),
            "epk_s": _b64(self._fluechtig.public_key().public_bytes_raw()),
            "zufall": _b64(os.urandom(32)),
        }
        return self._hallo

    def antwort(self, nachricht: dict) -> tuple[Kanal, str]:
        """Prueft die Antwort des Brain. Gibt den Kanal und die Bestaetigung zurueck."""
        if self._hallo is None:
            raise TunnelFehler("hallo() zuerst")
        try:
            epk_c = _unb64(nachricht["epk_c"])
            ct = _unb64(nachricht["ct"])
            sig = _unb64(nachricht["sig"])
        except (KeyError, ValueError) as fehler:
            raise TunnelFehler("Antwort unvollstaendig") from fehler
        protokoll = _protokoll(self._hallo, epk_c, ct)
        try:
            self._brain.verify(sig, protokoll)
        except Exception as fehler:
            raise TunnelFehler("Brain-Signatur ungueltig") from fehler
        c = X25519PublicKey.from_public_bytes(epk_c)
        try:
            geheim = self._s.x25519.exchange(c) + self._fluechtig.exchange(c) + self._s.mlkem.decapsulate(ct)
        except Exception as fehler:
            raise TunnelFehler("Schluesselaustausch fehlgeschlagen") from fehler
        k_c2s, k_s2c = _schluessel_ableiten(geheim, protokoll)
        kanal = Kanal(k_senden=k_s2c, k_empfangen=k_c2s)
        return kanal, kanal.verpacken({"typ": "bestaetigt", "protokoll": protokoll.hex()})


def _protokoll(hallo: dict, epk_c: bytes, ct: bytes) -> bytes:
    return _hash(
        VERSION.encode(),
        _unb64(hallo["pk_x"]),
        _unb64(hallo["ek"]),
        _unb64(hallo["epk_s"]),
        _unb64(hallo["zufall"]),
        epk_c,
        ct,
    )


# --- Brain-Seite (Client) ------------------------------------------------------------


class ClientHandshake:
    def __init__(self, brain_schluessel: Ed25519PrivateKey, erwarteter_fingerabdruck: str):
        self._ich = brain_schluessel
        self._fp = erwarteter_fingerabdruck.lower()
        self._protokoll = b""
        self._kanal: Kanal | None = None

    def antwort(self, hallo: dict) -> dict:
        if hallo.get("v") != VERSION:
            raise TunnelFehler("Unbekannte Protokollversion")
        pk_x, ek, epk_s = _unb64(hallo["pk_x"]), _unb64(hallo["ek"]), _unb64(hallo["epk_s"])
        if not hmac.compare_digest(fingerabdruck(pk_x, ek), self._fp):
            raise TunnelFehler("Fingerabdruck passt nicht zur Chain: Verbindung abgebrochen")
        fluechtig = X25519PrivateKey.generate()
        epk_c = fluechtig.public_key().public_bytes_raw()
        geteilt_kem, ct = mlkem.MLKEM768PublicKey.from_public_bytes(ek).encapsulate()
        geheim = (
            fluechtig.exchange(X25519PublicKey.from_public_bytes(pk_x))
            + fluechtig.exchange(X25519PublicKey.from_public_bytes(epk_s))
            + geteilt_kem
        )
        self._protokoll = _protokoll(hallo, epk_c, ct)
        k_c2s, k_s2c = _schluessel_ableiten(geheim, self._protokoll)
        self._kanal = Kanal(k_senden=k_c2s, k_empfangen=k_s2c)
        return {"epk_c": _b64(epk_c), "ct": _b64(ct), "sig": _b64(self._ich.sign(self._protokoll))}

    def bestaetigung(self, rahmen: str) -> Kanal:
        if self._kanal is None:
            raise TunnelFehler("antwort() zuerst")
        n = self._kanal.entpacken(rahmen)
        if n.get("typ") != "bestaetigt" or n.get("protokoll") != self._protokoll.hex():
            raise TunnelFehler("Schluesselbestaetigung falsch")
        return self._kanal


def brain_schluessel_neu() -> tuple[str, str]:
    """Erzeugt das Ed25519-Paar fuer das Brain: (privat_hex, oeffentlich_hex)."""
    k = Ed25519PrivateKey.generate()
    return k.private_bytes_raw().hex(), k.public_key().public_bytes_raw().hex()
