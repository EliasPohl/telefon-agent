"""TTS_ANBIETER=qwen3: Namis Stimme vom PC-Dienst, mit Rueckfall auf Pocket bei Ausfall oder Verzoegerung."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pytest

from telefon_agent.adapter import sprachdienste as sd


async def dienst(verzoegerung: float = 0.0, status: int = 200):
    """Mini-Stimmdienst wie nami_server.py: POST /v1/audio/speech/stream -> PCM16, Rate im Kopf."""

    async def bedienen(leser, schreiber):
        kopf = await leser.readuntil(b"\r\n\r\n")
        laenge = int([z for z in kopf.decode().split("\r\n") if z.lower().startswith("content-length")][0].split(":")[1])
        await leser.readexactly(laenge)
        await asyncio.sleep(verzoegerung)
        schreiber.write(f"HTTP/1.0 {status} X\r\nContent-Type: audio/L16\r\nX-Sample-Rate: 24000\r\n\r\n".encode())
        for _ in range(3):
            schreiber.write(b"\x01\x00" * 480)
            await schreiber.drain()
        schreiber.close()

    server = await asyncio.start_server(bedienen, "127.0.0.1", 0)
    return server, f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"


def test_strom_liefert_ton():
    async def ablauf():
        server, url = await dienst()
        async with server:
            rate, roh = await sd.qwen3_holen(url, "v3", "Hallo.")
        assert rate == 24000 and len(roh) == 3 * 960

    asyncio.run(ablauf())


@pytest.mark.parametrize("verzoegerung,status", [(1.0, 200), (0.0, 500)])
def test_strom_wirft_bei_verzoegerung_oder_fehler(verzoegerung, status):
    async def ablauf():
        server, url = await dienst(verzoegerung, status)
        async with server:
            with pytest.raises(Exception):
                await sd.qwen3_strom(url, "v3", "Hallo.", erstes_timeout=0.3)

    asyncio.run(ablauf())


class FalscherPocket:
    """Nimmt die Stelle von PocketTTSService ein: merkt sich, ob der Rueckfall sprach."""

    @dataclass
    class Settings:
        voice: str = ""
        language: object = None

    def __init__(self, settings=None, **_):
        self.rueckfall = 0

    async def run_tts(self, text, context_id):
        self.rueckfall += 1
        yield "pocket"

    async def start_tts_usage_metrics(self, text):
        pass

    async def stop_ttfb_metrics(self):
        pass

    async def _stream_audio_frames_from_iterator(self, it, *, in_sample_rate, context_id):
        async for stueck in it:
            yield (in_sample_rate, len(stueck))


def test_rueckfall_auf_pocket_und_eigene_stimme():
    async def ablauf():
        klasse = sd._qwen3_klasse(FalscherPocket)
        aus = klasse(url="http://127.0.0.1:9", stimme="v3")  # Port 9: niemand hoert zu
        assert [f async for f in aus.run_tts("Hallo.", "c1")] == ["pocket"] and aus.rueckfall == 1

        server, url = await dienst()
        async with server:
            an = klasse(url=url, stimme="v3")
            frames = [f async for f in an.run_tts("Hallo.", "c2")]
        assert an.rueckfall == 0 and sum(n for _, n in frames) == 3 * 960 and frames[0][0] == 24000

    asyncio.run(ablauf())


def test_begruessung_vorbereitet_und_in_anrufrate(tmp_path):
    from telefon_agent.konfig import Konfig

    async def ablauf():
        server, url = await dienst()
        k = Konfig(tts_anbieter="qwen3", tts_stimme="v3", tts_qwen_url=url)
        d = sd.Sprachdienste(k)
        assert await d.ansage_audio("Hallo.", 8000, str(tmp_path)) is None  # noch nicht vorbereitet
        async with server:
            await d.qwen3_vorbereiten("Hallo.", str(tmp_path))
        pcm = await d.ansage_audio("Hallo.", 8000, str(tmp_path))
        assert pcm and abs(len(pcm) - 3 * 960 // 3) <= 8  # 24 kHz -> 8 kHz: ein Drittel der Bytes

    asyncio.run(ablauf())


def test_stimme_bleibt_den_ganzen_anruf_gleich():
    """Ist die PC-Stimme zu Beginn nicht da, spricht der ganze Anruf die Ersatzstimme, auch wenn sie spaeter wiederkommt."""

    async def ablauf():
        klasse = sd._qwen3_klasse(FalscherPocket)
        aus = klasse(url="http://127.0.0.1:9", stimme="v3")
        assert [f async for f in aus.run_tts("Hallo.", "c1")] == ["pocket"]
        server, url = await dienst()
        async with server:
            aus._qwen_url = url  # Dienst ist jetzt erreichbar ...
            assert [f async for f in aus.run_tts("Noch was.", "c1")] == ["pocket"]  # ... gewechselt wird trotzdem nicht
        assert aus.modus == "pocket" and aus.rueckfall == 2

    asyncio.run(ablauf())


def test_begruessung_folgt_der_stimme_des_anrufs(tmp_path):
    from telefon_agent.konfig import Konfig

    async def ablauf():
        server, url = await dienst()
        k = Konfig(tts_anbieter="qwen3", tts_stimme="v3", tts_qwen_url=url)
        d = sd.Sprachdienste(k)
        async with server:
            await d.qwen3_vorbereiten("Hallo.", str(tmp_path))
        d._qwen3_dienst = sd._qwen3_klasse(FalscherPocket)(url="http://127.0.0.1:9", stimme="v3")
        assert await d.ansage_audio("Hallo.", 8000, str(tmp_path)) is None  # PC-Stimme weg: Begruessung mit Ersatzstimme

    asyncio.run(ablauf())


def test_ersatzstimme_ist_weiblich():
    assert sd.RUECKFALL_STIMME == "eponine"  # gemessen 163 Hz; alba (133 Hz) klang am Telefon maennlich
