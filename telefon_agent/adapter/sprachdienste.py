"""Sprachdienste: Erkennung (STT), Gehirn (Claude Haiku) und Ausgabe (TTS).

Standard fuer niedrige Kosten: Deepgram fuer die Erkennung, Pocket TTS lokal im
Container fuer die Stimme (kostenlos, braucht aber CPU). Alles ist austauschbar.
Schwere Bibliotheken werden erst beim Gebrauch geladen.
"""

from __future__ import annotations

from ..konfig import Konfig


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
            mip_opt_out=self.k.deepgram_mip_opt_out,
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
        """TTS_ANBIETER: deepgram | pocket (lokal, kostenlos) | qwen3 (Platzhalter)."""
        a = self.k.tts_anbieter
        if a == "deepgram":
            from pipecat.services.deepgram.tts import DeepgramTTSService

            return DeepgramTTSService(
                api_key=self.k.deepgram_api_key,
                base_url=f"wss://{self.k.deepgram_host}",
                settings=DeepgramTTSService.Settings(voice=self.k.tts_stimme or "aura-2-viktoria-de"),
                mip_opt_out=self.k.deepgram_mip_opt_out,
            )
        if a == "qwen3":
            # shortcut: nur die Schnittstelle (24 kHz, satzweise); Modellwahl kommt spaeter
            raise NotImplementedError("TTS_ANBIETER=qwen3 ist noch ein Platzhalter")
        if a != "pocket":
            raise ValueError(f"Unbekannter TTS_ANBIETER: {a}")
        from pipecat.services.pocket_tts.tts import PocketTTSService
        from pipecat.transcriptions.language import Language

        # Eine Referenz-WAV klont die Stimme; sonst eine Katalogstimme
        stimme = self.k.tts_referenz_wav or self.k.tts_stimme or "alba"
        return PocketTTSService(settings=PocketTTSService.Settings(voice=stimme, language=Language.DE))

    async def ansage_audio(self, text: str, rate: int, verzeichnis: str) -> bytes | None:
        """Feste Ansage als 16-bit-PCM (mono) in der Ausgabe-Rate, einmal erzeugt und dann aus dem Cache.

        Nur fuer Deepgram (REST). Sonst None: dann spricht die TTS den Text wie gewohnt.
        Der Schluessel des Caches enthaelt Stimme, Rate und Text, eine Aenderung erzeugt also neu.
        """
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
                    params={"model": stimme, "encoding": "linear16", "sample_rate": rate, "container": "none",
                            "mip_opt_out": str(self.k.deepgram_mip_opt_out).lower()},
                    headers={"Authorization": f"Token {self.k.deepgram_api_key}"},
                    json={"text": text},
                )
                r.raise_for_status()
        except httpx.HTTPError:
            return None  # Rueckfall: normale TTS
        datei.parent.mkdir(parents=True, exist_ok=True)
        datei.write_bytes(r.content)
        return r.content
