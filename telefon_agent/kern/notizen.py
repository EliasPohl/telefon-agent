"""Verschluesselte Nachrichten (AES-256-GCM). Der Schluessel kommt vom Schluessel-Port,
in ROFL also aus rofl-appd und existiert nur in der Enklave. Auf der Platte des
Betreibers liegt nur Chiffretext.
"""

from __future__ import annotations

import base64
import json
import os
import time
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class Notizbuch:
    def __init__(self, schluessel: bytes, verzeichnis: str):
        if len(schluessel) != 32:
            raise ValueError("Schluessel muss 32 Byte lang sein")
        self._aes = AESGCM(schluessel)
        self._datei = Path(verzeichnis) / "nachrichten.enc"
        self._datei.parent.mkdir(parents=True, exist_ok=True)

    def ablegen(self, eintrag: dict) -> None:
        eintrag = {"zeit": int(time.time()), **eintrag}
        nonce = os.urandom(12)
        chiffre = self._aes.encrypt(nonce, json.dumps(eintrag, ensure_ascii=False).encode(), b"nachricht-v1")
        with self._datei.open("a", encoding="ascii") as f:
            f.write(base64.b64encode(nonce + chiffre).decode() + "\n")

    def alle(self) -> list[dict]:
        if not self._datei.exists():
            return []
        ergebnis = []
        for zeile in self._datei.read_text(encoding="ascii").splitlines():
            roh = base64.b64decode(zeile)
            klar = self._aes.decrypt(roh[:12], roh[12:], b"nachricht-v1")
            ergebnis.append(json.loads(klar))
        return ergebnis

    def leeren(self) -> int:
        anzahl = len(self.alle())
        if self._datei.exists():
            self._datei.unlink()
        return anzahl
