"""Echter SIP-Test mit baresip gegen eine lokale Gegenstelle (nur Linux, z. B. im Docker-Image).

Prueft ohne Zugangsdaten und ohne bezahlte Dienste: Registrierung, eingehender Anruf mit Ton,
PIN ueber Telefontasten (RFC 4733) und ausgehender Anruf.
"""
from __future__ import annotations

import asyncio
import os
import socket
import math
import struct

import pytest

pytest.importorskip("baresip")

from telefon_agent.adapter.brain_stub import BrainNichtVerbunden  # noqa: E402
from telefon_agent.adapter.telefonie_sip import SipTelefonie  # noqa: E402
from telefon_agent.kern.gespraech import Sitzung  # noqa: E402
from telefon_agent.kern.notizen import Notizbuch  # noqa: E402
from telefon_agent.kern.rechte import Klasse  # noqa: E402
from telefon_agent.ports import Anrufinfo  # noqa: E402
from tests.sip_gegenstelle import starten, zertifikat  # noqa: E402

# udp (Standard) oder tls: dann auch SRTP. Je Prozess nur eins, weil die SIP-Laufzeit prozessweit ist.
TRANSPORT = os.environ.get("SIP_TEST_TRANSPORT", "udp")
TLS = TRANSPORT == "tls"
VERSCHLUESSELUNG = "srtp" if TLS else "none"
from tests.test_kern import konfig  # noqa: E402

RATE = 16000


def eigene_ip() -> str:
    """Nicht-Loopback-Adresse: baresip waehlt Loopback-Ziele nur mit net_interface (das muesste auch der Adapter setzen)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))  # UDP-connect sendet nichts
        return s.getsockname()[0]


def ton(sekunden: float) -> bytes:
    n = int(RATE * sekunden)
    return b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / RATE))) for i in range(n))


async def mini_gespraech(transport, sitzung: Sitzung, start, ergebnisse: list) -> None:
    """Wie gespraech_fuehren, nur ohne STT/LLM/TTS: Ton raus, PIN-Pruefer rein."""
    from pipecat.frames.frames import EndFrame, OutputAudioRawFrame
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.worker import PipelineParams, PipelineWorker
    from pipecat.workers.runner import WorkerRunner

    from telefon_agent.pipeline import pin_prozessor

    async def gemeldet(ergebnis: str) -> None:
        ergebnisse.append(ergebnis)
        await worker.queue_frames([EndFrame()])

    pipeline = Pipeline([transport.input(), pin_prozessor(sitzung, gemeldet), transport.output()])
    worker = PipelineWorker(pipeline, params=PipelineParams(audio_in_sample_rate=RATE, audio_out_sample_rate=RATE))
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)

    @worker.event_handler("on_pipeline_started")
    async def gestartet(_w, _f):
        await start()

    @transport.event_handler("on_client_connected")
    async def verbunden(_t, _c):
        await worker.queue_frames([OutputAudioRawFrame(audio=ton(3), sample_rate=RATE, num_channels=1)])

    @transport.event_handler("on_client_disconnected")
    async def getrennt(_t, _c):
        await runner.cancel()

    await asyncio.wait_for(runner.run(), 30)


def sitzung_fuer(k, tmp_path, richtung: str) -> Sitzung:
    async def nichts(*_a):
        return False

    return Sitzung(
        konfig=k,
        anruf=Anrufinfo("t", "", "", richtung),
        klasse=Klasse.UNBEKANNT,
        notizbuch=Notizbuch(b"\x01" * 32, str(tmp_path)),
        brain=BrainNichtVerbunden(),
        weiterleiten=nichts,
        beenden=nichts,
    )


def test_sip_ende_zu_ende(tmp_path):
    from pipecat.transports.sip.connection import SIPConnection

    async def ablauf():
        ip = eigene_ip()
        if TLS:
            dateien = zertifikat(ip, tmp_path)
            os.environ["SIP_CA_FILE"] = dateien[0]  # selbstsigniert: baresip soll ihm vertrauen
            gegenstelle = await starten(ip, tls_dateien=dateien)
        else:
            gegenstelle = await starten(ip)
        k = konfig(
            telefonie_anbieter="sip",
            sip_server=ip,
            sip_port=5070,
            sip_benutzer="nami",
            sip_passwort="x",
            sip_transport=TRANSPORT,
            sip_srtp=TLS,
            eigentuemer_pin="4711",
            datenverzeichnis=str(tmp_path),
        )
        sip = SipTelefonie(k)
        ergebnisse: list[str] = []
        sitzungen: list[Sitzung] = []

        async def gespraech(transport, _daten, start):
            s = sitzung_fuer(k, tmp_path, "eingehend")
            sitzungen.append(s)
            await mini_gespraech(transport, s, start, ergebnisse)

        bereitschaft = asyncio.create_task(sip.bereitschaft(gespraech))
        for _ in range(100):
            if sip.registriert and gegenstelle.registrierungen >= 2:
                break
            await asyncio.sleep(0.05)
        assert sip.registriert, sip.fehler

        # Eingehend: Anrufer waehlt Nami, hoert den Ton, tippt die PIN
        anrufer = SIPConnection(user="anrufer", domain=f"{ip}:5070", password="x", dtmf_mode="rtpevent", rtp_timeout=30, transport=TRANSPORT, media_encryption=VERSCHLUESSELUNG, expose_headers=("P-Asserted-Identity", "X-VSA-Dial"))  # Laufzeit-Einstellungen wie im Adapter (eine SIP-Laufzeit je Prozess)
        await anrufer.connect()
        await anrufer.dial(f"sip:nami@{ip}:5070")
        await anrufer.wait_established(10)
        gehoert = 0
        for _ in range(100):
            gehoert += sum(1 for b in anrufer.read_audio(3200) if b)
            await asyncio.sleep(0.01)
        await anrufer.send_dtmf("4711#")
        for _ in range(200):
            if ergebnisse:
                break
            await asyncio.sleep(0.05)
        assert gehoert > 1000, "kein Ton von Nami angekommen"
        assert ergebnisse == ["ok"] and sitzungen[0].klasse is Klasse.EIGENTUEMER
        await anrufer.disconnect()

        # Ausgehend: Nami ruft den Anrufer an
        gerufen = SIPConnection(user="anrufer", domain=f"{ip}:5070", password="x", dtmf_mode="rtpevent", rtp_timeout=30, transport=TRANSPORT, media_encryption=VERSCHLUESSELUNG, expose_headers=("P-Asserted-Identity", "X-VSA-Dial"))  # Laufzeit-Einstellungen wie im Adapter (eine SIP-Laufzeit je Prozess)

        angenommen = asyncio.Event()

        @gerufen.event_handler("incoming")
        async def klingelt(v, _d):
            await v.answer()
            angenommen.set()

        await gerufen.connect()
        ergebnisse.clear()

        async def raus(transport, _daten, start):
            await mini_gespraech(transport, sitzung_fuer(k, tmp_path, "ausgehend"), start, ergebnisse)

        nami_ruft = asyncio.create_task(sip.anruf_starten("anrufer", raus))
        await asyncio.wait_for(angenommen.wait(), 10)  # wait_established braucht einen schon bestehenden Anruf
        await gerufen.wait_established(10)
        await gerufen.send_dtmf("0000#")
        await asyncio.wait_for(nami_ruft, 20)
        assert ergebnisse == ["falsch"]
        assert gegenstelle.medienprofile and all(p == ("RTP/SAVP" if TLS else "RTP/AVP") for p in gegenstelle.medienprofile)
        await gerufen.disconnect()
        bereitschaft.cancel()

    asyncio.run(ablauf())
