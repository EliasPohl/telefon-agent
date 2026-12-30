"""Sprachdienste: Erkennung (STT), Gehirn (Claude Haiku) und Ausgabe (TTS).

Standard fuer niedrige Kosten: Deepgram fuer die Erkennung, Pocket TTS lokal im
Container fuer die Stimme (kostenlos, braucht aber CPU). Alles ist austauschbar.
Schwere Bibliotheken werden erst beim Gebrauch geladen.
"""

from __future__ import annotations

from ..konfig import Konfig


from loguru import logger


class Sprachdienste:
    def __init__(self, konfig: Konfig):
        self.k = konfig

    def stt(self):
        if self.k.stt_anbieter == "whisper":
            from pipecat.services.whisper.stt import WhisperSTTService
            from pipecat.transcriptions.language import Language

            return WhisperSTTService(settings=WhisperSTTService.Settings(language=Language.DE))
        from pipecat.services.deepgram.stt import DeepgramSTTService

        # endpointing aus: das Sprecherende entscheiden VAD und Smart Turn (sonst doppeltes Warten)
        return DeepgramSTTService(
            api_key=self.k.deepgram_api_key,
            base_url=f"wss://{self.k.deepgram_host}",
            settings=DeepgramSTTService.Settings(model="nova-3", language="de", smart_format=True, endpointing=False),
        )

    def llm(self, systemanweisung: str):
        from pipecat.services.anthropic.llm import AnthropicLLMService

        return AnthropicLLMService(
            api_key=self.k.anthropic_api_key,
            settings=AnthropicLLMService.Settings(
                model=self.k.modell,
                system_instruction=systemanweisung,
                max_tokens=1024,  # Haiku 5.5 denkt immer mit; 300 reichte bei langen Kontexten nicht fuer Denken plus Antwort
                effort="low",  # kurze Antwortzeit; Haiku 5.5 steht sonst auf "medium"
                enable_prompt_caching=True,
            ),
        )

    def tts(self):
        """TTS_ANBIETER: deepgram | pocket (lokal, kostenlos) | qwen3 (Namis Stimme vom PC, Rueckfall Pocket)."""
        from ..kern.aussprache import sprechtext

        async def gesprochen(text: str, _art: str) -> str:
            return sprechtext(text)

        dienst = self._tts()
        dienst.add_text_transformer(gesprochen)
        return dienst

    def _tts(self):
        a = self.k.tts_anbieter
        if a == "deepgram":
            from pipecat.services.deepgram.tts import DeepgramTTSService

            return DeepgramTTSService(
                api_key=self.k.deepgram_api_key,
                base_url=f"wss://{self.k.deepgram_host}",
                settings=DeepgramTTSService.Settings(voice=self.k.tts_stimme or "aura-2-viktoria-de"),
            )
        if a not in ("pocket", "qwen3"):
            raise ValueError(f"Unbekannter TTS_ANBIETER: {a}")
        from pipecat.services.pocket_tts.tts import PocketTTSService
        from pipecat.transcriptions.language import Language

        if a == "qwen3":
            # Pocket mit der Ersatzstimme bleibt geladen: der Anruf darf nie stumm bleiben
            # shortcut: merkt sich den Dienst des laufenden Anrufs fuer die Begruessung; geht, weil Nami nur einen Anruf zugleich annimmt
            self._qwen3_dienst = _qwen3_klasse(PocketTTSService)(url=self.k.tts_qwen_url, stimme=self.k.tts_stimme or "v3")
            return self._qwen3_dienst
        # Eine Referenz-WAV klont die Stimme; sonst eine Katalogstimme
        stimme = self.k.tts_referenz_wav or self.k.tts_stimme or RUECKFALL_STIMME
        return PocketTTSService(settings=PocketTTSService.Settings(voice=stimme, language=Language.DE))

    async def ansage_audio(self, text: str, rate: int, verzeichnis: str) -> bytes | None:
        """Feste Ansage als 16-bit-PCM (mono) in der Ausgabe-Rate, einmal erzeugt und dann aus dem Cache.

        Fuer Deepgram (REST) und qwen3. Sonst None: dann spricht die TTS den Text wie gewohnt.
        Der Schluessel des Caches enthaelt Stimme, Rate und Text, eine Aenderung erzeugt also neu.
        """
        from ..kern.aussprache import sprechtext

        text = sprechtext(text)
        if self.k.tts_anbieter == "qwen3":
            return await self._qwen3_ansage(text, rate, verzeichnis)
        if self.k.tts_anbieter != "deepgram":
            return None
        import hashlib
        from pathlib import Path

        import httpx

        stimme = self.k.tts_stimme or "aura-2-viktoria-de"
        name = hashlib.sha256(f"{stimme}|{rate}|{text}".encode()).hexdigest()[:24]
        datei = Path(verzeichnis) / "ansagen" / f"{name}.pcm"
        if datei.exists():
            return datei.read_bytes()
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.post(
                    f"https://{self.k.deepgram_host}/v1/speak",
                    params={"model": stimme, "encoding": "linear16", "sample_rate": rate, "container": "none"},
                    headers={"Authorization": f"Token {self.k.deepgram_api_key}"},
                    json={"text": text},
                )
                r.raise_for_status()
        except httpx.HTTPError:
            return None  # Rueckfall: normale TTS
        datei.parent.mkdir(parents=True, exist_ok=True)
        datei.write_bytes(r.content)
        return r.content

    def _qwen3_datei(self, text: str, verzeichnis: str):
        import hashlib
        from pathlib import Path

        schluessel = f"qwen3|{self.k.tts_stimme or 'v3'}|{text}".encode()
        return Path(verzeichnis) / "ansagen" / f"{hashlib.sha256(schluessel).hexdigest()[:24]}.pcm24k"

    async def qwen3_vorbereiten(self, text: str, verzeichnis: str) -> None:
        """Beim Start einmal mit Namis Stimme rendern. Waehrend eines Anrufs nie: der Dienst arbeitet nur eins nach dem anderen."""
        from ..kern.aussprache import sprechtext

        datei = self._qwen3_datei(sprechtext(text), verzeichnis)
        if datei.exists():
            return
        try:
            rate, roh = await qwen3_holen(self.k.tts_qwen_url, self.k.tts_stimme or "v3", sprechtext(text), erstes_timeout=30)
        except Exception as fehler:
            logger.warning(f"Begruessung mit Namis Stimme nicht vorbereitet ({type(fehler).__name__}), Anrufe nutzen den Strom")
            return
        if rate != 24000:
            from pipecat.audio.utils import create_file_resampler

            roh = await create_file_resampler().resample(roh, rate, 24000)
        datei.parent.mkdir(parents=True, exist_ok=True)
        datei.write_bytes(roh)
        logger.info("Begruessung mit Namis Stimme vorbereitet")

    async def _qwen3_ansage(self, text: str, rate: int, verzeichnis: str) -> bytes | None:
        from pipecat.audio.utils import create_file_resampler

        dienst = getattr(self, "_qwen3_dienst", None)
        if dienst is not None and await dienst.entscheiden() != "qwen3":
            return None  # PC-Stimme gerade nicht da: dann spricht auch die Begruessung die Ersatzstimme, kein Wechsel
        datei = self._qwen3_datei(text, verzeichnis)
        if not datei.exists():
            return None  # noch nicht vorbereitet: die TTS spricht im Strom
        return await create_file_resampler().resample(datei.read_bytes(), 24000, rate)


QWEN3_ERSTES_TIMEOUT = 1.5  # s bis zum ersten Ton; gemessen meist 0,3-0,5 s, laenger heisst: Dienst belegt oder aus
QWEN3_START_TIMEOUT = 3.0  # Probe zu Beginn des Anrufs: entscheidet die Stimme fuer das ganze Gespraech
QWEN3_IM_GESPRAECH_TIMEOUT = 8.0  # danach lieber warten als die Stimme wechseln
# Weibliche Pocket-Katalogstimme (VCTK p262), Grundton 163 Hz wie v3 (gemessen 24.12.2026); nie eine Maennerstimme
RUECKFALL_STIMME = "eponine"


async def qwen3_strom(url: str, stimme: str, text: str, erstes_timeout: float = QWEN3_ERSTES_TIMEOUT):
    """Startet den Strom beim PC-Dienst. Gibt (rate, Rest-Iterator) zurueck, sobald der erste Ton da ist.

    Wirft, wenn der Dienst nicht antwortet oder nicht rechtzeitig Ton liefert."""
    import asyncio

    import httpx

    client = httpx.AsyncClient(timeout=httpx.Timeout(max(5.0, erstes_timeout), connect=erstes_timeout))
    try:
        anfrage = client.build_request("POST", f"{url.rstrip('/')}/v1/audio/speech/stream", json={"input": text, "voice": stimme})
        antwort = await asyncio.wait_for(client.send(anfrage, stream=True), erstes_timeout)
        antwort.raise_for_status()
        rate = int(antwort.headers.get("X-Sample-Rate", "24000"))
        stuecke = antwort.aiter_bytes()
        erstes = await asyncio.wait_for(stuecke.__anext__(), erstes_timeout)
    except BaseException:
        await client.aclose()
        raise

    async def rest():
        try:
            yield erstes
            async for stueck in stuecke:
                yield stueck
        finally:
            await antwort.aclose()
            await client.aclose()

    return rate, rest()


async def qwen3_holen(url: str, stimme: str, text: str, erstes_timeout: float = QWEN3_ERSTES_TIMEOUT) -> tuple[int, bytes]:
    rate, strom = await qwen3_strom(url, stimme, text, erstes_timeout)
    roh = b"".join([s async for s in strom])
    return rate, roh[: len(roh) // 2 * 2]


def _qwen3_klasse(basis):
    """Pocket-Dienst, der zuerst Namis eigene Stimme vom PC holt und nur bei Ausfall selbst spricht."""
    from loguru import logger

    class Qwen3TTSService(basis):
        def __init__(self, *, url: str, stimme: str, **kwargs):
            from pipecat.transcriptions.language import Language

            super().__init__(settings=basis.Settings(voice=RUECKFALL_STIMME, language=Language.DE), **kwargs)
            self._qwen_url, self._qwen_stimme = url, stimme
            self.modus: str | None = None  # "qwen3" oder "pocket", einmal je Anruf

        async def entscheiden(self) -> str:
            if self.modus is None:
                try:
                    await qwen3_holen(self._qwen_url, self._qwen_stimme, "Ja.", QWEN3_START_TIMEOUT)
                    self.modus = "qwen3"
                except Exception as fehler:
                    logger.warning(f"Nami-Stimme nicht verfuegbar ({type(fehler).__name__}), ganzer Anruf mit Ersatzstimme")
                    self.modus = "pocket"
            return self.modus

        async def run_tts(self, text: str, context_id: str):
            if await self.entscheiden() == "pocket":
                async for frame in super().run_tts(text, context_id):
                    yield frame
                return
            try:
                rate, strom = await qwen3_strom(self._qwen_url, self._qwen_stimme, text, QWEN3_IM_GESPRAECH_TIMEOUT)
            except Exception as fehler:  # selten: Dienst mitten im Anruf weg; einmal wechseln ist besser als Stille
                logger.warning(f"Nami-Stimme mitten im Anruf weg ({type(fehler).__name__}), Rest mit Ersatzstimme")
                self.modus = "pocket"
                async for frame in super().run_tts(text, context_id):
                    yield frame
                return
            await self.start_tts_usage_metrics(text)
            try:
                async for frame in self._stream_audio_frames_from_iterator(strom, in_sample_rate=rate, context_id=context_id):
                    await self.stop_ttfb_metrics()
                    yield frame
            except Exception as fehler:  # Abriss mitten im Satz: Rest faellt weg, der Anruf laeuft weiter
                logger.warning(f"Nami-Stimme abgebrochen: {type(fehler).__name__}")
            finally:
                await self.stop_ttfb_metrics()

    return Qwen3TTSService
