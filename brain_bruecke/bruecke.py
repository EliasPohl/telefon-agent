"""Brain-Bruecke: laeuft zu Hause neben dem Brain und waehlt sich in die Enklave ein.

  1. Chain pruefen: nur erwarteter Code, Tunnel-Fingerabdruck einer attestierten Replika
  2. wss://<adresse>/brain/tunnel oeffnen (ausgehend, Port 443, keine Portfreigabe noetig)
  3. Handshake (X25519 + ML-KEM-768, Ed25519-Signatur des Brain)
  4. Aufrufe der Enklave an den lokalen Motor weitergeben (nur suche, notiz_ablegen)

Start:  python -m brain_bruecke starten  bruecke.toml
"""

from __future__ import annotations

import asyncio
import logging
import random
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import websockets
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from telefon_agent.tunnel.protokoll import ClientHandshake, Kanal, TunnelFehler

from .chain import ChainFehler, pruefen
from .motor import Motor

log = logging.getLogger("brain_bruecke")


@dataclass
class Einstellungen:
    adresse: str
    app_id: str
    erwartete_enclaves: list[str]
    schluessel_datei: str
    netz: str = "testnet"
    paratime: str = "sapphire"
    oasis: str = "oasis"
    motor_befehl: list[str] = field(default_factory=list)
    motor_umgebung: dict[str, str] = field(default_factory=dict)
    motor_url: str = ""
    fingerabdruck_fest: str = ""  # nur fuer Tests ohne Chain

    @classmethod
    def laden(cls, pfad: str) -> "Einstellungen":
        roh = tomllib.loads(Path(pfad).read_text(encoding="utf-8"))
        motor = roh.get("motor", {})
        return cls(
            adresse=roh["enklave"]["adresse"],
            app_id=roh["enklave"]["app_id"],
            erwartete_enclaves=list(roh["enklave"]["erwartete_enclaves"]),
            netz=roh["enklave"].get("netz", "testnet"),
            paratime=roh["enklave"].get("paratime", "sapphire"),
            oasis=roh.get("oasis", "oasis"),
            schluessel_datei=roh["schluessel_datei"],
            motor_befehl=list(motor.get("befehl", [])),
            motor_umgebung=dict(motor.get("umgebung", {})),
            motor_url=motor.get("url", ""),
        )


def schluessel_laden(pfad: str) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(Path(pfad).read_text().strip()))


async def handshake(ws, ich: Ed25519PrivateKey, erlaubte_fps: set[str]) -> Kanal:
    import json

    hallo = json.loads(await ws.recv())
    letzter: Exception | None = None
    for fp in erlaubte_fps:  # mehrere Replikas moeglich; der Schluessel muss zu einer passen
        hs = ClientHandshake(ich, fp)
        try:
            antwort = hs.antwort(hallo)
        except TunnelFehler as fehler:
            letzter = fehler
            continue
        await ws.send(json.dumps(antwort))
        return hs.bestaetigung(await asyncio.wait_for(ws.recv(), 10))
    raise letzter or TunnelFehler("kein Fingerabdruck")


async def bedienen(ws, kanal: Kanal, motor: Motor) -> None:
    sperre = asyncio.Lock()

    async def bearbeiten(n: dict) -> None:
        try:
            text = await motor.aufrufen(str(n.get("werkzeug")), dict(n.get("argumente") or {}))
            antwort = {"typ": "ergebnis", "id": n.get("id"), "ok": True, "text": text}
        except Exception as fehler:
            log.warning("Aufruf abgelehnt oder fehlgeschlagen: %s", type(fehler).__name__)
            antwort = {"typ": "ergebnis", "id": n.get("id"), "ok": False}
        async with sperre:
            await ws.send(kanal.verpacken(antwort))

    async for rahmen in ws:
        n = kanal.entpacken(rahmen)
        if n.get("typ") == "aufruf":
            asyncio.create_task(bearbeiten(n))


async def einmal(e: Einstellungen, ich: Ed25519PrivateKey) -> None:
    if e.fingerabdruck_fest:
        fps = {e.fingerabdruck_fest}
    else:
        fps = (await asyncio.to_thread(pruefen, e.oasis, e.app_id, e.netz, e.paratime, e.erwartete_enclaves)).fingerabdruecke
    async with Motor(e.motor_befehl, e.motor_umgebung, e.motor_url) as motor:
        async with websockets.connect(e.adresse, open_timeout=15, ping_interval=20, max_size=2**20) as ws:
            kanal = await handshake(ws, ich, fps)
            log.warning("Tunnel steht (Fingerabdruck %s…)", next(iter(fps))[:12])
            await bedienen(ws, kanal, motor)


async def dauerbetrieb(e: Einstellungen) -> None:
    ich = schluessel_laden(e.schluessel_datei)
    pause = 2.0
    while True:
        try:
            await einmal(e, ich)
            pause = 2.0
        except (ChainFehler, TunnelFehler) as fehler:
            # Sicherheitsfehler: nicht schnell wiederholen
            log.error("Abgebrochen: %s", fehler)
            pause = 300.0
        except Exception as fehler:
            log.warning("Verbindung weg: %s", type(fehler).__name__)
            pause = min(pause * 2, 120.0)
        await asyncio.sleep(pause + random.uniform(0, 1))
