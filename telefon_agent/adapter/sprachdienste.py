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

        return DeepgramSTTService(
            api_key=self.k.deepgram_api_key,
            settings=DeepgramSTTService.Settings(model="nova-3", language="de", smart_format=True, endpointing=300),
        )

    def llm(self, systemanweisung: str):
        from pipecat.services.anthropic.llm import AnthropicLLMService

        return AnthropicLLMService(
            api_key=self.k.anthropic_api_key,
            settings=AnthropicLLMService.Settings(
                model=self.k.modell,
                system_instruction=systemanweisung,
                max_tokens=300,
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
                settings=DeepgramTTSService.Settings(voice=self.k.tts_stimme or "aura-2-viktoria-de"),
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
