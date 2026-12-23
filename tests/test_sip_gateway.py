"""SIP_MODUS=server mit echtem baresip (nur Linux): ein simuliertes Handy-Gateway meldet sich bei Nami an.

Prueft: Anmeldung ueber TLS mit Passwort, eingehender Anruf mit Anrufernummer in P-Asserted-Identity,
Ton, PIN ueber Tasten, abgehender Anruf ueber das Gateway mit X-VSA-Dial, alles mit SRTP.
Eigener Prozess noetig (die SIP-Laufzeit ist prozessweit): pytest tests/test_sip_gateway.py
"""
from __future__ import annotations

import asyncio

import pytest

pytest.importorskip("baresip")

from telefon_agent.adapter.telefonie_sip import SipTelefonie, sip_nummer  # noqa: E402
from telefon_agent.kern.rechte import Klasse  # noqa: E402
from tests.test_kern import konfig  # noqa: E402
from tests.test_sip_baresip import eigene_ip, mini_gespraech, sitzung_fuer  # noqa: E402

PORT = 5071


def test_handy_gateway_ende_zu_ende(tmp_path):
    from pipecat.transports.sip.connection import SIPConnection

    async def ablauf():
        ip = eigene_ip()
        k = konfig(
            telefonie_anbieter="sip",
            sip_modus="server",
            sip_gateway_benutzer="gateway",
            sip_gateway_passwort="pw-gateway",
            sip_server_adresse=ip,
            sip_server_port=PORT,
            sip_srtp=True,
            eigentuemer_pin="4711",
            datenverzeichnis=str(tmp_path),
        )
        sip = SipTelefonie(k)
        ergebnisse: list[str] = []
        sitzungen = []
        nummern: list[str] = []

        async def gespraech(transport, daten, start):
            nummern.append(sip_nummer((daten.get("sipHeaders") or {}).get("P-Asserted-Identity", "")))
            s = sitzung_fuer(k, tmp_path, "eingehend")
            sitzungen.append(s)
            await mini_gespraech(transport, s, start, ergebnisse)

        bereitschaft = asyncio.create_task(sip.bereitschaft(gespraech))
        for _ in range(100):
            if sip.registriert:
                break
            await asyncio.sleep(0.05)
        assert sip.registriert, sip.fehler
        assert sip.gateway_angemeldet is False

        def handy(passwort="pw-gateway"):
            # Laufzeit-Einstellungen wie im Adapter (eine SIP-Laufzeit je Prozess)
            return SIPConnection(user="gateway", domain=f"{ip}:{PORT}", password=passwort, transport="tls", media_encryption="srtp",
                                 dtmf_mode="rtpevent", rtp_timeout=30, expose_headers=("P-Asserted-Identity", "X-VSA-Dial"), net_interface=ip)

        # Falsches Passwort: keine Anmeldung
        falsch = handy("falsch")
        with pytest.raises(Exception):
            await asyncio.wait_for(falsch.connect(), 10)
        assert not sip.gateway_angemeldet
        await falsch.disconnect()

        telefon = handy()
        dial_kopf: list[str] = []

        @telefon.event_handler("incoming")
        async def nami_ruft_an(v, daten):
            dial_kopf.append((daten.get("sipHeaders") or {}).get("X-VSA-Dial", ""))
            await v.answer()

        await telefon.connect()
        for _ in range(100):
            if sip.gateway_angemeldet:
                break
            await asyncio.sleep(0.05)
        assert sip.gateway_angemeldet

        # Eingehend: Mobilfunkanruf, das Handy reicht ihn mit der Anrufernummer an Nami weiter
        await telefon.dial(f"sip:gateway@{ip}:{PORT}", headers={"P-Asserted-Identity": "<tel:+4930123456>"})
        await telefon.wait_established(10)
        gehoert = 0
        for _ in range(100):
            gehoert += sum(1 for b in telefon.read_audio(3200) if b)
            await asyncio.sleep(0.01)
        await telefon.send_dtmf("4711#")
        for _ in range(200):
            if ergebnisse:
                break
            await asyncio.sleep(0.05)
        assert nummern == ["+4930123456"]
        assert gehoert > 1000, "kein Ton von Nami angekommen"
        assert ergebnisse == ["ok"] and sitzungen[0].klasse is Klasse.EIGENTUEMER
        await telefon.hangup()
        await asyncio.sleep(1)

        # Abgehend: Nami ruft ueber das Handy an, die Zielnummer steht in X-VSA-Dial
        ergebnisse.clear()

        async def raus(transport, _daten, start):
            await mini_gespraech(transport, sitzung_fuer(k, tmp_path, "ausgehend"), start, ergebnisse)

        nami_ruft = asyncio.create_task(sip.anruf_starten("+4930999888", raus))
        for _ in range(200):
            if dial_kopf:
                break
            await asyncio.sleep(0.05)
        assert dial_kopf == ["+4930999888"]
        await telefon.wait_established(10)
        await telefon.send_dtmf("0000#")
        await asyncio.wait_for(nami_ruft, 20)
        assert ergebnisse == ["falsch"]
        await telefon.disconnect()
        bereitschaft.cancel()
        await sip.registrar.stoppen()

    asyncio.run(ablauf())
